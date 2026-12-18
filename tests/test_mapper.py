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
for name in ("const", "domains", "mapper"):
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


def test_entity_key_keeps_sensor_slug_and_prefixes_other_domains():
    assert mapper.entity_key("sensor.living_room_temp") == "living_room_temp"
    assert mapper.entity_key("binary_sensor.door") == "door"
    assert mapper.entity_key("light.kitchen") == "light_kitchen"
    assert mapper.entity_key("switch.kitchen") == "switch_kitchen"
    assert mapper.alarm_type("lock.front") == "c8y_HomeAssistant_lock_front"


def _spec(domain):
    return sys.modules["c8y_pkg.domains"].spec_for(domain)


def test_extract_numeric_units_and_scaling():
    climate = mapper.extract_numeric(
        _spec("climate"), "heat",
        {"current_temperature": 20.8, "temperature": 21.5, "humidity": None}, "°C",
    )
    assert climate == {"current_temperature": (20.8, "°C"), "temperature": (21.5, "°C")}
    light = mapper.extract_numeric(_spec("light"), "on", {"brightness": 255}, None)
    assert light == {"brightness": (100.0, "%")}
    number = mapper.extract_numeric(_spec("number"), "4.5", {"unit_of_measurement": "m"}, None)
    assert number == {"value": (4.5, "m")}
    assert mapper.extract_numeric(_spec("climate"), "unavailable", {"temperature": 1}, "°C") == {}


def test_control_state_entry_filters_attributes():
    entry = mapper.control_state_entry(
        _spec("climate"), "climate.hall", "heat",
        {"hvac_action": "heating", "temperature": 21.5, "friendly_name": "Hall", "odd": object()},
        "c", "u",
    )
    assert entry["domain"] == "climate" and entry["state"] == "heat"
    assert entry["attributes"] == {"hvac_action": "heating", "temperature": 21.5}
    assert entry["last_updated"] == "u"


def test_control_event_text():
    state = mapper.build_control_event("climate.hall", "climate", "Hall", "heat", "t")
    assert state["text"] == 'Hall changed to "heat"'
    assert state["type"] == "c8y_HomeAssistantControlState"
    attr = mapper.build_control_event(
        "climate.hall", "climate", "Hall", "heat", "t",
        attribute="preset_mode", value="eco", previous="comfort",
    )
    assert attr["text"] == 'Hall preset_mode changed to "eco"'
    assert attr["c8y_HomeAssistantEntity"]["previous_value"] == "comfort"
    generic = mapper.build_control_event("update.x", "update", "X", "on", "t", known=False)
    assert generic["type"] == "c8y_HomeAssistantEntityState"


def test_capabilities_entry_follows_supported_features():
    attrs = {"supported_features": 1 | 16, "hvac_modes": ["off", "heat"], "min_temp": 5,
             "max_temp": 30, "preset_modes": ["eco"]}
    caps = mapper.capabilities_entry(_spec("climate"), "climate.hall", attrs, "°C")
    assert "set_temperature" in caps["services"] and "set_preset_mode" in caps["services"]
    assert "set_fan_mode" not in caps["services"] and "turn_on" not in caps["services"]
    assert caps["hvac_modes"] == ["off", "heat"] and caps["temperature_unit"] == "°C"
    assert mapper.capabilities_entry(_spec("sensor"), "update.x", {}, None) is None
    light = mapper.capabilities_entry(
        _spec("light"), "light.k", {"supported_color_modes": ["color_temp", "hs"]}, None
    )
    assert light["brightness"] and light["color_temp"] and light["color"]


def test_snapshot_event_and_filename():
    event = mapper.build_snapshot_event("camera.front_door", "Front door", "2026-12-18T09:30:00+00:00")
    assert event["type"] == "c8y_HomeAssistantSnapshot"
    assert event["text"] == "Snapshot of Front door"
    assert event["c8y_HomeAssistantEntity"]["domain"] == "camera"
    name = mapper.snapshot_filename("camera.front_door", "image/png", "2026-12-18T09:30:00+00:00")
    assert name == "camera_front_door_20261218_093000.png"
    assert mapper.snapshot_filename("camera.x", "image/unknown", "2026-12-18T09:30:00").endswith(".bin")
