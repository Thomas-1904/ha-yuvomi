"""Availability status (Yuvomi 2.98+): sensor per member, set/clear services."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.yuvomi.api import YuvomiApiError
from custom_components.yuvomi.const import DOMAIN

from .test_v055_features import Fake, _ents, _setup


class AvailFake(Fake):
    def __init__(self, rows: list[dict[str, Any]] | None, **kw: Any) -> None:
        super().__init__(**kw)
        self.rows = rows

    async def request(self, method: str, path: str, json: Any = None, params: Any = None, **kw: Any) -> Any:
        if path == "/api/v1/availability" and method == "GET":
            self.calls.append((method, path, json))
            if self.rows is None:
                raise YuvomiApiError(404, "Not Found", "not found")
            return {"data": self.rows}
        return await super().request(method, path, json, params, **kw)


def _sensor(hass, entry, mid):
    return next(v for k, v in _ents(hass, entry, "sensor").items() if k.endswith(f"availability_{mid}"))


async def test_sensor_shows_status(hass):
    until = (dt_util.utcnow() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    fake = AvailFake([{"user_id": 2, "state": "do_not_disturb", "note": "Meeting", "expires_at": until, "updated_at": until}])
    entry = await _setup(hass, fake, ["tasks"])
    st = hass.states.get(_sensor(hass, entry, 2))
    assert st.state == "do_not_disturb"
    assert st.attributes["notiz"] == "Meeting"
    assert hass.states.get(_sensor(hass, entry, 1)).state == "none"


async def test_old_yuvomi_has_no_sensor_and_is_not_asked_every_cycle(hass):
    fake = AvailFake(None)
    entry = await _setup(hass, fake, ["tasks"])
    assert not [k for k in _ents(hass, entry, "sensor") if "availability_" in k]
    n = sum(1 for c in fake.calls if c[1] == "/api/v1/availability")
    with patch("custom_components.yuvomi.api.YuvomiClient.request", side_effect=fake.request):
        await entry.runtime_data.async_refresh()  # fast cycle
    assert sum(1 for c in fake.calls if c[1] == "/api/v1/availability") == n


async def test_set_and_clear(hass):
    fake = AvailFake([])
    await _setup(hass, fake, ["tasks"])
    with patch("custom_components.yuvomi.api.YuvomiClient.request", side_effect=fake.request):
        await hass.services.async_call(
            DOMAIN, "set_availability", {"state": "busy", "note": "Call", "duration": {"hours": 1}}, blocking=True
        )
        await hass.services.async_call(DOMAIN, "clear_availability", {}, blocking=True)
    put = next(c for c in fake.calls if c[0] == "PUT" and c[1] == "/api/v1/availability")
    assert put[2]["state"] == "busy" and put[2]["note"] == "Call"
    assert put[2]["expires_at"].endswith("Z") and len(put[2]["expires_at"]) == 20
    assert any(c[0] == "DELETE" and c[1] == "/api/v1/availability" for c in fake.calls)


async def test_set_rejects_past(hass):
    fake = AvailFake([])
    await _setup(hass, fake, ["tasks"])
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN, "set_availability", {"state": "away", "until": "2020-01-01 10:00:00"}, blocking=True
        )
