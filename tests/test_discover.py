import asyncio
import os
import random
import string
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from discover import ALPHABET, children, discover  # noqa: E402


def make_members(n, seed=1):
    rnd = random.Random(seed)
    pool = string.ascii_lowercase + "абвгдежзик"
    return [{"id": i, "name": "".join(rnd.choice(pool) for _ in range(rnd.randint(4, 8)))} for i in range(1, n + 1)]


class FakeTelegram:
    """Відтворює обмеження Telegram: пошук за префіксом, перші 200 результатів, далі порожньо."""

    def __init__(self, members, cap=200):
        self.members, self.cap, self.requests = members, cap, 0

    async def request(self, q, offset):
        self.requests += 1
        found = [m for m in self.members if m["name"].startswith(q)][: self.cap]
        return found[offset: offset + 200]


async def nosleep(_):
    return None


def run(members, **kw):
    fake = FakeTelegram(members)
    got, complete = asyncio.run(discover(fake.request, lambda n: None, kw.pop("cancelled", lambda: False),
                                         sleep=nosleep, **kw))
    return fake, got, complete


class DiscoverTest(unittest.TestCase):
    def test_small_channel_one_request(self):
        fake, got, complete = run(make_members(150))
        self.assertEqual((len(got), complete, fake.requests), (150, True, 1))

    def test_large_channel_fully_enumerated_despite_200_cap(self):
        members = make_members(3000)
        fake, got, complete = run(members)
        self.assertEqual(len(got), 3000)
        self.assertTrue(complete)
        self.assertGreater(fake.requests, 15)

    def test_no_duplicates(self):
        _, got, _ = run(make_members(1000))
        self.assertEqual(len({m["id"] for m in got}), len(got))

    def test_cancel_returns_partial_and_incomplete(self):
        calls = {"n": 0}

        def cancelled():
            calls["n"] += 1
            return calls["n"] > 6

        _, got, complete = run(make_members(3000), cancelled=cancelled)
        self.assertFalse(complete)
        self.assertLess(len(got), 3000)

    def test_depth_limit_marks_incomplete(self):
        same = [{"id": i, "name": "aaaa" + str(i)} for i in range(1, 500)]  # всі збігаються з префіксом «aaaa»
        _, got, complete = run(same, max_depth=2)
        self.assertFalse(complete)
        self.assertGreaterEqual(len(got), 200)


class BanlistPagingTest(unittest.TestCase):
    """Чорний список: сторінки підряд і зупинка, щойно зібрано всю кількість."""

    def test_pages_straight_through_without_prefix_crawl(self):
        members = make_members(5000)
        fake, got, complete = run(members, max_pages=500, enough=lambda n: n >= 5000)
        self.assertEqual((len(got), complete), (5000, True))

    def test_uncapped_server_needs_only_pages(self):
        fake = FakeTelegram(make_members(5000), cap=10 ** 6)
        got, complete = asyncio.run(discover(fake.request, lambda n: None, lambda: False, sleep=nosleep,
                                             max_pages=500, enough=lambda n: n >= 5000))
        self.assertEqual((len(got), complete, fake.requests), (5000, True, 25))

    def test_capped_server_still_completes_and_stops_early(self):
        members = make_members(1500)
        full, _, _ = run(members)
        fake, got, complete = run(members, max_pages=500, enough=lambda n: n >= 1500)
        self.assertEqual((len(got), complete), (1500, True))
        self.assertLessEqual(fake.requests, full.requests)


class SmartOrderTest(unittest.TestCase):
    def test_latin_prefix_not_continued_with_cyrillic(self):
        self.assertTrue(all(not ("а" <= c <= "я") for c in children("li")))
        self.assertTrue(all("а" <= c <= "я" or c in "єіїґё" for c in children("ол")))
        self.assertIn("а", children(""))

    def test_fewer_requests_same_people(self):
        members = make_members(3000)
        fake, got, complete = run(members)
        self.assertEqual((len(got), complete), (3000, True))
        self.assertLess(fake.requests, 900)


if __name__ == "__main__":
    unittest.main()
