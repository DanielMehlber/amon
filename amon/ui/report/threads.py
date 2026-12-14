"""Panel thread-pool helpers for lazy card loads and catalogue refresh."""

from __future__ import annotations

from typing import Callable

import panel as pn

from amon.ui.report.theme import WORKER_THREADS


def ensure_panel_threads() -> None:
    """Enable Panel's thread pool so schedule='thread' does not block the tab."""
    if pn.config.nthreads is None:
        pn.config.nthreads = WORKER_THREADS


def run_in_thread(callback: Callable[[], None]) -> None:
    """Run ``callback`` on a worker thread; fall back to sync if needed."""
    ensure_panel_threads()
    try:
        pn.state.execute(callback, schedule="thread")
    except RuntimeError:
        callback()
