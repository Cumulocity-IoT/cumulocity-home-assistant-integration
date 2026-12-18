# Home Assistant and Cumulocity integration: plan and specification

Status: v0.1 released (Phase 1). Phase 1.5 implemented on main, see [PHASE-1.5.md](PHASE-1.5.md), which supersedes the Phase 1 scope, 4.3 (state fragments), and the `sensor`/`binary_sensor` limit below.

Implementation notes (deviations from the plan below):
- Options (minimum interval, deadband, alarms) are global, not per device yet.
- The minimum interval and deadband apply to numeric measurements only. Events and alarms are sent on every actual state change. Attribute-only changes are ignored.
- `unavailable` and `unknown` update the state fragment only. No `c8y_Availability` mapping yet.
- Auth failures use Home Assistant's reauth flow instead of a Repairs issue.
- Devices that are no longer selected (deselected, label removed, or deleted in Home Assistant) raise a Repairs issue. The user chooses to delete the device in Cumulocity or keep it. Pending data for such devices is dropped. Not covered: removing the whole integration entry.


## 1. Goals

- Phase 1: forward selected Home Assistant (HA) devices to Cumulocity (HA to C8Y, read-only).
- Phase 2: forward Cumulocity devices to HA (C8Y to HA), including operations (commands) from HA to C8Y devices.

## 2. Decisions

| Topic | Decision |
|---|---|
| Form factor | HA custom integration (`custom_components/cumulocity`), installable via HACS, set up through a config flow |
| Transport | Cumulocity REST API (measurements, events, alarms, inventory) |
| Data model | One Cumulocity managed object per selected HA device |
| Device selection | Hybrid, per device: devices carrying a chosen Home Assistant label, plus devices picked manually. Labels on entities are ignored. Changes to labels, devices, and entities apply live without a reload. |
| Phase 1 scope | `sensor` and `binary_sensor` entities only, read-only |
| Authentication | Tenant URL, tenant ID, username and password entered in the config flow. No device registration. The user must be privileged to create devices in Cumulocity. |
| Grouping | No parent device or groups in Phase 1. Syncing HA areas (rooms) to Cumulocity groups is a later phase. |
| Series naming | Entity ID slug in Phase 1. Friendly name in a later phase. |
| Distribution | Private use first, published to HACS later |
| Minimum HA version | Latest stable minus 3 months |
| Throttling | Not driven by Cumulocity tenant limits. Defaults only protect HA and the network. |

## 3. Architecture (Phase 1)

```
HA event bus (state_changed) -> Entity filter -> Mapper -> Batching queue -> C8Y REST client -> Cumulocity
                                                              ^ persistent store (offline buffer)
```

Components in `custom_components/cumulocity/`:

- `config_flow.py`: collects base URL, tenant, credentials. Options flow selects devices to forward.
- `client.py`: async REST client (aiohttp via HA's shared session). Retry with backoff, rate-limit handling.
- `registry.py`: maps HA device ID to C8Y managed object ID. Persisted with `homeassistant.helpers.storage.Store`.
- `mapper.py`: converts entity state to a measurement, event, or alarm.
- `forwarder.py`: subscribes to `state_changed` for selected entities, batches and sends.
- `const.py`, `manifest.json`, `strings.json`, `translations/en.json`.

## 4. Data mapping

### 4.1 Device (inventory)

For each selected HA device, create a managed object on first sync, matched by external ID so it is idempotent:

- External ID: type `c8y_HomeAssistant`, value `<ha_instance_uuid>:<ha_device_id>`.
- Fragments: `name`, `type` = `c8y_HomeAssistantDevice`, `c8y_IsDevice: {}`, `c8y_Hardware` (manufacturer, model, serial from the HA device registry), `c8y_HomeAssistant` (area, `sw_version`, entity list).
- Device name and area changes in HA update the managed object.

### 4.2 Entities

| HA entity | C8Y object | Details |
|---|---|---|
| `sensor` with numeric state and `device_class` | Measurement + fragment | Latest value and unit also written as a fragment (see 4.3). Measurement: fragment = entity ID slug, series = device class (for example `temperature`, or `state` if none), with `value` and `unit` from `unit_of_measurement`. Example: `{"living_room_temp": {"temperature": {"value": 21.4, "unit": "°C"}}}`. `time` from `last_changed`. |
| `sensor` non-numeric | Event + fragment | Event type `c8y_HomeAssistantSensorState`, text = `<friendly name> changed to "<state>"`. Latest state also written as a fragment (see 4.3). |
| `binary_sensor` | Event + fragment | Event type `c8y_HomeAssistantBinaryState`, text = `<friendly name> changed to "<state>"` (for example `Front door changed to "on"`). The `c8y_HomeAssistantEntity` fragment on the event holds entity ID, friendly name, state, previous state, and device class. Latest state also written as a fragment (see 4.3). |
| `binary_sensor` safety classes (`smoke`, `gas`, `moisture`, `problem`, `tamper`) | Alarm (in addition to event + fragment) | Optional per-entity setting. Raised on `on`, cleared on `off`. Default severity MAJOR. |
| `unavailable` / `unknown` | Availability | Maps to `c8y_Availability`, no measurement is sent. |

### 4.3 State fragments

Superseded in Phase 1.5: Cumulocity replaces a whole top-level fragment on update, so the shared `c8y_HomeAssistantState` fragment described here lost the states of other entities on every update. Each entity now has its own root-level fragment `c8y_HomeAssistantState_<key>`, see PHASE-1.5.md section 3.2.

In addition to measurements, events, and alarms, the latest state of every `sensor` (numeric and non-numeric) and every `binary_sensor` is written as a fragment on the device's managed object (`PUT /inventory/managedObjects/{id}`). For numeric sensors the fragment holds the latest value and unit, in addition to the measurement:

```json
"c8y_HomeAssistantState": {
  "<entity_slug>": {
    "entity_id": "binary_sensor.front_door",
    "state": "on",
    "device_class": "door",
    "last_changed": "2026-12-17T10:15:00Z"
  }
}
```

- Numeric sensor example: `"temperature_living_room": {"entity_id": "sensor.living_room_temperature", "state": 21.4, "unit": "°C", "device_class": "temperature", "last_changed": "..."}`. `state` is a number for numeric sensors and a string otherwise.
- One key per entity, so a device with several entities keeps all current states in one fragment.
- Updated on every state change, including `unavailable` and `unknown`.
- Fragment updates use merge semantics, so other fragments on the managed object stay untouched.
- Fragment updates are throttled and batched together with the other sending rules.
- This replaces the single `c8y_HomeAssistantState` value mentioned in 4.2 for binary sensors.

### 4.4 Sending rules

- Send on state change, with optional minimum interval per entity (default 10 s) and a deadband for numeric values.
- Batch measurements through `POST /measurement/measurements` with the bulk media type.
- Initial sync sends the current state once.

## 5. Configuration and UX

1. Add integration: URL, tenant, credentials. Validated against `/tenant/currentTenant`.
2. Options flow: pick a label and/or additional devices (multi-select). Only devices with at least one `sensor` or `binary_sensor` are listed.
3. Per-device: entity include list, alarm toggle, minimum interval.
4. Diagnostics download with credentials redacted.
5. Repairs issue when credentials fail or the tenant is unreachable.

## 6. Reliability and security

- Offline buffer: persist up to N measurements (default 10,000, oldest dropped) and flush after reconnect.
- Credentials stored in the HA config entry, never logged.
- HTTPS required, TLS verification on.
- The configured user needs permission to create devices plus inventory, measurement, event, and alarm create/update. Document the minimum roles in the README, and do not require admin rights beyond that.
- Unload cleanly on config entry removal. Optionally delete C8Y devices on removal (explicit user choice).

## 7. Phase 2 (outline)

- Pull C8Y devices (selected by group or query) into HA as devices and entities via `DataUpdateCoordinator`.
- Latest measurements become `sensor` entities. Supported operations become `button`, `switch`, or services.
- Realtime via Cumulocity notifications 2.0 (WebSocket), polling as fallback.
- Operations lifecycle: PENDING, EXECUTING, SUCCESSFUL or FAILED, reflected in HA.
- Loop prevention: devices that originate from HA (fragment `c8y_HomeAssistant`) are excluded from the reverse sync.

## 8. Milestones

1. Skeleton: manifest, config flow, REST client, auth validation, CI (ruff, pytest, hassfest, HACS validation).
2. Device registry sync and external ID mapping.
3. Measurement forwarding for numeric sensors, batching, rate limits.
4. Binary sensors, events, alarms, availability.
5. Offline buffer, diagnostics, repairs, docs. Release 0.1 via HACS.
6. Phase 2 design review, then implementation.

## 9. Testing

- Unit tests with `pytest-homeassistant-custom-component` and mocked REST (aioresponses).
- Integration test against a Cumulocity test tenant (credentials from env, not committed).
- Manual test checklist for config and options flows.

## 10. Open questions

None at this time. Resolved: authentication (tenant, user, password), no parent grouping in Phase 1 (areas to groups later), entity-slug naming (friendly names later), private release first then HACS, minimum HA version (stable minus 3 months), no tenant-limit-driven throttling.

Items for later phases: HACS publication (license, release automation, brand assets), area-to-group sync, friendly-name series.
