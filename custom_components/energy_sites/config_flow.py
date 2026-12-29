"""Config flow for Energy Sites."""

from collections.abc import Mapping
from datetime import date
from typing import Any

import voluptuous as vol
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import get_metadata
from homeassistant.config_entries import (
    SOURCE_USER,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import callback, valid_entity_id
from homeassistant.helpers import selector
from homeassistant.util import dt as dt_util

from .const import (
    CONF_BACKFILL_FROM,
    CONF_COMPENSATION_STAT,
    CONF_CONSUMPTION,
    CONF_COST_STAT,
    CONF_DEVICE_KIND,
    CONF_EXPORT,
    CONF_EXPORT_PRICE,
    CONF_EXPORT_PRICE_ENTITY,
    CONF_FIXED_MONTHLY,
    CONF_FORECAST,
    CONF_ICON,
    CONF_IMPORT,
    CONF_NAME,
    CONF_POWER,
    CONF_PRICE,
    CONF_PRICE_ENTITY,
    CONF_SIDEBAR,
    CONF_SOC,
    CONF_UPSTREAM,
    CONF_URL_PATH,
    DEFAULT_ICON,
    DOMAIN,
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
from .costs import (
    ENERGY_UNITS,
    VOLUME_UNITS,
    billing_unit,
    convert_amount,
    price_denominator,
)
from .dashboard import async_free_url_path
from .forecast import async_forecast_entries
from .models import collection_key

STATISTIC = selector.StatisticSelector()
NAME = selector.TextSelector()
PRICE = selector.NumberSelector(
    selector.NumberSelectorConfig(
        min=-100000, max=100000, step="any", mode=selector.NumberSelectorMode.BOX
    )
)
FEE = selector.NumberSelector(
    selector.NumberSelectorConfig(
        min=0, max=1000000, step="any", mode=selector.NumberSelectorMode.BOX
    )
)
PRICE_ENTITY = selector.EntitySelector(
    selector.EntitySelectorConfig(domain=["sensor", "input_number", "number"])
)
SOC = selector.EntitySelector(
    selector.EntitySelectorConfig(domain="sensor", device_class="battery")
)
SITE_SCHEMA = {
    vol.Required(CONF_ICON, default=DEFAULT_ICON): selector.IconSelector(),
    vol.Required(CONF_SIDEBAR, default=True): selector.BooleanSelector(),
}


class EnergySitesConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a site."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the name of the site."""
        errors: dict[str, str] = {}
        if user_input is not None:
            name = user_input[CONF_NAME].strip()
            if not name:
                errors[CONF_NAME] = "name_required"
            else:
                return self.async_create_entry(
                    title=name,
                    data={CONF_URL_PATH: async_free_url_path(self.hass, name)},
                    options={
                        CONF_ICON: user_input[CONF_ICON],
                        CONF_SIDEBAR: user_input[CONF_SIDEBAR],
                    },
                )
        schema = vol.Schema({vol.Required(CONF_NAME): NAME, **SITE_SCHEMA})
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return EnergySitesOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return the meters a site can have."""
        return {
            SUBENTRY_GRID: GridFlow,
            SUBENTRY_SOLAR: SolarFlow,
            SUBENTRY_BATTERY: BatteryFlow,
            SUBENTRY_GAS: GasFlow,
            SUBENTRY_WATER: WaterFlow,
            SUBENTRY_DEVICE: DeviceFlow,
        }


class EnergySitesOptionsFlow(OptionsFlow):
    """Change how the dashboard appears."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema(SITE_SCHEMA), self.config_entry.options
            ),
            description_placeholders={"key": collection_key(self.config_entry)},
        )


class MeterFlow(ConfigSubentryFlow):
    """Shared behaviour of every meter form."""

    # Statistic fields and the units they may have
    energy_fields: Mapping[str, set[str]] = {}

    async def async_schema(self) -> vol.Schema:
        """Return the form."""
        raise NotImplementedError

    def extra_errors(self, data: dict[str, Any]) -> dict[str, str]:
        """Return errors that concern more than one field."""
        return {}

    def allowed_units(self, field: str, data: dict[str, Any]) -> set[str]:
        """Return the units a field accepts."""
        return self.energy_fields[field]

    def main_field(self) -> str:
        """Return the field that names the meter when no name is given."""
        return CONF_IMPORT

    async def _async_validate(self, data: dict[str, Any]) -> dict[str, str]:
        errors = self.extra_errors(data)
        ids = {data[field] for field in self.energy_fields if data.get(field)}
        price_entities = {
            data[key]
            for key in (CONF_PRICE_ENTITY, CONF_EXPORT_PRICE_ENTITY)
            if data.get(key)
        }
        metadata = await get_instance(self.hass).async_add_executor_job(
            lambda: get_metadata(self.hass, statistic_ids=ids | price_entities)
        )
        for field in self.energy_fields:
            if field in errors or not (statistic_id := data.get(field)):
                continue
            if statistic_id not in metadata:
                errors[field] = "no_statistics"
                continue
            meta = metadata[statistic_id][1]
            if not meta["has_sum"]:
                errors[field] = "not_a_meter"
            elif meta["unit_of_measurement"] not in self.allowed_units(field, data):
                errors[field] = "wrong_unit"
        for key, meter in (
            (CONF_PRICE_ENTITY, CONF_IMPORT),
            (CONF_EXPORT_PRICE_ENTITY, CONF_EXPORT),
        ):
            if not (entity := data.get(key)) or key in errors:
                continue
            state = self.hass.states.get(entity)
            per = price_denominator(
                state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if state else None
            )
            unit = (
                metadata[data[meter]][1]["unit_of_measurement"]
                if data.get(meter) in metadata
                else None
            )
            if per and unit and convert_amount(1, billing_unit(unit), per) is None:
                errors[key] = "price_wrong_unit"
            elif data.get(CONF_BACKFILL_FROM) and (
                entity not in metadata
                or metadata[entity][1]["mean_type"] is StatisticMeanType.NONE
            ):
                errors[key] = "price_no_history"
        for field in self.energy_fields:
            if (
                field != CONF_UPSTREAM
                and field not in errors
                and self._used(field, data)
            ):
                errors[field] = "already_used"
        return errors

    def _used(self, field: str, data: dict[str, Any]) -> bool:
        """Return True if the site already counts this meter in the same role."""
        own = None if self.source == SOURCE_USER else self._get_reconfigure_subentry()
        return bool(data.get(field)) and any(
            subentry.data.get(field) == data[field]
            for subentry in self._get_entry().subentries.values()
            if subentry.subentry_type == self._subentry_type
            and (own is None or subentry.subentry_id != own.subentry_id)
        )

    def _title(self, data: dict[str, Any]) -> str:
        if name := data.get(CONF_NAME):
            return str(name)
        statistic_id = data.get(self.main_field()) or data.get(CONF_EXPORT) or ""
        if state := self.hass.states.get(statistic_id):
            return state.name
        return statistic_id

    async def _async_form(
        self, step_id: str, user_input: dict[str, Any] | None, stored: Mapping[str, Any]
    ) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {
                key: value
                for key, value in user_input.items()
                if value not in (None, "", [])
            }
            errors = await self._async_validate(data)
            if not errors:
                title = self._title(data)
                if self.source == SOURCE_USER:
                    return self.async_create_entry(title=title, data=data)
                return self.async_update_and_abort(
                    self._get_entry(),
                    self._get_reconfigure_subentry(),
                    title=title,
                    data=data,
                )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                await self.async_schema(), user_input or stored
            ),
            errors=errors,
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a meter."""
        return await self._async_form("user", user_input, {})

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change a meter."""
        return await self._async_form(
            "reconfigure", user_input, self._get_reconfigure_subentry().data
        )


def _priced_errors(
    data: dict[str, Any], stat: str, price: str, entity: str, own: str
) -> dict[str, str]:
    errors: dict[str, str] = {}
    priced = data.get(price) is not None or data.get(entity)
    if data.get(price) is not None and data.get(entity):
        errors[entity] = "one_price"
    if data.get(own) and priced:
        errors[own] = "cost_or_price"
    if priced and not data.get(stat):
        errors[stat] = "meter_required"
    elif priced and not valid_entity_id(data[stat]):
        # Statistics without an entity have no live reading to price
        errors[stat] = "price_needs_entity"
    return errors


def _backfill_errors(data: dict[str, Any]) -> dict[str, str]:
    if not (start := data.get(CONF_BACKFILL_FROM)):
        return {}
    try:
        day = date.fromisoformat(start)
    except ValueError:
        return {CONF_BACKFILL_FROM: "invalid_date"}
    if day.year < dt_util.now().year - 20:
        return {CONF_BACKFILL_FROM: "invalid_date"}
    if day > dt_util.now().date():
        return {CONF_BACKFILL_FROM: "date_in_future"}
    if not any(
        data.get(key) is not None
        for key in (
            CONF_PRICE,
            CONF_PRICE_ENTITY,
            CONF_EXPORT_PRICE,
            CONF_EXPORT_PRICE_ENTITY,
            CONF_FIXED_MONTHLY,
        )
    ):
        return {CONF_BACKFILL_FROM: "backfill_needs_price"}
    return {}


def _cost_fields() -> dict[Any, Any]:
    return {
        vol.Optional(CONF_PRICE): PRICE,
        vol.Optional(CONF_PRICE_ENTITY): PRICE_ENTITY,
        vol.Optional(CONF_COST_STAT): STATISTIC,
        vol.Optional(CONF_FIXED_MONTHLY): FEE,
    }


class GridFlow(MeterFlow):
    """Grid connection."""

    energy_fields = {CONF_IMPORT: ENERGY_UNITS, CONF_EXPORT: ENERGY_UNITS}

    async def async_schema(self) -> vol.Schema:
        """Return the form."""
        return vol.Schema(
            {
                vol.Optional(CONF_IMPORT): STATISTIC,
                **_cost_fields(),
                vol.Optional(CONF_EXPORT): STATISTIC,
                vol.Optional(CONF_EXPORT_PRICE): PRICE,
                vol.Optional(CONF_EXPORT_PRICE_ENTITY): PRICE_ENTITY,
                vol.Optional(CONF_COMPENSATION_STAT): STATISTIC,
                vol.Optional(CONF_BACKFILL_FROM): selector.DateSelector(),
                vol.Optional(CONF_POWER): STATISTIC,
                vol.Optional(CONF_NAME): NAME,
            }
        )

    def extra_errors(self, data: dict[str, Any]) -> dict[str, str]:
        """Check prices."""
        if not data.get(CONF_IMPORT) and not data.get(CONF_EXPORT):
            return {CONF_IMPORT: "meter_required"}
        errors = _backfill_errors(data)
        errors |= _priced_errors(
            data, CONF_IMPORT, CONF_PRICE, CONF_PRICE_ENTITY, CONF_COST_STAT
        )
        errors |= _priced_errors(
            data,
            CONF_EXPORT,
            CONF_EXPORT_PRICE,
            CONF_EXPORT_PRICE_ENTITY,
            CONF_COMPENSATION_STAT,
        )
        if data.get(CONF_FIXED_MONTHLY):
            if not data.get(CONF_IMPORT):
                errors[CONF_IMPORT] = "meter_required"
            if data.get(CONF_COST_STAT):
                errors[CONF_COST_STAT] = "cost_or_price"
        return errors


class SolarFlow(MeterFlow):
    """Solar panels."""

    energy_fields = {CONF_IMPORT: ENERGY_UNITS}

    async def async_schema(self) -> vol.Schema:
        """Return the form."""
        fields: dict[Any, Any] = {vol.Required(CONF_IMPORT): STATISTIC}
        if forecasts := await async_forecast_entries(self.hass):
            fields[vol.Optional(CONF_FORECAST)] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    multiple=True,
                    options=[
                        selector.SelectOptionDict(value=entry_id, label=title)
                        for entry_id, title in forecasts.items()
                    ],
                )
            )
        fields[vol.Optional(CONF_POWER)] = STATISTIC
        fields[vol.Optional(CONF_NAME)] = NAME
        return vol.Schema(fields)


class BatteryFlow(MeterFlow):
    """Home battery."""

    energy_fields = {CONF_IMPORT: ENERGY_UNITS, CONF_EXPORT: ENERGY_UNITS}

    async def async_schema(self) -> vol.Schema:
        """Return the form."""
        return vol.Schema(
            {
                vol.Required(CONF_IMPORT): STATISTIC,
                vol.Required(CONF_EXPORT): STATISTIC,
                vol.Optional(CONF_POWER): STATISTIC,
                vol.Optional(CONF_SOC): SOC,
                vol.Optional(CONF_NAME): NAME,
            }
        )


class _UtilityFlow(MeterFlow):
    """Gas or water."""

    async def async_schema(self) -> vol.Schema:
        """Return the form."""
        return vol.Schema(
            {
                vol.Required(CONF_IMPORT): STATISTIC,
                **_cost_fields(),
                vol.Optional(CONF_BACKFILL_FROM): selector.DateSelector(),
                vol.Optional(CONF_POWER): STATISTIC,
                vol.Optional(CONF_NAME): NAME,
            }
        )

    def extra_errors(self, data: dict[str, Any]) -> dict[str, str]:
        """Check prices."""
        errors = _backfill_errors(data)
        errors |= _priced_errors(
            data, CONF_IMPORT, CONF_PRICE, CONF_PRICE_ENTITY, CONF_COST_STAT
        )
        if data.get(CONF_FIXED_MONTHLY) and data.get(CONF_COST_STAT):
            errors[CONF_COST_STAT] = "cost_or_price"
        return errors


class GasFlow(_UtilityFlow):
    """Gas meter."""

    energy_fields = {CONF_IMPORT: ENERGY_UNITS | VOLUME_UNITS}


class WaterFlow(_UtilityFlow):
    """Water meter."""

    energy_fields = {CONF_IMPORT: VOLUME_UNITS}


class DeviceFlow(MeterFlow):
    """Single consumer."""

    energy_fields = {
        CONF_CONSUMPTION: ENERGY_UNITS | VOLUME_UNITS,
        CONF_UPSTREAM: ENERGY_UNITS | VOLUME_UNITS,
    }

    def main_field(self) -> str:
        """Return the naming field."""
        return CONF_CONSUMPTION

    def allowed_units(self, field: str, data: dict[str, Any]) -> set[str]:
        """Return the units of the chosen kind."""
        return {
            KIND_ELECTRICITY: ENERGY_UNITS,
            KIND_GAS: ENERGY_UNITS | VOLUME_UNITS,
            KIND_WATER: VOLUME_UNITS,
        }[data[CONF_DEVICE_KIND]]

    def extra_errors(self, data: dict[str, Any]) -> dict[str, str]:
        """Check that a device is not its own upstream device."""
        if data.get(CONF_UPSTREAM) == data[CONF_CONSUMPTION]:
            return {CONF_UPSTREAM: "own_upstream"}
        return {}

    async def async_schema(self) -> vol.Schema:
        """Return the form."""
        return vol.Schema(
            {
                vol.Required(
                    CONF_DEVICE_KIND, default=KIND_ELECTRICITY
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=[KIND_ELECTRICITY, KIND_GAS, KIND_WATER],
                        translation_key="kind",
                    )
                ),
                vol.Required(CONF_CONSUMPTION): STATISTIC,
                vol.Optional(CONF_UPSTREAM): STATISTIC,
                vol.Optional(CONF_POWER): STATISTIC,
                vol.Optional(CONF_NAME): NAME,
            }
        )
