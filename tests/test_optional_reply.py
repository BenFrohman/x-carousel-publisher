#!/usr/bin/env python3
"""The self-reply is off by default; legacy manifests that include one still work."""
import json
import os
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_x_drop as td  # noqa: E402

ROOT = td.ROOT
EXAMPLE = td.EXAMPLE
FAKE_TOKEN = td.FAKE_TOKEN
MockX = td.MockX


class Base(td.Base):
    pass

sys.path.insert(0, os.path.join(ROOT, "scripts"))
import x_drop  # noqa: E402
import x_queue  # noqa: E402

OPTIONAL = os.path.join(ROOT, "examples", "playbook01-optional-reply.json")
QUEUE_CLI = os.path.join(ROOT, "scripts", "x_queue.py")


def write(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


def read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class OptionalReplyTests(Base):
    def plain(self, **extra):
        p = os.path.join(self.tmp, "plain.json")
        m = {"name": "plain", "main_text": "Four cards.\n\nOn GitHub: BenFrohman/x-carousel-publisher",
             "main_images": ["cards/card_01.png", "cards/card_02.png", "cards/card_03.png", "cards/card_04.png"]}
        m.update(extra)
        write(p, m)
        return p

    def validation(self, p, *flags):
        r = self.run_cli("validate", p, "--json", *flags)
        return r, json.loads(r.stdout)["validation"]

    def test_shipped_example_is_one_post_ending_in_repo_name(self):
        r, v = self.validation(EXAMPLE)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIsNone(v["reply"])
        self.assertEqual(v["main"]["links"], [])
        self.assertTrue(v["main"]["text"].endswith("On GitHub: BenFrohman/token-budget-autopilot"))

    def test_plain_repo_name_is_not_a_link(self):
        r, v = self.validation(self.plain())
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(v["main"]["links"], [])
        self.assertIsNone(v["reply"])
        dry = self.run_cli(self.plain(), "--dry-run")
        self.assertIn("FIRST REPLY: none", dry.stdout)

    def test_link_error_suggests_plain_repo_name(self):
        p = self.plain(main_text="https://github.com/BenFrohman/x-carousel-publisher")
        r, v = self.validation(p)
        self.assertEqual(r.returncode, 1)
        self.assertIn("use the plain repo name as owner/repo", " ".join(v["errors"]))

    def test_reply_block_is_off_unless_enabled(self):
        for block in ({"text": "More here."}, {"enabled": False, "text": "More here."}):
            with self.subTest(block=block):
                r, v = self.validation(self.plain(reply=block))
                self.assertEqual(r.returncode, 0, r.stdout)
                self.assertIsNone(v["reply"])
                self.assertEqual(v["warnings"], [])
        r, v = self.validation(OPTIONAL)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIsNone(v["reply"])

    def test_reply_block_enabled_in_manifest(self):
        p = self.plain(reply={"enabled": True, "text": "More here.", "images": ["cards/card_05.png"]})
        r, v = self.validation(p)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(v["reply"]["text"], "More here.")
        self.assertEqual(len(v["reply"]["images"]), 1)

    def test_with_reply_enables_stored_reply(self):
        r, v = self.validation(OPTIONAL, "--with-reply")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(len(v["reply"]["images"]), 1)

    def test_with_reply_without_content_fails(self):
        for p in (self.plain(), self.plain(reply={"enabled": False})):
            r, v = self.validation(p, "--with-reply")
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertTrue(any("reply" in e for e in v["errors"]))

    def test_legacy_manifest_still_has_reply_and_no_reply_disables_it(self):
        p = self.manifest()
        r, v = self.validation(p)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("https://github.com/", v["reply"]["text"])
        r, v = self.validation(p, "--no-reply")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIsNone(v["reply"])
        p = self.plain(reply={"enabled": True, "text": "More here."})
        r, v = self.validation(p, "--no-reply")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIsNone(v["reply"])

    def test_reply_flags_are_mutually_exclusive(self):
        r = self.run_cli(self.manifest(), "--with-reply", "--no-reply")
        self.assertEqual(r.returncode, 2)

    def test_invalid_reply_blocks_fail(self):
        blocks = ["text", [], {"enabled": "yes", "text": "x"}, {"enable": True, "text": "x"},
                  {"enabled": True}, {"enabled": True, "text": "x" * 281},
                  {"enabled": True, "text": 5}, {"enabled": True, "images": ["cards/nope.png"]}]
        for block in blocks:
            with self.subTest(block=block):
                r, v = self.validation(self.plain(reply=block))
                self.assertEqual(r.returncode, 1, r.stdout)

    def test_mixing_reply_block_and_legacy_fields_fails(self):
        p = self.plain(reply={"text": "new"}, reply_text="old")
        r, v = self.validation(p)
        self.assertEqual(r.returncode, 1)
        self.assertIn("not both", " ".join(v["errors"]))

    def test_bundle_default_has_no_reply_and_clears_old_reply_files(self):
        out = os.path.join(self.tmp, "bundle")
        legacy = os.path.join(self.tmp, "legacy.json")
        shutil.copy(self.manifest(), legacy)
        r = self.run_cli(legacy, "--bundle", out)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("first_reply.txt", os.listdir(out))
        with open(os.path.join(out, "keep.txt"), "w") as f:
            f.write("unrelated")
        p = self.plain(reply={"text": "More here.", "images": ["cards/card_05.png"]})
        r = self.run_cli(p, "--bundle", out)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(sorted(os.listdir(out)), ["README.txt", "intent_url.txt", "keep.txt", "main_01.png",
                                                   "main_02.png", "main_03.png", "main_04.png", "main_post.txt"])
        with open(os.path.join(out, "README.txt"), encoding="utf-8") as f:
            self.assertIn("Do not add a self-reply", f.read())
        r = self.run_cli(p, "--bundle", out, "--with-reply")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("first_reply.txt", os.listdir(out))
        self.assertIn("reply_01.png", os.listdir(out))


class OptionalReplyPublishTests(Base):
    @classmethod
    def setUpClass(cls):
        cls.saved_counters = (MockX.media_seq, MockX.post_seq)
        td.PublishTests.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        td.PublishTests.tearDownClass.__func__(cls)
        MockX.media_seq, MockX.post_seq = cls.saved_counters

    def setUp(self):
        super().setUp()
        MockX.log = []
        MockX.fail_reply = False

    def publish(self, p, *flags, token=True):
        env = {"X_OAUTH2_ACCESS_TOKEN": FAKE_TOKEN} if token else None
        return self.run_cli(p, "--publish", "--confirm", "--api-base", self.base,
                            "--receipt", os.path.join(self.tmp, "r.json"), *flags, env=env)

    def posts(self):
        return [e["json"] for e in MockX.log if e["path"] == "/2/tweets"]

    def nested(self, **block):
        p = self.manifest()
        m = read(p)
        text = m.pop("reply_text")
        images = m.pop("reply_images")
        m["reply"] = dict({"text": text, "images": images}, **block)
        write(p, m)
        return p

    def test_default_and_disabled_publish_only_main(self):
        for p in (copy_example(self), self.nested()):
            with self.subTest(p=p):
                MockX.log = []
                r = self.publish(p)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual(len(self.posts()), 1)
                self.assertEqual(len([e for e in MockX.log if e["path"] == "/2/media/upload"]), 4)
                self.assertIsNone(read(os.path.join(self.tmp, "r.json"))["reply"])

    def test_enabled_reply_publishes_chain(self):
        for flags, block in ((("--with-reply",), {}), ((), {"enabled": True})):
            with self.subTest(flags=flags, block=block):
                MockX.log = []
                MockX.post_seq = 5000
                r = self.publish(self.nested(**block), *flags)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                posts = self.posts()
                self.assertEqual(len(posts), 2)
                self.assertEqual(posts[1]["reply"], {"in_reply_to_tweet_id": "5001"})

    def test_no_reply_suppresses_legacy_reply(self):
        r = self.publish(self.manifest(), "--no-reply")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.posts()), 1)

    def test_with_reply_still_requires_confirmation(self):
        r = self.run_cli(self.nested(), "--publish", "--with-reply", "--api-base", self.base,
                         env={"X_OAUTH2_ACCESS_TOKEN": FAKE_TOKEN})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(MockX.log, [])


def copy_example(test):
    src = os.path.join(test.tmp, "example")
    if not os.path.isdir(src):
        shutil.copytree(os.path.join(ROOT, "examples"), src)
    return os.path.join(src, "playbook01-drop.json")


class OptionalReplyQueueTests(unittest.TestCase):
    setUp = Base.setUp
    tearDown = Base.tearDown
    manifest = Base.manifest

    def add(self, manifest, *flags):
        src = os.path.join(self.tmp, "examples")
        if not os.path.isdir(src):
            shutil.copytree(os.path.join(ROOT, "examples"), src)
        if os.path.dirname(manifest) == os.path.dirname(EXAMPLE):
            manifest = os.path.join(src, os.path.basename(manifest))
        q = os.path.join(self.tmp, "q")
        r = subprocess.run([sys.executable, QUEUE_CLI, "--queue", q, "--add", manifest] + list(flags),
                           capture_output=True, text=True, timeout=20)
        item = None
        stem = os.path.splitext(os.path.basename(manifest))[0]
        if r.returncode == 0:
            item = os.path.join(q, stem + ".json")
        return r, item

    def test_default_queue_item_has_no_reply(self):
        for manifest in (EXAMPLE, OPTIONAL):
            with self.subTest(manifest=manifest):
                r, item = self.add(manifest)
                self.assertEqual(r.returncode, 0, r.stderr)
                v = x_drop.validate(item)
                self.assertTrue(v["ok"], v["errors"])
                self.assertIsNone(v["reply"])
                self.assertNotIn("reply", read(item))

    def test_enabled_nested_reply_is_copied_into_queue(self):
        r, item = self.add(OPTIONAL, "--with-reply")
        self.assertEqual(r.returncode, 0, r.stderr)
        m = read(item)
        self.assertTrue(m["reply"]["enabled"])
        self.assertEqual(m["reply"]["images"], ["playbook01-optional-reply/reply_01.png"])
        self.assertTrue(os.path.isfile(os.path.join(os.path.dirname(item), m["reply"]["images"][0])))
        self.assertTrue(x_drop.validate(item)["ok"])

    def test_no_reply_removes_legacy_reply_from_queue(self):
        r, item = self.add(self.manifest(), "--no-reply")
        self.assertEqual(r.returncode, 0, r.stderr)
        v = x_drop.validate(item)
        self.assertTrue(v["ok"], v["errors"])
        self.assertIsNone(v["reply"])

    def test_queue_refuses_invalid_nested_reply(self):
        p = self.manifest()
        m = read(p)
        m.pop("reply_text")
        m.pop("reply_images")
        for block in ("bad", {"enabled": True, "text": 5, "images": ["cards/card_05.png"]}):
            with self.subTest(block=block):
                m["reply"] = block
                write(p, m)
                with self.assertRaises(x_drop.DropError):
                    x_queue.add_to_queue(p, os.path.join(self.tmp, "q"))

    def test_queue_reply_flags_need_add(self):
        r = subprocess.run([sys.executable, QUEUE_CLI, "--queue", os.path.join(self.tmp, "q"), "--no-reply", "--demo"],
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 2)
        self.assertIn("used with --add", r.stderr)


if __name__ == "__main__":
    unittest.main()
