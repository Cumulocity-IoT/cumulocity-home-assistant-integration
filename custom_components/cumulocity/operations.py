"""Execute Cumulocity operations as Home Assistant service calls."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

import voluptuous as vol
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from . import mapper
from .client import (
    CumulocityAuthError,
    CumulocityClient,
    CumulocityConnectionError,
    CumulocityError,
    CumulocityPermissionError,
)
from .const import (
    DOMAIN,
    MAX_SNAPSHOT_BYTES,
    OPERATION_FRAGMENT,
    OPERATION_MAX_AGE,
    PARAMETER_MARKER_PREFIX,
    PARAMETER_UPDATE,
    RESULT_FRAGMENT,
    SERVICE_TIMEOUT,
)
from .domains import LOCAL_SERVICES, OperationError, validate_service_call

_LOGGER = logging.getLogger(__name__)

PERMISSION_ISSUE = "operations_permission"


class OperationHandler:
    """Polls pending operations of the forwarded devices and executes them.

    The source of operations is isolated in _fetch(), so polling can later be
    replaced by Notifications 2.0 without touching validation or the lifecycle.
    """

    def __init__(
        self, hass: HomeAssistant, client: CumulocityClient, forwarder: Any, interval: float
    ) -> None:
        self.hass = hass
        self.client = client
        self.forwarder = forwarder
        self.interval = interval
        self._lock = asyncio.Lock()
        self._unsub: CALLBACK_TYPE | None = None

    async def async_start(self) -> None:
        self._unsub = async_track_time_interval(
            self.hass, self._handle_timer, timedelta(seconds=self.interval)
        )
        self.hass.async_create_task(self.async_poll(first=True))

    def async_stop(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        ir.async_delete_issue(self.hass, DOMAIN, PERMISSION_ISSUE)

    @callback
    def _handle_timer(self, _now: Any) -> None:
        self.hass.async_create_task(self.async_poll())

    async def _fetch(self, status: str) -> list[dict[str, Any]]:
        """Return operations with a status that belong to forwarded devices."""
        mo_ids = self.forwarder.managed_object_ids()
        if not mo_ids:
            return []
        found: dict[str, dict[str, Any]] = {}
        for fragment in (OPERATION_FRAGMENT, PARAMETER_UPDATE):
            for op in await self.client.list_operations(status, fragment):
                if str(op.get("deviceId")) in mo_ids:
                    found[str(op["id"])] = op
        return sorted(found.values(), key=lambda op: op.get("creationTime") or "")

    async def async_poll(self, first: bool = False) -> None:
        """Execute pending operations. On the first poll, fail interrupted ones."""
        if self._lock.locked():
            return
        async with self._lock:
            try:
                if first:
                    for op in await self._fetch("EXECUTING"):
                        await self._finish(op, "FAILED", "Interrupted by a restart of Home Assistant")
                for op in await self._fetch("PENDING"):
                    await self._execute(op)
                ir.async_delete_issue(self.hass, DOMAIN, PERMISSION_ISSUE)
            except CumulocityPermissionError as err:
                _LOGGER.warning(
                    "Cannot read operations, the Cumulocity user needs the device control roles: %s",
                    err,
                )
                ir.async_create_issue(
                    self.hass, DOMAIN, PERMISSION_ISSUE, is_fixable=False,
                    severity=ir.IssueSeverity.WARNING, translation_key=PERMISSION_ISSUE,
                )
            except CumulocityAuthError:
                self.forwarder.entry.async_start_reauth(self.hass)
            except CumulocityConnectionError as err:
                _LOGGER.debug("Cumulocity unreachable while polling operations: %s", err)
            except CumulocityError as err:
                _LOGGER.error("Polling operations failed: %s", err)

    async def _finish(
        self,
        op: dict[str, Any],
        status: str,
        reason: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        await self.client.update_operation(str(op["id"]), status, reason, extra)

    async def _snapshot(self, op: dict[str, Any], entity_id: str) -> str:
        """Take a camera picture and attach it to a new event. Return the event ID."""
        from homeassistant.components.camera import async_get_image

        image = await async_get_image(self.hass, entity_id)
        if len(image.content) > MAX_SNAPSHOT_BYTES:
            raise OperationError("The snapshot is too large to upload")
        state = self.hass.states.get(entity_id)
        name = (state.attributes.get("friendly_name") if state else None) or entity_id
        when = dt_util.utcnow().isoformat()
        event = mapper.build_snapshot_event(entity_id, name, when)
        event_id = await self.client.create_event({"source": {"id": str(op["deviceId"])}, **event})
        if not event_id:
            raise OperationError("Cumulocity did not return an event ID")
        try:
            await self.client.upload_event_binary(
                event_id,
                image.content,
                image.content_type,
                mapper.snapshot_filename(entity_id, image.content_type, when),
            )
        except CumulocityError:
            await self.client.delete_event(event_id)  # no event without its picture
            raise
        return event_id

    def _parameter_calls(self, op: dict[str, Any], ha_device: str) -> list[tuple[str, str, dict[str, Any]]]:
        """Return the service calls of a c8y_ParameterUpdate operation."""
        names = [k[len(PARAMETER_MARKER_PREFIX):] for k in op if k.startswith(PARAMETER_MARKER_PREFIX)]
        if len(names) != 1 or names[0] not in op:
            raise OperationError("The operation must update exactly one parameter")
        return self.forwarder.parameter_service_calls(ha_device, names[0], op[names[0]])

    async def _execute(self, op: dict[str, Any]) -> None:
        op_id = op["id"]
        created = dt_util.parse_datetime(op.get("creationTime") or "")
        if created is not None and (dt_util.utcnow() - created).total_seconds() > OPERATION_MAX_AGE:
            # Running a command late can be unsafe (for example opening a garage).
            await self._finish(op, "FAILED", "Expired before Home Assistant could execute it")
            return
        await self._finish(op, "EXECUTING")
        try:
            ha_device = self.forwarder.device_for_managed_object(str(op["deviceId"]))
            if OPERATION_FRAGMENT not in op and PARAMETER_UPDATE in op:
                calls = self._parameter_calls(op, ha_device)
            else:
                capabilities = self.forwarder.capabilities_for_device(ha_device)
                calls = [validate_service_call(op.get(OPERATION_FRAGMENT), capabilities)]
            extra = None
            for domain, service, data in calls:
                _LOGGER.info("Operation %s: calling %s.%s on %s", op_id, domain, service, data["entity_id"])
                if (domain, service) in LOCAL_SERVICES:
                    event_id = await asyncio.wait_for(
                        self._snapshot(op, data["entity_id"]), SERVICE_TIMEOUT
                    )
                    extra = {RESULT_FRAGMENT: {"event_id": event_id}}
                else:
                    await asyncio.wait_for(
                        self.hass.services.async_call(domain, service, data, blocking=True),
                        SERVICE_TIMEOUT,
                    )
            if calls and PARAMETER_UPDATE in op:
                # The new state reaches the Parameters tab through normal forwarding.
                self.hass.async_create_task(self.forwarder.async_flush())
        except OperationError as err:
            await self._finish(op, "FAILED", str(err))
        except TimeoutError:
            await self._finish(op, "FAILED", f"Home Assistant did not finish within {SERVICE_TIMEOUT} s")
        except (HomeAssistantError, vol.Invalid) as err:
            await self._finish(op, "FAILED", str(err) or type(err).__name__)
        except (CumulocityAuthError, CumulocityConnectionError):
            raise  # the operation stays EXECUTING and is failed at the next start
        except CumulocityError as err:
            await self._finish(op, "FAILED", f"Cumulocity rejected the request: {err}")
        else:
            await self._finish(op, "SUCCESSFUL", extra=extra)
