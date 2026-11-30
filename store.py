"""Кеш списку підписників і журнал дій (щоб було що скасувати)."""
import json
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


def banned_ids():
    """Хто зараз забанений за журналом (останньою успішною дією був бан)."""
    conn = _db()
    state = {}
    for uid, action in conn.execute("SELECT uid, action FROM actions WHERE ok=1 ORDER BY rowid"):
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
