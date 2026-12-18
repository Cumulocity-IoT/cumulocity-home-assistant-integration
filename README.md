# Cumulocity Home Assistant Integration

A marketplace provided integration to connect any of your HA devices to Cumulocity.

## Architecture

![Architecture: devices and protocols connect to Home Assistant, which connects to Cumulocity over HTTPS](docs/images/architecture.svg)

The integration is a cloud-to-cloud link. Home Assistant handles the local protocols (Zigbee, Z-Wave, Matter, Thread, Bluetooth, MQTT and more), and the integration connects it to your Cumulocity tenant over outbound HTTPS. This works beyond protocols. Complex devices such as heat pumps, solar inverters, home batteries and EV chargers are covered through their native Home Assistant integrations. Any device Home Assistant can connect becomes a Cumulocity device that you can monitor and control, with no extra gateway or open port.

## Status
Early development, not yet published to HACS. Phase 1 (Home Assistant to Cumulocity, read-only) is released as 0.1.0. Phase 1.5 (all entities, and control from Cumulocity) is implemented on `main` and not yet released. See [docs/SPECIFICATION.md](docs/SPECIFICATION.md) and [docs/PHASE-1.5.md](docs/PHASE-1.5.md).

Phase 2 (bringing Cumulocity devices into Home Assistant) is planned.

## Installation

### With HACS (custom repository)

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Cumulocity-IoT&repository=cumulocity-home-assistant-integration&category=integration)

1. In Home Assistant, open **HACS** > **Custom repositories** (three-dot menu).
2. Add `https://github.com/Cumulocity-IoT/cumulocity-home-assistant-integration` with type **Integration**.
3. Search for **Cumulocity** in HACS, download it, and restart Home Assistant.
4. Add the **Cumulocity** integration under Settings > Devices & services.

The integration is not yet in the default HACS store, so step 2 is needed.

### Manual

Copy `custom_components/cumulocity` into your Home Assistant `config/custom_components/` folder, restart, and add the integration as in step 4 above.

## Setup

1. Enter the tenant URL (HTTPS), tenant ID, username, and password.
2. Create a label (Settings > Areas, labels & zones > Labels), for example `cumulocity`, and assign it to the devices to forward.
3. Open the integration's **Configure** dialog, choose that label, and optionally add more devices by hand.

If a device is removed from the selection (label removed, deselected, or deleted in Home Assistant), Home Assistant shows a repair asking whether to delete it in Cumulocity or keep it. Nothing is deleted without your answer.

Selection is per device. Every enabled entity of a selected device is forwarded. Labels on individual entities are ignored. Changes to labels apply immediately.

The Cumulocity user needs permission to create devices, plus create/update on inventory, measurements, events, and alarms. To control devices from Cumulocity it also needs the device control roles (read and admin).

## What is sent

- Numeric sensors: measurements, plus the latest value in a state fragment.
- Non-numeric sensors and binary sensors: events, plus the latest state in a state fragment.
- Safety binary sensors (smoke, gas, moisture, problem, tamper): alarms, raised on `on` and cleared on `off`.
- Control entities (climate, water heater, cover, valve, light, switch, fan, humidifier, lock, number, select, button, media player, vacuum, alarm panel, siren, scene, script):
  - numeric attributes as measurements (for example `temperature`, `current_temperature`, `current_position`, `brightness` in %),
  - state and attribute changes as events (for example `Hallway thermostat preset_mode changed to "eco"`),
  - alarms for a jammed lock, a triggered alarm panel, and a vacuum in error.
- Cameras: their state as an event and in the state fragment, and the `snapshot` service (see below). No live stream.
- Any other entity (for example `update`): its state as an event and in the state fragment.

Each entity has its own root-level fragment on the Cumulocity device, `c8y_HomeAssistantState_<key>`. Cumulocity replaces a whole fragment on update, so this keeps an update of one entity from touching the others. `<key>` is the entity ID without the domain for sensors and binary sensors (`living_room_temp`), and `<domain>_<name>` for everything else (`climate_hallway_thermostat`).

## Controlling devices from Cumulocity

The full guide, with examples for every entity type, the services and parameters each accepts, failure reasons, and troubleshooting, is in [docs/OPERATIONS.md](docs/OPERATIONS.md). In short:

Controllable entities publish what they accept in `c8y_HomeAssistantControl_<key>` (services, modes, value ranges). Cumulocity can then send the operation `c8y_HomeAssistantServiceCall`:

```json
{
  "deviceId": "12345",
  "description": "Set hallway thermostat to 21.5",
  "c8y_HomeAssistantServiceCall": {
    "entity_id": "climate.hallway_thermostat",
    "service": "set_temperature",
    "data": {"temperature": 21.5}
  }
}
```

The integration checks every operation against the published capabilities and only then calls the Home Assistant service. Unknown services, parameters that are not listed, values outside the published ranges, and entities of devices that are not forwarded are rejected with a failure reason. Operations are fetched every 5 seconds (configurable). An operation that is older than 5 minutes when it is picked up is failed, not executed, and so is one interrupted by a restart.

### Device parameters

Entities with settable values also appear on the **Parameters** tab of the device in Device management, one parameter per entity (for example `ha_light_kitchen` with `power` and `brightness`). Editing a value creates a `c8y_ParameterUpdate` operation, which the integration runs as Home Assistant service calls with the same checks as above. The integration creates the property definitions in the Properties Library for this and reports the values with `c8y_ParameterUpdate` events. It needs the Digital Twin Manager (`dtm`) and `device-parameter` microservices on the tenant and a user who may create property definitions. Without them a Repairs issue is shown and control still works through operations. Turn it off with **Show controls as device parameters**. Locks, alarm panels, buttons, scenes, scripts, vacuums and cameras stay operations only.

### Camera snapshots

A camera offers the service `snapshot`:

```json
{"c8y_HomeAssistantServiceCall": {"entity_id": "camera.front_door", "service": "snapshot", "data": {}}}
```

The integration takes a picture, creates an event `c8y_HomeAssistantSnapshot` on the device (`Snapshot of Front door`) and attaches the image to that event as a binary. The operation only gets a reference, `c8y_HomeAssistantResult.event_id`, so the picture is shown with the device's events and is not stored on the operation. If the upload fails, the event is removed again.

Snapshots are limited to 10 MB.

- **Allow control from Cumulocity** is on by default and can be turned off in the options.
- **Allow control of locks and alarm panels** is off by default.
- Codes for locks and alarm panels travel in the operation and stay in Cumulocity's operation history.

## Development

Pure mapping logic is tested with `pytest` (no Home Assistant needed). CI runs hassfest and HACS validation.
