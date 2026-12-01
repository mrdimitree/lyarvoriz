import asyncio
import os
import sys
import tempfile
import time
import unittest

os.environ["CLEANER_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app as appmod  # noqa: E402
import config  # noqa: E402
from discover import discover  # noqa: E402
from test_app import FakeBridge  # noqa: E402
from test_discover import FakeTelegram, make_members, nosleep  # noqa: E402

config.BAN_DELAY = 0


class SearchBridge(FakeBridge):
    def search_members(self, queries, progress, cancelled=lambda: False):
        found = [m for m in self.fetch_members(progress)[0]
                 if any(m["username"].startswith(q) or m["first"].lower().startswith(q.lower()) for q in queries)]
        for m in found:
            m.update(has_photo=(m["id"] == 1), thumb="data:image/jpeg;base64,AAAA" if m["id"] == 1 else "")
        return found, True

    def recent_members(self, progress, cancelled=lambda: False):
        return self.fetch_members(progress)[0][-2:], False

    def avatar(self, uid, access_hash, big=False):
        self.avatar_calls = getattr(self, "avatar_calls", 0) + 1
        return b"\xff\xd8fakejpeg"


def wait_loading(c):
    for _ in range(200):
        if not c.get("/api/state").json["loading"]:
            return
        time.sleep(0.02)
    raise AssertionError("search never finished")


class SearchTest(unittest.TestCase):
    def setUp(self):
        import shutil
        shutil.rmtree(os.path.join(config.DATA_DIR, "avatars"), ignore_errors=True)
        self.fake = SearchBridge()
        appmod._bridge = self.fake
        appmod._state.update(members=[], loaded_ts=0, complete=True, loading=False, load_error=None, search_ids=[])
        self.c = appmod.app.test_client()

    def test_search_returns_only_matches_without_loading_everything(self):
        self.assertEqual(self.c.post("/api/search", json={"queries": ["spam", "bad"]}).status_code, 200)
        wait_loading(self.c)
        s = self.c.get("/api/state").json
        self.assertEqual(sorted(s["search_ids"]), [1, 4])
        self.assertEqual(s["members"], 2)
        self.assertFalse(s["complete"])  # список частковий

    def test_recent_mode_needs_no_queries(self):
        self.assertEqual(self.c.post("/api/search", json={"recent": True}).status_code, 200)
        wait_loading(self.c)
        s = self.c.get("/api/state").json
        self.assertEqual(sorted(s["search_ids"]), [3, 4])
        self.assertFalse(s["complete"])

    def test_empty_queries_rejected(self):
        self.assertEqual(self.c.post("/api/search", json={"queries": ["  ", ""]}).status_code, 400)

    def test_members_expose_thumb_but_not_access_hash(self):
        self.c.post("/api/search", json={"queries": ["spam"]})
        wait_loading(self.c)
        m = self.c.get("/api/members").json["members"][0]
        self.assertTrue(m["thumb"].startswith("data:image/jpeg"))
        self.assertNotIn("access_hash", m)

    def test_avatar_downloaded_once_and_cached(self):
        self.c.post("/api/search", json={"queries": ["spam"]})
        wait_loading(self.c)
        for _ in range(2):
            r = self.c.get("/api/avatar/1")
            self.assertEqual((r.status_code, r.mimetype), (200, "image/jpeg"))
        self.assertEqual(self.fake.avatar_calls, 1)

    def test_big_photo_cached_separately(self):
        self.c.post("/api/search", json={"queries": ["spam"]})
        wait_loading(self.c)
        for url in ("/api/avatar/1", "/api/avatar/1?big=1", "/api/avatar/1?big=1"):
            self.assertEqual(self.c.get(url).status_code, 200)
        self.assertEqual(self.fake.avatar_calls, 2)

    def test_avatar_404_when_user_has_no_photo(self):
        self.c.post("/api/search", json={"queries": ["bad"]})
        wait_loading(self.c)
        self.assertEqual(self.c.get("/api/avatar/4").status_code, 404)


class DiscoverRootTest(unittest.TestCase):
    def test_search_starts_from_root_prefix(self):
        members = [{"id": i, "name": "shop" + str(i)} for i in range(1, 450)] + make_members(300, seed=5)
        fake = FakeTelegram(members)
        got, complete = asyncio.run(discover(fake.request, lambda n: None, lambda: False, root="shop",
                                             sleep=nosleep))
        self.assertTrue(all(m["name"].startswith("shop") for m in got))
        self.assertGreaterEqual(len(got), 449 - 1)  # цифри 0-9 покривають «shop1…shop449»
        self.assertTrue(len(got) <= 449)


if __name__ == "__main__":
    unittest.main()
