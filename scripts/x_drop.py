#!/usr/bin/env python3
"""x_drop.py - X drops: 4-card native carousel with an optional self-reply (off by default).

Zero-dependency (Python 3.9+ stdlib only).

  python3 scripts/x_drop.py validate examples/playbook01-drop.json      # lint only
  python3 scripts/x_drop.py examples/playbook01-drop.json --dry-run     # lint + preview + intent link
  python3 scripts/x_drop.py examples/playbook01-drop.json --bundle      # copy-paste folder
  X_OAUTH2_ACCESS_TOKEN=... python3 scripts/x_drop.py examples/playbook01-drop.json --publish --confirm

Exit codes: 0 = pass, 1 = lint / validation / publish failure, 2 = usage error.
The access token is read only from the environment, never printed, never written to the receipt.
"""
import argparse
import datetime
import hashlib
import http.client
import json
import os
import re
import shutil
import struct
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid

VERSION = "1.0.0"
MAX_CHARS = 280
MAX_IMAGES = 4
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_DIM = 8192
DEFAULT_MAX_HASHTAGS = 2
DEFAULT_API_BASE = "https://api.x.com"
TOKEN_ENV = "X_OAUTH2_ACCESS_TOKEN"
INTENT_BASE = "https://x.com/intent/post"

# X counts every URL as 23 characters (t.co wrapping).
URL_RE = re.compile(
    r"(?i)(?<![\w@./-])(?:(?:https?://|www\.)[^\s<>\"']+"
    r"|(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"(?:com|org|net|io|dev|ai|app|co|xyz|me|gg|sh|ly|to|info|edu|gov|us|uk|so|fm|tv|link|page|site|tech|cloud|chat|social|news|blog)"
    r"(?:/[^\s<>\"']*)?)"
)
HASHTAG_RE = re.compile(r"(?<![\w&])#(\w*[^\W\d]\w*)", re.UNICODE)
KNOWN_KEYS = {"name", "main_text", "main_images", "reply", "reply_text", "reply_images"}


class DropError(Exception):
    pass


# ----------------------------------------------------------------- text length
def _weight(cp):
    if cp <= 4351 or 8192 <= cp <= 8205 or 8208 <= cp <= 8223 or 8242 <= cp <= 8247:
        return 1
    return 2


def x_length(text):
    """Approximate X weighted length: NFC, URLs = 23, most Latin/punct = 1, else 2."""
    text = unicodedata.normalize("NFC", text)
    total = 0
    pos = 0
    for m in URL_RE.finditer(text):
        total += sum(_weight(ord(c)) for c in text[pos:m.start()])
        total += 23
        pos = m.end()
    total += sum(_weight(ord(c)) for c in text[pos:])
    return total


def find_links(text):
    return [m.group(0) for m in URL_RE.finditer(text)]


def find_hashtags(text):
    return [m.group(0) for m in HASHTAG_RE.finditer(text)]


def intent_url(text, extra=None):
    params = {"text": text}
    if extra:
        params.update(extra)
    return INTENT_BASE + "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)


# ----------------------------------------------------------------- images
def _png_dims(data):
    if len(data) >= 24 and data[12:16] == b"IHDR":
        return struct.unpack(">II", data[16:24])
    return None


def _jpeg_dims(data):
    i = 2
    n = len(data)
    while i + 9 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
            i += 1 if marker != 0xFF else 1
            continue
        seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        i += 2 + seg_len
    return None


def inspect_image(path):
    """Return (info, errors). info has format, bytes, width, height, sha256."""
    errors = []
    if not os.path.isfile(path):
        return None, ["missing image: %s" % path]
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        data = f.read()
    fmt, dims, mime = None, None, None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        fmt, mime, dims = "PNG", "image/png", _png_dims(data)
    elif data.startswith(b"\xff\xd8\xff"):
        fmt, mime, dims = "JPEG", "image/jpeg", _jpeg_dims(data)
    else:
        errors.append("not a PNG or JPEG (bad header): %s" % path)
    if size > MAX_IMAGE_BYTES:
        errors.append("image larger than 5 MiB (%d bytes): %s" % (size, path))
    if size == 0:
        errors.append("empty image: %s" % path)
    w = h = None
    if fmt and not dims:
        errors.append("could not read image dimensions: %s" % path)
    elif dims:
        w, h = dims
        if w <= 0 or h <= 0:
            errors.append("invalid image dimensions %sx%s: %s" % (w, h, path))
        elif w > MAX_IMAGE_DIM or h > MAX_IMAGE_DIM:
            errors.append("image dimensions %dx%d exceed %dpx: %s" % (w, h, MAX_IMAGE_DIM, path))
    info = {"path": path, "format": fmt, "mime": mime, "bytes": size, "width": w, "height": h,
            "sha256": hashlib.sha256(data).hexdigest()}
    return info, errors


# ----------------------------------------------------------------- manifest
def _check(checks, cid, ok, detail):
    checks.append({"id": cid, "ok": bool(ok), "detail": detail})
    return ok


def load_manifest(path):
    if not os.path.isfile(path):
        raise DropError("manifest not found: %s" % path)
    with open(path, "rb") as f:
        raw = f.read()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise DropError("manifest is not valid UTF-8: %s" % e)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise DropError("manifest is not valid JSON: %s" % e)
    if not isinstance(data, dict):
        raise DropError("manifest root must be a JSON object")
    return data, hashlib.sha256(raw).hexdigest()


def validate(manifest_path, allow_links=False, max_hashtags=DEFAULT_MAX_HASHTAGS, with_reply=None):
    """Lint a manifest. with_reply=True/False overrides the manifest; None follows it."""
    checks = []
    result = {"manifest": manifest_path, "ok": False, "checks": checks, "errors": [],
              "warnings": [], "main": None, "reply": None, "intent_url": None}
    try:
        data, digest = load_manifest(manifest_path)
    except DropError as e:
        _check(checks, "manifest", False, str(e))
        result["errors"].append(str(e))
        return result
    result["manifest_sha256"] = digest
    base = os.path.dirname(os.path.abspath(manifest_path))

    unknown = sorted(set(data) - KNOWN_KEYS)
    if unknown:
        result["warnings"].append("unknown manifest keys ignored: %s" % ", ".join(unknown))

    def text_field(key, required):
        v = data.get(key)
        if v is None:
            if required:
                _check(checks, key + ".type", False, "%s is required" % key)
            return None
        if not isinstance(v, str):
            _check(checks, key + ".type", False, "%s must be a string" % key)
            return None
        return v

    def images_field(key):
        v = data.get(key, [])
        if v is None:
            v = []
        if not isinstance(v, list) or not all(isinstance(p, str) for p in v):
            _check(checks, key + ".type", False, "%s must be a list of file paths" % key)
            return []
        if len(v) > MAX_IMAGES:
            _check(checks, key + ".count", False, "%s has %d images; X allows at most %d per post" % (key, len(v), MAX_IMAGES))
        else:
            _check(checks, key + ".count", True, "%d image(s) (max %d)" % (len(v), MAX_IMAGES))
        infos = []
        for p in v:
            full = p if os.path.isabs(p) else os.path.join(base, p)
            info, errs = inspect_image(full)
            if info is None:
                info = {"path": full}
            info["rel"] = p
            infos.append(info)
            if errs:
                for er in errs:
                    _check(checks, key + ".file", False, er.replace(full, p))
            else:
                _check(checks, key + ".file", True, "%s: %s %dx%d, %d bytes" % (p, info["format"], info["width"], info["height"], info["bytes"]))
        return infos

    main_text = text_field("main_text", True)
    main_images = images_field("main_images")
    if main_text is not None:
        if not main_text.strip() and not main_images:
            _check(checks, "main_text.empty", False, "main post has neither text nor images")
        n = x_length(main_text)
        _check(checks, "main_text.length", n <= MAX_CHARS, "main_text is %d/%d X-weighted characters" % (n, MAX_CHARS))
        links = find_links(main_text)
        if links and not allow_links:
            _check(checks, "main_text.links", False, "outbound link(s) in main_text: %s (use the plain repo name as owner/repo, or pass --allow-links)" % ", ".join(links))
        elif links:
            result["warnings"].append("links allowed in main_text via --allow-links: %s" % ", ".join(links))
            _check(checks, "main_text.links", True, "links allowed by flag")
        else:
            _check(checks, "main_text.links", True, "no outbound links in main_text")
        tags = find_hashtags(main_text)
        _check(checks, "main_text.hashtags", len(tags) <= max_hashtags,
               "%d hashtag(s) in main_text (max %d)%s" % (len(tags), max_hashtags, (": " + " ".join(tags)) if tags else ""))
        result["main"] = {"text": main_text, "length": n, "links": links, "hashtags": tags, "images": main_images}
    else:
        result["main"] = {"text": None, "images": main_images}

    # Legacy reply_text / reply_images still enable a reply. The nested "reply" block
    # is off unless reply.enabled is true or --with-reply is passed.
    if data.get("reply") is not None:
        block = data["reply"]
        legacy = any(k in data and data[k] not in (None, "", []) for k in ("reply_text", "reply_images"))
        if legacy:
            _check(checks, "reply.conflict", False, "use either the reply block or legacy reply_text / reply_images, not both")
        data = dict(data)
        if not isinstance(block, dict):
            _check(checks, "reply.type", False, "reply must be an object with enabled, text and images")
            data.pop("reply_text", None)
            data.pop("reply_images", None)
        else:
            unknown_reply = sorted(set(block) - {"enabled", "text", "images"})
            if unknown_reply:
                _check(checks, "reply.keys", False, "unknown reply keys: %s" % ", ".join(unknown_reply))
            enabled = block.get("enabled", False)
            if not isinstance(enabled, bool):
                _check(checks, "reply.enabled", False, "reply.enabled must be true or false")
                enabled = False
            if with_reply is not None:
                enabled = with_reply
            if not legacy:
                if enabled:
                    data["reply_text"] = block.get("text")
                    data["reply_images"] = block.get("images")
                    if data.get("reply_text") in (None, "") and data.get("reply_images") in (None, []):
                        _check(checks, "reply.empty", False, "reply is enabled but has neither text nor images")
                else:
                    data.pop("reply_text", None)
                    data.pop("reply_images", None)

    if with_reply is False:
        data = {k: v for k, v in data.items() if k not in ("reply_text", "reply_images")}

    has_reply = any(k in data and data[k] not in (None, "", []) for k in ("reply_text", "reply_images"))
    if with_reply is True and not has_reply and not any(c["id"] == "reply.empty" for c in checks):
        _check(checks, "reply.empty", False, "--with-reply needs reply content in the manifest")
    if has_reply:
        reply_text = text_field("reply_text", False) or ""
        reply_images = images_field("reply_images")
        n = x_length(reply_text)
        _check(checks, "reply_text.length", n <= MAX_CHARS, "reply_text is %d/%d X-weighted characters" % (n, MAX_CHARS))
        if not reply_text.strip() and not reply_images:
            _check(checks, "reply.empty", False, "reply has neither text nor images")
        result["reply"] = {"text": reply_text, "length": n, "links": find_links(reply_text),
                           "hashtags": find_hashtags(reply_text), "images": reply_images}
    elif "reply_text" in data and data["reply_text"] is not None and not isinstance(data["reply_text"], str):
        text_field("reply_text", False)

    if isinstance(data.get("name"), str):
        result["name"] = data["name"]
    if main_text is not None:
        result["intent_url"] = intent_url(main_text)

    result["errors"] = [c["detail"] for c in checks if not c["ok"]]
    result["ok"] = not result["errors"]
    return result


# ----------------------------------------------------------------- rendering
def _img_line(i, im):
    if im.get("format"):
        return "    %d. %s  [%s %dx%d, %.1f KiB, sha256 %s]" % (
            i, im.get("rel"), im["format"], im["width"], im["height"], im["bytes"] / 1024.0, im["sha256"][:12])
    return "    %d. %s  [INVALID]" % (i, im.get("rel"))


def render_preview(res):
    out = []
    out.append("x-drop %s  manifest: %s" % (VERSION, res["manifest"]))
    out.append("")
    out.append("LINT")
    for c in res["checks"]:
        out.append("  [%s] %-22s %s" % ("PASS" if c["ok"] else "FAIL", c["id"], c["detail"]))
    for w in res["warnings"]:
        out.append("  [WARN] %s" % w)
    m = res.get("main") or {}
    out.append("")
    out.append("MAIN POST (native carousel, no outbound link)" if not m.get("links") else "MAIN POST")
    out.append("  " + "-" * 60)
    for line in (m.get("text") or "").split("\n"):
        out.append("  | " + line)
    out.append("  " + "-" * 60)
    if "length" in m:
        out.append("  length: %d/%d" % (m["length"], MAX_CHARS))
    imgs = m.get("images") or []
    out.append("  images: %d" % len(imgs))
    for i, im in enumerate(imgs, 1):
        out.append(_img_line(i, im))
    r = res.get("reply")
    out.append("")
    if r:
        out.append("FIRST REPLY (optional self-reply, chained to the main post)")
        out.append("  " + "-" * 60)
        for line in (r.get("text") or "").split("\n"):
            out.append("  | " + line)
        out.append("  " + "-" * 60)
        out.append("  length: %d/%d" % (r["length"], MAX_CHARS))
        imgs = r.get("images") or []
        out.append("  images: %d" % len(imgs))
        for i, im in enumerate(imgs, 1):
            out.append(_img_line(i, im))
    else:
        out.append("FIRST REPLY: none (only the main post will be published)")
    if res.get("intent_url"):
        out.append("")
        out.append("INTENT LINK (opens the X composer prefilled with main_text; attach images by hand)")
        out.append("  " + res["intent_url"])
    out.append("")
    passed = sum(1 for c in res["checks"] if c["ok"])
    out.append("x-drop %s: %d/%d checks passed, %d failed" % (
        "PASSED" if res["ok"] else "FAILED", passed, len(res["checks"]), len(res["checks"]) - passed))
    return "\n".join(out)


# ----------------------------------------------------------------- bundle
def make_bundle(res, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    files = []

    def cp_images(prefix, imgs):
        names = []
        for i, im in enumerate(imgs, 1):
            ext = ".png" if im["format"] == "PNG" else ".jpg"
            dst = "%s_%02d%s" % (prefix, i, ext)
            shutil.copyfile(im["path"], os.path.join(out_dir, dst))
            names.append(dst)
        return names

    m = res["main"]
    with open(os.path.join(out_dir, "main_post.txt"), "w", encoding="utf-8") as f:
        f.write(m["text"])
    files.append("main_post.txt")
    files += cp_images("main", m.get("images") or [])
    # Remove reply files left by an earlier export into the same folder.
    stale = ["first_reply.txt"] + ["reply_%02d.%s" % (i, ext)
                                   for i in range(1, MAX_IMAGES + 1) for ext in ("png", "jpg")]
    for name in stale:
        path = os.path.join(out_dir, name)
        if os.path.isfile(path) or os.path.islink(path):
            os.remove(path)
    r = res.get("reply")
    if r:
        with open(os.path.join(out_dir, "first_reply.txt"), "w", encoding="utf-8") as f:
            f.write(r["text"])
        files.append("first_reply.txt")
        files += cp_images("reply", r.get("images") or [])
    with open(os.path.join(out_dir, "intent_url.txt"), "w", encoding="utf-8") as f:
        f.write(res["intent_url"] + "\n")
    files.append("intent_url.txt")
    steps = [
        "X DROP BUNDLE%s" % ((" - " + res["name"]) if res.get("name") else ""),
        "",
        "1. Open intent_url.txt (or copy main_post.txt) and paste it into the X composer.",
        "2. Attach %s in order." % ", ".join(n for n in files if n.startswith("main_0")),
        "3. Review, then post it yourself.",
    ]
    if r:
        steps += ["4. Optionally reply to your own post with first_reply.txt%s." % (
            (" and " + ", ".join(n for n in files if n.startswith("reply_"))) if any(n.startswith("reply_") for n in files) else "")]
    else:
        steps += ["4. Do not add a self-reply. Give the link only to people who ask for it in their replies."]
    steps += ["", "Nothing in this bundle is posted automatically."]
    with open(os.path.join(out_dir, "README.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(steps) + "\n")
    files.append("README.txt")
    return files


# ----------------------------------------------------------------- publish
def _multipart(fields, file_field, filename, content, mime):
    boundary = "----xdrop" + uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (boundary, k, v)).encode("utf-8"))
    parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\nContent-Type: %s\r\n\r\n"
                  % (boundary, file_field, filename, mime)).encode("utf-8"))
    parts.append(content)
    parts.append(("\r\n--%s--\r\n" % boundary).encode("utf-8"))
    return b"".join(parts), "multipart/form-data; boundary=" + boundary


class XClient:
    def __init__(self, api_base, token, timeout=60):
        self.api_base = api_base.rstrip("/")
        self._token = token
        self.timeout = timeout
        self.calls = []

    def _request(self, path, body, content_type):
        req = urllib.request.Request(self.api_base + path, data=body, method="POST")
        req.add_header("Authorization", "Bearer " + self._token)
        req.add_header("Content-Type", content_type)
        req.add_header("User-Agent", "x-carousel-publisher/" + VERSION)
        self.calls.append(path)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:500].replace(self._token, "[redacted]")
            err = DropError("X API %s returned HTTP %d: %s" % (path, e.code, detail))
            err.kind = "http"
            err.status = e.code
            raise err
        except urllib.error.URLError as e:
            err = DropError("X API %s unreachable: %s" % (path, e.reason))
            # The connection never completed, so the request was not sent: safe to retry later.
            err.kind = "unreachable"
            raise err
        except (OSError, http.client.HTTPException) as e:
            # Sent, but the connection broke or timed out before a full response arrived.
            err = DropError("X API %s: no complete response (%s)" % (path, e.__class__.__name__))
            err.kind = "no_response"
            raise err
        try:
            return json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            raise DropError("X API %s returned non-JSON response" % path)

    def upload(self, im):
        with open(im["path"], "rb") as f:
            content = f.read()
        body, ctype = _multipart({"media_category": "tweet_image", "media_type": im["mime"]},
                                 "media", os.path.basename(im["path"]), content, im["mime"])
        resp = self._request("/2/media/upload", body, ctype)
        data = resp.get("data") if isinstance(resp.get("data"), dict) else resp
        mid = data.get("id") or data.get("media_id_string") or data.get("media_id")
        if mid is None:
            raise DropError("media upload response had no media id")
        return str(mid)

    def post(self, text, media_ids, reply_to=None):
        payload = {"text": text}
        if media_ids:
            payload["media"] = {"media_ids": media_ids}
        if reply_to:
            payload["reply"] = {"in_reply_to_tweet_id": reply_to}
        resp = self._request("/2/tweets", json.dumps(payload).encode("utf-8"), "application/json")
        data = resp.get("data") or {}
        pid = data.get("id")
        if not pid:
            raise DropError("create post response had no post id")
        return str(pid)


def post_url(pid):
    return "https://x.com/i/status/" + pid


def publish(res, api_base, receipt_path):
    token = os.environ.get(TOKEN_ENV, "")
    receipt = {"tool": "x-carousel-publisher x_drop.py " + VERSION,
               "created_utc": datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
               "manifest": res["manifest"], "manifest_sha256": res.get("manifest_sha256"),
               "api_base": api_base, "ok": False, "main": None, "reply": None, "error": None}
    if not token:
        receipt["error"] = "%s is not set" % TOKEN_ENV
        _write_receipt(receipt_path, receipt)
        return receipt
    client = XClient(api_base, token)
    try:
        main_ids = [client.upload(im) for im in res["main"].get("images") or []]
        main_id = client.post(res["main"]["text"], main_ids)
        receipt["main"] = {"id": main_id, "url": post_url(main_id), "media_ids": main_ids}
        r = res.get("reply")
        if r:
            reply_ids = [client.upload(im) for im in r.get("images") or []]
            reply_id = client.post(r["text"], reply_ids, reply_to=main_id)
            receipt["reply"] = {"id": reply_id, "url": post_url(reply_id), "media_ids": reply_ids,
                                "in_reply_to_tweet_id": main_id}
        receipt["ok"] = True
    except DropError as e:
        receipt["error"] = str(e)
        if receipt["main"] and not receipt["reply"] and res.get("reply"):
            receipt["error"] += " (main post %s is live; post the first reply by hand)" % receipt["main"]["url"]
    receipt["api_calls"] = client.calls
    _write_receipt(receipt_path, receipt)
    return receipt


def _write_receipt(path, receipt):
    blob = json.dumps(receipt, indent=2, ensure_ascii=False, sort_keys=True)
    receipt["receipt_sha256"] = hashlib.sha256(blob.encode("utf-8")).hexdigest()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(receipt, f, indent=2, ensure_ascii=False, sort_keys=True)
        f.write("\n")


# ----------------------------------------------------------------- main
def build_parser():
    p = argparse.ArgumentParser(prog="x_drop.py", description="X drops: 4-card native carousel with an optional self-reply (off by default).")
    p.add_argument("command", nargs="?", help="'validate' or the manifest path")
    p.add_argument("manifest", nargs="?", help="drop.json (when the first argument is 'validate')")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="lint, print the full preview and the intent link (default)")
    mode.add_argument("--bundle", nargs="?", const="x-drop-bundle", metavar="DIR", help="export a copy-paste folder (default ./x-drop-bundle)")
    mode.add_argument("--publish", action="store_true", help="upload media and post via the X API v2 (requires --confirm)")
    p.add_argument("--confirm", action="store_true", help="explicit human confirmation required by --publish")
    p.add_argument("--allow-links", action="store_true", help="allow outbound links in main_text")
    reply_mode = p.add_mutually_exclusive_group()
    reply_mode.add_argument("--with-reply", dest="with_reply", action="store_true", default=None,
                            help="enable the self-reply stored in the manifest (off by default)")
    reply_mode.add_argument("--no-reply", dest="with_reply", action="store_false",
                            help="publish only the main post, including for legacy manifests with a reply")
    p.add_argument("--max-hashtags", type=int, default=DEFAULT_MAX_HASHTAGS, help="hashtag-spam threshold for main_text (default 2)")
    p.add_argument("--api-base", default=os.environ.get("X_API_BASE", DEFAULT_API_BASE), help="X API base URL (default %s)" % DEFAULT_API_BASE)
    p.add_argument("--receipt", default="drop-receipt.json", help="receipt path for --publish (default drop-receipt.json)")
    p.add_argument("--json", action="store_true", help="structured JSON output")
    p.add_argument("--version", action="version", version=VERSION)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.command == "validate":
        manifest = args.manifest
        if args.publish or args.bundle:
            print("validate only lints; drop the 'validate' word to use --publish or --bundle", file=sys.stderr)
            return 2
    else:
        manifest = args.command
        if args.manifest:
            print("unexpected argument: %s" % args.manifest, file=sys.stderr)
            return 2
    if not manifest:
        build_parser().print_usage(sys.stderr)
        return 2

    res = validate(manifest, allow_links=args.allow_links, max_hashtags=args.max_hashtags,
                   with_reply=args.with_reply)
    out = {"mode": None, "validation": res, "ok": res["ok"]}

    if args.publish:
        out["mode"] = "publish"
        if not res["ok"]:
            out["error"] = "refusing to publish: manifest failed validation"
        elif not args.confirm:
            out["ok"] = False
            out["error"] = "refusing to publish without --confirm (a human must review the dry-run first)"
        else:
            receipt = publish(res, args.api_base, args.receipt)
            out["receipt"] = receipt
            out["receipt_path"] = args.receipt
            out["ok"] = receipt["ok"]
            if not receipt["ok"]:
                out["error"] = receipt["error"]
    elif args.bundle:
        out["mode"] = "bundle"
        if res["ok"]:
            out["bundle_dir"] = args.bundle
            out["bundle_files"] = make_bundle(res, args.bundle)
    else:
        out["mode"] = "validate" if args.command == "validate" else "dry-run"

    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
    else:
        print(render_preview(res))
        if out.get("error"):
            print("\nERROR: " + out["error"])
        if out["mode"] == "bundle" and res["ok"]:
            print("\nBUNDLE written to %s: %s" % (out["bundle_dir"], ", ".join(out["bundle_files"])))
        if out["mode"] == "publish" and out.get("receipt"):
            rc = out["receipt"]
            if rc.get("main"):
                print("\nMAIN POST: %s" % rc["main"]["url"])
            if rc.get("reply"):
                print("FIRST REPLY: %s (in reply to %s)" % (rc["reply"]["url"], rc["reply"]["in_reply_to_tweet_id"]))
            print("RECEIPT: %s" % args.receipt)
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
