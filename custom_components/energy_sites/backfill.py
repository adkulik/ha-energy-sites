"""Calculate past costs from the hourly statistics of a meter."""

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_import_statistics,
    get_last_short_term_statistics,
    get_metadata,
    statistics_during_period,
)
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .costs import billing_unit, convert_amount, fixed_cost_between, price_denominator

_LOGGER = logging.getLogger(__name__)
HOUR = timedelta(hours=1)
EPOCH = datetime(1970, 1, 1, tzinfo=dt_util.UTC)


@dataclass(frozen=True, slots=True)
class BackfillRequest:
    """What to calculate."""

    start: str
    energy_stat: str | None
    price: float | None
    price_entity: str | None
    fixed_monthly: float


def _hourly_costs(
    hass: HomeAssistant, request: BackfillRequest, start: datetime, end: datetime
) -> tuple[dict[float, float], set[float]] | None:
    """Return the cost per hour, and the hours known from the meter itself."""
    costs: dict[float, float] = {}
    tz = dt_util.get_default_time_zone()
    if request.fixed_monthly:
        hour = start
        while hour < end:
            costs[hour.timestamp()] = fixed_cost_between(
                request.fixed_monthly, hour, hour + HOUR, tz
            )
            hour += HOUR
    if not request.energy_stat:
        return costs, set(costs)
    known: set[float] = set()

    ids = {request.energy_stat}
    if request.price_entity:
        ids.add(request.price_entity)
    metadata = get_metadata(hass, statistic_ids=ids)
    if request.energy_stat not in metadata:
        return None
    unit = metadata[request.energy_stat][1]["unit_of_measurement"]
    if unit is None or convert_amount(1, unit, billing_unit(unit)) is None:
        return None

    prices: dict[float, float] = {}
    factor = 1.0
    if request.price_entity:
        if request.price_entity not in metadata:
            return None
        price_unit = metadata[request.price_entity][1]["unit_of_measurement"]
        if per := price_denominator(price_unit):
            converted = convert_amount(1, billing_unit(unit), per)
            if converted is None:
                return None
            factor = converted
        for row in statistics_during_period(
            hass, start, end, {request.price_entity}, "hour", None, {"mean"}
        ).get(request.price_entity, []):
            if row.get("mean") is not None:
                prices[row["start"]] = row["mean"]

    price = request.price
    # Without conversion the rows are in the display unit, so ask for the
    # stored one explicitly
    unit_class = metadata[request.energy_stat][1].get("unit_class")
    units = {unit_class: unit} if unit_class else None
    for row in statistics_during_period(
        hass, start, end, {request.energy_stat}, "hour", units, {"change"}
    ).get(request.energy_stat, []):
        change = row.get("change")
        if request.price_entity:
            # The last known price holds until the next one
            price = prices.get(row["start"], price)
        if change is None or price is None:
            continue
        amount = convert_amount(change, unit, billing_unit(unit)) or 0.0
        costs[row["start"]] = costs.get(row["start"], 0.0) + amount * price * factor
        known.add(row["start"])
    return costs, known


@dataclass(frozen=True, slots=True)
class BackfillResult:
    """Rows to write, and how far the live rows after them must move."""

    rows: list[StatisticData]
    adjustment: float


def _calculate(
    hass: HomeAssistant, statistic_id: str, request: BackfillRequest, since: datetime
) -> BackfillResult | None:
    """Continue the running total from the hours before the range."""
    day = date.fromisoformat(request.start)
    start = dt_util.as_utc(dt_util.start_of_local_day(day)).replace(
        minute=0, second=0, microsecond=0
    )
    if start >= since:
        return BackfillResult([], 0.0)
    if (calculated := _hourly_costs(hass, request, start, since)) is None:
        return None
    costs, known = calculated
    existing = statistics_during_period(
        hass, EPOCH, since, {statistic_id}, "hour", None, {"sum", "change"}
    ).get(statistic_id, [])
    for row in existing:
        # A replaced meter has no history of its own: keep what is there
        if row["start"] not in known and row.get("change") is not None:
            costs[row["start"]] = row["change"]
    earlier = [
        row["sum"]
        for row in existing
        if row["start"] < start.timestamp() and row.get("sum") is not None
    ]
    previous_end = next(
        (row["sum"] for row in reversed(existing) if row.get("sum") is not None), 0.0
    )
    running = earlier[-1] if earlier else 0.0
    rows: list[StatisticData] = []
    hour = start
    # Every hour gets a row, to replace all of an earlier calculation
    while hour < since:
        running += costs.get(hour.timestamp(), 0.0)
        rows.append(StatisticData(start=hour, state=running, sum=running))
        hour += HOUR
    return BackfillResult(rows, running - previous_end)


async def async_has_rows_before(
    hass: HomeAssistant, statistic_id: str, moment: datetime
) -> bool:
    """Return True if the sensor already has a history before a moment."""
    rows = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        EPOCH,
        moment,
        {statistic_id},
        "month",
        None,
        {"sum"},
    )
    return bool(rows.get(statistic_id))


async def async_live_started(hass: HomeAssistant, statistic_id: str) -> bool:
    """Return True once the recorder keeps a running total of the sensor."""
    last = await get_instance(hass).async_add_executor_job(
        get_last_short_term_statistics, hass, 1, statistic_id, False, {"sum"}
    )
    return bool(last.get(statistic_id))


async def async_backfill(
    hass: HomeAssistant,
    statistic_id: str,
    currency: str,
    request: BackfillRequest,
    since: datetime,
) -> bool:
    """Write the past costs. Return False when they could not be calculated."""
    result = await get_instance(hass).async_add_executor_job(
        _calculate, hass, statistic_id, request, since
    )
    if result is None:
        _LOGGER.warning(
            "Past costs of %s were not calculated: no usable statistics", statistic_id
        )
        return False
    if result.rows:
        async_import_statistics(
            hass,
            StatisticMetaData(
                mean_type=StatisticMeanType.NONE,
                has_sum=True,
                name=None,
                source="recorder",
                statistic_id=statistic_id,
                unit_class=None,
                unit_of_measurement=currency,
            ),
            result.rows,
        )
        get_instance(hass).async_adjust_statistics(
            statistic_id, since, result.adjustment, currency
        )
        _LOGGER.info(
            "Calculated past costs of %s for %s hours", statistic_id, len(result.rows)
        )
    return True
