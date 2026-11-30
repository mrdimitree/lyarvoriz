import os
import sys
import tempfile
import time
import unittest

os.environ["CLEANER_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app as appmod  # noqa: E402
import config  # noqa: E402

config.BAN_DELAY = 0


class FakeBridge:
    def __init__(self):
        self.calls = []

    def channel_info(self):
        return {"title": "Тест", "id": 1, "count": 4}

    def fetch_members(self, progress, cancelled=lambda: False):
        progress(4)
        return ([
            {"id": 1, "access_hash": 11, "username": "spam_shop", "first": "A", "last": "", "deleted": False, "bot": False, "premium": False, "status": "UserStatusRecently", "admin": False},
            {"id": 2, "access_hash": 22, "username": "", "first": "Deleted Account", "last": "", "deleted": True, "bot": False, "premium": False, "status": "", "admin": False},
            {"id": 3, "access_hash": 33, "username": "owner", "first": "Boss", "last": "", "deleted": False, "bot": False, "premium": False, "status": "UserStatusOnline", "admin": True},
            {"id": 4, "access_hash": 44, "username": "bad", "first": "B", "last": "", "deleted": False, "bot": True, "premium": False, "status": "UserStatusEmpty", "admin": False},
        ], True)

    def ban(self, uid, access_hash, kick=False):
        if uid == 4:
            raise RuntimeError("UserAdminInvalidError")
        self.calls.append(("kick" if kick else "ban", uid, access_hash))

    def unban(self, uid, access_hash):
        self.calls.append(("unban", uid, access_hash))


def wait_job(c):
    for _ in range(100):
        s = c.get("/api/job").json
        if not s["running"]:
            return s
        time.sleep(0.02)
    raise AssertionError("job never finished")


class AppTest(unittest.TestCase):
    def setUp(self):
        self.fake = FakeBridge()
        appmod._bridge = self.fake
        appmod._state.update(members=[], loaded_ts=0, loading=False, load_error=None)
        self.c = appmod.app.test_client()
        self.c.post("/api/load")
        for _ in range(100):
            if not appmod._state["loading"]:
                break
            time.sleep(0.02)

    def test_members_hide_access_hash_and_load(self):
        ms = self.c.get("/api/members").json["members"]
        self.assertEqual(len(ms), 4)
        self.assertTrue(all("access_hash" not in m for m in ms))

    def test_ban_skips_admin_and_reports_errors(self):
        r = self.c.post("/api/ban", json={"ids": [1, 2, 3, 4], "mode": "ban"})
        self.assertEqual(r.json["total"], 3)  # адмін (3) не потрапляє в ціль
        s = wait_job(self.c)
        self.assertEqual((s["done"], s["ok"], len(s["errors"])), (3, 2, 1))
        self.assertEqual(sorted(c[1] for c in self.fake.calls), [1, 2])
        left = [m["id"] for m in self.c.get("/api/members").json["members"]]
        self.assertEqual(sorted(left), [3, 4])  # забанені зникли зі списку, невдалий і адмін лишились

    def test_only_admin_selected_is_rejected(self):
        r = self.c.post("/api/ban", json={"ids": [3], "mode": "ban"})
        self.assertEqual(r.status_code, 400)

    def test_kick_mode_passes_flag(self):
        self.c.post("/api/ban", json={"ids": [1], "mode": "kick"})
        wait_job(self.c)
        self.assertEqual(self.fake.calls, [("kick", 1, 11)])

    def test_unknown_mode_and_ids_rejected(self):
        self.assertEqual(self.c.post("/api/ban", json={"ids": [1], "mode": "nuke"}).status_code, 400)
        self.assertEqual(self.c.post("/api/ban", json={"ids": [999], "mode": "ban"}).status_code, 400)

    def test_actions_logged(self):
        self.c.post("/api/ban", json={"ids": [1], "mode": "ban"})
        wait_job(self.c)
        acts = self.c.get("/api/actions").json["actions"]
        self.assertTrue(any(a["uid"] == 1 and a["ok"] for a in acts))


if __name__ == "__main__":
    unittest.main()
