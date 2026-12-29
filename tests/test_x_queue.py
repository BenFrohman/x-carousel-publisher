#!/usr/bin/env python3
"""Tests for scripts/x_queue.py (phone approval queue).

Run: python3 -m unittest discover -s tests -v

Live-mode tests talk to a local mock of the X API v2 on 127.0.0.1 (never api.x.com), and the real
X_OAUTH2_ACCESS_TOKEN is removed from the environment before anything starts.
"""
import datetime
import http.client
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ.pop("X_OAUTH2_ACCESS_TOKEN", None)
os.environ.pop("X_QUEUE_PASSCODE", None)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "scripts")
CLI = os.path.join(SCRIPTS, "x_drop.py")
sys.path.insert(0, SCRIPTS)
import x_drop  # noqa: E402
import x_queue  # noqa: E402

FAKE_TOKEN = "queue-test-token-not-real-" + "7" * 10
PASSCODE = "correct-horse-queue"


def png_bytes(w=16, h=9):
    def chunk(typ, data):
        return struct.pack(">I", len(data)) + typ + data + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class MockX(BaseHTTPRequestHandler):
    """Local mock of POST /2/media/upload and POST /2/tweets with scriptable failures."""
    log = []
    media_seq = 1000
    post_seq = 5000
    # behaviour for the next main / reply create: None, an int HTTP status, "drop" (close without reply), "hang"
    main_behavior = None
    reply_behavior = None
    reply_upload_status = None

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(n)
        entry = {"path": self.path, "auth": self.headers.get("Authorization")}
        MockX.log.append(entry)
        if self.path == "/2/media/upload":
            if MockX.reply_upload_status and MockX.main_posted:
                return self._send(MockX.reply_upload_status, {"title": "nope"})
            MockX.media_seq += 1
            return self._send(200, {"data": {"id": str(MockX.media_seq)}})
        if self.path == "/2/tweets":
            payload = json.loads(body.decode("utf-8"))
            entry["json"] = payload
            is_reply = "reply" in payload
            beh = MockX.reply_behavior if is_reply else MockX.main_behavior
            if beh == "drop":
                self.close_connection = True
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                return
            if beh == "hang":
                time.sleep(3)
                return
            if isinstance(beh, int):
                return self._send(beh, {"title": "mock error %d" % beh})
            MockX.post_seq += 1
            if not is_reply:
                MockX.main_posted = True
            return self._send(201, {"data": {"id": str(MockX.post_seq), "text": payload.get("text", "")}})
        return self._send(404, {"error": "not found"})

    def _send(self, code, obj):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def tweet_calls(reply=None):
    out = [e for e in MockX.log if e["path"] == "/2/tweets"]
    if reply is None:
        return out
    return [e for e in out if ("reply" in e.get("json", {})) == reply]


class QueueBase(unittest.TestCase):
    demo = False
    passcode = None

    def setUp(self):
        MockX.log = []
        MockX.main_behavior = None
        MockX.reply_behavior = None
        MockX.reply_upload_status = None
        MockX.main_posted = False
        self.tmp = tempfile.mkdtemp(prefix="xqueue-test-")
        self.qdir = os.path.join(self.tmp, "queue")
        os.makedirs(os.path.join(self.qdir, "cards"))
        for i in range(1, 6):
            with open(os.path.join(self.qdir, "cards", "card_%02d.png" % i), "wb") as f:
                f.write(png_bytes(160 + i, 100 + i))
        self.mock = ThreadingHTTPServer(("127.0.0.1", 0), MockX)
        threading.Thread(target=self.mock.serve_forever, daemon=True).start()
        self.api_base = "http://127.0.0.1:%d" % self.mock.server_address[1]
        self.saved_token = os.environ.pop("X_OAUTH2_ACCESS_TOKEN", None)
        if not self.demo:
            os.environ["X_OAUTH2_ACCESS_TOKEN"] = FAKE_TOKEN
        self.servers = []
        self.start_server()

    def tearDown(self):
        for s in self.servers:
            s.shutdown()
            s.server_close()
        self.mock.shutdown()
        self.mock.server_close()
        os.environ.pop("X_OAUTH2_ACCESS_TOKEN", None)
        if self.saved_token is not None:
            os.environ["X_OAUTH2_ACCESS_TOKEN"] = self.saved_token
        shutil.rmtree(self.tmp, ignore_errors=True)

    def start_server(self, passcode=None, **kw):
        q = x_queue.Queue(self.qdir, demo=self.demo, api_base=self.api_base, snooze_min=10, **kw)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), x_queue.make_handler(q, x_queue.Auth(passcode or self.passcode)))
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.servers.append(srv)
        self.queue = q
        self.port = srv.server_address[1]
        return srv

    def stop_servers(self):
        for s in self.servers:
            s.shutdown()
            s.server_close()
        self.servers = []

    def add(self, item_id, **over):
        m = {
            "name": "Drop " + item_id,
            "main_text": "Four cards, zero links in the main post.\n\nRepo in the reply.",
            "main_images": ["cards/card_01.png", "cards/card_02.png", "cards/card_03.png", "cards/card_04.png"],
            "reply_text": "MIT repo: https://github.com/BenFrohman/x-carousel-publisher",
            "reply_images": ["cards/card_05.png"],
        }
        m.update(over)
        m = {k: v for k, v in m.items() if v is not None}
        with open(os.path.join(self.qdir, item_id + ".json"), "w", encoding="utf-8") as f:
            json.dump(m, f, ensure_ascii=False)
        return m

    def req(self, method, path, body=None, headers=None, port=None):
        c = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=10)
        h = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            h.setdefault("Content-Type", "application/json")
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, r, raw

    def state(self):
        code, r, raw = self.req("GET", "/api/state")
        self.assertEqual(code, 200, raw)
        return json.loads(raw)

    def item(self, item_id):
        for v in self.state()["items"]:
            if v["id"] == item_id:
                return v
        raise AssertionError("no item " + item_id)

    def post(self, path, body, headers=None):
        h = {"X-Requested-With": "x-queue"}
        h.update(headers or {})
        code, r, raw = self.req("POST", path, body, h)
        try:
            return code, json.loads(raw)
        except ValueError:
            return code, raw

    def approve(self, item_id):
        return self.post("/api/approve", {"id": item_id, "sha256": self.item(item_id)["sha256"]})

    def wait_done(self, item_id, timeout=8):
        end = time.time() + timeout
        while time.time() < end:
            v = self.item(item_id)
            if v["status"] != "publishing":
                return v
            time.sleep(0.05)
        raise AssertionError("still publishing: %r" % self.item(item_id))


class ApprovalTests(QueueBase):
    def test_nothing_posts_until_approve(self):
        self.add("a")
        s = self.state()
        self.assertEqual(s["popup"], "a")
        time.sleep(0.3)
        self.assertEqual(MockX.log, [])
        self.assertEqual(self.item("a")["status"], "pending")

    def test_approve_posts_main_then_reply_once(self):
        self.add("a")
        code, out = self.approve("a")
        self.assertEqual(code, 202, out)
        v = self.wait_done("a")
        self.assertEqual(v["status"], "posted", v)
        self.assertEqual([e["path"] for e in MockX.log],
                         ["/2/media/upload"] * 4 + ["/2/tweets", "/2/media/upload", "/2/tweets"])
        calls = tweet_calls()
        self.assertEqual(calls[1]["json"]["reply"]["in_reply_to_tweet_id"], v["main"]["id"])
        self.assertEqual(len(calls[0]["json"]["media"]["media_ids"]), 4)
        self.assertTrue(all(e["auth"] == "Bearer " + FAKE_TOKEN for e in MockX.log))
        with open(os.path.join(self.qdir, ".queue-state", "a.receipt.json"), encoding="utf-8") as f:
            rc = json.load(f)
        self.assertTrue(rc["ok"])
        self.assertEqual(rc["reply"]["in_reply_to_tweet_id"], rc["main"]["id"])

    def test_double_tap_and_concurrent_approves_post_once(self):
        self.add("a")
        sha = self.item("a")["sha256"]
        results = []

        def go():
            results.append(self.post("/api/approve", {"id": "a", "sha256": sha}))
        ts = [threading.Thread(target=go) for _ in range(8)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.wait_done("a")
        for _ in range(3):  # later taps / reloads re-sending approve
            self.post("/api/approve", {"id": "a", "sha256": sha})
        time.sleep(0.3)
        self.assertEqual(len(tweet_calls(reply=False)), 1)
        self.assertEqual(len(tweet_calls(reply=True)), 1)
        self.assertEqual(sum(1 for c, o in results if c == 202), 1)

    def test_restart_after_posted_does_not_repost(self):
        self.add("a")
        self.approve("a")
        self.wait_done("a")
        self.stop_servers()
        self.start_server()
        self.assertEqual(self.item("a")["status"], "posted")
        self.approve("a")
        time.sleep(0.3)
        self.assertEqual(len(tweet_calls()), 2)

    def _write_state(self, item_id, st):
        os.makedirs(os.path.join(self.qdir, ".queue-state"), exist_ok=True)
        with open(os.path.join(self.qdir, ".queue-state", item_id + ".state.json"), "w") as f:
            json.dump(st, f)

    def test_restart_mid_main_send_is_uncertain_and_never_retried(self):
        self.add("a")
        self.stop_servers()
        self._write_state("a", {"status": "publishing", "phase": "main_sending", "main": None})
        self.start_server()
        v = self.item("a")
        self.assertEqual((v["status"], v["failure"]), ("failed", "uncertain"))
        self.assertIn("Check X before retrying", v["error"])
        self.approve("a")
        self.post("/api/retry-reply", {"id": "a"})
        time.sleep(0.3)
        self.assertEqual(MockX.log, [])

    def test_restart_during_upload_returns_to_pending_without_posting(self):
        self.add("a")
        self.stop_servers()
        self._write_state("a", {"status": "publishing", "phase": "main_upload", "main": None})
        self.start_server()
        self.assertEqual(self.item("a")["status"], "pending")
        self.assertEqual(MockX.log, [])

    def test_restart_while_sending_reply_is_reply_uncertain(self):
        self.add("a")
        self.stop_servers()
        self._write_state("a", {"status": "publishing", "phase": "reply_sending",
                               "main": {"id": "42", "url": "https://x.com/i/status/42", "media_ids": []}})
        self.start_server()
        v = self.item("a")
        self.assertEqual(v["failure"], "reply_uncertain")
        self.assertIn("Check X before retrying", v["error"])
        self.post("/api/retry-reply", {"id": "a"})
        time.sleep(0.3)
        self.assertEqual(MockX.log, [])

    def test_restart_after_main_before_reply_offers_reply_retry_only(self):
        self.add("a")
        self.stop_servers()
        self._write_state("a", {"status": "publishing", "phase": "main_posted",
                               "main": {"id": "42", "url": "https://x.com/i/status/42", "media_ids": []}})
        self.start_server()
        v = self.item("a")
        self.assertEqual(v["failure"], "reply_failed")
        code, _ = self.post("/api/retry-reply", {"id": "a"})
        self.assertEqual(code, 202)
        v = self.wait_done("a")
        self.assertEqual(v["status"], "posted")
        self.assertEqual(len(tweet_calls(reply=False)), 0)
        self.assertEqual(tweet_calls(reply=True)[0]["json"]["reply"]["in_reply_to_tweet_id"], "42")

    def test_timeout_after_sending_main_is_uncertain(self):
        self.add("a")
        MockX.main_behavior = "drop"
        self.approve("a")
        v = self.wait_done("a")
        self.assertEqual((v["status"], v["failure"]), ("failed", "uncertain"), v)
        self.assertIn("Check X before retrying", v["error"])
        MockX.main_behavior = None
        self.approve("a")
        time.sleep(0.3)
        self.assertEqual(len(tweet_calls()), 1)

    def test_main_5xx_is_uncertain_but_4xx_is_safe_to_approve_again(self):
        self.add("a")
        MockX.main_behavior = 503
        self.approve("a")
        self.assertEqual(self.wait_done("a")["failure"], "uncertain")
        self.add("b")
        MockX.main_behavior = 400
        self.approve("b")
        v = self.wait_done("b")
        self.assertEqual(v["status"], "pending")
        self.assertIn("Nothing was posted", v["error"])

    def test_expired_token_gives_clear_error_and_nothing_posted(self):
        self.add("a")
        MockX.main_behavior = 401
        self.approve("a")
        v = self.wait_done("a")
        self.assertEqual(v["status"], "pending")
        self.assertIn("expired", v["error"])
        self.assertIn("X_OAUTH2_ACCESS_TOKEN", v["error"])

    def test_missing_token_refuses_approve(self):
        self.add("a")
        os.environ.pop("X_OAUTH2_ACCESS_TOKEN", None)
        code, out = self.approve("a")
        self.assertEqual(code, 409)
        self.assertIn("not set", out["error"])
        self.assertEqual(MockX.log, [])

    def test_reply_definite_failure_then_retry_reply_only(self):
        self.add("a")
        MockX.reply_behavior = 403
        self.approve("a")
        v = self.wait_done("a")
        self.assertEqual((v["status"], v["failure"]), ("failed", "reply_failed"), v)
        self.assertIn("main post is live", v["error"])
        self.assertTrue(v["main"]["url"].startswith("https://x.com/i/status/"))
        # approving again must not repost the main post
        self.approve("a")
        MockX.reply_behavior = None
        code, _ = self.post("/api/retry-reply", {"id": "a"})
        self.assertEqual(code, 202)
        code2, _ = self.post("/api/retry-reply", {"id": "a"})  # double tap on retry
        v = self.wait_done("a")
        self.assertEqual(v["status"], "posted")
        self.assertEqual(len(tweet_calls(reply=False)), 1)
        self.assertEqual(len(tweet_calls(reply=True)), 2)  # one failed, one succeeded

    def test_reply_timeout_is_reply_uncertain_no_retry(self):
        self.add("a")
        MockX.reply_behavior = "drop"
        self.approve("a")
        v = self.wait_done("a")
        self.assertEqual(v["failure"], "reply_uncertain", v)
        self.assertIn("Check X before retrying", v["error"])
        MockX.reply_behavior = None
        self.post("/api/retry-reply", {"id": "a"})
        time.sleep(0.3)
        self.assertEqual(len(tweet_calls(reply=True)), 1)

    def test_lint_failure_shows_why_and_cannot_be_approved(self):
        self.add("bad", main_text="Read https://example.com now")
        v = self.item("bad")
        self.assertFalse(v["lint_ok"])
        self.assertTrue(any("outbound link" in e for e in v["errors"]))
        self.assertFalse(v["due"])
        code, out = self.approve("bad")
        self.assertEqual(code, 409)
        self.assertEqual(MockX.log, [])

    def test_changed_manifest_since_shown_is_refused(self):
        self.add("a")
        code, out = self.post("/api/approve", {"id": "a", "sha256": "0" * 64})
        self.assertEqual(code, 409)
        self.assertEqual(MockX.log, [])

    def test_ready_at_only_prompts_when_due_and_never_posts(self):
        future = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2)).isoformat()
        past = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=1)).isoformat()
        self.add("later", ready_at=future)
        s = self.state()
        self.assertIsNone(s["popup"])
        v = self.item("later")
        self.assertTrue(v["waiting"])
        self.assertFalse(v["due"])
        self.add("now", ready_at=past)
        self.assertEqual(self.state()["popup"], "now")
        time.sleep(0.2)
        self.assertEqual(MockX.log, [])

    def test_bad_ready_at_fails_lint(self):
        self.add("a", ready_at="tomorrow-ish")
        v = self.item("a")
        self.assertFalse(v["lint_ok"])
        self.assertTrue(any("ready_at" in e for e in v["errors"]))

    def test_not_now_snoozes_and_skip(self):
        self.add("a")
        self.add("b")
        self.assertEqual(self.state()["popup"], "a")
        self.post("/api/not-now", {"id": "a"})
        v = self.item("a")
        self.assertIsNotNone(v["snoozed_until"])
        self.assertFalse(v["due"])
        self.assertEqual(self.state()["popup"], "b")
        self.post("/api/skip", {"id": "b"})
        self.assertEqual(self.item("b")["status"], "skipped")
        self.assertIsNone(self.state()["popup"])
        self.post("/api/unskip", {"id": "b"})
        self.assertEqual(self.state()["popup"], "b")
        self.assertEqual(MockX.log, [])
        # snooze survives restart (state on disk)
        self.stop_servers()
        self.start_server()
        self.assertIsNotNone(self.item("a")["snoozed_until"])

    def test_note_saved_and_restored(self):
        self.post("/api/note", {"note": "half-written <b>note</b>"})
        self.stop_servers()
        self.start_server()
        self.assertEqual(self.state()["ui"]["note"], "half-written <b>note</b>")

    def test_images_served_without_path_traversal(self):
        self.add("a")
        code, r, raw = self.req("GET", "/img/a/main/0")
        self.assertEqual(code, 200)
        self.assertEqual(r.getheader("Content-Type"), "image/png")
        for p in ["/img/a/main/9", "/img/a/other/0", "/img/../a/main/0", "/img/a/main/../../x_queue.py",
                  "/img/%2e%2e/main/0", "/img/a/main/-1", "/scripts/x_queue.py", "/.queue-state/ui.json"]:
            code, r, raw = self.req("GET", p)
            self.assertEqual(code, 404, p)
        # a manifest pointing outside the queue folder is a lint failure and is never served
        outside = os.path.join(self.tmp, "outside.png")
        with open(outside, "wb") as f:
            f.write(png_bytes())
        self.add("esc", main_images=[outside, "../outside.png"])
        self.assertFalse(self.item("esc")["lint_ok"])
        code, r, raw = self.req("GET", "/img/esc/main/0")
        self.assertEqual(code, 404)

    def test_csrf_protection_on_state_changes(self):
        self.add("a")
        code, r, raw = self.req("POST", "/api/approve", {"id": "a"}, {"Content-Type": "application/json"})
        self.assertEqual(code, 403)
        code, r, raw = self.req("POST", "/api/approve", {"id": "a"},
                                {"Content-Type": "application/json", "X-Requested-With": "x-queue",
                                 "Origin": "http://evil.example"})
        self.assertEqual(code, 403)
        code, r, raw = self.req("POST", "/api/approve", "id=a", {"Content-Type": "application/x-www-form-urlencoded",
                                                              "X-Requested-With": "x-queue"})
        self.assertEqual(code, 415)
        time.sleep(0.2)
        self.assertEqual(MockX.log, [])

    def test_user_text_is_rendered_as_text_only(self):
        self.add("a", main_text="<script>alert(1)</script> <img src=x onerror=alert(2)>")
        code, r, raw = self.req("GET", "/")
        page = raw.decode("utf-8")
        self.assertNotIn("innerHTML", page)
        self.assertNotIn("insertAdjacentHTML", page)
        self.assertNotIn("document.write", page)
        self.assertIn("textContent", page)
        self.assertIn("script-src 'self'", r.getheader("Content-Security-Policy"))
        self.assertIn("<script>", self.item("a")["main_text"])  # delivered as JSON data, not markup

    def test_token_never_reaches_browser_or_disk_files(self):
        self.add("a")
        self.approve("a")
        self.wait_done("a")
        blobs = [self.req("GET", "/api/state")[2], self.req("GET", "/")[2]]
        for root, _, files in os.walk(self.qdir):
            for fn in files:
                with open(os.path.join(root, fn), "rb") as f:
                    blobs.append(f.read())
        for b in blobs:
            self.assertNotIn(FAKE_TOKEN.encode(), b)

    def test_second_server_on_same_queue_refused(self):
        env = dict(os.environ)
        p1 = subprocess.Popen([sys.executable, os.path.join(SCRIPTS, "x_queue.py"), "--queue", self.qdir,
                               "--port", "0", "--demo"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            line = p1.stdout.readline()
            self.assertIn("mode=DEMO", line)
            p2 = subprocess.run([sys.executable, os.path.join(SCRIPTS, "x_queue.py"), "--queue", self.qdir,
                                 "--port", "0", "--demo"], env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(p2.returncode, 2)
            self.assertIn("already serving", p2.stderr)
        finally:
            p1.terminate()
            p1.wait(10)
            p1.stdout.close()
            p1.stderr.close()

    def test_non_loopback_bind_requires_passcode(self):
        env = dict(os.environ)
        env.pop("X_QUEUE_PASSCODE", None)
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "x_queue.py"), "--queue", self.qdir,
                            "--host", "0.0.0.0", "--port", "0", "--demo"], env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 2)
        self.assertIn("X_QUEUE_PASSCODE", r.stderr)
        env["X_QUEUE_PASSCODE"] = "short"
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "x_queue.py"), "--queue", self.qdir,
                            "--host", "0.0.0.0", "--port", "0", "--demo"], env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 2)

    def test_add_copies_manifest_and_images_into_queue(self):
        src = os.path.join(self.tmp, "src")
        shutil.copytree(os.path.join(ROOT, "examples"), src)
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "x_queue.py"), "--queue", self.qdir,
                            "--add", os.path.join(src, "playbook01-optional-reply.json"), "--with-reply"],
                           capture_output=True, text=True, timeout=20)
        opt = self.item("playbook01-optional-reply")
        self.assertTrue(opt["lint_ok"], opt["errors"])
        self.assertTrue(opt["has_reply"])
        self.assertEqual(self.req("GET", "/img/playbook01-optional-reply/reply/0")[0], 200)
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "x_queue.py"), "--queue", self.qdir,
                            "--add", os.path.join(src, "playbook01-drop.json")], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stderr)
        v = self.item("playbook01-drop")
        self.assertTrue(v["lint_ok"], v["errors"])
        self.assertEqual(len(v["main_images"]), 4)
        self.assertFalse(v["has_reply"])
        self.assertEqual(self.req("GET", "/img/playbook01-drop/reply/0")[0], 404)


class PasscodeTests(QueueBase):
    passcode = PASSCODE

    def login(self, pc):
        return self.req("POST", "/login", {"passcode": pc}, {"Content-Type": "application/json"})

    def test_passcode_cookie_and_csrf(self):
        self.add("a")
        code, r, raw = self.req("GET", "/")
        self.assertIn(b"Passcode", raw)
        self.assertEqual(self.req("GET", "/api/state")[0], 401)
        self.assertEqual(self.login("wrong")[0], 401)
        code, r, raw = self.login(PASSCODE)
        self.assertEqual(code, 200)
        sc = r.getheader("Set-Cookie")
        self.assertIn("HttpOnly", sc)
        self.assertIn("SameSite=Strict", sc)
        cookie = sc.split(";")[0]
        code, r, raw = self.req("GET", "/api/state", headers={"Cookie": cookie})
        self.assertEqual(code, 200)
        csrf = json.loads(raw)["csrf"]
        self.assertNotIn(PASSCODE, raw.decode())
        h = {"Cookie": cookie, "Content-Type": "application/json", "X-Requested-With": "x-queue"}
        self.assertEqual(self.req("POST", "/api/skip", {"id": "a"}, h)[0], 403)  # no CSRF token
        self.assertEqual(self.req("POST", "/api/skip", {"id": "a"}, dict(h, **{"X-CSRF-Token": "nope"}))[0], 403)
        self.assertEqual(self.item_with_cookie(cookie, "a")["status"], "pending")
        self.assertEqual(self.req("POST", "/api/skip", {"id": "a"}, dict(h, **{"X-CSRF-Token": csrf}))[0], 200)
        self.assertEqual(self.item_with_cookie(cookie, "a")["status"], "skipped")
        self.assertEqual(self.req("GET", "/img/a/main/0")[0], 401)

    def item_with_cookie(self, cookie, item_id):
        raw = self.req("GET", "/api/state", headers={"Cookie": cookie})[2]
        return [v for v in json.loads(raw)["items"] if v["id"] == item_id][0]

    def test_login_throttled_after_failures(self):
        codes = [self.login("bad-%d" % i)[0] for i in range(5)]
        self.assertEqual(codes, [401] * 4 + [429])
        self.assertEqual(self.login(PASSCODE)[0], 429)  # locked out even with the right passcode


class DemoTests(QueueBase):
    demo = True

    def test_demo_works_without_token_and_never_targets_x(self):
        self.assertNotIn("X_OAUTH2_ACCESS_TOKEN", os.environ)
        self.add("a")
        s = self.state()
        self.assertEqual(s["mode"], "demo")
        self.assertTrue(s["token_set"])
        self.approve("a")
        v = self.wait_done("a")
        self.assertEqual(v["status"], "posted", v)
        self.assertEqual(MockX.log, [])
        self.assertEqual(self.queue.demo_x.api_base, "demo://simulated-x")
        self.assertEqual(len(self.queue.demo_x.timeline), 2)

    def test_demo_reply_failure_and_retry(self):
        self.stop_servers()
        self.start_server(demo_fail_reply=["a"])
        self.add("a")
        self.approve("a")
        v = self.wait_done("a")
        self.assertEqual(v["failure"], "reply_failed", v)
        self.post("/api/retry-reply", {"id": "a"})
        self.assertEqual(self.wait_done("a")["status"], "posted")
        tl = self.queue.demo_x.timeline
        self.assertEqual(len([t for t in tl if t["reply_to"] is None]), 1)

    def test_demo_page_is_labelled(self):
        page = self.req("GET", "/")[2].decode()
        self.assertIn("DEMO MODE", page)


if __name__ == "__main__":
    unittest.main()
