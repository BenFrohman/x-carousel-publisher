#!/usr/bin/env python3
"""x_queue.py - phone approval queue for x-carousel-publisher drops.

A small self-hosted, stdlib-only web app. Drop manifests (the same JSON files
x_drop.py uses) sit in a queue folder. Your phone shows each ready post as a
bottom-sheet pop-up with the full text, up to 4 images and any enabled self-reply,
plus "Approve & post" and "Not now". Nothing is posted until you tap Approve.

  python3 scripts/x_queue.py --demo --queue ./my-queue          # simulated X, no token, cannot reach api.x.com
  python3 scripts/x_queue.py --queue ./my-queue                 # live X, token from X_OAUTH2_ACCESS_TOKEN

This is a local approval queue on your own computer. It does not write to X's
own Drafts folder.

Binds to 127.0.0.1 by default. Any other bind address requires a passcode in
the X_QUEUE_PASSCODE environment variable.
"""
import argparse
import contextlib
import datetime
import fcntl
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import x_drop  # noqa: E402  (reuse lint, upload, post, receipt helpers)

VERSION = "1.0.0"
HERE = os.path.dirname(os.path.abspath(__file__))
PAGE_PATH = os.path.join(HERE, "queue_page.html")
STATE_DIR = ".queue-state"
PASSCODE_ENV = "X_QUEUE_PASSCODE"
TOKEN_ENV = x_drop.TOKEN_ENV
COOKIE = "xq_session"
DEFAULT_SNOOZE_MIN = 10
STATUSES = ("pending", "publishing", "posted", "failed", "skipped")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc)


def iso(dt):
    return dt.astimezone(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_when(value):
    """Parse an ISO-8601 time; naive times are read as local time. Returns aware datetime or None."""
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()  # local time of the computer running the queue
    return dt


def atomic_write_json(path, obj):
    tmp = path + ".tmp-%s" % secrets.token_hex(4)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False, sort_keys=True)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def is_loopback(host):
    if host in ("localhost",):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# ------------------------------------------------------------------ demo X
class DemoX:
    """In-process simulated X. Never opens a network connection."""

    def __init__(self, fail_reply_for=(), uncertain_reply_for=()):
        self.lock = threading.Lock()
        self.uncertain_reply_for = set(uncertain_reply_for)
        self.uncertain_left = {}
        self.media = 1000
        self.posts = 900000000000000000
        self.calls = []
        self.fail_reply_for = set(fail_reply_for)
        self.reply_failures_left = {}
        self.timeline = []

    api_base = "demo://simulated-x"


class DemoClient:
    """Drop-in for x_drop.XClient that talks only to the in-process DemoX."""

    def __init__(self, demo, item_id):
        self.demo = demo
        self.item_id = item_id
        self.calls = []
        self.api_base = demo.api_base

    def upload(self, im):
        with self.demo.lock:
            self.demo.media += 1
            self.calls.append("/2/media/upload")
            return str(self.demo.media)

    def post(self, text, media_ids, reply_to=None):
        time.sleep(0.4)  # make "publishing" visible in the demo
        with self.demo.lock:
            self.calls.append("/2/tweets")
            if reply_to and self.item_id in self.demo.uncertain_reply_for:
                left = self.demo.uncertain_left.get(self.item_id, 1)
                if left > 0:
                    self.demo.uncertain_left[self.item_id] = left - 1
                    err = x_drop.DropError("simulated X: no complete response (TimeoutError) (demo)")
                    err.kind = "no_response"
                    raise err
            if reply_to and self.item_id in self.demo.fail_reply_for:
                left = self.demo.reply_failures_left.get(self.item_id, 1)
                if left > 0:
                    self.demo.reply_failures_left[self.item_id] = left - 1
                    err = x_drop.DropError("simulated X returned HTTP 403: reply rejected (demo)")
                    err.kind = "http"
                    err.status = 403
                    raise err
            self.demo.posts += 1
            pid = str(self.demo.posts)
            self.demo.timeline.append({"id": pid, "text": text, "reply_to": reply_to})
            return pid


# ------------------------------------------------------------------ queue
class Queue:
    def __init__(self, queue_dir, demo=False, api_base=None, snooze_min=DEFAULT_SNOOZE_MIN,
                 demo_fail_reply=(), allow_links=False, demo_uncertain_reply=()):
        self.dir = os.path.abspath(queue_dir)
        os.makedirs(self.dir, exist_ok=True)
        self.state_dir = os.path.join(self.dir, STATE_DIR)
        os.makedirs(self.state_dir, exist_ok=True)
        self.demo = demo
        self.api_base = api_base or x_drop.DEFAULT_API_BASE
        self.snooze = datetime.timedelta(minutes=snooze_min)
        self.allow_links = allow_links
        self.lock = threading.RLock()
        self.demo_x = DemoX(demo_fail_reply, demo_uncertain_reply) if demo else None
        self.recover()

    # ---- files
    def manifests(self):
        out = []
        for name in sorted(os.listdir(self.dir)):
            if name.endswith(".json") and ID_RE.match(name[:-5]) and os.path.isfile(os.path.join(self.dir, name)):
                out.append(name[:-5])
        return out

    def manifest_path(self, item_id):
        if not ID_RE.match(item_id or "") or item_id not in self.manifests():
            return None
        return os.path.join(self.dir, item_id + ".json")

    def state_path(self, item_id):
        return os.path.join(self.state_dir, item_id + ".state.json")

    def receipt_path(self, item_id):
        return os.path.join(self.state_dir, item_id + ".receipt.json")

    def load_state(self, item_id):
        p = self.state_path(item_id)
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as f:
                    st = json.load(f)
                if isinstance(st, dict) and st.get("status") in STATUSES:
                    return st
            except (ValueError, OSError):
                pass
            # Unreadable state: never assume it was not posted.
            return {"status": "failed", "failure": "uncertain",
                    "error": "State file unreadable. Check X before retrying."}
        return {"status": "pending"}

    def save_state(self, item_id, st):
        st["updated_utc"] = iso(now_utc())
        atomic_write_json(self.state_path(item_id), st)

    def ui_path(self):
        return os.path.join(self.state_dir, "ui.json")

    def load_ui(self):
        try:
            with open(self.ui_path(), encoding="utf-8") as f:
                ui = json.load(f)
            return ui if isinstance(ui, dict) else {}
        except (ValueError, OSError):
            return {}

    @contextlib.contextmanager
    def locked(self):
        """Thread lock plus an exclusive file lock, so two server processes on one queue cannot both claim an item."""
        with self.lock:
            with open(os.path.join(self.state_dir, "lock"), "a") as lf:
                fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

    def recover(self):
        """After a restart, anything left 'publishing' has an unknown outcome."""
        with self.lock:
            for item_id in self.manifests():
                st = self.load_state(item_id)
                if st.get("status") != "publishing":
                    continue
                phase = st.get("phase")
                if st.get("main"):
                    if phase == "reply_sending":
                        st.update(status="failed", failure="reply_uncertain",
                                  error="The main post is live, but the server restarted while sending the first reply. "
                                        "Check X before retrying the reply.")
                    else:
                        st.update(status="failed", failure="reply_failed",
                                  error="The server restarted before the first reply was sent. "
                                        "The main post is live; retry the reply.")
                elif phase == "main_sending":
                    st.update(status="failed", failure="uncertain",
                              error="The server restarted while sending the main post. Check X before retrying.")
                else:
                    st.update(status="pending", error="The server restarted during image upload, "
                                                     "before anything was posted. Approve again when ready.")
                st.pop("phase", None)
                self.save_state(item_id, st)

    # ---- manifest helpers
    def read_manifest(self, item_id):
        path = self.manifest_path(item_id)
        if not path:
            return None, None
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return (data if isinstance(data, dict) else None), path
        except (ValueError, OSError):
            return None, path

    def lint(self, item_id):
        path = self.manifest_path(item_id)
        res = x_drop.validate(path, allow_links=self.allow_links)
        data, _ = self.read_manifest(item_id)
        errors = list(res["errors"])
        ready_at = None
        if data and "ready_at" in data and data["ready_at"] not in (None, ""):
            ready_at = parse_when(data["ready_at"])
            if ready_at is None:
                errors.append("ready_at is not a valid ISO-8601 time: %r" % (data["ready_at"],))
        # Images must live inside the queue folder, so the phone only ever sees queue files.
        for part in ("main", "reply"):
            for im in ((res.get(part) or {}).get("images") or []):
                full = os.path.realpath(im.get("path", ""))
                if not (full == self.dir or full.startswith(self.dir + os.sep)):
                    errors.append("%s image is outside the queue folder: %s" % (part, im.get("rel")))
        res = dict(res)
        res["errors"] = errors
        res["ok"] = not errors
        return res, ready_at, data

    def item_view(self, item_id):
        res, ready_at, data = self.lint(item_id)
        st = self.load_state(item_id)
        now = now_utc()
        snoozed_until = parse_when(st.get("snoozed_until")) if st.get("snoozed_until") else None
        status = st["status"]
        lint_ok = res["ok"]

        def imgs(part):
            out = []
            for i, im in enumerate(((res.get(part) or {}).get("images") or [])[:x_drop.MAX_IMAGES]):
                if im.get("format"):
                    out.append({"url": "/img/%s/%s/%d?v=%s" % (urllib.parse.quote(item_id), part, i,
                                                             (im.get("sha256") or "")[:10]),
                                "width": im.get("width"), "height": im.get("height")})
                else:
                    out.append({"url": None, "missing": True, "name": os.path.basename(str(im.get("rel", "")))})
            return out

        m = res.get("main") or {}
        r = res.get("reply")
        due = status == "pending" and lint_ok and (ready_at is None or ready_at <= now) \
            and (snoozed_until is None or snoozed_until <= now)
        if status == "pending" and not lint_ok:
            due = False
        view = {
            "id": item_id,
            "name": (data or {}).get("name") if isinstance((data or {}).get("name"), str) else item_id,
            "status": status,
            "lint_ok": lint_ok,
            "errors": res["errors"],
            "warnings": res.get("warnings", []),
            "main_text": m.get("text") or "",
            "main_length": m.get("length"),
            "main_images": imgs("main"),
            "reply_text": (r or {}).get("text") or "",
            "reply_length": (r or {}).get("length"),
            "reply_images": imgs("reply"),
            "has_reply": bool(r),
            "reply_links": (r or {}).get("links") or [],
            "ready_at": iso(ready_at) if ready_at else None,
            "snoozed_until": iso(snoozed_until) if snoozed_until and snoozed_until > now else None,
            "due": due,
            "waiting": status == "pending" and lint_ok and not due,
            "sha256": res.get("manifest_sha256"),
            "failure": st.get("failure"),
            "error": st.get("error"),
            "main": st.get("main"),
            "reply": st.get("reply"),
            "result_seen": bool(st.get("result_seen")),
            "approved_sha256": st.get("approved_sha256"),
        }
        if status in ("posted", "failed") and st.get("approved_sha256") and view["sha256"] != st.get("approved_sha256"):
            view["warnings"] = list(view["warnings"]) + ["manifest changed after it was approved"]
        return view

    def snapshot(self):
        with self.locked():
            items = [self.item_view(i) for i in self.manifests()]
            ui = self.load_ui()
        order = {"publishing": 0, "failed": 1, "pending": 2, "posted": 3, "skipped": 4}
        items.sort(key=lambda v: (order.get(v["status"], 9), v["ready_at"] or "", v["id"]))
        popup = None
        for v in items:  # an unseen result first, so he sees what happened
            if v["status"] in ("posted", "failed") and not v["result_seen"]:
                popup = v["id"]
                break
        if popup is None:
            for v in items:
                if v["status"] == "publishing":
                    popup = v["id"]
                    break
        if popup is None:
            due = [v for v in items if v["due"]]
            due.sort(key=lambda v: (v["ready_at"] or "", v["id"]))
            if due:
                popup = due[0]["id"]
        token_set = bool(os.environ.get(TOKEN_ENV, "")) or self.demo
        return {"mode": "demo" if self.demo else "live", "token_set": token_set, "items": items,
                "popup": popup, "ui": {"note": ui.get("note", "")}, "server_time": iso(now_utc()),
                "snooze_minutes": int(self.snooze.total_seconds() // 60), "version": VERSION}

    # ---- actions
    def approve(self, item_id, sha):
        with self.locked():
            if not self.manifest_path(item_id):
                return 404, {"error": "unknown item"}
            st = self.load_state(item_id)
            if st["status"] != "pending":
                # Double tap, reload, or a second device: report current state, never post again.
                return 200, {"ok": True, "duplicate": True, "status": st["status"]}
            view = self.item_view(item_id)
            if not view["lint_ok"]:
                return 409, {"error": "This post fails lint and cannot be approved.", "errors": view["errors"]}
            if sha and sha != view["sha256"]:
                return 409, {"error": "This post changed since it was shown. Review it again."}
            if not self.demo and not os.environ.get(TOKEN_ENV, ""):
                return 409, {"error": "%s is not set on the server, so nothing can be posted." % TOKEN_ENV}
            st = {"status": "publishing", "phase": "main_upload", "approved_sha256": view["sha256"],
                  "approved_utc": iso(now_utc()), "main": None, "reply": None}
            self.save_state(item_id, st)
        t = threading.Thread(target=self._publish, args=(item_id, False), daemon=True)
        t.start()
        return 202, {"ok": True, "status": "publishing"}

    def retry_reply(self, item_id):
        with self.locked():
            if not self.manifest_path(item_id):
                return 404, {"error": "unknown item"}
            st = self.load_state(item_id)
            if not (st["status"] == "failed" and st.get("failure") == "reply_failed" and st.get("main")):
                return 200, {"ok": True, "duplicate": True, "status": st["status"]}
            st.update(status="publishing", phase="reply_upload", result_seen=False)
            self.save_state(item_id, st)
        threading.Thread(target=self._publish, args=(item_id, True), daemon=True).start()
        return 202, {"ok": True, "status": "publishing"}

    def snooze_item(self, item_id):
        with self.locked():
            if not self.manifest_path(item_id):
                return 404, {"error": "unknown item"}
            st = self.load_state(item_id)
            if st["status"] == "pending":
                st["snoozed_until"] = iso(now_utc() + self.snooze)
                self.save_state(item_id, st)
            elif st["status"] in ("posted", "failed"):
                st["result_seen"] = True  # dismiss the result sheet
                self.save_state(item_id, st)
            return 200, {"ok": True}

    def skip(self, item_id):
        with self.locked():
            if not self.manifest_path(item_id):
                return 404, {"error": "unknown item"}
            st = self.load_state(item_id)
            if st["status"] == "pending" or (st["status"] == "failed" and st.get("failure") != "uncertain"):
                st["status"] = "skipped"
                st["result_seen"] = True
                self.save_state(item_id, st)
            return 200, {"ok": True, "status": st["status"]}

    def unskip(self, item_id):
        with self.locked():
            if not self.manifest_path(item_id):
                return 404, {"error": "unknown item"}
            st = self.load_state(item_id)
            if st["status"] == "skipped" and not st.get("main"):
                st = {"status": "pending"}
                self.save_state(item_id, st)
            return 200, {"ok": True, "status": st["status"]}

    def show_now(self, item_id):
        with self.locked():
            if not self.manifest_path(item_id):
                return 404, {"error": "unknown item"}
            st = self.load_state(item_id)
            if st["status"] == "pending" and st.get("snoozed_until"):
                st.pop("snoozed_until", None)
                self.save_state(item_id, st)
            return 200, {"ok": True}

    def set_note(self, text):
        if not isinstance(text, str):
            return 400, {"error": "note must be text"}
        with self.locked():
            ui = self.load_ui()
            ui["note"] = text[:4000]
            atomic_write_json(self.ui_path(), ui)
        return 200, {"ok": True}

    def _client(self, item_id):
        if self.demo:
            return DemoClient(self.demo_x, item_id)
        return x_drop.XClient(self.api_base, os.environ.get(TOKEN_ENV, ""))

    @staticmethod
    def _classify(e, sending):
        """Return (uncertain, message)."""
        kind = getattr(e, "kind", None)
        status = getattr(e, "status", None)
        msg = str(e)
        if kind == "http":
            if status == 401:
                return False, "X rejected the token (HTTP 401). The access token has probably expired; " \
                              "set a fresh X_OAUTH2_ACCESS_TOKEN on the server and restart it. " + msg
            if status is not None and status >= 500:
                return sending, msg
            return False, msg
        if kind == "unreachable":
            return False, msg
        if kind == "no_response":
            return sending, msg
        # Unknown failure shape after a request: treat a post as uncertain.
        return sending, msg

    def _publish(self, item_id, reply_only):
        st = self.load_state(item_id)
        client = self._client(item_id)
        res = x_drop.validate(self.manifest_path(item_id), allow_links=self.allow_links)
        receipt = {"tool": "x-carousel-publisher x_queue.py " + VERSION, "mode": "demo" if self.demo else "live",
                   "item": item_id, "manifest_sha256": st.get("approved_sha256"),
                   "approved_utc": st.get("approved_utc"), "api_base": client.api_base,
                   "ok": False, "main": st.get("main"), "reply": None, "error": None, "attempts": []}
        old = self._read_receipt(item_id)
        if old:
            receipt["attempts"] = old.get("attempts", [])
        try:
            if not reply_only:
                main_ids = [client.upload(im) for im in res["main"].get("images") or []]
                with self.locked():
                    st = self.load_state(item_id)
                    st["phase"] = "main_sending"
                    self.save_state(item_id, st)  # on disk BEFORE the post request goes out
                main_id = client.post(res["main"]["text"], main_ids)
                with self.locked():
                    st = self.load_state(item_id)
                    st["main"] = {"id": main_id, "url": x_drop.post_url(main_id), "media_ids": main_ids}
                    st["phase"] = "main_posted"
                    self.save_state(item_id, st)
                receipt["main"] = st["main"]
            main_id = st["main"]["id"] if st.get("main") else self.load_state(item_id)["main"]["id"]
            r = res.get("reply")
            if r:
                reply_ids = [client.upload(im) for im in r.get("images") or []]
                with self.locked():
                    st = self.load_state(item_id)
                    st["phase"] = "reply_sending"
                    self.save_state(item_id, st)
                reply_id = client.post(r["text"], reply_ids, reply_to=main_id)
                reply = {"id": reply_id, "url": x_drop.post_url(reply_id), "media_ids": reply_ids,
                         "in_reply_to_tweet_id": main_id}
                with self.locked():
                    st = self.load_state(item_id)
                    st.update(status="posted", reply=reply, result_seen=False, failure=None, error=None)
                    st.pop("phase", None)
                    self.save_state(item_id, st)
                receipt["reply"] = reply
            else:
                with self.locked():
                    st = self.load_state(item_id)
                    st.update(status="posted", result_seen=False, failure=None, error=None)
                    st.pop("phase", None)
                    self.save_state(item_id, st)
            receipt["ok"] = True
        except Exception as e:  # noqa: BLE001 - every failure must land in a recorded state
            with self.locked():
                st = self.load_state(item_id)
                phase = st.get("phase")
                sending = phase in ("main_sending", "reply_sending")
                uncertain, msg = self._classify(e, sending)
                if st.get("main"):
                    if phase == "reply_sending" and uncertain:
                        st.update(status="failed", failure="reply_uncertain",
                                  error="The first reply may or may not have gone out. Check X before retrying. " + msg)
                    else:
                        st.update(status="failed", failure="reply_failed",
                                  error="The main post is live, but the first reply failed. " + msg)
                elif phase == "main_sending" and uncertain:
                    st.update(status="failed", failure="uncertain",
                              error="The main post may or may not have gone out. Check X before retrying. " + msg)
                else:
                    st.update(status="pending",
                              error="Nothing was posted. " + msg)
                st.pop("phase", None)
                st["result_seen"] = st["status"] == "pending"
                self.save_state(item_id, st)
            receipt["error"] = st.get("error")
            receipt["main"] = st.get("main")
        receipt["api_calls"] = client.calls
        receipt["finished_utc"] = iso(now_utc())
        receipt["attempts"].append({"finished_utc": receipt["finished_utc"], "ok": receipt["ok"],
                                    "reply_only": reply_only, "error": receipt["error"]})
        token = os.environ.get(TOKEN_ENV, "")
        blob = json.dumps(receipt, ensure_ascii=False)
        if token and token in blob:
            blob = blob.replace(token, "[redacted]")
            receipt = json.loads(blob)
        x_drop._write_receipt(self.receipt_path(item_id), receipt)

    def _read_receipt(self, item_id):
        try:
            with open(self.receipt_path(item_id), encoding="utf-8") as f:
                return json.load(f)
        except (ValueError, OSError):
            return None

    def image_path(self, item_id, part, index):
        if part not in ("main", "reply") or not self.manifest_path(item_id):
            return None, None
        res = x_drop.validate(self.manifest_path(item_id), allow_links=self.allow_links)
        imgs = (res.get(part) or {}).get("images") or []
        if index < 0 or index >= len(imgs):
            return None, None
        im = imgs[index]
        full = os.path.realpath(im.get("path", ""))
        if not full.startswith(self.dir + os.sep) or not os.path.isfile(full):
            return None, None
        mime = im.get("mime")
        if mime not in ("image/png", "image/jpeg"):
            return None, None
        return full, mime


# ------------------------------------------------------------------ auth
class Auth:
    def __init__(self, passcode):
        self.passcode = passcode or ""
        self.required = bool(passcode)
        self.sessions = {}  # sid -> csrf
        self.fails = {}  # ip -> [count, locked_until]
        self.lock = threading.Lock()

    def check_passcode(self, ip, given):
        with self.lock:
            count, until = self.fails.get(ip, [0, 0])
            if until > time.time():
                return False, int(until - time.time()) + 1
            ok = hmac.compare_digest(hashlib.sha256(str(given).encode()).digest(),
                                     hashlib.sha256(self.passcode.encode()).digest())
            if ok:
                self.fails.pop(ip, None)
                return True, 0
            count += 1
            lock_for = 0
            if count >= 5:
                lock_for = min(300, 30 * (2 ** (count - 5)))
                until = time.time() + lock_for
            self.fails[ip] = [count, until]
            return False, lock_for

    def new_session(self):
        sid, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with self.lock:
            self.sessions[sid] = csrf
        return sid, csrf

    def csrf_for(self, sid):
        with self.lock:
            return self.sessions.get(sid)


LOGIN_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Approval queue - unlock</title><style>
body{margin:0;background:#0a0b0d;color:#e8ecef;font:16px -apple-system,system-ui,sans-serif;display:flex;
min-height:100vh;align-items:center;justify-content:center}
form{background:#111316;border:1px solid #1f3d33;border-radius:18px;padding:24px;width:min(88vw,360px)}
h1{font-size:18px;margin:0 0 14px;color:#34d399;letter-spacing:.04em}
input{width:100%;box-sizing:border-box;font-size:17px;padding:12px;border-radius:12px;border:1px solid #2a2f35;
background:#0a0b0d;color:#e8ecef}
button{margin-top:12px;width:100%;padding:13px;border:0;border-radius:12px;background:#10b981;color:#04130d;
font-weight:700;font-size:16px}.err{color:#f87171;min-height:20px;margin-top:10px;font-size:14px}
</style></head><body><form id="f"><h1>SVEN &middot; APPROVAL QUEUE</h1>
<input id="p" type="password" autocomplete="current-password" placeholder="Passcode" autofocus>
<button>Unlock</button><div class="err" id="e"></div></form><script>
document.getElementById('f').addEventListener('submit',async function(ev){ev.preventDefault();
var r=await fetch('/login',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({passcode:document.getElementById('p').value})});
if(r.ok){location.reload();}else{var j=await r.json().catch(function(){return{}});
document.getElementById('e').textContent=j.error||'Wrong passcode';}});
</script></body></html>"""


# ------------------------------------------------------------------ http
def make_handler(queue, auth):
    class Handler(BaseHTTPRequestHandler):
        server_version = "x-queue/" + VERSION
        sys_version = ""

        def log_message(self, fmt, *args):  # never log cookies or bodies
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

        # helpers
        def _send(self, code, body, ctype="application/json; charset=utf-8", headers=None):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            elif isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                             "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _cookies(self):
            out = {}
            for part in (self.headers.get("Cookie") or "").split(";"):
                if "=" in part:
                    k, v = part.strip().split("=", 1)
                    out[k] = v
            return out

        def _authed(self):
            if not auth.required:
                return True, None
            sid = self._cookies().get(COOKIE, "")
            csrf = auth.csrf_for(sid) if sid else None
            return csrf is not None, csrf

        def _json_body(self):
            try:
                n = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return None
            if n < 0 or n > 64 * 1024:
                return None
            raw = self.rfile.read(n) if n else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return None
            return data if isinstance(data, dict) else None

        def _same_origin(self):
            origin = self.headers.get("Origin")
            if origin is None:
                return True
            host = self.headers.get("Host", "")
            return urllib.parse.urlsplit(origin).netloc == host

        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(url.path)
            ok, csrf = self._authed()
            if path == "/healthz":
                return self._send(200, {"ok": True})
            if not ok:
                if path == "/":
                    return self._send(200, LOGIN_PAGE, "text/html; charset=utf-8")
                return self._send(401, {"error": "passcode required"})
            if path == "/":
                with open(PAGE_PATH, encoding="utf-8") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            if path == "/api/state":
                snap = queue.snapshot()
                snap["csrf"] = csrf or "loopback-no-auth"
                return self._send(200, snap)
            if path.startswith("/img/"):
                parts = path[len("/img/"):].split("/")
                if len(parts) != 3 or not parts[2].isdigit():
                    return self._send(404, {"error": "not found"})
                full, mime = queue.image_path(parts[0], parts[1], int(parts[2]))
                if not full:
                    return self._send(404, {"error": "not found"})
                with open(full, "rb") as f:
                    return self._send(200, f.read(), mime)
            return self._send(404, {"error": "not found"})

        def do_HEAD(self):
            return self.do_GET()

        def do_POST(self):
            path = urllib.parse.urlsplit(self.path).path
            if not self._same_origin():
                return self._send(403, {"error": "cross-origin request refused"})
            if "application/json" not in (self.headers.get("Content-Type") or ""):
                return self._send(415, {"error": "send application/json"})
            body = self._json_body()
            if body is None:
                return self._send(400, {"error": "bad JSON body"})
            if path == "/login":
                if not auth.required:
                    return self._send(200, {"ok": True})
                ok, wait = auth.check_passcode(self.client_address[0], body.get("passcode", ""))
                if not ok:
                    if wait:
                        return self._send(429, {"error": "Too many attempts. Try again in %d s." % wait})
                    return self._send(401, {"error": "Wrong passcode"})
                sid, _ = auth.new_session()
                return self._send(200, {"ok": True}, headers={
                    "Set-Cookie": "%s=%s; HttpOnly; SameSite=Strict; Path=/" % (COOKIE, sid)})
            ok, csrf = self._authed()
            if not ok:
                return self._send(401, {"error": "passcode required"})
            if auth.required:
                given = self.headers.get("X-CSRF-Token", "")
                if not hmac.compare_digest(given.encode(), (csrf or "").encode()):
                    return self._send(403, {"error": "bad CSRF token"})
            else:
                # No cookie auth on loopback, but custom header still blocks simple cross-site form posts.
                if self.headers.get("X-Requested-With") != "x-queue":
                    return self._send(403, {"error": "missing X-Requested-With header"})
            item = body.get("id", "")
            if path == "/api/approve":
                code, out = queue.approve(item, body.get("sha256"))
            elif path == "/api/retry-reply":
                code, out = queue.retry_reply(item)
            elif path == "/api/not-now":
                code, out = queue.snooze_item(item)
            elif path == "/api/skip":
                code, out = queue.skip(item)
            elif path == "/api/unskip":
                code, out = queue.unskip(item)
            elif path == "/api/show-now":
                code, out = queue.show_now(item)
            elif path == "/api/note":
                code, out = queue.set_note(body.get("note"))
            else:
                return self._send(404, {"error": "not found"})
            return self._send(code, out)

    return Handler


def build_parser():
    p = argparse.ArgumentParser(prog="x_queue.py", description="Phone approval queue for X carousel drops.")
    p.add_argument("--queue", default="queue", help="folder of drop manifests (default ./queue)")
    p.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1; others need X_QUEUE_PASSCODE)")
    p.add_argument("--port", type=int, default=8765, help="port (default 8765)")
    p.add_argument("--demo", action="store_true", help="simulated X in this process; no token needed; never reaches api.x.com")
    p.add_argument("--demo-fail-reply", action="append", default=[], metavar="ITEM",
                   help="demo only: make the first reply of ITEM fail once (repeatable)")
    p.add_argument("--demo-uncertain-reply", action="append", default=[], metavar="ITEM",
                   help="demo only: make the first reply of ITEM end with no response once, to show the 'check X' state")
    p.add_argument("--snooze-minutes", type=int, default=DEFAULT_SNOOZE_MIN, help="how long Not now hides a post (default 10)")
    p.add_argument("--allow-links", action="store_true", help="allow outbound links in main_text (same as x_drop.py)")
    p.add_argument("--add", metavar="MANIFEST", help="copy a drop manifest and its images into the queue, then exit")
    reply_mode = p.add_mutually_exclusive_group()
    reply_mode.add_argument("--with-reply", dest="with_reply", action="store_true", default=None,
                            help="with --add: queue the manifest's self-reply as enabled")
    reply_mode.add_argument("--no-reply", dest="with_reply", action="store_false",
                            help="with --add: queue only the main post, without a self-reply")
    return p


def add_to_queue(manifest, queue_dir, with_reply=None):
    """Copy a manifest and its images into the queue folder with relative image paths."""
    res = x_drop.validate(manifest, with_reply=with_reply)
    data, _ = x_drop.load_manifest(manifest)
    os.makedirs(queue_dir, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9._-]", "-", os.path.splitext(os.path.basename(manifest))[0]).strip("-.") or "drop"
    item_id = stem
    n = 2
    while os.path.exists(os.path.join(queue_dir, item_id + ".json")):
        item_id = "%s-%d" % (stem, n)
        n += 1
    img_dir = os.path.join(queue_dir, item_id)
    out = dict(data)
    nested = data.get("reply") is not None
    failed_reply = [c["detail"] for c in res["checks"]
                    if not c["ok"] and (nested or with_reply is True) and c["id"].startswith("reply")]
    if failed_reply:
        raise x_drop.DropError("cannot add: " + "; ".join(failed_reply))
    if nested or with_reply is not None:
        if res.get("reply"):
            active = res["reply"]
            out["reply"] = {"enabled": True, "text": active["text"], "images": []}
        else:
            out.pop("reply", None)
        out.pop("reply_text", None)
        if "reply_images" in data:
            out.pop("reply_images", None)
    for key, part in (("main_images", "main"), ("reply_images", "reply")):
        imgs = (res.get(part) or {}).get("images") or []
        rels = []
        for i, im in enumerate(imgs, 1):
            if not im.get("format") or not os.path.isfile(im.get("path", "")):
                raise x_drop.DropError("cannot add: %s image missing or invalid: %s" % (part, im.get("rel")))
            os.makedirs(img_dir, exist_ok=True)
            ext = ".png" if im["format"] == "PNG" else ".jpg"
            name = "%s_%02d%s" % ("main" if part == "main" else "reply", i, ext)
            shutil.copyfile(im["path"], os.path.join(img_dir, name))
            rels.append(item_id + "/" + name)
        if part == "reply" and (nested or with_reply is not None):
            if "reply" in out:
                out["reply"]["images"] = rels
        elif key in data or rels:
            out[key] = rels
    atomic_write_json(os.path.join(queue_dir, item_id + ".json"), out)
    return item_id


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.with_reply is not None and not args.add:
        print("ERROR: --with-reply and --no-reply are used with --add", file=sys.stderr)
        return 2
    if args.add:
        try:
            item_id = add_to_queue(args.add, args.queue, with_reply=args.with_reply)
        except x_drop.DropError as e:
            print("ERROR: %s" % e, file=sys.stderr)
            return 1
        print("added %s to %s" % (item_id, args.queue))
        return 0
    if (args.demo_fail_reply or args.demo_uncertain_reply) and not args.demo:
        print("ERROR: --demo-fail-reply only works with --demo", file=sys.stderr)
        return 2
    passcode = os.environ.get(PASSCODE_ENV, "")
    if not is_loopback(args.host):
        if not passcode:
            print("ERROR: binding to %s requires a passcode in %s" % (args.host, PASSCODE_ENV), file=sys.stderr)
            return 2
        if len(passcode) < 8:
            print("ERROR: %s must be at least 8 characters" % PASSCODE_ENV, file=sys.stderr)
            return 2
    if not args.demo and not os.environ.get(TOKEN_ENV, ""):
        print("NOTE: %s is not set; the queue will show posts but Approve will refuse until it is set." % TOKEN_ENV)
    os.makedirs(os.path.join(args.queue, STATE_DIR), exist_ok=True)
    server_lock = open(os.path.join(args.queue, STATE_DIR, "server.lock"), "a")
    try:
        fcntl.flock(server_lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("ERROR: another x_queue.py is already serving %s; run one server per queue folder" % args.queue,
              file=sys.stderr)
        return 2
    q = Queue(args.queue, demo=args.demo, snooze_min=args.snooze_minutes,
              demo_fail_reply=args.demo_fail_reply,
              demo_uncertain_reply=args.demo_uncertain_reply, allow_links=args.allow_links)
    httpd = ThreadingHTTPServer((args.host, args.port), make_handler(q, Auth(passcode)))
    httpd.daemon_threads = True
    shown = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    print("x-queue %s  mode=%s  queue=%s  http://%s:%d/  (local approval queue; not X Drafts)" % (
        VERSION, "DEMO" if args.demo else "LIVE", args.queue, shown, httpd.server_address[1]), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
