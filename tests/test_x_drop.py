#!/usr/bin/env python3
"""Tests for scripts/x_drop.py. Run: python3 -m unittest discover -s tests -v"""
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.parse
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLI = os.path.join(ROOT, "scripts", "x_drop.py")
EXAMPLE = os.path.join(ROOT, "examples", "playbook01-drop.json")
FAKE_TOKEN = "test-token-not-real-" + "0" * 12


def png_bytes(w=16, h=9):
    def chunk(typ, data):
        return struct.pack(">I", len(data)) + typ + data + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def jpeg_bytes(w=20, h=10):
    # Minimal JPEG header: SOI, APP0, SOF0 with dimensions, EOI.
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof0 = b"\xff\xc0" + struct.pack(">H", 17) + b"\x08" + struct.pack(">HH", h, w) + b"\x03" + b"\x01\x11\x00\x02\x11\x01\x03\x11\x01"
    return b"\xff\xd8" + app0 + sof0 + b"\xff\xd9"


class MockX(BaseHTTPRequestHandler):
    log = []
    media_seq = 1000
    post_seq = 5000
    fail_reply = False

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(n)
        entry = {"path": self.path, "auth": self.headers.get("Authorization"),
                 "ctype": self.headers.get("Content-Type", ""), "body": body}
        MockX.log.append(entry)
        if self.path == "/2/media/upload":
            MockX.media_seq += 1
            resp = {"data": {"id": str(MockX.media_seq), "media_key": "3_%d" % MockX.media_seq}}
            code = 200
        elif self.path == "/2/tweets":
            payload = json.loads(body.decode("utf-8"))
            entry["json"] = payload
            if MockX.fail_reply and "reply" in payload:
                self._send(503, {"title": "Service Unavailable"})
                return
            MockX.post_seq += 1
            resp = {"data": {"id": str(MockX.post_seq), "text": payload.get("text", "")}}
            code = 201
        else:
            resp, code = {"error": "not found"}, 404
        self._send(code, resp)

    def _send(self, code, obj):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="xdrop-test-")
        self.cards = os.path.join(self.tmp, "cards")
        os.makedirs(self.cards)
        for i in range(1, 6):
            with open(os.path.join(self.cards, "card_%02d.png" % i), "wb") as f:
                f.write(png_bytes(160 + i, 100 + i))
        with open(os.path.join(self.cards, "photo.jpg"), "wb") as f:
            f.write(jpeg_bytes(640, 360))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def manifest(self, **over):
        m = {
            "name": "test drop",
            "main_text": "Four cards, zero links in the main post.\n\nRepo in the reply.",
            "main_images": ["cards/card_01.png", "cards/card_02.png", "cards/card_03.png", "cards/card_04.png"],
            "reply_text": "MIT repo: https://github.com/BenFrohman/x-carousel-publisher",
            "reply_images": ["cards/card_05.png"],
        }
        m.update(over)
        p = os.path.join(self.tmp, "drop.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(m, f, ensure_ascii=False)
        return p

    def run_cli(self, *args, env=None):
        e = dict(os.environ)
        e.pop("X_OAUTH2_ACCESS_TOKEN", None)
        if env:
            e.update(env)
        return subprocess.run([sys.executable, CLI] + list(args), cwd=self.tmp, env=e,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


class DryRunTests(Base):
    def test_valid_manifest_dry_run(self):
        p = self.manifest()
        r = self.run_cli(p, "--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("x-drop PASSED: 11/11 checks passed, 0 failed", r.stdout)
        self.assertIn("https://x.com/intent/post?text=", r.stdout)
        self.assertIn("PNG 161x101", r.stdout)

    def test_validate_subcommand_and_json(self):
        p = self.manifest()
        r = self.run_cli("validate", p, "--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["mode"], "validate")
        self.assertTrue(out["ok"])
        self.assertEqual(out["validation"]["main"]["length"], len("Four cards, zero links in the main post.\n\nRepo in the reply."))
        q = urllib.parse.urlparse(out["validation"]["intent_url"])
        self.assertEqual(q.netloc, "x.com")
        self.assertEqual(urllib.parse.parse_qs(q.query)["text"][0], "Four cards, zero links in the main post.\n\nRepo in the reply.")

    def test_default_mode_is_dry_run(self):
        r = self.run_cli(self.manifest())
        self.assertEqual(r.returncode, 0)
        self.assertIn("INTENT LINK", r.stdout)

    def test_shipped_example_passes(self):
        r = self.run_cli(EXAMPLE, "--dry-run", "--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["validation"]["main"]["images"]), 4)
        self.assertEqual(len(out["validation"]["reply"]["images"]), 1)
        self.assertEqual(out["validation"]["main"]["links"], [])

    def test_jpeg_accepted_with_dimensions(self):
        r = self.run_cli(self.manifest(main_images=["cards/photo.jpg"]), "--json")
        self.assertEqual(r.returncode, 0, r.stdout)
        im = json.loads(r.stdout)["validation"]["main"]["images"][0]
        self.assertEqual((im["format"], im["width"], im["height"]), ("JPEG", 640, 360))

    def test_bundle_exports_copy_paste_folder(self):
        p = self.manifest()
        out = os.path.join(self.tmp, "bundle")
        r = self.run_cli(p, "--bundle", out)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        names = sorted(os.listdir(out))
        self.assertEqual(names, ["README.txt", "first_reply.txt", "intent_url.txt", "main_01.png", "main_02.png",
                                 "main_03.png", "main_04.png", "main_post.txt", "reply_01.png"])
        with open(os.path.join(out, "main_post.txt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "Four cards, zero links in the main post.\n\nRepo in the reply.")
        with open(os.path.join(out, "main_01.png"), "rb") as a, open(os.path.join(self.cards, "card_01.png"), "rb") as b:
            self.assertEqual(hashlib.sha256(a.read()).hexdigest(), hashlib.sha256(b.read()).hexdigest())
        with open(os.path.join(out, "README.txt"), encoding="utf-8") as f:
            self.assertIn("Attach main_01.png, main_02.png, main_03.png, main_04.png in order", f.read())


class LintTests(Base):
    def assert_fails(self, r, needle):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(needle, r.stdout)

    def test_outbound_https_link_in_main(self):
        self.assert_fails(self.run_cli(self.manifest(main_text="Repo: https://github.com/x/y"), "--dry-run"), "outbound link(s) in main_text")

    def test_outbound_bare_domain_in_main(self):
        self.assert_fails(self.run_cli(self.manifest(main_text="Repo at github.com/BenFrohman/x today"), "--dry-run"), "github.com/BenFrohman/x")

    def test_allow_links_flag(self):
        r = self.run_cli(self.manifest(main_text="Repo: https://github.com/x/y"), "--dry-run", "--allow-links")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("[WARN] links allowed", r.stdout)

    def test_links_in_reply_are_fine(self):
        r = self.run_cli(self.manifest(reply_text="https://a.example.com https://b.example.org"), "--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_url_counts_as_23(self):
        long_url = "https://example.com/" + "a" * 200
        r = self.run_cli(self.manifest(reply_text=long_url), "--json")
        self.assertEqual(json.loads(r.stdout)["validation"]["reply"]["length"], 23)

    def test_over_280_chars(self):
        self.assert_fails(self.run_cli(self.manifest(main_text="a" * 281), "--dry-run"), "281/280")

    def test_exactly_280_chars_ok(self):
        r = self.run_cli(self.manifest(main_text="a" * 280), "--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_cjk_weighted_double(self):
        self.assert_fails(self.run_cli(self.manifest(main_text="漢" * 141), "--dry-run"), "282/280")

    def test_reply_over_280(self):
        self.assert_fails(self.run_cli(self.manifest(reply_text="b" * 281), "--dry-run"), "reply_text is 281/280")

    def test_more_than_4_images(self):
        imgs = ["cards/card_0%d.png" % i for i in range(1, 6)]
        self.assert_fails(self.run_cli(self.manifest(main_images=imgs), "--dry-run"), "5 images; X allows at most 4")

    def test_missing_image(self):
        self.assert_fails(self.run_cli(self.manifest(reply_images=["cards/nope.png"]), "--dry-run"), "missing image: cards/nope.png")

    def test_bad_image_header(self):
        with open(os.path.join(self.cards, "fake.png"), "wb") as f:
            f.write(b"GIF89a not really a png")
        self.assert_fails(self.run_cli(self.manifest(main_images=["cards/fake.png"]), "--dry-run"), "not a PNG or JPEG")

    def test_image_over_5mib(self):
        big = os.path.join(self.cards, "big.png")
        with open(big, "wb") as f:
            f.write(png_bytes())
            f.write(b"\x00" * (5 * 1024 * 1024))
        self.assert_fails(self.run_cli(self.manifest(main_images=["cards/big.png"]), "--dry-run"), "larger than 5 MiB")

    def test_hashtag_spam(self):
        self.assert_fails(self.run_cli(self.manifest(main_text="drop #ai #agents #build"), "--dry-run"), "3 hashtag(s) in main_text")

    def test_two_hashtags_ok(self):
        r = self.run_cli(self.manifest(main_text="drop #ai #agents"), "--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_missing_main_text(self):
        p = self.manifest()
        with open(p, encoding="utf-8") as f:
            m = json.load(f)
        del m["main_text"]
        with open(p, "w", encoding="utf-8") as f:
            json.dump(m, f)
        self.assert_fails(self.run_cli(p, "--dry-run"), "main_text is required")

    def test_invalid_json(self):
        p = os.path.join(self.tmp, "bad.json")
        with open(p, "w") as f:
            f.write("{not json")
        self.assert_fails(self.run_cli(p, "--dry-run"), "not valid JSON")

    def test_missing_manifest(self):
        self.assert_fails(self.run_cli(os.path.join(self.tmp, "absent.json")), "manifest not found")

    def test_usage_error_exit_2(self):
        r = self.run_cli()
        self.assertEqual(r.returncode, 2)


class PublishTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), MockX)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        super().setUp()
        MockX.log = []
        MockX.fail_reply = False

    def test_refuses_publish_without_confirm(self):
        p = self.manifest()
        r = self.run_cli(p, "--publish", "--api-base", self.base, env={"X_OAUTH2_ACCESS_TOKEN": FAKE_TOKEN})
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("refusing to publish without --confirm", r.stdout)
        self.assertEqual(MockX.log, [])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "drop-receipt.json")))

    def test_refuses_publish_when_lint_fails_even_with_confirm(self):
        p = self.manifest(main_text="see https://example.com")
        r = self.run_cli(p, "--publish", "--confirm", "--api-base", self.base, env={"X_OAUTH2_ACCESS_TOKEN": FAKE_TOKEN})
        self.assertEqual(r.returncode, 1)
        self.assertIn("manifest failed validation", r.stdout)
        self.assertEqual(MockX.log, [])

    def test_refuses_publish_without_token(self):
        p = self.manifest()
        receipt = os.path.join(self.tmp, "r.json")
        r = self.run_cli(p, "--publish", "--confirm", "--api-base", self.base, "--receipt", receipt)
        self.assertEqual(r.returncode, 1)
        self.assertIn("X_OAUTH2_ACCESS_TOKEN is not set", r.stdout)
        self.assertEqual(MockX.log, [])

    def test_end_to_end_publish_chain(self):
        p = self.manifest()
        receipt_path = os.path.join(self.tmp, "drop-receipt.json")
        r = self.run_cli(p, "--publish", "--confirm", "--api-base", self.base, "--receipt", receipt_path,
                         "--json", env={"X_OAUTH2_ACCESS_TOKEN": FAKE_TOKEN})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn(FAKE_TOKEN, r.stdout + r.stderr)

        paths = [e["path"] for e in MockX.log]
        self.assertEqual(paths, ["/2/media/upload"] * 4 + ["/2/tweets", "/2/media/upload", "/2/tweets"])
        for e in MockX.log:
            self.assertEqual(e["auth"], "Bearer " + FAKE_TOKEN)
        for e in MockX.log[:4] + [MockX.log[5]]:
            self.assertTrue(e["ctype"].startswith("multipart/form-data; boundary="))
            self.assertIn(b'name="media_category"\r\n\r\ntweet_image', e["body"])
            self.assertIn(b"\x89PNG\r\n\x1a\n", e["body"])
        # Uploaded bytes match the source cards in order.
        for e, name in zip(MockX.log[:4], ["card_01.png", "card_02.png", "card_03.png", "card_04.png"]):
            with open(os.path.join(self.cards, name), "rb") as f:
                self.assertIn(f.read(), e["body"])
        with open(os.path.join(self.cards, "card_05.png"), "rb") as f:
            self.assertIn(f.read(), MockX.log[5]["body"])

        main = MockX.log[4]["json"]
        self.assertEqual(main["text"], "Four cards, zero links in the main post.\n\nRepo in the reply.")
        self.assertEqual(main["media"]["media_ids"], ["1001", "1002", "1003", "1004"])
        self.assertNotIn("reply", main)
        reply = MockX.log[6]["json"]
        self.assertEqual(reply["text"], "MIT repo: https://github.com/BenFrohman/x-carousel-publisher")
        self.assertEqual(reply["media"]["media_ids"], ["1005"])
        self.assertEqual(reply["reply"], {"in_reply_to_tweet_id": "5001"})

        with open(receipt_path, encoding="utf-8") as f:
            raw = f.read()
        self.assertNotIn(FAKE_TOKEN, raw)
        rc = json.loads(raw)
        self.assertTrue(rc["ok"])
        self.assertEqual(rc["main"], {"id": "5001", "url": "https://x.com/i/status/5001", "media_ids": ["1001", "1002", "1003", "1004"]})
        self.assertEqual(rc["reply"]["id"], "5002")
        self.assertEqual(rc["reply"]["in_reply_to_tweet_id"], "5001")
        self.assertEqual(rc["reply"]["url"], "https://x.com/i/status/5002")
        stamp = rc.pop("receipt_sha256")
        blob = json.dumps(rc, indent=2, ensure_ascii=False, sort_keys=True)
        self.assertEqual(stamp, hashlib.sha256(blob.encode("utf-8")).hexdigest())
        out = json.loads(r.stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(out["receipt"]["reply"]["in_reply_to_tweet_id"], "5001")

    def test_reply_failure_reports_live_main_post(self):
        MockX.fail_reply = True
        p = self.manifest()
        receipt_path = os.path.join(self.tmp, "drop-receipt.json")
        r = self.run_cli(p, "--publish", "--confirm", "--api-base", self.base, "--receipt", receipt_path,
                         env={"X_OAUTH2_ACCESS_TOKEN": FAKE_TOKEN})
        self.assertEqual(r.returncode, 1)
        with open(receipt_path, encoding="utf-8") as f:
            rc = json.load(f)
        self.assertFalse(rc["ok"])
        self.assertRegex(rc["main"]["id"], r"^\d+$")
        self.assertIsNone(rc["reply"])
        self.assertIn("post the first reply by hand", rc["error"])

    def test_main_only_manifest_posts_once(self):
        p = self.manifest(reply_text=None, reply_images=None)
        r = self.run_cli(p, "--publish", "--confirm", "--api-base", self.base,
                         "--receipt", os.path.join(self.tmp, "r.json"), env={"X_OAUTH2_ACCESS_TOKEN": FAKE_TOKEN})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([e["path"] for e in MockX.log], ["/2/media/upload"] * 4 + ["/2/tweets"])


if __name__ == "__main__":
    unittest.main()
