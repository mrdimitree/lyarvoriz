import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("CLEANER_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app as appmod  # noqa: E402
from test_app import FakeBridge  # noqa: E402


class Counting(FakeBridge):
    asked = 0

    def channel_info(self):
        self.asked += 1
        return {"title": "T", "id": 1, "count": 4}


class StateTest(unittest.TestCase):
    def setUp(self):
        self.fake = appmod._bridge = Counting()
        appmod._state.update(members=[], loading=False)
        appmod._channel.update(key=None, info=None, error=None, ts=0.0)
        self.c = appmod.app.test_client()

    def tearDown(self):
        appmod._state.update(loading=False)

    def test_polling_does_not_hit_telegram_each_time(self):
        for _ in range(20):
            self.assertEqual(self.c.get("/api/state").json["channel"]["count"], 4)
        self.assertEqual(self.fake.asked, 1)

    def test_no_telegram_calls_while_loading_even_when_stale(self):
        self.c.get("/api/state")
        appmod._channel["ts"] = time.time() - 10_000
        appmod._state["loading"] = True
        r = self.c.get("/api/state").json
        self.assertEqual((self.fake.asked, r["channel"]["count"]), (1, 4))
        appmod._state["loading"] = False
        self.c.get("/api/state")
        self.assertEqual(self.fake.asked, 2)


class IconTest(unittest.TestCase):
    def test_favicons_are_served(self):
        c = appmod.app.test_client()
        svg = c.get("/favicon.svg")
        self.assertEqual((svg.status_code, svg.mimetype), (200, "image/svg+xml"))
        self.assertIn(b"<svg", svg.data)
        ico = c.get("/favicon.ico")
        self.assertEqual((ico.status_code, ico.data[:4]), (200, bytes([0, 0, 1, 0])))  # заголовок ICO

    def test_pages_link_the_icon(self):
        c = appmod.app.test_client()
        self.assertIn(b'href="/favicon.svg"', c.get("/setup").data)


if __name__ == "__main__":
    unittest.main()
