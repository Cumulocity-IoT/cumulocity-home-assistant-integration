"""Tests for operation validation against published capabilities."""

import importlib.util
import sys
import types
from pathlib import Path

import pytest

BASE = Path(__file__).parent.parent / "custom_components" / "cumulocity"
pkg = types.ModuleType("c8y_pkg3")
pkg.__path__ = [str(BASE)]
sys.modules["c8y_pkg3"] = pkg
spec = importlib.util.spec_from_file_location("c8y_pkg3.domains", BASE / "domains.py")
domains = importlib.util.module_from_spec(spec)
sys.modules["c8y_pkg3.domains"] = domains
spec.loader.exec_module(domains)

CLIMATE = {
    "entity_id": "climate.hall",
    "domain": "climate",
    "services": ["set_temperature", "set_hvac_mode", "turn_off"],
    "hvac_modes": ["off", "heat"],
    "min_temp": 5,
    "max_temp": 30,
}
LIGHT = {
    "entity_id": "light.k", "domain": "light", "services": ["turn_on", "turn_off"],
    "brightness": True, "color_temp": False, "color": True,
    "effect_list": ["rainbow"],
}
CAPS = {"climate.hall": CLIMATE, "light.k": LIGHT}


def call(entity_id, service, data=None):
    return domains.validate_service_call(
        {"entity_id": entity_id, "service": service, "data": data or {}}, CAPS
    )


def test_valid_calls():
    assert call("climate.hall", "set_temperature", {"temperature": 21.5}) == (
        "climate", "set_temperature", {"entity_id": "climate.hall", "temperature": 21.5},
    )
    assert call("climate.hall", "set_hvac_mode", {"hvac_mode": "heat"})[2]["hvac_mode"] == "heat"
    assert call("climate.hall", "turn_off")[1] == "turn_off"
    assert call("light.k", "turn_on", {"brightness_pct": 40, "hs_color": [10, 50]})[0] == "light"


@pytest.mark.parametrize(
    "entity,service,data",
    [
        ("climate.other", "turn_off", {}),  # not controllable / not forwarded
        ("climate.hall", "set_fan_mode", {"fan_mode": "x"}),  # not offered
        ("climate.hall", "set_temperature", {"temperature": 99}),  # above max
        ("climate.hall", "set_temperature", {"temperature": 1}),  # below min
        ("climate.hall", "set_temperature", {"temperature": True}),  # bool is not a number
        ("climate.hall", "set_temperature", {}),  # needs at least one parameter
        ("climate.hall", "set_temperature", {"temperature": 20, "evil": 1}),  # unknown parameter
        ("climate.hall", "set_hvac_mode", {"hvac_mode": "cool"}),  # not in hvac_modes
        ("climate.hall", "set_hvac_mode", {}),  # missing required
        ("light.k", "turn_on", {"color_temp_kelvin": 3000}),  # no color_temp support
        ("light.k", "turn_on", {"brightness_pct": 101}),
        ("light.k", "turn_on", {"hs_color": [400, 10]}),
        ("light.k", "turn_on", {"effect": "disco"}),
    ],
)
def test_rejected_calls(entity, service, data):
    with pytest.raises(domains.OperationError):
        call(entity, service, data)


def test_payload_shape_is_checked():
    for payload in (None, {}, {"entity_id": 1, "service": "x"}, {"entity_id": "a.b", "service": "x", "data": []}):
        with pytest.raises(domains.OperationError):
            domains.validate_service_call(payload, CAPS)


def test_available_services_narrowed_by_features():
    cover = domains.spec_for("cover")
    names = [s.name for s in domains.available_services(cover, 1 | 2 | 8)]
    assert names == ["open_cover", "close_cover", "stop_cover"]
    assert domains.is_known("lock") and not domains.is_known("update")
    assert domains.spec_for("update").services == ()


def test_sensitive_domains_flagged():
    assert domains.spec_for("lock").sensitive and domains.spec_for("alarm_control_panel").sensitive
    assert not domains.spec_for("light").sensitive


# ------------------------------------------------------------ device parameters

LIGHT_PARAMS = {**LIGHT, "color_temp": True, "min_color_temp_kelvin": 2000, "max_color_temp_kelvin": 6500}


def calls(entity_id, caps, new, current):
    return domains.parameter_to_service_calls(entity_id, new, current, caps)


def test_light_parameter_fields_follow_capabilities():
    spec = domains.spec_for("light")
    assert [f.name for f in domains.parameter_fields(spec, LIGHT)] == ["power", "brightness"]
    assert [f.name for f in domains.parameter_fields(spec, LIGHT_PARAMS)] == [
        "power", "brightness", "color_temp_kelvin"
    ]
    plain = {**LIGHT, "brightness": False}
    assert [f.name for f in domains.parameter_fields(spec, plain)] == ["power"]


def test_parameter_value_reads_state_and_scales_brightness():
    spec = domains.spec_for("light")
    value = domains.parameter_value(spec, LIGHT_PARAMS, "on", {"brightness": 128, "color_temp_kelvin": 2700})
    assert value == {"power": True, "brightness": 50, "color_temp_kelvin": 2700}
    # an off light has no brightness attribute
    assert domains.parameter_value(spec, LIGHT, "off", {"brightness": None}) == {"power": False}
    # entities without parameters give none
    assert domains.parameter_value(domains.spec_for("lock"), {"services": ["lock"]}, "locked", {}) is None


def test_climate_parameter_value_and_schema():
    spec = domains.spec_for("climate")
    caps = {**CLIMATE, "services": ["set_temperature", "set_hvac_mode", "set_preset_mode"], "preset_modes": ["eco"]}
    attrs = {"temperature": 21.5, "preset_mode": "eco"}
    assert domains.parameter_value(spec, caps, "heat", attrs) == {
        "target_temperature": 21.5, "hvac_mode": "heat", "preset_mode": "eco",
    }
    schema = domains.parameter_schema(spec, caps, "Hall")
    props = schema["properties"]
    assert schema["type"] == "object" and schema["title"] == "Hall"
    assert schema["additionalProperties"] is False
    assert (props["target_temperature"]["minimum"], props["target_temperature"]["maximum"]) == (5, 30)
    assert props["hvac_mode"]["enum"] == ["off", "heat"]
    assert [p["order"] for p in props.values()] == [1, 2, 3]


def test_parameter_update_merges_light_changes_into_one_turn_on():
    current = {"power": False, "brightness": 0}
    result = calls("light.k", LIGHT, {"power": True, "brightness": 40}, current)
    assert result == [("light", "turn_on", {"entity_id": "light.k", "brightness_pct": 40})]
    assert calls("light.k", LIGHT, {"power": True, "brightness": 0}, current) == [
        ("light", "turn_on", {"entity_id": "light.k"})
    ]
    assert calls("light.k", LIGHT, {"power": True}, {"power": True, "brightness": 40}) == []


def test_parameter_update_power_off_ignores_other_fields_and_off_entity_rejects_changes():
    on = {"power": True, "brightness": 40}
    assert calls("light.k", LIGHT, {"power": False, "brightness": 10}, on) == [
        ("light", "turn_off", {"entity_id": "light.k"})
    ]
    off = {"power": False}
    with pytest.raises(domains.OperationError, match="is off"):
        calls("light.k", LIGHT, {"power": False, "brightness": 10}, off)


def test_parameter_update_is_validated_like_a_service_call():
    current = {"target_temperature": 21, "hvac_mode": "heat"}
    caps = {**CLIMATE, "services": ["set_temperature", "set_hvac_mode"]}
    result = calls("climate.hall", caps, {"target_temperature": 22, "hvac_mode": "off"}, current)
    assert [(s, d) for _, s, d in result] == [
        ("set_temperature", {"entity_id": "climate.hall", "temperature": 22}),
        ("set_hvac_mode", {"entity_id": "climate.hall", "hvac_mode": "off"}),
    ]
    with pytest.raises(domains.OperationError, match="outside the allowed range"):
        calls("climate.hall", caps, {"target_temperature": 99}, current)
    with pytest.raises(domains.OperationError, match="not one of"):
        calls("climate.hall", caps, {"hvac_mode": "cool"}, current)
    with pytest.raises(domains.OperationError, match="Fields not available"):
        calls("climate.hall", caps, {"fan_mode": "high"}, current)
    with pytest.raises(domains.OperationError, match="must be an object"):
        calls("climate.hall", caps, 22, current)
    with pytest.raises(domains.OperationError, match="power must be"):
        calls("light.k", LIGHT, {"power": "yes"}, {"power": False})
