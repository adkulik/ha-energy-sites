"""Constants for Energy Sites."""

from typing import Final

DOMAIN: Final = "energy_sites"
VERSION: Final = "1.0.0"

CONF_ICON: Final = "icon"
CONF_SIDEBAR: Final = "show_in_sidebar"
CONF_URL_PATH: Final = "url_path"
DEFAULT_ICON: Final = "mdi:home-lightning-bolt"

SUBENTRY_GRID: Final = "grid"
SUBENTRY_SOLAR: Final = "solar"
SUBENTRY_BATTERY: Final = "battery"
SUBENTRY_GAS: Final = "gas"
SUBENTRY_WATER: Final = "water"
SUBENTRY_DEVICE: Final = "device"

CONF_NAME: Final = "name"
CONF_IMPORT: Final = "stat_energy_from"
CONF_EXPORT: Final = "stat_energy_to"
CONF_POWER: Final = "stat_rate"
CONF_SOC: Final = "stat_soc"
CONF_FORECAST: Final = "config_entry_solar_forecast"
CONF_DEVICE_KIND: Final = "kind"
CONF_CONSUMPTION: Final = "stat_consumption"
CONF_UPSTREAM: Final = "included_in_stat"

CONF_PRICE: Final = "price"
CONF_PRICE_ENTITY: Final = "price_entity"
CONF_COST_STAT: Final = "stat_cost"
CONF_EXPORT_PRICE: Final = "export_price"
CONF_EXPORT_PRICE_ENTITY: Final = "export_price_entity"
CONF_COMPENSATION_STAT: Final = "stat_compensation"
CONF_FIXED_MONTHLY: Final = "fixed_monthly_cost"
CONF_BACKFILL_FROM: Final = "backfill_from"

KIND_ELECTRICITY: Final = "electricity"
KIND_GAS: Final = "gas"
KIND_WATER: Final = "water"

FLOW_COST: Final = "cost"
FLOW_COMPENSATION: Final = "compensation"

ISSUE_FRONTEND: Final = "frontend_incompatible"
STATIC_URL: Final = "/energy_sites_static"
