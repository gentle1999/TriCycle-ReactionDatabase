"""A versioned substring index shared by all readers of the frame catalogue."""

import asyncio
import mmap
import struct
import tempfile
import zlib
from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import batched
from uuid import UUID

import numpy as np
import numpy.typing as npt
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlmodel.ext.asyncio.session import AsyncSession

from tricycle_reaction_db.application.services.frame_counts import CountBuilder, RangeCounts
from tricycle_reaction_db.core.config import get_settings

_Ints = npt.NDArray[np.int64]
_Slice = tuple[int, str, list[UUID], list[int], list[str], int, bytes]
_Source = tuple[str, list[UUID], list[int], list[str], list[int], bytes]
_PARTS = text("""
    SELECT block, version, payload IS NOT NULL FROM frame_search_block
    WHERE shift = 12 ORDER BY block
""")
_SLICES = text("""
    SELECT result_key, projects, buckets, labels, positions, sha256(array_send(positions))
    FROM frame_catalog_slice WHERE frame_rank_blocks(buckets) && CAST(:children AS bigint[])
""")
_LOAD = text(
    "SELECT block, payload FROM frame_search_block WHERE shift = 12 AND block = ANY(:parts)"
)
_PUBLISH = text("""
    UPDATE frame_search_block SET payload = :payload
    WHERE shift = 12 AND block = :part AND version = :version AND payload IS NULL
""")

# Little-endian format: header, UUIDs, SHA-256 digests, five integer columns,
# packed source/offset postings, then NUL-delimited UTF-8 text.
_HEADER = struct.Struct("<4sIIIII")
_MAGIC = b"FTI1"
_HIDDEN = 1 << 40


def _posting_type(length: int, sources: int) -> str:
    return "<u4" if length.bit_length() + (sources - 1).bit_length() <= 32 else "<u8"


@dataclass(frozen=True, slots=True)
class _Partition:
    version: UUID
    projects: tuple[UUID, ...]
    patterns: tuple[bytes, ...]
    owners: _Ints
    buckets: _Ints
    starts: _Ints
    sizes: _Ints
    pattern_ids: _Ints
    postings: npt.NDArray[np.uint32 | np.uint64]
    bits: int
    data: memoryview
    text_start: int

    @classmethod
    def build(cls, version: UUID, rows: Iterable[_Slice]) -> "_Partition":
        return cls.load(version, cls.encode(rows))

    @staticmethod
    def encode(rows: Iterable[_Slice]) -> bytes:
        projects: dict[UUID, int] = {}
        patterns: dict[bytes, int] = {}
        owners: list[int] = []
        buckets: list[int] = []
        documents: list[bytes] = []
        starts: list[int] = []
        sizes: list[int] = []
        pattern_ids: list[int] = []
        for _, key, ids, blocks, labels, size, digest in rows:
            starts.append(len(owners))
            sizes.append(size)
            pattern_ids.append(patterns.setdefault(digest, len(patterns)))
            # NUL cannot occur in PostgreSQL text. Neither a field nor an
            # alias boundary can manufacture a substring hit.
            head = key.encode() + b"/\0"
            for project, block, label in zip(ids, blocks, labels, strict=True):
                owners.append(projects.setdefault(project, len(projects)))
                buckets.append(block)
                documents.append(head + label.encode() + b"\0")

        # Sort every byte position by its next eight bytes. The overlapping
        # windows are views, only the packed positions need to be persisted.
        body = b"".join(documents)
        length = len(body)
        windows: npt.NDArray[np.uint64] = np.ndarray(
            (length,), ">u8", buffer=body + bytes(7), strides=(1,)
        )
        order = windows.argsort()
        sources = np.repeat(np.arange(len(owners)), [len(d) for d in documents])
        postings = (order | (sources[order] << length.bit_length())).astype(
            _posting_type(length, len(owners))
        )
        header = _HEADER.pack(
            _MAGIC, len(projects), len(patterns), len(owners), len(starts), length
        )
        columns = (owners, buckets, starts, sizes, pattern_ids)
        return b"".join(
            (
                header,
                *(p.bytes for p in projects),
                *patterns,
                *(np.asarray(c, dtype="<i8").tobytes() for c in columns),
                postings.tobytes(),
                body,
            )
        )

    @classmethod
    def load(cls, version: UUID, payload: bytes | memoryview) -> "_Partition":
        data = memoryview(payload)
        magic, projects, patterns, sources, slices, length = _HEADER.unpack_from(payload)
        dtype = np.dtype(_posting_type(length, sources))
        start = _HEADER.size
        digests = start + 16 * projects
        cursor = digests + 32 * patterns
        expected = cursor + (2 * sources + 3 * slices) * 8 + length * (1 + dtype.itemsize)
        if magic != _MAGIC or len(payload) != expected:
            raise ValueError("Invalid frame text index")

        def column(count: int) -> _Ints:
            nonlocal cursor
            values = np.frombuffer(data, "<i8", count, cursor)
            cursor += count * 8
            return values

        project_ids = tuple(UUID(bytes=bytes(data[i : i + 16])) for i in range(start, digests, 16))
        pattern_digests = tuple(bytes(data[i : i + 32]) for i in range(digests, cursor, 32))
        owners, buckets = column(sources), column(sources)
        starts, sizes, pattern_ids = column(slices), column(slices), column(slices)
        return cls(
            version=version,
            projects=project_ids,
            patterns=pattern_digests,
            owners=owners,
            buckets=buckets,
            starts=starts,
            sizes=sizes,
            pattern_ids=pattern_ids,
            postings=np.frombuffer(data, dtype, length, cursor),
            bits=length.bit_length(),
            data=data,
            text_start=len(payload) - length,
        )

    def matches(self, needle: bytes) -> npt.NDArray[np.bool_]:
        mask = (1 << self.bits) - 1
        width = min(8, len(needle))

        def key(posting: np.uint32 | np.uint64) -> bytes:
            start = self.text_start + (int(posting) & mask)
            return bytes(self.data[start : start + width])

        def candidates(chunk: bytes) -> npt.NDArray[np.uint32 | np.uint64]:
            lo = bisect_left(self.postings, chunk, key=key)
            hi = bisect_right(self.postings, chunk, lo, key=key)
            return self.postings[lo:hi]

        found = np.zeros(len(self.owners), dtype=bool)
        postings = candidates(needle[:width])
        if len(needle) > width and len(postings):
            # Avoid verifying a large common filename prefix when the end
            # is selective. Always compare the full literal, including any
            # terminal NUL used to match the prefix of a frame number.
            tail = candidates(needle[-width:])
            shift = 0
            if len(tail) < len(postings):
                postings, shift = tail, len(needle) - width
            for entry in postings:
                pos = (int(entry) & mask) - shift
                start = self.text_start + pos
                if pos >= 0 and self.data[start : start + len(needle)] == needle:
                    found[int(entry) >> self.bits] = True
        else:
            found[postings >> self.bits] = True
        return found

    def counts(
        self, projects: frozenset[UUID], term: bytes, prefix: bytes, hits: dict[bytes, int]
    ) -> tuple[_Ints, _Ints]:
        matched = self.matches(term)
        if not hits and not matched.any():
            return self.buckets[:0], self.sizes[:0]
        visible = np.array([p in projects for p in self.projects])[self.owners]
        # A later readable alias may match, but the first readable source
        # still determines the position of the deduplicated frame.
        first = np.minimum.reduceat(np.where(visible, self.buckets, _HIDDEN), self.starts)
        full = np.logical_or.reduceat(visible & matched, self.starts)
        weights = self.sizes * full
        if hits:
            partial = np.array([hits.get(d, 0) for d in self.patterns])[self.pattern_ids]
            if prefix and prefix != b"/" and not " · ".encode().endswith(prefix):
                suffix = self.matches(prefix + b"\0")
                partial *= np.logical_or.reduceat(visible & suffix, self.starts)
            weights = np.where(full, self.sizes, partial)
        keep = (first < _HIDDEN) & (weights > 0)
        return first[keep], weights[keep]


def _buckets(keys: _Ints, counts: _Ints, offset: int, limit: int) -> tuple[list[int], int]:
    # Only the selected segment is expanded. Equal buckets must stay together.
    order = np.argsort(keys)
    keys = keys[order]
    ends = np.flatnonzero(np.diff(keys, append=_HIDDEN))
    stops = np.cumsum(counts[order])[ends]
    if not len(stops) or offset >= int(stops[-1]):
        return [], 0
    start = int(stops.searchsorted(offset, side="right"))
    stop = int(stops.searchsorted(offset + limit)) + 1
    return keys[ends[start:stop]].tolist(), offset - (int(stops[start - 1]) if start else 0)


_BLOCK = struct.Struct("<4sI")
_SEGMENT = struct.Struct("<QQII")
# Split dense ID ranges at bucket boundaries. Query expansion is confined to
# these small segments even when a single parent contains millions of frames.
_SEGMENT_SIZE = 4096


@dataclass(frozen=True, slots=True)
class _Segment:
    low: int
    high: int
    counts: RangeCounts
    leaf: _Partition


@dataclass(frozen=True, slots=True)
class _Block:
    version: UUID
    data: mmap.mmap
    segments: list[_Segment]

    @classmethod
    def build(cls, version: UUID, block: int, rows: list[_Source]) -> "_Block":
        # A shared slice can have representatives in more than one range.
        # Index all possible winners, retaining every alias with each leaf.
        candidates = sorted(
            (bucket, r, i)
            for r, (_, ids, buckets, _, _, _) in enumerate(rows)
            for i, bucket in enumerate(buckets)
            if bucket >> 12 == block and ids[i] not in ids[:i]
        )
        start = 0
        pieces: list[bytes] = []
        while start < len(candidates):
            stop = min(start + _SEGMENT_SIZE, len(candidates))
            while stop < len(candidates) and candidates[stop][0] == candidates[stop - 1][0]:
                stop += 1
            section = candidates[start:stop]
            builder = CountBuilder()
            leaves: dict[int, _Slice] = {}
            for _, r, i in section:
                key, ids, buckets, labels, positions, digest = rows[r]
                leaves[r] = (0, key, ids, buckets, labels, len(positions), digest)
                owner = ids[i]
                preceding = frozenset(ids[:i])
                fields = {key.encode() + b"/": {owner}}
                for project, label in zip(ids, labels, strict=True):
                    if project not in preceding:
                        fields.setdefault(label.encode(), set()).add(project)
                builder.add(owner, preceding, fields, tuple(positions))
            ranks = builder.encode()
            del builder
            leaf = _Partition.encode(leaves.values())
            pieces.extend(
                (_SEGMENT.pack(section[0][0], section[-1][0], len(ranks), len(leaf)), ranks, leaf)
            )
            start = stop
        return cls.load(version, _BLOCK.pack(b"FRC1", len(pieces) // 3) + b"".join(pieces))

    @classmethod
    def restore(cls, version: UUID, blob: bytes) -> "_Block":
        return cls.load(version, zlib.decompress(blob))

    @classmethod
    def load(cls, version: UUID, payload: bytes) -> "_Block":
        magic, count = _BLOCK.unpack_from(payload)
        if magic != b"FRC1":
            raise ValueError("Invalid frame count block")
        with tempfile.TemporaryFile(dir=get_settings().runtime.frame_index_directory) as file:
            file.write(payload)
            file.flush()
            data = mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ)
        view = memoryview(data)
        cursor = _BLOCK.size
        segments = []
        for _ in range(count):
            low, high, n, m = _SEGMENT.unpack_from(view, cursor)
            cursor += _SEGMENT.size
            ranks = RangeCounts(view[cursor : cursor + n])
            cursor += n
            leaf = _Partition.load(version, view[cursor : cursor + m])
            cursor += m
            segments.append(_Segment(low, high, ranks, leaf))
        if cursor != len(data):
            raise ValueError("Invalid frame count block size")
        return cls(version, data, segments)


def _seek(
    blocks: dict[int, _Block],
    projects: frozenset[UUID],
    term: bytes,
    prefix: bytes,
    hits: dict[bytes, int],
    offset: int,
    limit: int,
) -> tuple[list[int], int]:
    result: list[int] = []
    skip = 0
    # Independent of the number of matching slices in skipped segments.
    for k in sorted(blocks):
        for segment in blocks[k].segments:
            total = segment.counts.count(projects, term, prefix)
            if offset >= total:
                offset -= total
                continue
            take = min(limit, total - offset)
            keys, weights = segment.leaf.counts(projects, term, prefix, hits)
            local = (keys >= segment.low) & (keys <= segment.high)
            buckets, left = _buckets(keys[local], weights[local], offset, take)
            if not result:
                skip = left
            result.extend(buckets)
            limit -= take
            if not limit:
                return result, skip
            offset = 0
    return result, skip


class FrameSearchIndex:
    """Always consult the same snapshot as the page and its source checks."""

    def __init__(self) -> None:
        self._parts: dict[int, _Block] = {}
        self._refresh = asyncio.Lock()

    async def _load(self, session: AsyncSession) -> tuple[dict[int, _Block], list[int]]:
        revisions = (await session.execute(_PARTS)).all()
        versions = {k: v for k, v, _ in revisions}
        pending = [k for k, _, ready in revisions if not ready]
        async with self._refresh:
            parts = {k: p for k, p in self._parts.items() if versions.get(k) == p.version}
            # Bound the transient byte buffers during restart and backfill.
            for batch in batched([k for k, _, ready in revisions if ready and k not in parts], 4):
                blobs = await session.execute(_LOAD, {"parts": list(batch)})
                for k, blob in blobs:
                    parts[k] = await asyncio.to_thread(_Block.restore, versions[k], blob)
            for k in pending:
                if k in parts:
                    continue
                children = list(range(k << 4, (k + 1) << 4))
                rows = await session.execute(_SLICES, {"children": children})
                parts[k] = await asyncio.to_thread(
                    _Block.build, versions[k], k, list(rows.tuples())
                )
            self._parts = parts
            return parts, pending

    async def warm(self, session: AsyncSession) -> None:
        await self._load(session)

    async def synchronize(self, factory: async_sessionmaker[AsyncSession]) -> None:
        """Build outside write transactions and publish only still-current snapshots."""
        async with factory() as reader:
            await reader.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            parts, pending = await self._load(reader)
        for k in pending:
            payload = await asyncio.to_thread(zlib.compress, parts[k].data, 1)
            async with factory.begin() as writer:
                await writer.execute(
                    _PUBLISH, {"part": k, "version": parts[k].version, "payload": payload}
                )

    async def page(
        self,
        session: AsyncSession,
        projects: frozenset[UUID],
        search: str,
        offset: int,
        limit: int,
    ) -> tuple[list[int], int]:
        parts, _ = await self._load(session)
        term = str(await session.scalar(text("SELECT lower(:term)"), {"term": search}))
        prefix = term.rstrip("0123456789")
        hits = {}
        if len(prefix) < len(term) and (not prefix or prefix.endswith((" ", "/"))):
            number = ("/" if prefix else "") + term[len(prefix) :]
            rows = await session.execute(
                text("""SELECT digest, (matches ->> :n)::int
                        FROM frame_number_pattern WHERE matches ? :n"""),
                {"n": number},
            )
            hits = dict(rows.tuples().all())
        return await asyncio.to_thread(
            _seek,
            parts,
            projects,
            term.encode(),
            prefix.encode(),
            hits,
            offset,
            limit,
        )


frame_search_index = FrameSearchIndex()
