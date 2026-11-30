import os
import sys
import tempfile
import unittest

os.environ.setdefault("CLEANER_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app as appmod  # noqa: E402
import config  # noqa: E402
import store  # noqa: E402

HASH = "0123456789abcdef0123456789abcdef"


class PhoneCodeInvalidError(Exception):
    pass


class LoginBridge:
    def __init__(self):
        self.authorized = False

    def is_authorized(self):
        return self.authorized

    def send_code(self, phone):
        self.phone = phone

    def sign_in_code(self, code):
        if code != "11111":
            raise PhoneCodeInvalidError()
        return "password"

    def sign_in_password(self, password):
        self.authorized = True

    def admin_channels(self):
        return [{"id": -1001, "title": "A", "count": 5, "broadcast": True}]


class SetupTest(unittest.TestCase):
    def setUp(self):
        if os.path.exists(config.SETTINGS_PATH):
            os.remove(config.SETTINGS_PATH)
        self.env = {k: os.environ.pop(k, None) for k in ("TG_API_ID", "TG_API_HASH", "CHANNEL")}
        config.apply_settings()
        appmod._bridge = None
        self.c = appmod.app.test_client()

    def tearDown(self):
        if os.path.exists(config.SETTINGS_PATH):
            os.remove(config.SETTINGS_PATH)
        os.environ.update({k: v for k, v in self.env.items() if v is not None})
        config.apply_settings()
        appmod._bridge = None
        appmod.load_channel_data()

    def post(self, url, **data):
        return self.c.post(url, json=data)

    def test_fresh_install_goes_to_wizard(self):
        self.assertEqual(self.c.get("/").headers["Location"], "/setup")
        self.assertEqual(self.c.get("/setup").status_code, 200)
        self.assertFalse(self.c.get("/api/setup/status").json["has_keys"])

    def test_keys_validated_and_never_echoed(self):
        self.assertEqual(self.post("/api/setup/keys", api_id="abc", api_hash=HASH).status_code, 400)
        self.assertEqual(self.post("/api/setup/keys", api_id="12", api_hash="short").status_code, 400)
        self.assertEqual(self.post("/api/setup/keys", api_id="12", api_hash=HASH).status_code, 200)
        appmod._bridge = LoginBridge()
        self.assertNotIn(HASH, self.c.get("/api/setup/status").get_data(as_text=True))

    def test_login_with_password_and_readable_errors(self):
        appmod._bridge = fake = LoginBridge()
        self.assertEqual(self.post("/api/setup/phone", phone="+380 67 000-00-00").status_code, 200)
        self.assertEqual(fake.phone, "+380670000000")
        self.assertEqual(self.post("/api/setup/code", code="2").json["error"], "Неправильний код")
        self.assertEqual(self.post("/api/setup/code", code="11111").json["step"], "password")
        self.assertEqual(self.post("/api/setup/password", password="x").status_code, 200)
        self.assertTrue(fake.authorized)
        self.assertEqual(self.c.get("/api/setup/channels").json["channels"][0]["id"], -1001)

    def test_each_channel_has_its_own_data(self):
        self.post("/api/setup/channel", id=-1001)
        store.save_members([{"id": 7, "username": "a"}])
        store.log_action(5, "x", "ban", True)
        self.post("/api/setup/channel", id=-1002)
        self.assertEqual((appmod._state["members"], store.banned_ids()), ([], set()))
        self.post("/api/setup/channel", id=-1001)
        self.assertEqual([m["id"] for m in appmod._state["members"]], [7])
        self.assertEqual(store.banned_ids(), {5})

    def test_cannot_switch_channel_during_ban(self):
        appmod._job["running"] = True
        try:
            self.assertEqual(self.post("/api/setup/channel", id=-1003).status_code, 409)
        finally:
            appmod._job["running"] = False

    def test_foreign_origin_and_host_are_refused(self):
        r = self.c.post("/api/job/stop", headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.c.get("/api/job", headers={"Host": "evil.example"}).status_code, 403)
        self.assertEqual(self.c.post("/api/job/stop", headers={"Origin": "http://localhost"}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
