"""Qt-free background polling for Windows media session track changes."""

from __future__ import annotations

import threading
from typing import Any, Callable, Optional, Protocol

from core.media_session import TrackChangeTracker, TrackTrackerDecision


class _SessionQuery(Protocol):
    def query_sessions(self) -> tuple[list[Any], Any]: ...
    def close(self) -> None: ...


class TrackMonitorService:
    """Polls media sessions and emits tracker decisions when status changes."""

    def __init__(self, tracker: TrackChangeTracker) -> None:
        self._tracker = tracker
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()

    def start(
        self,
        target_process_name: Optional[str],
        query_sessions: _SessionQuery,
        on_decision: Callable[[TrackTrackerDecision], None],
    ) -> None:
        self.request_stop()
        self.join(timeout=0.0)
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._poll_loop,
            args=(target_process_name, query_sessions, on_decision, self._stop),
            name="ListenScope-SmtcTrackWatch",
            daemon=True,
        )
        self._thread.start()

    def request_stop(self) -> None:
        self._stop.set()

    def join(self, timeout: Optional[float] = 1.5) -> None:
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        self._thread = None

    def _poll_loop(
        self,
        _target_process_name: Optional[str],
        reader: _SessionQuery,
        on_decision: Callable[[TrackTrackerDecision], None],
        stop_event: threading.Event,
    ) -> None:
        last_status_key: Optional[tuple[Any, ...]] = None
        try:
            while not stop_event.is_set():
                snaps, _backend = reader.query_sessions()
                decision = self._tracker.update(snaps)
                cur_sess = decision.selected_session
                key = (
                    decision.triggered_reset,
                    decision.reason,
                    decision.active_track.title_norm if decision.active_track else "",
                    decision.active_track.artist_norm if decision.active_track else "",
                    cur_sess.playback_status if cur_sess else "",
                    decision.pending_count,
                )
                if decision.triggered_reset or key != last_status_key:
                    last_status_key = key
                    on_decision(decision)
                if stop_event.wait(1.0):
                    break
        finally:
            reader.close()