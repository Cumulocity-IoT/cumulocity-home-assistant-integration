"""The Cumulocity integration: forward selected Home Assistant devices."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .client import CumulocityAuthError, CumulocityClient, CumulocityConnectionError
from .const import CONF_TENANT
from .forwarder import Forwarder

type CumulocityConfigEntry = ConfigEntry[Forwarder]


async def async_setup_entry(hass: HomeAssistant, entry: CumulocityConfigEntry) -> bool:
    """Set up Cumulocity from a config entry."""
    client = CumulocityClient(
        async_get_clientsession(hass),
        entry.data[CONF_URL],
        entry.data[CONF_TENANT],
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )
    try:
        await client.validate()
    except CumulocityAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except CumulocityConnectionError as err:
        raise ConfigEntryNotReady(str(err)) from err

    forwarder = Forwarder(hass, entry, client)
    await forwarder.async_start()
    entry.runtime_data = forwarder
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: CumulocityConfigEntry) -> bool:
    """Unload a config entry."""
    await entry.runtime_data.async_stop()
    return True


async def _async_reload(hass: HomeAssistant, entry: CumulocityConfigEntry) -> None:
    """Reload when options change."""
    await hass.config_entries.async_reload(entry.entry_id)
