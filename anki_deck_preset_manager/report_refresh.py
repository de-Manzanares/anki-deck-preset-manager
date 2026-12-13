"""Coalesce requests for a report whose previous read is still running."""


class ReportRefresh:
    """Use on the main thread. A superseded result needs one fresh read."""

    def __init__(self) -> None:
        self._reading = False
        self._pending = False

    def start(self) -> bool:
        if self._reading:
            self._pending = True
            return False
        self._reading = True
        return True

    def needs_follow_up(self) -> bool:
        self._reading = False
        pending = self._pending
        self._pending = False
        return pending
