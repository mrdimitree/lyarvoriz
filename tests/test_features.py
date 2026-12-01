import base64
import datetime as dt
import io
import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("CLEANER_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from PIL import Image  # noqa: E402

import app as appmod  # noqa: E402
import autoban  # noqa: E402
import config  # noqa: E402
import features  # noqa: E402
import similar  # noqa: E402
import store  # noqa: E402
from test_app import FakeBridge, wait_job  # noqa: E402

NEW = 8_000_000_000


def thumb(seed, shift=0):
    image = Image.new("L", (32, 32))
    image.putdata([min(255, ((x * seed) ^ (y * 7)) % 256 + shift) for y in range(32) for x in range(32)])
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=95)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def person(uid, username, thumb_url="", **extra):
    return {"id": uid, "access_hash": uid, "username": username, "first": "X", "last": "", "deleted": False,
            "bot": False, "admin": False, "thumb": thumb_url, "has_photo": bool(thumb_url), "status": "", **extra}


class SimilarTest(unittest.TestCase):
    def setUp(self):
        middles = ["ab", "cd", "ef", "gh", "ij", "kl"]  # випадкова вставка, як у справжніх спам-фабрик
        self.banned = [person(NEW + i, f"test{middles[i]}{20 + i}kaz{'abcdefg'[i]}", thumb(5, i % 2)) for i in range(6)]

    def test_learns_pattern_and_finds_same_structure(self):
        members = [person(NEW + 100, "testzz23kazq"), person(NEW + 101, "maria_k"), person(5, "ivan31000")]
        result = similar.analyze(self.banned, members)
        self.assertTrue(result["patterns"])
        self.assertEqual(list(result["suspects"]), [NEW + 100])
        self.assertEqual(result["suspects"][NEW + 100]["score"], 4)  # нік і свіжий ID

    def test_similar_avatar_found_even_if_slightly_different(self):
        members = [person(1, "somebody", thumb(5, 3)), person(2, "someoneelse", thumb(113))]
        suspects = similar.analyze(self.banned, members)["suspects"]
        self.assertEqual(list(suspects), [1])
        self.assertIn("схожа аватарка", suspects[1]["reasons"])

    def test_scan_prefixes_come_from_banned_families(self):
        self.assertEqual(similar.scan_prefixes(self.banned), ["test"])
        self.assertEqual(similar.scan_prefixes([person(1, "maria_k")]), [])

    def test_safe_and_admins_are_never_suspects(self):
        members = [person(NEW + 100, "testzz23kazq", safe=True), person(NEW + 102, "testyy32kazq", admin=True)]
        self.assertEqual(similar.analyze(self.banned, members)["suspects"], {})


def clean_channel_files():
    for name in ("banlist.json", "queue.json", "autoban.json", "banned_thumbs.json", "actions.db"):
        path = os.path.join(config.CHANNEL_DIR, name)
        if os.path.exists(path):
            os.remove(path)


class PanelTest(unittest.TestCase):
    def tearDown(self):
        clean_channel_files()

    def setUp(self):
        config.BAN_DELAY = 0
        clean_channel_files()
        self.fake = FakeBridge()
        appmod._bridge = self.fake
        appmod._state.update(members=[], loaded_ts=0, complete=True, loading=False, load_error=None, search_ids=[])
        self.c = appmod.app.test_client()
        self.c.post("/api/load")
        for _ in range(100):
            if not appmod._state["loading"]:
                break
            time.sleep(0.02)

    def post(self, url, **body):
        return self.c.post(url, json=body)

    def ban(self, ids):
        self.assertEqual(self.post("/api/ban", ids=ids, mode="ban").status_code, 200)
        return wait_job(self.c)

    def test_banned_listed_then_unbanned_and_whitelisted(self):
        self.ban([1, 2])
        listed = self.c.get("/api/banlist").json["banned"]
        self.assertEqual(sorted(m["id"] for m in listed), [1, 2])
        self.assertNotIn("access_hash", listed[0])
        self.post("/api/unban", ids=[1])
        wait_job(self.c)
        self.assertIn(("unban", 1, 11), self.fake.calls)
        self.assertEqual([m["id"] for m in self.c.get("/api/banlist").json["banned"]], [2])
        self.assertIn("1", autoban.load_config()["whitelist"])

    def test_undo_last_n(self):
        self.ban([1])
        self.ban([2])
        self.assertEqual(self.post("/api/unban", last=1).json["total"], 1)
        wait_job(self.c)
        self.assertEqual([m["id"] for m in self.c.get("/api/banlist").json["banned"]], [1])

    def test_not_spam_blocks_banning(self):
        self.assertEqual(self.post("/api/safe", id=1).status_code, 200)
        self.assertTrue(next(m for m in self.c.get("/api/members").json["members"] if m["id"] == 1)["safe"])
        self.assertEqual(self.post("/api/ban", ids=[1], mode="ban").status_code, 400)
        self.post("/api/safe", id=1, safe=False)
        self.assertEqual(self.ban([1])["ok"], 1)

    def test_stopped_queue_survives_and_resumes(self):
        old = config.BATCH_SIZE, config.BATCH_PAUSE
        config.BATCH_SIZE, config.BATCH_PAUSE = 1, 30
        try:
            self.post("/api/ban", ids=[1, 2], mode="ban")
            for _ in range(200):
                if self.c.get("/api/job").json["pause_until"]:
                    break
                time.sleep(0.02)
            self.assertTrue(self.c.get("/api/job").json["pause_until"])
            self.post("/api/job/stop")
            wait_job(self.c)
            self.assertEqual(self.c.get("/api/queue").json["pending"], {"mode": "ban", "count": 1})
        finally:
            config.BATCH_SIZE, config.BATCH_PAUSE = old
        self.post("/api/queue/resume")
        wait_job(self.c)
        self.assertIsNone(self.c.get("/api/queue").json["pending"])
        self.assertEqual(sorted(c[1] for c in self.fake.calls), [1, 2])

    def test_rules_export_import_adds_only(self):
        exported = self.c.get("/api/rules/export").json
        self.assertEqual(exported["format"], features.RULES_FORMAT)
        self.assertNotIn("whitelist", exported)
        exported["rules"] = exported["rules"] + [r"^zzz\d{3}$"]
        exported["enabled"], exported["dry_run"] = True, False
        self.assertEqual(self.post("/api/rules/import", **exported).json["added"], 1)
        cfg = autoban.load_config()
        self.assertEqual((cfg["enabled"], cfg["dry_run"]), (False, True))  # файл не вмикає автобан
        self.assertEqual(self.post("/api/rules/import", format=features.RULES_FORMAT, rules=[".*"]).status_code, 400)
        self.assertEqual(self.post("/api/rules/import", rules=["x"]).status_code, 400)

    def test_scan_searches_only_banned_prefixes(self):
        asked = []

        class Searching(FakeBridge):
            def search_members(self, queries, progress, cancelled=lambda: False):
                asked.extend(queries)
                return [person(NEW + 9, "testzz23kazq")], True

        self.assertEqual(self.post("/api/scan").status_code, 400)  # банліст порожній
        middles = ["ab", "cd", "ef", "gh", "ij", "kl"]
        store.save_banlist({i: person(i, f"test{middles[i]}{20 + i}kaz{'abcdef'[i]}") for i in range(6)})
        appmod._bridge = Searching()
        self.assertEqual(self.post("/api/scan").json["prefixes"], ["test"])
        for _ in range(100):
            if not appmod._state["loading"]:
                break
            time.sleep(0.02)
        self.assertEqual(asked, ["test"])
        self.assertIn(NEW + 9, [m["id"] for m in self.c.get("/api/members").json["members"]])

    def test_statistics(self):
        now = int(time.time())
        actions = [(now, 1, "lik12", "ban", 1, None), (now, 2, "bob", "ban", 1, "auto: x"),
                   (now, 2, "bob", "unban", 1, None), (now, 3, "z", "ban", 0, "err")]
        s = features.statistics(actions, [r"^lik\d+$"], dt.date.today())
        self.assertEqual((s["banned_now"], s["removed_total"], s["auto"], s["unbans"], s["errors"]), (1, 2, 1, 1, 1))
        self.assertEqual(s["rules"], [{"rule": r"^lik\d+$", "count": 1}])
        self.assertEqual(s["days"][-1]["count"], 2)


if __name__ == "__main__":
    unittest.main()
