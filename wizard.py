"""Майстер першого запуску: ключі застосунку, вхід в акаунт, вибір каналу."""
import re

from flask import jsonify, render_template, request

import config

ERRORS = {
    "ApiIdInvalidError": "Telegram не прийняв api_id / api_hash: перевірте їх на my.telegram.org",
    "PhoneNumberInvalidError": "Неправильний номер телефону (потрібен формат +380…)",
    "PhoneCodeInvalidError": "Неправильний код",
    "PhoneCodeExpiredError": "Код застарів: надішліть новий",
    "PasswordHashInvalidError": "Неправильний пароль двоетапної перевірки",
}


def _message(e):
    if type(e).__name__ == "FloodWaitError":
        return f"Telegram просить зачекати {e.seconds} с перед наступною спробою"
    return ERRORS.get(type(e).__name__, f"{type(e).__name__}: {e}")


def register(app, get_bridge, reset_bridge, is_busy, on_channel_changed):
    def body():
        return request.get_json(silent=True) or {}

    def run(action):
        try:
            return jsonify(ok=True, **(action() or {}))
        except Exception as e:
            return jsonify(ok=False, error=_message(e)), 400

    def bad(text, code=400):
        return jsonify(ok=False, error=text), code

    @app.route("/setup")
    def setup_page():
        return render_template("setup.html")

    @app.route("/api/setup/status")
    def setup_status():
        has_keys = bool(config.API_ID and config.API_HASH)
        authorized, error = False, None
        if has_keys:
            try:
                authorized = get_bridge().is_authorized()
            except Exception as e:
                error = _message(e)
        return jsonify(has_keys=has_keys, authorized=authorized, channel=config.CHANNEL, error=error)

    @app.route("/api/setup/keys", methods=["POST"])
    def setup_keys():
        api_id, api_hash = str(body().get("api_id", "")).strip(), str(body().get("api_hash", "")).strip()
        if not api_id.isdigit() or not re.fullmatch(r"[0-9a-fA-F]{32}", api_hash):
            return bad("api_id — це число, api_hash — 32 символи з my.telegram.org")
        if is_busy():
            return bad("Дочекайтеся завершення поточної операції", 409)
        reset_bridge()
        config.save_settings(api_id=int(api_id), api_hash=api_hash)
        return jsonify(ok=True)

    @app.route("/api/setup/phone", methods=["POST"])
    def setup_phone():
        phone = re.sub(r"[^\d+]", "", str(body().get("phone", "")))
        if len(phone) < 8:
            return bad("Впишіть номер телефону")
        return run(lambda: get_bridge().send_code(phone))

    @app.route("/api/setup/code", methods=["POST"])
    def setup_code():
        code = re.sub(r"\D", "", str(body().get("code", "")))
        if not code:
            return bad("Впишіть код")
        return run(lambda: {"step": get_bridge().sign_in_code(code)})

    @app.route("/api/setup/password", methods=["POST"])
    def setup_password():
        password = str(body().get("password", ""))
        if not password:
            return bad("Впишіть пароль")
        return run(lambda: get_bridge().sign_in_password(password))

    @app.route("/api/setup/channels")
    def setup_channels():
        return run(lambda: {"channels": get_bridge().admin_channels()})

    @app.route("/api/setup/channel", methods=["POST"])
    def setup_channel():
        channel = str(body().get("id", ""))
        if not re.fullmatch(r"-?\d+", channel):
            return bad("Оберіть канал зі списку")
        if is_busy():
            return bad("Дочекайтеся завершення поточної операції", 409)
        config.save_settings(channel=int(channel))
        on_channel_changed()
        return jsonify(ok=True)

    @app.route("/api/setup/logout", methods=["POST"])
    def setup_logout():
        if is_busy():
            return bad("Дочекайтеся завершення поточної операції", 409)

        def action():
            get_bridge().logout()
            reset_bridge()
            config.save_settings(channel=None)
            on_channel_changed()

        return run(action)
