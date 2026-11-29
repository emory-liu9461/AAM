"""Remember what was read from a company file until the file changes.

Reading the same figures out of the same file over and over (the company list, a company's role, its loans, its
figures) is what makes switching pages slow — above all on Windows, where each open of a file in OneDrive or under
an antivirus is costly. A result is kept with the file's state (size and last-written time, its journal's too) and
used again only while that state is the same, so a change to the file is always seen.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

_lock = threading.Lock()
_store: dict[tuple, tuple[tuple, object]] = {}
_MAX = 2000


def state(path) -> tuple | None:
    """The file's size and last-written time (and its -wal / -journal's), or None if it isn't there."""
    p = str(path)
    try:
        st = os.stat(p)
    except OSError:
        return None
    out = [st.st_size, st.st_mtime_ns]
    for side in ("-wal", "-journal"):
        try:
            s2 = os.stat(p + side)
            out += [s2.st_size, s2.st_mtime_ns]
        except OSError:
            pass
    return tuple(out)


def cached(path, key, compute):
    """``compute()`` for this file and key — again only when the file has changed since."""
    if not path or str(path) == ":memory:":
        return compute()
    st = state(path)
    if st is None:
        return compute()
    k = (str(Path(path)), key)
    with _lock:
        hit = _store.get(k)
        if hit is not None and hit[0] == st:
            return hit[1]
    value = compute()
    st2 = state(path)                       # (computing may have written to the file: keep its new state)
    with _lock:
        if len(_store) > _MAX:
            _store.clear()
        _store[k] = (st2 or st, value)
    return value


def forget(path=None) -> None:
    with _lock:
        if path is None:
            _store.clear()
        else:
            p = str(Path(path))
            for k in [k for k in _store if k[0] == p]:
                del _store[k]
