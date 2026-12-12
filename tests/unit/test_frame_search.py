from uuid import UUID, uuid4

import pytest

from tricycle_reaction_db.application.services.frame_search import (
    _Block,
    _buckets,
    _Partition,
    _seek,
)

_PATTERN = bytes(32)


def _partition(owner: UUID, bucket: int, size: int) -> _Partition:
    return _Partition.build(
        uuid4(),
        [(0, "abcdefgh", [owner], [bucket], ["name%_ · "], size, _PATTERN)],
    )


def _page(
    part: _Partition,
    reader: frozenset[UUID],
    term: bytes,
    prefix: bytes,
    hits: dict[bytes, int],
    offset: int,
    limit: int,
) -> tuple[list[int], int]:
    return _buckets(*part.counts(reader, term, prefix, hits), offset, limit)


def test_page_combines_equal_buckets_across_ranges() -> None:
    project = uuid4()
    reader = frozenset([project])
    last = (1 << 40) - 1
    rows = [
        ("abcdefgh", [project], [bucket], ["name%_ · "], list(range(n)), _PATTERN)
        for bucket, n in ((0, 6), (0, 4), (last, 7))
    ]
    index = {k: _Block.build(uuid4(), k, rows) for k in (last >> 12, 0)}

    def page(offset: int, limit: int) -> tuple[list[int], int]:
        return _seek(index, reader, b"%_", b"%_", {}, offset, limit)

    assert page(9, 2) == ([0, last], 9)
    assert page(10, 7) == ([last], 0)
    assert page(17, 1) == ([], 0)
    assert page(10**30, 1) == ([], 0)


def test_index_does_not_match_across_fields_or_double_count_positions() -> None:
    project = uuid4()
    reader = frozenset([project])
    part = _partition(project, 17, 5)
    assert _page(part, reader, b"h/name", b"", {}, 0, 1) == ([], 0)
    for prefix, count in ((b"h/", 2), (b"name%_ \xc2\xb7 ", 2), (b"other/", 0)):

        def page(offset: int, prefix: bytes = prefix) -> tuple[list[int], int]:
            return _page(part, reader, prefix + b"1234", prefix, {_PATTERN: 2}, offset, 5)

        assert page(0) == (([17], 0) if count else ([], 0))
        assert page(count) == ([], 0)
    assert _page(part, reader, b"name", b"", {_PATTERN: 2}, 4, 1) == ([17], 4)
    assert _page(part, reader, b"name", b"", {_PATTERN: 2}, 5, 1) == ([], 0)


def test_reload_searches_unseen_literals_across_all_sources() -> None:
    a, b = uuid4(), uuid4()
    labels = [f"中文!_%共同开头{i:04}共同结尾 · " for i in range(150)]
    part = _Partition.build(
        uuid4(),
        [
            (0, f"key-{i}", [a, b], [i, i + 200], ["unrelated · ", label], 3, _PATTERN)
            for i, label in enumerate(labels)
        ],
    )
    idx = _Partition.load(part.version, part.data[:])
    for i, label in enumerate(labels):
        term = label[1:-3].encode()
        assert _page(idx, frozenset([a, b]), term, b"", {}, 2, 1) == ([i], 2)
        assert _page(idx, frozenset([b]), term, b"", {}, 0, 1) == ([i + 200], 0)
        assert _page(idx, frozenset([a]), term, b"", {}, 0, 1) == ([], 0)
    assert not idx.matches("中文!_%共同开头0150共同结尾".encode()).any()
    assert idx.matches(labels[0].encode()).sum() == 1
    assert not idx.matches(" · key".encode()).any()
    assert not idx.matches("key-100/中文".encode()).any()
    with pytest.raises(ValueError, match="Invalid frame text index"):
        _Partition.load(part.version, part.data[:-1])


def test_large_partition_preserves_source_ids_beyond_32_bit_postings() -> None:
    owner = uuid4()
    part = _Partition.build(
        uuid4(),
        (
            (0, "a" * 64, [owner], [i], ["common-" + "b" * 50 + str(i) + " · "], 1, _PATTERN)
            for i in range(5000)
        ),
    )
    assert part.postings.itemsize == 8
    for term in (b"4999", b"bbbbbbbb4999"):
        assert _page(part, frozenset([owner]), term, b"", {}, 0, 2) == ([4999], 0)


def test_seek_skips_all_earlier_leaf_lookups(monkeypatch: pytest.MonkeyPatch) -> None:
    from tricycle_reaction_db.application.services import frame_search

    monkeypatch.setattr(frame_search, "_SEGMENT_SIZE", 2)
    owner = uuid4()
    rows = [("repeated-xyz-xyz", [owner], [i], ["xyz · "], [0, 1, 2], _PATTERN) for i in range(50)]
    block = _Block.build(uuid4(), 0, rows)
    calls = []
    original = _Partition.matches

    def track(leaf: _Partition, term: bytes):
        calls.append(leaf.buckets.tolist())
        return original(leaf, term)

    monkeypatch.setattr(_Partition, "matches", track)
    assert _seek({0: block}, frozenset([owner]), b"xyz", b"xyz", {}, 143, 6) == ([47, 48, 49], 2)
    assert calls == [[46, 47], [48, 49]]
    calls.clear()
    assert _seek({0: block}, frozenset([owner]), b"xyz", b"xyz", {}, 150, 1) == ([], 0)
    assert calls == []


def test_precomputed_counts_equal_literal_matches_for_every_readable_subset() -> None:
    from itertools import combinations

    a, b, c = uuid4(), uuid4(), uuid4()
    positions = [0, 11, 1234, 51234, 12341234]
    rows = [
        (
            "aa1234",
            [a, b, c],
            [1, 4100, 8300],
            ["x · 12 · ", "y1234 · ", "x · "],
            positions,
            _PATTERN,
        ),
        (
            "abaaba",
            [a, a, c],
            [2, 3, 8400],
            ["é%_ · ", "abaaba/12 · ", "x · "],
            positions,
            _PATTERN,
        ),
        ("q-q", [b, c], [4200, 8500], ["aa/1234 · ", "aa/1234 · "], positions, _PATTERN),
    ]
    blocks = {k: _Block.build(uuid4(), k, rows) for k in range(3)}
    for size in range(4):
        for group in combinations((a, b, c), size):
            reader = frozenset(group)
            for literal in (
                "aa",
                "aba",
                "é%_",
                "y",
                "x · 1",
                "aa/1234",
                "1234",
                "51234",
                "abaaba/12",
                "/1234",
                " · 1234",
                "1234 · 0",
                "/12",
                " · 12",
                "12341234",
            ):
                expected = []
                for key, ids, buckets, labels, _, _ in rows:
                    sources = [
                        (bucket, label)
                        for p, bucket, label in zip(ids, buckets, labels, strict=True)
                        if p in reader
                    ]
                    if not sources:
                        continue
                    for position in positions:
                        if literal in f"{key}/{position}" or any(
                            literal in f"{name}{position}" for _, name in sources
                        ):
                            expected.append(sources[0][0])
                expected.sort()
                term = literal.encode()
                prefix = term.rstrip(b"0123456789")
                numeric = literal[len(prefix.decode()) :]
                n = 0
                if numeric and (not prefix or prefix.endswith((b"/", b" "))):
                    n = sum(
                        str(p).startswith(numeric) if prefix else numeric in str(p)
                        for p in positions
                    )
                for offset in {0, len(expected) // 2, len(expected)}:
                    actual = _seek(
                        blocks, reader, term, prefix, {_PATTERN: n} if n else {}, offset, 3
                    )
                    page = list(dict.fromkeys(expected[offset : offset + 3]))
                    skip = offset - expected.index(page[0]) if page else 0
                    assert actual == (page, skip), (group, literal, offset)
