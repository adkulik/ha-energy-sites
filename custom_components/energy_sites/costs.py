"""Pure cost arithmetic, free of Home Assistant state."""

import calendar
from datetime import datetime, timedelta, tzinfo

from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.util.unit_conversion import EnergyConverter, VolumeConverter

ENERGY_UNITS: set[str] = {str(unit) for unit in UnitOfEnergy}
VOLUME_UNITS: set[str] = {
    str(unit)
    for unit in (
        UnitOfVolume.CUBIC_METERS,
        UnitOfVolume.CUBIC_FEET,
        UnitOfVolume.CENTUM_CUBIC_FEET,
        UnitOfVolume.MILLE_CUBIC_FEET,
        UnitOfVolume.LITERS,
        UnitOfVolume.GALLONS,
    )
}
METRIC_VOLUME = {str(UnitOfVolume.CUBIC_METERS), str(UnitOfVolume.LITERS)}


def billing_unit(meter_unit: str) -> str:
    """Return the unit a plain price refers to: kWh, m³, or the imperial unit."""
    if meter_unit in ENERGY_UNITS:
        return str(UnitOfEnergy.KILO_WATT_HOUR)
    if meter_unit in METRIC_VOLUME:
        return str(UnitOfVolume.CUBIC_METERS)
    return meter_unit


def convert_amount(amount: float, from_unit: str, to_unit: str) -> float | None:
    """Convert an amount, or return None when the units do not match."""
    if from_unit == to_unit:
        return amount
    if from_unit in ENERGY_UNITS and to_unit in ENERGY_UNITS:
        return EnergyConverter.convert(amount, from_unit, to_unit)
    if from_unit in VOLUME_UNITS and to_unit in VOLUME_UNITS:
        return VolumeConverter.convert(amount, from_unit, to_unit)
    return None


def price_denominator(price_unit: str | None) -> str | None:
    """Return the unit after the last slash of a price unit such as EUR/MWh."""
    if not price_unit or "/" not in price_unit:
        return None
    unit = price_unit.rsplit("/", 1)[1].strip()
    return unit if unit in ENERGY_UNITS or unit in VOLUME_UNITS else None


def energy_delta(last: float, new: float, *, increasing: bool, reset: bool) -> float:
    """Return what a meter counted between two readings.

    A total_increasing meter that drops by more than 10% was reset or replaced,
    as in Home Assistant's own statistics. Smaller dips are corrections.
    """
    if reset or (increasing and new < 0.9 * last):
        return new
    return new - last


def fixed_cost_between(
    monthly: float, start: datetime, end: datetime, tz: tzinfo
) -> float:
    """Return the share of a monthly fee that falls between two moments."""
    if not monthly or end.timestamp() <= start.timestamp():
        return 0.0
    total = 0.0
    cursor = start.astimezone(tz)
    finish = end.astimezone(tz)
    while cursor.timestamp() < finish.timestamp():
        month_start = cursor.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        days = calendar.monthrange(month_start.year, month_start.month)[1]
        month_end = (month_start + timedelta(days=days)).replace(hour=0)
        length = month_end.timestamp() - month_start.timestamp()
        step_end = min(finish.timestamp(), month_end.timestamp())
        total += monthly * (step_end - cursor.timestamp()) / length
        cursor = datetime.fromtimestamp(step_end, tz)
    return total
