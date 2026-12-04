"""Налаштування. Дані: у зібраному .exe — %APPDATA%\\ChannelCleaner, з вихідного коду — ./data."""
import json
import os
import sys

FROZEN = getattr(sys, "frozen", False)
BASE_DIR = os.path.dirname(os.path.abspath(sys.executable if FROZEN else __file__))
DATA_DIR = os.environ.get("CLEANER_DATA_DIR") or (
    os.path.join(os.environ.get("APPDATA") or BASE_DIR, "ChannelCleaner") if FROZEN
    else os.path.join(BASE_DIR, "data"))
os.makedirs(DATA_DIR, exist_ok=True)


def _load_env(path):
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


if not FROZEN:  # .env лишається для запуску з вихідного коду
    _load_env(os.path.join(BASE_DIR, ".env"))

BAN_DELAY = max(float(os.environ.get("BAN_DELAY") or 1.5), 1.0)
MAX_BAN_PER_JOB = int(os.environ.get("MAX_BAN_PER_JOB") or 10000)
# великі партії діляться на порції: після ~300 банів поспіль Telegram змушує чекати
BATCH_SIZE = max(int(os.environ.get("BATCH_SIZE") or 250), 1)
BATCH_PAUSE = max(int(os.environ.get("BATCH_PAUSE") or 300), 0)
SESSION_PATH = os.path.join(DATA_DIR, "cleaner")
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")


def load_settings():
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(**changes):
    settings = {**load_settings(), **changes}
    with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=1)
    apply_settings()


def channel_chat():
    """Чат, у який дублюються бани цього каналу: {"id", "title"} або None."""
    return (load_settings().get("chats") or {}).get(str(CHANNEL))


def set_channel_chat(chat):
    chats = dict(load_settings().get("chats") or {})
    if chat:
        chats[str(CHANNEL)] = {"id": int(chat["id"]), "title": str(chat["title"])}
    else:
        chats.pop(str(CHANNEL), None)
    save_settings(chats=chats)


def apply_settings():
    """Оновлює API_ID/API_HASH/CHANNEL і шляхи даних обраного каналу."""
    global API_ID, API_HASH, CHANNEL, CHANNEL_DIR, MEMBERS_CACHE, DB_PATH
    s = load_settings()
    API_ID = int(s.get("api_id") or os.environ.get("TG_API_ID") or 0)
    API_HASH = s.get("api_hash") or os.environ.get("TG_API_HASH", "")
    if s.get("channel"):  # обраний у застосунку: дані кожного каналу окремо
        CHANNEL = str(s["channel"])
        CHANNEL_DIR = os.path.join(DATA_DIR, "channels", CHANNEL.lstrip("-"))
    else:  # канал із .env: дані лежать у корені, як і раніше
        CHANNEL = os.environ.get("CHANNEL", "")
        CHANNEL_DIR = DATA_DIR
    os.makedirs(CHANNEL_DIR, exist_ok=True)
    MEMBERS_CACHE = os.path.join(CHANNEL_DIR, "members.json")
    DB_PATH = os.path.join(CHANNEL_DIR, "actions.db")


apply_settings()
