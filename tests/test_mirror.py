import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("CLEANER_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app as appmod  # noqa: E402
import autoban  # noqa: E402
import config  # noqa: E402
import store  # noqa: E402
from test_app import FakeBridge, wait_job  # noqa: E402
from test_features import clean_channel_files  # noqa: E402

CHAT = {"id": -1005, "title": "Чат каналу"}


class ChatBridge(FakeBridge):
    broken_chat = False

    def ban(self, uid, access_hash, kick=False, chat_id=None):
        if chat_id and self.broken_chat:
            raise RuntimeError("ChatAdminRequiredError")
        self.calls.append(("kick" if kick else "ban", uid, chat_id))
        return 0

    def unban(self, uid, access_hash, chat_id=None):
        self.calls.append(("unban", uid, chat_id))

    def linked_chat(self):
        return CHAT

    def admin_chats(self):
        return [{"id": -1007, "title": "Інший чат", "count": 5, "broadcast": False}]


class MirrorTest(unittest.TestCase):
    def setUp(self):
        config.BAN_DELAY = 0
        clean_channel_files()
        config.set_channel_chat(CHAT)
        self.fake = appmod._bridge = ChatBridge()
        appmod._state.update(members=[], loaded_ts=0, complete=True, loading=False, load_error=None, search_ids=[])
        appmod._chat_cache.update(key=None, linked=None, options=None, ts=0.0)
        self.c = appmod.app.test_client()
        self.c.post("/api/load")
        for _ in range(100):
            if not appmod._state["loading"]:
                break
            time.sleep(0.02)

    def tearDown(self):
        config.set_channel_chat(None)
        clean_channel_files()

    def post(self, url, **body):
        return self.c.post(url, json=body)

    def run_ban(self, **body):
        self.assertEqual(self.post("/api/ban", mode="ban", **body).status_code, 200)
        return wait_job(self.c)

    def test_without_the_checkbox_only_the_channel(self):
        self.run_ban(ids=[1])
        self.assertEqual(self.fake.calls, [("ban", 1, None)])

    def test_with_the_checkbox_channel_then_chat(self):
        job = self.run_ban(ids=[1], mirror=True)
        self.assertEqual(self.fake.calls, [("ban", 1, None), ("ban", 1, CHAT["id"])])
        self.assertEqual((job["ok"], job["chat_ok"], job["chat"]), (1, 1, CHAT["title"]))
        actions = [a["action"] for a in self.c.get("/api/actions").json["actions"]]
        self.assertIn("chat_ban", actions)
        self.assertEqual(store.banned_ids(), {1})  # дублі не вважаються банами каналу

    def test_mirror_needs_a_chosen_chat(self):
        config.set_channel_chat(None)
        self.assertEqual(self.post("/api/ban", mode="ban", ids=[1], mirror=True).status_code, 409)
        self.assertEqual(self.fake.calls, [])

    def test_chat_failure_does_not_undo_the_channel_ban(self):
        self.fake.broken_chat = True
        job = self.run_ban(ids=[1], mirror=True)
        self.assertEqual((job["ok"], job["chat_ok"], len(job["chat_errors"])), (1, 0, 1))
        self.assertEqual(store.banned_ids(), {1})
        self.assertIn("ChatAdminRequiredError", job["chat_errors"][0]["error"])

    def test_unban_mirrors_too(self):
        self.run_ban(ids=[1])
        self.post("/api/unban", ids=[1], mirror=True)
        wait_job(self.c)
        self.assertEqual(self.fake.calls[-2:], [("unban", 1, None), ("unban", 1, CHAT["id"])])

    def test_sync_existing_banlist_only_in_chat(self):
        self.run_ban(ids=[1, 2])
        self.fake.calls.clear()
        self.assertEqual(self.post("/api/chat/sync").json["total"], 2)
        job = wait_job(self.c)
        self.assertEqual(sorted(self.fake.calls), [("ban", 1, CHAT["id"]), ("ban", 2, CHAT["id"])])
        self.assertEqual((job["ok"], job["chat_ok"]), (2, 2))
        self.assertEqual(len(self.c.get("/api/banlist").json["banned"]), 2)

    def test_queue_remembers_mirror(self):
        old = config.BATCH_SIZE, config.BATCH_PAUSE
        config.BATCH_SIZE, config.BATCH_PAUSE = 2, 30  # з дублюванням порція вдвічі менша
        try:
            self.post("/api/ban", mode="ban", ids=[1, 2], mirror=True)
            for _ in range(200):
                if self.c.get("/api/job").json["pause_until"]:
                    break
                time.sleep(0.02)
            self.post("/api/job/stop")
            wait_job(self.c)
        finally:
            config.BATCH_SIZE, config.BATCH_PAUSE = old
        queue = store.load_queue()
        self.assertEqual((len(queue["targets"]), queue["mirror"]), (1, True))
        self.fake.calls.clear()
        self.post("/api/queue/resume")
        wait_job(self.c)
        self.assertEqual(self.fake.calls, [("ban", 2, None), ("ban", 2, CHAT["id"])])

    def test_chat_setting_is_per_channel_and_validated(self):
        self.assertEqual(self.c.get("/api/state").json["mirror_chat"], CHAT["title"])
        self.assertEqual(self.post("/api/chat", id=-999).status_code, 400)
        self.c.get("/api/chat")
        self.assertEqual(self.post("/api/chat", id=-1007).status_code, 200)
        self.assertEqual(config.channel_chat()["title"], "Інший чат")
        old = config.CHANNEL
        config.CHANNEL = "-100777"
        try:
            self.assertIsNone(config.channel_chat())
        finally:
            config.CHANNEL = old
        self.post("/api/chat", id=None)
        self.assertIsNone(config.channel_chat())


class AutoMirrorTest(unittest.TestCase):
    def setUp(self):
        config.BAN_DELAY = 0
        clean_channel_files()
        self.bridge = ChatBridge()

    def tearDown(self):
        clean_channel_files()

    def cycle(self, mirror, broken=False):
        self.bridge.broken_chat = broken
        self.bridge.recent_members = lambda progress: ([{
            "id": 8_000_000_001, "access_hash": 1, "username": "testab21kaz", "first": "X", "last": "",
            "admin": False, "thumb": ""}], False)
        autoban.save_config({"enabled": True, "dry_run": False, "mirror": mirror})
        auto = autoban.AutoBan(lambda: self.bridge, lambda: False, mirror_chat=lambda: CHAT)
        auto.cycle()
        return auto

    def test_autoban_mirrors_only_when_enabled(self):
        self.cycle(False)
        self.assertEqual(self.bridge.calls, [("ban", 8_000_000_001, None)])

    def test_autoban_mirrors_and_survives_chat_failure(self):
        self.cycle(True)
        self.assertEqual(self.bridge.calls[-1], ("ban", 8_000_000_001, CHAT["id"]))
        self.bridge.calls.clear()
        clean_channel_files()
        auto = self.cycle(True, broken=True)
        self.assertEqual(self.bridge.calls, [("ban", 8_000_000_001, None)])
        self.assertIn("Чат каналу", auto.status["error"])
        self.assertEqual(store.banned_ids(), {8_000_000_001})


if __name__ == "__main__":
    unittest.main()
