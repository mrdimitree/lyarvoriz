"""Автооновлення .exe з релізів GitHub.

Застосунок тримає сесію з повним доступом до акаунта, тому приймає лише маніфест, підписаний
ключем розробника, і лише файл із хешем із цього маніфесту. Сервер сам по собі довіри не має.
"""
import base64
import hashlib
import json
import os
import subprocess
import sys
import urllib.request

import rsa

import config
from update_key import PUBLIC_KEY
from version import UPDATE_URL, VERSION

MANIFEST = "release.json"
MAX_SIZE = 200 * 1024 * 1024


class UpdateError(Exception):
    pass


def base_url():
    return (os.environ.get("CLEANER_UPDATE_URL") or UPDATE_URL).rstrip("/")


def enabled():
    return bool(config.FROZEN and base_url() and PUBLIC_KEY)


def _check_url(url):
    if not (url.startswith("https://") or url.startswith("http://127.0.0.1:")):
        raise UpdateError("Оновлення дозволені лише через HTTPS")
    return url


def fetch(url, limit):
    request = urllib.request.Request(_check_url(url), headers={"User-Agent": "lyarvoriz-updater"})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise UpdateError("Файл оновлення підозріло великий")
    return data


def parse_version(text):
    return tuple(int(x) for x in str(text).split("."))


def verify_manifest(raw, signature, public_key=None):
    """-> dict маніфесту, якщо підпис справжній."""
    key = rsa.PublicKey.load_pkcs1((public_key or PUBLIC_KEY).encode())
    try:
        if rsa.verify(raw, base64.b64decode(signature), key) != "SHA-256":
            raise UpdateError("Непідтримуваний тип підпису")
    except (rsa.VerificationError, ValueError):
        raise UpdateError("Підпис оновлення не збігається: файл підмінено або пошкоджено")
    return json.loads(raw.decode("utf-8"))


def check(current=VERSION, get=fetch, public_key=None):
    """-> маніфест новішої версії або None. Старіші й такі самі версії ігноруються."""
    base = base_url()
    raw = get(f"{base}/{MANIFEST}", 65536)
    manifest = verify_manifest(raw, get(f"{base}/{MANIFEST}.sig", 4096), public_key)
    return manifest if parse_version(manifest["version"]) > parse_version(current) else None


def download(manifest, target, get=fetch):
    """Завантажує новий .exe поруч із поточним і звіряє розмір та хеш."""
    data = get(f"{base_url()}/{os.path.basename(manifest['file'])}", MAX_SIZE)
    if len(data) != manifest["size"] or hashlib.sha256(data).hexdigest() != manifest["sha256"]:
        raise UpdateError("Завантажений файл не збігається з підписаним описом")
    with open(target, "wb") as f:
        f.write(data)


def swap(exe, new):
    """Windows не дає перезаписати запущений .exe, але дає перейменувати."""
    old = exe + ".old"
    if os.path.exists(old):
        os.remove(old)
    os.replace(exe, old)
    try:
        os.replace(new, exe)
    except OSError:
        os.replace(old, exe)  # повертаємо як було
        raise


def install(manifest, exe=None, get=fetch):
    exe = exe or sys.executable
    new = exe + ".new"
    try:
        download(manifest, new, get)
        swap(exe, new)
    except PermissionError:
        raise UpdateError("Немає прав замінити файл: перенесіть застосунок у звичайну теку (не Program Files)")
    finally:
        if os.path.exists(new):
            os.remove(new)


def restart(exe=None):
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")  # інакше onefile успадкує стару розпаковку
    args = [exe or sys.executable, "--after-update"] + [a for a in sys.argv[1:] if a != "--after-update"]
    subprocess.Popen(args, env=env, close_fds=True)


def cleanup(exe=None):
    try:
        os.remove((exe or sys.executable) + ".old")
    except OSError:
        pass
