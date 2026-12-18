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
