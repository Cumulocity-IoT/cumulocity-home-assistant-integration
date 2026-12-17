"""Repair flow: ask what to do with Cumulocity devices that are no longer forwarded."""

from __future__ import annotations

from typing import Any

from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResult

from .client import CumulocityError
from .const import DOMAIN


class DeviceRemovedRepairFlow(RepairsFlow):
    """Offer to delete or keep a device that is no longer forwarded."""

    def __init__(self, entry_id: str, device_id: str) -> None:
        self._entry_id = entry_id
        self._device_id = device_id

    def _forwarder(self):
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        return getattr(entry, "runtime_data", None) if entry else None

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> FlowResult:
        forwarder = self._forwarder()
        if forwarder is None:
            return self.async_abort(reason="entry_not_loaded")
        name = forwarder._device_names.get(self._device_id, self._device_id)  # noqa: SLF001
        return self.async_show_menu(
            step_id="init",
            menu_options=["delete", "keep"],
            description_placeholders={"name": name},
        )

    async def async_step_delete(self, user_input: dict[str, str] | None = None) -> FlowResult:
        forwarder = self._forwarder()
        if forwarder is None:
            return self.async_abort(reason="entry_not_loaded")
        try:
            await forwarder.async_delete_device(self._device_id)
        except CumulocityError:
            return self.async_abort(reason="delete_failed")
        return self.async_create_entry(data={})

    async def async_step_keep(self, user_input: dict[str, str] | None = None) -> FlowResult:
        forwarder = self._forwarder()
        if forwarder is None:
            return self.async_abort(reason="entry_not_loaded")
        forwarder.async_keep_device(self._device_id)
        return self.async_create_entry(data={})


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None
) -> RepairsFlow:
    """Create the fix flow for a repair issue."""
    assert data is not None
    return DeviceRemovedRepairFlow(data["entry_id"], data["device_id"])
