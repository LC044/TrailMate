"""Associate a proactive offer with actual Web Audio playback, independent of generation."""

from collections.abc import Callable
from dataclasses import dataclass, field


@dataclass
class Playback:
    kind: str
    priority: str
    deadline: float
    asks: bool = False
    question_heard: bool = False
    turn: str = ""
    planned: set[int] = field(default_factory=set)
    sent: set[int] = field(default_factory=set)
    heard: set[int] = field(default_factory=set)
    generated: bool = False
    start_before: float = 0
    section: str = ""
    first_audio: float = 0
    timeline_anchor: dict | None = None
    callbacks: list[Callable[[], None]] = field(default_factory=list)

    def acknowledge(self, turn: str, index: int) -> bool:
        if not self.turn or turn != self.turn or index not in self.sent or index in self.heard:
            return False
        self.heard.add(index)
        if len(self.heard) == 1:
            for callback in self.callbacks:
                callback()
        return True

    @property
    def complete(self) -> bool:
        return self.generated and bool(self.heard) and self.planned == self.sent == self.heard


def when_heard(result: Playback | bool | None, callback: Callable[[], None]) -> None:
    """In-process simulator sinks deliver immediately. HUD sinks return a receipt."""
    if isinstance(result, Playback):
        if not result.heard:
            result.callbacks.append(callback)
            return
    elif result is False:
        return
    callback()
