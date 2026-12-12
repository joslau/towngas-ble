"""Config flow for Towngas BLE Meter."""

from __future__ import annotations

import re
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult

from .const import (
    CONF_MSID,
    CONF_POLL_INTERVAL_HOURS,
    CONF_UNIT,
    DEFAULT_POLL_INTERVAL_HOURS,
    DEFAULT_UNIT,
    DOMAIN,
    SUPPORTED_UNITS,
)

MSID_RE = re.compile(r"MSID=(\d{10})", re.IGNORECASE)


class TowngasBLEConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Towngas BLE Meter."""

    VERSION = 1

    def __init__(self) -> None:
        self._discovered_msid: str | None = None
        self._discovered_address: str | None = None

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> FlowResult:
        """Handle Bluetooth discovery of MSID=<10-digit>."""
        name = discovery_info.name or ""
        if "clone" in name.lower():
            return self.async_abort(reason="not_supported")

        match = MSID_RE.search(name)
        if not match:
            return self.async_abort(reason="not_supported")

        msid = match.group(1)
        await self.async_set_unique_id(msid)
        self._abort_if_unique_id_configured(
            updates={"address": discovery_info.address}
        )

        self._discovered_msid = msid
        self._discovered_address = discovery_info.address
        self.context["title_placeholders"] = {"name": f"MSID={msid}"}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Confirm Bluetooth discovery and configure options."""
        assert self._discovered_msid is not None

        if user_input is not None:
            return self.async_create_entry(
                title=f"Towngas {self._discovered_msid}",
                data={
                    CONF_MSID: self._discovered_msid,
                    "address": self._discovered_address,
                    CONF_UNIT: user_input[CONF_UNIT],
                    CONF_POLL_INTERVAL_HOURS: user_input[CONF_POLL_INTERVAL_HOURS],
                },
            )

        schema = vol.Schema(
            {
                vol.Required(CONF_UNIT, default=DEFAULT_UNIT): vol.In(SUPPORTED_UNITS),
                vol.Required(
                    CONF_POLL_INTERVAL_HOURS, default=DEFAULT_POLL_INTERVAL_HOURS
                ): vol.All(vol.Coerce(int), vol.Range(min=0, max=168)),
            }
        )
        return self.async_show_form(
            step_id="bluetooth_confirm",
            data_schema=schema,
            description_placeholders={"msid": self._discovered_msid},
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle manual setup via Settings -> Add Integration."""
        errors: dict[str, str] = {}

        if user_input is not None:
            msid = user_input[CONF_MSID].strip()
            if not msid.isdigit() or len(msid) != 10:
                errors[CONF_MSID] = "invalid_msid"
            else:
                await self.async_set_unique_id(msid)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Towngas {msid}",
                    data={
                        CONF_MSID: msid,
                        CONF_UNIT: user_input[CONF_UNIT],
                        CONF_POLL_INTERVAL_HOURS: user_input[CONF_POLL_INTERVAL_HOURS],
                    },
                )

        schema = vol.Schema(
            {
                vol.Required(CONF_MSID): str,
                vol.Required(CONF_UNIT, default=DEFAULT_UNIT): vol.In(SUPPORTED_UNITS),
                vol.Required(
                    CONF_POLL_INTERVAL_HOURS, default=DEFAULT_POLL_INTERVAL_HOURS
                ): vol.All(vol.Coerce(int), vol.Range(min=0, max=168)),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> TowngasBLEOptionsFlow:
        """Return options flow."""
        return TowngasBLEOptionsFlow()


class TowngasBLEOptionsFlow(config_entries.OptionsFlow):
    """Allow changing unit and poll interval from UI."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        current_unit = self.config_entry.options.get(
            CONF_UNIT, self.config_entry.data.get(CONF_UNIT, DEFAULT_UNIT)
        )
        current_hours = self.config_entry.options.get(
            CONF_POLL_INTERVAL_HOURS,
            self.config_entry.data.get(
                CONF_POLL_INTERVAL_HOURS, DEFAULT_POLL_INTERVAL_HOURS
            ),
        )
        schema = vol.Schema(
            {
                vol.Required(CONF_UNIT, default=current_unit): vol.In(SUPPORTED_UNITS),
                vol.Required(
                    CONF_POLL_INTERVAL_HOURS, default=current_hours
                ): vol.All(vol.Coerce(int), vol.Range(min=0, max=168)),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
