"""Constants for the Cumulocity integration."""

from __future__ import annotations

DOMAIN = "cumulocity"

CONF_TENANT = "tenant"

# Options
CONF_DEVICES = "devices"
CONF_LABEL = "label"
CONF_MIN_INTERVAL = "min_interval"
CONF_DEADBAND = "deadband"
CONF_ALARMS = "alarms"

DEFAULT_MIN_INTERVAL = 10  # seconds, applies to numeric measurements
DEFAULT_DEADBAND = 0.0
DEFAULT_ALARMS = True

FORWARDED_DOMAINS = ("sensor", "binary_sensor")

# Cumulocity identifiers
EXTERNAL_ID_TYPE = "c8y_HomeAssistant"
DEVICE_TYPE = "c8y_HomeAssistantDevice"
MEASUREMENT_TYPE = "c8y_HomeAssistantMeasurement"
SENSOR_EVENT_TYPE = "c8y_HomeAssistantSensorState"
BINARY_EVENT_TYPE = "c8y_HomeAssistantBinaryState"
ALARM_TYPE_PREFIX = "c8y_HomeAssistant_"
STATE_FRAGMENT = "c8y_HomeAssistantState"
INFO_FRAGMENT = "c8y_HomeAssistant"

# binary_sensor device classes that raise alarms (when enabled)
ALARM_DEVICE_CLASSES = ("smoke", "gas", "moisture", "problem", "tamper")

# sensor device classes that are never numeric measurements
NON_NUMERIC_DEVICE_CLASSES = ("timestamp", "date", "enum")

FLUSH_INTERVAL = 10  # seconds
MEASUREMENT_BATCH_SIZE = 500
MAX_BUFFER = 10_000
STORAGE_VERSION = 1
SAVE_DELAY = 30
