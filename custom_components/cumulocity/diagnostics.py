"""Diagnostics for Cumulocity."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_URL, CONF_USERNAME
from homeassistant.core import HomeAssistant

from . import CumulocityConfigEntry
from .const import CONF_TENANT

TO_REDACT = {CONF_PASSWORD, CONF_USERNAME, CONF_URL, CONF_TENANT}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: CumulocityConfigEntry
) -> dict[str, Any]:
    """Return diagnostics with credentials redacted."""
    forwarder = entry.runtime_data
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "options": dict(entry.options),
        "forwarded_entities": sorted(forwarder._entities),  # noqa: SLF001
        "buffered_measurements": len(forwarder._measurements),  # noqa: SLF001
        "buffered_messages": len(forwarder._messages),  # noqa: SLF001
        "last_error": forwarder.last_error,
    }
