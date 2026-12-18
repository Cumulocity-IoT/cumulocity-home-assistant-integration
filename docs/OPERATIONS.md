# Controlling Home Assistant from Cumulocity

Cumulocity can control the entities of every forwarded device by sending the operation `c8y_HomeAssistantServiceCall`. The integration picks it up, checks it, runs the matching Home Assistant service, and reports the result on the operation.

This page covers the requirements, how to send an operation (with examples), and the services each entity type accepts.

## Requirements

1. The device is forwarded to Cumulocity (selected by label or by hand, see the README).
2. In the integration's options, **Allow control from Cumulocity** is on (default). For locks and alarm panels, **Allow control of locks and alarm panels** must also be on (default off).
3. The Cumulocity user configured in the integration has the device control roles (read and admin). Without them Home Assistant shows a repair and no operation is executed. Forwarding data still works.
4. The entity is controllable. A device offers operations only when it has at least one controllable entity. Cumulocity then lists `c8y_HomeAssistantServiceCall` in `c8y_SupportedOperations` and marks the device as an agent. Cumulocity refuses operations for devices that are not agents.

## 1. Find out what an entity accepts

Every controllable entity publishes a fragment `c8y_HomeAssistantControl_<key>` on its device. It lists the services and the allowed values. `<key>` is the entity ID without the domain for sensors, and `<domain>_<name>` for everything else (`climate.hallway_thermostat` becomes `climate_hallway_thermostat`).

```sh
c8y inventory get --id 12345 --select "c8y_HomeAssistantControl_*"
```

```json
{
  "c8y_HomeAssistantControl_climate_hallway_thermostat": {
    "entity_id": "climate.hallway_thermostat",
    "domain": "climate",
    "services": ["set_temperature", "set_hvac_mode", "set_preset_mode", "turn_on", "turn_off"],
    "hvac_modes": ["off", "heat", "auto"],
    "preset_modes": ["comfort", "eco", "away"],
    "min_temp": 5,
    "max_temp": 30,
    "target_temp_step": 0.5,
    "temperature_unit": "°C"
  }
}
```

- `entity_id` is what you put in the operation.
- `services` lists what this entity offers. The list depends on what the device supports, so two thermostats can differ.
- The other fields are the allowed values: modes, ranges, and so on. An operation outside them is rejected.

The current state of every entity is in `c8y_HomeAssistantState_<key>`.

## 2. Send an operation

The operation carries one service call:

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

| Field | Meaning |
|---|---|
| `deviceId` | The Cumulocity managed object ID of the device that has the entity |
| `description` | Required by Cumulocity for every operation. Shown in the operation history |
| `entity_id` | The Home Assistant entity ID |
| `service` | One of the entity's `services` |
| `data` | The service parameters. Leave it out or use `{}` if the service has none |

### With the c8y CLI

Send it and wait for the result:

```sh
c8y operations create --device 12345 --description "Set hallway thermostat to 21.5" \
  --template "{c8y_HomeAssistantServiceCall: {entity_id: 'climate.hallway_thermostat', service: 'set_temperature', data: {temperature: 21.5}}}" \
  | c8y operations wait --status SUCCESSFUL --status FAILED --duration 1m
```

Without parameters:

```sh
c8y operations create --device 12345 --description "Close garage door" \
  --template "{c8y_HomeAssistantServiceCall: {entity_id: 'cover.garage', service: 'close_cover'}}"
```

### With the REST API

```sh
curl -X POST "https://<tenant>.cumulocity.com/devicecontrol/operations" \
  -u "<tenant>/<user>:<password>" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json" \
  -d '{
        "deviceId": "12345",
        "description": "Set hallway thermostat to 21.5",
        "c8y_HomeAssistantServiceCall": {
          "entity_id": "climate.hallway_thermostat",
          "service": "set_temperature",
          "data": {"temperature": 21.5}
        }
      }'
```

Any client of the Cumulocity REST API can send the operation in the same way, such as scripts or microservices.

## 3. What happens next

1. The integration fetches pending operations every 5 seconds (configurable in the options).
2. It sets the status to `EXECUTING`.
3. It checks the call against the entity's published capabilities, then calls the Home Assistant service.
4. It sets `SUCCESSFUL`, or `FAILED` with a `failureReason`.

`SUCCESSFUL` means Home Assistant accepted and ran the service call. It does not mean the device has finished moving. Watch the entity's state fragment and measurements for the result. A thermostat setpoint change shows up as a new `temperature` measurement and in `c8y_HomeAssistantState_climate_hallway_thermostat`.

You can follow operations in Device management on the device's **Control** tab, or with the CLI:

```sh
c8y operations list --device 12345 --pageSize 5 --select id,status,failureReason,description
```

### Failure reasons

| `failureReason` | Cause |
|---|---|
| `<entity> cannot be controlled from Cumulocity` | The entity does not belong to this device, is not controllable, or control is switched off (for locks and alarm panels, the separate option) |
| `<service> is not available for <entity>` | The entity does not offer that service. Check its `services` list |
| `Parameters not allowed for <service>: ...` | `data` has a key the service does not accept |
| `Missing parameters for <service>: ...` | A required parameter is missing |
| `temperature 99 is outside the allowed range 5 to 30` | A value is outside the published range |
| `<name> '<value>' is not one of [...]` | The value is not in the published list (for example an unknown `hvac_mode`) |
| `Expired before Home Assistant could execute it` | The operation was picked up more than 5 minutes after it was created (for example Home Assistant was offline) |
| `Interrupted by a restart of Home Assistant` | Home Assistant restarted while the operation was `EXECUTING` |
| `Home Assistant did not finish within 30 s` | The service call took too long |
| Any other text | The error returned by the Home Assistant service |

Expired and interrupted operations are failed on purpose and are not retried. Running a command late, such as opening a garage door, can be unsafe. Send a new operation if you still want it.

## 4. Services

Parameters marked with `*` are required. Which services an entity offers depends on its features, so check its `services` list first. Ranges come from the entity's published fragment (shown as `min_temp`, `max_temp` and so on).

### Climate (`climate`)

| Service | Parameters |
|---|---|
| `set_temperature` | At least one of `temperature`, `target_temp_low`, `target_temp_high` (numbers between `min_temp` and `max_temp`), and optionally `hvac_mode` (one of `hvac_modes`) |
| `set_hvac_mode` | `hvac_mode`* (one of `hvac_modes`) |
| `set_preset_mode` | `preset_mode`* (one of `preset_modes`) |
| `set_fan_mode` | `fan_mode`* (one of `fan_modes`) |
| `set_swing_mode` | `swing_mode`* (one of `swing_modes`) |
| `set_humidity` | `humidity`* (between `min_humidity` and `max_humidity`) |
| `turn_on`, `turn_off` | none |

```sh
c8y operations create --device 12345 --description "Eco mode" \
  --template "{c8y_HomeAssistantServiceCall: {entity_id: 'climate.hallway_thermostat', service: 'set_preset_mode', data: {preset_mode: 'eco'}}}"
```

### Water heater (`water_heater`)

| Service | Parameters |
|---|---|
| `set_temperature` | `temperature` (between `min_temp` and `max_temp`) and/or `operation_mode` (one of `operation_list`), at least one |
| `set_operation_mode` | `operation_mode`* (one of `operation_list`) |
| `set_away_mode` | `away_mode`* (true or false) |
| `turn_on`, `turn_off` | none |

### Cover (`cover`) and valve (`valve`)

| Service | Parameters |
|---|---|
| `open_cover`, `close_cover`, `stop_cover` | none |
| `set_cover_position` | `position`* (0 to 100) |
| `open_cover_tilt`, `close_cover_tilt`, `stop_cover_tilt` | none |
| `set_cover_tilt_position` | `tilt_position`* (0 to 100) |
| `open_valve`, `close_valve`, `stop_valve` | none |
| `set_valve_position` | `position`* (0 to 100) |

```sh
c8y operations create --device 12345 --description "Shutter to 40 percent" \
  --template "{c8y_HomeAssistantServiceCall: {entity_id: 'cover.living_room', service: 'set_cover_position', data: {position: 40}}}"
```

### Light (`light`)

| Service | Parameters |
|---|---|
| `turn_on` | Optional: `brightness_pct` (0 to 100), `color_temp_kelvin` (between `min_color_temp_kelvin` and `max_color_temp_kelvin`), `hs_color` (`[hue 0-360, saturation 0-100]`), `effect` (one of `effect_list`) |
| `turn_off`, `toggle` | none |

`brightness_pct`, `color_temp_kelvin` and `hs_color` are only accepted if the light supports them. The control fragment shows this as `brightness`, `color_temp` and `color` set to `true`.

```sh
c8y operations create --device 12345 --description "Warm dim light" \
  --template "{c8y_HomeAssistantServiceCall: {entity_id: 'light.kitchen', service: 'turn_on', data: {brightness_pct: 30, color_temp_kelvin: 2700}}}"
```

### Switch (`switch`, `input_boolean`)

`turn_on`, `turn_off`, `toggle`. No parameters.

### Fan (`fan`)

| Service | Parameters |
|---|---|
| `turn_on`, `turn_off`, `toggle` | none |
| `set_percentage` | `percentage`* (0 to 100) |
| `set_preset_mode` | `preset_mode`* (one of `preset_modes`) |
| `set_direction` | `direction`* (`forward` or `reverse`) |
| `oscillate` | `oscillating`* (true or false) |

### Humidifier (`humidifier`)

| Service | Parameters |
|---|---|
| `turn_on`, `turn_off` | none |
| `set_humidity` | `humidity`* (between `min_humidity` and `max_humidity`) |
| `set_mode` | `mode`* (one of `available_modes`) |

### Number (`number`, `input_number`) and select (`select`, `input_select`)

| Service | Parameters |
|---|---|
| `set_value` | `value`* (between `min` and `max`) |
| `select_option` | `option`* (one of `options`) |

### Button (`button`, `input_button`), scene and script

`press` for buttons, `turn_on` for scenes and scripts. No parameters.

### Media player (`media_player`)

| Service | Parameters |
|---|---|
| `turn_on`, `turn_off`, `media_play`, `media_pause`, `media_stop`, `media_next_track`, `media_previous_track` | none |
| `volume_set` | `volume_level`* (0 to 1) |
| `volume_mute` | `is_volume_muted`* (true or false) |
| `select_source` | `source`* (one of `source_list`) |

### Vacuum (`vacuum`)

`start`, `pause`, `stop`, `return_to_base`, `locate`. No parameters.

### Siren (`siren`)

`turn_on`, `turn_off`. No parameters.

### Lock (`lock`) and alarm panel (`alarm_control_panel`)

Only available when **Allow control of locks and alarm panels** is on.

| Service | Parameters |
|---|---|
| `lock`, `unlock`, `open` | `code` (text, optional) |
| `alarm_arm_home`, `alarm_arm_away`, `alarm_arm_night`, `alarm_disarm` | `code` (text, optional) |

A code travels in the operation, so it stays in Cumulocity's operation history. Keep that in mind before you use codes, and restrict who can read operations.

### Camera (`camera`)

| Service | Parameters |
|---|---|
| `snapshot` | none |

The integration takes a picture and creates an event `c8y_HomeAssistantSnapshot` on the device with the image attached. The operation gets only a reference to it, `c8y_HomeAssistantResult.event_id`:

```sh
c8y operations create --device 12345 --description "Snapshot of front door" \
  --template "{c8y_HomeAssistantServiceCall: {entity_id: 'camera.front_door', service: 'snapshot'}}" \
  | c8y operations wait --status SUCCESSFUL --status FAILED --duration 1m --select status,failureReason,c8y_HomeAssistantResult
```

Download the picture from the event:

```sh
c8y events downloadBinary --id <event_id> --outputFileRaw ./snapshot.jpg
```

Images over 10 MB are rejected. There is no live stream.

## 5. Parameters tab

With **Show controls as device parameters** on (default), each entity with settable values is also a parameter on the device's **Parameters** tab. The parameter is an object under the fragment `ha_<key>` (same key as above), for example:

```json
"ha_light_kitchen": {"power": true, "brightness": 30, "color_temp_kelvin": 2700}
```

| Entity | Fields |
|---|---|
| switch, input_boolean, siren | `power` |
| light | `power`, `brightness` (0 to 100), `color_temp_kelvin` |
| climate | `target_temperature`, `hvac_mode`, `preset_mode`, `fan_mode` |
| water_heater | `target_temperature`, `operation_mode` |
| cover, valve | `position` |
| fan | `power`, `percentage`, `preset_mode` |
| humidifier | `power`, `humidity`, `mode` |
| number, input_number | `value` |
| select, input_select | `option` |
| media_player | `power`, `volume_level`, `source` |

Only fields the entity supports are present. Locks, alarm panels, buttons, scenes, scripts, vacuums and cameras are not parameters.

Editing a parameter in the UI (or sending the operation yourself) creates:

```json
{
  "deviceId": "12345",
  "description": "Update parameter 'Kitchen light'",
  "c8y_ParameterUpdate": {},
  "c8y_ParameterUpdate_ha_light_kitchen": {},
  "ha_light_kitchen": {"power": true, "brightness": 20}
}
```

- One parameter per operation, with the whole object. Only fields that differ from the live state are applied, each through the same checks as a service call (ranges and lists come from the property definition and the control fragment).
- Switching `power` off ignores the other changed fields. Changing other fields of an entity that is off fails with a reason.
- The integration reports the new values with an event of type `c8y_ParameterUpdate` when the entity state changes, and Cumulocity copies them onto the device. The value shown is therefore what Home Assistant reports, not what was requested. The platform keeps the value of the event with the newest time.
- The integration creates and updates one property definition per parameter (`ha_<key>`, contexts `asset`, `event`, `operation`) in the Properties Library. It deletes only definitions it created, when the entity is gone.
- The Cumulocity user needs permission to create property definitions, and the tenant needs the `dtm` and `device-parameter` microservices. If Cumulocity refuses, Home Assistant shows a repair, parameters are not used, and operations still work.

## 6. Troubleshooting

| Symptom | What to check |
|---|---|
| Cumulocity refuses to create the operation (`Agent for device ... does not exist`) | The device has no controllable entity yet, or control is switched off in the options. Check that `c8y_SupportedOperations` and `com_cumulocity_model_Agent` exist on the device |
| The operation stays `PENDING` | Home Assistant is offline, the integration is not loaded, control is switched off, or the Cumulocity user lacks the device control roles (look for a repair in Home Assistant) |
| The operation fails right away with a reason | See the failure reasons above |
| The operation is `SUCCESSFUL` but nothing happens | The Home Assistant service ran but the device did not react. Check the entity in Home Assistant itself |
| The Parameters tab is empty or a repair says device parameters cannot be created | The `dtm` and `device-parameter` microservices must be subscribed and the user must be allowed to create property definitions. Reload the integration after fixing it |
| The entity has no control fragment | Control is off, the entity is a lock or alarm panel without the separate option, or the entity has no services (for example a sensor) |

Set the log level to see each executed operation (`custom_components.cumulocity: debug`, then check Settings > System > Logs).
