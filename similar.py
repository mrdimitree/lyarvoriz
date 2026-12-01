"""«Знайти схожих»: вчиться на вже забанених і оцінює нинішніх підписників.

Ознаки: нік тієї ж будови (шаблон виводиться з груп забанених), аватарка, схожа на ту, що мали
кілька забанених (перцептивний хеш мініатюри), і «свіжий» ID. Бал лише сортує: вирішує людина.
"""
import base64
import collections
import io
import re

from autoban import HUMAN_SAMPLES

FRESH_ID = 7_500_000_000
MIN_GROUP = 5      # стільки забаненим має мати ніки однієї будови, щоб з неї вийшов шаблон
MIN_AVATARS = 3    # стільки забаненим має мати схожу аватарку, щоб вона стала ознакою
MAX_DISTANCE = 4   # з 64 бітів


def _runs(text):
    out = []
    for ch in text:
        kind = "9" if ch.isdigit() else "a" if ch.isalpha() else "_"
        if out and out[-1][0] == kind:
            out[-1][1] += 1
        else:
            out.append([kind, 1])
    return tuple((k, n) for k, n in out)


def _build_pattern(nicks):
    """Ніки однакової будови -> регулярка: де символ майже завжди той самий, фіксуємо його."""
    parts = []
    for column in zip(*nicks):
        char, count = collections.Counter(column).most_common(1)[0]
        if count / len(column) >= 0.9:
            parts.append((re.escape(char), False))
        elif all(c.isdigit() for c in column):
            parts.append((r"\d", True))
        else:
            parts.append(("[a-z]" if all(c.isalpha() for c in column) else "[a-z0-9_]", True))
    out, i = "", 0
    while i < len(parts):
        token, is_class = parts[i]
        j = i + 1
        while is_class and j < len(parts) and parts[j] == parts[i]:
            j += 1
        out += token + ("{%d}" % (j - i) if j - i > 1 else "")
        i = j
    return "^" + out + "$"


def learn_patterns(banned):
    groups = collections.defaultdict(list)
    for m in banned:
        nick = (m.get("username") or "").lower()
        if len(nick) >= 6 and any(c.isdigit() for c in nick):  # без цифр будова надто «людська»
            groups[(nick[:2], _runs(nick[2:]))].append(nick)
    patterns = {}
    for nicks in groups.values():
        if len(nicks) < MIN_GROUP:
            continue
        pattern = _build_pattern(nicks)
        if not any(re.search(pattern, s, re.I) for s in HUMAN_SAMPLES):
            patterns[pattern] = max(patterns.get(pattern, 0), len(nicks))
    return sorted(patterns.items(), key=lambda kv: -kv[1])


def scan_prefixes(banned):
    """З чого починаються ніки забанених родин: лише ці префікси й треба шукати в Telegram."""
    found = []
    for pattern, count in learn_patterns(banned):
        literal = re.match(r"\^([a-z0-9_]*)", pattern).group(1)
        if len(literal) >= 2:
            found.append(literal)
    keep = []
    for prefix in sorted(set(found), key=len):
        if not any(prefix.startswith(shorter) for shorter in keep):  # «li» уже охоплює «lik»
            keep.append(prefix)
    return keep


def avatar_hash(thumb):
    """64-бітний dHash мініатюри (data:URL) або None."""
    if not thumb or "," not in thumb:
        return None
    try:
        from PIL import Image
        image = Image.open(io.BytesIO(base64.b64decode(thumb.split(",", 1)[1]))).convert("L").resize((9, 8))
        px = image.tobytes()
    except Exception:
        return None
    value = 0
    for row in range(8):
        for col in range(8):
            value = (value << 1) | (px[row * 9 + col] > px[row * 9 + col + 1])
    return value


def banned_avatar_hashes(banned):
    hashes = [h for h in (avatar_hash(m.get("thumb")) for m in banned) if h is not None]
    counts = collections.Counter(hashes)
    return [h for h in counts
            if sum(n for other, n in counts.items() if bin(h ^ other).count("1") <= MAX_DISTANCE) >= MIN_AVATARS]


def analyze(banned, members):
    patterns = learn_patterns(banned)
    compiled = [(p, re.compile(p, re.I)) for p, _ in patterns]
    avatars = banned_avatar_hashes(banned)
    matched = collections.Counter()
    suspects = {}
    for m in members:
        if m.get("admin") or m.get("safe"):
            continue
        score, reasons = 0, []
        nick = m.get("username") or ""
        hit = next((p for p, rx in compiled if rx.search(nick)), None) if nick else None
        if hit:
            score += 3
            reasons.append("нік як у забанених")
            matched[hit] += 1
        h = avatar_hash(m.get("thumb"))
        if h is not None and any(bin(h ^ other).count("1") <= MAX_DISTANCE for other in avatars):
            score += 3
            reasons.append("схожа аватарка")
        if score and m["id"] > FRESH_ID:
            score += 1
            reasons.append("свіжий акаунт")
        if score >= 3:
            suspects[m["id"]] = {"score": score, "reasons": reasons}
    return {"patterns": [{"pattern": p, "banned": n, "members": matched[p]} for p, n in patterns],
            "suspects": suspects, "learned_from": len(banned), "avatars": len(avatars)}
