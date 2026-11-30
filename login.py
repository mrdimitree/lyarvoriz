"""Одноразовий вхід в акаунт-адмін. Телефон, код і пароль 2FA вводите самі в цьому вікні."""
from telethon.sync import TelegramClient

import config

if not (config.API_ID and config.API_HASH):
    raise SystemExit("Заповніть TG_API_ID і TG_API_HASH у .env (див. .env.example)")

with TelegramClient(config.SESSION_PATH, config.API_ID, config.API_HASH) as client:
    me = client.get_me()
    print("Увійшли як", me.first_name, f"(@{me.username})" if me.username else "")
