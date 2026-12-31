"""Hilfsfunktionen."""

from __future__ import annotations

from calendar import monthrange
from datetime import date
from typing import Any

from homeassistant.util import dt as dt_util

_DAYS = {"MO": "Mo", "TU": "Di", "WE": "Mi", "TH": "Do", "FR": "Fr", "SA": "Sa", "SU": "So"}


def rrule_text(rule: str | None, de: bool = True) -> str | None:
    """RRULE as text: 'FREQ=WEEKLY;INTERVAL=2;BYDAY=SU' -> 'alle 2 Wochen (So)' / 'every 2 weeks (Su)'."""
    if not rule:
        return None
    parts = dict(p.split("=", 1) for p in str(rule).replace("RRULE:", "").split(";") if "=" in p)
    freq = parts.get("FREQ", "").upper()
    try:
        n = int(parts.get("INTERVAL", "1"))
    except ValueError:
        n = 1
    units = {
        "DAILY": ("täglich", "Tage", "daily", "days"), "WEEKLY": ("wöchentlich", "Wochen", "weekly", "weeks"),
        "MONTHLY": ("monatlich", "Monate", "monthly", "months"), "YEARLY": ("jährlich", "Jahre", "yearly", "years"),
    }.get(freq)
    if not units:
        return rule
    once, many = units[:2] if de else units[2:]
    text = once if n == 1 else f"{'alle' if de else 'every'} {n} {many}"
    pos = parts.get("BYSETPOS", "")
    days = []
    for day in (x for x in parts.get("BYDAY", "").split(",") if x):
        label = _DAYS.get(day[-2:], day) if de else day[-2:].capitalize()
        nth = day[:-2] or pos  # '3SU' or 'SU' with BYSETPOS=3: the third Sunday of the month
        if nth == "-1":
            label = f"{'letzter' if de else 'last'} {label}"
        elif nth.isdigit():
            label = f"{nth}. {label}"
        days.append(label)
    if days:
        text += f" ({', '.join(days)})"
    if day := parts.get("BYMONTHDAY"):
        text += f" (am {day}.)" if de else f" (on day {day})"
    return text


def _ver(v: Any) -> tuple[int, ...]:
    parts = []
    for p in str(v or "0").split("-")[0].split("."):
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(0)
    return tuple(parts + [0] * (3 - len(parts)))


def check_compat(info: dict[str, Any]) -> str:
    """Bewertet /api/v1/version.

    Rückgabe: "ok", "too_old" (nicht unterstützt), "legacy" (ohne client_api, aber
    mindestens die getestete Version – läuft, Update empfohlen) oder "newer_api"
    (neuere Schnittstellen-Generation als bekannt – läuft, aber ungetestet).
    """
    from .const import MIN_APP_VERSION, SUPPORTED_CLIENT_API

    api = info.get("client_api")
    if isinstance(api, int) or (isinstance(api, str) and api.isdigit()):
        api = int(api)
        if api < SUPPORTED_CLIENT_API:
            return "too_old"
        return "newer_api" if api > SUPPORTED_CLIENT_API else "ok"
    version = info.get("version")
    if version and _ver(version) < _ver(MIN_APP_VERSION):
        return "too_old"
    return "legacy"


def is_de(hass: Any) -> bool:
    """Home Assistant runs in German – for the few names built at runtime (not translatable)."""
    return str(getattr(getattr(hass, "config", None), "language", "") or "").lower().startswith("de")


def txt(hass: Any, de: str, en: str) -> str:
    return de if is_de(hass) else en


# Yuvomi returns these as 0/1 but some of its endpoints only take true/false
_BOOL_FIELDS = {"all_day", "countdown", "archived", "active", "enabled", "reminder_enabled"}
EVENT_FIELDS = {
    "title", "description", "location", "start_datetime", "end_datetime", "all_day", "color", "icon",
    "recurrence_rule", "assigned_to", "visibility", "countdown", "local_calendar_id",
}


def echo_body(current: dict, skip) -> dict:
    """Aktuellen Stand fürs Zurückschicken per PUT aufbereiten.

    Leere (None) Felder werden weggelassen – Yuvomi prüft z. B. ``rotation_pool``
    streng und lehnt ``null`` ab.
    """
    body = {
        k: bool(v) if k in _BOOL_FIELDS and v in (0, 1) else v
        for k, v in current.items()
        if k not in skip and v is not None
    }
    # Yuvomi returns only the first assignee in `assigned_to`; everybody is in `assigned_users`
    # (sending just the first one back would drop the others)
    body.pop("assigned_users", None)
    everyone = [u["id"] for u in current.get("assigned_users") or [] if isinstance(u, dict) and "id" in u]
    if everyone and "assigned_to" not in skip:
        body["assigned_to"] = sorted(everyone, key=lambda i: i != current.get("assigned_to"))
    return body


def echo_event(current: dict) -> dict:
    """The editable part of a calendar event, ready to be sent back."""
    return {k: v for k, v in echo_body(current, ()).items() if k in EVENT_FIELDS}


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def pantry_low(items: list[dict]) -> list[dict]:
    """Pantry items that are empty or at/below their minimum stock."""
    out = []
    for i in items:
        q = _num(i.get("quantity"))
        mn = next((_num(i.get(k)) for k in ("min_quantity", "minimum", "min_stock") if i.get(k) is not None), None)
        if q is not None and (q <= 0 or (mn is not None and q <= mn)):
            out.append(i)
    return out


def warranty_end(item: dict) -> date | None:
    """End of an inventory item's warranty: Yuvomi stores the purchase date and the months."""
    months = _num(item.get("warranty_months"))
    bought = dt_util.parse_date(str(item.get("purchase_date") or "")[:10])
    if not months or bought is None:
        return None
    y, m = divmod(bought.month - 1 + int(months), 12)
    y, m = bought.year + y, m + 1
    return date(y, m, min(bought.day, monthrange(y, m)[1]))


def renew_body(sub: dict | None, version: str | None) -> dict | None:
    """Name the due date that is paid (Yuvomi 2.104+): a second tap then books nothing twice."""
    due = str((sub or {}).get("next_payment_date") or "")[:10]
    return {"due_date": due} if due and _ver(version) >= (2, 104) else None


def medication_ended(med: dict, today: date) -> bool:
    """`end_date` is the last day a medication is taken (Yuvomi 2.102+)."""
    end = dt_util.parse_date(str(med.get("end_date") or "")[:10])
    return end is not None and end < today
