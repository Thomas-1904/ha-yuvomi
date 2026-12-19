"""Additional member tokens (#5): what each member shares, acting as them, repair notice."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.yuvomi.api import YuvomiApiError, YuvomiAuthError, YuvomiClient
from custom_components.yuvomi.const import CONF_MEMBER_TOKENS, DOMAIN

from .test_v055_features import TASKS, Fake

ALL = ["reminders", "tasks", "calendar", "notes", "health"]


class MultiFake(Fake):
    """Answers per token: 't' is Alex (id 1, main), 'sam' is Sam (id 2)."""

    def __init__(self) -> None:
        super().__init__()
        self.by_token: list[tuple[str, str, str]] = []
        self.sam_valid = True

    async def route(self, client: YuvomiClient, method: str, path: str, json: Any = None, params: Any = None, **kw: Any) -> Any:
        tok = client._token
        self.by_token.append((tok, method, path))
        if tok == "sam" and not self.sam_valid:
            raise YuvomiAuthError("Not authenticated")
        if path == "/api/v1/auth/me":
            return {"user": {"id": 1 if tok == "t" else 2, "display_name": "Alex" if tok == "t" else "Sam"}}
        if method == "GET" and path == "/api/v1/reminders/pending":
            rid, owner = (31, 1) if tok == "t" else (32, 2)
            return {"data": [{"id": rid, "entity_type": "task", "entity_id": 5, "remind_at": "2026-12-17T07:00:00Z", "created_by": owner}]}
        if method == "GET" and path == "/api/v1/reminders/upcoming":
            return {"data": [] if tok == "t" else [{"id": 40, "entity_type": "event", "entity_id": 9, "remind_at": "2026-12-20T07:00:00Z", "created_by": 2}]}
        if method == "GET" and path == "/api/v1/tasks/completions":
            rows = [{"id": 500, "task_id": 5, "person_user_id": 1, "points": 2, "completed_at": dt_util.utcnow().isoformat()}]
            if tok == "sam":
                rows.append({"id": 501, "task_id": 88, "person_user_id": 2, "points": 5, "completed_at": dt_util.utcnow().isoformat()})
            return {"data": rows}
        if method == "GET" and path == "/api/v1/tasks" and tok == "sam":
            return {"tasks": [*TASKS, {"id": 88, "title": "Geschenk", "status": "open", "visibility": "private", "created_by": 2}]}
        if method == "GET" and path == "/api/v1/notes":
            notes = [{"id": 1, "title": "Alle", "visibility": "all", "created_by": 1}]
            if tok == "sam":
                notes.append({"id": 2, "title": "Sam privat", "visibility": "private", "created_by": 2, "pinned": True})
            return {"notes": notes}
        if method == "GET" and path == "/api/v1/calendar":
            day = dt_util.now().date().isoformat()
            ev = [{"id": 70, "title": "Gemeinsam", "start_datetime": f"{day}T10:00", "end_datetime": f"{day}T11:00"}]
            if tok == "sam":
                ev.append({"id": 71, "title": "Sam privat", "start_datetime": f"{day}T12:00", "end_datetime": f"{day}T13:00", "visibility": "private"})
            return {"events": ev}
        if method == "GET" and path == "/api/v1/health/medications":
            return {"medications": [{"id": 5, "name": "Vitamin D"}] if tok == "sam" else []}
        if method == "GET" and path.startswith("/api/v1/health/"):
            return {"data": []}
        return await self.request(method, path, json, params, **kw)


async def _setup_multi(hass, fake: MultiFake, share: list[str] | None = None, legacy: dict | None = None, modules=None):
    hass.config.language = "en"
    member = legacy or {"user_id": 2, "name": "Sam", "token": "sam", "share": ALL if share is None else share}
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="http://y:3005",
        data={CONF_URL: "http://y:3005", CONF_TOKEN: "t", "webhook_id": "w", CONF_MEMBER_TOKENS: [member]},
        options={"modules": modules or ["tasks", "reminders", "calendar", "notes", "health"], "push_channel": False, "update_check": False},
    )
    entry.add_to_hass(hass)
    with patch.object(YuvomiClient, "request", autospec=True, side_effect=fake.route):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def test_merges_shared_data(hass):
    fake = MultiFake()
    entry = await _setup_multi(hass, fake)
    d = entry.runtime_data.data
    assert sorted(r["id"] for r in d.reminders) == [31, 32]
    assert [r["id"] for r in d.reminders_upcoming] == [40]
    rem = next(st for st in hass.states.async_all("sensor") if "anstehend" in st.attributes)
    row = rem.attributes["anstehend"][0]
    assert row["zeit_utc"] == "2026-12-20T07:00:00Z" and row["fuer"] == "Sam"
    assert dt_util.parse_datetime(row["zeit"]) == dt_util.parse_datetime("2026-12-20T07:00:00+00:00")
    assert row["zeit"][-6] in "+-"  # local time with offset
    assert 88 in {t["id"] for t in d.tasks} and d.task_via == {88: 2}
    assert sorted(c["id"] for c in d.completions) == [500, 501]
    assert {n["id"] for n in d.notes} == {1, 2}
    assert d.health_members[2]["medications"][0]["name"] == "Vitamin D"
    assert entry.runtime_data.main_user_id == 1
    meds = [s for s in hass.states.async_all("sensor") if s.attributes.get("friendly_name", "").endswith("Medications Sam")]
    assert meds and meds[0].state == "1"


async def test_reminder_event_and_diagnostics(hass):
    from custom_components.yuvomi.diagnostics import async_get_config_entry_diagnostics

    fake = MultiFake()
    entry = await _setup_multi(hass, fake)
    events = []
    hass.bus.async_listen("yuvomi_changed", lambda e: events.append(e.data))
    orig = fake.route

    async def more(client, method, path, json=None, params=None, **kw):
        if method == "GET" and path == "/api/v1/reminders/pending" and client._token == "sam":
            return {"data": [{"id": 32, "remind_at": "2026-12-17T07:00:00Z", "created_by": 2},
                             {"id": 33, "remind_at": "2026-12-17 09:30:00", "created_by": 2, "entity_type": "task", "entity_id": 88}]}
        return await orig(client, method, path, json, params, **kw)

    with patch.object(YuvomiClient, "request", autospec=True, side_effect=more):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        diag = await async_get_config_entry_diagnostics(hass, entry)
    ev = next(e for e in events if e["resource"] == "reminder" and e["id"] == 33)
    assert ev["created_by_name"] == "Sam"
    assert dt_util.parse_datetime(ev["remind_at_local"]) == dt_util.parse_datetime("2026-12-17T09:30:00+00:00")
    assert diag["additional_members"][0]["user_id"] == 2 and diag["additional_members"][0]["token_refused"] is False
    assert "sam" not in str(diag)


async def test_only_reminders_by_default(hass):
    fake = MultiFake()
    entry = await _setup_multi(hass, fake, share=["reminders"])
    d = entry.runtime_data.data
    assert 88 not in {t["id"] for t in d.tasks} and 2 not in {n["id"] for n in d.notes}
    assert d.health_members == {}
    sam_paths = {p for tok, _m, p in fake.by_token if tok == "sam"}
    assert sam_paths <= {"/api/v1/reminders/pending", "/api/v1/reminders/upcoming"}


async def test_legacy_private_flag(hass):
    fake = MultiFake()
    entry = await _setup_multi(hass, fake, legacy={"user_id": 2, "name": "Sam", "token": "sam", "private": True})
    assert 88 in {t["id"] for t in entry.runtime_data.data.tasks}
    assert entry.runtime_data.member_clients[2][1] == frozenset({"reminders", "tasks"})


async def test_calendar_includes_member_events(hass):
    fake = MultiFake()
    await _setup_multi(hass, fake)
    cal = next(s.entity_id for s in hass.states.async_all("calendar") if s.entity_id.endswith("calendar") or "famil" in s.entity_id)
    start = dt_util.start_of_local_day()
    with patch.object(YuvomiClient, "request", autospec=True, side_effect=fake.route):
        res = await hass.services.async_call(
            "calendar", "get_events", {"entity_id": cal, "start_date_time": start, "end_date_time": start + timedelta(days=1)},
            blocking=True, return_response=True,
        )
    titles = sorted(e["summary"] for e in res[cal]["events"])
    assert titles == ["Gemeinsam", "Sam privat"]


async def test_services_act_as_member(hass):
    fake = MultiFake()
    await _setup_multi(hass, fake)
    with patch.object(YuvomiClient, "request", autospec=True, side_effect=fake.route):
        await hass.services.async_call(DOMAIN, "dismiss_reminder", {"reminder_id": 32}, blocking=True)
        await hass.services.async_call(DOMAIN, "complete_task", {"task_id": 88}, blocking=True)
        await hass.services.async_call(DOMAIN, "set_availability", {"state": "busy", "member_id": 2}, blocking=True)
        await hass.services.async_call(DOMAIN, "add_task", {"title": "Nur für Sam", "visibility": "private", "member_id": 2}, blocking=True)
        await hass.services.async_call(DOMAIN, "pin_note", {"note_id": 2, "pinned": False}, blocking=True)
        await hass.services.async_call(DOMAIN, "dismiss_reminder", {"reminder_id": 31}, blocking=True)
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, "clear_availability", {"member_id": 3}, blocking=True)
    writes = [(tok, m, p) for tok, m, p in fake.by_token if m != "GET"]
    for expected in [
        ("sam", "PATCH", "/api/v1/reminders/32/dismiss"),
        ("sam", "PATCH", "/api/v1/tasks/88/status"),
        ("sam", "PUT", "/api/v1/availability"),
        ("sam", "POST", "/api/v1/tasks"),
        ("sam", "PATCH", "/api/v1/notes/2/pin"),
        ("t", "PATCH", "/api/v1/reminders/31/dismiss"),
    ]:
        assert expected in writes, expected


async def test_invalid_member_token_raises_repair(hass):
    fake = MultiFake()
    entry = await _setup_multi(hass, fake)
    issue_id = f"member_token_{entry.entry_id}_2"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    fake.sam_valid = False
    with patch.object(YuvomiClient, "request", autospec=True, side_effect=fake.route):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    fake.sam_valid = True
    with patch.object(YuvomiClient, "request", autospec=True, side_effect=fake.route):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def _open_members(hass, entry):
    res = await hass.config_entries.options.async_init(entry.entry_id)
    return await hass.config_entries.options.async_configure(
        res["flow_id"], {"modules": list(entry.options["modules"]), "edit_members": True}
    )


async def test_options_edit_share_and_remove(hass):
    fake = MultiFake()
    entry = await _setup_multi(hass, fake, share=["reminders"])
    with patch.object(YuvomiClient, "request", autospec=True, side_effect=fake.route):
        res = await _open_members(hass, entry)
        assert res["step_id"] == "members"
        res = await hass.config_entries.options.async_configure(res["flow_id"], {"member": "2"})
        assert res["step_id"] == "member_edit"
        res = await hass.config_entries.options.async_configure(res["flow_id"], {"share": ["reminders", "health"]})
        await hass.async_block_till_done()
        assert res["type"] is FlowResultType.CREATE_ENTRY
        assert entry.data[CONF_MEMBER_TOKENS][0]["share"] == ["reminders", "health"]
        assert entry.data[CONF_MEMBER_TOKENS][0]["token"] == "sam"

        res = await _open_members(hass, entry)
        res = await hass.config_entries.options.async_configure(res["flow_id"], {"member": "2"})
        res = await hass.config_entries.options.async_configure(res["flow_id"], {"share": ["reminders"], "remove": True})
        await hass.async_block_till_done()
    assert entry.data[CONF_MEMBER_TOKENS] == []


async def test_options_add_member(hass):
    fake = MultiFake()
    entry = await _setup_multi(hass, fake)

    async def scoped(client, method, path, json=None, params=None, **kw):
        if path == "/api/v1/auth/me" and client._token == "new":
            raise YuvomiApiError(403, "Forbidden", "scope")
        return await fake.route(client, method, path, json, params, **kw)

    with patch.object(YuvomiClient, "request", autospec=True, side_effect=scoped):
        res = await _open_members(hass, entry)
        res = await hass.config_entries.options.async_configure(res["flow_id"], {"member": "add"})
        assert res["step_id"] == "member_add"
        res = await hass.config_entries.options.async_configure(res["flow_id"], {"token": "t", "share": ["reminders"]})
        assert res["errors"] == {"base": "member_is_main"}
        res = await hass.config_entries.options.async_configure(res["flow_id"], {"token": "new", "share": ["reminders"]})
        assert res["errors"] == {"member": "member_required"}
        res = await hass.config_entries.options.async_configure(
            res["flow_id"], {"token": "new", "member": "2", "share": ["reminders", "tasks"]}
        )
        await hass.async_block_till_done()
    assert res["type"] is FlowResultType.CREATE_ENTRY
    assert entry.data[CONF_MEMBER_TOKENS] == [{"user_id": 2, "name": "Sam", "token": "new", "share": ["reminders", "tasks"]}]
