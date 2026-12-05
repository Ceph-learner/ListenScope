"""Per-generation daemon thread lifecycle (stop events are never cleared across restarts)."""

from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

logger = logging.getLogger(__name__)


class BackgroundThreadLifecycle:
    """Runs one daemon worker at a time; each ``begin_run`` gets a fresh ``threading.Event``."""

    def __init__(self) -> None:
        self._generation = 0
        self._stop_event = threading.Event()
        self._stop_event.set()
        self._thread: Optional[threading.Thread] = None
        self._joiner: Optional[threading.Thread] = None

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def stop_event(self) -> threading.Event:
        return self._stop_event

    @property
    def thread(self) -> Optional[threading.Thread]:
        return self._thread

    @property
    def is_running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive() and not self._stop_event.is_set()

    def begin_run(self, target: Callable[[threading.Event], None], name: str) -> BackgroundThreadLifecycle:
        if self._thread is not None and self._thread.is_alive():
            self._stop_event.set()

        self._generation += 1
        bound_event = threading.Event()
        self._stop_event = bound_event

        def _wrapper(ev: threading.Event = bound_event) -> None:
            try:
                target(ev)
            except Exception:
                logger.exception("Background thread %s exited with error", name)

        self._thread = threading.Thread(target=_wrapper, name=name, daemon=True)
        self._thread.start()
        return self

    def request_stop(self) -> None:
        self._stop_event.set()

    def join_async(self, timeout: float = 2.0) -> None:
        thread = self._thread
        if thread is None or not thread.is_alive() or thread is threading.current_thread():
            return

        def _joiner() -> None:
            try:
                thread.join(timeout=timeout)
            except Exception:
                logger.debug("BackgroundThreadLifecycle join_async failed", exc_info=True)

        self._joiner = threading.Thread(
            target=_joiner,
            name=f"{thread.name}-Joiner",
            daemon=True,
        )
        self._joiner.start()

    def stop(self, timeout: float = 2.0) -> None:
        self.request_stop()
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=timeout)