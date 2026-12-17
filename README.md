# Cumulocity Home Assistant Integration

A marketplace provided integration to connect any of your HA devices to Cumulocity.

## Status
Early development, not yet published to HACS. Phase 1 (Home Assistant to Cumulocity, read-only) is implemented. See [docs/SPECIFICATION.md](docs/SPECIFICATION.md).

In Phase 1 only uni-directional forwarding of selected Home Assistant devices to Cumulocity is implemented. Phase 2 (Cumulocity to Home Assistant, including operations) is planned.

## Installation

### With HACS (custom repository)

[![Open your Home Assistant instance and open this repository in HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=switschel&repository=cumulocity-home-assistant-integration&category=integration)

1. In Home Assistant, open **HACS** > **Custom repositories** (three-dot menu).
2. Add `https://github.com/switschel/cumulocity-home-assistant-integration` with type **Integration**.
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

Selection is per device. Labels on individual entities are ignored. Changes to labels apply immediately.

The Cumulocity user needs permission to create devices, plus create/update on inventory, measurements, events, and alarms.

## What is sent

- Numeric sensors: measurements, plus the latest value in the `c8y_HomeAssistantState` fragment.
- Non-numeric sensors and binary sensors: events, plus the latest state in the same fragment.
- Safety binary sensors (smoke, gas, moisture, problem, tamper): alarms, raised on `on` and cleared on `off`.

## Development

Pure mapping logic is tested with `pytest` (no Home Assistant needed). CI runs hassfest and HACS validation.
