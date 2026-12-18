# Phase 1.5: forward and control all entities (plan)

Status: implemented on main, not released. Manual test on a real Home Assistant is still open (milestone 9).

Changes made during implementation, after live checks on a test tenant:
- Cumulocity only accepts operations for devices that are agents. The device gets `com_cumulocity_model_Agent: {}` together with `c8y_SupportedOperations`, and only while it has controllable entities.
- `validate_service_call` lives in `domains.py` (pure) instead of `operations.py`, next to the table it checks against.
- Pending operations older than 5 minutes are failed, not executed.
- Entity keys: sensors keep the plain slug, other domains use `<domain>_<slug>` (3.2).
- Not done: logbook entries for executed operations (needs a manifest dependency), Notifications 2.0 (4.7).

## 1. Goal

1. Forward every enabled entity of a selected device to Cumulocity, not only `sensor` and `binary_sensor`.
2. Let Cumulocity control those entities through a custom operation, executed by the integration as a Home Assistant service call.

Phase 2 stays as specified: pulling Cumulocity devices into Home Assistant.

## 2. Domains

Selection stays per device. Every enabled entity of a selected device is forwarded automatically, with no domain filter and no extra option.

Domains fall into three groups:

| Group | Domains | Forwarded | Controllable |
|---|---|---|---|
| Sensors (Phase 1, unchanged) | `sensor`, `binary_sensor` | yes | no |
| Known control domains | `climate`, `water_heater`, `cover`, `valve`, `light`, `switch`, `input_boolean`, `fan`, `humidifier`, `lock`, `number`, `input_number`, `select`, `input_select`, `button`, `input_button`, `media_player`, `vacuum`, `alarm_control_panel`, `siren`, `camera`, `scene`, `script` | yes, with domain-specific measurements and events | yes, services from the domain table |
| Anything else (`update`, `event`, `device_tracker`, `text`, `date`, ...) | generic | main state as event + state fragment | no, until added to the table |

Notes on domains that need extra care:
- `media_player`: `media_position` and similar attributes update constantly. Only tracked attributes (state, `volume_level`, `source`, `media_title`) trigger data. Everything else is ignored.
- `lock`, `alarm_control_panel`: forwarded like any other entity. Control is security-sensitive (unlocking a door, disarming an alarm from the cloud), so control for these two domains needs a separate opt-in. `alarm_control_panel` services can require a `code`, which is passed in the operation and never stored or logged.
- `camera`: state, plus a `snapshot` operation that attaches a picture to an event (4.8). No live stream.

## 3. Data mapping

The device model is unchanged: one managed object per HA device, entities keyed by entity slug.

### 3.1 Per-domain table

Each known domain defines main state handling, numeric attributes (become measurements), discrete attributes (become events), capability attributes (see 3.4), and the services Cumulocity may call.

| Domain | Measurements (series) | Events on change | Services |
|---|---|---|---|
| climate | `current_temperature`, `temperature` (setpoint), `target_temp_low`, `target_temp_high`, `current_humidity`, `humidity` | state (`hvac_mode`), `hvac_action`, `preset_mode`, `fan_mode`, `swing_mode` | `set_temperature`, `set_hvac_mode`, `set_preset_mode`, `set_fan_mode`, `set_swing_mode`, `set_humidity`, `turn_on`, `turn_off` |
| water_heater | `current_temperature`, `temperature` | state, `away_mode` | `set_temperature`, `set_operation_mode`, `set_away_mode`, `turn_on`, `turn_off` |
| cover | `current_position`, `current_tilt_position` (%) | state (final states only) | `open_cover`, `close_cover`, `stop_cover`, `set_cover_position`, tilt equivalents |
| valve | `current_position` (%) | state (final states only) | `open_valve`, `close_valve`, `stop_valve`, `set_valve_position` |
| light | `brightness` (% of 255), `color_temp_kelvin` | state, `effect` | `turn_on` (brightness_pct, color_temp_kelvin, hs_color, effect), `turn_off`, `toggle` |
| switch, input_boolean | none | state | `turn_on`, `turn_off`, `toggle` |
| fan | `percentage` | state, `preset_mode`, `direction`, `oscillating` | `turn_on`, `turn_off`, `set_percentage`, `set_preset_mode`, `set_direction`, `oscillate` |
| humidifier | `current_humidity`, `humidity` | state, `mode`, `action` | `turn_on`, `turn_off`, `set_humidity`, `set_mode` |
| lock | none | state (final states only) | `lock`, `unlock`, `open` (opt-in) |
| number, input_number | `value` (unit from `unit_of_measurement`) | none | `set_value` |
| select, input_select | none | state | `select_option` |
| button, input_button | none | press | `press` |
| media_player | `volume_level` (%) | state, `source`, `media_title` | `turn_on`, `turn_off`, `media_play`, `media_pause`, `media_stop`, `media_next_track`, `media_previous_track`, `volume_set`, `volume_mute`, `select_source` |
| vacuum | `battery_level` | state | `start`, `pause`, `stop`, `return_to_base`, `locate` |
| alarm_control_panel | none | state | `alarm_arm_home`, `alarm_arm_away`, `alarm_arm_night`, `alarm_disarm` (opt-in) |
| siren | none | state | `turn_on`, `turn_off` |
| scene, script | none | activation | `turn_on` |

The services actually offered per entity are narrowed by its `supported_features`, so a cover without positioning does not offer `set_cover_position`.

Measurements keep the existing shape: fragment = entity slug, series = attribute name.

```json
{"hallway_thermostat": {"current_temperature": {"value": 20.8, "unit": "°C"}, "temperature": {"value": 21.5, "unit": "°C"}}}
```

Climate and water heater attributes carry no `unit_of_measurement`. The unit comes from `hass.config.units.temperature_unit` and is passed into the mapper, so the mapper stays free of HA imports.

### 3.2 State fragments (one root-level fragment per entity)

Cumulocity replaces a whole top-level fragment on `PUT` and does not merge nested keys (verified on a test tenant). A single shared `c8y_HomeAssistantState` fragment would force every update to resend all entities of the device, and a partial update would erase the others. Phase 1 has this bug.

Each entity therefore gets its own root-level fragment, `c8y_HomeAssistantState_<key>`. A state change sends only that entity's fragment, and fragments of other entities are never touched. `<key>` is the entity slug for `sensor` and `binary_sensor` (unchanged from Phase 1) and `<domain>_<slug>` for all other domains, so `light.kitchen` and `switch.kitchen` cannot collide. The key is also used as the measurement fragment name and in alarm types.

Migration: the legacy shared `c8y_HomeAssistantState` fragment is removed (set to `null`) with the first state update of each device after the upgrade. Entities that are no longer tracked (disabled, removed) get their fragments set to `null`.

```json
"c8y_HomeAssistantState_climate_hallway_thermostat": {
  "entity_id": "climate.hallway_thermostat",
  "domain": "climate",
  "state": "heat",
  "attributes": {"hvac_action": "heating", "current_temperature": 20.8, "temperature": 21.5, "preset_mode": "comfort"},
  "last_changed": "2026-12-18T09:00:00Z",
  "last_updated": "2026-12-18T09:05:00Z"
}
```

Generic domains write only `entity_id`, `domain`, `state` and the timestamps.

### 3.3 Events and alarms

- Event type `c8y_HomeAssistantControlState` for known control domains, `c8y_HomeAssistantEntityState` for generic ones. Text: `Hallway thermostat changed to "heat"` for the main state, `Hallway thermostat preset_mode changed to "eco"` for attributes. `c8y_HomeAssistantEntity` gets `domain`, `attribute` (when not the main state), `state`, and `previous_state`.
- Transient states (`opening`, `closing`, `locking`, `unlocking`, `arming`, `pending`) only update the fragment. No events, so a moving cover does not produce a burst of events.
- Alarms, under the existing alarms option: `lock` in `jammed` and `alarm_control_panel` in `triggered` raise `c8y_HomeAssistant_<slug>` (MAJOR and CRITICAL), cleared when the state is left. `vacuum` in `error` raises MAJOR.

### 3.4 Capabilities fragment

Each controllable entity gets a root-level fragment `c8y_HomeAssistantControl_<key>` that describes what it accepts:

```json
"c8y_HomeAssistantControl_climate_hallway_thermostat": {
  "entity_id": "climate.hallway_thermostat",
  "domain": "climate",
  "services": ["set_temperature", "set_hvac_mode", "set_preset_mode", "turn_on", "turn_off"],
  "hvac_modes": ["off", "heat", "auto"],
  "preset_modes": ["comfort", "eco", "away"],
  "min_temp": 5, "max_temp": 30, "target_temp_step": 0.5,
  "temperature_unit": "°C"
}
```

- This is the contract for operations. A UI or smart rule reads it to know what it can send, and the integration validates every operation against it.
- Written again only when the capabilities of that entity change, not on every state change. Removed (`null`) when control is turned off or the entity is no longer controllable.
- Entities whose control is not enabled (locks and alarm panels without opt-in) are left out.
- Feature bit values are copied into the pure module as constants and covered by tests. Check them when the minimum HA version goes up.

## 4. Operations

### 4.1 Format

One custom operation fragment, one service call per operation:

```json
{
  "deviceId": "12345",
  "description": "Set hallway thermostat to 21.5 °C",
  "c8y_HomeAssistantServiceCall": {
    "entity_id": "climate.hallway_thermostat",
    "service": "set_temperature",
    "data": {"temperature": 21.5}
  }
}
```

The domain comes from `entity_id`. No standard Cumulocity operations (such as `c8y_Relay`) are supported.

### 4.2 Declaration

The managed object gets `c8y_SupportedOperations: ["c8y_HomeAssistantServiceCall"]` when it has at least one controllable entity and control is enabled. The fragment is removed when control is turned off, so Cumulocity does not offer operations nobody executes.

### 4.3 Delivery

- Polling first: one request per interval (default 5 s) for all devices, `GET /devicecontrol/operations?status=PENDING&fragmentType=c8y_HomeAssistantServiceCall`, filtered to the integration's managed object IDs.
- The handler takes operations from a source interface, so polling can be replaced by Notifications 2.0 later without touching validation or lifecycle code (see 4.7).

### 4.4 Lifecycle

1. Set EXECUTING.
2. Validate. If it fails, set FAILED with `failureReason`:
   - the device is still selected and the entity belongs to it,
   - the entity is controllable and control for its domain is enabled,
   - the service is in `services` for that entity,
   - every key in `data` is allowed for that service, and values lie inside the published ranges and lists.
3. `hass.services.async_call(domain, service, {entity_id, **data}, blocking=True)` with a 30 s timeout.
4. SUCCESSFUL, or FAILED with the error message. SUCCESSFUL means Home Assistant accepted and ran the service call. The resulting state change reaches Cumulocity through normal forwarding.

At startup, operations still in EXECUTING from before a restart are set to FAILED ("interrupted by restart"). They are not retried, because repeating a command later can be unsafe (for example opening a garage).

### 4.5 Security

- No free-form service calls. Only services and parameters from the domain table, narrowed by the entity's features.
- Only entities of selected devices.
- Options: "Allow control from Cumulocity" (default on) and "Allow control of locks and alarm panels" (default off).
- Codes for `alarm_control_panel` are redacted from logs and diagnostics. The operation itself stays in Cumulocity's operation history, which is documented in the README.
- Each executed operation is logged in Home Assistant's logbook with the operation ID.

### 4.6 Permissions

The Cumulocity user also needs device control read and update (`ROLE_DEVICE_CONTROL_READ`, `ROLE_DEVICE_CONTROL_ADMIN`). If they are missing, the integration still forwards data, logs a warning once, and raises a Repairs issue.

### 4.7 Later: Notifications 2.0 instead of polling

Not part of 0.2.0. Replaces polling with real-time delivery over a single WebSocket connection for all Home Assistant devices.

- One subscription name (for example `ha<entry_id>`) shared by all devices, filtered to the `operations` API. One token for that name, one WebSocket consumer.
- Which kind of subscription to use is checked during implementation:
  - a tenant-context subscription for operations, filtered to the integration's devices, if Cumulocity supports operations in tenant context;
  - otherwise one managed-object-context subscription per device, all under the same subscription name. They are created and deleted as devices are selected and deselected, and are still consumed through the one WebSocket.
- Messages are acknowledged after the operation reaches EXECUTING, so a crash before that point redelivers it.
- Fallback: if the WebSocket cannot connect, or the user lacks `ROLE_NOTIFICATION_2_ADMIN`, the integration switches to polling and raises a Repairs issue. It also polls once after every reconnect to catch operations created while disconnected.
- Subscriptions are deleted when the config entry is removed.

### 4.8 Camera snapshots

`camera` offers one service, `snapshot`, without parameters. It is not a Home Assistant service call: the integration fetches the image (`camera.async_get_image`), creates an event `c8y_HomeAssistantSnapshot` on the device, and attaches the image to the event with a multipart upload (`POST /event/events/{id}/binaries`, field `file`; verified on a test tenant). The image is not attached to the operation. The operation only gets `c8y_HomeAssistantResult: {event_id}`. If the upload fails the event is deleted again, so there is no event without a picture. Images over 10 MB are rejected. No live stream: that needs a way for Cumulocity to reach Home Assistant and is a separate topic.

### 4.9 Controls as device parameters (plan)

Status: implemented on main, not released. Checked with a spike on a test tenant (results below). Manual test of the Parameters tab with Home Assistant is still open (milestone 10.7).

Goal: the settable values of an entity appear on the **Parameters** tab of the device in Device management, where a user can edit them. An edit creates a `c8y_ParameterUpdate` operation, which the integration runs as a Home Assistant service call. `c8y_HomeAssistantServiceCall` (4.1) stays for commands and for security-sensitive domains.

#### Model: one object parameter per entity

Each entity with settable values gets one parameter, an object on the device managed object. The key is `ha_<key>` (same `<key>` as in 3.2).

```json
"ha_light_kitchen": {"power": true, "brightness": 30, "color_temp_kelvin": 2700}
"ha_climate_hallway_thermostat": {"target_temperature": 21.5, "hvac_mode": "heat", "preset_mode": "eco"}
```

Why an object and not one scalar per setting: the identifier is both the Properties Library definition and the fragment name, and the library is tenant-wide. One definition per entity keeps the count low. A top-level scalar also showed an empty edit field in the UI in the spike, although the managed object held the value.

| Domain | Fields | Service per changed field |
|---|---|---|
| switch, input_boolean, siren | `power` | `turn_on` / `turn_off` |
| light | `power`, `brightness` (0-100), `color_temp_kelvin` | `turn_on` (with the changed values) / `turn_off` |
| climate | `target_temperature`, `hvac_mode`, `preset_mode`, `fan_mode` | `set_temperature`, `set_hvac_mode`, `set_preset_mode`, `set_fan_mode` |
| water_heater | `target_temperature`, `operation_mode` | `set_temperature`, `set_operation_mode` |
| cover, valve | `position` (0-100) | `set_cover_position`, `set_valve_position` |
| fan | `power`, `percentage`, `preset_mode` | `turn_on` / `turn_off`, `set_percentage`, `set_preset_mode` |
| humidifier | `power`, `humidity`, `mode` | `turn_on` / `turn_off`, `set_humidity`, `set_mode` |
| number, input_number | `value` | `set_value` |
| select, input_select | `option` | `select_option` |
| media_player | `power`, `volume_level` (0-1), `source` | `turn_on` / `turn_off`, `volume_set`, `select_source` |
| lock, alarm_control_panel, button, scene, script, vacuum, camera | none | stay on `c8y_HomeAssistantServiceCall` (commands, codes, opt-in) |

Only fields the entity supports are included (narrowed by `supported_features` as in 3.1).

#### Property definitions (Properties Library)

- One definition per parameter through the DTM API: `POST /service/dtm/definitions/properties`, identifier `ha_<key>`, contexts `["asset", "event", "operation"]`. The context `operation` makes it editable, `asset` and `event` let the platform mirror values onto the managed object. An existing one is replaced with `PUT .../properties/<id>?contexts=asset,event,operation`, and the body needs `identifier` as well. `GET /service/dtm/definitions/properties` returns `{definitions: [...], statistics}` and is paged.
- `jsonSchema` is an object schema (draft-07). The title is the entity name. Each field gets its type, and the range, step or `enum` from the capabilities fragment (3.4), so the edit form shows the limits of that entity.
- Reconcile before the first parameter event and whenever the schema of an entity changes: the existing definitions with the prefix `ha_` are read once, a definition is written only when it differs (the schema carries `additionalProperties: false`, which the platform adds anyway).
- Delete a definition only when the entity is gone or no longer controllable, and only if this config entry created it (the identifiers are persisted in the store). An entity that is just unavailable keeps its definition. The identifier has no instance part, so two Home Assistant instances on one tenant with the same entity ID would share (and overwrite) a definition. Not handled.
- Delete needs all three contexts: `DELETE /service/dtm/definitions/properties/<id>?contexts=asset,event,operation`. Reading a single definition needs a `contexts` query as well.
- Fixed library definitions per domain are not enough: ranges and modes differ per entity.

#### Device declaration

`c8y_SupportedOperations` lists `c8y_HomeAssistantServiceCall` and `c8y_ParameterUpdate`. The agent marker stays (see the changes at the top).

#### Home Assistant to Cumulocity

- Parameters are reported with an event, not by writing the fragment. The platform (the `device-parameter` microservice) mirrors the values of events of type `c8y_ParameterUpdate` onto the managed object within about 0.3 s.
- The event carries the whole parameter object: `POST /event/events` with `type: c8y_ParameterUpdate`, `text`, `time`, and `{"ha_light_kitchen": {...}}`.
- The platform keeps the event with the newest `time`, not the last one that arrived. The integration always sends the actual current time. Never reuse or set a time in the future, or later events with an older time are ignored.
- The integration only sends an event when the parameter object changed (the platform does this change detection only for SmartREST).
- Sent with the flush (every 10 s), one event per device with all changed parameters, and once at startup so the tab is filled. A changed value that was not sent yet is replaced by the newer one.

#### Cumulocity to Home Assistant

The operation, as created by the UI (verified):

```json
{
  "deviceId": "12345",
  "description": "Update parameter 'Kitchen light'",
  "c8y_ParameterUpdate": {},
  "c8y_ParameterUpdate_ha_light_kitchen": {},
  "ha_light_kitchen": {"power": true, "brightness": 20}
}
```

The operation carries the whole object.

1. Source: the polling handler (4.3) also fetches `fragmentType=c8y_ParameterUpdate`.
2. Mapping: a pure function in `domains.py`, `parameter_to_service_calls(key, value, state, capabilities)`, compares the object with the current state and returns one service call per changed field. Unknown keys and fields are rejected.
3. Validation: each call goes through `validate_service_call`, so ranges, lists and the control options (4.5) apply as before. One invalid field fails the whole operation before anything runs.
4. Lifecycle as in 4.4: `EXECUTING`, run the calls in order, then `SUCCESSFUL` or `FAILED` with a reason. The expiry rule (5 minutes) applies. The result event is not sent by the handler. The state change caused by the service call is forwarded like any other, so the Parameters tab shows what the device really did, and a flush is triggered right after the calls.
5. When the object carries no change compared with the live state, the operation is `SUCCESSFUL` without a service call. If power is switched off, other changed fields are ignored. If the entity is off and only other fields changed, the operation fails with a reason.

#### Spike results (test tenant, December 2026)

- A definition with the contexts `asset`, `event`, `operation` can be created for an object schema with typed fields.
- The Parameters tab shows the object as one row with editable fields (labels are the property names, the row title is the definition title). A bare top-level scalar showed an empty field.
- A `c8y_ParameterUpdate` event with an object is mirrored onto the managed object.
- The UI edit creates the operation shown above. The description uses the definition title.
- An event with an older `time` does not overwrite a newer one.

#### Open points

- Which Cumulocity role the integration user needs to create and delete definitions (probably a DTM admin role). Without it (HTTP 403), or without the `dtm` microservice (HTTP 404), the integration stops using parameters, raises the Repairs issue `parameters_unavailable`, and keeps controls on the service-call operation. It does not retry until it is reloaded.
- The `device-parameter` microservice must be subscribed too. It is not checked, without it the values are not copied onto the device.
- Turning the option off does not remove `ha_*` values and definitions that already exist.
- The empty field for a top-level scalar was not explained. Not needed with the object model.
- Fields with the `enum` and range limits: check that the edit form enforces them as expected.

## 5. Code changes

### 5.1 New `domains.py` (pure, no HA imports)

One table of `DomainSpec` entries: numeric attributes with transforms, event attributes, transient states, alarm states, capability attributes, feature bits to services, and parameter rules per service. A generic spec covers unknown domains. Forwarding and operation validation both read this table.

### 5.2 `mapper.py`

- `extract_numeric(spec, attributes)`, `changed_attributes(spec, old, new)`
- `build_control_event(...)`, `control_state_entry(...)`, `capabilities_entry(...)`

### 5.3 New `operations.py`

- `validate_operation(spec, capabilities, payload) -> (domain, service, data)` or a reason. Pure and fully unit-tested.
- `OperationHandler`: polling loop, lifecycle updates, service calls, startup cleanup.

### 5.4 `forwarder.py`

- `FORWARDED_DOMAINS` filter removed. All enabled entities of selected devices are tracked.
- `_process_state` dispatches by domain spec. Sensors keep today's behavior.
- Attribute changes matter for control domains: a change to a tracked attribute (for example a new setpoint) produces measurements or events.
- Throttle key moves from `entity_id` to `(entity_id, series)`, so the current temperature and the setpoint do not throttle each other.
- `_fragments` holds pending root-level fragments per device (`fragment name -> value`, `null` for removals). One `PUT` per device per flush carries all changed fragments, and entries that changed during the request stay pending.
- Exposes the device to managed object mapping and capabilities to the operation handler.

### 5.5 `client.py`

`list_operations(...)`, `update_operation(id, status, failure_reason=None)`.

For 4.9: `list_property_definitions()`, `upsert_property_definition(...)`, `delete_property_definition(id)` (DTM API), and `create_parameter_event(...)`.

### 5.6 Config flow

- The device selector no longer filters by domain.
- Two new options (4.5) and the poll interval.

### 5.7 Storage

The store version stays 1. Nothing new is persisted. Initial sync at start rebuilds state and capability fragments.

## 6. Milestones

1. Done. Check how Cumulocity merges a partial `PUT` of a nested fragment: it replaces the whole top-level fragment. Result: one root-level fragment per entity (3.2).
2. `domains.py` with climate, cover, light, switch, plus the generic spec. Mapper functions and tests.
3. Forwarder: all domains, attribute change detection, throttle key, fragment generalization. Tests.
4. Capabilities fragment with hash-based updates.
5. Operations: client methods, `validate_operation` with tests, polling handler, lifecycle, startup cleanup, `c8y_SupportedOperations`.
6. Remaining domains, alarms for lock, alarm panel, vacuum.
7. Options (control toggles, poll interval), permissions repair, strings, translations, logbook entries.
8. Docs: SPECIFICATION (Phase 1.5 section, Phase 2 unchanged), README "What is sent" and "Controlling devices", permissions, release notes. Release 0.2.0.
9. Manual test against a real tenant: thermostat setpoint and mode, cover position, light brightness, rejected operation (out of range, unknown service), restart during an operation.
10. Controls as device parameters (4.9):
    1. Done. Spike on a test tenant (see 4.9).
    2. Done. Parameter table and `parameter_to_service_calls` in `domains.py`, with tests.
    3. Done. DTM client methods, definition reconcile, permission and microservice failure with a Repairs issue.
    4. Done. Forwarder: parameter events with the current time, change detection, startup sync. `c8y_ParameterUpdate` in `c8y_SupportedOperations`.
    5. Done. Operation handler: parameter operations and lifecycle.
    6. Done. Option "Show controls as device parameters" (default on), docs (`OPERATIONS.md`, README). Release notes open.
    7. Manual test: edit a light, a thermostat and a cover in the Parameters tab, an out-of-range edit, Home Assistant offline.

## 7. Decisions

| Topic | Decision |
|---|---|
| Scope | Phase 1.5 forwards all entities of selected devices and executes operations. Phase 2 stays: Cumulocity devices into Home Assistant. |
| Domains | Every enabled entity of a selected device is forwarded. Unknown domains use the generic mapping. |
| Operations | Custom `c8y_HomeAssistantServiceCall` only. No standard operations such as `c8y_Relay`. |
| Existing installs | New entities are forwarded automatically after the update. |
| Control defaults | "Allow control from Cumulocity" on. Locks and alarm panels off until enabled. |
| Delivery | Polling every 5 s (configurable) in 0.2.0. Later replaced by Notifications 2.0 with one subscription name and one WebSocket for all devices, polling as fallback (4.7). |

| Device parameters | Controls with settable values are also exposed as one object parameter per entity on the Parameters tab (4.9). One DTM definition per entity, generated by the integration. `c8y_HomeAssistantServiceCall` stays for commands, locks and alarm panels. |

Open points for 4.9 are listed there (role for definitions, microservice checks).
