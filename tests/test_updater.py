import os
import sys
import tempfile
import unittest

os.environ.setdefault("CLEANER_DATA_DIR", tempfile.mkdtemp())
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import rsa  # noqa: E402

import release  # noqa: E402
import updater  # noqa: E402

PUBLIC, PRIVATE = rsa.newkeys(1024)  # короткий ключ лише для швидкості тестів
PUB = PUBLIC.save_pkcs1().decode()


class UpdaterTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.environ["CLEANER_UPDATE_URL"] = "https://example.invalid/dl"
        source = os.path.join(self.dir, "build.exe")
        with open(source, "wb") as f:
            f.write(b"NEW VERSION" * 100)
        self.out = os.path.join(self.dir, "release")
        release.write_release(source, "1.4.0", "нове", self.out, PRIVATE.save_pkcs1())

    def tearDown(self):
        os.environ.pop("CLEANER_UPDATE_URL", None)

    def get(self, url, limit):
        with open(os.path.join(self.out, url.rsplit("/", 1)[1]), "rb") as f:
            return f.read()

    def test_newer_signed_release_is_offered(self):
        m = updater.check("1.3.0", self.get, PUB)
        self.assertEqual((m["version"], m["notes"]), ("1.4.0", "нове"))

    def test_same_or_older_ignored(self):
        self.assertIsNone(updater.check("1.4.0", self.get, PUB))
        self.assertIsNone(updater.check("1.10.0", self.get, PUB))

    def test_tampered_manifest_rejected(self):
        path = os.path.join(self.out, "release.json")
        with open(path, "rb") as f:
            raw = f.read()
        with open(path, "wb") as f:
            f.write(raw.replace(b"1.4.0", b"9.9.9"))
        with self.assertRaises(updater.UpdateError):
            updater.check("1.3.0", self.get, PUB)

    def test_foreign_key_rejected(self):
        other = rsa.newkeys(1024)[0].save_pkcs1().decode()
        with self.assertRaises(updater.UpdateError):
            updater.check("1.3.0", self.get, other)

    def test_install_swaps_exe_and_keeps_old(self):
        exe = os.path.join(self.dir, "app.exe")
        with open(exe, "wb") as f:
            f.write(b"OLD")
        updater.install(updater.check("1.3.0", self.get, PUB), exe, self.get)
        with open(exe, "rb") as f:
            self.assertTrue(f.read().startswith(b"NEW VERSION"))
        with open(exe + ".old", "rb") as f:
            self.assertEqual(f.read(), b"OLD")
        updater.cleanup(exe)
        self.assertFalse(os.path.exists(exe + ".old"))

    def test_replaced_binary_is_not_installed(self):
        manifest = updater.check("1.3.0", self.get, PUB)
        with open(os.path.join(self.out, release.ASSET), "wb") as f:
            f.write(b"EVIL" * 275)
        exe = os.path.join(self.dir, "app.exe")
        with open(exe, "wb") as f:
            f.write(b"OLD")
        with self.assertRaises(updater.UpdateError):
            updater.install(manifest, exe, self.get)
        with open(exe, "rb") as f:
            self.assertEqual(f.read(), b"OLD")

    def test_plain_http_refused(self):
        with self.assertRaises(updater.UpdateError):
            updater.fetch("http://example.com/release.json", 10)


if __name__ == "__main__":
    unittest.main()
