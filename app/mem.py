"""Memory on the free server: 512 MB for everything. Going over kills the site and loses its database until the next
collection, so the collector is measured while it runs and stopped first."""
from __future__ import annotations

import ctypes
import os

LIMIT_MB = int(os.getenv("MEMORY_LIMIT_MB", 440))  # the site and its collector together


def rss_mb(pid: int | str = "self") -> int:
    """Memory a process holds right now; 0 when unknown (not Linux, or it has ended)."""
    try:
        with open(f"/proc/{pid}/statm") as f:
            return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") // 2**20
    except (OSError, IndexError, ValueError):
        return 0


def few_arenas() -> None:
    """glibc keeps a separate heap per thread, and each one holds on to what it freed. Two are enough here."""
    try:
        ctypes.CDLL("libc.so.6").mallopt(-8, 2)  # M_ARENA_MAX
    except (OSError, AttributeError):
        pass


def trim() -> None:
    """Give freed memory back to the system."""
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass
