import asyncio
import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("CLEANER_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app as appmod  # noqa: E402
import cache  # noqa: E402
import config  # noqa: E402
from discover import discover  # noqa: E402
from test_app import FakeBridge, wait_job  # noqa: E402
from test_discover import FakeTelegram, make_members, nosleep  # noqa: E402
from test_features import clean_channel_files  # noqa: E402


def touch(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"x" * 10)


class CacheTest(unittest.TestCase):
    def setUp(self):
        clean_channel_files()
        config.BAN_DELAY = 0
        config.save_settings(avatar_dir=None, clean_on_ban=False)
        cache.clear()
        self.other = tempfile.mkdtemp()
        self.c = appmod.app.test_client()

    def tearDown(self):
        cache.clear()
        config.save_settings(avatar_dir=None, clean_on_ban=False)
        clean_channel_files()

    def post(self, url, **body):
        return self.c.post(url, json=body)

    def test_changing_folder_moves_cache(self):
        touch(cache.path(7))
        r = self.post("/api/settings", avatar_dir=self.other)
        self.assertEqual(r.json["count"], 1)
        self.assertEqual(cache.path(7), os.path.join(self.other, cache.SUBFOLDER, "7.jpg"))
        self.assertTrue(os.path.exists(cache.path(7)))

    def test_clear_never_touches_foreign_files(self):
        self.post("/api/settings", avatar_dir=self.other)
        mine = os.path.join(cache.folder(), "holiday.jpg")
        outside = os.path.join(self.other, "123.jpg")  # поза нашою підтекою
        for p in (cache.path(1), cache.path(1, True), mine, outside):
            touch(p)
        self.assertEqual(self.post("/api/settings/clear-cache").json["removed"], 2)
        self.assertTrue(os.path.exists(mine) and os.path.exists(outside))

    def test_relative_path_rejected(self):
        self.assertEqual(self.post("/api/settings", avatar_dir="cache").status_code, 400)

    def test_photo_removed_on_ban_only_when_enabled(self):
        appmod._bridge = FakeBridge()
        for enabled, uid in ((False, 1), (True, 2)):
            appmod._state.update(members=[{"id": uid, "access_hash": 1, "username": "u", "admin": False,
                                           "first": "", "last": "", "thumb": ""}], loading=False)
            touch(cache.path(uid))
            self.post("/api/settings", clean_on_ban=enabled)
            self.post("/api/ban", ids=[uid], mode="ban")
            wait_job(self.c)
            self.assertEqual(os.path.exists(cache.path(uid)), not enabled)


class SpeedTest(unittest.TestCase):
    def count(self, cap, members):
        fake = FakeTelegram(members, cap=cap)
        got, complete = asyncio.run(discover(fake.request, lambda n: None, lambda: False, sleep=nosleep))
        return fake.requests, len(got), complete

    def test_only_one_wasted_second_page(self):
        members = make_members(3000)
        fake = FakeTelegram(members)
        empties = []

        async def request(q, offset):
            page = await fake.request(q, offset)
            if offset and not page:
                empties.append(q)
            return page

        got, complete = asyncio.run(discover(request, lambda n: None, lambda: False, sleep=nosleep))
        self.assertEqual((len(got), complete, len(empties)), (3000, True, 1))

    def test_uncapped_server_still_paged(self):
        requests, found, complete = self.count(10 ** 6, make_members(900))
        self.assertEqual((found, complete, requests), (900, True, 5))


class PartialTest(unittest.TestCase):
    def test_found_members_visible_and_bannable_while_loading(self):
        class Slow(FakeBridge):
            partial = {}

            def fetch_members(self, progress, cancelled=lambda: False):
                members, _ = FakeBridge.fetch_members(self, progress)
                self.partial = {members[0]["id"]: members[0]}
                while not cancelled():
                    time.sleep(0.01)
                return members, True

        clean_channel_files()
        config.BAN_DELAY = 0
        appmod._bridge = Slow()
        appmod._state.update(members=[], loading=False, complete=True)
        c = appmod.app.test_client()
        c.post("/api/load")
        for _ in range(200):
            shown = c.get("/api/members").json["members"]
            if shown:
                break
            time.sleep(0.01)
        self.assertEqual([m["id"] for m in shown], [1])
        c.post("/api/ban", json={"ids": [1], "mode": "ban"})
        wait_job(c)
        c.post("/api/load/cancel")
        for _ in range(200):
            if not appmod._state["loading"]:
                break
            time.sleep(0.01)
        self.assertNotIn(1, [m["id"] for m in appmod._state["members"]])  # забаненого не повернуло
        clean_channel_files()


if __name__ == "__main__":
    unittest.main()
