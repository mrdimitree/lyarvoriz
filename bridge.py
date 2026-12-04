"""Міст до Telegram (Telethon): синхронний інтерфейс для Flask, усе async крутиться в окремому потоці."""
import asyncio
import base64
import threading
import time

from telethon import TelegramClient, errors, functions, types, utils

import config
from discover import discover

FAST_PACE, SLOW_PACE = 0.2, 2.0  # пауза між запитами списку, секунд


class TelegramBridge:
    def __init__(self):
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True).start()
        self.client = TelegramClient(config.SESSION_PATH, config.API_ID, config.API_HASH, loop=self._loop)
        self._run(self._connect())
        self._entity = None
        self.flood_until = 0.0  # коли закінчиться поточне очікування FloodWait (для панелі)
        self.list_total = 0  # скільки всього забанених, за даними Telegram
        self._chats = {}
        self.partial = {}  # уже знайдені під час завантаження: панель показує їх одразу
        self.pace = FAST_PACE

    def _run(self, coro, timeout=None):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    async def _connect(self):
        await self.client.connect()

    # ---------- вхід і вибір каналу (майстер налаштування) ----------

    def is_authorized(self):
        return self._run(self.client.is_user_authorized())

    def send_code(self, phone):
        async def go():
            sent = await self.client.send_code_request(phone)
            self._login = (phone, sent.phone_code_hash)
        self._run(go())

    def sign_in_code(self, code):
        """-> "ok" або "password" (потрібен пароль двоетапної перевірки)."""
        async def go():
            phone, code_hash = self._login
            try:
                await self.client.sign_in(phone=phone, code=code, phone_code_hash=code_hash)
            except errors.SessionPasswordNeededError:
                return "password"
            return "ok"
        return self._run(go())

    def sign_in_password(self, password):
        async def go():
            await self.client.sign_in(password=password)
        self._run(go())

    def admin_channels(self):
        async def go():
            out = []
            async for d in self.client.iter_dialogs():
                ent = d.entity
                if not isinstance(ent, types.Channel):
                    continue
                if ent.creator or (ent.admin_rights and ent.admin_rights.ban_users):
                    out.append({"id": utils.get_peer_id(ent), "title": ent.title,
                                "count": ent.participants_count or 0, "broadcast": bool(ent.broadcast)})
            return out
        return self._run(go())

    def logout(self):
        self._run(self.client.log_out())

    def reset_channel(self):
        self._entity = None
        self._chats = {}

    def close(self):
        async def go():
            await self.client.disconnect()
        try:
            self._run(go(), timeout=10)
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)

    async def _channel(self):
        if self._entity is None:
            target = config.CHANNEL
            self._entity = await self.client.get_entity(int(target) if target.lstrip("-").isdigit() else target)
        return self._entity

    def channel_info(self):
        async def go():
            ent = await self._channel()
            full = await self.client.get_participants(ent, limit=0)
            return {"title": getattr(ent, "title", str(ent.id)), "id": ent.id, "count": full.total}
        return self._run(go())

    def _enumerate(self, roots, progress, cancelled, with_bots, recent=False, banned=False):
        """Збирає учасників за пошуковими коренями. -> (список dict, повний_чи_ні)."""
        async def go():
            ent = await self._channel()

            stats = {"requests": 0, "floods": 0, "waited": 0}
            started = time.time()

            async def page(filt, offset):
                while True:
                    try:
                        stats["requests"] += 1
                        return await self.client(functions.channels.GetParticipantsRequest(
                            channel=ent, filter=filt, offset=offset, limit=200, hash=0))
                    except errors.FloodWaitError as e:
                        self.pace = min(self.pace * 2, SLOW_PACE)  # надалі повільніше
                        stats["floods"] += 1
                        stats["waited"] += e.seconds
                        self.flood_until = time.time() + e.seconds + 1  # панель покаже, що ми чекаємо
                        print(f"[FloodWait] список: Telegram просить зачекати {e.seconds} с", flush=True)
                        await asyncio.sleep(e.seconds + 1)
                        self.flood_until = 0.0

            def photo_fields(u):
                ph = getattr(u, "photo", None)
                if not isinstance(ph, types.UserProfilePhoto):
                    return False, ""
                thumb = ""
                if ph.stripped_thumb:
                    try:
                        thumb = "data:image/jpeg;base64," + base64.b64encode(
                            utils.stripped_photo_to_jpg(ph.stripped_thumb)).decode()
                    except Exception:
                        pass
                return True, thumb

            def rows(res, admin_ids):
                users = {u.id: u for u in res.users}
                out = []
                for p in res.participants:
                    # у банлісті замість user_id стоїть peer
                    u = users.get(getattr(p, "user_id", None) or getattr(getattr(p, "peer", None), "user_id", None))
                    if u is None:
                        continue
                    has_photo, thumb = photo_fields(u)
                    out.append({
                        "id": u.id, "access_hash": u.access_hash, "username": u.username or "",
                        "first": u.first_name or "", "last": u.last_name or "",
                        "deleted": bool(u.deleted), "bot": bool(u.bot),
                        "premium": bool(getattr(u, "premium", False)),
                        "status": type(u.status).__name__ if u.status else "",
                        "admin": u.id in admin_ids, "has_photo": has_photo, "thumb": thumb,
                    })
                return out

            admins = await page(types.ChannelParticipantsAdmins(), 0)
            admin_ids = {u.id for u in admins.users}

            total = 0

            async def request(q, offset):
                nonlocal total
                kind = types.ChannelParticipantsKicked if banned else types.ChannelParticipantsSearch
                res = await page(kind(q), offset)
                if banned and not q:
                    total = max(total, res.count)
                    self.list_total = total
                got = rows(res, admin_ids)
                if not banned:
                    self.partial.update({m["id"]: m for m in got})
                return got

            async def pace(_):
                await asyncio.sleep(self.pace)

            if not banned and not recent:
                self.partial = {}
            # чорний список гортається підряд, тож префікси потрібні лише якщо Telegram обірве сторінки
            options = {"max_pages": 500, "enough": lambda n: bool(total) and n >= total} if banned else {}

            if recent:  # найновіші вступники: Telegram віддає лише першу сторінку (до 200)
                got = rows(await page(types.ChannelParticipantsRecent(), 0), admin_ids)
                progress(len(got))
                return got, False
            by_id, complete = {}, True
            for root in roots:
                if cancelled():
                    complete = False
                    break
                base = len(by_id)
                members, ok = await discover(request, lambda n: progress(base + n), cancelled, root=root,
                                             sleep=pace, **options)
                complete = complete and ok
                for m in members:
                    by_id.setdefault(m["id"], m)
            if with_bots:
                for offset in range(0, 2000, 200):  # усі боти одним фільтром, навіть якщо пошук їх не знайшов
                    got = rows(await page(types.ChannelParticipantsBots(), offset), admin_ids)
                    for m in got:
                        by_id.setdefault(m["id"], m)
                    if len(got) < 200:
                        break
            progress(len(by_id))
            print(f"Список: {len(by_id)} за {time.time() - started:.0f} с, запитів {stats['requests']}, "
                  f"лімітів {stats['floods']} ({stats['waited']} с), пауза {self.pace:.1f} с", flush=True)
            return list(by_id.values()), complete
        return self._run(go())

    def fetch_members(self, progress, cancelled=lambda: False):
        """Усі підписники. -> (список dict, повний_чи_ні)."""
        return self._enumerate([""], progress, cancelled, with_bots=True)

    def search_members(self, queries, progress, cancelled=lambda: False):
        """Пошук на боці Telegram за початком слова в імені/ніку, без завантаження всього списку."""
        return self._enumerate(queries, progress, cancelled, with_bots=False)

    def recent_members(self, progress, cancelled=lambda: False):
        """Найновіші підписники (до 200): ліміт Telegram, глибше за цей список він не віддає."""
        return self._enumerate([], progress, cancelled, with_bots=False, recent=True)

    def banned_list(self, progress, cancelled=lambda: False):
        """Усі забанені в каналі (чорний список). -> (список dict, повний_чи_ні)."""
        self.list_total = 0
        return self._enumerate([""], progress, cancelled, with_bots=False, banned=True)

    def avatar(self, uid, access_hash, big=False):
        """Фото профілю (JPEG-байти) або None: мале 160px чи велике."""
        async def go():
            return await self.client.download_profile_photo(
                types.InputPeerUser(uid, access_hash), file=bytes, download_big=big) or None
        return self._run(go())

    async def _target(self, chat_id):
        """Канал, або чат, у який дублюємо бани (chat_id)."""
        if chat_id is None:
            return await self._channel()
        if chat_id not in self._chats:
            self._chats[chat_id] = await self.client.get_entity(chat_id)
        return self._chats[chat_id]

    def linked_chat(self):
        """Зв'язаний чат обговорень каналу: {"id", "title"} або None."""
        async def go():
            ent = await self._channel()
            full = await self.client(functions.channels.GetFullChannelRequest(ent))
            linked = getattr(full.full_chat, "linked_chat_id", None)
            chat = next((c for c in full.chats if c.id == linked), None)
            return {"id": utils.get_peer_id(chat), "title": chat.title} if chat else None
        return self._run(go())

    def admin_chats(self):
        return [c for c in self.admin_channels() if not c["broadcast"]]

    def ban(self, uid, access_hash, kick=False, chat_id=None):
        """Бан назавжди; kick=True — бан і одразу розбан (користувач зможе повернутися).
        chat_id — забанити в чаті, а не в каналі.
        Повертає, скільки секунд довелося чекати через FloodWait (0 — не чекали)."""
        async def go():
            ent = await self._target(chat_id)
            user = types.InputPeerUser(uid, access_hash)
            waited = 0
            for attempt in (1, 2, 3):
                try:
                    await self.client.edit_permissions(ent, user, view_messages=False)
                    if kick:
                        await self.client.edit_permissions(ent, user, view_messages=True)
                    return waited
                except errors.FloodWaitError as e:
                    if attempt == 3:
                        raise
                    wait = e.seconds + 1
                    self.flood_until = time.time() + wait
                    print(f"[FloodWait] Telegram просить зачекати {wait} с "
                          f"(до {time.strftime('%H:%M:%S', time.localtime(self.flood_until))}). Чекаю.", flush=True)
                    await asyncio.sleep(wait)
                    self.flood_until = 0.0
                    waited += wait
        return self._run(go())

    def unban(self, uid, access_hash, chat_id=None):
        async def go():
            ent = await self._target(chat_id)
            await self.client.edit_permissions(ent, types.InputPeerUser(uid, access_hash), view_messages=True)
        return self._run(go())
