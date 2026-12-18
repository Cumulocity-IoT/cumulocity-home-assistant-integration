"""Forwarder tests with Home Assistant stubbed out (runs on any Python 3.9+)."""

import asyncio
import datetime
import importlib.util
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

# datetime.UTC needs Python 3.11, this file also runs on 3.9
_UTC = getattr(datetime, "UTC", datetime.timezone.utc)  # noqa: UP017
BASE = Path(__file__).parent.parent / "custom_components" / "cumulocity"

# Stub the homeassistant package so forwarder.py can be imported.
for name in [
    "homeassistant", "homeassistant.config_entries", "homeassistant.core",
    "homeassistant.helpers", "homeassistant.helpers.area_registry",
    "homeassistant.helpers.device_registry", "homeassistant.helpers.entity_registry",
    "homeassistant.helpers.instance_id", "homeassistant.helpers.event",
    "homeassistant.helpers.storage", "homeassistant.util", "homeassistant.util.dt",
    "homeassistant.exceptions", "homeassistant.components",
    "homeassistant.components.camera",
]:
    sys.modules.setdefault(name, MagicMock())
sys.modules["homeassistant.core"].callback = lambda f: f


class HomeAssistantError(Exception):
    pass


sys.modules["homeassistant.exceptions"].HomeAssistantError = HomeAssistantError
vol_stub = types.ModuleType("voluptuous")
vol_stub.Invalid = type("Invalid", (Exception,), {})
sys.modules["voluptuous"] = vol_stub

pkg = types.ModuleType("c8y_pkg2")
pkg.__path__ = [str(BASE)]
sys.modules["c8y_pkg2"] = pkg
for name in ("const", "domains", "mapper", "client", "operations", "forwarder"):
    spec = importlib.util.spec_from_file_location(f"c8y_pkg2.{name}", BASE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"c8y_pkg2.{name}"] = mod
    spec.loader.exec_module(mod)

forwarder_mod = sys.modules["c8y_pkg2.forwarder"]
client_mod = sys.modules["c8y_pkg2.client"]


class FakeClient:
    """Cumulocity stand-in where managed object 'old' has been deleted."""

    def __init__(self):
        self.alive = {"new"}
        self.created = 0
        self.measurements = []
        self.events = []
        self.updates = []

    async def exists(self, mo_id):
        return mo_id in self.alive

    async def find_by_external_id(self, t, e):
        return None

    async def create_device(self, body):
        self.created += 1
        return "new"

    async def add_external_id(self, *a):
        pass

    async def update_managed_object(self, mo_id, body):
        if mo_id not in self.alive:
            raise client_mod.CumulocityNotFoundError("gone")
        self.updates.append((mo_id, body))

    async def create_measurements(self, payload):
        if any(m["source"]["id"] not in self.alive for m in payload):
            raise client_mod.CumulocityNotFoundError("gone")
        self.measurements.extend(payload)

    async def create_event(self, event):
        if event["source"]["id"] not in self.alive:
            raise client_mod.CumulocityNotFoundError("gone")
        self.events.append(event)


def make_forwarder(client):
    fwd = forwarder_mod.Forwarder(MagicMock(), MagicMock(), client)
    fwd._instance_id = "inst"
    fwd._device_ids = {"dev1": "old"}
    fwd.entry.options = {"min_interval": 0}
    fwd.hass.config.units.temperature_unit = "°C"
    return fwd


def test_measurements_recreate_deleted_device():
    async def main():
        client = FakeClient()
        fwd = make_forwarder(client)
        fwd._measurements.append({"device_id": "dev1", "data": {"type": "t", "time": "x"}})
        await fwd._flush_measurements()
        assert client.created == 1
        assert fwd._device_ids["dev1"] == "new"
        assert len(client.measurements) == 1
        assert client.measurements[0]["source"]["id"] == "new"
        assert not fwd._measurements

    asyncio.run(main())


def test_events_and_fragments_recreate_deleted_device():
    async def main():
        client = FakeClient()
        fwd = make_forwarder(client)
        fwd._messages.append(
            {"kind": "event", "device_id": "dev1", "data": {"type": "e", "text": "x"}}
        )
        fwd._fragments["dev1"] = {"door": {"state": "on"}}
        await fwd._flush_messages()
        await fwd._flush_fragments()
        assert client.created == 1
        assert client.events[0]["source"]["id"] == "new"
        assert client.updates[0][0] == "new"
        assert not fwd._messages

    asyncio.run(main())


def test_one_missing_device_does_not_block_others():
    async def main():
        client = FakeClient()
        client.alive = {"new", "ok"}
        fwd = make_forwarder(client)
        fwd._device_ids["dev2"] = "ok"
        fwd._measurements.append({"device_id": "dev2", "data": {"type": "t", "time": "x"}})
        fwd._measurements.append({"device_id": "dev1", "data": {"type": "t", "time": "x"}})
        await fwd._flush_measurements()
        assert {m["source"]["id"] for m in client.measurements} == {"ok", "new"}
        assert not fwd._measurements

    asyncio.run(main())


def test_deselected_device_raises_issue_and_drops_pending_data():
    async def main():
        client = FakeClient()
        fwd = make_forwarder(client)
        fwd._device_ids = {"dev1": "m1", "dev2": "m2"}
        fwd._device_names = {"dev1": "Door", "dev2": "Garage"}
        fwd._selected = {"dev2"}
        fwd._measurements.append({"device_id": "dev1", "data": {}})
        fwd._measurements.append({"device_id": "dev2", "data": {}})
        fwd._messages.append({"kind": "event", "device_id": "dev1", "data": {}})
        fwd._fragments = {"dev1": {"a": 1}, "dev2": {"b": 2}}
        ir = forwarder_mod.ir
        ir.reset_mock()
        fwd._check_removed_devices()
        assert [i["device_id"] for i in fwd._measurements] == ["dev2"]
        assert not fwd._messages
        assert list(fwd._fragments) == ["dev2"]
        assert ir.async_create_issue.call_count == 1
        assert ir.async_create_issue.call_args.kwargs["translation_placeholders"] == {"name": "Door"}
        assert ir.async_delete_issue.call_count == 1  # dev2 is still selected

    asyncio.run(main())


def test_delete_and_keep():
    async def main():
        client = FakeClient()
        deleted = []

        async def delete_device(mo_id):
            deleted.append(mo_id)

        client.delete_device = delete_device
        fwd = make_forwarder(client)
        fwd._device_ids = {"dev1": "m1", "dev2": "m2"}
        fwd._device_names = {"dev1": "Door", "dev2": "Garage"}
        await fwd.async_delete_device("dev1")
        fwd.async_keep_device("dev2")
        assert deleted == ["m1"]  # keep must not delete anything
        assert fwd._device_ids == {} and fwd._device_names == {}

    asyncio.run(main())


# ------------------------------------------------------------ control entities


class FakeState:
    def __init__(self, entity_id, state, **attrs):
        from datetime import datetime

        self.entity_id = entity_id
        self.state = state
        self.attributes = attrs
        self.last_changed = self.last_updated = datetime(2026, 12, 18, 9, 0, tzinfo=_UTC)


def control_forwarder(entities, **options):
    try:
        asyncio.get_event_loop()
    except RuntimeError:  # Python 3.9 needs a loop to create asyncio.Lock
        asyncio.set_event_loop(asyncio.new_event_loop())
    fwd = make_forwarder(FakeClient())
    fwd.entry.options = {"min_interval": 0, **options}
    fwd._entities = dict(entities)
    fwd._selected = set(entities.values())
    return fwd


CLIMATE_ATTRS = {
    "friendly_name": "Hall", "supported_features": 1 | 16, "hvac_modes": ["off", "heat"],
    "preset_modes": ["eco"], "min_temp": 5, "max_temp": 30,
}


def test_climate_setpoint_change_sends_measurement_and_per_entity_fragment():
    fwd = control_forwarder({"climate.hall": "dev1", "light.k": "dev1"})
    old = FakeState("climate.hall", "heat", temperature=21, current_temperature=20, **CLIMATE_ATTRS)
    new = FakeState("climate.hall", "heat", temperature=22, current_temperature=20, **CLIMATE_ATTRS)
    fwd._process_state(old, None, initial=True)
    fwd._measurements.clear()
    fwd._messages.clear()
    fwd._process_state(new, old)
    # only the changed value is a measurement, the state did not change so no event
    assert [list(m["data"]["climate_hall"]) for m in fwd._measurements] == [["temperature"]]
    assert not fwd._messages
    frags = fwd._fragments["dev1"]
    assert frags["c8y_HomeAssistantState_climate_hall"]["attributes"]["temperature"] == 22
    assert "c8y_HomeAssistantControl_climate_hall" in frags
    assert frags["c8y_SupportedOperations"] == ["c8y_HomeAssistantServiceCall", "c8y_ParameterUpdate"]
    assert frags["com_cumulocity_model_Agent"] == {}  # Cumulocity needs an agent for operations
    # another entity of the device never ends up in this entity's fragment
    assert not any("light" in name for name in frags)


def test_attribute_event_and_initial_state_event():
    fwd = control_forwarder({"climate.hall": "dev1"})
    old = FakeState("climate.hall", "heat", preset_mode="comfort", **CLIMATE_ATTRS)
    new = FakeState("climate.hall", "heat", preset_mode="eco", **CLIMATE_ATTRS)
    fwd._process_state(old, None, initial=True)
    assert [m["data"]["text"] for m in fwd._messages] == ['Hall changed to "heat"']
    fwd._messages.clear()
    fwd._process_state(new, old)
    assert [m["data"]["text"] for m in fwd._messages] == ['Hall preset_mode changed to "eco"']


def test_transient_cover_states_only_update_the_fragment():
    fwd = control_forwarder({"cover.garage": "dev1"})
    attrs = {"friendly_name": "Garage", "supported_features": 15}
    closed = FakeState("cover.garage", "closed", current_position=0, **attrs)
    moving = FakeState("cover.garage", "opening", current_position=30, **attrs)
    fwd._process_state(closed, None, initial=True)
    fwd._messages.clear()
    fwd._process_state(moving, closed)
    assert not fwd._messages
    assert fwd._fragments["dev1"]["c8y_HomeAssistantState_cover_garage"]["state"] == "opening"
    assert fwd._measurements[-1]["data"]["cover_garage"]["current_position"]["value"] == 30


def test_lock_jam_raises_and_clears_alarm():
    fwd = control_forwarder({"lock.front": "dev1"})
    locked = FakeState("lock.front", "locked", friendly_name="Front", supported_features=0)
    jammed = FakeState("lock.front", "jammed", friendly_name="Front", supported_features=0)
    fwd._process_state(locked, None, initial=True)
    fwd._messages.clear()
    fwd._process_state(jammed, locked)
    kinds = [m["kind"] for m in fwd._messages]
    assert kinds == ["event", "alarm_raise"]
    assert fwd._messages[1]["data"]["severity"] == "MAJOR"
    fwd._messages.clear()
    fwd._process_state(locked, jammed)
    assert [m["kind"] for m in fwd._messages] == ["event", "alarm_clear"]


def test_sensitive_domains_are_not_controllable_without_opt_in():
    state = FakeState("lock.front", "locked", friendly_name="Front", supported_features=0)
    off = control_forwarder({"lock.front": "dev1"})
    off._process_state(state, None, initial=True)
    assert "c8y_HomeAssistantControl_lock_front" not in off._fragments["dev1"]
    assert off.capabilities_for_device("dev1") == {}
    on = control_forwarder({"lock.front": "dev1"}, control_sensitive=True)
    on._process_state(state, None, initial=True)
    assert on.capabilities_for_device("dev1")["lock.front"]["services"] == ["lock", "unlock"]


def test_control_disabled_publishes_nothing_controllable():
    fwd = control_forwarder({"light.k": "dev1"}, control=False)
    fwd._process_state(FakeState("light.k", "on", supported_features=0), None, initial=True)
    assert "c8y_HomeAssistantControl_light_k" not in fwd._fragments["dev1"]
    assert fwd._fragments["dev1"]["c8y_SupportedOperations"] is None


def test_unknown_domain_is_forwarded_generically():
    fwd = control_forwarder({"update.fw": "dev1"})
    fwd._process_state(FakeState("update.fw", "on", friendly_name="Firmware"), None, initial=True)
    assert fwd._messages[0]["data"]["type"] == "c8y_HomeAssistantEntityState"
    assert fwd._fragments["dev1"]["c8y_HomeAssistantState_update_fw"]["state"] == "on"
    assert not fwd.capabilities_for_device("dev1")


def test_unavailable_keeps_capabilities_and_sends_no_event():
    fwd = control_forwarder({"climate.hall": "dev1"})
    ok = FakeState("climate.hall", "heat", **CLIMATE_ATTRS)
    fwd._process_state(ok, None, initial=True)
    fwd._messages.clear()
    fwd._process_state(FakeState("climate.hall", "unavailable"), ok)
    assert not fwd._messages
    assert "climate.hall" in fwd.capabilities_for_device("dev1")


def test_flush_sends_only_changed_fragments_and_removes_legacy_once():
    async def main():
        client = FakeClient()
        fwd = control_forwarder({"switch.a": "dev1", "switch.b": "dev1"})
        fwd.client = client
        fwd._device_ids = {"dev1": "new"}
        a = FakeState("switch.a", "on", supported_features=0)
        b = FakeState("switch.b", "on", supported_features=0)
        fwd._process_state(a, None, initial=True)
        fwd._process_state(b, None, initial=True)
        await fwd._flush_fragments()
        first = client.updates[-1][1]
        assert first["c8y_HomeAssistantState"] is None  # legacy shared fragment removed
        assert "c8y_HomeAssistantState_switch_a" in first and "c8y_HomeAssistantState_switch_b" in first
        fwd._process_state(FakeState("switch.a", "off", supported_features=0), a)
        await fwd._flush_fragments()
        second = client.updates[-1][1]
        assert set(second) == {"c8y_HomeAssistantState_switch_a"}  # b untouched, legacy not repeated
        await fwd._flush_fragments()
        assert len(client.updates) == 2  # nothing pending, nothing sent

    asyncio.run(main())


def test_untracked_entity_fragments_are_removed():
    fwd = control_forwarder({"switch.a": "dev1", "switch.b": "dev1"})
    for eid in ("switch.a", "switch.b"):
        fwd._process_state(FakeState(eid, "on", supported_features=0), None, initial=True)
    fwd._fragments.clear()
    del fwd._entities["switch.b"]
    fwd._prune_fragments()
    pending = fwd._fragments["dev1"]
    assert pending["c8y_HomeAssistantState_switch_b"] is None
    assert pending["c8y_HomeAssistantControl_switch_b"] is None
    assert "c8y_HomeAssistantState_switch_a" not in pending
    assert [c["entity_id"] for c in fwd.capabilities_for_device("dev1").values()] == ["switch.a"]


def test_recreated_device_gets_all_fragments_again():
    fwd = control_forwarder({"switch.a": "dev1", "switch.b": "dev1"})
    fwd._device_ids = {"dev1": "m1"}
    for eid in ("switch.a", "switch.b"):
        fwd._process_state(FakeState(eid, "on", supported_features=0), None, initial=True)
    fwd._fragments.clear()
    fwd._forget_device("dev1")
    assert {"c8y_HomeAssistantState_switch_a", "c8y_HomeAssistantState_switch_b"} <= set(
        fwd._fragments["dev1"]
    )


# ---------------------------------------------------------------- operations

operations_mod = sys.modules["c8y_pkg2.operations"]


class OpsClient:
    def __init__(self, pending, executing=()):
        self.lists = {"PENDING": list(pending), "EXECUTING": list(executing)}
        self.updates = []
        self.events = []
        self.binaries = []
        self.deleted_events = []
        self.fail_upload = False

    async def create_event(self, event):
        self.events.append(event)
        return "ev1"

    async def upload_event_binary(self, event_id, content, content_type, filename):
        if self.fail_upload:
            raise client_mod.CumulocityError("HTTP 400")
        self.binaries.append((event_id, content, content_type, filename))

    async def delete_event(self, event_id):
        self.deleted_events.append(event_id)

    async def list_operations(self, status, fragment_type):
        return [o for o in self.lists[status] if fragment_type in o]

    async def update_operation(self, op_id, status, reason=None, extra=None):
        self.updates.append((op_id, status, reason))
        self.extra = extra


def make_handler(ops, executing=(), fail_service=None):
    from datetime import datetime

    fwd = control_forwarder({"climate.hall": "dev1", "camera.door": "dev1"})
    fwd._device_ids = {"dev1": "m1"}
    fwd._process_state(FakeState("climate.hall", "heat", **CLIMATE_ATTRS), None, initial=True)
    fwd._process_state(FakeState("camera.door", "idle", friendly_name="Front door"), None, initial=True)
    client = OpsClient(ops, executing)
    hass = MagicMock()
    hass.states.get = lambda e: FakeState(e, "idle", friendly_name="Front door")
    calls = []

    async def async_call(domain, service, data, blocking):
        calls.append((domain, service, data, blocking))
        if fail_service:
            raise HomeAssistantError(fail_service)

    hass.services.async_call = async_call
    dt = operations_mod.dt_util
    dt.utcnow.return_value = datetime(2026, 12, 18, 9, 1, tzinfo=_UTC)
    dt.parse_datetime.side_effect = lambda v: datetime.fromisoformat(v.replace("Z", "+00:00"))  # noqa: FURB162
    return operations_mod.OperationHandler(hass, client, fwd, 5), client, calls


def op(op_id, data, created="2026-12-18T09:00:30Z", device="m1"):
    return {
        "id": op_id, "deviceId": device, "creationTime": created,
        "c8y_HomeAssistantServiceCall": data,
    }


GOOD = {"entity_id": "climate.hall", "service": "set_temperature", "data": {"temperature": 22}}


def test_operation_success_lifecycle():
    async def main():
        handler, client, calls = make_handler([op("1", GOOD)])
        await handler.async_poll()
        assert client.updates == [("1", "EXECUTING", None), ("1", "SUCCESSFUL", None)]
        assert calls == [("climate", "set_temperature",
                          {"entity_id": "climate.hall", "temperature": 22}, True)]

    asyncio.run(main())


def test_operation_rejected_by_validation_never_calls_a_service():
    async def main():
        bad = dict(GOOD, data={"temperature": 99})
        handler, client, calls = make_handler([op("1", bad)])
        await handler.async_poll()
        assert [u[:2] for u in client.updates] == [("1", "EXECUTING"), ("1", "FAILED")]
        assert "outside the allowed range" in client.updates[-1][2]
        assert not calls

    asyncio.run(main())


def test_service_error_becomes_failure_reason():
    async def main():
        handler, client, _ = make_handler([op("1", GOOD)], fail_service="Boom")
        await handler.async_poll()
        assert client.updates[-1] == ("1", "FAILED", "Boom")

    asyncio.run(main())


def test_old_operations_expire_and_interrupted_ones_fail_at_startup():
    async def main():
        old = op("1", GOOD, created="2026-12-18T08:00:00Z")
        stuck = op("2", GOOD)
        handler, client, calls = make_handler([old], executing=[stuck])
        await handler.async_poll(first=True)
        assert ("2", "FAILED", "Interrupted by a restart of Home Assistant") in client.updates
        assert ("1", "FAILED", "Expired before Home Assistant could execute it") in client.updates
        assert not calls
        assert not any(u[1] == "EXECUTING" for u in client.updates)

    asyncio.run(main())


def test_operations_for_other_devices_are_ignored():
    async def main():
        handler, client, calls = make_handler([op("1", GOOD, device="someone-else")])
        await handler.async_poll()
        assert not client.updates and not calls

    asyncio.run(main())


class FakeImage:
    content = b"\xff\xd8jpegdata"
    content_type = "image/jpeg"


SNAPSHOT = {"entity_id": "camera.door", "service": "snapshot", "data": {}}


def set_camera_image(image=FakeImage, error=None):
    async def async_get_image(hass, entity_id):
        if error:
            raise HomeAssistantError(error)
        return image

    sys.modules["homeassistant.components.camera"].async_get_image = async_get_image


def test_camera_is_controllable_with_snapshot_service():
    handler, _, _ = make_handler([])
    caps = handler.forwarder.capabilities_for_device("dev1")
    assert caps["camera.door"]["services"] == ["snapshot"]


def test_snapshot_creates_event_with_binary_and_returns_event_id():
    async def main():
        set_camera_image()
        handler, client, calls = make_handler([op("1", SNAPSHOT)])
        await handler.async_poll()
        assert not calls  # no Home Assistant service call, the integration runs it itself
        event = client.events[0]
        assert event["source"] == {"id": "m1"}
        assert event["type"] == "c8y_HomeAssistantSnapshot"
        assert event["text"] == "Snapshot of Front door"
        event_id, content, content_type, filename = client.binaries[0]
        assert (event_id, content, content_type) == ("ev1", FakeImage.content, "image/jpeg")
        assert filename == "camera_door_20261218_090100.jpg"
        assert client.updates[-1] == ("1", "SUCCESSFUL", None)
        assert client.extra == {"c8y_HomeAssistantResult": {"event_id": "ev1"}}

    asyncio.run(main())


def test_snapshot_failures_fail_the_operation_and_leave_no_orphan_event():
    async def main():
        set_camera_image(error="Camera is offline")
        handler, client, _ = make_handler([op("1", SNAPSHOT)])
        await handler.async_poll()
        assert client.updates[-1] == ("1", "FAILED", "Camera is offline")
        assert not client.events

        set_camera_image()
        handler, client, _ = make_handler([op("2", SNAPSHOT)])
        client.fail_upload = True
        await handler.async_poll()
        assert client.deleted_events == ["ev1"]
        assert client.updates[-1][1] == "FAILED"
        assert "Cumulocity rejected" in client.updates[-1][2]

    asyncio.run(main())


def test_snapshot_does_not_accept_parameters():
    async def main():
        set_camera_image()
        handler, client, _ = make_handler([op("1", dict(SNAPSHOT, data={"x": 1}))])
        await handler.async_poll()
        assert client.updates[-1][1] == "FAILED" and not client.events

    asyncio.run(main())


# ------------------------------------------------------------ device parameters


class ParamClient(FakeClient):
    """Adds the Properties Library calls."""

    def __init__(self, existing=None, error=None):
        super().__init__()
        self.alive = {"m1"}
        self.definitions = dict(existing or {})
        self.saved = []
        self.deleted = []
        self.error = error

    async def list_property_definitions(self, prefix):
        return {k: v for k, v in self.definitions.items() if k.startswith(prefix)}

    async def save_property_definition(self, identifier, schema, exists):
        if self.error:
            raise self.error
        self.saved.append((identifier, exists))
        self.definitions[identifier] = schema

    async def delete_property_definition(self, identifier):
        self.deleted.append(identifier)
        self.definitions.pop(identifier, None)


def param_forwarder(client, entities=None):
    fwd = control_forwarder(entities or {"climate.hall": "dev1"})
    fwd.client = client
    fwd._device_ids = {"dev1": "m1"}
    return fwd


def test_controllable_entity_becomes_object_parameter():
    fwd = param_forwarder(ParamClient())
    fwd._process_state(FakeState("climate.hall", "heat", temperature=21, **CLIMATE_ATTRS), None, initial=True)
    assert fwd._param_current["dev1"]["ha_climate_hall"] == {"target_temperature": 21, "hvac_mode": "heat"}
    assert fwd._param_defs["ha_climate_hall"]["properties"]["hvac_mode"]["enum"] == ["off", "heat"]
    assert fwd._fragments["dev1"]["c8y_SupportedOperations"] == [
        "c8y_HomeAssistantServiceCall", "c8y_ParameterUpdate",
    ]


def test_flush_creates_definition_then_sends_changed_parameters_once():
    async def main():
        client = ParamClient()
        fwd = param_forwarder(client)
        state = FakeState("climate.hall", "heat", temperature=21, **CLIMATE_ATTRS)
        fwd._process_state(state, None, initial=True)
        await fwd.async_flush()
        assert client.saved == [("ha_climate_hall", False)]
        sent = [e for e in client.events if e["type"] == "c8y_ParameterUpdate"]
        assert len(sent) == 1
        assert sent[0]["source"] == {"id": "m1"}
        assert sent[0]["ha_climate_hall"] == {"target_temperature": 21, "hvac_mode": "heat"}
        # real time with an offset: the platform keeps the value of the newest event
        assert datetime.datetime.fromisoformat(sent[0]["time"]).tzinfo is not None
        # nothing changed: no new event and no new definition call
        await fwd.async_flush()
        assert len([e for e in client.events if e["type"] == "c8y_ParameterUpdate"]) == 1
        assert len(client.saved) == 1
        # a new setpoint is reported
        fwd._process_state(FakeState("climate.hall", "heat", temperature=22, **CLIMATE_ATTRS), state)
        await fwd.async_flush()
        sent = [e for e in client.events if e["type"] == "c8y_ParameterUpdate"]
        assert sent[-1]["ha_climate_hall"]["target_temperature"] == 22
    asyncio.run(main())


def test_existing_identical_definition_is_not_written_again():
    async def main():
        probe = param_forwarder(ParamClient())
        probe._process_state(FakeState("climate.hall", "heat", **CLIMATE_ATTRS), None, initial=True)
        schema = probe._param_defs["ha_climate_hall"]
        client = ParamClient(existing={"ha_climate_hall": schema})
        fwd = param_forwarder(client)
        fwd._process_state(FakeState("climate.hall", "heat", **CLIMATE_ATTRS), None, initial=True)
        await fwd.async_flush()
        assert client.saved == []
    asyncio.run(main())


def test_missing_permission_blocks_parameters_and_keeps_operations():
    async def main():
        client = ParamClient(error=client_mod.CumulocityPermissionError("HTTP 403"))
        fwd = param_forwarder(client)
        fwd._process_state(FakeState("climate.hall", "heat", **CLIMATE_ATTRS), None, initial=True)
        await fwd.async_flush()
        assert fwd._params_blocked
        assert not fwd._param_current["dev1"]
        assert not [e for e in client.events if e["type"] == "c8y_ParameterUpdate"]
        assert fwd._fragments["dev1"]["c8y_SupportedOperations"] == ["c8y_HomeAssistantServiceCall"]
        # later states do not bring parameters back
        fwd._process_state(FakeState("climate.hall", "heat", temperature=23, **CLIMATE_ATTRS), None)
        assert not fwd._params["dev1"]
    asyncio.run(main())


def test_parameters_can_be_switched_off_and_follow_control():
    for options in ({"parameters": False}, {"control": False}):
        fwd = param_forwarder(ParamClient())
        fwd.entry.options = {"min_interval": 0, **options}
        fwd._process_state(FakeState("climate.hall", "heat", **CLIMATE_ATTRS), None, initial=True)
        assert not fwd._param_defs
        assert "c8y_ParameterUpdate" not in (fwd._fragments["dev1"]["c8y_SupportedOperations"] or [])


def test_removed_entity_deletes_only_its_own_definition():
    async def main():
        client = ParamClient()
        fwd = param_forwarder(client)
        fwd._process_state(FakeState("climate.hall", "heat", **CLIMATE_ATTRS), None, initial=True)
        await fwd.async_flush()
        fwd._entities.clear()
        fwd._prune_fragments()
        assert fwd._fragments["dev1"]["ha_climate_hall"] is None
        await fwd.async_flush()
        assert client.deleted == ["ha_climate_hall"]
    asyncio.run(main())


def param_op(op_id, value, name="ha_climate_hall", created="2026-12-18T09:00:30Z"):
    return {
        "id": op_id, "deviceId": "m1", "creationTime": created,
        "c8y_ParameterUpdate": {}, "c8y_ParameterUpdate_" + name: {}, name: value,
    }


def make_param_handler(ops):
    handler, client, calls = make_handler(ops)
    fwd = handler.forwarder
    fwd.hass.states.get = lambda e: FakeState(e, "heat", temperature=21, **CLIMATE_ATTRS)
    handler.hass.async_create_task = lambda coro: coro.close()
    return handler, client, calls, fwd


def test_parameter_operation_runs_changed_fields_as_service_calls():
    async def main():
        handler, client, calls, _ = make_param_handler([])
        handler.forwarder._process_state(
            FakeState("climate.hall", "heat", temperature=21, **CLIMATE_ATTRS), None, initial=True
        )
        client.lists["PENDING"] = [param_op("1", {"target_temperature": 23, "hvac_mode": "heat"})]
        await handler.async_poll()
        assert client.updates == [("1", "EXECUTING", None), ("1", "SUCCESSFUL", None)]
        assert calls == [("climate", "set_temperature", {"entity_id": "climate.hall", "temperature": 23}, True)]
    asyncio.run(main())


def test_parameter_operation_failures_never_call_a_service():
    async def main():
        for value, name, reason in (
            ({"target_temperature": 99}, "ha_climate_hall", "outside the allowed range"),
            ({"fan_mode": "high"}, "ha_climate_hall", "Fields not available"),
            ({"power": True}, "ha_unknown", "not a parameter of this device"),
        ):
            handler, client, calls, _ = make_param_handler([])
            client.lists["PENDING"] = [param_op("1", value, name)]
            await handler.async_poll()
            assert calls == []
            assert client.updates[-1][1] == "FAILED" and reason in client.updates[-1][2]
        # two parameters in one operation are not supported
        handler, client, calls, _ = make_param_handler([])
        bad = param_op("2", {"target_temperature": 22})
        bad["c8y_ParameterUpdate_ha_other"] = {}
        client.lists["PENDING"] = [bad]
        await handler.async_poll()
        assert calls == [] and "exactly one parameter" in client.updates[-1][2]
    asyncio.run(main())
