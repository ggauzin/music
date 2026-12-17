"""In-process pub/sub so the website can get live updates over Server-Sent Events."""

import asyncio
import json
from typing import Any


class EventBus:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue] = set()
        self.last: dict[str, Any] = {}  # last event of each type, replayed to new subscribers

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        for event_type, data in self.last.items():
            q.put_nowait({"type": event_type, "data": data})
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def publish(self, event_type: str, data: Any) -> None:
        self.last[event_type] = data
        for q in list(self._subscribers):
            try:
                q.put_nowait({"type": event_type, "data": data})
            except asyncio.QueueFull:  # slow client: drop it rather than block the tracker
                self._subscribers.discard(q)

    @staticmethod
    def format_sse(event: dict) -> str:
        return f"event: {event['type']}\ndata: {json.dumps(event['data'], default=str)}\n\n"


bus = EventBus()
