"""The store as the `data` branch keeps it: gzip-compressed `jobbot.sqlite.gz` (ADR-0005).

A raw SQLite store grew past GitHub's 100 MB file limit, so the CLI unpacks the store
before a command and packs it again afterwards. `Store` itself only ever sees raw SQLite.
"""

from __future__ import annotations

import gzip
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

_SIDECARS = ("-wal", "-shm", "-journal")


def _remove_with_sidecars(raw: Path) -> None:
    for path in (raw, *(raw.with_name(raw.name + suffix) for suffix in _SIDECARS)):
        path.unlink(missing_ok=True)


def _unpack(gz: Path, raw: Path) -> None:
    _remove_with_sidecars(raw)  # a stale WAL must never replay onto the fresh copy
    with gzip.open(gz, "rb") as src, raw.open("wb") as dst:
        shutil.copyfileobj(src, dst)


def _pack(raw: Path, gz: Path) -> None:
    # VACUUM drops the pages pruning freed (their old text would otherwise be packed too)
    # and, on close, folds the WAL back into the main file.
    with closing(sqlite3.connect(raw)) as conn:
        conn.execute("VACUUM")
    partial = gz.with_name(gz.name + ".partial")
    try:
        # mtime=0 and no file name keep timestamps out of the packed bytes.
        with (
            raw.open("rb") as src,
            partial.open("wb") as out,
            gzip.GzipFile(filename="", mode="wb", fileobj=out, compresslevel=6, mtime=0) as dst,
        ):
            shutil.copyfileobj(src, dst)
        partial.replace(gz)
    except BaseException:
        partial.unlink(missing_ok=True)  # never leave half a store for the data commit
        raise
    _remove_with_sidecars(raw)


@contextmanager
def unpacked(db: Path) -> Iterator[Path]:
    """Yield the raw SQLite path to use for `db`.

    A `db` without the `.gz` suffix is yielded as is. For `x.sqlite.gz`, decompress it to
    `x.sqlite`, yield that, and pack it back on exit, also when the body raised, so a
    failed run still saves what it stored. With no `.gz` yet, an existing raw `x.sqlite`
    (a store from before ADR-0005) is used and packed in its place.
    """
    if db.suffix != ".gz":
        yield db
        return
    raw = db.with_suffix("")
    if db.exists():
        _unpack(db, raw)
    try:
        yield raw
    finally:
        if raw.exists():
            _pack(raw, db)
