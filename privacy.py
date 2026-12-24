"""Checks on typed text, and exports that do not single people out."""
import csv
import io
import re
from collections import Counter

SMALL = 5                       # counts below this are never shown exactly
HIDDEN = 'Withheld'

DATES = re.compile(r'\b(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})\b')
LONG_NUMBER = re.compile(r'\d(?:[\s().\-/]{0,3}\d){6,}')     # phone or ID, spaced or not
PLATE = re.compile(r'\bK[A-Z]{2}\s?\d{3}\s?[A-Z]\b', re.I)
EMAIL = re.compile(r'\S+@\S+')
TITLED = re.compile(r'\b(?:Mr|Mrs|Ms|Miss|Dr|Mzee|Mama|Baba|Bw|Bi)\b\.?\s+[A-Z][a-z]+')
TWO_CAPITALS = re.compile(r"\b[A-Z][a-z']+\s+[A-Z][a-z']+\b")


def has_identifier(text):
    text = DATES.sub(' ', text)
    return any(p.search(text) for p in (LONG_NUMBER, PLATE, EMAIL))


def possible_name(text):
    m = TITLED.search(text) or TWO_CAPITALS.search(text)
    return m.group(0) if m else ''


# ------------------------------------------------------------------- exports
def _cell(v):
    s = str('' if v is None else v)
    return "'" + s if re.match(r'[=+\-@\t\r]', s) else s


def to_csv(rows):
    out = io.StringIO()
    csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator='\r\n').writerows(
        [_cell(c) for c in r] for r in rows)
    return '\ufeff' + out.getvalue()


def _ambiguous(hidden):
    """Could a reader who knows the total work out any hidden count?"""
    small = sum(1 for n in hidden if n < SMALL)
    big = len(hidden) - small
    total, least = sum(hidden), small + SMALL * big
    if len(hidden) < 2 or total == least:
        return False
    return bool(big) or total < (SMALL - 1) * small


def protect(counts):
    """Hide counts below 5, plus enough others that totals do not reveal them.

    Returns (shown counts, shown total). `counts` must add up to the total.
    """
    total = sum(counts.values())
    if total == 0:
        return {k: 0 for k in counts}, 0
    if total < SMALL:
        return {k: HIDDEN for k in counts}, '<%d' % SMALL
    small = [k for k, n in counts.items() if 0 < n < SMALL]
    if not small:
        return dict(counts), total
    hidden = list(small)
    for k in sorted((k for k, n in counts.items() if n >= SMALL), key=counts.get):
        if _ambiguous([counts[h] for h in hidden]):
            break
        hidden.append(k)
    if not _ambiguous([counts[h] for h in hidden]):
        return {k: HIDDEN for k in counts}, HIDDEN
    # Zeros are hidden too: "0" beside "<5" would say who is NOT in a small group.
    return {k: (n if k not in hidden and n else '<%d' % SMALL if n < SMALL else HIDDEN)
            for k, n in counts.items()}, total


def protect_rows(rows, keys):
    """Hide identifying columns, last key first, until 5+ rows look alike.

    `rows` are dicts. Rows still too rare once every key is hidden are left out.
    Returns (rows kept, number left out as text).
    """
    done, pending = [], [dict(r) for r in rows]
    for depth in range(len(keys) + 1):
        if depth:
            for r in pending:
                r[keys[len(keys) - depth]] = HIDDEN
        groups = Counter(tuple(r[k] for k in keys) for r in pending)
        done += [r for r in pending if groups[tuple(r[k] for k in keys)] >= SMALL]
        pending = [r for r in pending if groups[tuple(r[k] for k in keys)] < SMALL]
    left = len(pending)
    return done, '0' if not left else '<%d' % SMALL
