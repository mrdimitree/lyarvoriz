import os
import sys
import tempfile
import unittest

os.environ["CLEANER_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import autoban  # noqa: E402
import config  # noqa: E402
import store  # noqa: E402

NEW = 8_000_000_000


def member(uid, username, admin=False, thumb=""):
    return {"id": uid, "access_hash": 1, "username": username, "first": "X", "last": "", "admin": admin, "thumb": thumb}


class Bridge:
    def __init__(self, members):
        self.members, self.banned = members, []

    def recent_members(self, progress):
        return self.members, False

    def ban(self, uid, access_hash, kick=False):
        self.banned.append(uid)


def make(members, **cfg):
    for path in (autoban.config_path(), autoban.thumbs_path(), config.DB_PATH):
        if os.path.exists(path):
            os.remove(path)
    assert autoban.save_config({"enabled": True, "dry_run": False, **cfg}) is None
    bridge = Bridge(members)
    return bridge, autoban.AutoBan(lambda: bridge, lambda: False)


class AutoBanTest(unittest.TestCase):
    def setUp(self):
        config.BAN_DELAY = 0

    def test_off_and_observing_by_default(self):
        self.assertEqual((autoban.DEFAULTS["enabled"], autoban.DEFAULTS["dry_run"]), (False, True))

    def test_default_rules_are_accepted_and_spare_humans(self):
        self.assertIsNone(autoban.save_config({"rules": autoban.DEFAULTS["rules"]}))

    def test_bans_only_matching_fresh_non_admins(self):
        bridge, auto = make([
            member(NEW + 1, "testab21kaz"), member(1_000_000, "abcdef11kaa"), member(NEW + 2, "maria_k"),
            member(NEW + 3, "qwerty12kab", admin=True), member(NEW + 4, "zzzzzz13kac")], whitelist=["@zzzzzz13kac"])
        auto.cycle()
        self.assertEqual(bridge.banned, [NEW + 1])
        self.assertEqual(store.banned_ids(), {NEW + 1})

    def test_dry_run_never_bans(self):
        bridge, auto = make([member(NEW + 1, "testab21kaz")], dry_run=True)
        auto.cycle()
        self.assertEqual(bridge.banned, [])
        self.assertFalse(auto.found[NEW + 1]["banned"])

    def test_hourly_cap(self):
        bridge, auto = make([member(NEW + i, "testab21kaz") for i in range(5)], max_per_hour=2)
        auto.cycle()
        auto.cycle()
        self.assertEqual(len(bridge.banned), 2)
        self.assertTrue(auto.status["capped"])

    def test_avatar_needs_three_banned_owners(self):
        bridge, auto = make([member(NEW + 9, "normalname", thumb="T")])
        for uid in (1, 2):
            autoban.remember_thumb(member(uid, "", thumb="T"))
        auto.cycle()
        self.assertEqual(bridge.banned, [])
        autoban.remember_thumb(member(3, "", thumb="T"))
        auto.cycle()
        self.assertEqual(bridge.banned, [NEW + 9])

    def test_too_broad_or_invalid_rule_rejected(self):
        self.assertIn("широке", autoban.save_config({"rules": [".*"]}))
        self.assertIn("Помилка", autoban.save_config({"rules": ["("]}))


if __name__ == "__main__":
    unittest.main()
