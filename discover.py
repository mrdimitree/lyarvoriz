"""Обхід обмеження Telegram «200 записів за запит»: перебір пошукових префіксів.

Telegram віддає учасників каналу порціями по 200 і не пускає далі за перші 200 для одного пошукового
запиту. Тож шукаємо за префіксами (a, b, … аб, ав, …) і поглиблюємо запит лише там, де відповідь
впирається у ліміт. Користувачі без імені й ніка (наприклад, частина видалених акаунтів) пошуком
не знаходяться, тому повнота не гарантована.
"""
import asyncio
import collections

PAGE = 200
MAX_PAGES = 10
ALPHABET = (list("abcdefghijklmnopqrstuvwxyz0123456789_")
            + list("абвгґдеєжзиіїйклмнопрстуфхцчшщьюяыэъ"))


async def discover(request_page, progress, cancelled, root="", alphabet=ALPHABET, max_depth=4,
                   max_requests=6000, pause=0.4, sleep=asyncio.sleep, max_pages=MAX_PAGES, enough=lambda n: False):
    """request_page(q, offset) -> список dict з ключем id. root — з якого префікса почати
    (порожній = усі підписники). -> (список, повний_чи_ні)."""
    seen = {}
    queue = collections.deque([root])
    requests = 0
    complete = True
    while queue:
        if cancelled() or requests >= max_requests:
            complete = False
            break
        q = queue.popleft()
        lens, offset = [], 0
        for _ in range(max_pages):
            if cancelled():
                break
            page = await request_page(q, offset)
            requests += 1
            lens.append(len(page))
            for m in page:
                seen.setdefault(m["id"], m)
            progress(len(seen))
            if enough(len(seen)):  # зібрали стільки, скільки Telegram сам нарахував
                return list(seen.values()), True
            if len(page) < PAGE:
                break
            offset += len(page)
            await sleep(pause)
        truncated = bool(lens) and (lens[-1] >= PAGE or (len(lens) > 1 and lens[-1] == 0))
        if truncated:
            if len(q) - len(root) < max_depth:
                queue.extend(q + c for c in alphabet)
            else:
                complete = False
        await sleep(pause)
    return list(seen.values()), complete
