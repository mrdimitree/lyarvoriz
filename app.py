"""Локальна панель чистки підписників каналу. Слухає лише 127.0.0.1."""
import os
import sys
import threading
import time

from flask import Flask, abort, jsonify, redirect, render_template, request, send_file

import autoban
import cache
import config
import features
import similar
import store
import updater
import wizard
from version import VERSION

# у зібраному .exe шаблони розпаковуються в тимчасову теку PyInstaller
app = Flask(__name__, template_folder=os.path.join(
    getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "templates"))

_RESOURCES = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


@app.route("/favicon.svg")
def favicon_svg():
    return send_file(os.path.join(_RESOURCES, "assets", "icon.svg"), mimetype="image/svg+xml", max_age=86400)


@app.route("/favicon.ico")
def favicon_ico():
    return send_file(os.path.join(_RESOURCES, "assets", "icon.ico"), mimetype="image/x-icon", max_age=86400)


_bridge = None
_state = {"members": [], "loaded_ts": 0, "complete": True, "loading": False, "load_count": 0,
          "load_error": None, "cancel": False, "search_ids": []}
_job = {"running": False, "total": 0, "done": 0, "ok": 0, "errors": [], "action": "", "stop": False,
        "floods": 0, "delay": 0.0, "pause_until": 0, "chat_ok": 0, "chat_errors": [], "chat": ""}
_lock = threading.Lock()
_banned_while_loading = set()  # свіжий список із Telegram головний; прибираємо лише забанених під час нього


@app.context_processor
def inject_version():
    return {"version": VERSION}


_bridge_lock = threading.Lock()


def bridge():
    global _bridge
    with _bridge_lock:  # два клієнти на одну сесію дають «database is locked»
        if _bridge is None:
            from bridge import TelegramBridge
            _bridge = TelegramBridge()
        return _bridge


def reset_bridge():
    global _bridge
    with _bridge_lock:
        if _bridge is not None and hasattr(_bridge, "close"):
            _bridge.close()
        _bridge = None


def load_channel_data():
    members, loaded_ts, complete = store.load_members()
    banned = store.banned_ids()  # забанені раніше не повертаються в список після перезапуску
    _state.update(members=[m for m in members if m["id"] not in banned], loaded_ts=loaded_ts,
                  complete=complete, load_count=0, load_error=None, search_ids=[])


load_channel_data()


def is_busy():
    return _job["running"] or _state["loading"]


def configured():
    return bool(config.API_ID and config.API_HASH and config.CHANNEL)


@app.before_request
def local_only():
    """Панель уміє банити, тому чужа вебсторінка в браузері не має до неї достукатися."""
    if request.host.split(":")[0] not in ("127.0.0.1", "localhost"):
        abort(403)  # DNS rebinding
    origin = request.headers.get("Origin")
    if request.method == "POST" and origin and origin != f"http://{request.host}":
        abort(403)


@app.route("/")
def index():
    if not configured():
        return redirect("/setup")
    return render_template("index.html")


CHANNEL_INFO_TTL = 300
_channel = {"key": None, "info": None, "error": None, "ts": 0.0}
_channel_lock = threading.Lock()


def channel_info():
    """Назва й кількість підписників. Панель питає стан щосекунди, а в Telegram ходимо рідко й ніколи
    під час завантаження чи бану: інакше запити накопичуються, гальмують роботу й блокують кнопки."""
    key = (id(_bridge), config.CHANNEL)
    if _channel["key"] != key:
        _channel.update(key=None, info=None, error=None, ts=0.0)
    stale = time.time() - _channel["ts"] > (CHANNEL_INFO_TTL if _channel["info"] else 15)
    if stale and not is_busy() and _channel_lock.acquire(blocking=False):
        try:
            info, error = bridge().channel_info(), None
        except Exception as e:
            info, error = _channel["info"], str(e)
        finally:
            _channel_lock.release()
        _channel.update(key=(id(_bridge), config.CHANNEL), info=info, error=error, ts=time.time())
    return _channel["info"], _channel["error"]


@app.route("/api/state")
def api_state():
    info, error = channel_info()
    return jsonify(channel=info, error=error, members=len(_state["members"]),
                   loaded_ts=_state["loaded_ts"], complete=_state["complete"], loading=_state["loading"],
                   load_count=_state["load_count"], load_error=_state["load_error"], search_ids=_state["search_ids"],
                   ban_delay=config.BAN_DELAY, mirror_chat=(config.channel_chat() or {}).get("title"),
                   list_total=getattr(_bridge, "list_total", 0),
                   waiting=max(0, int(getattr(_bridge, "flood_until", 0) - time.time())))


def current_members():
    """Під час завантаження — уже знайдені, щоб не чекати кінця."""
    partial = getattr(_bridge, "partial", None) if _state["loading"] else None
    if not partial:
        return _state["members"]
    merged = {m["id"]: m for m in _state["members"]}
    merged.update(dict(partial))
    return [m for uid, m in merged.items() if uid not in _banned_while_loading]


def members_view():
    whitelist = set(autoban.load_config()["whitelist"])
    return [dict(m, safe=autoban.is_safe(m, whitelist)) for m in current_members()]


def public(member):
    return {k: v for k, v in member.items() if k != "access_hash"}


@app.route("/api/members")
def api_members():
    return jsonify(members=[public(m) for m in members_view()])


@app.route("/api/load", methods=["POST"])
def api_load():
    with _lock:
        if _state["loading"]:
            return jsonify(ok=False, error="Вже завантажується"), 409
        _state.update(loading=True, load_count=0, load_error=None, cancel=False)
        _banned_while_loading.clear()

    def work():
        try:
            members, complete = bridge().fetch_members(
                lambda n: _state.update(load_count=n), lambda: _state["cancel"])
            members = [m for m in members if m["id"] not in _banned_while_loading]
            store.save_members(members, complete)
            _state.update(members=members, loaded_ts=int(time.time()), complete=complete)
        except Exception as e:
            _state["load_error"] = f"{type(e).__name__}: {e}"
        finally:
            _state["loading"] = False

    threading.Thread(target=work, daemon=True).start()
    return jsonify(ok=True)


@app.route("/api/search", methods=["POST"])
def api_search():
    body = request.get_json(silent=True) or {}
    recent = bool(body.get("recent"))
    queries = []
    for q in body.get("queries") or []:
        q = str(q).strip()
        if q and q not in queries:
            queries.append(q)
    queries = queries[:20]
    if not queries and not recent:
        return jsonify(ok=False, error="Немає шаблонів для пошуку"), 400
    return start_search(queries, recent)


@app.route("/api/scan", methods=["POST"])
def api_scan():
    """Пошук лише за початками ніків із банліста, без обходу всього каналу."""
    banned = list(store.load_banlist().values())
    if not banned:
        return jsonify(ok=False, error="Спершу завантажте банліст (вкладка «Забанені»)"), 400
    prefixes = similar.scan_prefixes(banned)[:40]
    if not prefixes:
        return jsonify(ok=False, error="У банлісті немає груп ніків однакової будови: шукати нема за чим"), 400
    return start_search(prefixes, False, prefixes=prefixes)


def start_search(queries, recent, **reply):
    with _lock:
        if _state["loading"]:
            return jsonify(ok=False, error="Вже завантажується"), 409
        _state.update(loading=True, load_count=0, load_error=None, cancel=False, search_ids=[])

    def work():
        try:
            progress, cancelled = (lambda n: _state.update(load_count=n)), (lambda: _state["cancel"])
            if recent:
                found, complete = bridge().recent_members(progress, cancelled)
            else:
                found, complete = bridge().search_members(queries, progress, cancelled)
            merged = {m["id"]: m for m in _state["members"]}
            had_list = bool(merged)
            merged.update({m["id"]: m for m in found})
            full = _state["complete"] and had_list
            _state.update(members=list(merged.values()), loaded_ts=int(time.time()), complete=full,
                          search_ids=[m["id"] for m in found])
            store.save_members(_state["members"], full)
        except Exception as e:
            _state["load_error"] = f"{type(e).__name__}: {e}"
        finally:
            _state["loading"] = False

    threading.Thread(target=work, daemon=True).start()
    return jsonify(ok=True, **reply)


_avatar_slots = threading.Semaphore(2)  # фото тягнуться з Telegram не більше ніж по два одночасно


@app.route("/api/avatar/<int:uid>")
def api_avatar(uid):
    """Справжнє фото замість розмитої мініатюри; кешується на диску."""
    big = request.args.get("big") == "1"
    path = cache.path(uid, big)  # за ID користувача, спільні для каналів
    if not os.path.exists(path):
        m = next((m for m in current_members() if m["id"] == uid), None) or store.load_banlist().get(uid)
        if not m or not m.get("has_photo"):
            abort(404)
        try:
            with _avatar_slots:
                data = bridge().avatar(uid, m["access_hash"], big=True) if big else bridge().avatar(uid, m["access_hash"])
        except Exception as e:
            if type(e).__name__ == "FloodWaitError":
                abort(429)  # панель зробить паузу
            abort(502)
        if not data:
            abort(404)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    return send_file(path, mimetype="image/jpeg", max_age=86400)


@app.route("/api/load/cancel", methods=["POST"])
def api_load_cancel():
    _state["cancel"] = True
    return jsonify(ok=True)


def pause(seconds):
    """Пауза між порціями; кнопка «Зупинити» перериває її одразу."""
    _job["pause_until"] = int(time.time() + seconds)
    while time.time() < _job["pause_until"] and not _job["stop"]:
        time.sleep(0.2)
    _job["pause_until"] = 0


def apply_result(mode, member, banlist):
    """Що змінюється після успішної дії над одним акаунтом."""
    if mode == "unban":
        banlist.pop(member["id"], None)
        autoban.set_safe(member)  # щоб автобан не забанив помилково розбаненого знову
    elif mode == "ban":
        banlist[member["id"]] = member
        autoban.remember_thumb(member)
        if config.load_settings().get("clean_on_ban"):
            cache.forget(member["id"])


def mirror_chat():
    return config.channel_chat()


def start_job(mode, targets, mirror=False, channel_op=True):
    """-> текст помилки або None. Черга зберігається на диск, тож її можна продовжити після перезапуску.
    mirror — те саме ще й у чаті каналу; channel_op=False — лише в чаті (повторити банліст)."""
    chat = mirror_chat() if mirror else None
    if mirror and not chat:
        return "Чат для дублювання не обрано (вкладка «Налаштування»)"
    with _lock:
        if _job["running"]:
            return "Попередня операція ще триває"
        _job.update(running=True, total=len(targets), done=0, ok=0, errors=[], action=mode, stop=False,
                    floods=0, delay=config.BAN_DELAY, pause_until=0, chat_ok=0, chat_errors=[],
                    chat=chat["title"] if chat else "")
    extra = {"mirror": mirror, "channel_op": channel_op}
    store.save_queue(mode, targets, **extra)
    batch = max(config.BATCH_SIZE // 2, 1) if chat else config.BATCH_SIZE  # в чат іде вдвічі більше запитів

    def work():
        removed, left = set(), list(targets)
        banlist = store.load_banlist()
        delay = config.BAN_DELAY

        def flush():
            if mode != "unban" and removed:  # забанених більше немає серед підписників
                _state["members"] = [x for x in _state["members"] if x["id"] not in removed]
                store.save_members(_state["members"], _state["complete"])
            store.save_banlist(banlist)
            store.save_queue(mode, left, **extra)

        def slow_down(waited):
            nonlocal delay
            if waited:  # Telegram притиснув ліміт: далі повільніше, щоб не повторювати
                _job["floods"] += 1
                delay = min(delay * 1.5, 6.0)
                _job["delay"] = delay

        try:
            while left and not _job["stop"]:
                m = left[0]
                done_in_channel = False
                if channel_op:
                    try:
                        if mode == "unban":
                            bridge().unban(m["id"], m["access_hash"])
                        else:
                            slow_down(bridge().ban(m["id"], m["access_hash"], kick=(mode == "kick")))
                        _job["ok"] += 1
                        done_in_channel = True
                        removed.add(m["id"])
                        if mode != "unban":
                            _banned_while_loading.add(m["id"])
                        apply_result(mode, m, banlist)
                        store.log_action(m["id"], m["username"], mode, True)
                    except Exception as e:
                        err = f"{type(e).__name__}: {e}"
                        _job["errors"].append({"id": m["id"], "username": m["username"], "error": err})
                        store.log_action(m["id"], m["username"], mode, False, err)
                if chat and (done_in_channel or not channel_op):
                    time.sleep(delay)
                    try:  # збій у чаті не скасовує зроблене в каналі
                        if mode == "unban":
                            bridge().unban(m["id"], m["access_hash"], chat_id=chat["id"])
                        else:
                            slow_down(bridge().ban(m["id"], m["access_hash"], kick=(mode == "kick"), chat_id=chat["id"]))
                        _job["chat_ok"] += 1
                        if not channel_op:
                            _job["ok"] += 1
                        store.log_action(m["id"], m["username"], "chat_" + mode, True, chat["title"])
                    except Exception as e:
                        err = f"{type(e).__name__}: {e}"
                        _job["chat_errors"].append({"id": m["id"], "username": m["username"], "error": err})
                        store.log_action(m["id"], m["username"], "chat_" + mode, False, f"{chat['title']}: {err}")
                left.pop(0)
                _job["done"] += 1
                if _job["done"] % 10 == 0:
                    flush()
                time.sleep(delay)
                if left and _job["done"] % batch == 0:
                    flush()
                    pause(config.BATCH_PAUSE)
        finally:
            flush()
            _channel["ts"] = 0.0  # кількість підписників змінилася
            _job["running"] = False

    threading.Thread(target=work, daemon=True).start()
    return None


def begin(mode, targets, mirror=False, channel_op=True):
    if not targets:
        return jsonify(ok=False, error="Нікого обрано (адмінів і винятки банити не можна)"), 400
    if len(targets) > config.MAX_BAN_PER_JOB:
        return jsonify(ok=False, error=f"За раз не більше {config.MAX_BAN_PER_JOB}"), 400
    error = start_job(mode, targets, mirror=bool(mirror), channel_op=channel_op)
    if error:
        return jsonify(ok=False, error=error), 409
    return jsonify(ok=True, total=len(targets))


@app.route("/api/ban", methods=["POST"])
def api_ban():
    body = request.get_json(silent=True) or {}
    mode = body.get("mode", "ban")
    if mode not in ("ban", "kick"):
        return jsonify(ok=False, error="Невідомий режим"), 400
    ids = set(body.get("ids") or [])
    return begin(mode, [{k: v for k, v in m.items() if k != "safe"}
                        for m in members_view() if m["id"] in ids and not m["admin"] and not m["safe"]],
                 mirror=body.get("mirror"))


@app.route("/api/unban", methods=["POST"])
def api_unban():
    """ids — обрані з банліста; last — скасувати стільки останніх банів."""
    body = request.get_json(silent=True) or {}
    banlist = store.load_banlist()
    if body.get("last"):
        order = [uid for _, uid, _, action, ok, _ in store.all_actions() if ok and action == "ban"]
        ids = list(dict.fromkeys(uid for uid in reversed(order) if uid in banlist))[:max(int(body["last"]), 0)]
    else:
        ids = body.get("ids") or []
    return begin("unban", [banlist[i] for i in ids if i in banlist], mirror=body.get("mirror"))


@app.route("/api/banlist")
def api_banlist():
    last = {}
    for ts, uid, _, action, ok, _ in store.all_actions():
        if ok and action == "ban":
            last[uid] = ts
    items = [dict(public(m), banned_ts=last.get(uid, 0)) for uid, m in store.load_banlist().items()]
    return jsonify(banned=sorted(items, key=lambda m: -m["banned_ts"]))


@app.route("/api/banlist/load", methods=["POST"])
def api_banlist_load():
    with _lock:
        if _state["loading"] or _job["running"]:
            return jsonify(ok=False, error="Дочекайтеся завершення поточної операції"), 409
        _state.update(loading=True, load_count=0, load_error=None, cancel=False)

    def work():
        try:
            started = time.time()
            found, complete = bridge().banned_list(
                lambda n: _state.update(load_count=n), lambda: _state["cancel"])
            print(f"Банліст: {len(found)} за {time.time() - started:.0f} с, повний: {complete}", flush=True)
            fresh = {m["id"]: m for m in found}
            # повний список замінює кеш (розбанені поза застосунком зникають), частковий лише доповнює
            store.save_banlist(fresh if complete else {**store.load_banlist(), **fresh})
        except Exception as e:
            _state["load_error"] = f"{type(e).__name__}: {e}"
        finally:
            _state["loading"] = False

    threading.Thread(target=work, daemon=True).start()
    return jsonify(ok=True)


@app.route("/api/safe", methods=["POST"])
def api_safe():
    body = request.get_json(silent=True) or {}
    member = next((m for m in current_members() if m["id"] == body.get("id")), None)
    if not member:
        return jsonify(ok=False, error="Немає такого підписника"), 404
    autoban.set_safe(member, bool(body.get("safe", True)))
    return jsonify(ok=True)


def settings_view():
    return {"avatar_dir": config.load_settings().get("avatar_dir") or "", "folder": cache.folder(),
            "clean_on_ban": bool(config.load_settings().get("clean_on_ban")), **cache.stats()}


@app.route("/api/settings")
def api_settings():
    return jsonify(settings_view())


@app.route("/api/settings", methods=["POST"])
def api_settings_save():
    body = request.get_json(silent=True) or {}
    if "avatar_dir" in body:
        error = cache.set_folder(str(body["avatar_dir"]))
        if error:
            return jsonify(ok=False, error=error), 400
    if "clean_on_ban" in body:
        config.save_settings(clean_on_ban=bool(body["clean_on_ban"]))
    return jsonify(ok=True, **settings_view())


@app.route("/api/settings/pick-folder", methods=["POST"])
def api_pick_folder():
    """Системний вибір теки (є лише у вікні застосунку)."""
    try:
        import webview
        chosen = webview.windows[0].create_file_dialog(webview.FileDialog.FOLDER)
    except Exception:
        return jsonify(ok=False, error="Вікно вибору недоступне: впишіть шлях вручну"), 400
    return jsonify(ok=True, folder=chosen[0] if chosen else "")


@app.route("/api/settings/clear-cache", methods=["POST"])
def api_clear_cache():
    return jsonify(ok=True, removed=cache.clear(), **settings_view())


_chat_cache = {"key": None, "linked": None, "options": None, "ts": 0.0}


@app.route("/api/chat")
def api_chat():
    """Обраний чат і варіанти (з Telegram, лише на вкладці налаштувань і не під час роботи)."""
    key = (id(_bridge), config.CHANNEL)
    if (_chat_cache["key"] != key or time.time() - _chat_cache["ts"] > 300) and not is_busy():
        try:
            _chat_cache.update(key=key, linked=bridge().linked_chat(), options=bridge().admin_chats(), ts=time.time())
        except Exception as e:
            return jsonify(chat=config.channel_chat(), linked=None, options=[], error=f"{type(e).__name__}: {e}")
    options = _chat_cache["options"] if _chat_cache["key"] == key else []
    return jsonify(chat=config.channel_chat(), linked=_chat_cache["linked"] if _chat_cache["key"] == key else None,
                   options=options or [])


@app.route("/api/chat", methods=["POST"])
def api_chat_save():
    body = request.get_json(silent=True) or {}
    if body.get("id") in (None, ""):
        config.set_channel_chat(None)
        return jsonify(ok=True)
    options = {c["id"]: c for c in (_chat_cache["options"] or [])}
    chat = options.get(body["id"]) or ((_chat_cache["linked"] or {}).get("id") == body["id"] and _chat_cache["linked"])
    if not chat:
        return jsonify(ok=False, error="Оберіть чат зі списку (де ви адмін із правом банити)"), 400
    config.set_channel_chat({"id": chat["id"], "title": chat["title"]})
    return jsonify(ok=True)


@app.route("/api/chat/sync", methods=["POST"])
def api_chat_sync():
    """Повторити в чаті всіх, хто вже в банлісті каналу."""
    if not config.channel_chat():
        return jsonify(ok=False, error="Чат для дублювання не обрано"), 400
    return begin("ban", list(store.load_banlist().values()), mirror=True, channel_op=False)


@app.route("/api/queue")
def api_queue():
    queue = None if _job["running"] else store.load_queue()
    return jsonify(pending=queue and {"mode": queue["mode"], "count": len(queue["targets"])})


@app.route("/api/queue/resume", methods=["POST"])
def api_queue_resume():
    queue = store.load_queue()
    if not queue:
        return jsonify(ok=False, error="Черга порожня"), 400
    return begin(queue["mode"], queue["targets"], mirror=queue.get("mirror"), channel_op=queue.get("channel_op", True))


@app.route("/api/queue/clear", methods=["POST"])
def api_queue_clear():
    if _job["running"]:
        return jsonify(ok=False, error="Спершу зупиніть операцію"), 409
    store.save_queue("ban", [])
    return jsonify(ok=True)


@app.route("/api/job")
def api_job():
    flood_until = getattr(_bridge, "flood_until", 0) if _bridge else 0
    waiting = max(0, int(flood_until - time.time()))
    return jsonify({**{k: v for k, v in _job.items() if k != "stop"}, "waiting": waiting})


@app.route("/api/job/stop", methods=["POST"])
def api_job_stop():
    _job["stop"] = True
    return jsonify(ok=True)


@app.route("/api/actions")
def api_actions():
    return jsonify(actions=store.recent_actions())


def _drop_member(uid):
    if config.load_settings().get("clean_on_ban"):
        cache.forget(uid)
    _state["members"] = [m for m in _state["members"] if m["id"] != uid]
    store.save_members(_state["members"], _state["complete"])


auto = autoban.AutoBan(bridge, lambda: is_busy() or not configured(), _drop_member, mirror_chat)


def on_channel_changed():
    if _bridge is not None and hasattr(_bridge, "reset_channel"):
        _bridge.reset_channel()
    load_channel_data()
    auto.reset()


features.register(app, _state, members_view)
wizard.register(app, bridge, reset_bridge, is_busy, on_channel_changed)


@app.route("/api/autoban")
def api_autoban():
    return jsonify(config=autoban.load_config(), status=auto.status,
                   found=list(auto.found.values())[::-1][:100])


@app.route("/api/autoban", methods=["POST"])
def api_autoban_save():
    error = autoban.save_config(request.get_json(silent=True) or {})
    if error:
        return jsonify(ok=False, error=error), 400
    auto.found.clear()  # правила змінилися: старі позначки вже не актуальні
    auto.wake.set()
    return jsonify(ok=True)


_update = {"manifest": None, "checked": 0.0, "installing": False}


def exit_for_update():
    """Дає відповіді дійти до вікна, закриває сесію Telegram і запускає нову версію."""
    def go():
        time.sleep(1)
        reset_bridge()
        updater.restart()
        os._exit(0)
    threading.Thread(target=go, daemon=True).start()


@app.route("/api/update")
def api_update():
    if not updater.enabled():
        return jsonify(available=None)
    if time.time() - _update["checked"] > 3600:
        _update["checked"] = time.time()
        try:
            _update["manifest"] = updater.check()
        except Exception as e:  # немає мережі чи релізів: це не привід заважати роботі
            print("Перевірка оновлень не вдалася:", e)
    m = _update["manifest"]
    return jsonify(available=m and {"version": m["version"], "notes": m.get("notes", "")})


@app.route("/api/update/apply", methods=["POST"])
def api_update_apply():
    if not updater.enabled() or not _update["manifest"]:
        return jsonify(ok=False, error="Немає доступного оновлення"), 400
    if is_busy():
        return jsonify(ok=False, error="Дочекайтеся завершення поточної операції"), 409
    with _lock:
        if _update["installing"]:
            return jsonify(ok=False, error="Оновлення вже встановлюється"), 409
        _update["installing"] = True
    try:
        updater.install(_update["manifest"])
    except Exception as e:
        _update["installing"] = False
        return jsonify(ok=False, error=str(e)), 500
    exit_for_update()
    return jsonify(ok=True)


if __name__ == "__main__":
    auto.start()
    app.run(host="127.0.0.1", port=8020)
