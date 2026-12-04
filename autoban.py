"""Автобан: раз на N секунд дивиться останніх вступників і перевіряє правила.

За замовчуванням вимкнений, а увімкнений працює в режимі спостереження (лише позначає).
Запобіжники: умова «свіжий ID», адміни й вайтліст не чіпаються, ліміт банів на годину,
надто широкі регулярки не приймаються. Працює, лише поки запущена панель.
"""
import collections
import json
import os
import re
import threading
import time

import config
import store


DEFAULTS = {
    "enabled": False,
    "dry_run": True,
    "rules": [
        r"^[a-z]{4,8}\d{2}ka[a-z]$",
        r"^[a-z]{3,6}\d{2}[a-z]{2}(?:sik|sha|ly|ce|chka|la|lisa|nya|tka)[a-z]?$",
        r"^[a-z]{3,8}\d{2}(?:chka|ya)[a-z]$",
        r"^lik[a-z]{2}\d{2}[a-z]{5}$",
        r"^lil20[a-z]{5}$",
        r"^li24[a-z]{2}ka[a-z]$",
        r"^an(?:ge[a-z]{2}25|zhe26[a-z]{2})lika[a-z]$",
    ],
    "min_id": 7_500_000_000,  # 0 — не вимагати «свіжого» акаунта
    "banned_avatars": True,
    "mirror": False,  # дублювати бани в чат каналу, якщо його обрано
    "interval": 120,
    "max_per_hour": 100,
    "whitelist": [],  # @ніки або числові ID
}
# звичайні ніки: правило, що ловить хоч один із них, занадто широке для автомата
# вигадані приклади, не справжні підписники
HUMAN_SAMPLES = ["john", "maria_k", "ivan31000", "olena_testenko", "katerinka", "Primerenko", "vasylko4321", "max_2007"]
AVATAR_MIN = 3  # стільки забаненим має належати однакова аватарка, щоб вона стала ознакою


def config_path():
    return os.path.join(config.CHANNEL_DIR, "autoban.json")


def thumbs_path():
    return os.path.join(config.CHANNEL_DIR, "banned_thumbs.json")


def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(config_path(), encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


def save_config(new):
    """-> текст помилки або None."""
    cfg = load_config()
    for key in DEFAULTS:
        if key in new:
            cfg[key] = new[key]
    rules = [str(r).strip() for r in cfg["rules"] if str(r).strip()]
    for rule in rules:
        try:
            rx = re.compile(rule, re.I)
        except re.error as e:
            return f"Помилка в регулярці {rule}: {e}"
        if any(rx.search(s) for s in HUMAN_SAMPLES):
            return f"Правило {rule} занадто широке: воно ловить звичайні ніки"
    cfg.update(rules=rules, enabled=bool(cfg["enabled"]), dry_run=bool(cfg["dry_run"]),
               banned_avatars=bool(cfg["banned_avatars"]), mirror=bool(cfg["mirror"]), min_id=max(int(cfg["min_id"] or 0), 0),
               interval=max(int(cfg["interval"] or 120), 60),
               max_per_hour=min(max(int(cfg["max_per_hour"] or 1), 1), 300),
               whitelist=[str(w).strip().lstrip("@").lower() for w in cfg["whitelist"] if str(w).strip()])
    with open(config_path(), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    return None


def is_safe(member, whitelist):
    username = (member.get("username") or "").lower()
    return str(member["id"]) in whitelist or bool(username and username in whitelist)


def set_safe(member, safe=True):
    """«Це не спам»: у винятках за ID, тож зміна ніка нічого не ламає."""
    keys = {str(member["id"]), (member.get("username") or "").lower()} - {""}
    whitelist = [w for w in load_config()["whitelist"] if w not in keys]
    if safe:
        whitelist.append(str(member["id"]))
    save_config({"whitelist": whitelist})


def load_thumbs():
    try:
        with open(thumbs_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def remember_thumb(member):
    """Запам'ятовує аватарку забаненого (скільки забаненим вона належала)."""
    thumb = member.get("thumb")
    if not thumb:
        return
    thumbs = load_thumbs()
    ids = set(thumbs.get(thumb, []))
    ids.add(member["id"])
    thumbs[thumb] = sorted(ids)
    with open(thumbs_path(), "w", encoding="utf-8") as f:
        json.dump(thumbs, f)


def match(member, cfg, thumbs):
    """-> причина бану або None."""
    if member["admin"]:
        return None
    username = (member["username"] or "").lower()
    if is_safe(member, cfg["whitelist"]):
        return None
    if cfg["min_id"] and member["id"] <= cfg["min_id"]:
        return None
    if username:
        for rule in cfg["rules"]:
            if re.search(rule, username, re.I):
                return f"нік: {rule}"
    if cfg["banned_avatars"] and len(thumbs.get(member.get("thumb") or "", [])) >= AVATAR_MIN:
        return "аватарка забанених"
    return None


class AutoBan:
    def __init__(self, get_bridge, is_busy, on_banned=lambda uid: None, mirror_chat=lambda: None):
        self.get_bridge, self.is_busy, self.on_banned, self.mirror_chat = get_bridge, is_busy, on_banned, mirror_chat
        self.status = {"last_check": 0, "checked": 0, "matched": 0, "error": None, "capped": False}
        self.found = collections.OrderedDict()  # uid -> запис для панелі
        self.ban_times = collections.deque()
        self.wake = threading.Event()
        self._lock = threading.Lock()

    def _mirror(self, cfg, m):
        """Те саме в чаті. Збій там не скасовує бан у каналі: лише показується в статусі."""
        chat = self.mirror_chat() if cfg.get("mirror") else None
        if not chat:
            return
        try:
            self.get_bridge().ban(m["id"], m["access_hash"], chat_id=chat["id"])
            store.log_action(m["id"], m["username"], "chat_ban", True, chat["title"])
        except Exception as e:
            store.log_action(m["id"], m["username"], "chat_ban", False, f"{chat['title']}: {type(e).__name__}: {e}")
            self.status["error"] = f"чат «{chat['title']}»: {type(e).__name__}: {e}"

    def reset(self):
        """Інший канал: старі позначки, статус і лічильник банів не стосуються його."""
        self.found.clear()
        self.ban_times.clear()
        self.status.update(last_check=0, checked=0, matched=0, error=None, capped=False)

    def _record(self, m, reason, banned):
        self.found[m["id"]] = {"ts": int(time.time()), "id": m["id"], "username": m["username"],
                               "name": (m["first"] + " " + m["last"]).strip(), "reason": reason, "banned": banned}
        while len(self.found) > 300:
            self.found.popitem(last=False)

    def cycle(self):
        cfg = load_config()
        with self._lock:
            members, _ = self.get_bridge().recent_members(lambda n: None)
            thumbs = load_thumbs()
            hits = [(m, r) for m in members for r in [match(m, cfg, thumbs)] if r]
            self.status.update(last_check=int(time.time()), checked=len(members), matched=len(hits),
                               error=None, capped=False)
            already = store.banned_ids()
            for m, reason in hits:
                if cfg["dry_run"]:
                    self._record(m, reason, False)
                    continue
                if m["id"] in already:
                    continue
                now = time.time()
                while self.ban_times and now - self.ban_times[0] > 3600:
                    self.ban_times.popleft()
                if len(self.ban_times) >= cfg["max_per_hour"]:
                    self.status["capped"] = True
                    break
                if not load_config()["enabled"]:  # вимкнули посеред циклу
                    break
                try:
                    self.get_bridge().ban(m["id"], m["access_hash"])
                except Exception as e:
                    store.log_action(m["id"], m["username"], "ban", False, f"auto: {type(e).__name__}: {e}")
                    self.status["error"] = f"{type(e).__name__}: {e}"
                    break
                self.ban_times.append(time.time())
                store.log_action(m["id"], m["username"], "ban", True, f"auto: {reason}")
                remember_thumb(m)
                self._mirror(cfg, m)
                self._record(m, reason, True)
                self.on_banned(m["id"])
                time.sleep(config.BAN_DELAY)

    def run_forever(self):
        while True:
            cfg = load_config()
            if cfg["enabled"] and not self.is_busy():
                try:
                    self.cycle()
                except Exception as e:
                    self.status.update(last_check=int(time.time()), error=f"{type(e).__name__}: {e}")
            self.wake.wait(cfg["interval"])
            self.wake.clear()

    def start(self):
        threading.Thread(target=self.run_forever, daemon=True).start()
