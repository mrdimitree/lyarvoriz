"""Кеш фото профілів: де лежить, скільки займає, як чиститься.

Видаляються лише файли, названі як наші (<ID>.jpg, <ID>_big.jpg): у вибраній користувачем теці можуть
лежати його власні фото, їх чіпати не можна.
"""
import os
import re
import shutil

import config

SUBFOLDER = "lyarvoriz-avatars"
OURS = re.compile(r"^\d+(_big)?\.jpg$")


def folder():
    custom = config.load_settings().get("avatar_dir")
    return os.path.join(custom, SUBFOLDER) if custom else os.path.join(config.DATA_DIR, "avatars")


def path(uid, big=False):
    return os.path.join(folder(), f"{uid}{'_big' if big else ''}.jpg")


def files(where=None):
    where = where or folder()
    try:
        return [os.path.join(where, name) for name in os.listdir(where) if OURS.match(name)]
    except OSError:
        return []


def stats():
    found = files()
    return {"count": len(found), "bytes": sum(os.path.getsize(f) for f in found)}


def clear():
    removed = 0
    for f in files():
        try:
            os.remove(f)
            removed += 1
        except OSError:
            pass
    return removed


def forget(uid):
    for big in (False, True):
        try:
            os.remove(path(uid, big))
        except OSError:
            pass


def set_folder(base):
    """Переносить кеш у нову теку. base == "" — назад до стандартної. -> текст помилки або None."""
    base = (base or "").strip().strip('"')
    if base and not os.path.isabs(base):
        return "Вкажіть повний шлях, наприклад D:\\Cache"
    old = files()
    new = os.path.join(base, SUBFOLDER) if base else os.path.join(config.DATA_DIR, "avatars")
    try:
        os.makedirs(new, exist_ok=True)
        probe = os.path.join(new, ".write-test")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
    except OSError as e:
        return f"Не вдається писати в цю теку: {e.strerror or e}"
    for f in old:
        target = os.path.join(new, os.path.basename(f))
        if os.path.abspath(f) != os.path.abspath(target):
            try:
                shutil.move(f, target)
            except OSError:
                pass  # не перенеслося: фото просто завантажиться ще раз
    config.save_settings(avatar_dir=base or None)
    return None
