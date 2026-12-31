"""Sensoren der Version 2: Vorrat, Inventar, Budget, Abos, Kredite, Belohnungen,
Erinnerungen, Notizen, Kontakte, Dokumente, Schichten, Gesundheit."""

from __future__ import annotations

import copy
import dataclasses
from datetime import date, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import leaderboard
from .coordinator import YuvomiCoordinator, YuvomiData, first, parse_date
from .entity import YuvomiEntity, module_available
from .sensor import YuvomiSensorDescription, household_currency
from .util import medication_ended, pantry_low, rrule_text, txt, warranty_end


def _f(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _minor(v: Any, minor_unit: Any = 2) -> float | None:
    x = _f(v)
    if x is None:
        return None
    try:
        return round(x / (10 ** int(minor_unit if minor_unit is not None else 2)), 2)
    except (TypeError, ValueError):
        return x


def _days(d: date | None) -> int | None:
    return (d - dt_util.now().date()).days if d else None


def _pantry_low(d: YuvomiData) -> list[dict[str, Any]]:
    return pantry_low(d.pantry)


def _subs_monthly(d: YuvomiData) -> float | None:
    total = 0.0
    found = False
    for s in d.subscriptions:
        if s.get("status") in ("paused", "completed", "cancelled"):
            continue
        if s.get("enabled") in (0, False):
            continue
        m = _f(s.get("monthly_base"))  # in the household currency
        if m is None:
            amount = _f(s.get("amount"))
            cycle = (s.get("billing_cycle") or s.get("cycle") or "monthly").lower()
            factor = {"weekly": 52 / 12, "monthly": 1, "quarterly": 1 / 3, "half_yearly": 1 / 6, "yearly": 1 / 12, "annually": 1 / 12}.get(cycle, 1)
            m = amount * factor / (_f(s.get("cycle_interval")) or 1) if amount is not None else None
        if m is not None:
            total += m
            found = True
    return round(total, 2) if found else None


def _latest_vital(d: YuvomiData, vtype: str) -> dict[str, Any] | None:
    items = [v for v in d.vitals if v.get("type") == vtype]
    items.sort(key=lambda v: v.get("measured_at") or "", reverse=True)
    return items[0] if items else None


def _vital_value(v: dict[str, Any] | None) -> Any:
    if not v:
        return None
    value = _f(v.get("value_num"))
    if v.get("type") == "bp":
        dia = _f(v.get("value_num2"))
        return f"{value:g}/{dia:g}" if value is not None and dia is not None else None
    if v.get("type") == "weight" and value is not None:  # Yuvomi keeps the unit it was entered in
        factor = _KG_PER.get(str(v.get("unit") or "kg").strip().lower())
        return round(value * factor, 2) if factor else None
    return value


_KG_PER = {"kg": 1, "g": 0.001, "lb": 0.45359237, "lbs": 0.45359237, "stone": 6.35029318}


def _split_rows(d: YuvomiData) -> tuple[str, list[tuple[dict[str, Any], int]]] | None:
    """Currency and rows of the balance: the household currency, else the only other one there is."""
    if "total_owed" not in d.split and "total_owing" not in d.split:
        return None
    home = household_currency(d)
    rows = [(r, 1) for r in d.split.get("total_owed") or []] + [(r, -1) for r in d.split.get("total_owing") or []]
    own = [x for x in rows if (x[0].get("currency") or home) == home]
    others = {r.get("currency") for r, _ in rows}
    if own or not rows:
        return home, own
    if len(others) == 1:
        return str(others.pop()), rows
    return None  # sums over different currencies would be meaningless (see the details attribute)


def _split_net(d: YuvomiData) -> float | None:
    """What the others owe me minus what I owe (Yuvomi lists both per currency, always positive)."""
    if (found := _split_rows(d)) is None:
        return None
    return round(sum(sign * (_f(r.get("amount")) or 0) for r, sign in found[1]), 2)


def _split_unit(d: YuvomiData) -> str:
    found = _split_rows(d)
    return found[0] if found else household_currency(d)


def _today_shifts(d: YuvomiData) -> list[dict[str, Any]]:
    today = dt_util.now().date()
    return [s for s in d.shifts if parse_date(s.get("date_key")) == today and not s.get("is_free")]


def _shift_text(d: YuvomiData, s: dict[str, Any]) -> str:
    try:
        who = str(d.members.get(int(s["user_id"])) or "").split(" ")[0]
    except (KeyError, TypeError, ValueError):
        who = ""
    return f"{who} {(s.get('shift_type') or {}).get('name') or ''}".strip()


# --- Aufgaben-Statistik aus Yuvomis Erledigungs-Historie --------------------


def _done_dt(c: dict[str, Any]):
    return dt_util.parse_datetime(str(c.get("completed_at") or "").replace(" ", "T"))


def _done_since(d: YuvomiData, days: int, until_days: int = 0) -> list[dict[str, Any]]:
    now = dt_util.now()
    start = dt_util.start_of_local_day(now) - timedelta(days=days - 1)
    end = dt_util.start_of_local_day(now) - timedelta(days=until_days - 1) if until_days else now + timedelta(days=1)
    out = []
    for c in d.completions:
        t = _done_dt(c)
        if t and start <= dt_util.as_local(t) < end:
            out.append(c)
    return out


def _who(c: dict[str, Any]) -> str:
    return str(c.get("person_name") or c.get("user_name") or "?").split(" ")[0]


def _count_by(items: list[dict[str, Any]], key) -> dict[str, int]:
    out: dict[str, int] = {}
    for c in items:
        k = key(c)
        out[k] = out.get(k, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def _week_attrs(d: YuvomiData) -> dict[str, Any]:
    week, prev = _done_since(d, 7), _done_since(d, 14, 7)
    today = dt_util.now().date()
    per_day = []
    for i in range(13, -1, -1):
        day = today - timedelta(days=i)
        per_day.append({"datum": day.isoformat(), "anzahl": sum(1 for c in d.completions if (t := _done_dt(c)) and dt_util.as_local(t).date() == day)})
    return {
        "vorwoche": len(prev),
        "je_person": _count_by(week, _who),
        "je_kategorie": _count_by(week, lambda c: c.get("category") or "misc"),
        "je_tag": per_day,
        "punkte": sum(int(c.get("points") or 0) for c in week),
    }


def _streak(d: YuvomiData) -> int:
    days = {dt_util.as_local(t).date() for c in d.completions if (t := _done_dt(c))}
    n, day = 0, dt_util.now().date()
    if day not in days:
        day -= timedelta(days=1)
    while day in days:
        n += 1
        day -= timedelta(days=1)
    return n


def _recurring(d: YuvomiData) -> list[dict[str, Any]]:
    out = []
    for t in d.tasks:
        if not t.get("is_recurring") or t.get("status") == "done":
            continue
        sid = t.get("recurrence_series_id") or t.get("id")
        runs = [c for c in d.completions if c.get("series_id") == sid or c.get("task_id") == t.get("id")]
        last = max((_done_dt(c) for c in runs if _done_dt(c)), default=None)
        out.append({
            "id": t.get("id"), "titel": t.get("title"), "routine": bool(t.get("is_routine")), "regel": rrule_text(t.get("recurrence_rule"), d.german),
            "faellig": t.get("due_date"), "uhrzeit": t.get("due_time"),
            "zugewiesen": [u.get("display_name") for u in t.get("assigned_users") or []],
            "erledigt": len(runs), "zuletzt": last.isoformat() if last else None,
        })
    return sorted(out, key=lambda x: x["faellig"] or "9999")


def _rank(d: YuvomiData, period: str) -> list[dict[str, Any]]:
    return leaderboard.ranking(d.members, d.completions, d.ledger, period)


def _leader(d: YuvomiData) -> str | None:
    rows = _rank(d, "week")
    if not rows or (rows[0]["punkte"] == 0 and rows[0]["aufgaben"] == 0):
        return None
    return rows[0]["name"]


def _local_iso(value: Any) -> str | None:
    """'2026-12-17 07:00:00' (UTC, no offset) -> '2026-12-17T08:00:00+01:00' in the HA time zone."""
    t = dt_util.parse_datetime(str(value or "").replace(" ", "T"))
    if t is None:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt_util.UTC)
    return dt_util.as_local(t).isoformat()


def _reminder_row(d: YuvomiData, r: dict[str, Any]) -> dict[str, Any]:
    owner = r.get("created_by")
    try:
        name = d.members.get(int(owner)) if owner is not None else None
    except (TypeError, ValueError):
        name = None
    return {
        "id": r.get("id"),
        "titel": first(r, "title", "entity_title", "message"),
        "art": r.get("entity_type"),
        "objekt_id": r.get("entity_id"),
        # Yuvomi stores UTC without an offset – give a local timestamp with offset, keep the raw value
        "zeit": _local_iso(r.get("remind_at")),
        "zeit_utc": r.get("remind_at"),
        "notiz": r.get("note"),
        "fuer_id": owner,
        "fuer": name,
    }


def _current_meds(d: YuvomiData) -> list[dict[str, Any]]:
    today = dt_util.now().date()
    return [m for m in d.medications if not medication_ended(m, today)]


def _cookable(d: YuvomiData, status: str) -> dict[str, str]:
    return {
        str(r.get("id")): r.get("title") or r.get("name")
        for r in d.recipes
        if (r.get("cookability") or {}).get("status") == status
    }


def _oldest_pantry(d: YuvomiData) -> list[dict[str, Any]]:
    """What was bought longest ago and is still there (Yuvomi 2.104+ keeps a purchase date)."""
    rows = [
        {"name": i.get("name"), "gekauft": i["purchased_on"], "vor_tagen": -(_days(parse_date(i["purchased_on"])) or 0)}
        for i in d.pantry
        if i.get("purchased_on") and (_f(i.get("quantity")) or 0) > 0
    ]
    return sorted(rows, key=lambda r: r["gekauft"])[:15]


SENSORS_V2: tuple[YuvomiSensorDescription, ...] = (
    YuvomiSensorDescription(
        key="leaderboard", translation_key="leaderboard", module="tasks", icon="mdi:podium-gold",
        value_fn=_leader,
        attrs_fn=lambda d: {
            "woche": _rank(d, "week"),
            "monat": _rank(d, "month"),
            "quelle": leaderboard.source(d.ledger),
        },
    ),
    YuvomiSensorDescription(
        key="tasks_done_week", translation_key="tasks_done_week", module="tasks", icon="mdi:check-decagram-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(_done_since(d, 7)), attrs_fn=_week_attrs,
    ),
    YuvomiSensorDescription(
        key="tasks_done_month", translation_key="tasks_done_month", module="tasks", icon="mdi:calendar-check-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(_done_since(d, 30)),
        attrs_fn=lambda d: {"je_person": _count_by(_done_since(d, 30), _who), "je_kategorie": _count_by(_done_since(d, 30), lambda c: c.get("category") or "misc")},
    ),
    YuvomiSensorDescription(
        key="tasks_streak", translation_key="tasks_streak", module="tasks", icon="mdi:fire",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_streak,
    ),
    YuvomiSensorDescription(
        key="tasks_recurring", translation_key="tasks_recurring", module="tasks", icon="mdi:repeat",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(_recurring(d)), attrs_fn=lambda d: {"serien": _recurring(d)},
    ),
    YuvomiSensorDescription(
        key="pantry_items", translation_key="pantry_items", module="pantry", icon="mdi:fridge-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.pantry),
        attrs_fn=lambda d: {"am_laengsten_da": _oldest_pantry(d)},
    ),
    YuvomiSensorDescription(
        key="pantry_low", translation_key="pantry_low", module="pantry", icon="mdi:package-variant-remove",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(_pantry_low(d)),
        attrs_fn=lambda d: {"artikel": [i.get("name") for i in _pantry_low(d)]},
    ),
    YuvomiSensorDescription(
        key="recipes", translation_key="recipes", module="recipes", icon="mdi:book-open-variant",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.recipes),
        attrs_fn=lambda d: {
            "rezepte": {str(r.get("id")): r.get("title") or r.get("name") for r in d.recipes},
            # Yuvomi 2.104+, from ingredients linked to a pantry product
            "kochbar": _cookable(d, "ready"),
            "es_fehlt_etwas": _cookable(d, "missing"),
        },
    ),
    YuvomiSensorDescription(
        key="inventory_items", translation_key="inventory_items", module="inventory", icon="mdi:archive-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.inventory),
    ),
    YuvomiSensorDescription(
        key="subscriptions_monthly", translation_key="subscriptions_monthly", module="budget", icon="mdi:repeat",
        device_class=SensorDeviceClass.MONETARY, unit_fn=household_currency, suggested_display_precision=2,
        value_fn=_subs_monthly,
        attrs_fn=lambda d: {"abos": len(d.subscriptions)},
    ),
    YuvomiSensorDescription(
        key="loans_remaining", translation_key="loans_remaining", module="loans", icon="mdi:bank-outline",
        device_class=SensorDeviceClass.MONETARY, unit_fn=household_currency, suggested_display_precision=2,
        value_fn=lambda d: _f(first(d.loans_summary, "remaining_amount", "remaining_principal")),
        attrs_fn=lambda d: {"zusammenfassung": d.loans_summary},
    ),
    YuvomiSensorDescription(
        key="split_balance", translation_key="split_balance", module="split", icon="mdi:account-cash-outline",
        device_class=SensorDeviceClass.MONETARY, unit_fn=_split_unit, suggested_display_precision=2,
        value_fn=_split_net,
        attrs_fn=lambda d: {"details": d.split},
    ),
    YuvomiSensorDescription(
        key="rewards_pending", translation_key="rewards_pending", module="rewards", icon="mdi:gift-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: (d.rewards.get("pendingCount") or 0) + (d.rewards.get("moneyPendingCount") or 0),
    ),
    YuvomiSensorDescription(
        key="reminders_pending", translation_key="reminders_pending", module="reminders", icon="mdi:bell-ring-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.reminders),
        attrs_fn=lambda d: {
            "erinnerungen": [_reminder_row(d, r) for r in d.reminders],
            # not yet due, next 7 days, of all members connected with a token
            "anstehend": [_reminder_row(d, r) for r in d.reminders_upcoming],
        },
    ),
    YuvomiSensorDescription(
        key="notes_pinned", translation_key="notes_pinned", module="notes", icon="mdi:pin-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: sum(1 for n in d.notes if n.get("pinned")),
        attrs_fn=lambda d: {
            "angeheftet": [
                {"id": n.get("id"), "titel": n.get("title"), "text": (n.get("content") or "")[:500]}
                for n in d.notes
                if n.get("pinned")
            ],
            "gesamt": len(d.notes),
        },
    ),
    YuvomiSensorDescription(
        key="contacts", translation_key="contacts", module="contacts", icon="mdi:card-account-phone-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.contacts),
    ),
    YuvomiSensorDescription(
        key="documents_expiring", translation_key="documents_expiring", module="documents", icon="mdi:file-clock-outline",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: sum(1 for x in d.documents if x.get("expires_at")),
        attrs_fn=lambda d: {
            "dokumente": [
                {"name": x.get("name"), "ablauf": x.get("expires_at"), "in_tagen": _days(parse_date(x.get("expires_at")))}
                for x in d.documents
                if x.get("expires_at")
            ]
        },
    ),
    YuvomiSensorDescription(
        key="shifts_today", translation_key="shifts_today", module="schedule", icon="mdi:briefcase-clock-outline",
        value_fn=lambda d: ", ".join(_shift_text(d, s) for s in _today_shifts(d))[:255] or ("Frei" if d.german else "Free"),
        attrs_fn=lambda d: {"schichten": _today_shifts(d)},
    ),
    YuvomiSensorDescription(
        key="meds_due", translation_key="meds_due", module="health", icon="mdi:pill",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(_current_meds(d)),
        attrs_fn=lambda d: {
            "medikamente": [
                {"id": m.get("id"), "name": m.get("name"), "vorrat": first(m, "stock", "stock_qty", "stock_quantity"), "bis": m.get("end_date")}
                for m in _current_meds(d)
            ]
        },
    ),
    YuvomiSensorDescription(
        key="prevention_due", translation_key="prevention_due", module="health", icon="mdi:needle",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.prevention_due),
        attrs_fn=lambda d: {"faellig": d.prevention_due},
    ),
    YuvomiSensorDescription(
        key="weight", translation_key="weight", module="health", icon="mdi:scale-bathroom",
        device_class=SensorDeviceClass.WEIGHT, native_unit_of_measurement="kg",
        value_fn=lambda d: _vital_value(_latest_vital(d, "weight")),
        attrs_fn=lambda d: {"gemessen": (_latest_vital(d, "weight") or {}).get("measured_at")},
    ),
    YuvomiSensorDescription(
        key="blood_pressure", translation_key="blood_pressure", module="health", icon="mdi:heart-pulse",
        value_fn=lambda d: _vital_value(_latest_vital(d, "bp")),
        attrs_fn=lambda d: {"gemessen": (_latest_vital(d, "bp") or {}).get("measured_at")},
    ),
    YuvomiSensorDescription(
        key="nutrition_kcal", translation_key="nutrition_kcal", module="health", icon="mdi:food-apple-outline",
        native_unit_of_measurement="kcal", state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: _f((d.nutrition.get("totals") or {}).get("energy_kcal")),
        attrs_fn=lambda d: {"summen": d.nutrition.get("totals"), "ziel": d.nutrition.get("target")},
    ),
)


# --- Dynamische Sensoren (je Objekt) ----------------------------------------


class _DynamicSensor(YuvomiEntity, SensorEntity):
    """Ein Sensor je Yuvomi-Objekt, verschwindet (nicht verfügbar), wenn es weg ist."""

    collection: str = ""
    module_key: str = ""

    def __init__(self, coordinator: YuvomiCoordinator, obj_id: Any) -> None:
        super().__init__(coordinator, f"{self.collection}_{obj_id}", self.module_key)
        self._obj_id = obj_id

    def _obj(self) -> dict[str, Any] | None:
        for o in getattr(self.coordinator.data, self.collection):
            if str(o.get(self.id_field)) == str(self._obj_id):
                return o
        return None

    id_field = "id"

    @property
    def available(self) -> bool:
        return super().available and self._obj() is not None


class InventorySensor(_DynamicSensor):
    collection, module_key = "inventory", "inventory"
    _attr_device_class = SensorDeviceClass.DATE
    _attr_icon = "mdi:wrench-clock"

    @property
    def name(self) -> str:
        return f"{txt(self.hass, 'Wartung', 'Maintenance')} {(self._obj() or {}).get('name') or self._obj_id}"

    def _next(self) -> tuple[date | None, str | None, Any]:
        o = self._obj() or {}
        best: tuple[date | None, str | None, Any] = (None, None, None)
        for td in o.get("tracked_dates") or []:
            if not isinstance(td, dict):
                continue
            dd = parse_date(td.get("date"))
            if dd and (best[0] is None or dd < best[0]):
                best = (dd, td.get("label"), td.get("id"))
        return best

    @property
    def native_value(self) -> date | None:
        return self._next()[0]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        o = self._obj() or {}
        day, label, date_id = self._next()
        return {
            "item_id": self._obj_id,
            "termin": label,
            "date_id": date_id,
            "in_tagen": _days(day),
            "garantie_bis": (w := warranty_end(o)) and w.isoformat(),
            "kategorie": o.get("category"),
            "ort": o.get("location_path"),
            "kilometerstand": o.get("odometer"),
        }


class SubscriptionSensor(_DynamicSensor):
    collection, module_key = "subscriptions", "budget"
    _attr_device_class = SensorDeviceClass.DATE
    _attr_icon = "mdi:credit-card-clock-outline"

    @property
    def name(self) -> str:
        return f"{txt(self.hass, 'Abo', 'Subscription')} {(self._obj() or {}).get('name') or self._obj_id}"

    @property
    def native_value(self) -> date | None:
        return parse_date(first(self._obj() or {}, "next_payment_date", "next_payment", "next_due_date"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        o = self._obj() or {}
        return {
            "subscription_id": self._obj_id,
            "betrag": o.get("amount"),
            "waehrung": o.get("currency"),
            "zyklus": first(o, "billing_cycle", "cycle"),
            "status": o.get("status"),
            "in_tagen": _days(self.native_value),
            # Yuvomi 2.104+
            "verlaengert_automatisch": bool(o["auto_renew"]) if o.get("auto_renew") is not None else None,
            "wird_gebucht": bool(o["book_expense"]) if o.get("book_expense") is not None else None,
        }


class LoanSensor(_DynamicSensor):
    collection, module_key = "loans", "loans"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_icon = "mdi:bank-outline"

    @property
    def native_unit_of_measurement(self) -> str:
        return (self._obj() or {}).get("currency") or household_currency(self.coordinator.data)

    @property
    def name(self) -> str:
        return f"{txt(self.hass, 'Kredit', 'Loan')} {(self._obj() or {}).get('title') or self._obj_id}"

    @property
    def native_value(self) -> float | None:
        return _f(first(self._obj() or {}, "remaining_amount", "remaining_principal", "remaining"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        o = self._obj() or {}
        return {
            "loan_id": self._obj_id,
            "richtung": o.get("direction"),
            "naechste_rate": o.get("next_due_date"),
            "ende": o.get("projected_end_month"),
            "rate": o.get("installment_amount"),
        }


class AccountSensor(_DynamicSensor):
    collection, module_key = "accounts", "budget"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_icon = "mdi:wallet-outline"

    @property
    def name(self) -> str:
        return f"{txt(self.hass, 'Konto', 'Account')} {(self._obj() or {}).get('name') or self._obj_id}"

    @property
    def native_unit_of_measurement(self) -> str:
        return (self._obj() or {}).get("currency") or household_currency(self.coordinator.data)

    @property
    def native_value(self) -> float | None:
        return _f(first(self._obj() or {}, "balance", "running_balance", "current_balance"))


class MoneySensor(_DynamicSensor):
    collection, module_key = "money", "rewards"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_icon = "mdi:piggy-bank-outline"

    @property
    def name(self) -> str:
        return f"{txt(self.hass, 'Taschengeld', 'Pocket money')} {(self._obj() or {}).get('display_name') or self._obj_id}"

    @property
    def native_unit_of_measurement(self) -> str:
        return (self._obj() or {}).get("currency") or household_currency(self.coordinator.data)

    @property
    def native_value(self) -> float | None:
        o = self._obj() or {}
        return _minor(o.get("balance_minor"), o.get("minor_unit"))


class MedicationSensor(_DynamicSensor):
    collection, module_key = "medications", "health"
    _attr_icon = "mdi:pill"
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def name(self) -> str:
        return f"{txt(self.hass, 'Vorrat', 'Stock')} {(self._obj() or {}).get('name') or self._obj_id}"

    @property
    def native_value(self) -> float | None:
        return _f(first(self._obj() or {}, "stock", "stock_qty", "stock_quantity"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        o = self._obj() or {}
        return {"medication_id": self._obj_id, "dosis": o.get("dosage_text"), "einheit": o.get("stock_unit"), "bis": o.get("end_date")}


class PointsSensor(YuvomiEntity, SensorEntity):
    """Punktestand je Person (Belohnungen)."""

    _attr_icon = "mdi:star-circle-outline"
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_unit_of_measurement(self) -> str:
        return txt(self.hass, "Punkte", "points")

    def __init__(self, coordinator: YuvomiCoordinator, user_id: str) -> None:
        super().__init__(coordinator, f"points_{user_id}", "rewards")
        self._uid = user_id

    def _balances(self) -> dict[str, Any]:
        b = self.coordinator.data.rewards.get("balances")
        if isinstance(b, list):
            return {str(x.get("user_id") or x.get("id")): x.get("balance") for x in b if isinstance(x, dict)}
        return {str(k): v for k, v in b.items()} if isinstance(b, dict) else {}

    @property
    def name(self) -> str:
        return f"{txt(self.hass, 'Punkte', 'Points')} {self.coordinator.member_name(self._uid) or self._uid}"

    @property
    def available(self) -> bool:
        return super().available and self._uid in self._balances()

    @property
    def native_value(self) -> float | None:
        return _f(self._balances().get(self._uid))


class MemberSensor(YuvomiEntity, SensorEntity):
    """Aufgaben je Person: offen zugewiesen, erledigt Woche/Monat."""

    _attr_icon = "mdi:account-check-outline"
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_unit_of_measurement(self) -> str:
        return txt(self.hass, "offen", "open")

    def __init__(self, coordinator: YuvomiCoordinator, mid: int) -> None:
        super().__init__(coordinator, f"member_{mid}", "tasks")
        self._mid = mid

    @property
    def name(self) -> str:
        return f"{txt(self.hass, 'Aufgaben', 'Tasks')} {self.coordinator.data.members.get(self._mid, self._mid)}"

    @property
    def available(self) -> bool:
        return super().available and self._mid in self.coordinator.data.members

    def _mine(self) -> list[dict[str, Any]]:
        out = []
        for t in self.coordinator.data.tasks:
            ids = [u.get("id") for u in t.get("assigned_users") or []] or ([t.get("assigned_to")] if t.get("assigned_to") else [])
            if self._mid in ids and t.get("status") != "done" and not t.get("is_routine"):
                out.append(t)
        return out

    @property
    def native_value(self) -> int:
        return len(self._mine())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        d = self.coordinator.data
        mine = lambda cs: [c for c in cs if (c.get("person_user_id") or c.get("done_by_user_id") or c.get("user_id")) == self._mid]
        today = dt_util.now().date()
        over = [t for t in self._mine() if (dd := parse_date(t.get("due_date"))) and dd < today]
        info = d.member_info.get(self._mid, {})
        return {
            "member_id": self._mid,
            "farbe": info.get("farbe"),
            "erledigt_heute": len(mine(_done_since(d, 1))),
            "erledigt_woche": len(mine(_done_since(d, 7))),
            "erledigt_monat": len(mine(_done_since(d, 30))),
            "punkte_woche": sum(int(c.get("points") or 0) for c in mine(_done_since(d, 7))),
            "ueberfaellig": len(over),
            "offen": [t.get("title") for t in self._mine()],
        }


class MemberPointsSensor(YuvomiEntity, SensorEntity):
    """Points of one member this week (Yuvomi ledger or completed task points)."""

    _attr_icon = "mdi:star-four-points-circle-outline"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: YuvomiCoordinator, mid: int) -> None:
        super().__init__(coordinator, f"member_points_{mid}", "tasks")
        self._mid = mid

    @property
    def name(self) -> str:
        who = str(self.coordinator.data.members.get(self._mid, self._mid)).split(" ")[0]
        return f"{txt(self.hass, 'Punkte Woche', 'Points this week')} {who}"

    @property
    def native_unit_of_measurement(self) -> str:
        return txt(self.hass, "Punkte", "points")

    @property
    def available(self) -> bool:
        return super().available and self._mid in self.coordinator.data.members

    def _row(self, period: str) -> dict[str, Any]:
        return next((r for r in _rank(self.coordinator.data, period) if r["id"] == self._mid), {})

    @property
    def native_value(self) -> int | None:
        return self._row("week").get("punkte")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        w, m = self._row("week"), self._row("month")
        return {
            "platz_woche": w.get("platz"),
            "aufgaben_woche": w.get("aufgaben"),
            "punkte_monat": m.get("punkte"),
            "aufgaben_monat": m.get("aufgaben"),
            "platz_monat": m.get("platz"),
        }


AVAILABILITY_STATES = ["available", "busy", "do_not_disturb", "away", "none"]
_AVAILABILITY_ICONS = {
    "available": "mdi:account-check",
    "busy": "mdi:account-clock",
    "do_not_disturb": "mdi:minus-circle",
    "away": "mdi:account-arrow-right",
    "none": "mdi:account-outline",
}


class AvailabilitySensor(YuvomiEntity, SensorEntity):
    """Availability status a member shares in Yuvomi (2.98+): available, busy, do not disturb, away."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = AVAILABILITY_STATES
    _attr_translation_key = "availability"

    def __init__(self, coordinator: YuvomiCoordinator, mid: int) -> None:
        super().__init__(coordinator, f"availability_{mid}", "availability")
        self._mid = mid

    @property
    def name(self) -> str:
        who = str(self.coordinator.data.members.get(self._mid, self._mid)).split(" ")[0]
        return f"{txt(self.hass, 'Verfügbarkeit', 'Availability')} {who}"

    @property
    def available(self) -> bool:
        d = self.coordinator.data
        return super().available and self._mid in d.members and d.modules_ok.get("availability") is True

    def _row(self) -> dict[str, Any] | None:
        row = self.coordinator.data.availability.get(self._mid)
        if not row:
            return None
        until = dt_util.parse_datetime(str(row.get("expires_at") or ""))
        if until is not None and until <= dt_util.utcnow():
            return None  # expired since the last refresh
        return row

    @property
    def native_value(self) -> str:
        row = self._row()
        state = row.get("state") if row else None
        return state if state in AVAILABILITY_STATES else "none"

    @property
    def icon(self) -> str:
        return _AVAILABILITY_ICONS.get(self.native_value, "mdi:account-outline")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        row = self._row() or {}
        until = dt_util.parse_datetime(str(row.get("expires_at") or ""))
        return {
            "notiz": row.get("note"),
            "bis": dt_util.as_local(until).isoformat() if until else None,
            "user_id": self._mid,
        }


HEALTH_MEMBER_KEYS = ("meds_due", "prevention_due", "weight", "blood_pressure", "nutrition_kcal")


def _health_view(d: YuvomiData, uid: int) -> YuvomiData | None:
    """The data as the health sensors see it, with another member's health data."""
    h = d.health_members.get(uid)
    if h is None:
        return None
    v = copy.copy(d)
    v.medications, v.vitals = h["medications"], h["vitals"]
    v.prevention_due, v.nutrition = h["prevention_due"], h["nutrition"]
    return v


class MemberHealthSensor(YuvomiEntity, SensorEntity):
    """A health sensor for an additional member who shares their health data (own token)."""

    entity_description: YuvomiSensorDescription

    def __init__(self, coordinator: YuvomiCoordinator, description: YuvomiSensorDescription, mid: int) -> None:
        super().__init__(coordinator, f"health_{mid}_{description.key}", "health")
        self.entity_description = dataclasses.replace(description, translation_key=f"{description.translation_key}_member")
        self._mid = mid
        who = str(coordinator.data.members.get(mid) or mid).split(" ")[0]
        self._attr_translation_placeholders = {"member": who}

    @property
    def available(self) -> bool:
        return super().available and self._mid in self.coordinator.data.health_members

    @property
    def native_value(self) -> Any:
        v = _health_view(self.coordinator.data, self._mid)
        return self.entity_description.value_fn(v) if v else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        v = _health_view(self.coordinator.data, self._mid)
        fn = self.entity_description.attrs_fn
        return fn(v) if fn and v else None


DYNAMIC: list[tuple[type[_DynamicSensor], str]] = [
    (InventorySensor, "inventory"),
    (SubscriptionSensor, "subscriptions"),
    (LoanSensor, "loans"),
    (AccountSensor, "accounts"),
    (MoneySensor, "money"),
    (MedicationSensor, "medications"),
]


def setup_dynamic(
    coordinator: YuvomiCoordinator, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    known: set[str] = set()

    @callback
    def _add() -> None:
        new: list[SensorEntity] = []
        for cls, coll in DYNAMIC:
            if not module_available(coordinator, cls.module_key):
                continue
            for o in getattr(coordinator.data, coll):
                oid = o.get(cls.id_field)
                key = f"{coll}:{oid}"
                if oid is None or key in known:
                    continue
                known.add(key)
                new.append(cls(coordinator, oid))
        if module_available(coordinator, "tasks"):
            for mid in coordinator.data.members:
                if f"member:{mid}" not in known:
                    known.add(f"member:{mid}")
                    new.append(MemberSensor(coordinator, mid))
                if f"mpoints:{mid}" not in known:
                    known.add(f"mpoints:{mid}")
                    new.append(MemberPointsSensor(coordinator, mid))
        if module_available(coordinator, "health"):
            by_key = {desc.key: desc for desc in SENSORS_V2}
            for mid in coordinator.data.health_members:
                for key in HEALTH_MEMBER_KEYS:
                    if f"health:{mid}:{key}" not in known and key in by_key:
                        known.add(f"health:{mid}:{key}")
                        new.append(MemberHealthSensor(coordinator, by_key[key], mid))
        if coordinator.data.modules_ok.get("availability") is True:
            for mid in coordinator.data.members:
                if f"avail:{mid}" not in known:
                    known.add(f"avail:{mid}")
                    new.append(AvailabilitySensor(coordinator, mid))
        if module_available(coordinator, "rewards"):
            b = coordinator.data.rewards.get("balances")
            ids = (
                [str(x.get("user_id") or x.get("id")) for x in b if isinstance(x, dict)]
                if isinstance(b, list)
                else [str(k) for k in b] if isinstance(b, dict) else []
            )
            for uid in ids:
                if f"points:{uid}" not in known:
                    known.add(f"points:{uid}")
                    new.append(PointsSensor(coordinator, uid))
        if new:
            async_add_entities(new)

    _add()
    entry.async_on_unload(coordinator.async_add_listener(_add))

