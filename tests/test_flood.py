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
import store  # noqa: E402
from test_app import FakeBridge, wait_job  # noqa: E402


class FloodBridge(FakeBridge):
    flood_until = 0.0

    def ban(self, uid, access_hash, kick=False):
        self.calls.append(("ban", uid))
        if uid == 1:
            self.flood_until = time.time() + 120  # як ніби FloodWait ще триває
            return 7  # довелося чекати 7 с
        return 0


class FloodTest(unittest.TestCase):
    def setUp(self):
        config.BAN_DELAY = 0.001
        self.fake = FloodBridge()
        appmod._bridge = self.fake
        appmod._state.update(members=[], loaded_ts=0, complete=True, loading=False, load_error=None, search_ids=[])
        self.c = appmod.app.test_client()
        self.c.post("/api/load")
        for _ in range(100):
            if not appmod._state["loading"]:
                break
            time.sleep(0.02)

    def tearDown(self):
        config.BAN_DELAY = 0

    def test_flood_slows_down_and_is_visible(self):
        self.c.post("/api/ban", json={"ids": [1, 2], "mode": "ban"})
        s = wait_job(self.c)
        self.assertEqual(s["floods"], 1)
        self.assertGreater(s["delay"], 0.001)
        self.assertGreaterEqual(s["waiting"], 100)  # панель бачить, скільки ще чекати

    def test_banned_survive_restart_via_journal(self):
        self.c.post("/api/ban", json={"ids": [1, 2], "mode": "ban"})
        wait_job(self.c)
        self.assertEqual(store.banned_ids() & {1, 2}, {1, 2})


if __name__ == "__main__":
    unittest.main()
