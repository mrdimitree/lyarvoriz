"""Реліз: збирає .exe, підписує опис, складає в dist/release і створює GitHub Release.

  python release.py --init-key            один раз: створює ключ підпису
  python release.py "що нового"           збірка поточної версії з version.py
  python release.py --publish "що нового" збірка і GitHub Release vX.Y.Z (потрібен gh)
"""
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys

import rsa

from version import VERSION

ROOT = os.path.dirname(os.path.abspath(__file__))
KEY_PATH = os.environ.get("RELEASE_KEY") or os.path.join(os.path.expanduser("~"), ".lyarvoriz", "release_key.pem")
ASSET = "Lyarvoriz.exe"  # GitHub викидає кирилицю з назв файлів релізу
OUT = os.path.join(ROOT, "dist", "release")
PUBLIC_REPO = "mrdimitree/lyarvoriz"
GH = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"


def publish(out, version, notes):
    """GitHub Release з тегом vX.Y.Z. Наявний тег gh не перезапише: спершу підніміть VERSION."""
    files = [os.path.join(out, name) for name in (ASSET, "release.json", "release.json.sig")]
    body = (notes or f"Версія {version}") + f"\n\n**Завантажте `{ASSET}`**, решта файлів службові."
    subprocess.check_call([GH, "release", "create", f"v{version}", *files, "--repo", PUBLIC_REPO,
                           "--title", f"Лярворіз {version}", "--notes", body, "--latest"])


def init_key():
    if os.path.exists(KEY_PATH):
        sys.exit(f"Ключ уже є: {KEY_PATH}. Новий зламав би оновлення в уже роздані копії.")
    public, private = rsa.newkeys(3072)
    os.makedirs(os.path.dirname(KEY_PATH), exist_ok=True)
    with open(KEY_PATH, "wb") as f:
        f.write(private.save_pkcs1())
    with open(os.path.join(ROOT, "update_key.py"), "w", encoding="utf-8", newline="\n") as f:
        f.write('"""Відкритий ключ для перевірки оновлень (секретний лежить поза репозиторієм)."""\n'
                f'PUBLIC_KEY = """{public.save_pkcs1().decode()}"""\n')
    print("Секретний ключ:", KEY_PATH, "\nЗробіть його резервну копію: без нього оновлення не випустити.")


def write_release(exe, version, notes, out, key_pem):
    os.makedirs(out, exist_ok=True)
    target = os.path.join(out, ASSET)
    shutil.copyfile(exe, target)
    with open(target, "rb") as f:
        data = f.read()
    raw = json.dumps({"version": version, "file": ASSET, "size": len(data),
                      "sha256": hashlib.sha256(data).hexdigest(), "notes": notes},
                     ensure_ascii=False).encode("utf-8")
    signature = rsa.sign(raw, rsa.PrivateKey.load_pkcs1(key_pem), "SHA-256")
    with open(os.path.join(out, "release.json"), "wb") as f:
        f.write(raw)
    with open(os.path.join(out, "release.json.sig"), "wb") as f:
        f.write(base64.b64encode(signature))


def build(name="Лярворіз", dist="dist"):
    subprocess.check_call([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile",
                           "--noconsole", "--name", name, "--distpath", dist,
                           "--add-data", "templates;templates", "desktop.py"], cwd=ROOT)
    return os.path.join(ROOT, dist, name + ".exe")


def main():
    if "--init-key" in sys.argv:
        return init_key()
    if not os.path.exists(KEY_PATH):
        sys.exit("Немає ключа підпису: python release.py --init-key")
    exe = build(dist="build/out")  # окрема тека: запущений dist\*.exe не заважає
    notes = " ".join(a for a in sys.argv[1:] if a != "--publish")
    with open(KEY_PATH, "rb") as f:
        write_release(exe, VERSION, notes, OUT, f.read())
    if "--publish" in sys.argv:
        publish(OUT, VERSION, notes)
        print(f"\nВерсію {VERSION} викладено.")
    else:
        print(f"\nГотово: {OUT}  (викласти: додайте --publish)")


if __name__ == "__main__":
    main()
