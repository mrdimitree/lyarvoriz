"""Маршрути «схожі», правила (експорт/імпорт) і статистика."""
import collections
import datetime as dt
import json
import re

from flask import Response, jsonify, request

import autoban
import similar
import store

RULES_FORMAT = "lyarvoriz-rules"


def statistics(actions, rules, today=None):
    """actions: (ts, uid, username, action, ok, note) за порядком запису."""
    today = today or dt.date.today()
    state = {}
    per_day = collections.Counter()
    auto = errors = unbans = 0
    for ts, uid, username, action, ok, note in actions:
        if not ok:
            errors += 1
            continue
        state[uid] = (action, username or "")
        if action in ("ban", "kick"):
            per_day[dt.date.fromtimestamp(ts)] += 1
            auto += str(note or "").startswith("auto")
        elif action == "unban":
            unbans += 1
    banned = [u for a, u in state.values() if a == "ban"]
    by_rule = collections.Counter()
    for nick in banned:
        by_rule[next((r for r in rules if nick and re.search(r, nick, re.I)), "інші ознаки")] += 1
    days = [today - dt.timedelta(days=i) for i in range(13, -1, -1)]
    return {"banned_now": len(banned), "removed_total": sum(per_day.values()), "auto": auto,
            "unbans": unbans, "errors": errors,
            "days": [{"day": d.strftime("%d.%m"), "count": per_day[d]} for d in days],
            "rules": [{"rule": r, "count": n} for r, n in by_rule.most_common()]}


def register(app, state, get_members):
    @app.route("/api/similar", methods=["POST"])
    def api_similar():
        banned = list(store.load_banlist().values())
        if not banned:
            return jsonify(ok=False, error="Спершу завантажте банліст (вкладка «Забанені»)"), 400
        if not state["members"]:
            return jsonify(ok=False, error="Спершу завантажте підписників"), 400
        return jsonify(ok=True, **similar.analyze(banned, get_members()))

    @app.route("/api/rules/export")
    def api_rules_export():
        cfg = autoban.load_config()
        body = {"format": RULES_FORMAT, "version": 1, "rules": cfg["rules"], "min_id": cfg["min_id"],
                "banned_avatars": cfg["banned_avatars"]}  # без винятків: це ваші люди
        return Response(json.dumps(body, ensure_ascii=False, indent=2), mimetype="application/json",
                        headers={"Content-Disposition": "attachment; filename=lyarvoriz-rules.json"})

    @app.route("/api/rules/import", methods=["POST"])
    def api_rules_import():
        body = request.get_json(silent=True) or {}
        rules = body.get("rules")
        if body.get("format") != RULES_FORMAT and "add" not in body:
            return jsonify(ok=False, error="Це не файл правил Лярворіза"), 400
        rules = body.get("add", rules)
        if not isinstance(rules, list) or not all(isinstance(r, str) for r in rules) or len(rules) > 200:
            return jsonify(ok=False, error="У файлі немає списку правил"), 400
        current = autoban.load_config()["rules"]
        new = [r for r in rules if r not in current]
        # лише додаємо правила; увімкнення й режим автобану чужий файл не змінює
        error = autoban.save_config({"rules": current + new})
        if error:
            return jsonify(ok=False, error=error), 400
        return jsonify(ok=True, added=len(new))

    @app.route("/api/stats")
    def api_stats():
        return jsonify(statistics(store.all_actions(), autoban.load_config()["rules"]))
