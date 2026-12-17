"""Forward Home Assistant sensor states to Cumulocity."""

from __future__ import annotations

import asyncio
import logging
import time as time_mod
from collections import deque
from datetime import timedelta
from functools import partial
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, State, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import instance_id
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.device_registry import EVENT_DEVICE_REGISTRY_UPDATED
from homeassistant.helpers.entity_registry import EVENT_ENTITY_REGISTRY_UPDATED
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store

from . import mapper
from .client import (
    CumulocityAuthError,
    CumulocityClient,
    CumulocityConnectionError,
    CumulocityError,
    CumulocityNotFoundError,
)
from .const import (
    CONF_ALARMS,
    CONF_DEADBAND,
    CONF_DEVICES,
    CONF_LABEL,
    CONF_MIN_INTERVAL,
    DEFAULT_ALARMS,
    DEFAULT_DEADBAND,
    DEFAULT_MIN_INTERVAL,
    DEVICE_TYPE,
    DOMAIN,
    EXTERNAL_ID_TYPE,
    FLUSH_INTERVAL,
    FORWARDED_DOMAINS,
    INFO_FRAGMENT,
    MAX_BUFFER,
    MEASUREMENT_BATCH_SIZE,
    SAVE_DELAY,
    STATE_FRAGMENT,
    STORAGE_VERSION,
)

_LOGGER = logging.getLogger(__name__)


class Forwarder:
    """Watches selected devices and pushes their data to Cumulocity."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: CumulocityClient
    ) -> None:
        self.hass = hass
        self.entry = entry
        self.client = client
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._instance_id = ""
        # ha_device_id -> managed object id
        self._device_ids: dict[str, str] = {}
        self._device_names: dict[str, str] = {}
        self._selected: set[str] = set()
        # entity_id -> ha_device_id
        self._entities: dict[str, str] = {}
        self._measurements: deque[dict[str, Any]] = deque(maxlen=MAX_BUFFER)
        self._messages: deque[dict[str, Any]] = deque(maxlen=MAX_BUFFER)  # events, alarms
        self._fragments: dict[str, dict[str, Any]] = {}
        self._last_sent: dict[str, tuple[float, float]] = {}
        self._unsubs: list[CALLBACK_TYPE] = []
        self._state_unsub: CALLBACK_TYPE | None = None
        self._lock = asyncio.Lock()
        self.last_error: str | None = None

    # ------------------------------------------------------------------ options

    @property
    def _opts(self) -> dict[str, Any]:
        return self.entry.options

    @property
    def _min_interval(self) -> float:
        return float(self._opts.get(CONF_MIN_INTERVAL, DEFAULT_MIN_INTERVAL))

    @property
    def _deadband(self) -> float:
        return float(self._opts.get(CONF_DEADBAND, DEFAULT_DEADBAND))

    @property
    def _alarms(self) -> bool:
        return bool(self._opts.get(CONF_ALARMS, DEFAULT_ALARMS))

    # ---------------------------------------------------------------- lifecycle

    async def async_start(self) -> None:
        """Load persisted data, resolve entities, and start forwarding."""
        self._instance_id = await instance_id.async_get(self.hass)
        stored = await self._store.async_load() or {}
        self._device_ids = dict(stored.get("devices", {}))
        self._device_names = dict(stored.get("names", {}))
        self._measurements.extend(stored.get("measurements", []))
        self._messages.extend(stored.get("messages", []))

        self._resolve_entities()
        self._check_removed_devices()
        self._subscribe_states()
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._handle_timer, timedelta(seconds=FLUSH_INTERVAL)
            )
        )
        # Selection changes (labels, new entities, removed devices) apply live.
        self._unsubs.append(
            self.hass.bus.async_listen(EVENT_DEVICE_REGISTRY_UPDATED, self._handle_registry_update)
        )
        self._unsubs.append(
            self.hass.bus.async_listen(EVENT_ENTITY_REGISTRY_UPDATED, self._handle_registry_update)
        )

        # Initial sync of current states
        for entity_id in self._entities:
            state = self.hass.states.get(entity_id)
            if state is not None:
                self._process_state(state, None, initial=True)
        self.hass.async_create_task(self.async_flush())

    def _subscribe_states(self) -> None:
        if self._state_unsub is not None:
            self._state_unsub()
            self._state_unsub = None
        if self._entities:
            self._state_unsub = async_track_state_change_event(
                self.hass, list(self._entities), self._handle_state_change
            )

    @callback
    def _handle_registry_update(self, event: Event) -> None:
        """Re-evaluate the selection when devices, labels, or entities change."""
        before = set(self._entities)
        self._resolve_entities()
        if set(self._entities) == before:
            return
        self._check_removed_devices()
        self._subscribe_states()
        for entity_id in set(self._entities) - before:
            state = self.hass.states.get(entity_id)
            if state is not None:
                self._process_state(state, None, initial=True)
        self.hass.async_create_task(self.async_flush())

    async def async_stop(self) -> None:
        """Stop forwarding and persist the buffers."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._state_unsub is not None:
            self._state_unsub()
            self._state_unsub = None
        await self.async_flush()
        await self._store.async_save(self._snapshot())

    def _snapshot(self) -> dict[str, Any]:
        return {
            "devices": self._device_ids,
            "names": self._device_names,
            "measurements": list(self._measurements),
            "messages": list(self._messages),
        }

    @callback
    def _schedule_save(self) -> None:
        self._store.async_delay_save(self._snapshot, SAVE_DELAY)

    def _selected_device_ids(self) -> set[str]:
        """Devices picked in the options plus devices carrying the chosen label.

        Labels on entities are intentionally ignored. Selection is per device.
        """
        dev_reg = dr.async_get(self.hass)
        selected = set(self._opts.get(CONF_DEVICES, []))
        label_id = self._opts.get(CONF_LABEL)
        if label_id:
            selected.update(d.id for d in dr.async_entries_for_label(dev_reg, label_id))
        return {d for d in selected if dev_reg.async_get(d) is not None}

    def _resolve_entities(self) -> None:
        ent_reg = er.async_get(self.hass)
        self._entities.clear()
        self._selected = self._selected_device_ids()
        for device_id in self._selected:
            for ent in er.async_entries_for_device(ent_reg, device_id):
                if ent.domain in FORWARDED_DOMAINS and ent.disabled_by is None:
                    self._entities[ent.entity_id] = device_id

    # ------------------------------------------------------------ state changes

    @callback
    def _handle_state_change(self, event: Event) -> None:
        new_state: State | None = event.data.get("new_state")
        old_state: State | None = event.data.get("old_state")
        if new_state is None:
            return
        self._process_state(new_state, old_state)

    def _process_state(
        self, state: State, old_state: State | None, initial: bool = False
    ) -> None:
        entity_id = state.entity_id
        device_id = self._entities.get(entity_id)
        if device_id is None:
            return
        domain = entity_id.split(".", 1)[0]
        device_class = state.attributes.get("device_class")
        unit = state.attributes.get("unit_of_measurement")
        when = state.last_changed.isoformat()
        value = mapper.parse_numeric(state.state, device_class) if domain == "sensor" else None
        state_changed = old_state is None or old_state.state != state.state

        # Latest state is always kept current on the managed object.
        self._fragments.setdefault(device_id, {})[mapper.entity_slug(entity_id)] = (
            mapper.state_fragment_entry(
                entity_id, state.state, value, unit, device_class, when
            )
        )

        if not state_changed and not initial:
            return  # attribute-only change
        if state.state in mapper.UNAVAILABLE_STATES:
            return

        if value is not None:
            if self._throttled(entity_id, value):
                return
            self._measurements.append(
                {
                    "device_id": device_id,
                    "data": mapper.build_measurement(
                        entity_id, value, unit, device_class, when
                    ),
                }
            )
        else:
            self._messages.append(
                {
                    "kind": "event",
                    "device_id": device_id,
                    "data": mapper.build_event(
                        entity_id,
                        domain,
                        state.state,
                        device_class,
                        when,
                        name=state.attributes.get("friendly_name"),
                        previous_state=old_state.state if old_state else None,
                    ),
                }
            )
            if self._alarms and mapper.is_alarm_entity(domain, device_class):
                name = state.attributes.get("friendly_name", entity_id)
                if state.state == "on":
                    self._messages.append(
                        {
                            "kind": "alarm_raise",
                            "device_id": device_id,
                            "data": mapper.build_alarm(entity_id, name, when),
                        }
                    )
                elif state.state == "off" and not initial:
                    self._messages.append(
                        {
                            "kind": "alarm_clear",
                            "device_id": device_id,
                            "data": {"type": mapper.alarm_type(entity_id)},
                        }
                    )
        self._schedule_save()

    def _throttled(self, entity_id: str, value: float) -> bool:
        now = time_mod.monotonic()
        last = self._last_sent.get(entity_id)
        if last is not None:
            last_time, last_value = last
            if now - last_time < self._min_interval:
                return True
            if self._deadband > 0 and abs(value - last_value) < self._deadband:
                return True
        self._last_sent[entity_id] = (now, value)
        return False

    # -------------------------------------------------------------------- flush

    @callback
    def _handle_timer(self, _now: Any) -> None:
        self.hass.async_create_task(self.async_flush())

    async def async_flush(self) -> None:
        """Send everything that is pending. Failed items stay buffered."""
        if self._lock.locked():
            return
        async with self._lock:
            try:
                await self._flush_measurements()
                await self._flush_messages()
                await self._flush_fragments()
                self.last_error = None
            except CumulocityAuthError as err:
                self.last_error = str(err)
                _LOGGER.error("Cumulocity rejected the credentials, starting reauth")
                self.entry.async_start_reauth(self.hass)
            except CumulocityConnectionError as err:
                self.last_error = str(err)
                _LOGGER.warning("Cumulocity unreachable, will retry: %s", err)
            except CumulocityError as err:
                self.last_error = str(err)
                _LOGGER.error("Cumulocity request failed: %s", err)
            self._schedule_save()

    async def _flush_measurements(self) -> None:
        while self._measurements:
            batch = list(self._measurements)[:MEASUREMENT_BATCH_SIZE]
            payload = []
            for item in batch:
                mo_id = await self._ensure_device(item["device_id"])
                payload.append({"source": {"id": mo_id}, **item["data"]})
            try:
                await self.client.create_measurements(payload)
            except CumulocityNotFoundError:
                # A device in the batch was deleted in Cumulocity. Forget its
                # cached ID so the retry recreates it.
                missing = await self._forget_missing_devices({i["device_id"] for i in batch})
                if missing:
                    continue
                _LOGGER.error("Dropping %d measurements Cumulocity could not accept", len(batch))
            except (CumulocityAuthError, CumulocityConnectionError):
                raise
            except CumulocityError as err:
                _LOGGER.error("Dropping %d measurements that Cumulocity rejected: %s", len(batch), err)
            for _ in batch:
                self._measurements.popleft()

    async def _flush_messages(self) -> None:
        while self._messages:
            item = self._messages[0]
            try:
                await self._with_device(
                    item["device_id"], partial(self._send_message, item=item)
                )
            except (CumulocityAuthError, CumulocityConnectionError):
                raise
            except CumulocityError as err:
                _LOGGER.error("Dropping %s that Cumulocity rejected: %s", item["kind"], err)
            self._messages.popleft()

    async def _update_state(self, mo_id: str, entries: dict[str, Any]) -> None:
        await self.client.update_managed_object(mo_id, {STATE_FRAGMENT: entries})

    async def _send_message(self, mo_id: str, item: dict[str, Any]) -> None:
        if item["kind"] == "event":
            await self.client.create_event({"source": {"id": mo_id}, **item["data"]})
        elif item["kind"] == "alarm_raise":
            await self.client.create_alarm({"source": {"id": mo_id}, **item["data"]})
        elif item["kind"] == "alarm_clear":
            await self.client.clear_alarms(mo_id, item["data"]["type"])

    async def _flush_fragments(self) -> None:
        for device_id in list(self._fragments):
            entries = dict(self._fragments[device_id])  # snapshot, the live dict keeps changing
            if not entries:
                continue
            try:
                await self._with_device(
                    device_id,
                    partial(self._update_state, entries=entries),
                )
            except (CumulocityAuthError, CumulocityConnectionError):
                raise
            except CumulocityError as err:
                _LOGGER.error("Dropping state update for device %s: %s", device_id, err)
            # keep entries added while the request was in flight
            current = self._fragments[device_id]
            for slug, entry in entries.items():
                if current.get(slug) is entry:
                    del current[slug]

    async def _with_device(self, device_id: str, send: Any) -> Any:
        """Run send(mo_id). If the device vanished in Cumulocity, recreate it and retry once."""
        for attempt in (1, 2):
            mo_id = await self._ensure_device(device_id)
            try:
                return await send(mo_id)
            except CumulocityNotFoundError:
                if attempt == 2:
                    raise
                self._forget_device(device_id)

    def _forget_device(self, device_id: str) -> None:
        if self._device_ids.pop(device_id, None) is not None:
            _LOGGER.warning(
                "Device %s no longer exists in Cumulocity, recreating it. "
                "To stop forwarding it, remove the label or deselect the device in Home Assistant.",
                device_id,
            )
            self._schedule_save()

    async def _forget_missing_devices(self, device_ids: set[str]) -> set[str]:
        """Forget cached IDs of devices that no longer exist. Return those devices."""
        missing: set[str] = set()
        for device_id in device_ids:
            mo_id = self._device_ids.get(device_id)
            if mo_id is not None and not await self.client.exists(mo_id):
                self._forget_device(device_id)
                missing.add(device_id)
        return missing

    # ---------------------------------------------------- deselected devices

    @staticmethod
    def _issue_id(entry_id: str, device_id: str) -> str:
        return f"device_removed_{entry_id}_{device_id}"

    def _check_removed_devices(self) -> None:
        """Ask the user what to do with Cumulocity devices that are no longer selected."""
        # Nothing for deselected devices is sent any more.
        self._measurements = deque(
            (i for i in self._measurements if i["device_id"] in self._selected), maxlen=MAX_BUFFER
        )
        self._messages = deque(
            (i for i in self._messages if i["device_id"] in self._selected), maxlen=MAX_BUFFER
        )
        for device_id in list(self._fragments):
            if device_id not in self._selected:
                del self._fragments[device_id]

        for device_id in self._device_ids:
            issue_id = self._issue_id(self.entry.entry_id, device_id)
            if device_id in self._selected:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            else:
                ir.async_create_issue(
                    self.hass,
                    DOMAIN,
                    issue_id,
                    is_fixable=True,
                    severity=ir.IssueSeverity.WARNING,
                    translation_key="device_removed",
                    translation_placeholders={
                        "name": self._device_names.get(device_id, device_id)
                    },
                    data={"entry_id": self.entry.entry_id, "device_id": device_id},
                )

    def _drop_device(self, device_id: str) -> None:
        self._device_ids.pop(device_id, None)
        self._device_names.pop(device_id, None)
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id(self.entry.entry_id, device_id))
        self._schedule_save()

    async def async_delete_device(self, device_id: str) -> None:
        """Delete the device in Cumulocity. Raises CumulocityError on failure."""
        mo_id = self._device_ids.get(device_id)
        if mo_id is not None:
            await self.client.delete_device(mo_id)
        self._drop_device(device_id)

    def async_keep_device(self, device_id: str) -> None:
        """Keep the device in Cumulocity and stop tracking it.

        If it is selected again later it is matched by its external ID.
        """
        self._drop_device(device_id)

    # ------------------------------------------------------------------ devices

    def _external_id(self, device_id: str) -> str:
        return f"{self._instance_id}:{device_id}"

    def _device_body(self, device_id: str) -> dict[str, Any]:
        dev_reg = dr.async_get(self.hass)
        device = dev_reg.async_get(device_id)
        ent_reg = er.async_get(self.hass)
        area_name = None
        if device is not None and device.area_id:
            area = ar.async_get(self.hass).async_get_area(device.area_id)
            area_name = area.name if area else None
        name = (device.name_by_user or device.name) if device else device_id
        hardware: dict[str, Any] = {}
        info: dict[str, Any] = {
            "ha_device_id": device_id,
            "entities": [
                e.entity_id
                for e in er.async_entries_for_device(ent_reg, device_id)
                if e.domain in FORWARDED_DOMAINS
            ],
        }
        if device is not None:
            if device.model:
                hardware["model"] = device.model
            if device.hw_version:
                hardware["revision"] = device.hw_version
            serial = getattr(device, "serial_number", None)
            if serial:
                hardware["serialNumber"] = serial
            if device.manufacturer:
                info["manufacturer"] = device.manufacturer
            if device.sw_version:
                info["sw_version"] = device.sw_version
        if area_name:
            info["area"] = area_name
        body: dict[str, Any] = {
            "name": name,
            "type": DEVICE_TYPE,
            "c8y_IsDevice": {},
            INFO_FRAGMENT: info,
        }
        if hardware:
            body["c8y_Hardware"] = hardware
        return body

    async def _ensure_device(self, device_id: str) -> str:
        """Return the managed object ID for a HA device, creating it if needed."""
        mo_id = self._device_ids.get(device_id)
        if mo_id is not None:
            return mo_id
        ext_id = self._external_id(device_id)
        body = self._device_body(device_id)
        mo_id = await self.client.find_by_external_id(EXTERNAL_ID_TYPE, ext_id)
        if mo_id is None:
            mo_id = await self.client.create_device(body)
            await self.client.add_external_id(mo_id, EXTERNAL_ID_TYPE, ext_id)
            _LOGGER.info("Created Cumulocity device %s for %s", mo_id, body["name"])
        else:
            await self.client.update_managed_object(mo_id, body)
        self._device_ids[device_id] = mo_id
        self._device_names[device_id] = body["name"]
        self._schedule_save()
        return mo_id
