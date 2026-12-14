"""Who created a task: attribute and event field (Yuvomi 2.100 created_by_name, else family members)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from custom_components.yuvomi.const import EVENT_CHANGED

from .test_v055_features import Fake, _ents, _setup


class CreatorFake(Fake):
    def __init__(self) -> None:
        super().__init__()
        self.tasks = [
            {"id": 5, "title": "Müll raus", "status": "open", "assigned_to": [2], "created_by": 1},
            {"id": 6, "title": "Einkaufen", "status": "open", "assigned_to": [1], "created_by": 2, "created_by_name": "Sam Doe"},
        ]

    async def request(self, method: str, path: str, json: Any = None, params: Any = None, **kw: Any) -> Any:
        if method == "GET" and path == "/api/v1/tasks":
            self.calls.append((method, path, json))
            return {"tasks": self.tasks}
        return await super().request(method, path, json, params, **kw)


async def test_creator_attribute_and_event(hass):
    fake = CreatorFake()
    entry = await _setup(hass, fake, ["tasks"])
    todo = next(v for k, v in _ents(hass, entry, "todo").items() if k.endswith("todo"))
    tasks = hass.states.get(todo).attributes["aufgaben"]
    assert tasks["5"]["erstellt_von"] == "Alex"      # from the family members
    assert tasks["6"]["erstellt_von"] == "Sam Doe"   # Yuvomi's own name wins

    events = []
    hass.bus.async_listen(EVENT_CHANGED, lambda e: events.append(e.data))
    fake.tasks[0] = {**fake.tasks[0], "status": "done"}
    with patch("custom_components.yuvomi.api.YuvomiClient.request", side_effect=fake.request):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    ev = next(e for e in events if e["resource"] == "task" and e["id"] == 5)
    assert ev["created_by"] == 1 and ev["created_by_name"] == "Alex"
