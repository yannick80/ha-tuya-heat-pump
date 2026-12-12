"""Constants."""

from __future__ import annotations

DOMAIN = "tuya_heat_pump"

CONF_DEVICE_ID = "device_id"
CONF_LOCAL_KEY = "local_key"
CONF_PROTOCOL = "protocol"
CONF_ACCESS_ID = "access_id"
CONF_ACCESS_SECRET = "access_secret"
CONF_REGION = "region"

# options
CONF_PRICE = "price"
CONF_PRICE_ENTITY = "price_entity"
CONF_SHORT_RUN = "short_run_minutes"
CONF_STARTS_PER_HOUR = "starts_per_hour"
CONF_LIMITS = {
    # setpoint key: (min option, max option, default min, default max)
    "dhw_setpoint": ("dhw_min", "dhw_max", 30, 60),
    "heating_setpoint": ("heating_min", "heating_max", 20, 55),
    "cooling_setpoint": ("cooling_min", "cooling_max", 7, 25),
}
DEFAULT_SHORT_RUN = 10
DEFAULT_STARTS_PER_HOUR = 3

PROTOCOL_VERSION = "3.4"
STORAGE_VERSION = 1
SETUP_TIMEOUT = 20.0

COP_WARMUP_SECONDS = 120  # no COP in the first minutes after a start
COP_MIN_HEAT_KW = 0.3  # no COP below this heat output
OFFLINE_REPAIR_MINUTES = 30
COP_MAX = 8  # above: the power has fallen before the heat (compressor stopping)
MIN_DHW_RUN_SECONDS = 180  # shorter: the valve swings to the tank for up to a minute before a compressor stop
PLAUSIBLE_TEMPERATURE = (-40, 90)  # °C; outside: repair issue
EVENT_DHW_CHARGE = "dhw_charge"
EVENT_DEFROST = "defrost"
