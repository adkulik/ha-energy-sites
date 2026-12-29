"""Live costs."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .conftest import site, subentry

KWH = {
    "unit_of_measurement": "kWh",
    "state_class": "total_increasing",
    "device_class": "energy",
}


async def setup(hass, entry):
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def cost(hass, entry, flow="cost"):
    ids = [eid for (_, f), eid in entry.runtime_data.cost_entities.items() if f == flow]
    return float(hass.states.get(ids[0]).state)


async def step(hass, entity, value, attributes=KWH):
    hass.states.async_set(entity, value, attributes)
    await hass.async_block_till_done()


async def test_fixed_price_and_reset(hass: HomeAssistant):
    hass.states.async_set("sensor.m", "100", KWH)
    entry = site(subentry("grid", stat_energy_from="sensor.m", price=50))
    await setup(hass, entry)
    assert cost(hass, entry) == 0
    await step(hass, "sensor.m", "102")
    assert cost(hass, entry) == 100
    await step(hass, "sensor.m", "unavailable")
    await step(hass, "sensor.m", "103")
    assert cost(hass, entry) == 150
    await step(hass, "sensor.m", "1")
    assert cost(hass, entry) == 200


async def test_price_missing_then_back(hass: HomeAssistant):
    hass.states.async_set("sensor.m", "10", KWH)
    hass.states.async_set("sensor.p", "unavailable")
    entry = site(subentry("grid", stat_energy_from="sensor.m", price_entity="sensor.p"))
    await setup(hass, entry)
    await step(hass, "sensor.m", "11")
    assert cost(hass, entry) == 0
    await step(hass, "sensor.p", "200", {"unit_of_measurement": "EUR/MWh"})
    await step(hass, "sensor.m", "12")
    assert cost(hass, entry) == pytest.approx(0.4)


async def test_meter_appears_late_and_wh(hass: HomeAssistant):
    entry = site(subentry("grid", stat_energy_from="sensor.m", price=2))
    await setup(hass, entry)
    attributes = {**KWH, "unit_of_measurement": "Wh"}
    await step(hass, "sensor.m", "5000", attributes)
    assert cost(hass, entry) == 0
    await step(hass, "sensor.m", "6000", attributes)
    assert cost(hass, entry) == 2
    await step(hass, "sensor.m", "7", KWH)
    assert cost(hass, entry) == 4


async def test_survives_reload_and_counts_the_gap(hass: HomeAssistant):
    hass.states.async_set("sensor.m", "100", KWH)
    entry = site(
        subentry(
            "grid",
            stat_energy_from="sensor.m",
            price=1,
            stat_energy_to="sensor.e",
            export_price=3,
        )
    )
    hass.states.async_set("sensor.e", "0", KWH)
    await setup(hass, entry)
    await step(hass, "sensor.m", "110")
    await step(hass, "sensor.e", "2")
    assert await hass.config_entries.async_unload(entry.entry_id)
    await step(hass, "sensor.m", "115")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert cost(hass, entry) == 15
    assert cost(hass, entry, "compensation") == 6


async def test_fixed_fee(hass: HomeAssistant, freezer: FrozenDateTimeFactory):
    await hass.config.async_set_time_zone("Europe/Budapest")
    freezer.move_to("2026-01-10T12:00:00+01:00")
    entry = site(subentry("water", stat_energy_from="sensor.w", fixed_monthly_cost=310))
    await setup(hass, entry)
    freezer.tick(timedelta(days=1))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert cost(hass, entry) == pytest.approx(10, abs=0.05)


async def test_fee_added_later_is_not_charged_for_the_past(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
):
    hass.states.async_set("sensor.m", "1", KWH)
    meter = subentry("grid", stat_energy_from="sensor.m", price=1)
    entry = site(meter)
    await setup(hass, entry)
    freezer.tick(timedelta(days=20))
    hass.config_entries.async_update_subentry(
        entry, meter, data={**meter.data, "fixed_monthly_cost": 300}
    )
    await hass.async_block_till_done()
    assert cost(hass, entry) == pytest.approx(0, abs=0.01)


async def test_replaced_meter_starts_fresh(hass: HomeAssistant):
    hass.states.async_set("sensor.m", "100", KWH)
    hass.states.async_set("sensor.n", "90000", KWH)
    meter = subentry("grid", stat_energy_from="sensor.m", price=1)
    entry = site(meter)
    await setup(hass, entry)
    await step(hass, "sensor.m", "105")
    hass.config_entries.async_update_subentry(
        entry, meter, data={**meter.data, "stat_energy_from": "sensor.n"}
    )
    await hass.async_block_till_done()
    assert cost(hass, entry) == 5
    await step(hass, "sensor.n", "90001")
    assert cost(hass, entry) == 6


async def test_new_price_or_meter_does_not_repeat_the_past(hass: HomeAssistant):
    hass.states.async_set("sensor.m", "1", KWH)
    meter = subentry(
        "grid", stat_energy_from="sensor.m", price=1, backfill_from="2026-01-01"
    )
    entry = site(meter)
    path = "custom_components.energy_sites.sensor."
    with (
        patch(path + "async_live_started", return_value=True),
        patch(path + "async_has_rows_before", return_value=False),
        patch(path + "async_backfill", return_value=True) as backfill,
    ):
        await setup(hass, entry)
        assert backfill.call_count == 1
        for change in ({"price": 2}, {"stat_energy_from": "sensor.n"}):
            hass.config_entries.async_update_subentry(
                entry, meter, data={**meter.data, **change}
            )
            await hass.async_block_till_done()
        assert backfill.call_count == 1
        hass.config_entries.async_update_subentry(
            entry, meter, data={**meter.data, "backfill_from": "2026-02-01"}
        )
        await hass.async_block_till_done()
        assert backfill.call_count == 2


async def test_lost_memory_is_a_new_cycle(hass: HomeAssistant):
    hass.states.async_set("sensor.m", "1", KWH)
    entry = site(
        subentry(
            "grid", stat_energy_from="sensor.m", price=1, backfill_from="2026-01-01"
        )
    )
    path = "custom_components.energy_sites.sensor."
    with (
        patch(path + "async_live_started", return_value=True),
        patch(path + "async_has_rows_before", return_value=True),
        patch(path + "async_backfill", return_value=True) as backfill,
    ):
        await setup(hass, entry)
        # The history is from an earlier life of the sensor: leave it alone
        assert backfill.call_count == 0
    (entity,) = entry.runtime_data.cost_entities.values()
    first = hass.states.get(entity).attributes["last_reset"]
    assert first
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(entity).attributes["last_reset"] == first


async def test_currency_change_starts_again(hass: HomeAssistant):
    hass.states.async_set("sensor.m", "0", KWH)
    entry = site(subentry("grid", stat_energy_from="sensor.m", price=1))
    await setup(hass, entry)
    await step(hass, "sensor.m", "5")
    await hass.config.async_update(currency="HUF")
    await hass.async_block_till_done()
    (entity,) = entry.runtime_data.cost_entities.values()
    state = hass.states.get(entity)
    assert (float(state.state), state.attributes["unit_of_measurement"]) == (0, "HUF")
    await step(hass, "sensor.m", "6")
    assert cost(hass, entry) == 1


async def test_renamed_meter_is_followed(hass: HomeAssistant):
    registry = er.async_get(hass)
    registry.async_get_or_create("sensor", "x", "1", suggested_object_id="m")
    hass.states.async_set("sensor.m", "0", KWH)
    entry = site(subentry("grid", stat_energy_from="sensor.m", price=1))
    await setup(hass, entry)
    registry.async_update_entity("sensor.m", new_entity_id="sensor.n")
    await hass.async_block_till_done()
    (meter,) = entry.subentries.values()
    assert meter.data["stat_energy_from"] == "sensor.n"
