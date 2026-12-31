"""Services: generisches Anlegen/Ändern/Löschen jeder Ressource plus Komfort-Aktionen."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .api import YuvomiError, as_list, unwrap
from .const import DOMAIN, RESOURCES
from .coordinator import YuvomiCoordinator
from .shopping_cat import category_for, is_uncategorized
from .util import _ver, echo_body, echo_event, pantry_low, renew_body

BASE = {vol.Optional("config_entry_id"): cv.string}
OPT = SupportsResponse.OPTIONAL


def _coordinator(hass: HomeAssistant, call: ServiceCall) -> YuvomiCoordinator:
    entries = [
        e
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.state is ConfigEntryState.LOADED
        and isinstance(getattr(e, "runtime_data", None), YuvomiCoordinator)
    ]
    wanted = call.data.get("config_entry_id")
    if wanted:
        entries = [e for e in entries if e.entry_id == wanted]
    if not entries:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_instance")
    return entries[0].runtime_data


# Measurements Yuvomi knows (anything else is refused since 2.101)
VITAL_TYPES = ("weight", "bp", "glucose", "temp", "spo2", "sleep", "mood", "height", "head_circumference")
VITAL_ALIAS = {"blood_pressure": "bp", "temperature": "temp"}


def _acting(c: YuvomiCoordinator, member_id: int | None) -> Any:
    """Client for `member_id` (a member connected with an own token), else the main token."""
    try:
        return c.client_for(member_id)
    except KeyError:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="member_not_connected",
            translation_placeholders={"member": str(c.member_name(member_id) or member_id)},
        ) from None


def _note_client(c: YuvomiCoordinator, note_id: int) -> Any:
    """A note only its author can see (not 'all') is changed with the author's token."""
    note = next((n for n in c.data.notes if n.get("id") == note_id), None)
    owner = note.get("created_by") if note else None
    if note and note.get("visibility") not in (None, "all") and owner is not None and int(owner) in c.member_clients:
        return c.member_clients[int(owner)][0]
    return c.client


async def _run(
    c: YuvomiCoordinator, method: str, path: str, body: Any = None, params: Any = None, client: Any = None
) -> Any:
    try:
        result = await (client or c.client).request(method, path, json=body, params=params)
    except YuvomiError as err:
        raise HomeAssistantError(translation_domain=DOMAIN, translation_key="api_error", translation_placeholders={"error": str(err)}) from err
    await c.async_request_refresh()
    return result


def _resp(call: ServiceCall, result: Any) -> ServiceResponse:
    if not call.return_response:
        return None
    data = unwrap(result)
    return data if isinstance(data, dict) else {"data": data}


def _path(template: str, call: ServiceCall, need_id: bool) -> str:
    if not template:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="action_not_supported")
    values = {"id": call.data.get("id"), "parent_id": call.data.get("parent_id")}
    if need_id and values["id"] is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="id_missing")
    if "{parent_id}" in template and values["parent_id"] is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="parent_id_missing")
    return template.format(id=values["id"] or "", parent_id=values["parent_id"] or "")


def _first_list(c: YuvomiCoordinator, list_id: Any) -> Any:
    if list_id is not None:
        return list_id
    if not c.data.shopping_lists:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_shopping_list")
    return c.data.shopping_lists[0]["id"]


@callback
def register_services(hass: HomeAssistant) -> None:
    def reg(name: str, handler, schema: dict, response: SupportsResponse = SupportsResponse.NONE) -> None:
        hass.services.async_register(DOMAIN, name, handler, schema=vol.Schema({**BASE, **schema}), supports_response=response)

    resource = vol.In(sorted(RESOURCES))

    # --- generisch -----------------------------------------------------------

    async def api_request(call: ServiceCall) -> ServiceResponse:
        c = _coordinator(hass, call)
        path = call.data["path"]
        if not path.startswith("/api/v1/"):
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="path_not_v1")
        return _resp(call, await _run(c, call.data["method"], path, call.data.get("body"), call.data.get("params")))

    async def create(call: ServiceCall) -> ServiceResponse:
        c = _coordinator(hass, call)
        tpl = RESOURCES[call.data["resource"]][1]
        return _resp(call, await _run(c, "POST", _path(tpl, call, False), call.data.get("data") or {}))

    async def get(call: ServiceCall) -> ServiceResponse:
        c = _coordinator(hass, call)
        _, coll, one, _ = RESOURCES[call.data["resource"]]
        path = _path(one, call, True) if call.data.get("id") is not None else _path(coll, call, False)
        try:
            result = await c.client.get(path, params=call.data.get("params"))
        except YuvomiError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="api_error", translation_placeholders={"error": str(err)}) from err
        data = unwrap(result)
        return data if isinstance(data, dict) else {"data": data}

    async def update(call: ServiceCall) -> ServiceResponse:
        c = _coordinator(hass, call)
        _, _, one, method = RESOURCES[call.data["resource"]]
        if not method:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_updatable")
        path = _path(one, call, True)
        body = dict(call.data.get("data") or {})
        if method == "PUT" and call.data.get("merge", True):
            # PUT ersetzt alles: aktuellen Stand holen und nur die Änderungen einsetzen
            try:
                current = unwrap(await c.client.get(path))
            except YuvomiError:
                current = None
            if current is None and call.data["resource"] == "recipe":
                # recipes cannot be read one by one, and Yuvomi clears notes and ingredients that are left out
                try:
                    recipes = as_list(await c.client.get("/api/v1/recipes"), "recipes")
                except YuvomiError as err:
                    raise HomeAssistantError(translation_domain=DOMAIN, translation_key="api_error", translation_placeholders={"error": str(err)}) from err
                current = next((r for r in recipes if str(r.get("id")) == str(call.data["id"])), None)
                if current is None:
                    raise ServiceValidationError(translation_domain=DOMAIN, translation_key="item_not_found")
            if isinstance(current, dict):
                echo = echo_event(current) if call.data["resource"] == "event" else echo_body(current, ("id", "created_at", "updated_at"))
                if call.data["resource"] == "inventory_item":
                    echo.pop("tracked_dates", None)  # left out they stay; sent back they would get new ids
                body = {**echo, **body}
        return _resp(call, await _run(c, method, path, body))

    async def delete(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        await _run(c, "DELETE", _path(RESOURCES[call.data["resource"]][2], call, True), params=call.data.get("params"))

    reg("api_request", api_request, {
        vol.Required("path"): cv.string,
        vol.Optional("method", default="GET"): vol.In(["GET", "POST", "PUT", "PATCH", "DELETE"]),
        vol.Optional("body"): vol.Any(dict, list),
        vol.Optional("params"): dict,
    }, OPT)
    reg("create", create, {vol.Required("resource"): resource, vol.Optional("parent_id"): cv.string, vol.Optional("data"): dict}, OPT)
    reg("get", get, {vol.Required("resource"): resource, vol.Optional("id"): cv.string, vol.Optional("parent_id"): cv.string, vol.Optional("params"): dict}, SupportsResponse.ONLY)
    reg("update", update, {vol.Required("resource"): resource, vol.Required("id"): cv.string, vol.Optional("parent_id"): cv.string, vol.Optional("data"): dict, vol.Optional("merge", default=True): cv.boolean}, OPT)
    reg("delete", delete, {vol.Required("resource"): resource, vol.Required("id"): cv.string, vol.Optional("parent_id"): cv.string, vol.Optional("params"): dict})

    # --- Komfort: Aufgaben, Einkauf, Essen ------------------------------------

    async def add_task(call: ServiceCall) -> ServiceResponse:
        c = _coordinator(hass, call)
        body = {k: call.data[k] for k in ("title", "description", "priority", "category", "points", "assigned_to", "visibility") if k in call.data}
        if "due_date" in call.data:
            body["due_date"] = str(call.data["due_date"])
        if call.data.get("due_time"):
            body["due_time"] = str(call.data["due_time"])[:5]
        if call.data.get("recurrence"):
            # Yuvomi erwartet is_recurring + recurrence_rule (RRULE, z. B. FREQ=WEEKLY;BYDAY=MO)
            rule = str(call.data["recurrence"]).strip()
            body["is_recurring"] = True
            body["recurrence_rule"] = rule[6:] if rule.upper().startswith("RRULE:") else rule
        if call.data.get("routine"):
            _needs(c, 2, 104)
            if "recurrence_rule" not in body:
                raise ServiceValidationError(translation_domain=DOMAIN, translation_key="routine_needs_recurrence")
            body["is_routine"] = True
        # with member_id the task is created as that member (creator; private tasks belong to them)
        return _resp(call, await _run(c, "POST", "/api/v1/tasks", body, client=_acting(c, call.data.get("member_id"))))

    async def complete_task(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        body: dict[str, Any] = {"status": call.data.get("status", "done")}
        if "done_by_user_id" in call.data:
            body["done_by_user_id"] = call.data["done_by_user_id"]
        elif body["status"] == "done" and call.context.user_id:
            user = await hass.auth.async_get_user(call.context.user_id)
            if user and user.name:
                first = user.name.strip().lower().split(" ")[0]
                for mid, name in c.data.members.items():
                    if str(name).strip().lower().split(" ")[0] == first:
                        body["done_by_user_id"] = mid
                        break
        member = call.data.get("member_id", c.data.task_via.get(call.data["task_id"]))
        await _run(c, "PATCH", f"/api/v1/tasks/{call.data['task_id']}/status", body, client=_acting(c, member))

    async def add_shopping_item(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        body = {k: call.data[k] for k in ("name", "quantity", "category", "notes") if k in call.data}
        if "category" not in body:
            cat = await category_for(c.client, body["name"], [str(x.get("name")) for x in c.data.shopping_categories])
            if cat:
                body["category"] = cat
        await _run(c, "POST", f"/api/v1/shopping/{_first_list(c, call.data.get('list_id'))}/items", body)

    async def sort_shopping(call: ServiceCall) -> ServiceResponse:
        """Give uncategorized items of a list (or all lists) a category – same logic as for new items."""
        c = _coordinator(hass, call)
        lists = [call.data["list_id"]] if call.data.get("list_id") else [x["id"] for x in c.data.shopping_lists]
        names = [str(x.get("name")) for x in c.data.shopping_categories]
        changed: list[dict[str, Any]] = []
        try:
            for lid in lists:
                for it in as_list(await c.client.get(f"/api/v1/shopping/{lid}/items"), "items"):
                    if not is_uncategorized(it.get("category")):
                        continue
                    cat = await category_for(c.client, str(it.get("name") or ""), names)
                    if cat:
                        await c.client.patch(f"/api/v1/shopping/items/{it['id']}", {"category": cat})
                        changed.append({"name": it.get("name"), "category": cat})
        except YuvomiError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="api_error", translation_placeholders={"error": str(err)}) from err
        await c.async_request_refresh()
        return {"changed": changed}

    async def clear_checked(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        await _run(c, "DELETE", f"/api/v1/shopping/{_first_list(c, call.data.get('list_id'))}/items/checked")

    async def add_meal(call: ServiceCall) -> ServiceResponse:
        c = _coordinator(hass, call)
        body = {k: call.data[k] for k in ("title", "meal_type", "notes", "recipe_id", "cook_user_id") if k in call.data}
        body["date"] = str(call.data["date"])
        if "start_time" in call.data or "duration_minutes" in call.data:
            _needs(c, 2, 104)
            if "start_time" in call.data:
                body["start_time"] = call.data["start_time"].strftime("%H:%M")
            if "duration_minutes" in call.data:
                body["duration_minutes"] = call.data["duration_minutes"]
        return _resp(call, await _run(c, "POST", "/api/v1/meals", body))

    async def meals_to_shopping(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        await _run(
            c, "POST", f"/api/v1/shopping/{_first_list(c, call.data.get('list_id'))}/import-meal-plan",
            {"from": str(call.data["from_date"]), "to": str(call.data["to_date"])},
        )

    async def pantry_to_shopping(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        # Yuvomi takes the entries to add; the integration picks what is empty or at/below its minimum
        try:
            pantry = as_list(await c.client.get("/api/v1/pantry"), "items")
        except YuvomiError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="api_error", translation_placeholders={"error": str(err)}) from err
        items = [{"pantry_item_id": int(i["id"])} for i in pantry_low(pantry) if str(i.get("id", "")).isdigit()]
        if items:
            await _run(c, "POST", f"/api/v1/shopping/{_first_list(c, call.data.get('list_id'))}/import-pantry", {"items": items})

    async def shopping_to_pantry(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        await _run(c, "POST", "/api/v1/pantry/import-shopping", {"list_id": _first_list(c, call.data.get("list_id"))})

    def _needs(c: YuvomiCoordinator, *version: int) -> None:
        if c.data.version and _ver(c.data.version) < version:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="needs_version",
                translation_placeholders={"needed": ".".join(map(str, version)), "version": c.data.version},
            )

    async def take_from_pantry(call: ServiceCall) -> ServiceResponse:
        """Take an amount out of the pantry (Yuvomi subtracts, so parallel changes add up)."""
        c = _coordinator(hass, call)
        _needs(c, 2, 101)
        try:
            pantry = as_list(await c.client.get("/api/v1/pantry"), "items")
        except YuvomiError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="api_error", translation_placeholders={"error": str(err)}) from err
        if "item_id" not in call.data and "name" not in call.data:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="item_or_name")
        if "item_id" in call.data:
            batches = [i for i in pantry if i.get("id") == call.data["item_id"]]
        else:
            name = " ".join(call.data["name"].split()).casefold()
            batches = [i for i in pantry if " ".join(str(i.get("name") or "").split()).casefold() == name]
            # several batches: the one that expires first goes first; never mix units
            batches.sort(key=lambda i: (not float(i.get("quantity") or 0), i.get("expires_on") or "9999", i.get("id")))
            batches = [i for i in batches if i.get("unit") == batches[0].get("unit")]
        if not batches:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="item_not_found")
        left, taken = float(call.data["amount"]), 0.0
        rest = {i["id"]: float(i.get("quantity") or 0) for i in batches}
        try:
            for batch in batches:
                if left <= 0 or not rest[batch["id"]]:
                    continue
                result = await c.client.post(f"/api/v1/pantry/{batch['id']}/take", {"amount": round(min(left, rest[batch["id"]]), 2)})
                got = float((result or {}).get("taken") or 0)
                rest[batch["id"]] = float((unwrap(result) or {}).get("quantity") or 0)
                taken, left = round(taken + got, 2), round(left - got, 2)
        except YuvomiError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="api_error", translation_placeholders={"error": str(err)}) from err
        finally:
            await c.async_request_refresh()
        if not call.return_response:
            return None
        return {"name": batches[0].get("name"), "unit": batches[0].get("unit"), "taken": taken, "missing": max(left, 0), "remaining": round(sum(rest.values()), 2)}

    async def take_recipe_from_pantry(call: ServiceCall) -> ServiceResponse:
        """Subtract a cooked recipe's ingredients – those the household linked to a pantry product in Yuvomi."""
        c = _coordinator(hass, call)
        _needs(c, 2, 101)
        return _resp(call, await _run(c, "POST", f"/api/v1/recipes/{call.data['recipe_id']}/take-from-pantry", {}))

    reg("take_from_pantry", take_from_pantry, {
        vol.Exclusive("item_id", "item"): vol.Coerce(int), vol.Exclusive("name", "item"): cv.string,
        vol.Required("amount"): vol.All(vol.Coerce(float), vol.Range(min=0.01)),
    }, OPT)
    reg("take_recipe_from_pantry", take_recipe_from_pantry, {vol.Required("recipe_id"): vol.Coerce(int)}, OPT)
    reg("add_task", add_task, {
        vol.Required("title"): cv.string, vol.Optional("description"): cv.string, vol.Optional("due_date"): cv.date, vol.Optional("due_time"): cv.time,
        vol.Optional("assigned_to"): vol.All(cv.ensure_list, [vol.Coerce(int)]),
        vol.Optional("priority"): vol.In(["none", "low", "medium", "high", "urgent"]),
        vol.Optional("category"): cv.string, vol.Optional("points"): vol.Coerce(int),
        vol.Optional("visibility"): vol.In(["all", "assignees", "private"]), vol.Optional("recurrence"): cv.string,
        vol.Optional("routine"): cv.boolean, vol.Optional("member_id"): vol.Coerce(int),
    }, OPT)

    async def add_task_from_template(call: ServiceCall) -> ServiceResponse:
        c = _coordinator(hass, call)
        _needs(c, 2, 104)
        client = _acting(c, call.data.get("member_id"))
        wanted = " ".join(call.data["template"].split()).casefold()
        try:
            templates = as_list(await client.get("/api/v1/tasks/templates"), "templates")
        except YuvomiError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="api_error", translation_placeholders={"error": str(err)}) from err
        found = next((t for t in templates if " ".join(str(t.get("name") or "").split()).casefold() == wanted), None)
        found = found or next((t for t in templates if str(t.get("id")) == wanted), None)
        if found is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="template_not_found",
                translation_placeholders={"names": ", ".join(str(t.get("name")) for t in templates) or "–"},
            )
        body = {"visibility": call.data["visibility"]} if "visibility" in call.data else {}
        return _resp(call, await _run(c, "POST", f"/api/v1/tasks/templates/{found['id']}/tasks", body, client=client))

    reg("add_task_from_template", add_task_from_template, {
        vol.Required("template"): cv.string, vol.Optional("visibility"): vol.In(["all", "assignees", "private"]),
        vol.Optional("member_id"): vol.Coerce(int),
    }, OPT)
    reg("complete_task", complete_task, {
        vol.Required("task_id"): vol.Coerce(int), vol.Optional("done_by_user_id"): vol.Coerce(int),
        vol.Optional("status", default="done"): vol.In(["done", "open", "in_progress"]),
        vol.Optional("member_id"): vol.Coerce(int),
    })
    reg("add_shopping_item", add_shopping_item, {
        vol.Required("name"): cv.string, vol.Optional("list_id"): vol.Coerce(int), vol.Optional("quantity"): cv.string,
        vol.Optional("category"): cv.string, vol.Optional("notes"): cv.string,
    })
    reg("clear_checked", clear_checked, {vol.Optional("list_id"): vol.Coerce(int)})
    reg("sort_shopping", sort_shopping, {vol.Optional("list_id"): vol.Coerce(int)}, SupportsResponse.OPTIONAL)
    reg("add_meal", add_meal, {
        vol.Required("date"): cv.date, vol.Required("title"): cv.string,
        vol.Optional("meal_type", default="dinner"): vol.In(["breakfast", "lunch", "dinner", "snack"]),
        vol.Optional("notes"): cv.string, vol.Optional("recipe_id"): vol.Coerce(int), vol.Optional("cook_user_id"): vol.Coerce(int),
        vol.Optional("start_time"): cv.time, vol.Optional("duration_minutes"): vol.All(vol.Coerce(int), vol.Range(min=1, max=1440)),
    }, OPT)
    reg("meals_to_shopping", meals_to_shopping, {vol.Required("from_date"): cv.date, vol.Required("to_date"): cv.date, vol.Optional("list_id"): vol.Coerce(int)})
    reg("pantry_to_shopping", pantry_to_shopping, {vol.Optional("list_id"): vol.Coerce(int)})
    reg("shopping_to_pantry", shopping_to_pantry, {vol.Optional("list_id"): vol.Coerce(int)})

    # --- Haushalt, Inventar, Budget -------------------------------------------

    async def complete_housekeeping(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        await _run(c, "POST", f"/api/v1/housekeeping/decay-tasks/{call.data['task_id']}/complete")

    async def housekeeper_check(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        body: dict[str, Any] = {"timezone": str(dt_util.get_default_time_zone())}
        try:
            workers = as_list(await c.client.get("/api/v1/housekeeping/workers"))
        except YuvomiError:
            workers = []
        if "worker_id" in call.data:
            body["worker_id"] = call.data["worker_id"]
        else:
            # Yuvomi needs the housekeeper; with exactly one profile it is unambiguous
            if len(workers) == 1 and workers[0].get("id") is not None:
                body["worker_id"] = workers[0]["id"]
            elif len(workers) > 1:
                raise ServiceValidationError(translation_domain=DOMAIN, translation_key="worker_required")
        if "extras" in call.data:
            body["extras"] = call.data["extras"]
        worker = next((w for w in workers if w.get("id") == body.get("worker_id")), {})
        if call.data["direction"] == "in" and worker.get("daily_rate") is not None:
            # the visit's rate is mandatory (0 when paid by the hour); not sent if this token may not see amounts
            body["daily_rate"] = 0 if worker.get("rate_type") == "hourly" else float(worker["daily_rate"])
        await _run(c, "POST", f"/api/v1/housekeeping/work-sessions/check-{call.data['direction']}", body)

    async def complete_inventory_date(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        body: dict[str, Any] = {k: call.data[k] for k in ("odometer", "vendor", "note") if k in call.data}
        body["performed_on"] = str(call.data.get("performed_on") or dt_util.now().date())
        await _run(c, "POST", f"/api/v1/inventory/items/{call.data['item_id']}/dates/{call.data['date_id']}/complete", body)

    async def add_budget_entry(call: ServiceCall) -> ServiceResponse:
        c = _coordinator(hass, call)
        # Yuvomi: Art ergibt sich aus der Kategorie, Ausgaben sind negativ
        expense = call.data.get("entry_type", "expense") == "expense"
        amount = abs(float(call.data["amount"]))
        body: dict[str, Any] = {
            "title": call.data["title"],
            "amount": -amount if expense else amount,
            "date": str(call.data["date"]),
            "category": call.data.get("category") or ("financial_other" if expense else "Sonstiges Einkommen"),
        }
        body |= {k: call.data[k] for k in ("category", "subcategory", "account_id", "visibility") if k in call.data}
        return _resp(call, await _run(c, "POST", "/api/v1/budget", body))

    async def renew_subscription(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        sub_id = call.data["subscription_id"]
        sub = next((s for s in c.data.subscriptions if s.get("id") == sub_id), None)
        await _run(c, "POST", f"/api/v1/budget/subscriptions/{sub_id}/renew", renew_body(sub, c.data.version))

    async def loan_payment(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        body: dict[str, Any] = {"paid_date": str(call.data.get("paid_date") or dt_util.now().date())}
        if "amount" in call.data:
            body["amount"] = call.data["amount"]
        await _run(c, "POST", f"/api/v1/budget/loans/{call.data['loan_id']}/payments", body)

    reg("complete_housekeeping", complete_housekeeping, {vol.Required("task_id"): vol.Coerce(int)})
    reg("housekeeper_check", housekeeper_check, {
        vol.Required("direction"): vol.In(["in", "out"]), vol.Optional("worker_id"): vol.Coerce(int), vol.Optional("extras"): vol.Coerce(float),
    })
    reg("complete_inventory_date", complete_inventory_date, {
        vol.Required("item_id"): vol.Coerce(int), vol.Required("date_id"): vol.Coerce(int),
        vol.Optional("performed_on"): cv.date, vol.Optional("odometer"): vol.All(vol.Coerce(float), vol.Coerce(int), vol.Range(min=0)),
        vol.Optional("vendor"): cv.string, vol.Optional("note"): cv.string,
    })
    reg("add_budget_entry", add_budget_entry, {
        vol.Required("title"): cv.string, vol.Required("amount"): vol.Coerce(float), vol.Required("date"): cv.date,
        vol.Optional("entry_type", default="expense"): vol.In(["expense", "income"]),
        vol.Optional("category"): cv.string, vol.Optional("subcategory"): cv.string, vol.Optional("account_id"): vol.Coerce(int),
        vol.Optional("visibility"): vol.In(["private", "shared", "shared_amount"]),
    }, OPT)
    reg("renew_subscription", renew_subscription, {vol.Required("subscription_id"): vol.Coerce(int)})
    reg("loan_payment", loan_payment, {vol.Required("loan_id"): vol.Coerce(int), vol.Optional("paid_date"): cv.date, vol.Optional("amount"): vol.All(vol.Coerce(float), vol.Range(min=0.01))})

    # --- Belohnungen, Erinnerungen, Notizen -----------------------------------

    async def reward_bonus(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        await _run(c, "POST", "/api/v1/rewards/bonus", {"user_id": call.data["user_id"], "delta": call.data["points"], "reason": call.data.get("reason") or None})

    async def redeem_reward(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        body: dict[str, Any] = {"catalog_id": call.data["catalog_id"]}
        if "user_id" in call.data:
            body["user_id"] = call.data["user_id"]
        await _run(c, "POST", "/api/v1/rewards/redemptions", body)

    async def set_reward_goal(call: ServiceCall) -> None:
        """The reward a member saves for; without a reward the goal is cleared."""
        c = _coordinator(hass, call)
        _needs(c, 2, 102)
        uid = call.data["user_id"]
        client = c.member_clients[uid][0] if uid in c.member_clients else c.client  # else it takes an administrator
        await _run(c, "PUT", f"/api/v1/rewards/participants/{uid}/goal", {"catalog_id": call.data.get("catalog_id")}, client=client)

    reg("set_reward_goal", set_reward_goal, {vol.Required("user_id"): vol.Coerce(int), vol.Optional("catalog_id"): vol.Coerce(int)})

    async def dismiss_reminder(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        member = call.data.get("member_id")
        if member is None:  # a reminder belongs to the member who asked for it
            owner = next((r.get("created_by") for r in c.data.reminders if r.get("id") == call.data["reminder_id"]), None)
            member = int(owner) if owner is not None and int(owner) in c.member_clients else None
        await _run(c, "PATCH", f"/api/v1/reminders/{call.data['reminder_id']}/dismiss", client=_acting(c, member))

    async def pin_note(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        # Yuvomi only toggles: read the note first and leave it alone when it already is as wanted
        client = _note_client(c, call.data["note_id"])
        try:
            notes = as_list(await client.get("/api/v1/notes"), "notes")
        except YuvomiError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="api_error", translation_placeholders={"error": str(err)}) from err
        note = next((n for n in notes if n.get("id") == call.data["note_id"]), None)
        if note is None or bool(note.get("pinned")) != call.data.get("pinned", True):
            await _run(c, "PATCH", f"/api/v1/notes/{call.data['note_id']}/pin", client=client)

    async def check_note_item(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        await _run(c, "PATCH", f"/api/v1/notes/{call.data['note_id']}/check", {"line": call.data["line"], "checked": call.data.get("checked", True)}, client=_note_client(c, call.data["note_id"]))

    # --- Verfügbarkeit (Yuvomi 2.98+, immer der Status des API-Schlüssel-Kontos) ---
    async def set_availability(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        now = dt_util.utcnow()
        if "until" in call.data:
            until = call.data["until"]
            if until.tzinfo is None:  # a time without zone is meant in the HA time zone
                until = until.replace(tzinfo=dt_util.get_default_time_zone())
            until = dt_util.as_utc(until)
        elif "duration" in call.data:
            until = now + call.data["duration"]
        else:  # until midnight, like the app's default
            until = dt_util.as_utc(dt_util.start_of_local_day() + timedelta(days=1))
        if until <= now + timedelta(minutes=1) or until > now + timedelta(days=30):
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="availability_expiry")
        body = {
            "state": call.data["state"],
            "note": call.data.get("note") or None,
            "expires_at": until.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        await _run(c, "PUT", "/api/v1/availability", body, client=_acting(c, call.data.get("member_id")))

    async def clear_availability(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        await _run(c, "DELETE", "/api/v1/availability", client=_acting(c, call.data.get("member_id")))

    reg("set_availability", set_availability, {
        vol.Required("state"): vol.In(["available", "busy", "do_not_disturb", "away"]),
        vol.Optional("note"): vol.All(cv.string, vol.Length(max=200)),
        vol.Exclusive("duration", "expiry"): cv.positive_time_period,
        vol.Exclusive("until", "expiry"): cv.datetime,
        vol.Optional("member_id"): vol.Coerce(int),
    })
    reg("clear_availability", clear_availability, {vol.Optional("member_id"): vol.Coerce(int)})

    reg("reward_bonus", reward_bonus, {vol.Required("user_id"): vol.Coerce(int), vol.Required("points"): vol.All(vol.Coerce(int), vol.Range(min=-1000000, max=1000000), vol.NotIn([0])), vol.Optional("reason"): cv.string})
    reg("redeem_reward", redeem_reward, {vol.Required("catalog_id"): vol.Coerce(int), vol.Optional("user_id"): vol.Coerce(int)})
    reg("dismiss_reminder", dismiss_reminder, {vol.Required("reminder_id"): vol.Coerce(int), vol.Optional("member_id"): vol.Coerce(int)})
    reg("pin_note", pin_note, {vol.Required("note_id"): vol.Coerce(int), vol.Optional("pinned", default=True): cv.boolean})
    reg("check_note_item", check_note_item, {vol.Required("note_id"): vol.Coerce(int), vol.Required("line"): vol.Coerce(int), vol.Optional("checked", default=True): cv.boolean})

    # --- Gesundheit ----------------------------------------------------------

    async def add_vital(call: ServiceCall) -> ServiceResponse:
        c = _coordinator(hass, call)
        body = {k: call.data[k] for k in ("type", "unit", "note", "user_id", "visibility") if k in call.data}
        body["type"] = VITAL_ALIAS.get(body["type"], body["type"])
        # Yuvomi: value_num, for blood pressure systolic / diastolic / pulse
        if body["type"] == "bp":
            if "systolic" not in call.data or "diastolic" not in call.data:
                raise ServiceValidationError(translation_domain=DOMAIN, translation_key="vital_bp_values")
            values = {"value_num": "systolic", "value_num2": "diastolic", "value_num3": "pulse"}
        else:
            if "value" not in call.data:
                raise ServiceValidationError(translation_domain=DOMAIN, translation_key="vital_value")
            values = {"value_num": "value"}
        body |= {k: call.data[src] for k, src in values.items() if src in call.data}
        body["measured_at"] = dt_util.as_local(call.data.get("measured_at") or dt_util.now()).strftime("%Y-%m-%dT%H:%M")
        return _resp(call, await _run(c, "POST", "/api/v1/health/vitals", body))

    async def medication_dose(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        log_id = call.data.get("log_id")
        action = call.data.get("action", "take")
        if log_id is not None:
            body = {"stock_deduct": call.data["stock_deduct"]} if "stock_deduct" in call.data and action == "take" else {}
            await _run(c, "POST", f"/api/v1/health/logs/{log_id}/{action}", body)
            return
        if "medication_id" not in call.data:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="log_or_medication")
        body = {"status": "taken" if action == "take" else "skipped", "taken_at": dt_util.now().strftime("%Y-%m-%dT%H:%M")}
        if "stock_deduct" in call.data and action == "take":
            body["stock_deduct"] = call.data["stock_deduct"]
        await _run(c, "POST", f"/api/v1/health/medications/{call.data['medication_id']}/logs", body)

    async def add_nutrition(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        body = {k: call.data[k] for k in ("title", "meal_type", "energy_kcal", "protein_g", "carbs_g", "fat_g", "sugar_g", "fiber_g", "salt_g", "note") if k in call.data}
        body["consumed_at"] = dt_util.now().strftime("%Y-%m-%dT%H:%M")
        await _run(c, "POST", "/api/v1/health/nutrition/entries", body)

    async def log_recipe_eaten(call: ServiceCall) -> ServiceResponse:
        """Yuvomi multiplies the recipe's values per portion and writes them into the nutrition log."""
        c = _coordinator(hass, call)
        _needs(c, 2, 104)
        when = call.data.get("consumed_at")
        body: dict[str, Any] = {k: call.data[k] for k in ("recipe_id", "portions", "meal_type", "user_id") if k in call.data}
        body["consumed_at"] = (dt_util.as_local(when) if when else dt_util.now()).strftime("%Y-%m-%dT%H:%M")
        return _resp(call, await _run(c, "POST", "/api/v1/health/nutrition/entries/from-recipe", body))

    reg("log_recipe_eaten", log_recipe_eaten, {
        vol.Required("recipe_id"): vol.Coerce(int),
        vol.Optional("portions", default=1): vol.All(vol.Coerce(float), vol.Range(min=0.01, max=99)),
        vol.Optional("meal_type"): vol.In(["breakfast", "lunch", "dinner", "snack"]),
        vol.Optional("consumed_at"): cv.datetime, vol.Optional("user_id"): vol.Coerce(int),
    }, OPT)
    reg("add_vital", add_vital, {
        vol.Required("type"): vol.All(cv.string, vol.Lower, vol.In([*VITAL_TYPES, *VITAL_ALIAS])),
        vol.Optional("value"): vol.Coerce(float), vol.Optional("unit"): cv.string,
        vol.Optional("systolic"): vol.Coerce(int), vol.Optional("diastolic"): vol.Coerce(int), vol.Optional("pulse"): vol.Coerce(int),
        vol.Optional("note"): cv.string, vol.Optional("user_id"): vol.Coerce(int),
        vol.Optional("visibility"): vol.In(["private", "family"]), vol.Optional("measured_at"): cv.datetime,
    }, OPT)
    reg("medication_dose", medication_dose, {
        vol.Optional("log_id"): vol.Coerce(int), vol.Optional("medication_id"): vol.Coerce(int),
        vol.Optional("action", default="take"): vol.In(["take", "skip"]), vol.Optional("stock_deduct"): vol.Coerce(float),
    })
    reg("add_nutrition", add_nutrition, {
        vol.Required("title"): cv.string, vol.Optional("meal_type"): vol.In(["breakfast", "lunch", "dinner", "snack"]),
        **{vol.Optional(k): vol.Coerce(float) for k in ("energy_kcal", "protein_g", "carbs_g", "fat_g", "sugar_g", "fiber_g", "salt_g")},
        vol.Optional("note"): cv.string,
    })

    # --- Sonstiges ----------------------------------------------------------

    async def refresh(call: ServiceCall) -> None:
        await _coordinator(hass, call).async_request_refresh()

    reg("refresh", refresh, {})

    async def sync_bring(call: ServiceCall) -> ServiceResponse:
        c = _coordinator(hass, call)
        sync = getattr(c, "bring_sync", None)
        if sync is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_bring_sync")
        return {"ergebnis": await sync.async_sync()}

    reg("sync_bring", sync_bring, {}, OPT)
