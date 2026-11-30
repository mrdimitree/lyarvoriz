"""Локальна панель чистки підписників каналу. Слухає лише 127.0.0.1."""
import os
import sys
import threading
import time

from flask import Flask, abort, jsonify, redirect, render_template, request, send_file

import autoban
import config
import store
import updater
import wizard
from version import VERSION

# у зібраному .exe шаблони розпаковуються в тимчасову теку PyInstaller
app = Flask(__name__, template_folder=os.path.join(
    getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "templates"))

_bridge = None
_state = {"members": [], "loaded_ts": 0, "complete": True, "loading": False, "load_count": 0,
          "load_error": None, "cancel": False, "search_ids": []}
_job = {"running": False, "total": 0, "done": 0, "ok": 0, "errors": [], "action": "", "stop": False,
        "floods": 0, "delay": 0.0}
_lock = threading.Lock()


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


@app.route("/api/state")
def api_state():
    try:
        info = bridge().channel_info()
        error = None
    except Exception as e:
        info, error = None, str(e)
    return jsonify(channel=info, error=error, members=len(_state["members"]),
                   loaded_ts=_state["loaded_ts"], complete=_state["complete"], loading=_state["loading"],
                   load_count=_state["load_count"], load_error=_state["load_error"], search_ids=_state["search_ids"],
                   ban_delay=config.BAN_DELAY)


@app.route("/api/members")
def api_members():
    return jsonify(members=[{k: v for k, v in m.items() if k != "access_hash"} for m in _state["members"]])


@app.route("/api/load", methods=["POST"])
def api_load():
    with _lock:
        if _state["loading"]:
            return jsonify(ok=False, error="Вже завантажується"), 409
        _state.update(loading=True, load_count=0, load_error=None, cancel=False)

    def work():
        try:
            members, complete = bridge().fetch_members(
                lambda n: _state.update(load_count=n), lambda: _state["cancel"])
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
    return jsonify(ok=True)


@app.route("/api/avatar/<int:uid>")
def api_avatar(uid):
    """Повнорозмірний (малий) аватар за кліком; кешується на диску."""
    folder = os.path.join(config.DATA_DIR, "avatars")  # за ID користувача, спільні для каналів
    path = os.path.join(folder, f"{uid}.jpg")
    if not os.path.exists(path):
        m = next((m for m in _state["members"] if m["id"] == uid), None)
        if not m or not m.get("has_photo"):
            abort(404)
        try:
            data = bridge().avatar(uid, m["access_hash"])
        except Exception:
            abort(502)
        if not data:
            abort(404)
        os.makedirs(folder, exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
    return send_file(path, mimetype="image/jpeg", max_age=86400)


@app.route("/api/load/cancel", methods=["POST"])
def api_load_cancel():
    _state["cancel"] = True
    return jsonify(ok=True)


@app.route("/api/ban", methods=["POST"])
def api_ban():
    body = request.get_json(silent=True) or {}
    mode = body.get("mode", "ban")
    if mode not in ("ban", "kick", "unban"):
        return jsonify(ok=False, error="Невідомий режим"), 400
    ids = set(body.get("ids") or [])
    by_id = {m["id"]: m for m in _state["members"]}
    targets = [by_id[i] for i in ids if i in by_id and (mode == "unban" or not by_id[i]["admin"])]
    if not targets:
        return jsonify(ok=False, error="Нікого обрано (адмінів банити не можна)"), 400
    if len(targets) > config.MAX_BAN_PER_JOB:
        return jsonify(ok=False, error=f"За раз не більше {config.MAX_BAN_PER_JOB}"), 400
    with _lock:
        if _job["running"]:
            return jsonify(ok=False, error="Попередня операція ще триває"), 409
        _job.update(running=True, total=len(targets), done=0, ok=0, errors=[], action=mode, stop=False,
                    floods=0, delay=config.BAN_DELAY)

    def work():
        removed = set()
        delay = config.BAN_DELAY
        try:
            for m in targets:
                if _job["stop"]:
                    break
                try:
                    if mode == "unban":
                        bridge().unban(m["id"], m["access_hash"])
                    else:
                        waited = bridge().ban(m["id"], m["access_hash"], kick=(mode == "kick"))
                        if waited:  # Telegram притиснув ліміт: далі повільніше, щоб не повторювати
                            _job["floods"] += 1
                            delay = min(delay * 1.5, 6.0)
                            _job["delay"] = delay
                    _job["ok"] += 1
                    removed.add(m["id"])
                    if mode == "ban":
                        autoban.remember_thumb(m)
                    store.log_action(m["id"], m["username"], mode, True)
                except Exception as e:
                    err = f"{type(e).__name__}: {e}"
                    _job["errors"].append({"id": m["id"], "username": m["username"], "error": err})
                    store.log_action(m["id"], m["username"], mode, False, err)
                _job["done"] += 1
                if len(removed) % 10 == 0 and mode != "unban":  # частково зберігаємо, щоб перезапуск не втратив прогрес
                    _state["members"] = [x for x in _state["members"] if x["id"] not in removed]
                    store.save_members(_state["members"], _state["complete"])
                time.sleep(delay)
        finally:
            if mode != "unban" and removed:  # забанених більше немає серед підписників
                _state["members"] = [m for m in _state["members"] if m["id"] not in removed]
                store.save_members(_state["members"], _state["complete"])
            _job["running"] = False

    threading.Thread(target=work, daemon=True).start()
    return jsonify(ok=True, total=len(targets))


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
    _state["members"] = [m for m in _state["members"] if m["id"] != uid]
    store.save_members(_state["members"], _state["complete"])


auto = autoban.AutoBan(bridge, lambda: is_busy() or not configured(), _drop_member)


def on_channel_changed():
    if _bridge is not None and hasattr(_bridge, "reset_channel"):
        _bridge.reset_channel()
    load_channel_data()
    auto.reset()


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
