"""Tests for the pure mapping functions (no Home Assistant needed)."""

import importlib.util
import sys
import types
from pathlib import Path

BASE = Path(__file__).parent.parent / "custom_components" / "cumulocity"

# Load const and mapper without importing the package __init__ (needs Home Assistant).
pkg = types.ModuleType("c8y_pkg")
pkg.__path__ = [str(BASE)]
sys.modules["c8y_pkg"] = pkg
for name in ("const", "mapper"):
    spec = importlib.util.spec_from_file_location(f"c8y_pkg.{name}", BASE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"c8y_pkg.{name}"] = mod
    spec.loader.exec_module(mod)

mapper = sys.modules["c8y_pkg.mapper"]


def test_parse_numeric():
    assert mapper.parse_numeric("21.4", "temperature") == 21.4
    assert mapper.parse_numeric("unavailable", None) is None
    assert mapper.parse_numeric("abc", None) is None
    assert mapper.parse_numeric("nan", None) is None
    assert mapper.parse_numeric("2026-01-01T00:00:00", "timestamp") is None


def test_measurement_shape():
    m = mapper.build_measurement(
        "sensor.living_room_temp", 21.4, "°C", "temperature", "2026-12-17T10:00:00+00:00"
    )
    assert m["living_room_temp"]["temperature"] == {"value": 21.4, "unit": "°C"}
    assert m["type"] == "c8y_HomeAssistantMeasurement"


def test_measurement_without_device_class():
    m = mapper.build_measurement("sensor.foo", 1.0, None, None, "t")
    assert m["foo"]["state"] == {"value": 1.0}


def test_fragment_entry_numeric_and_text():
    num = mapper.state_fragment_entry("sensor.t", "21.4", 21.4, "°C", "temperature", "t")
    assert num["state"] == 21.4 and num["unit"] == "°C"
    txt = mapper.state_fragment_entry("binary_sensor.door", "on", None, None, "door", "t")
    assert txt["state"] == "on" and "unit" not in txt


def test_event_types():
    b = mapper.build_event("binary_sensor.door", "binary_sensor", "on", "door", "t")
    s = mapper.build_event("sensor.mode", "sensor", "eco", None, "t")
    assert b["type"] == "c8y_HomeAssistantBinaryState"
    assert s["type"] == "c8y_HomeAssistantSensorState"


def test_alarm():
    assert mapper.is_alarm_entity("binary_sensor", "smoke")
    assert not mapper.is_alarm_entity("binary_sensor", "door")
    assert not mapper.is_alarm_entity("sensor", "smoke")
    a = mapper.build_alarm("binary_sensor.kitchen_smoke", "Kitchen smoke", "t")
    assert a["type"] == "c8y_HomeAssistant_kitchen_smoke"
    assert a["text"] == 'Kitchen smoke changed to "on"'
    assert a["severity"] == "MAJOR" and a["status"] == "ACTIVE"


def test_event_text_uses_friendly_name_and_state():
    e = mapper.build_event(
        "binary_sensor.front_door", "binary_sensor", "on", "door", "t",
        name="Front door", previous_state="off",
    )
    assert e["text"] == 'Front door changed to "on"'
    assert e["c8y_HomeAssistantEntity"]["previous_state"] == "off"
    fallback = mapper.build_event("sensor.mode", "sensor", "eco", None, "t")
    assert fallback["text"] == 'sensor.mode changed to "eco"'
