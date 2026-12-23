"""Field names as Yuvomi's server really uses them (its API ignores unknown ones silently)."""

from __future__ import annotations

from datetime import date
from typing import Any
from unittest.mock import patch

import pytest
import voluptuous as vol
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.yuvomi.api import YuvomiApiError
from custom_components.yuvomi.calendar import _to_event
from custom_components.yuvomi.const import DOMAIN
from custom_components.yuvomi.coordinator import YuvomiData
from custom_components.yuvomi.sensor import (
    SENSORS_V2,  # first: sensor and sensor_v2 import each other
)
from custom_components.yuvomi.sensor_v2 import (
    _shift_text,
    _split_net,
    _split_unit,
    _subs_monthly,
    _today_shifts,
    _vital_value,
)
from custom_components.yuvomi.todo import pantry_unit
from custom_components.yuvomi.util import echo_body, echo_event, warranty_end

from .test_v055_features import Fake, _setup


class NotesFake(Fake):
    async def request(self, method: str, path: str, json: Any = None, params: Any = None, **kw: Any) -> Any:
        if method == "GET" and path == "/api/v1/notes":
            return {"data": [{"id": 1, "pinned": 1}, {"id": 2, "pinned": 0}]}
        return await super().request(method, path, json, params, **kw)


async def _call(hass, fake, service, data):
    with patch("custom_components.yuvomi.api.YuvomiClient.request", side_effect=fake.request):
        await hass.services.async_call(DOMAIN, service, data, blocking=True)


async def test_add_vital_bodies(hass):
    fake = Fake()
    await _setup(hass, fake, ["tasks"])
    await _call(hass, fake, "add_vital", {"type": "weight", "value": 80.5, "unit": "kg"})
    await _call(hass, fake, "add_vital", {"type": "blood_pressure", "systolic": 120, "diastolic": 80, "pulse": 60})
    first, second = [c[2] for c in fake.calls if c[0] == "POST" and c[1] == "/api/v1/health/vitals"]
    assert first.pop("measured_at") and first == {"type": "weight", "value_num": 80.5, "unit": "kg"}
    assert second.pop("measured_at") and second == {"type": "bp", "value_num": 120, "value_num2": 80, "value_num3": 60}
    with pytest.raises(ServiceValidationError):
        await _call(hass, fake, "add_vital", {"type": "bp", "value": 120})
    with pytest.raises(vol.Invalid):
        await _call(hass, fake, "add_vital", {"type": "pulse", "value": 60})


async def test_pin_note_only_toggles_when_needed(hass):
    fake = NotesFake()
    await _setup(hass, fake, ["tasks"])
    for data in ({"note_id": 1, "pinned": True}, {"note_id": 2, "pinned": False}):
        await _call(hass, fake, "pin_note", data)
    assert not [c for c in fake.calls if c[0] == "PATCH"]
    await _call(hass, fake, "pin_note", {"note_id": 1, "pinned": False})
    await _call(hass, fake, "pin_note", {"note_id": 2})
    assert [c[1] for c in fake.calls if c[0] == "PATCH"] == ["/api/v1/notes/1/pin", "/api/v1/notes/2/pin"]


def test_vital_values():
    assert _vital_value({"type": "weight", "value_num": 80, "unit": "kg"}) == 80
    assert _vital_value({"type": "weight", "value_num": 100, "unit": "lb"}) == 45.36
    assert _vital_value({"type": "bp", "value_num": 120, "value_num2": 80}) == "120/80"


def test_split_and_subscriptions():
    d = YuvomiData()
    assert _split_net(d) is None
    d.split = {"total_owed": [{"currency": "EUR", "amount": "12.50"}], "total_owing": [{"currency": "EUR", "amount": "20.00"}]}
    assert _split_net(d) == -7.5
    d.split = {"total_owed": [], "total_owing": []}
    assert _split_net(d) == 0
    d.subscriptions = [
        {"amount": 120, "billing_cycle": "yearly", "cycle_interval": 1, "monthly_base": 10, "enabled": True, "status": "active"},
        {"amount": 9, "billing_cycle": "monthly", "monthly_base": 9, "enabled": False, "status": "disabled"},
    ]
    assert _subs_monthly(d) == 10


async def test_shifts_skip_free_days(hass):
    today = dt_util.now().date().isoformat()
    d = YuvomiData()
    d.members = {1: "Alex Doe", 2: "Sam Doe"}
    d.shifts = [
        {"user_id": 1, "date_key": today, "is_free": True, "shift_type": None},
        {"user_id": 2, "date_key": today, "is_free": False, "shift_type": {"name": "Früh"}},
    ]
    assert [_shift_text(d, s) for s in _today_shifts(d)] == ["Sam Früh"]
    sensor = next(s for s in SENSORS_V2 if s.key == "shifts_today")
    assert sensor.value_fn(d) == "Sam Früh"


def test_warranty_and_units():
    assert warranty_end({"purchase_date": "2024-01-31", "warranty_months": 25}) == date(2026, 2, 28)
    assert warranty_end({"purchase_date": "2024-01-31"}) is None
    assert pantry_unit("Rollen", "2.101.1") == "roll"
    assert pantry_unit("Rollen", "2.100.0") is None
    assert pantry_unit("Flaschen", "2.101.1") == "bottle"


def test_echo_keeps_everybody_and_lists():
    task = {"id": 1, "assigned_to": 4, "assigned_users": [{"id": 3}, {"id": 4}, {"id": 1}], "archived": 0, "phones": [{"id": 9, "value": "1"}]}
    assert echo_body(task, {"id", "assigned_users"}) == {"assigned_to": [4, 3, 1], "archived": False, "phones": [{"id": 9, "value": "1"}]}
    event = {"id": 1, "title": "x", "all_day": 0, "attachment_name": "a", "assigned_to": 2, "assigned_users": [{"id": 2}, {"id": 5}]}
    assert echo_event(event) == {"title": "x", "all_day": False, "assigned_to": [2, 5]}


def test_all_day_event_includes_last_day():
    ev = _to_event({"id": 1, "title": "Urlaub", "all_day": 1, "start_datetime": "2026-12-27", "end_datetime": "2026-12-28"})
    assert (ev.start, ev.end) == (date(2026, 12, 27), date(2026, 12, 29))
    one = _to_event({"id": 1, "title": "x", "all_day": 1, "start_datetime": "2026-12-27T00:00", "end_datetime": "2026-12-27T00:00"})
    assert one.end == date(2026, 12, 28)


def test_household_currency():
    d = YuvomiData()
    d.currency = "CHF"
    d.split = {"total_owed": [{"currency": "USD", "amount": "3"}], "total_owing": []}
    assert (_split_net(d), _split_unit(d)) == (3, "USD")
    d.split["total_owing"] = [{"currency": "CHF", "amount": "2"}]
    assert (_split_net(d), _split_unit(d)) == (-2, "CHF")


class PantryFake(Fake):
    version = "2.101.1"

    def __init__(self) -> None:
        super().__init__()
        self.stock = {1: 1.0, 2: 0.5, 3: 9.0}

    async def request(self, method: str, path: str, json: Any = None, params: Any = None, **kw: Any) -> Any:
        self.calls.append((method, path, json))
        if path == "/api/v1/version":
            return {"version": self.version, "client_api": 1}
        if path == "/api/v1/pantry" and method == "GET":
            return {"data": [
                {"id": 1, "name": "Rice", "unit": "kg", "quantity": self.stock[1], "expires_on": "2027-05-01"},
                {"id": 2, "name": "Rice", "unit": "kg", "quantity": self.stock[2], "expires_on": "2027-01-01"},
                {"id": 3, "name": "Rice", "unit": "bag", "quantity": self.stock[3], "expires_on": None},
            ]}
        if path.endswith("/take"):
            pid = int(path.split("/")[-2])
            taken = min(json["amount"], self.stock[pid])
            self.stock[pid] -= taken
            return {"data": {"id": pid, "quantity": self.stock[pid]}, "taken": taken}
        if path == "/api/v1/recipes":
            return {"data": [{"id": 7, "title": "Curry", "notes": "hot", "ingredients": [{"id": 1, "name": "Rice"}]}]}
        if path.startswith("/api/v1/recipes/") and method == "GET":
            raise YuvomiApiError(404, "Not found.")
        if path == "/api/v1/housekeeping/workers":
            return {"data": [{"id": 4, "daily_rate": 45, "rate_type": "daily"}]}
        return await super().request(method, path, json, params, **kw)


async def test_take_from_pantry(hass):
    fake = PantryFake()
    await _setup(hass, fake, ["pantry"])
    with patch("custom_components.yuvomi.api.YuvomiClient.request", side_effect=fake.request):
        result = await hass.services.async_call(DOMAIN, "take_from_pantry", {"name": " rice", "amount": 0.7}, blocking=True, return_response=True)
    # the batch that expires first, then the next one; the bags are another unit
    assert [c[1:] for c in fake.calls if c[1].endswith("/take")] == [("/api/v1/pantry/2/take", {"amount": 0.5}), ("/api/v1/pantry/1/take", {"amount": 0.2})]
    assert result == {"name": "Rice", "unit": "kg", "taken": 0.7, "missing": 0, "remaining": 0.8}
    with pytest.raises(ServiceValidationError):
        await _call(hass, fake, "take_from_pantry", {"amount": 1})


async def test_take_needs_new_yuvomi(hass):
    fake = PantryFake()
    fake.version = "2.100.0"
    await _setup(hass, fake, ["pantry"])
    with pytest.raises(ServiceValidationError):
        await _call(hass, fake, "take_recipe_from_pantry", {"recipe_id": 7})


async def test_recipe_update_keeps_the_rest_and_check_in_sends_rate(hass):
    fake = PantryFake()
    await _setup(hass, fake, ["pantry"])
    await _call(hass, fake, "update", {"resource": "recipe", "id": "7", "data": {"title": "Curry 2"}})
    assert ("PUT", "/api/v1/recipes/7", {"title": "Curry 2", "notes": "hot", "ingredients": [{"id": 1, "name": "Rice"}]}) in fake.calls
    with pytest.raises(ServiceValidationError):
        await _call(hass, fake, "update", {"resource": "recipe", "id": "8", "data": {"title": "x"}})
    await _call(hass, fake, "housekeeper_check", {"direction": "in"})
    body = next(c[2] for c in fake.calls if c[1].endswith("/check-in"))
    assert (body["worker_id"], body["daily_rate"]) == (4, 45)
    await _call(hass, fake, "loan_payment", {"loan_id": 1, "amount": "12.50"})
    assert next(c[2] for c in fake.calls if c[1] == "/api/v1/budget/loans/1/payments")["amount"] == 12.5
