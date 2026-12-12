"""Weighted prefix sums over suffixes for ordered ranges of shared frames."""

import re
import struct
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import groupby
from operator import itemgetter
from uuid import UUID

# Each record references a substring of a shared byte pool and the cumulative
# weight through that record. Both positive and negative events are possible.
_ENTRY = struct.Struct("<IIq")
_LENGTH = struct.Struct("<I")
_GATE = struct.Struct("<16sIII")
_BOUNDARY = re.compile(rb"(?<=[/ ])([0-9]+)")
_Events = dict[bytes, int]
_Gate = tuple[UUID, frozenset[UUID], frozenset[UUID]]
_Fields = dict[bytes, set[UUID]]


def _common(a: bytes, b: bytes) -> int:
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    return i


def _branches(
    items: list[tuple[bytes, set[UUID]]], depth: int = 0
) -> Iterator[tuple[bytes, bytes, frozenset[UUID]]]:
    """Edges of a compressed trie. Every prefix along an edge has the same owners."""
    for _, group in groupby((p for p in items if len(p[0]) > depth), lambda p: p[0][depth]):
        children = list(group)
        end = _common(children[0][0], children[-1][0])
        owners = frozenset(owner for _, ids in children for owner in ids)
        yield children[0][0][:depth], children[0][0][:end], owners
        if len(children) > 1:
            yield from _branches(children, end)


@lru_cache(maxsize=2048)
def _numbers(positions: tuple[int, ...]) -> tuple[dict[bytes, int], dict[bytes, int]]:
    # Pure one-to-three digit searches already use the 0070 rank tree.
    plain: Counter[bytes] = Counter()
    prefixes: Counter[bytes] = Counter()
    for position in positions:
        n = str(position).encode()
        prefixes.update(n[:i] for i in range(1, len(n) + 1))
        if len(n) >= 4:
            plain.update({n[i:j] for i in range(len(n)) for j in range(i + 4, len(n) + 1)})
    return dict(plain), dict(prefixes)


@dataclass(slots=True)
class _Series:
    text: _Events = field(default_factory=dict)
    exact: _Events = field(default_factory=dict)
    tails: dict[bytes, _Events] = field(default_factory=lambda: defaultdict(dict))


def _edge(events: _Events, low: bytes, high: bytes, weight: int) -> None:
    events[high] = events.get(high, 0) + weight
    if low:
        events[low] = events.get(low, 0) - weight


def _overlaps(fields: _Fields, prefixes: dict[bytes, int]) -> set[tuple[bytes, bytes, int]]:
    overlaps: set[tuple[bytes, bytes, int]] = set()
    for word in fields:
        for run in _BOUNDARY.finditer(word):
            for length in range(1, len(run[0]) + 1):
                digits = run[0][:length]
                if digits not in prefixes:
                    break
                for start in range(run.start()):
                    suffix = word[start : run.start()]
                    if any(w.endswith(suffix) for w in fields):
                        overlaps.add((suffix + digits, suffix, prefixes[digits]))
    return overlaps


class CountBuilder:
    """Build all readable alternatives without enumerating project subsets."""

    def __init__(self) -> None:
        self._series: dict[_Gate, _Series] = defaultdict(_Series)
        self._pool = bytearray()
        self._offsets: dict[bytes, int] = {}

    def _remember(self, token: bytes) -> None:
        if token not in self._offsets:
            self._offsets[token] = len(self._pool)
            self._pool.extend(token)

    def add(
        self, owner: UUID, preceding: frozenset[UUID], fields: _Fields, positions: tuple[int, ...]
    ) -> None:
        """Each candidate wins iff it is readable and all earlier owners are hidden."""

        def series(owners: frozenset[UUID]) -> _Series:
            return self._series[owner, preceding, frozenset() if owner in owners else owners]

        fixed = series(frozenset())
        size = len(positions)
        plain, prefixes = _numbers(positions)
        suffixes: list[bytes] = []
        for word in fields:
            start = len(self._pool)
            self._pool.extend(word)
            for i in range(len(word)):
                suffix = word[i:]
                self._offsets.setdefault(suffix, start + i)
                suffixes.append(suffix)
            self._remember(word[::-1])

        if len(fields) == 2 and all(owner in ids for ids in fields.values()):
            # For any query, matching suffixes are consecutive. Each contributes
            # +size, and each adjacent matching pair contributes -size at its
            # longest common prefix. This counts the slice exactly once.
            events = fixed.text
            previous = b""
            for suffix in sorted(suffixes):
                if suffix == previous:
                    continue
                events[suffix] = events.get(suffix, 0) + size
                if previous and previous[0] == suffix[0]:
                    low = suffix[: _common(previous, suffix)]
                    events[low] = events.get(low, 0) - size
                previous = suffix
            # Keys end in '/' and labels in a space. Their nonempty reversed
            # prefixes cannot overlap. No materialization of key x frame text.
            for word in fields:
                reverse = word[::-1]
                for digits, count in prefixes.items():
                    table = fixed.tails[digits]
                    table[reverse] = table.get(reverse, 0) + count
        else:
            # Different aliases can be readable in any combination. Store one
            # union of matching owners on each edge, even for repeated names.
            tagged = [(word[i:], ids) for word, ids in fields.items() for i in range(len(word))]
            for low, high, owners in _branches(sorted(tagged, key=itemgetter(0))):
                _edge(series(owners).text, low, high, size)
            reverse_fields = [(word[::-1], ids) for word, ids in fields.items()]
            for low, high, owners in _branches(sorted(reverse_fields, key=itemgetter(0))):
                tables = series(owners).tails
                for digits, count in prefixes.items():
                    _edge(tables[digits], low, high, count)

        # An exact adjustment is needed if a number also matches inside a
        # filename/key, or if a filename contains a literal frame separator.
        def adjust(token: bytes, owners: frozenset[UUID], delta: int) -> None:
            table = series(owners).exact
            table[token] = table.get(token, 0) + delta

        for token, count in plain.items():
            adjust(token, frozenset(), count)
            matches = frozenset(p for w, ids in fields.items() if token in w for p in ids)
            if matches:
                adjust(token, matches, -count)
        # Remove the intersection using |A or B| - |A| - |B|. A and B
        # are "some readable name contains it" and "some readable suffix
        # followed by the frame number contains it", respectively.
        for token, suffix, count in _overlaps(fields, prefixes):
            names = frozenset(p for w, ids in fields.items() if token in w for p in ids)
            ends = frozenset(p for w, ids in fields.items() if w.endswith(suffix) for p in ids)
            adjust(token, names | ends, count)
            adjust(token, names, -count)
            adjust(token, ends, -count)

    def _write(self, stream: bytearray, events: _Events) -> None:
        stream.extend(_LENGTH.pack(len(events)))
        total = 0
        for token in sorted(events):
            total += events[token]
            self._remember(token)
            stream.extend(_ENTRY.pack(self._offsets[token], len(token), total))

    def encode(self) -> bytes:
        tables = bytearray(_LENGTH.pack(len(self._series)))
        for (owner, hidden, required), series in self._series.items():
            tables.extend(_GATE.pack(owner.bytes, len(hidden), len(required), len(series.tails)))
            tables.extend(b"".join(p.bytes for p in (*hidden, *required)))
            self._write(tables, series.text)
            self._write(tables, series.exact)
            for digits, counts in series.tails.items():
                tables.extend(_LENGTH.pack(len(digits)))
                tables.extend(digits)
                self._write(tables, counts)
        return _LENGTH.pack(len(self._pool)) + self._pool + tables


@dataclass(frozen=True, slots=True)
class _Table:
    pool: memoryview
    records: memoryview
    count: int

    def weight(self, needle: bytes, *, exact: bool = False) -> int:
        def bound(right: bool) -> int:
            lo, hi = 0, self.count
            while lo < hi:
                mid = (lo + hi) // 2
                start, length, _ = _ENTRY.unpack_from(self.records, mid * _ENTRY.size)
                if not exact:
                    length = min(length, len(needle))
                key = bytes(self.pool[start : start + length])
                if key < needle or (right and key == needle):
                    lo = mid + 1
                else:
                    hi = mid
            return _ENTRY.unpack_from(self.records, (lo - 1) * _ENTRY.size)[2] if lo else 0

        return bound(True) - bound(False)


@dataclass(frozen=True, slots=True)
class _Counts:
    owner: UUID
    hidden: frozenset[UUID]
    required: frozenset[UUID]
    text: _Table
    exact: _Table
    tails: dict[bytes, _Table]


class RangeCounts:
    def __init__(self, data: memoryview) -> None:
        cursor = 0

        def take(n: int) -> memoryview:
            nonlocal cursor
            cursor += n
            if cursor > len(data):
                raise ValueError("Truncated frame count index")
            return data[cursor - n : cursor]

        def number() -> int:
            return int(_LENGTH.unpack(take(_LENGTH.size))[0])

        def table() -> _Table:
            count = number()
            return _Table(pool, take(count * _ENTRY.size), count)

        pool = take(number())
        self.series: list[_Counts] = []
        for _ in range(number()):
            owner, n, m, k = _GATE.unpack(take(_GATE.size))
            hidden = frozenset(UUID(bytes=bytes(take(16))) for _ in range(n))
            required = frozenset(UUID(bytes=bytes(take(16))) for _ in range(m))
            text, exact = table(), table()
            tails = {bytes(take(number())): table() for _ in range(k)}
            self.series.append(_Counts(UUID(bytes=owner), hidden, required, text, exact, tails))
        if cursor != len(data):
            raise ValueError("Invalid frame count index")

    def count(self, projects: frozenset[UUID], term: bytes, prefix: bytes) -> int:
        total = 0
        digits = term[len(prefix) :] if prefix.endswith((b"/", b" ")) else b""
        for group in self.series:
            if (
                group.owner not in projects
                or not group.hidden.isdisjoint(projects)
                or (group.required and group.required.isdisjoint(projects))
            ):
                continue
            total += group.text.weight(term)
            if group.exact.count:
                total += group.exact.weight(term, exact=True)
            if digits and (tails := group.tails.get(digits)):
                total += tails.weight(prefix[::-1])
        return total
