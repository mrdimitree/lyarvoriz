"""Обхід обмеження Telegram «200 записів за запит»: перебір пошукових префіксів.

Telegram віддає учасників каналу порціями по 200 і не пускає далі за перші 200 для одного пошукового
запиту. Тож шукаємо за префіксами (a, b, … аб, ав, …) і поглиблюємо запит лише там, де відповідь
впирається у ліміт. Користувачі без імені й ніка (наприклад, частина видалених акаунтів) пошуком
не знаходяться, тому повнота не гарантована.

Щоб не марнувати запити: після латинської літери пробуємо латиницю, цифри й «_», після кириличної лише
кирилицю, а гілки обходимо від тих, де вже видно найбільше людей.
"""
import asyncio
import collections
import heapq
import re

PAGE = 200
MAX_PAGES = 10
LATIN = "abcdefghijklmnopqrstuvwxyz"
CYRILLIC = "абвгґдеєжзиіїйклмнопрстуфхцчшщьюяыэъё"
OTHER = "0123456789_"
ALPHABET = list(LATIN + OTHER + CYRILLIC)
_SPLIT = re.compile(r"[^\w]+")


def children(q, alphabet=ALPHABET):
    """Якими символами є сенс продовжувати префікс: мішанина абеток в одному слові майже не трапляється."""
    for ch in reversed(q):
        if ch in LATIN:
            return [c for c in alphabet if c in LATIN or c in OTHER]
        if ch in CYRILLIC:
            return [c for c in alphabet if c in CYRILLIC]
    return list(alphabet)


def words(member):
    """Слова, за початком яких шукає Telegram: нік, ім'я, прізвище."""
    out = []
    for key in ("username", "first", "last", "name"):
        value = str(member.get(key) or "").lower()
        if value:
            out.append(value)
            if key != "username":
                out.extend(w for w in _SPLIT.split(value) if w and w != value)
    return out


async def discover(request_page, progress, cancelled, root="", alphabet=ALPHABET, max_depth=4,
                   max_requests=6000, pause=0.4, sleep=asyncio.sleep, max_pages=MAX_PAGES, enough=lambda n: False):
    """request_page(q, offset) -> список dict з ключем id. root — з якого префікса почати
    (порожній = усі підписники). -> (список, повний_чи_ні)."""
    seen = {}
    index = []  # слова вже знайдених: за ними видно, які гілки обіцяють найбільше
    queue = [(0, 0, 0, root)]
    order = 0
    requests = 0
    complete = True
    capped = False  # з'ясовано, що після 200 записів Telegram нічого не віддає
    while queue:
        if cancelled() or requests >= max_requests:
            complete = False
            break
        q = heapq.heappop(queue)[3]
        lens, offset = [], 0
        for _ in range(max_pages):
            if cancelled():
                break
            page = await request_page(q, offset)
            requests += 1
            lens.append(len(page))
            for m in page:
                if m["id"] not in seen:
                    seen[m["id"]] = m
                    index.extend(words(m))
            progress(len(seen))
            if enough(len(seen)):  # зібрали стільки, скільки Telegram сам нарахував
                return list(seen.values()), True
            if len(page) < PAGE:
                if not page and len(lens) == 2:
                    capped = True
                break
            if capped:  # друга сторінка була б порожньою: не витрачаємо запит
                break
            offset += len(page)
            await sleep(pause)
        truncated = bool(lens) and (lens[-1] >= PAGE or (len(lens) > 1 and lens[-1] == 0))
        if truncated:
            if len(q) - len(root) < max_depth:
                size = len(q)
                counts = collections.Counter(w[size] for w in index if len(w) > size and w.startswith(q))
                for c in children(q, alphabet):
                    order += 1
                    heapq.heappush(queue, (-counts.get(c, 0), size, order, q + c))
            else:
                complete = False
        await sleep(pause)
    return list(seen.values()), complete
