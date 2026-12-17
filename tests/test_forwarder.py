"""Forwarder tests with Home Assistant stubbed out (runs on any Python 3.9+)."""

import asyncio
import importlib.util
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

BASE = Path(__file__).parent.parent / "custom_components" / "cumulocity"

# Stub the homeassistant package so forwarder.py can be imported.
for name in [
    "homeassistant", "homeassistant.config_entries", "homeassistant.core",
    "homeassistant.helpers", "homeassistant.helpers.area_registry",
    "homeassistant.helpers.device_registry", "homeassistant.helpers.entity_registry",
    "homeassistant.helpers.instance_id", "homeassistant.helpers.event",
    "homeassistant.helpers.storage",
]:
    sys.modules.setdefault(name, MagicMock())
sys.modules["homeassistant.core"].callback = lambda f: f

pkg = types.ModuleType("c8y_pkg2")
pkg.__path__ = [str(BASE)]
sys.modules["c8y_pkg2"] = pkg
for name in ("const", "mapper", "client", "forwarder"):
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
