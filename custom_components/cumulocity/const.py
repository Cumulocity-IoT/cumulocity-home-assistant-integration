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
CONF_CONTROL = "control"
CONF_CONTROL_SENSITIVE = "control_sensitive"
CONF_POLL_INTERVAL = "poll_interval"
CONF_PARAMETERS = "parameters"

DEFAULT_MIN_INTERVAL = 10  # seconds, applies to numeric measurements
DEFAULT_DEADBAND = 0.0
DEFAULT_ALARMS = True
DEFAULT_CONTROL = True
DEFAULT_CONTROL_SENSITIVE = False  # locks and alarm panels
DEFAULT_POLL_INTERVAL = 5  # seconds
DEFAULT_PARAMETERS = True  # expose controls on the Parameters tab (needs DTM)

# Domains with the Phase 1 mapping. Every other domain uses the control mapping.
SENSOR_DOMAINS = ("sensor", "binary_sensor")

# Cumulocity identifiers
EXTERNAL_ID_TYPE = "c8y_HomeAssistant"
DEVICE_TYPE = "c8y_HomeAssistantDevice"
MEASUREMENT_TYPE = "c8y_HomeAssistantMeasurement"
SENSOR_EVENT_TYPE = "c8y_HomeAssistantSensorState"
BINARY_EVENT_TYPE = "c8y_HomeAssistantBinaryState"
ALARM_TYPE_PREFIX = "c8y_HomeAssistant_"
CONTROL_EVENT_TYPE = "c8y_HomeAssistantControlState"
ENTITY_EVENT_TYPE = "c8y_HomeAssistantEntityState"
# Cumulocity replaces a top-level fragment on update, so every entity gets its own
# root-level fragments: STATE_FRAGMENT_PREFIX + key and CONTROL_FRAGMENT_PREFIX + key.
STATE_FRAGMENT_PREFIX = "c8y_HomeAssistantState_"
CONTROL_FRAGMENT_PREFIX = "c8y_HomeAssistantControl_"
LEGACY_STATE_FRAGMENT = "c8y_HomeAssistantState"  # Phase 1, removed on upgrade
SUPPORTED_OPERATIONS = "c8y_SupportedOperations"
# Cumulocity only accepts operations for devices that are agents.
AGENT_FRAGMENT = "com_cumulocity_model_Agent"
OPERATION_FRAGMENT = "c8y_HomeAssistantServiceCall"
OPERATION_MAX_AGE = 300  # seconds, older pending operations are failed, not executed
SERVICE_TIMEOUT = 30  # seconds
SNAPSHOT_EVENT_TYPE = "c8y_HomeAssistantSnapshot"
RESULT_FRAGMENT = "c8y_HomeAssistantResult"  # on the operation: {"event_id": ...}
MAX_SNAPSHOT_BYTES = 10_000_000
INFO_FRAGMENT = "c8y_HomeAssistant"

# Device parameters (Parameters tab). One object parameter per controllable entity,
# stored on the managed object under PARAMETER_PREFIX + entity key. The platform
# copies the values of c8y_ParameterUpdate events (newest event time wins) onto it.
PARAMETER_UPDATE = "c8y_ParameterUpdate"  # operation and event type
PARAMETER_MARKER_PREFIX = "c8y_ParameterUpdate_"  # empty marker + parameter name
PARAMETER_PREFIX = "ha_"
PARAMETER_CONTEXTS = ["asset", "event", "operation"]

# binary_sensor device classes that raise alarms (when enabled)
ALARM_DEVICE_CLASSES = ("smoke", "gas", "moisture", "problem", "tamper")

# sensor device classes that are never numeric measurements
NON_NUMERIC_DEVICE_CLASSES = ("timestamp", "date", "enum")

FLUSH_INTERVAL = 10  # seconds
MEASUREMENT_BATCH_SIZE = 500
MAX_BUFFER = 10_000
STORAGE_VERSION = 1
SAVE_DELAY = 30
