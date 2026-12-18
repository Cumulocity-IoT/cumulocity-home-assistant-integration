"""Pure mapping functions from Home Assistant states to Cumulocity payloads.

This module must not import Home Assistant, so it stays easy to test.
"""

from __future__ import annotations

import math
from typing import Any

from . import domains
from .const import (
    ALARM_DEVICE_CLASSES,
    ALARM_TYPE_PREFIX,
    BINARY_EVENT_TYPE,
    CONTROL_EVENT_TYPE,
    ENTITY_EVENT_TYPE,
    MEASUREMENT_TYPE,
    NON_NUMERIC_DEVICE_CLASSES,
    PARAMETER_UPDATE,
    SENSOR_DOMAINS,
    SENSOR_EVENT_TYPE,
    SNAPSHOT_EVENT_TYPE,
)

UNAVAILABLE_STATES = ("unavailable", "unknown")


def entity_slug(entity_id: str) -> str:
    """Return the object part of an entity ID, e.g. 'living_room_temp'."""
    return entity_id.split(".", 1)[1]


def entity_key(entity_id: str) -> str:
    """Return the key of an entity in fragment names, measurements and alarm types.

    Sensors keep their plain slug (unchanged since Phase 1). Other domains are
    prefixed with the domain so light.kitchen and switch.kitchen cannot collide.
    """
    domain, slug = entity_id.split(".", 1)
    return slug if domain in SENSOR_DOMAINS else f"{domain}_{slug}"


def parse_numeric(state: str, device_class: str | None) -> float | None:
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


def is_alarm_entity(domain: str, device_class: str | None) -> bool:
    """Return True if the entity can raise an alarm."""
    return domain == "binary_sensor" and device_class in ALARM_DEVICE_CLASSES


def state_fragment_entry(
    entity_id: str,
    state: str,
    value: float | None,
    unit: str | None,
    device_class: str | None,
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
    unit: str | None,
    device_class: str | None,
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
    device_class: str | None,
    time: str,
    name: str | None = None,
    previous_state: str | None = None,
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
    return ALARM_TYPE_PREFIX + entity_key(entity_id)


def build_alarm(
    entity_id: str, name: str, time: str, state: str = "on", severity: str = "MAJOR"
) -> dict[str, Any]:
    """Build an alarm payload without the 'source' field."""
    return {
        "type": alarm_type(entity_id),
        "time": time,
        "text": f'{name} changed to "{state}"',
        "severity": severity,
        "status": "ACTIVE",
    }


# ------------------------------------------------------------ control entities


def json_safe(value: Any) -> Any:
    """Return value if it is plain JSON data (tuples become lists), else None."""
    if value is None or isinstance(value, (str, bool, int, float)):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return None
        return value
    if isinstance(value, (list, tuple)):
        items = [json_safe(v) for v in value]
        return items if all(i is not None for i in items) else None
    return None


def _to_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) or math.isinf(number) else number


def extract_numeric(
    spec: domains.DomainSpec, state: str, attributes: Any, temperature_unit: str | None
) -> dict[str, tuple[float, str | None]]:
    """Return series -> (value, unit) for the numeric values of a control entity."""
    result: dict[str, tuple[float, str | None]] = {}
    if state in UNAVAILABLE_STATES:
        return result
    if spec.state_numeric:
        value = _to_float(state)
        if value is not None:
            result["value"] = (value, attributes.get("unit_of_measurement"))
    for num in spec.numeric:
        value = _to_float(attributes.get(num.attribute))
        if value is None:
            continue
        unit = temperature_unit if num.unit == domains.TEMP else num.unit
        result[num.series] = (round(value * num.scale, 2), unit)
    return result


def build_control_measurement(
    entity_id: str, series: str, value: float, unit: str | None, time: str
) -> dict[str, Any]:
    """Build a measurement for one numeric value of a control entity."""
    data: dict[str, Any] = {"value": value}
    if unit:
        data["unit"] = unit
    return {"type": MEASUREMENT_TYPE, "time": time, entity_key(entity_id): {series: data}}


def control_state_entry(
    spec: domains.DomainSpec,
    entity_id: str,
    state: str,
    attributes: Any,
    last_changed: str,
    last_updated: str,
) -> dict[str, Any]:
    """Build the value of the state fragment of a control entity."""
    names = [n.attribute for n in spec.numeric] + list(spec.events) + list(spec.extra_state)
    tracked = {}
    for name in names:
        value = json_safe(attributes.get(name))
        if value is not None:
            tracked[name] = value
    entry: dict[str, Any] = {
        "entity_id": entity_id,
        "domain": entity_id.split(".", 1)[0],
        "state": state,
        "last_changed": last_changed,
        "last_updated": last_updated,
    }
    if spec.state_numeric:
        value = _to_float(state)
        if value is not None:
            entry["state"] = value
        unit = attributes.get("unit_of_measurement")
        if unit:
            entry["unit"] = unit
    if tracked:
        entry["attributes"] = tracked
    return entry


def build_control_event(
    entity_id: str,
    domain: str,
    name: str,
    state: str,
    time: str,
    known: bool = True,
    attribute: str | None = None,
    value: Any = None,
    previous: Any = None,
) -> dict[str, Any]:
    """Build an event for a state or attribute change of a control entity."""
    shown = value if attribute else state
    label = f"{name} {attribute}" if attribute else name
    entity: dict[str, Any] = {
        "entity_id": entity_id,
        "friendly_name": name,
        "domain": domain,
        "state": state,
    }
    if attribute:
        entity["attribute"] = attribute
        entity["value"] = json_safe(value)
    if previous is not None:
        entity["previous_state" if not attribute else "previous_value"] = json_safe(previous)
    return {
        "type": CONTROL_EVENT_TYPE if known else ENTITY_EVENT_TYPE,
        "time": time,
        "text": f'{label} changed to "{shown}"',
        "c8y_HomeAssistantEntity": entity,
    }


def capabilities_entry(
    spec: domains.DomainSpec,
    entity_id: str,
    attributes: Any,
    temperature_unit: str | None,
) -> dict[str, Any] | None:
    """Build the control fragment of an entity, or None if it offers no service."""
    features = attributes.get("supported_features") or 0
    if not isinstance(features, int):
        features = 0
    services = domains.available_services(spec, features)
    if not services:
        return None
    entry: dict[str, Any] = {
        "entity_id": entity_id,
        "domain": spec.domain,
        "services": [s.name for s in services],
    }
    for name in spec.capabilities:
        value = json_safe(attributes.get(name))
        if value is not None:
            entry[name] = value
    entry.update(domains.derived_capabilities(spec.domain, attributes))
    if any(n.unit == domains.TEMP for n in spec.numeric) and temperature_unit:
        entry["temperature_unit"] = temperature_unit
    return entry


_EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}


def snapshot_filename(entity_id: str, content_type: str, time: str) -> str:
    """Return a file name like camera_front_door_20261218_093000.jpg."""
    stamp = "".join(c for c in time[:19] if c.isdigit())
    stamp = f"{stamp[:8]}_{stamp[8:]}"
    return f"{entity_key(entity_id)}_{stamp}.{_EXTENSIONS.get(content_type, 'bin')}"


def build_snapshot_event(entity_id: str, name: str, time: str) -> dict[str, Any]:
    """Build the event the snapshot image is attached to (without 'source')."""
    return {
        "type": SNAPSHOT_EVENT_TYPE,
        "time": time,
        "text": f"Snapshot of {name}",
        "c8y_HomeAssistantEntity": {
            "entity_id": entity_id,
            "friendly_name": name,
            "domain": entity_id.split(".", 1)[0],
        },
    }


def build_parameter_event(values: dict[str, Any], time: str) -> dict[str, Any]:
    """Build the c8y_ParameterUpdate event that reports parameter values (without 'source').

    values maps parameter name to its object. The platform copies them onto the
    managed object. It keeps the value of the event with the newest time.
    """
    return {
        "type": PARAMETER_UPDATE,
        "time": time,
        "text": "Home Assistant parameters updated",
        **values,
    }
