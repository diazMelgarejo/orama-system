"""Current PR 123 source, included for the evaluation scenario."""

from collections.abc import Callable


def send_alert(alert: str, deliver: Callable[[str], None]) -> None:
    """Deliver an alert once through the supplied transport."""
    deliver(alert)
