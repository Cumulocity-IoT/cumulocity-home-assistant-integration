# cumulocity-home-assistant-integration
A marketplace provided integration to connect any of your HA devices to Cumulocity.

## Status

Phase 1 (Home Assistant to Cumulocity, read-only) is implemented. See [docs/SPECIFICATION.md](docs/SPECIFICATION.md).

## Installation (private, before HACS)

Copy `custom_components/cumulocity` into your Home Assistant `config/custom_components/` folder and restart. Then add the **Cumulocity** integration under Settings > Devices & services.

## Setup

1. Enter the tenant URL (HTTPS), tenant ID, username, and password.
2. Create a label (Settings > Areas, labels & zones > Labels), for example `cumulocity`, and assign it to the devices to forward.
3. Open the integration's **Configure** dialog, choose that label, and optionally add more devices by hand.

Selection is per device. Labels on individual entities are ignored. Changes to labels apply immediately.

The Cumulocity user needs permission to create devices, plus create/update on inventory, measurements, events, and alarms.

## What is sent

- Numeric sensors: measurements, plus the latest value in the `c8y_HomeAssistantState` fragment.
- Non-numeric sensors and binary sensors: events, plus the latest state in the same fragment.
- Safety binary sensors (smoke, gas, moisture, problem, tamper): alarms, raised on `on` and cleared on `off`.

## Development

Pure mapping logic is tested with `pytest` (no Home Assistant needed). CI runs hassfest and HACS validation.
