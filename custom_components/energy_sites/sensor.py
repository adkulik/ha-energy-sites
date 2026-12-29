"""Cost sensors of a site."""

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Self

from homeassistant.components.sensor import (
    ATTR_LAST_RESET,
    ATTR_STATE_CLASS,
    RestoreSensor,
    SensorDeviceClass,
    SensorExtraStoredData,
    SensorStateClass,
)
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from .backfill import (
    BackfillRequest,
    async_backfill,
    async_has_rows_before,
    async_live_started,
)
from .const import CONF_BACKFILL_FROM, DOMAIN
from .costs import (
    billing_unit,
    convert_amount,
    energy_delta,
    fixed_cost_between,
    price_denominator,
)
from .models import CostSpec, SiteConfigEntry, cost_specs
from .websocket import DATA_NOTIFIER

_LOGGER = logging.getLogger(__name__)
FEE_INTERVAL = timedelta(minutes=5)
BACKFILL_RETRY = timedelta(minutes=1)


def _number(state: State | None) -> float | None:
    """Return a usable number from a state."""
    if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    return value if value == value and abs(value) != float("inf") else None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SiteConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a cost sensor for every priced source."""
    for subentry in entry.subentries.values():
        sensors = [
            SiteCostSensor(entry, spec, subentry.data.get(CONF_BACKFILL_FROM))
            for spec in cost_specs(subentry)
        ]
        if not sensors:
            continue
        async_add_entities(sensors, config_subentry_id=subentry.subentry_id)


@dataclass
class CostStoredData(SensorExtraStoredData):
    """What a cost sensor must remember across restarts."""

    memory: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        """Return a dict."""
        return {**super().as_dict(), "memory": self.memory}

    @classmethod
    def from_dict(cls, restored: dict[str, Any]) -> Self | None:
        """Restore from a dict."""
        extra = SensorExtraStoredData.from_dict(restored)
        memory = restored.get("memory")
        if extra is None or not isinstance(memory, dict):
            return None
        return cls(extra.native_value, extra.native_unit_of_measurement, memory)


class SiteCostSensor(RestoreSensor):
    """Accumulate the cost of a meter, plus its share of a monthly fee."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL

    def __init__(
        self, entry: SiteConfigEntry, spec: CostSpec, backfill_from: str | None
    ) -> None:
        """Initialize."""
        self._entry = entry
        self._spec = spec
        self._backfill_from = backfill_from
        self._attr_unique_id = f"{spec.subentry_id}_{spec.flow}"
        self._attr_translation_key = spec.flow
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, spec.subentry_id)},
            name=f"{entry.title} {spec.name}",
            entry_type=DeviceEntryType.SERVICE,
        )
        self._attr_native_value = 0.0
        # stat: meter the reading belongs to, reading/unit/last_reset: last
        # reading that was priced, fee_until: fee charged up to here, since:
        # first
        # hour counted live, fee: monthly fee in force, backfill: request that was carried out
        self._memory: dict[str, Any] = {}

    @property
    def extra_restore_state_data(self) -> CostStoredData:
        """Return what to store."""
        return CostStoredData(
            self.native_value, self.native_unit_of_measurement, dict(self._memory)
        )

    async def async_added_to_hass(self) -> None:
        """Restore, then follow the meter."""
        await super().async_added_to_hass()
        self._attr_native_unit_of_measurement = self.hass.config.currency
        now = dt_util.utcnow()
        if (stored := await self.async_get_last_extra_data()) and (
            data := CostStoredData.from_dict(stored.as_dict())
        ):
            self._attr_native_value = float(data.native_value or 0)
            self._memory = dict(data.memory)
        currency = self.hass.config.currency
        if self._memory.setdefault("currency", currency) != currency:
            _LOGGER.warning(
                "%s starts at zero because the currency changed", self.entity_id
            )
            self._attr_native_value = 0.0
            self._memory.pop("started", None)
            self._memory["currency"] = currency
        # A total that starts at zero is a new cycle for the recorder. Without
        # this it would count the drop as a negative cost.
        self._memory.setdefault("started", now.isoformat())
        self._attr_last_reset = dt_util.parse_datetime(self._memory["started"])
        self._memory.setdefault(
            "since", now.replace(minute=0, second=0, microsecond=0).isoformat()
        )
        # Settle the time until now with the fee that was valid so far
        self._memory.setdefault("fee", 0.0)
        self._memory.setdefault("fee_until", now.isoformat())
        self._charge_fee(now)
        self._memory["fee"] = self._spec.fixed_monthly
        if self._memory.get("stat") != self._spec.energy_stat:
            # Another meter: its reading has nothing to do with the old one
            for key in ("reading", "unit", "last_reset"):
                self._memory.pop(key, None)
            self._memory["stat"] = self._spec.energy_stat

        self._entry.runtime_data.cost_entities[
            (self._spec.subentry_id, self._spec.flow)
        ] = self.entity_id
        # Also after a rename, which adds the sensor again
        self.hass.data[DATA_NOTIFIER].async_changed()

        if self._spec.energy_stat:
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, [self._spec.energy_stat], self._meter_changed
                )
            )
            self._count(self.hass.states.get(self._spec.energy_stat))
        if self._spec.fixed_monthly:
            self.async_on_remove(
                async_track_time_interval(self.hass, self._fee_due, FEE_INTERVAL)
            )
        if self._backfill_from:
            self.async_on_remove(async_at_started(self.hass, self._start_backfill))

    @callback
    def _meter_changed(self, event: Event[EventStateChangedData]) -> None:
        if self._count(event.data["new_state"]):
            self.async_write_ha_state()

    @callback
    def _fee_due(self, now: datetime) -> None:
        self._charge_fee(now)
        self.async_write_ha_state()

    @callback
    def _charge_fee(self, now: datetime) -> None:
        """Add the part of the monthly fee since the last time."""
        since = dt_util.parse_datetime(self._memory["fee_until"]) or now
        self._attr_native_value += fixed_cost_between(
            self._memory["fee"], since, now, dt_util.get_default_time_zone()
        )
        self._memory["fee_until"] = max(since, now).isoformat()

    def _price(self, unit: str) -> float | None:
        """Return the price per billing unit of this meter."""
        if not self._spec.price_entity:
            return self._spec.price
        state = self.hass.states.get(self._spec.price_entity)
        price = _number(state)
        if price is None or state is None:
            return None
        per = price_denominator(state.attributes.get(ATTR_UNIT_OF_MEASUREMENT))
        if per is None:
            return price
        amount = convert_amount(1, billing_unit(unit), per)
        return None if amount is None else price * amount

    @callback
    def _count(self, state: State | None) -> bool:
        """Price what the meter counted since the last priced reading."""
        reading = _number(state)
        if reading is None or state is None:
            return False
        unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        if unit is None or convert_amount(1, unit, billing_unit(unit)) is None:
            return False
        last_reset = state.attributes.get(ATTR_LAST_RESET)
        remembered: Mapping[str, Any] = {
            "reading": reading,
            "unit": unit,
            "last_reset": str(last_reset) if last_reset else None,
        }
        last = self._memory.get("reading")
        if last is not None:
            last = convert_amount(last, self._memory["unit"], unit)
        if last is None:
            self._memory.update(remembered)
            return True
        price = self._price(unit)
        if price is None:
            # Keep the old reading: the consumption is priced once a price is back
            return False
        delta = energy_delta(
            last,
            reading,
            increasing=state.attributes.get(ATTR_STATE_CLASS)
            == SensorStateClass.TOTAL_INCREASING,
            reset=remembered["last_reset"] != self._memory.get("last_reset"),
        )
        self._attr_native_value += (
            convert_amount(delta, unit, billing_unit(unit)) or 0.0
        ) * price
        self._memory.update(remembered)
        return True

    async def _start_backfill(self, _hass: HomeAssistant) -> None:
        """Price the past once per request."""
        request = BackfillRequest(
            start=str(self._backfill_from),
            energy_stat=self._spec.energy_stat,
            price=self._spec.price,
            price_entity=self._spec.price_entity,
            fixed_monthly=self._spec.fixed_monthly,
        )
        # Only another day asks for a new calculation. A new price or meter
        # must not rewrite costs that were right at the time.
        if self._memory.get("backfill") == request.start:
            return
        if not await async_live_started(self.hass, self.entity_id):
            # The past must connect to the first live total, so wait for it
            @callback
            def retry(_now: datetime) -> None:
                self._entry.async_create_background_task(
                    self.hass, self._start_backfill(self.hass), "energy_sites backfill"
                )

            self.async_on_remove(async_call_later(self.hass, BACKFILL_RETRY, retry))
            return
        since = dt_util.parse_datetime(self._memory["since"])
        if since is None:
            return
        # History from before this sensor's own memory belongs to an earlier
        # life of it, and may hold costs that were counted live
        relived = "backfill" not in self._memory and await async_has_rows_before(
            self.hass, self.entity_id, since
        )
        if not relived and not await async_backfill(
            self.hass, self.entity_id, self.hass.config.currency, request, since
        ):
            return
        self._memory["backfill"] = request.start
        self.async_write_ha_state()
