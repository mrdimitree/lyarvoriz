"""Реліз. .exe збирає GitHub Actions (.github/workflows/release.yml), підпис робиться тут.

  python release.py --init-key               один раз: створює ключ підпису
  python release.py --publish "що нового"    тег vX.Y.Z -> збірка на GitHub -> перевірка -> підпис -> реліз
  python release.py                          локальна збірка і підпис у dist/release (нічого не викладає)

--publish бере версію з version.py; її коміт має бути вже запушений. Повторний запуск продовжує з місця збою.
"""
import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

import rsa

from version import VERSION

ROOT = os.path.dirname(os.path.abspath(__file__))
KEY_PATH = os.environ.get("RELEASE_KEY") or os.path.join(os.path.expanduser("~"), ".lyarvoriz", "release_key.pem")
ASSET = "Lyarvoriz.exe"  # GitHub викидає кирилицю з назв файлів релізу
SETUP = "Lyarvoriz-Setup.exe"  # інсталятор; оновлення його не використовують
OUT = os.path.join(ROOT, "dist", "release")
PUBLIC_REPO = "mrdimitree/lyarvoriz"
GH = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"


def run(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True, encoding="utf-8").strip()


def push_tag(tag):
    if run("git", "status", "--porcelain"):
        sys.exit("Є незакомічені зміни: спершу закомітьте й запуште їх")
    run("git", "fetch", "-q", "origin")
    head = run("git", "rev-parse", "HEAD")
    if head != run("git", "rev-parse", "origin/main"):
        sys.exit("HEAD не збігається з origin/main: спершу git push")
    if not run("git", "ls-remote", "--tags", "origin", tag):
        if not run("git", "tag", "--list", tag):
            run("git", "tag", tag)
        run("git", "push", "-q", "origin", tag)


def wait_for_build(tag):
    for _ in range(30):
        found = run(GH, "run", "list", "--repo", PUBLIC_REPO, "--workflow", "release.yml", "--branch", tag,
                    "--limit", "1", "--json", "databaseId", "--jq", ".[0].databaseId")
        if found:
            break
        time.sleep(4)
    else:
        sys.exit("GitHub не почав збірку: перевірте вкладку Actions")
    print(f"Збірка: https://github.com/{PUBLIC_REPO}/actions/runs/{found}")
    subprocess.check_call([GH, "run", "watch", found, "--repo", PUBLIC_REPO, "--exit-status", "--interval", "15"],
                          cwd=ROOT, stdout=subprocess.DEVNULL)


def finalize(tag, version, notes, key_pem):
    """Бере .exe з чернетки, перевіряє, що його зібрав наш сценарій з цього тегу, підписує й публікує."""
    built = os.path.join(ROOT, "build", "from-github")
    shutil.rmtree(built, ignore_errors=True)
    subprocess.check_call([GH, "release", "download", tag, "--repo", PUBLIC_REPO, "--pattern", "*.exe", "--dir", built])
    exe = os.path.join(built, ASSET)
    for name in (ASSET, SETUP):
        subprocess.check_call([GH, "attestation", "verify", os.path.join(built, name), "--repo", PUBLIC_REPO,
                               "--signer-workflow", f"{PUBLIC_REPO}/.github/workflows/release.yml",
                               "--source-ref", f"refs/tags/{tag}",
                               "--source-digest", run("git", "rev-parse", tag + "^{commit}")])
    write_release(exe, version, notes, OUT, key_pem)
    subprocess.check_call([GH, "release", "upload", tag, os.path.join(OUT, "release.json"),
                           os.path.join(OUT, "release.json.sig"), "--repo", PUBLIC_REPO, "--clobber"])
    body = (notes or f"Версія {version}") + (
        f"\n\n**`{SETUP}`** ставить програму (без прав адміністратора, з ярликом і видаленням).\n"
        f"**`{ASSET}`** портативна версія без встановлення. Решта файлів службові.\n\n"
        f"Обидва `.exe` зібрані GitHub Actions з коду тегу `{tag}`. Перевірити:\n"
        f"```\ngh attestation verify {SETUP} --repo {PUBLIC_REPO}\n```")
    subprocess.check_call([GH, "release", "edit", tag, "--repo", PUBLIC_REPO, "--draft=false", "--latest",
                           "--title", f"Лярворіз {version}", "--notes", body])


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
                           "--noconsole", "--name", name, "--distpath", dist, "--icon", "assets/icon.ico",
                           "--add-data", "templates;templates", "--add-data", "assets;assets", "desktop.py"], cwd=ROOT)
    return os.path.join(ROOT, dist, name + ".exe")


def main():
    if "--init-key" in sys.argv:
        return init_key()
    if not os.path.exists(KEY_PATH):
        sys.exit("Немає ключа підпису: python release.py --init-key")
    notes = " ".join(a for a in sys.argv[1:] if a != "--publish")
    with open(KEY_PATH, "rb") as f:
        key_pem = f.read()
    if "--publish" in sys.argv:
        tag = f"v{VERSION}"
        push_tag(tag)
        draft = subprocess.run([GH, "release", "view", tag, "--repo", PUBLIC_REPO, "--json", "isDraft",
                                "--jq", ".isDraft"], capture_output=True, text=True).stdout.strip()
        if draft == "false":
            sys.exit(f"Реліз {tag} уже опублікований: підніміть VERSION у version.py")
        if draft != "true":
            wait_for_build(tag)
        finalize(tag, VERSION, notes, key_pem)
        print(f"\nВерсію {VERSION} викладено: https://github.com/{PUBLIC_REPO}/releases/tag/{tag}")
    else:
        write_release(build(dist="build/out"), VERSION, notes, OUT, key_pem)  # запущений dist\\*.exe не заважає
        print(f"\nГотово: {OUT}")


if __name__ == "__main__":
    main()
