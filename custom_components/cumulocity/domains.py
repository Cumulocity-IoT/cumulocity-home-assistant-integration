"""Per-domain knowledge: what to forward and which services Cumulocity may call.

This module must not import Home Assistant, so it stays easy to test. Forwarding
and operation validation both read the same table, so they cannot drift apart.
Feature bit values are copied from the Home Assistant entity feature enums.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

TEMP = "@temperature"  # unit placeholder: replaced by the Home Assistant temperature unit

SENSOR_DOMAINS = ("sensor", "binary_sensor")


class OperationError(Exception):
    """An operation cannot be executed. The message becomes the failure reason."""


@dataclass(frozen=True)
class Num:
    """A numeric attribute that becomes a measurement series."""

    series: str
    attribute: str
    unit: str | None = None
    scale: float = 1.0


@dataclass(frozen=True)
class Param:
    """A service parameter Cumulocity may send."""

    kind: str  # number | string | bool | hs | secret
    required: bool = False
    min: float | None = None
    max: float | None = None
    min_attr: str | None = None  # capability that holds the minimum
    max_attr: str | None = None
    options_attr: str | None = None  # capability that holds the allowed values
    options: tuple = ()
    needs: str | None = None  # capability flag that must be true


@dataclass(frozen=True)
class Service:
    name: str
    features: int = 0  # offered if any of these bits is supported, 0 = always
    params: dict = field(default_factory=dict)
    at_least_one: bool = False


@dataclass(frozen=True)
class DomainSpec:
    domain: str
    numeric: tuple = ()
    state_numeric: bool = False  # the state itself is the value (number)
    state_event: bool = True
    events: tuple = ()  # attributes that produce an event when they change
    extra_state: tuple = ()  # more attributes for the state fragment
    transient: tuple = ()  # states that only update the state fragment
    alarms: dict = field(default_factory=dict)  # state -> alarm severity
    capabilities: tuple = ()  # attributes copied into the control fragment
    services: tuple = ()
    sensitive: bool = False  # control needs the separate opt-in


def _svc(name: str, features: int = 0, at_least_one: bool = False, **params: Param) -> Service:
    return Service(name, features, dict(params), at_least_one)


def _num(required: bool = False, **kw: Any) -> Param:
    return Param("number", required=required, **kw)


def _opt(attr: str, required: bool = True) -> Param:
    return Param("string", required=required, options_attr=attr)


_ONOFF = (_svc("turn_on"), _svc("turn_off"), _svc("toggle"))
_PCT = {"min": 0, "max": 100}

_SPECS: dict[str, DomainSpec] = {}


def _add(spec: DomainSpec) -> None:
    _SPECS[spec.domain] = spec


_add(DomainSpec(
    "climate",
    numeric=(
        Num("current_temperature", "current_temperature", TEMP),
        Num("temperature", "temperature", TEMP),
        Num("target_temp_low", "target_temp_low", TEMP),
        Num("target_temp_high", "target_temp_high", TEMP),
        Num("current_humidity", "current_humidity", "%"),
        Num("humidity", "humidity", "%"),
    ),
    events=("hvac_action", "preset_mode", "fan_mode", "swing_mode"),
    capabilities=(
        "hvac_modes", "min_temp", "max_temp", "target_temp_step", "preset_modes",
        "fan_modes", "swing_modes", "min_humidity", "max_humidity",
    ),
    services=(
        _svc(
            "set_temperature", 3, at_least_one=True,
            temperature=_num(min_attr="min_temp", max_attr="max_temp"),
            target_temp_low=_num(min_attr="min_temp", max_attr="max_temp"),
            target_temp_high=_num(min_attr="min_temp", max_attr="max_temp"),
            hvac_mode=_opt("hvac_modes", required=False),
        ),
        _svc("set_hvac_mode", hvac_mode=_opt("hvac_modes")),
        _svc("set_preset_mode", 16, preset_mode=_opt("preset_modes")),
        _svc("set_fan_mode", 8, fan_mode=_opt("fan_modes")),
        _svc("set_swing_mode", 32, swing_mode=_opt("swing_modes")),
        _svc("set_humidity", 4, humidity=_num(True, min_attr="min_humidity", max_attr="max_humidity")),
        _svc("turn_on", 256),
        _svc("turn_off", 128),
    ),
))
_add(DomainSpec(
    "water_heater",
    numeric=(Num("current_temperature", "current_temperature", TEMP), Num("temperature", "temperature", TEMP)),
    events=("away_mode",),
    capabilities=("operation_list", "min_temp", "max_temp"),
    services=(
        _svc(
            "set_temperature", 1, at_least_one=True,
            temperature=_num(min_attr="min_temp", max_attr="max_temp"),
            operation_mode=_opt("operation_list", required=False),
        ),
        _svc("set_operation_mode", 2, operation_mode=_opt("operation_list")),
        _svc("set_away_mode", 4, away_mode=Param("bool", required=True)),
        _svc("turn_on", 8),
        _svc("turn_off", 8),
    ),
))
_add(DomainSpec(
    "cover",
    numeric=(Num("current_position", "current_position", "%"), Num("current_tilt_position", "current_tilt_position", "%")),
    transient=("opening", "closing"),
    capabilities=("device_class",),
    services=(
        _svc("open_cover", 1), _svc("close_cover", 2), _svc("stop_cover", 8),
        _svc("set_cover_position", 4, position=_num(True, **_PCT)),
        _svc("open_cover_tilt", 16), _svc("close_cover_tilt", 32), _svc("stop_cover_tilt", 64),
        _svc("set_cover_tilt_position", 128, tilt_position=_num(True, **_PCT)),
    ),
))
_add(DomainSpec(
    "valve",
    numeric=(Num("current_position", "current_position", "%"),),
    transient=("opening", "closing"),
    services=(
        _svc("open_valve", 1), _svc("close_valve", 2), _svc("stop_valve", 8),
        _svc("set_valve_position", 4, position=_num(True, **_PCT)),
    ),
))
_add(DomainSpec(
    "light",
    numeric=(Num("brightness", "brightness", "%", 100 / 255), Num("color_temp_kelvin", "color_temp_kelvin", "K")),
    events=("effect",),
    extra_state=("color_mode", "hs_color", "rgb_color"),
    capabilities=("supported_color_modes", "min_color_temp_kelvin", "max_color_temp_kelvin", "effect_list"),
    services=(
        _svc(
            "turn_on",
            brightness_pct=_num(needs="brightness", **_PCT),
            color_temp_kelvin=_num(needs="color_temp", min_attr="min_color_temp_kelvin", max_attr="max_color_temp_kelvin"),
            hs_color=Param("hs", needs="color"),
            effect=_opt("effect_list", required=False),
        ),
        _svc("turn_off"),
        _svc("toggle"),
    ),
))
for _d in ("switch", "input_boolean"):
    _add(DomainSpec(_d, services=_ONOFF))
_add(DomainSpec(
    "fan",
    numeric=(Num("percentage", "percentage", "%"),),
    events=("preset_mode", "direction", "oscillating"),
    capabilities=("preset_modes", "percentage_step"),
    services=(
        *_ONOFF,
        _svc("set_percentage", 1, percentage=_num(True, **_PCT)),
        _svc("set_preset_mode", 8, preset_mode=_opt("preset_modes")),
        _svc("set_direction", 4, direction=Param("string", required=True, options=("forward", "reverse"))),
        _svc("oscillate", 2, oscillating=Param("bool", required=True)),
    ),
))
_add(DomainSpec(
    "humidifier",
    numeric=(Num("current_humidity", "current_humidity", "%"), Num("humidity", "humidity", "%")),
    events=("mode", "action"),
    capabilities=("available_modes", "min_humidity", "max_humidity"),
    services=(
        _svc("turn_on"), _svc("turn_off"),
        _svc("set_humidity", humidity=_num(True, min_attr="min_humidity", max_attr="max_humidity")),
        _svc("set_mode", 1, mode=_opt("available_modes")),
    ),
))
_add(DomainSpec(
    "lock",
    transient=("locking", "unlocking", "opening"),
    alarms={"jammed": "MAJOR"},
    sensitive=True,
    services=(
        _svc("lock", code=Param("secret")),
        _svc("unlock", code=Param("secret")),
        _svc("open", 1, code=Param("secret")),
    ),
))
for _d in ("number", "input_number"):
    _add(DomainSpec(
        _d, state_numeric=True, state_event=False,
        capabilities=("min", "max", "step", "mode"),
        services=(_svc("set_value", value=_num(True, min_attr="min", max_attr="max")),),
    ))
for _d in ("select", "input_select"):
    _add(DomainSpec(
        _d, capabilities=("options",),
        services=(_svc("select_option", option=_opt("options")),),
    ))
for _d in ("button", "input_button"):
    _add(DomainSpec(_d, services=(_svc("press"),)))
_add(DomainSpec(
    "media_player",
    numeric=(Num("volume_level", "volume_level", "%", 100.0),),
    events=("source", "media_title"),
    capabilities=("source_list",),
    services=(
        _svc("turn_on", 128), _svc("turn_off", 256),
        _svc("media_play", 16384), _svc("media_pause", 1), _svc("media_stop", 4096),
        _svc("media_next_track", 32), _svc("media_previous_track", 16),
        _svc("volume_set", 4, volume_level=_num(True, min=0, max=1)),
        _svc("volume_mute", 8, is_volume_muted=Param("bool", required=True)),
        _svc("select_source", 2048, source=_opt("source_list")),
    ),
))
_add(DomainSpec(
    "vacuum",
    numeric=(Num("battery_level", "battery_level", "%"),),
    alarms={"error": "MAJOR"},
    services=(
        _svc("start", 8192), _svc("pause", 4), _svc("stop", 8),
        _svc("return_to_base", 16), _svc("locate", 512),
    ),
))
_add(DomainSpec(
    "alarm_control_panel",
    transient=("arming", "pending", "disarming"),
    alarms={"triggered": "CRITICAL"},
    sensitive=True,
    services=(
        _svc("alarm_arm_home", 1, code=Param("secret")),
        _svc("alarm_arm_away", 2, code=Param("secret")),
        _svc("alarm_arm_night", 4, code=Param("secret")),
        _svc("alarm_disarm", code=Param("secret")),
    ),
))
_add(DomainSpec("siren", services=(_svc("turn_on", 1), _svc("turn_off", 2))))
_add(DomainSpec(
    "camera",
    capabilities=("frontend_stream_type", "brand", "model_name"),
    services=(_svc("snapshot"),),
))
for _d in ("scene", "script"):
    _add(DomainSpec(_d, services=(_svc("turn_on"),)))

# Services the integration executes itself instead of calling a Home Assistant service.
LOCAL_SERVICES = frozenset({("camera", "snapshot")})

GENERIC = DomainSpec("generic")
COLOR_MODES = ("hs", "xy", "rgb", "rgbw", "rgbww")


def spec_for(domain: str) -> DomainSpec:
    """Return the spec of a domain. Unknown domains get the generic spec (state only)."""
    return _SPECS.get(domain, GENERIC)


def is_known(domain: str) -> bool:
    return domain in _SPECS


def available_services(spec: DomainSpec, features: int) -> list[Service]:
    """Services an entity offers, narrowed by its supported_features."""
    return [s for s in spec.services if not s.features or features & s.features]


def derived_capabilities(domain: str, attrs: dict[str, Any]) -> dict[str, Any]:
    """Capability flags that depend on several attributes."""
    if domain != "light":
        return {}
    modes = list(attrs.get("supported_color_modes") or [])
    return {
        "brightness": any(m != "onoff" for m in modes),
        "color_temp": "color_temp" in modes,
        "color": any(m in COLOR_MODES for m in modes),
    }


def _bounds(param: Param, caps: dict[str, Any]) -> tuple[float | None, float | None]:
    """Return the effective (minimum, maximum) of a numeric parameter."""
    lows = [v for v in (param.min, caps.get(param.min_attr) if param.min_attr else None) if v is not None]
    highs = [v for v in (param.max, caps.get(param.max_attr) if param.max_attr else None) if v is not None]
    return (max(lows) if lows else None, min(highs) if highs else None)


def _number(name: str, value: Any, param: Param, caps: dict[str, Any]) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or math.isnan(value):
        raise OperationError(f"{name} must be a number")
    low, high = _bounds(param, caps)
    if low is not None and value < low or high is not None and value > high:
        raise OperationError(
            f"{name} {value} is outside the allowed range "
            f"{low if low is not None else '-'} to {high if high is not None else '-'}"
        )
    return value


def _check_param(name: str, value: Any, param: Param, caps: dict[str, Any]) -> Any:
    if param.needs and not caps.get(param.needs):
        raise OperationError(f"{name} is not supported by this entity")
    if param.kind == "number":
        return _number(name, value, param, caps)
    if param.kind == "bool":
        if not isinstance(value, bool):
            raise OperationError(f"{name} must be true or false")
        return value
    if param.kind == "hs":
        if (
            not isinstance(value, (list, tuple)) or len(value) != 2
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in value)
            or not 0 <= value[0] <= 360 or not 0 <= value[1] <= 100
        ):
            raise OperationError("hs_color must be [hue 0-360, saturation 0-100]")
        return list(value)
    if not isinstance(value, str):
        raise OperationError(f"{name} must be text")
    if param.kind == "secret":
        return value
    options = list(param.options) or list(caps.get(param.options_attr) or [])
    if (param.options or param.options_attr) and value not in options:
        raise OperationError(f"{name} '{value}' is not one of {options}")
    return value


def validate_service_call(
    payload: Any, capabilities: dict[str, dict[str, Any]]
) -> tuple[str, str, dict[str, Any]]:
    """Check an operation against the published capabilities.

    capabilities maps entity ID to its control fragment. Returns
    (domain, service, service data including entity_id) or raises OperationError.
    """
    if not isinstance(payload, dict):
        raise OperationError("Operation has no service call")
    entity_id = payload.get("entity_id")
    service = payload.get("service")
    data = payload.get("data") or {}
    if not isinstance(entity_id, str) or not isinstance(service, str) or not isinstance(data, dict):
        raise OperationError("entity_id, service and data must be text, text and an object")
    caps = capabilities.get(entity_id)
    if caps is None:
        raise OperationError(f"{entity_id} cannot be controlled from Cumulocity")
    if service not in caps.get("services", []):
        raise OperationError(f"{service} is not available for {entity_id}")
    domain = entity_id.split(".", 1)[0]
    spec = spec_for(domain)
    svc = next((s for s in spec.services if s.name == service), None)
    if svc is None:
        raise OperationError(f"{service} is not available for {entity_id}")
    unknown = sorted(set(data) - set(svc.params))
    if unknown:
        raise OperationError(f"Parameters not allowed for {service}: {', '.join(unknown)}")
    missing = [n for n, p in svc.params.items() if p.required and n not in data]
    if missing:
        raise OperationError(f"Missing parameters for {service}: {', '.join(missing)}")
    if svc.at_least_one and not data:
        raise OperationError(f"{service} needs at least one parameter")
    checked = {n: _check_param(n, v, svc.params[n], caps) for n, v in data.items()}
    return domain, service, {"entity_id": entity_id, **checked}


# ------------------------------------------------------------ device parameters
#
# A controllable entity is exposed as one object parameter on the Parameters tab,
# for example {"power": true, "brightness": 30}. Every field maps to a service
# parameter in the table above, so ranges and options are validated in one place.

POWER = "@power"  # source: the entity is on (not off)
STATE = "@state"  # source: the main state as text
NUMBER_STATE = "@number"  # source: the main state as number
JSON_SCHEMA = "http://json-schema.org/draft-07/schema#"


@dataclass(frozen=True)
class ParamField:
    """One field of the parameter object of an entity."""

    name: str
    service: str  # service that applies a change (turn_on / turn_off for power)
    arg: str | None  # key in the service data, None for power
    source: str  # attribute name, or POWER / STATE / NUMBER_STATE
    kind: str = "number"  # bool | number | int | string
    scale: float = 1.0  # attribute value * scale = parameter value


def _f(name: str, service: str, arg: str, source: str, kind: str = "number", scale: float = 1.0) -> ParamField:
    return ParamField(name, service, arg, source, kind, scale)


_POWER = ParamField("power", "turn_on", None, POWER, "bool")

_PARAMS: dict[str, tuple[ParamField, ...]] = {
    "switch": (_POWER,),
    "input_boolean": (_POWER,),
    "siren": (_POWER,),
    "light": (
        _POWER,
        _f("brightness", "turn_on", "brightness_pct", "brightness", "int", 100 / 255),
        _f("color_temp_kelvin", "turn_on", "color_temp_kelvin", "color_temp_kelvin", "int"),
    ),
    "climate": (
        _f("target_temperature", "set_temperature", "temperature", "temperature"),
        _f("hvac_mode", "set_hvac_mode", "hvac_mode", STATE, "string"),
        _f("preset_mode", "set_preset_mode", "preset_mode", "preset_mode", "string"),
        _f("fan_mode", "set_fan_mode", "fan_mode", "fan_mode", "string"),
    ),
    "water_heater": (
        _f("target_temperature", "set_temperature", "temperature", "temperature"),
        _f("operation_mode", "set_operation_mode", "operation_mode", STATE, "string"),
    ),
    "cover": (_f("position", "set_cover_position", "position", "current_position", "int"),),
    "valve": (_f("position", "set_valve_position", "position", "current_position", "int"),),
    "fan": (
        _POWER,
        _f("percentage", "set_percentage", "percentage", "percentage", "int"),
        _f("preset_mode", "set_preset_mode", "preset_mode", "preset_mode", "string"),
    ),
    "humidifier": (
        _POWER,
        _f("humidity", "set_humidity", "humidity", "humidity"),
        _f("mode", "set_mode", "mode", "mode", "string"),
    ),
    "number": (_f("value", "set_value", "value", NUMBER_STATE),),
    "input_number": (_f("value", "set_value", "value", NUMBER_STATE),),
    "select": (_f("option", "select_option", "option", STATE, "string"),),
    "input_select": (_f("option", "select_option", "option", STATE, "string"),),
    "media_player": (
        _POWER,
        _f("volume_level", "volume_set", "volume_level", "volume_level"),
        _f("source", "select_source", "source", "source", "string"),
    ),
}


def parameter_fields(spec: DomainSpec, caps: dict[str, Any]) -> list[ParamField]:
    """Fields an entity offers as parameter, from its published capabilities."""
    services = set(caps.get("services", []))
    result = []
    for f in _PARAMS.get(spec.domain, ()):
        if f.source == POWER:
            if not {"turn_on", "turn_off"} <= services:
                continue
        elif f.service not in services:
            continue
        else:
            svc = next((s for s in spec.services if s.name == f.service), None)
            param = svc.params.get(f.arg) if svc and f.arg else None
            if param is not None and param.needs and not caps.get(param.needs):
                continue
        result.append(f)
    return result


def _field_value(f: ParamField, state: str, attrs: Any) -> Any:
    if f.source == POWER:
        return state not in ("off", "unavailable", "unknown")
    if f.source == STATE:
        return None if state in ("unavailable", "unknown") else state
    raw = state if f.source == NUMBER_STATE else attrs.get(f.source)
    if f.kind == "string":
        return raw if isinstance(raw, str) and raw else None
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    number *= f.scale
    return round(number) if f.kind == "int" else round(number, 2)


def parameter_value(spec: DomainSpec, caps: dict[str, Any], state: str, attrs: Any) -> dict[str, Any] | None:
    """Return the parameter object of an entity, or None if it has no parameter."""
    fields = parameter_fields(spec, caps)
    if not fields:
        return None
    value = {}
    for f in fields:
        v = _field_value(f, state, attrs)
        if v is not None:
            value[f.name] = v
    return value or None


def parameter_schema(spec: DomainSpec, caps: dict[str, Any], title: str) -> dict[str, Any] | None:
    """Build the Properties Library schema of an entity's parameter, or None."""
    fields = parameter_fields(spec, caps)
    if not fields:
        return None
    properties: dict[str, Any] = {}
    for order, f in enumerate(fields, 1):
        prop: dict[str, Any] = {"title": f.name.replace("_", " ").capitalize(), "order": order}
        svc = next((s for s in spec.services if s.name == f.service), None)
        param = svc.params.get(f.arg) if svc and f.arg else None
        if f.kind == "bool":
            prop["type"] = "boolean"
        elif f.kind == "string":
            prop["type"] = "string"
            options = list(param.options) or list(caps.get(param.options_attr) or []) if param else []
            if options:
                prop["enum"] = options
        else:
            prop["type"] = "integer" if f.kind == "int" else "number"
            if param is not None:
                low, high = _bounds(param, caps)
                if low is not None:
                    prop["minimum"] = low
                if high is not None:
                    prop["maximum"] = high
        properties[f.name] = prop
    return {
        "$schema": JSON_SCHEMA,
        "type": "object",
        "title": title,
        "additionalProperties": False,  # the platform adds it, so we send it
        "properties": properties,
    }


def parameter_to_service_calls(
    entity_id: str, new: Any, current: dict[str, Any], caps: dict[str, Any]
) -> list[tuple[str, str, dict[str, Any]]]:
    """Turn a parameter update into validated service calls.

    new is the whole object sent by Cumulocity, current the object built from the
    live state. Only fields that differ cause a call. Returns (domain, service,
    data) tuples or raises OperationError.
    """
    if not isinstance(new, dict):
        raise OperationError("The parameter value must be an object")
    domain = entity_id.split(".", 1)[0]
    fields = {f.name: f for f in parameter_fields(spec_for(domain), caps)}
    unknown = sorted(set(new) - set(fields))
    if unknown:
        raise OperationError(f"Fields not available for {entity_id}: {', '.join(unknown)}")
    changed = {n: v for n, v in new.items() if n not in current or current[n] != v}
    if not changed:
        return []
    power_on: bool | None = None
    if "power" in fields:
        if "power" in changed and not isinstance(changed["power"], bool):
            raise OperationError("power must be true or false")
        power_on = new.get("power", current.get("power"))
    others = {n: v for n, v in changed.items() if n != "power"}
    plan: list[tuple[str, dict[str, Any]]] = []
    if changed.get("power") is False:
        plan.append(("turn_off", {}))  # nothing else applies to an entity that is off
    else:
        if power_on is False and others:
            raise OperationError(
                f"{entity_id} is off. Switch it on to change {', '.join(sorted(others))}"
            )
        by_service: dict[str, dict[str, Any]] = {}
        for name, value in others.items():
            by_service.setdefault(fields[name].service, {})[fields[name].arg] = value
        if changed.get("power") is True and "turn_on" not in by_service:
            plan.append(("turn_on", {}))
        plan.extend(by_service.items())
    return [
        validate_service_call({"entity_id": entity_id, "service": s, "data": d}, {entity_id: caps})
        for s, d in plan
    ]
