"""Pure mapping functions from Home Assistant states to Cumulocity payloads.

This module must not import Home Assistant, so it stays easy to test.
"""

from __future__ import annotations

import math
from typing import Any, Optional

from .const import (
    ALARM_DEVICE_CLASSES,
    ALARM_TYPE_PREFIX,
    BINARY_EVENT_TYPE,
    MEASUREMENT_TYPE,
    NON_NUMERIC_DEVICE_CLASSES,
    SENSOR_EVENT_TYPE,
)

UNAVAILABLE_STATES = ("unavailable", "unknown")


def entity_slug(entity_id: str) -> str:
    """Return the object part of an entity ID, e.g. 'living_room_temp'."""
    return entity_id.split(".", 1)[1]


def parse_numeric(state: str, device_class: Optional[str]) -> Optional[float]:
    """Return the numeric value of a sensor state, or None if not numeric."""
    if device_class in NON_NUMERIC_DEVICE_CLASSES or state in UNAVAILABLE_STATES:
        return None
    try:
        value = float(state)
    except (TypeError, ValueError):
        return None
    if math.isnan(value) or math.isinf(value):
        return None
    return value


def is_alarm_entity(domain: str, device_class: Optional[str]) -> bool:
    """Return True if the entity can raise an alarm."""
    return domain == "binary_sensor" and device_class in ALARM_DEVICE_CLASSES


def state_fragment_entry(
    entity_id: str,
    state: str,
    value: Optional[float],
    unit: Optional[str],
    device_class: Optional[str],
    last_changed: str,
) -> dict[str, Any]:
    """Build the entry stored under c8y_HomeAssistantState.<slug>."""
    entry: dict[str, Any] = {
        "entity_id": entity_id,
        "state": value if value is not None else state,
        "last_changed": last_changed,
    }
    if unit:
        entry["unit"] = unit
    if device_class:
        entry["device_class"] = device_class
    return entry


def build_measurement(
    entity_id: str,
    value: float,
    unit: Optional[str],
    device_class: Optional[str],
    time: str,
) -> dict[str, Any]:
    """Build a measurement payload without the 'source' field."""
    series: dict[str, Any] = {"value": value}
    if unit:
        series["unit"] = unit
    # Fragment = entity slug, series = device class (or "state" without one).
    return {
        "type": MEASUREMENT_TYPE,
        "time": time,
        entity_slug(entity_id): {device_class or "state": series},
    }


def build_event(
    entity_id: str,
    domain: str,
    state: str,
    device_class: Optional[str],
    time: str,
    name: Optional[str] = None,
    previous_state: Optional[str] = None,
) -> dict[str, Any]:
    """Build an event payload without the 'source' field.

    The text names the entity and the state it changed to, e.g.
    'Front door changed to "on"'.
    """
    name = name or entity_id
    event: dict[str, Any] = {
        "type": BINARY_EVENT_TYPE if domain == "binary_sensor" else SENSOR_EVENT_TYPE,
        "time": time,
        "text": f'{name} changed to "{state}"',
        "c8y_HomeAssistantEntity": {
            "entity_id": entity_id,
            "friendly_name": name,
            "state": state,
        },
    }
    if previous_state is not None:
        event["c8y_HomeAssistantEntity"]["previous_state"] = previous_state
    if device_class:
        event["c8y_HomeAssistantEntity"]["device_class"] = device_class
    return event


def alarm_type(entity_id: str) -> str:
    """Return the alarm type for an entity."""
    return ALARM_TYPE_PREFIX + entity_slug(entity_id)


def build_alarm(entity_id: str, name: str, time: str) -> dict[str, Any]:
    """Build an alarm payload without the 'source' field."""
    return {
        "type": alarm_type(entity_id),
        "time": time,
        "text": f'{name} changed to "on"',
        "severity": "MAJOR",
        "status": "ACTIVE",
    }
