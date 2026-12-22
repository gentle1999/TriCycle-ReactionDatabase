"""Write the UniTS one-dimensional NumPy object array without retaining every record."""

import pickle
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO

import numpy as np
from numpy.lib.format import write_array_header_1_0


class _Records:
    """Pickle the iterable as an ordinary list, consuming one record at a time."""

    def __init__(self, records: Iterator[tuple[Any, ...]]) -> None:
        self.records = records
        self.count = 0

    def __iter__(self) -> Iterator[tuple[Any, ...]]:
        for record in self.records:
            self.count += 1
            yield record

    def __reduce__(self) -> tuple[Any, ...]:
        return list, (), None, iter(self)


class _ObjectArray:
    """The reader only needs NumPy and RDKit, with no application classes."""

    def __init__(self, records: _Records) -> None:
        self.records = records

    def __reduce__(self) -> tuple[Any, ...]:
        # fromiter preserves each six-tuple as one element, even when all
        # samples happen to have the same dimensions.
        return np.fromiter, (self.records, np.dtype(object))


def _header(output: BinaryIO, count: int) -> None:
    write_array_header_1_0(  # type: ignore[no-untyped-call]
        output, {"descr": "|O", "fortran_order": False, "shape": (count,)}
    )


def write_units_npy(destination: Path, records: Iterator[tuple[Any, ...]]) -> int:
    """Stream internally constructed acyclic UniTS tuples into a single NPY."""
    source = _Records(records)
    with destination.open("wb") as output:
        # NumPy reserves room for the leading dimension to grow. Its final
        # size is only known after the last page of invalid records is skipped.
        _header(output, 0)
        payload_offset = output.tell()
        writer = pickle.Pickler(output, protocol=5)
        # The normal pickle memo keeps every molecule and feature array alive
        # until STOP. The worker produces only independent, acyclic records.
        writer.fast = True
        writer.dump(_ObjectArray(source))
        output.seek(0)
        _header(output, source.count)
        if output.tell() != payload_offset:
            raise RuntimeError("unexpected NPY header length after finalizing the sample count")
    return source.count
