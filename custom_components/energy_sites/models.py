"""Turn a site (config entry with subentries) into Energy preferences."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry

from .const import (
    CONF_COMPENSATION_STAT,
    CONF_CONSUMPTION,
    CONF_COST_STAT,
    CONF_DEVICE_KIND,
    CONF_EXPORT,
    CONF_EXPORT_PRICE,
    CONF_EXPORT_PRICE_ENTITY,
    CONF_FIXED_MONTHLY,
    CONF_FORECAST,
    CONF_IMPORT,
    CONF_NAME,
    CONF_POWER,
    CONF_PRICE,
    CONF_PRICE_ENTITY,
    CONF_SOC,
    CONF_UPSTREAM,
    FLOW_COMPENSATION,
    FLOW_COST,
    KIND_ELECTRICITY,
    KIND_GAS,
    KIND_WATER,
    SUBENTRY_BATTERY,
    SUBENTRY_DEVICE,
    SUBENTRY_GAS,
    SUBENTRY_GRID,
    SUBENTRY_SOLAR,
    SUBENTRY_WATER,
)

DEVICE_LISTS = {
    KIND_ELECTRICITY: "device_consumption",
    KIND_GAS: "device_consumption_gas",
    KIND_WATER: "device_consumption_water",
}


@dataclass(frozen=True, slots=True)
class CostSpec:
    """What one cost sensor has to calculate."""

    subentry_id: str
    flow: str
    energy_stat: str | None
    price: float | None
    price_entity: str | None
    fixed_monthly: float
    name: str


@dataclass(slots=True)
class SiteData:
    """Runtime data of a site."""

    # (subentry_id, flow) -> entity_id of our cost sensor
    cost_entities: dict[tuple[str, str], str] = field(default_factory=dict)


type SiteConfigEntry = ConfigEntry[SiteData]


def collection_key(entry: ConfigEntry) -> str:
    """Return the energy collection key of a site."""
    return f"energy_site_{entry.entry_id.lower()}"


def cost_specs(subentry: ConfigSubentry) -> list[CostSpec]:
    """Return the cost sensors a source needs."""
    if subentry.subentry_type not in (SUBENTRY_GRID, SUBENTRY_GAS, SUBENTRY_WATER):
        return []
    data = subentry.data
    specs: list[CostSpec] = []

    def add(
        flow: str,
        stat_key: str,
        own_stat_key: str,
        price_key: str,
        entity_key: str,
        fixed: float,
    ) -> None:
        if data.get(own_stat_key):
            return
        energy_stat = data.get(stat_key)
        price = data.get(price_key)
        price_entity = data.get(entity_key)
        priced = bool(energy_stat) and (price is not None or bool(price_entity))
        if not priced and not fixed:
            return
        specs.append(
            CostSpec(
                subentry.subentry_id,
                flow,
                energy_stat if priced else None,
                None if price_entity else price,
                price_entity or None,
                fixed,
                subentry.title,
            )
        )

    add(
        FLOW_COST,
        CONF_IMPORT,
        CONF_COST_STAT,
        CONF_PRICE,
        CONF_PRICE_ENTITY,
        float(data.get(CONF_FIXED_MONTHLY) or 0),
    )
    if subentry.subentry_type == SUBENTRY_GRID:
        add(
            FLOW_COMPENSATION,
            CONF_EXPORT,
            CONF_COMPENSATION_STAT,
            CONF_EXPORT_PRICE,
            CONF_EXPORT_PRICE_ENTITY,
            0.0,
        )
    return specs


def _optional(data: Mapping[str, Any], *keys: str) -> dict[str, Any]:
    return {key: data[key] for key in keys if data.get(key) not in (None, "")}


def build_prefs(
    subentries: list[ConfigSubentry],
    cost_entities: Mapping[tuple[str, str], str],
) -> dict[str, Any]:
    """Build the preferences Home Assistant's energy pages understand."""
    prefs: dict[str, Any] = {
        "energy_sources": [],
        "device_consumption": [],
        "device_consumption_water": [],
        "device_consumption_gas": [],
    }
    sources: list[dict[str, Any]] = prefs["energy_sources"]

    for subentry in subentries:
        data = subentry.data
        name = _optional(data, CONF_NAME)
        cost = data.get(CONF_COST_STAT) or cost_entities.get(
            (subentry.subentry_id, FLOW_COST)
        )
        if subentry.subentry_type == SUBENTRY_GRID:
            compensation = data.get(CONF_COMPENSATION_STAT) or cost_entities.get(
                (subentry.subentry_id, FLOW_COMPENSATION)
            )
            sources.append(
                {
                    "type": "grid",
                    "stat_energy_from": data.get(CONF_IMPORT),
                    "stat_energy_to": data.get(CONF_EXPORT),
                    "stat_cost": cost,
                    "entity_energy_price": None,
                    "number_energy_price": None,
                    "stat_compensation": compensation,
                    "entity_energy_price_export": None,
                    "number_energy_price_export": None,
                    "cost_adjustment_day": 0,
                    **_optional(data, CONF_POWER),
                    **name,
                }
            )
        elif subentry.subentry_type == SUBENTRY_SOLAR:
            sources.append(
                {
                    "type": "solar",
                    "stat_energy_from": data[CONF_IMPORT],
                    "config_entry_solar_forecast": data.get(CONF_FORECAST) or None,
                    **_optional(data, CONF_POWER),
                    **name,
                }
            )
        elif subentry.subentry_type == SUBENTRY_BATTERY:
            sources.append(
                {
                    "type": "battery",
                    "stat_energy_from": data[CONF_IMPORT],
                    "stat_energy_to": data[CONF_EXPORT],
                    **_optional(data, CONF_POWER, CONF_SOC),
                    **name,
                }
            )
        elif subentry.subentry_type in (SUBENTRY_GAS, SUBENTRY_WATER):
            sources.append(
                {
                    "type": subentry.subentry_type,
                    "stat_energy_from": data[CONF_IMPORT],
                    "stat_cost": cost,
                    "entity_energy_price": None,
                    "number_energy_price": None,
                    **_optional(data, CONF_POWER),
                    **name,
                }
            )
        elif subentry.subentry_type == SUBENTRY_DEVICE:
            prefs[DEVICE_LISTS[data[CONF_DEVICE_KIND]]].append(
                {
                    "stat_consumption": data[CONF_CONSUMPTION],
                    **_optional(data, CONF_POWER, CONF_UPSTREAM),
                    **name,
                }
            )
    # An upstream device that is not part of this site would hide the device
    for key in DEVICE_LISTS.values():
        known = {device["stat_consumption"] for device in prefs[key]}
        for device in prefs[key]:
            if device.get("included_in_stat") not in known:
                device.pop("included_in_stat", None)
    return prefs


def fixed_costs(subentries: list[ConfigSubentry]) -> dict[str, float]:
    """Return the monthly fixed cost per cost-carrying source, for the statement."""
    return {
        subentry.data[CONF_IMPORT]: float(subentry.data[CONF_FIXED_MONTHLY])
        for subentry in subentries
        if subentry.data.get(CONF_FIXED_MONTHLY)
        and subentry.data.get(CONF_IMPORT)
        and not subentry.data.get(CONF_COST_STAT)
    }
