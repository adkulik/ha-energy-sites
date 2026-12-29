"""Past costs, with a real recorder."""

from datetime import timedelta

import pytest
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import (
    async_import_statistics,
    statistics_during_period,
)
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.energy_sites.backfill import BackfillRequest, async_backfill

COST = "sensor.cost"


def importer(hass, statistic_id, unit, rows, mean=False, unit_class="energy"):
    async_import_statistics(
        hass,
        {
            "mean_type": StatisticMeanType.ARITHMETIC
            if mean
            else StatisticMeanType.NONE,
            "has_sum": not mean,
            "name": None,
            "source": "recorder",
            "statistic_id": statistic_id,
            "unit_class": unit_class,
            "unit_of_measurement": unit,
        },
        rows,
    )


async def changes(hass, start, end):
    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, start, end, {COST}, "hour", None, {"change"}
    )
    return [round(row["change"], 6) for row in result.get(COST, [])]


@pytest.fixture
async def past(hass, recorder_mock):
    """48 hours of 1 kWh, stored in Wh, and 3 live hours of cost 7."""
    await hass.config.async_set_time_zone("UTC")
    since = dt_util.utcnow().replace(minute=0, second=0, microsecond=0) - timedelta(
        hours=3
    )
    day = dt_util.start_of_local_day(since) - timedelta(days=2)
    hours = int((since - day).total_seconds() // 3600)
    importer(
        hass,
        "sensor.m",
        "Wh",
        [
            {
                "start": day + timedelta(hours=i),
                "state": 1000 * (i + 1),
                "sum": 1000 * (i + 1),
            }
            for i in range(hours + 3)
        ],
    )
    importer(
        hass,
        COST,
        "EUR",
        [
            {
                "start": since + timedelta(hours=i),
                "state": 7 * (i + 1),
                "sum": 7 * (i + 1),
            }
            for i in range(3)
        ],
        unit_class=None,
    )
    await async_wait_recording_done(hass)
    return day, since, hours


def request(day, **kwargs):
    values = {
        "energy_stat": "sensor.m",
        "price": 2,
        "price_entity": None,
        "fixed_monthly": 0,
    }
    return BackfillRequest(start=day.date().isoformat(), **(values | kwargs))


async def test_backfill_joins_live(hass, past):
    day, since, hours = past
    assert await async_backfill(hass, COST, "EUR", request(day), since)
    await async_wait_recording_done(hass)
    assert await changes(hass, day, since + timedelta(hours=3)) == [2] * hours + [7] * 3


async def test_rerun_with_other_price_and_later_start(hass, past):
    day, since, hours = past
    await async_backfill(hass, COST, "EUR", request(day), since)
    await async_wait_recording_done(hass)
    later = day + timedelta(days=1)
    await async_backfill(hass, COST, "EUR", request(later, price=5), since)
    await async_wait_recording_done(hass)
    expected = [2] * 24 + [5] * (hours - 24) + [7] * 3
    assert await changes(hass, day, since + timedelta(hours=3)) == expected


async def test_price_sensor(hass, past):
    day, since, hours = past
    importer(
        hass,
        "sensor.p",
        "EUR/MWh",
        [
            {
                "start": day + timedelta(hours=i),
                "mean": 1000 if i < 5 else 3000,
                "min": 0,
                "max": 0,
            }
            for i in range(1, 10)
        ],
        mean=True,
        unit_class=None,
    )
    await async_wait_recording_done(hass)
    assert await async_backfill(
        hass, COST, "EUR", request(day, price=None, price_entity="sensor.p"), since
    )
    await async_wait_recording_done(hass)
    # No price yet in the first hour, and the last price holds at the end
    assert await changes(hass, day, since) == [0] + [1] * 4 + [3] * (hours - 5)


async def test_unknown_meter_changes_nothing(hass, past):
    day, since, _ = past
    assert not await async_backfill(
        hass, COST, "EUR", request(day, energy_stat="sensor.gone"), since
    )
    await async_wait_recording_done(hass)
    assert await changes(hass, day, since + timedelta(hours=3)) == [7] * 3


async def test_fee_only(hass, past):
    day, since, hours = past
    assert await async_backfill(
        hass,
        COST,
        "EUR",
        request(day, energy_stat=None, price=None, fixed_monthly=744),
        since,
    )
    await async_wait_recording_done(hass)
    result = await changes(hass, day, since)
    assert len(result) == hours
    assert all(1 <= value < 1.12 for value in result)


async def test_replaced_meter_keeps_earlier_costs(hass, past):
    day, since, hours = past
    await async_backfill(hass, COST, "EUR", request(day), since)
    await async_wait_recording_done(hass)
    importer(
        hass,
        "sensor.new",
        "kWh",
        [{"start": since - timedelta(hours=1), "state": 1, "sum": 1}],
    )
    await async_wait_recording_done(hass)
    await async_backfill(
        hass, COST, "EUR", request(day, energy_stat="sensor.new", price=9), since
    )
    await async_wait_recording_done(hass)
    expected = [2] * (hours - 1) + [9] + [7] * 3
    assert await changes(hass, day, since + timedelta(hours=3)) == expected
