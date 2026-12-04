"""Кеш списку підписників і журнал дій (щоб було що скасувати)."""
import json
import os
import sqlite3
import time

import config


def save_members(members, complete=True):
    with open(config.MEMBERS_CACHE, "w", encoding="utf-8") as f:
        json.dump({"ts": int(time.time()), "members": members, "complete": complete}, f, ensure_ascii=False)


def load_members():
    try:
        with open(config.MEMBERS_CACHE, encoding="utf-8") as f:
            d = json.load(f)
        return d["members"], d["ts"], d.get("complete", True)
    except (OSError, ValueError, KeyError):
        return [], 0, True


def _db():
    conn = sqlite3.connect(config.DB_PATH)
    conn.execute("CREATE TABLE IF NOT EXISTS actions (ts INTEGER, uid INTEGER, username TEXT, "
                 "action TEXT, ok INTEGER, error TEXT)")
    return conn


def _path(name):
    return os.path.join(config.CHANNEL_DIR, name)


def _read(name, default):
    try:
        with open(_path(name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(name, data):
    tmp = _path(name) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, _path(name))  # обрив посеред запису не зіпсує файл


def load_banlist():
    """{id: учасник} — банліст каналу плюс забанені цим застосунком."""
    return {m["id"]: m for m in _read("banlist.json", [])}


def save_banlist(banlist):
    _write("banlist.json", list(banlist.values()))


def load_queue():
    return _read("queue.json", None)


def save_queue(mode, targets, **extra):
    if targets:
        _write("queue.json", {"mode": mode, "targets": targets, **extra})
    elif os.path.exists(_path("queue.json")):
        os.remove(_path("queue.json"))


def all_actions():
    conn = _db()
    rows = conn.execute("SELECT ts, uid, username, action, ok, error FROM actions ORDER BY rowid").fetchall()
    conn.close()
    return rows


def banned_ids():
    """Хто зараз забанений за журналом (останньою успішною дією був бан)."""
    conn = _db()
    state = {}
    # лише дії над каналом: дублі в чаті (chat_ban тощо) не мають перекривати бан у каналі
    for uid, action in conn.execute("SELECT uid, action FROM actions WHERE ok=1 AND action IN ('ban','kick','unban') ORDER BY rowid"):
        state[uid] = action
    conn.close()
    return {u for u, a in state.items() if a == "ban"}


def log_action(uid, username, action, ok, error=None):
    conn = _db()
    conn.execute("INSERT INTO actions VALUES(?,?,?,?,?,?)",
                 (int(time.time()), uid, username, action, int(ok), error))
    conn.commit()
    conn.close()


def recent_actions(limit=100):
    conn = _db()
    rows = conn.execute("SELECT ts, uid, username, action, ok, error FROM actions "
                        "ORDER BY rowid DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    return [dict(zip(("ts", "uid", "username", "action", "ok", "error"), r)) for r in rows]
