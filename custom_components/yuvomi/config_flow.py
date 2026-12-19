"""Einrichtung über die Oberfläche."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.components import webhook
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_TOKEN, CONF_URL, CONF_VERIFY_SSL
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .api import (
    YuvomiApiError,
    YuvomiAuthError,
    YuvomiClient,
    YuvomiConnectionError,
    YuvomiError,
    YuvomiSSLError,
)
from .const import (
    CONF_BRING_ENTITY,
    CONF_BRING_LIST,
    CONF_EDIT_MEMBERS,
    CONF_EVENTS,
    CONF_MEMBER_TOKENS,
    CONF_MODULES,
    CONF_NEW_WEBHOOK,
    CONF_PUSH,
    CONF_SCAN_INTERVAL,
    CONF_UPDATE_CHECK,
    CONF_WEBHOOK_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
    MODULES,
    SHARE_DEFAULT,
    SHARE_OPTIONS,
    member_share,
)
from .util import check_compat


class YuvomiTooOld(YuvomiError):
    """Instanz älter als unterstützt."""


async def _validate(hass, url: str, token: str, verify_ssl: bool = True) -> dict[str, Any]:
    client = YuvomiClient(async_get_clientsession(hass, verify_ssl=verify_ssl), url, token)
    try:
        me = await client.me()
    except YuvomiApiError as err:
        if err.status != 403:
            raise
        # Token mit Scopes: /auth/me gehört zu keinem Modul und ist gesperrt.
        # Gültigkeit stattdessen über die Mitgliederliste prüfen (family:read).
        await client.get("/api/v1/family/members")
        me = {}
    try:
        info = await client.version_info()
    except YuvomiError:
        info = {}
    if check_compat(info) == "too_old":
        raise YuvomiTooOld(str(info.get("version")))
    return me


_LOGGER = logging.getLogger(__name__)


def _error_key(err: Exception) -> str:
    """Map a validation error to a form error key (and log the details)."""
    if isinstance(err, YuvomiAuthError):
        return "invalid_auth"
    if isinstance(err, YuvomiSSLError):
        _LOGGER.warning("Yuvomi: SSL/certificate error: %s", err)
        return "ssl_error"
    if isinstance(err, YuvomiConnectionError):
        _LOGGER.warning("Yuvomi: cannot connect: %s", err)
        return "cannot_connect"
    if isinstance(err, YuvomiTooOld):
        return "unsupported_version"
    if isinstance(err, YuvomiApiError):
        if err.status == 403:
            return "missing_scope"
        _LOGGER.warning("Yuvomi: unexpected answer: %s", err)
        return "unknown"
    _LOGGER.warning("Yuvomi: unexpected error: %s", err)
    return "unknown"


class YuvomiConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"error": ""}
        if user_input is not None:
            url = user_input[CONF_URL].strip().rstrip("/")
            if not url.startswith(("http://", "https://")):
                url = "http://" + url
            token = user_input[CONF_TOKEN].strip()
            await self.async_set_unique_id(url.lower())
            self._abort_if_unique_id_configured()
            try:
                me = await _validate(self.hass, url, token, user_input.get(CONF_VERIFY_SSL, True))
            except YuvomiError as err:
                errors["base"] = _error_key(err)
                placeholders["error"] = str(err)
            else:
                name = me.get("display_name") or me.get("username")
                self._title = f"Yuvomi ({name})" if name else "Yuvomi"
                self._data = {
                    CONF_URL: url,
                    CONF_TOKEN: token,
                    CONF_VERIFY_SSL: user_input.get(CONF_VERIFY_SSL, True),
                    CONF_WEBHOOK_ID: webhook.async_generate_id(),
                }
                return await self.async_step_modules()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_URL, default=(user_input or {}).get(CONF_URL, "http://")): str,
                    vol.Required(CONF_TOKEN): str,
                    vol.Optional(CONF_VERIFY_SSL, default=(user_input or {}).get(CONF_VERIFY_SSL, True)): bool,
                }
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_modules(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                title=self._title,
                data=self._data,
                options={
                    CONF_MODULES: user_input[CONF_MODULES],
                    CONF_EVENTS: user_input.get(CONF_EVENTS, True),
                    CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL,
                    # Neu eingerichtet: Kanal nicht automatisch anlegen (bräuchte ein Admin-Token ohne Scopes).
                    CONF_PUSH: False,
                },
            )
        return self.async_show_form(step_id="modules", data_schema=_modules_schema(None, True))

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"error": ""}
        entry = self._get_reauth_entry()
        if user_input is not None:
            try:
                await _validate(self.hass, entry.data[CONF_URL], user_input[CONF_TOKEN].strip(), entry.data.get(CONF_VERIFY_SSL, True))
            except YuvomiError as err:
                errors["base"] = _error_key(err)
                placeholders["error"] = str(err)
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_TOKEN: user_input[CONF_TOKEN].strip()}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_TOKEN): str}),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change URL and/or token without removing the integration."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"error": ""}
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            url = user_input[CONF_URL].strip().rstrip("/")
            if not url.startswith(("http://", "https://")):
                url = "http://" + url
            token = (user_input.get(CONF_TOKEN) or "").strip() or entry.data[CONF_TOKEN]
            await self.async_set_unique_id(url.lower())
            if url.lower() != (entry.unique_id or ""):
                self._abort_if_unique_id_configured()
            try:
                await _validate(self.hass, url, token, user_input.get(CONF_VERIFY_SSL, True))
            except YuvomiError as err:
                errors["base"] = _error_key(err)
                placeholders["error"] = str(err)
            else:
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=url.lower(),
                    data_updates={CONF_URL: url, CONF_TOKEN: token, CONF_VERIFY_SSL: user_input.get(CONF_VERIFY_SSL, True)},
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_URL, default=entry.data[CONF_URL]): str,
                    vol.Optional(CONF_TOKEN): str,
                    vol.Optional(CONF_VERIFY_SSL, default=entry.data.get(CONF_VERIFY_SSL, True)): bool,
                }
            ),
            errors=errors,
            description_placeholders=placeholders,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return YuvomiOptionsFlow()


def _modules_schema(options: Mapping[str, Any] | None, events: bool) -> vol.Schema:
    current = (options or {}).get(CONF_MODULES) or [k for k, (_, on) in MODULES.items() if on]
    return vol.Schema(
        {
            vol.Required(CONF_MODULES, default=list(current)): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=list(MODULES),
                    multiple=True,
                    mode=selector.SelectSelectorMode.LIST,
                    translation_key="modules",
                )
            ),
            vol.Optional(CONF_EVENTS, default=(options or {}).get(CONF_EVENTS, events)): bool,
        }
    )


def webhook_url(hass, webhook_id: str | None) -> str:
    """Full webhook URL for the manual notification channel – shown to the admin in the options only."""
    if not webhook_id:
        return "–"
    path = webhook.async_generate_path(webhook_id)
    for kwargs in ({"prefer_external": True}, {"allow_external": False}):
        try:
            return get_url(hass, **kwargs) + path
        except NoURLAvailableError:
            continue
    return path


class YuvomiOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            data = dict(user_input)
            if data.pop(CONF_NEW_WEBHOOK, False):
                # New secret webhook id; the old URL stops working at once.
                self.hass.config_entries.async_update_entry(
                    self.config_entry,
                    data={**self.config_entry.data, CONF_WEBHOOK_ID: webhook.async_generate_id()},
                )
            if data.pop(CONF_EDIT_MEMBERS, False):
                self._options = data
                return await self.async_step_members()
            return self.async_create_entry(data=data)
        opts = self.config_entry.options
        schema = _modules_schema(opts, True).extend(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL, default=opts.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
                ): vol.All(vol.Coerce(int), vol.Range(min=MIN_SCAN_INTERVAL, max=3600)),
                vol.Required(CONF_PUSH, default=opts.get(CONF_PUSH, True)): bool,
                vol.Required(CONF_UPDATE_CHECK, default=opts.get(CONF_UPDATE_CHECK, True)): bool,
                vol.Optional(CONF_NEW_WEBHOOK, default=False): bool,
                vol.Optional(CONF_EDIT_MEMBERS, default=False): bool,
            }
        )
        lists = []
        coord = getattr(self.config_entry, "runtime_data", None)
        if coord is not None and getattr(coord, "data", None):
            lists = [
                selector.SelectOptionDict(value=str(lst["id"]), label=str(lst.get("name") or lst["id"]))
                for lst in coord.data.shopping_lists
            ]
        bring = opts.get(CONF_BRING_ENTITY)
        schema = schema.extend(
            {
                vol.Optional(
                    CONF_BRING_ENTITY, description={"suggested_value": bring} if bring else None
                ): selector.EntitySelector(selector.EntitySelectorConfig(domain="todo")),
            }
        )
        if lists:
            schema = schema.extend(
                {
                    vol.Optional(
                        CONF_BRING_LIST, default=str(opts.get(CONF_BRING_LIST) or lists[0]["value"])
                    ): selector.SelectSelector(selector.SelectSelectorConfig(options=lists)),
                }
            )
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            description_placeholders={"webhook_url": webhook_url(self.hass, self.config_entry.data.get(CONF_WEBHOOK_ID))},
        )

    # --- Additional members -------------------------------------------------

    def _member_names(self) -> dict[int, str]:
        coord = getattr(self.config_entry, "runtime_data", None)
        return dict(coord.data.members) if coord is not None and getattr(coord, "data", None) else {}

    def _stored(self) -> list[dict[str, Any]]:
        return [dict(m) for m in self.config_entry.data.get(CONF_MEMBER_TOKENS) or []]

    def _save_members(self, members: list[dict[str, Any]]) -> ConfigFlowResult:
        self.hass.config_entries.async_update_entry(self.config_entry, data={**self.config_entry.data, CONF_MEMBER_TOKENS: members})
        return self.async_create_entry(data=getattr(self, "_options", dict(self.config_entry.options)))

    async def _check_token(self, token: str, expected: int | None) -> tuple[int | None, dict[str, str], str]:
        """Who owns `token`: (member id or None if Yuvomi does not tell, errors, error text)."""
        entry = self.config_entry
        client = YuvomiClient(
            async_get_clientsession(self.hass, verify_ssl=entry.data.get(CONF_VERIFY_SSL, True)), entry.data[CONF_URL], token
        )
        try:
            me = await client.me()
            uid = int(me["id"]) if me.get("id") is not None else None
        except YuvomiApiError as err:
            if err.status != 403:
                return None, {"base": _error_key(err)}, str(err)
            try:  # token with scopes: /auth/me is not allowed – check it works at all
                await client.get("/api/v1/reminders/pending")
            except YuvomiError as err2:
                return None, {"base": _error_key(err2)}, str(err2)
            return None, {}, ""
        except YuvomiError as err:
            return None, {"base": _error_key(err)}, str(err)
        if expected is not None and uid is not None and uid != expected:
            return uid, {"base": "member_mismatch"}, ""
        coord = getattr(entry, "runtime_data", None)
        if token == entry.data.get(CONF_TOKEN) or (uid is not None and coord is not None and uid == coord.main_user_id):
            return uid, {"base": "member_is_main"}, ""
        return uid, {}, ""

    @staticmethod
    def _share_selector() -> selector.SelectSelector:
        return selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=list(SHARE_OPTIONS), multiple=True, translation_key="member_share",
                mode=selector.SelectSelectorMode.LIST,
            )
        )

    async def async_step_members(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick a connected member to change, or add a new one."""
        stored = self._stored()
        if not stored:
            return await self.async_step_member_add()
        if user_input is not None:
            choice = user_input["member"]
            if choice == "add":
                return await self.async_step_member_add()
            self._edit_uid = int(choice)
            return await self.async_step_member_edit()
        names = self._member_names()
        options = [
            selector.SelectOptionDict(value=str(m["user_id"]), label=str(names.get(int(m["user_id"])) or m.get("name") or m["user_id"]))
            for m in stored
        ] + [selector.SelectOptionDict(value="add", label="+ Add a member")]
        return self.async_show_form(
            step_id="members",
            data_schema=vol.Schema({
                vol.Required("member", default="add"): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=options, mode=selector.SelectSelectorMode.LIST, translation_key="member_pick")
                )
            }),
        )

    async def async_step_member_add(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Connect a further member with an own API token."""
        names = self._member_names()
        errors: dict[str, str] = {}
        detail = ""
        if user_input is not None:
            chosen = int(user_input["member"]) if user_input.get("member") else None
            uid, errors, detail = await self._check_token(user_input["token"].strip(), chosen)
            if not errors:
                uid = uid if uid is not None else chosen
                if uid is None:
                    errors["member"] = "member_required"
                else:
                    members = [m for m in self._stored() if int(m["user_id"]) != uid]
                    members.append({
                        "user_id": uid,
                        "name": names.get(uid) or str(uid),
                        "token": user_input["token"].strip(),
                        "share": [x for x in SHARE_OPTIONS if x in (user_input.get("share") or [])],
                    })
                    return self._save_members(members)
        schema: dict[Any, Any] = {
            vol.Required("token"): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
        }
        if names:
            schema[vol.Optional("member")] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[selector.SelectOptionDict(value=str(k), label=str(v)) for k, v in names.items()],
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            )
        schema[vol.Optional("share", default=list(SHARE_DEFAULT))] = self._share_selector()
        return self.async_show_form(
            step_id="member_add", data_schema=vol.Schema(schema), errors=errors,
            description_placeholders={"error": detail},
        )

    async def async_step_member_edit(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """What a connected member shares, renew their token, or remove them."""
        uid = self._edit_uid
        stored = self._stored()
        current = next(m for m in stored if int(m["user_id"]) == uid)
        name = str(self._member_names().get(uid) or current.get("name") or uid)
        errors: dict[str, str] = {}
        detail = ""
        if user_input is not None:
            others = [m for m in stored if int(m["user_id"]) != uid]
            if user_input.get("remove"):
                return self._save_members(others)
            token = (user_input.get("token") or "").strip()
            if token:
                _uid, errors, detail = await self._check_token(token, uid)
            if not errors:
                updated = {**current, "share": [x for x in SHARE_OPTIONS if x in (user_input.get("share") or [])]}
                updated.pop("private", None)
                if token:
                    updated["token"] = token
                return self._save_members([*others, updated])
        return self.async_show_form(
            step_id="member_edit",
            data_schema=vol.Schema({
                vol.Optional("share", default=sorted(member_share(current))): self._share_selector(),
                vol.Optional("token"): selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)),
                vol.Optional("remove", default=False): bool,
            }),
            errors=errors,
            description_placeholders={"member": name, "error": detail},
        )
