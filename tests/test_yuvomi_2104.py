"""What came with Yuvomi 2.102 to 2.104: routines, payday month, meal times, change counters, new actions."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.yuvomi.const import DOMAIN
from custom_components.yuvomi.util import medication_ended, renew_body, rrule_text

from .test_v055_features import Fake, _ents, _setup


def _day(n: int) -> str:
    return (dt_util.now().date() + timedelta(days=n)).isoformat()


class New(Fake):
    version = "2.104.0"

    def __init__(self) -> None:
        super().__init__()
        self.counters = {"tasks": 1, "calendar": 1, "rewards": 1}
        self.params: list[tuple[str, Any]] = []

    async def request(self, method: str, path: str, json: Any = None, params: Any = None, **kw: Any) -> Any:
        self.params.append((path, params))
        if method != "GET":
            return await super().request(method, path, json, params, **kw)
        self.calls.append((method, path, json))
        if path == "/api/v1/version":
            return {"version": self.version, "client_api": 1}
        if path == "/api/v1/dashboard/versions":
            return {"data": [{"area": k, "version": v} for k, v in self.counters.items()]}
        if path == "/api/v1/tasks":
            return {"data": [
                {"id": 5, "title": "Müll raus", "status": "open", "is_routine": 0},
                {"id": 6, "title": "Zähne putzen", "status": "open", "is_routine": 1, "is_recurring": 1,
                 "recurrence_rule": "FREQ=DAILY", "due_date": _day(-3), "assigned_to": 1, "assigned_users": [{"id": 1}, {"id": 2}]},
            ]}
        if path == "/api/v1/tasks/templates":
            return {"data": [{"id": 3, "name": "Koffer packen"}]}
        if path == "/api/v1/meals":
            return {"data": [
                {"id": 1, "date": _day(0), "meal_type": "lunch", "title": "Suppe", "start_time": "13:15", "duration_minutes": 45},
                {"id": 2, "date": _day(0), "meal_type": "dinner", "title": "Brot", "start_time": None, "duration_minutes": None},
            ]}
        if path == "/api/v1/recipes":
            return {"data": [{"id": 1, "title": "Curry", "cookability": {"status": "ready"}}, {"id": 2, "title": "Pizza", "cookability": {"status": "missing"}},
                             {"id": 3, "title": "Tee", "cookability": None}]}
        if path == "/api/v1/budget/summary":
            return {"data": {"income": 10, "expenses": -4, "balance": 6, "period": {"from": "2026-12-27", "to": "2027-01-26"}}}
        if path == "/api/v1/budget/subscriptions":
            return {"data": {"subscriptions": [{"id": 8, "name": "Abo", "next_payment_date": "2027-01-05", "auto_renew": 1, "book_expense": 0}]}}
        if path == "/api/v1/health/medications":
            return {"data": [{"id": 1, "name": "A", "end_date": _day(-1)}, {"id": 2, "name": "B", "end_date": _day(0)}, {"id": 3, "name": "C"}]}
        return await super().request(method, path, json, params, **kw)


async def _call(hass, fake, service, data, domain=DOMAIN):
    with patch("custom_components.yuvomi.api.YuvomiClient.request", side_effect=fake.request):
        await hass.services.async_call(domain, service, data, blocking=True)


def _posted(fake: New, path: str) -> Any:
    return [c[2] for c in fake.calls if c[0] in ("POST", "PUT") and c[1] == path]


async def test_routines_have_their_own_list(hass):
    fake = New()
    entry = await _setup(hass, fake, ["tasks"])
    todos = _ents(hass, entry, "todo")
    routines = next(v for k, v in todos.items() if k.endswith("todo_routines"))
    tasks = next(v for k, v in todos.items() if k.endswith("_todo"))
    assert (hass.states.get(routines).state, hass.states.get(tasks).state) == ("1", "1")
    assert list(hass.states.get(routines).attributes["aufgaben"]) == ["6"]
    assert len(hass.states.get(routines).attributes["aufgaben"]["6"]["zugewiesen"]) == 2
    await _call(hass, fake, "add_task", {"title": "R", "recurrence": "FREQ=DAILY", "routine": True})
    assert _posted(fake, "/api/v1/tasks") == [{"title": "R", "is_recurring": True, "recurrence_rule": "FREQ=DAILY", "is_routine": True}]
    with pytest.raises(ServiceValidationError):
        await _call(hass, fake, "add_task", {"title": "R", "routine": True})


async def test_older_yuvomi_is_left_alone(hass):
    fake = New()
    fake.version = "2.101.1"
    entry = await _setup(hass, fake, ["tasks", "budget"])
    assert not [k for k in _ents(hass, entry, "todo") if k.endswith("todo_routines")]
    assert not [c for c in fake.calls if c[1] == "/api/v1/dashboard/versions"]
    assert dict(fake.params)["/api/v1/budget/summary"] == {"month": dt_util.now().strftime("%Y-%m")}
    for service, data in (
        ("add_task", {"title": "R", "recurrence": "FREQ=DAILY", "routine": True}),
        ("add_meal", {"date": _day(0), "title": "x", "start_time": "12:00"}),
        ("add_task_from_template", {"template": "x"}),
        ("log_recipe_eaten", {"recipe_id": 1}),
        ("set_reward_goal", {"user_id": 1}),
    ):
        with pytest.raises(ServiceValidationError):
            await _call(hass, fake, service, data)


async def test_change_counters(hass):
    fake = New()
    entry = await _setup(hass, fake, ["tasks", "rewards"])
    coordinator = entry.runtime_data
    with patch("custom_components.yuvomi.api.YuvomiClient.request", side_effect=fake.request):
        fake.calls.clear()
        await coordinator.async_live_check()
        await hass.async_block_till_done()
        assert [c[1] for c in fake.calls] == ["/api/v1/dashboard/versions"]  # nothing changed, nothing loaded
        fake.counters["rewards"] = 2
        await coordinator.async_live_check()
        await hass.async_block_till_done()
    paths = [c[1] for c in fake.calls]
    assert "/api/v1/tasks" in paths and "/api/v1/rewards/overview" in paths
    assert "/api/v1/family/members" not in paths  # only the fast part
    assert coordinator.data.live_versions["rewards"] == 2


async def test_budget_month_and_subscription(hass):
    fake = New()
    entry = await _setup(hass, fake, ["budget"])
    assert dict(fake.params)["/api/v1/budget/summary"] is None
    sensors = _ents(hass, entry, "sensor")
    spent = hass.states.get(next(v for k, v in sensors.items() if k.endswith("budget_expenses")))
    assert spent.attributes["zeitraum"] == {"from": "2026-12-27", "to": "2027-01-26"}
    sub = hass.states.get(next(v for k, v in sensors.items() if k.endswith("subscriptions_8")))
    assert (sub.attributes["verlaengert_automatisch"], sub.attributes["wird_gebucht"]) == (True, False)
    await _call(hass, fake, "renew_subscription", {"subscription_id": 8})
    assert _posted(fake, "/api/v1/budget/subscriptions/8/renew") == [{"due_date": "2027-01-05"}]


async def test_meal_times(hass):
    fake = New()
    entry = await _setup(hass, fake, ["meals", "recipes"])
    cal = hass.data["calendar"].get_entity(next(iter(_ents(hass, entry, "calendar").values())))
    start = dt_util.start_of_local_day()
    with patch("custom_components.yuvomi.api.YuvomiClient.request", side_effect=fake.request):
        events = {e.summary: e for e in await cal.async_get_events(hass, start, start + timedelta(days=1))}
        await cal.async_create_event(
            summary="Eis", dtstart=datetime.combine(date(2027, 1, 2), datetime.min.time(), dt_util.get_default_time_zone()) + timedelta(hours=15),
            dtend=datetime.combine(date(2027, 1, 2), datetime.min.time(), dt_util.get_default_time_zone()) + timedelta(hours=16),
        )
    assert [(e.start.strftime("%H:%M"), e.end.strftime("%H:%M")) for e in (events["Suppe"], events["Brot"])] == [("13:15", "14:00"), ("18:30", "19:30")]
    await _call(hass, fake, "add_meal", {"date": "2027-01-03", "title": "Eintopf", "meal_type": "lunch", "start_time": "12:45", "duration_minutes": 20})
    first, second = _posted(fake, "/api/v1/meals")
    assert (first["start_time"], first["duration_minutes"]) == ("15:00", 60)
    assert (second["start_time"], second["duration_minutes"]) == ("12:45", 20)
    recipes = hass.states.get(next(v for k, v in _ents(hass, entry, "sensor").items() if k.endswith("recipes")))
    assert (recipes.attributes["kochbar"], recipes.attributes["es_fehlt_etwas"]) == ({"1": "Curry"}, {"2": "Pizza"})


async def test_new_actions(hass):
    fake = New()
    entry = await _setup(hass, fake, ["tasks", "health"])
    await _call(hass, fake, "add_task_from_template", {"template": " koffer  packen"})
    assert _posted(fake, "/api/v1/tasks/templates/3/tasks") == [{}]
    with pytest.raises(ServiceValidationError):
        await _call(hass, fake, "add_task_from_template", {"template": "gibt es nicht"})
    await _call(hass, fake, "set_reward_goal", {"user_id": 2, "catalog_id": 4})
    await _call(hass, fake, "set_reward_goal", {"user_id": 2})
    assert _posted(fake, "/api/v1/rewards/participants/2/goal") == [{"catalog_id": 4}, {"catalog_id": None}]
    await _call(hass, fake, "log_recipe_eaten", {"recipe_id": 1, "portions": 1.5, "consumed_at": "2027-01-01 12:30:00"})
    assert _posted(fake, "/api/v1/health/nutrition/entries/from-recipe") == [{"recipe_id": 1, "portions": 1.5, "consumed_at": "2027-01-01T12:30"}]
    meds = hass.states.get(next(v for k, v in _ents(hass, entry, "sensor").items() if k.endswith("meds_due")))
    assert [m["name"] for m in meds.attributes["medikamente"]] == ["B", "C"]


def test_helpers():
    assert medication_ended({"end_date": "2027-01-01"}, date(2027, 1, 2))
    assert not medication_ended({"end_date": "2027-01-02"}, date(2027, 1, 2))
    assert renew_body({"next_payment_date": "2027-01-05"}, "2.103.0") is None
    assert renew_body(None, "2.104.0") is None
    assert rrule_text("FREQ=MONTHLY;BYDAY=SU;BYSETPOS=3") == "monatlich (3. So)"
    assert rrule_text("FREQ=MONTHLY;BYDAY=-1FR", False) == "monthly (last Fr)"
