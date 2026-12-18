"""Config and options flow for Cumulocity."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .client import CumulocityAuthError, CumulocityClient, CumulocityError
from .const import (
    CONF_ALARMS,
    CONF_CONTROL,
    CONF_CONTROL_SENSITIVE,
    CONF_DEADBAND,
    CONF_DEVICES,
    CONF_LABEL,
    CONF_MIN_INTERVAL,
    CONF_PARAMETERS,
    CONF_POLL_INTERVAL,
    CONF_TENANT,
    DEFAULT_ALARMS,
    DEFAULT_CONTROL,
    DEFAULT_CONTROL_SENSITIVE,
    DEFAULT_DEADBAND,
    DEFAULT_MIN_INTERVAL,
    DEFAULT_PARAMETERS,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
)


def _normalize_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if "://" not in url:
        url = f"https://{url}"
    return url


async def _validate(hass, data: Mapping[str, Any]) -> str | None:
    """Return an error key, or None if the credentials work."""
    if not data[CONF_URL].lower().startswith("https://"):
        return "https_required"
    client = CumulocityClient(
        async_get_clientsession(hass),
        data[CONF_URL],
        data[CONF_TENANT],
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
    )
    try:
        await client.validate()
    except CumulocityAuthError:
        return "invalid_auth"
    except CumulocityError:
        return "cannot_connect"
    return None


class CumulocityConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the config flow."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = {**user_input, CONF_URL: _normalize_url(user_input[CONF_URL])}
            error = await _validate(self.hass, user_input)
            if error is None:
                await self.async_set_unique_id(
                    f"{user_input[CONF_URL]}|{user_input[CONF_TENANT]}"
                )
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Cumulocity ({user_input[CONF_TENANT]})", data=user_input
                )
            errors["base"] = error
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_URL, default=(user_input or {}).get(CONF_URL, "")): str,
                    vol.Required(CONF_TENANT, default=(user_input or {}).get(CONF_TENANT, "")): str,
                    vol.Required(CONF_USERNAME, default=(user_input or {}).get(CONF_USERNAME, "")): str,
                    vol.Required(CONF_PASSWORD): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            data = {**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            error = await _validate(self.hass, data)
            if error is None:
                return self.async_update_reload_and_abort(entry, data=data)
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): selector.TextSelector(
                        selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
                    )
                }
            ),
            description_placeholders={"username": entry.data[CONF_USERNAME]},
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return CumulocityOptionsFlow()


class CumulocityOptionsFlow(OptionsFlow):
    """Select which devices to forward."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        opts = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_LABEL,
                        description={"suggested_value": opts.get(CONF_LABEL)},
                    ): selector.LabelSelector(),
                    vol.Optional(
                        CONF_DEVICES, default=opts.get(CONF_DEVICES, [])
                    ): selector.DeviceSelector(
                        selector.DeviceSelectorConfig(multiple=True)
                    ),
                    vol.Required(
                        CONF_MIN_INTERVAL,
                        default=opts.get(CONF_MIN_INTERVAL, DEFAULT_MIN_INTERVAL),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=0, max=3600, step=1, unit_of_measurement="s",
                            mode=selector.NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        CONF_DEADBAND, default=opts.get(CONF_DEADBAND, DEFAULT_DEADBAND)
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=0, max=1000000, step="any",
                            mode=selector.NumberSelectorMode.BOX,
                        )
                    ),
                    vol.Required(
                        CONF_ALARMS, default=opts.get(CONF_ALARMS, DEFAULT_ALARMS)
                    ): bool,
                    vol.Required(
                        CONF_CONTROL, default=opts.get(CONF_CONTROL, DEFAULT_CONTROL)
                    ): bool,
                    vol.Required(
                        CONF_PARAMETERS, default=opts.get(CONF_PARAMETERS, DEFAULT_PARAMETERS)
                    ): bool,
                    vol.Required(
                        CONF_CONTROL_SENSITIVE,
                        default=opts.get(CONF_CONTROL_SENSITIVE, DEFAULT_CONTROL_SENSITIVE),
                    ): bool,
                    vol.Required(
                        CONF_POLL_INTERVAL,
                        default=opts.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL),
                    ): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=1, max=3600, step=1, unit_of_measurement="s",
                            mode=selector.NumberSelectorMode.BOX,
                        )
                    ),
                }
            ),
        )
