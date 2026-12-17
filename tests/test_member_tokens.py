"""Additional member tokens (issue #5): their reminders and opt-in private tasks, acting as them."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.yuvomi.api import YuvomiApiError, YuvomiClient
from custom_components.yuvomi.const import CONF_MEMBER_TOKENS, DOMAIN

from .test_v055_features import TASKS, Fake


class MultiFake(Fake):
    """Answers per token: 't' is Alex (id 1, main), 'sam' is Sam (id 2)."""

    def __init__(self) -> None:
        super().__init__()
        self.by_token: list[tuple[str, str, str]] = []

    async def route(self, client: YuvomiClient, method: str, path: str, json: Any = None, params: Any = None, **kw: Any) -> Any:
        tok = client._token
        self.by_token.append((tok, method, path))
        if path == "/api/v1/auth/me":
            return {"user": {"id": 1 if tok == "t" else 2, "display_name": "Alex" if tok == "t" else "Sam"}}
        if method == "GET" and path == "/api/v1/reminders/pending":
            rid, owner = (31, 1) if tok == "t" else (32, 2)
            return {"data": [{"id": rid, "entity_type": "task", "entity_id": 5, "remind_at": "2026-12-17T07:00:00Z", "created_by": owner}]}
        if method == "GET" and path == "/api/v1/reminders/upcoming":
            return {"data": [] if tok == "t" else [{"id": 40, "entity_type": "event", "entity_id": 9, "remind_at": "2026-12-20T07:00:00Z", "created_by": 2}]}
        if method == "GET" and path == "/api/v1/tasks" and tok == "sam":
            return {"tasks": [*TASKS, {"id": 88, "title": "Geschenk", "status": "open", "visibility": "private", "created_by": 2}]}
        return await self.request(method, path, json, params, **kw)


async def _setup_multi(hass, fake: MultiFake, private: bool = True):
    hass.config.language = "en"
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="http://y:3005",
        data={CONF_URL: "http://y:3005", CONF_TOKEN: "t", "webhook_id": "w",
              CONF_MEMBER_TOKENS: [{"user_id": 2, "name": "Sam", "token": "sam", "private": private}]},
        options={"modules": ["tasks", "reminders"], "push_channel": False, "update_check": False},
    )
    entry.add_to_hass(hass)
    with patch.object(YuvomiClient, "request", autospec=True, side_effect=fake.route):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def test_merges_reminders_and_private_tasks(hass):
    fake = MultiFake()
    entry = await _setup_multi(hass, fake)
    d = entry.runtime_data.data
    assert sorted(r["id"] for r in d.reminders) == [31, 32]
    assert [r["id"] for r in d.reminders_upcoming] == [40]
    assert 88 in {t["id"] for t in d.tasks} and d.task_via == {88: 2}
    assert entry.runtime_data.main_user_id == 1


async def test_private_tasks_only_when_opted_in(hass):
    fake = MultiFake()
    entry = await _setup_multi(hass, fake, private=False)
    assert 88 not in {t["id"] for t in entry.runtime_data.data.tasks}
    assert not any(tok == "sam" and p == "/api/v1/tasks" for tok, _m, p in fake.by_token)


async def test_services_act_as_member(hass):
    fake = MultiFake()
    await _setup_multi(hass, fake)
    with patch.object(YuvomiClient, "request", autospec=True, side_effect=fake.route):
        await hass.services.async_call(DOMAIN, "dismiss_reminder", {"reminder_id": 32}, blocking=True)
        await hass.services.async_call(DOMAIN, "complete_task", {"task_id": 88}, blocking=True)
        await hass.services.async_call(DOMAIN, "set_availability", {"state": "busy", "member_id": 2}, blocking=True)
        await hass.services.async_call(DOMAIN, "dismiss_reminder", {"reminder_id": 31}, blocking=True)
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, "clear_availability", {"member_id": 3}, blocking=True)
    writes = [(tok, m, p) for tok, m, p in fake.by_token if m != "GET"]
    assert ("sam", "PATCH", "/api/v1/reminders/32/dismiss") in writes
    assert ("sam", "PATCH", "/api/v1/tasks/88/status") in writes
    assert ("sam", "PUT", "/api/v1/availability") in writes
    assert ("t", "PATCH", "/api/v1/reminders/31/dismiss") in writes


async def test_options_add_and_remove_member(hass):
    fake = MultiFake()
    entry = await _setup_multi(hass, fake)
    with patch.object(YuvomiClient, "request", autospec=True, side_effect=fake.route):
        res = await hass.config_entries.options.async_init(entry.entry_id)
        res = await hass.config_entries.options.async_configure(
            res["flow_id"], {"modules": ["tasks", "reminders"], "edit_members": True}
        )
        assert res["step_id"] == "members"
        bad = await hass.config_entries.options.async_configure(res["flow_id"], {"new_token": "t"})
        assert bad["errors"] == {"new_token": "member_is_main"}
        done = await hass.config_entries.options.async_configure(bad["flow_id"], {"remove": ["2"]})
        await hass.async_block_till_done()
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert entry.data[CONF_MEMBER_TOKENS] == []


async def test_scoped_token_needs_member_choice(hass):
    fake = MultiFake()
    entry = await _setup_multi(hass, fake)

    async def scoped(client, method, path, json=None, params=None, **kw):
        if path == "/api/v1/auth/me" and client._token == "new":
            raise YuvomiApiError(403, "Forbidden", "scope")
        return await fake.route(client, method, path, json, params, **kw)

    with patch.object(YuvomiClient, "request", autospec=True, side_effect=scoped):
        res = await hass.config_entries.options.async_init(entry.entry_id)
        res = await hass.config_entries.options.async_configure(
            res["flow_id"], {"modules": ["tasks", "reminders"], "edit_members": True}
        )
        res = await hass.config_entries.options.async_configure(res["flow_id"], {"new_token": "new"})
        assert res["errors"] == {"new_member": "member_required"}
        res = await hass.config_entries.options.async_configure(res["flow_id"], {"new_token": "new", "new_member": "2"})
        await hass.async_block_till_done()
    assert res["type"] is FlowResultType.CREATE_ENTRY
    assert entry.data[CONF_MEMBER_TOKENS][0]["token"] == "new" and entry.data[CONF_MEMBER_TOKENS][0]["user_id"] == 2
