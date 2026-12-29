"""Forms."""

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.energy_sites.const import DOMAIN

from .conftest import site
from .test_backfill import importer


@pytest.fixture
async def meters(hass, recorder_mock):
    from homeassistant.util import dt as dt_util

    now = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    row = [{"start": now, "state": 1, "sum": 1}]
    importer(hass, "sensor.kwh", "kWh", row)
    importer(hass, "sensor.kwh2", "kWh", row)
    importer(hass, "sensor.m3", "m³", row, unit_class="volume")
    importer(
        hass,
        "sensor.temp",
        "°C",
        [{"start": now, "mean": 1, "min": 1, "max": 1}],
        mean=True,
        unit_class="temperature",
    )
    await async_wait_recording_done(hass)
    entry = site()
    entry.add_to_hass(hass)
    return entry


async def test_new_site_gets_unique_dashboard(hass, meters):
    paths = []
    for _ in range(2):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        assert result["type"] is FlowResultType.FORM
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"name": " Földszint ", "icon": "mdi:home", "show_in_sidebar": True},
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["title"] == "Földszint"
        paths.append(result["data"]["url_path"])
    assert paths == ["energy-site-foldszint", "energy-site-foldszint-2"]


async def add(hass, entry, kind, data):
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, kind), context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM, result
    return await hass.config_entries.subentries.async_configure(result["flow_id"], data)


@pytest.mark.parametrize(
    ("kind", "data", "errors"),
    [
        ("grid", {}, {"stat_energy_from": "meter_required"}),
        (
            "grid",
            {"stat_energy_from": "sensor.none"},
            {"stat_energy_from": "no_statistics"},
        ),
        (
            "grid",
            {"stat_energy_from": "sensor.temp"},
            {"stat_energy_from": "not_a_meter"},
        ),
        ("grid", {"stat_energy_from": "sensor.m3"}, {"stat_energy_from": "wrong_unit"}),
        (
            "water",
            {"stat_energy_from": "sensor.kwh"},
            {"stat_energy_from": "wrong_unit"},
        ),
        (
            "grid",
            {"stat_energy_from": "sensor.kwh", "price": 1, "price_entity": "sensor.p"},
            {"price_entity": "one_price"},
        ),
        (
            "grid",
            {"stat_energy_from": "sensor.kwh", "price": 1, "stat_cost": "sensor.c"},
            {"stat_cost": "cost_or_price"},
        ),
        (
            "grid",
            {"stat_energy_from": "sensor.kwh", "export_price": 1},
            {"stat_energy_to": "meter_required"},
        ),
        (
            "grid",
            {"stat_energy_from": "sensor.kwh", "backfill_from": "2026-01-01"},
            {"backfill_from": "backfill_needs_price"},
        ),
        (
            "grid",
            {
                "stat_energy_from": "sensor.kwh",
                "price": 1,
                "backfill_from": "2099-01-01",
            },
            {"backfill_from": "date_in_future"},
        ),
        (
            "grid",
            {
                "stat_energy_from": "sensor.kwh",
                "price_entity": "sensor.p",
                "backfill_from": "2026-01-01",
            },
            {"price_entity": "price_no_history"},
        ),
        (
            "device",
            {
                "kind": "electricity",
                "stat_consumption": "sensor.kwh",
                "included_in_stat": "sensor.kwh",
            },
            {"included_in_stat": "own_upstream"},
        ),
        (
            "device",
            {"kind": "water", "stat_consumption": "sensor.kwh"},
            {"stat_consumption": "wrong_unit"},
        ),
    ],
)
async def test_errors(hass, meters, kind, data, errors):
    result = await add(hass, meters, kind, data)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == errors


async def test_add_and_change_meter(hass, meters):
    result = await add(
        hass,
        meters,
        "grid",
        {"stat_energy_from": "sensor.kwh", "price": 0, "name": "Main"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    (meter,) = meters.subentries.values()
    assert dict(meter.data) == {
        "stat_energy_from": "sensor.kwh",
        "price": 0,
        "name": "Main",
    }
    assert meter.title == "Main"
    result = await meters.start_subentry_reconfigure_flow(hass, meter.subentry_id)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"stat_energy_from": "sensor.kwh2"}
    )
    assert result["type"] is FlowResultType.ABORT
    (meter,) = meters.subentries.values()
    assert dict(meter.data) == {"stat_energy_from": "sensor.kwh2"}


@pytest.mark.parametrize("kind", ["solar", "battery", "gas", "water", "device"])
async def test_other_forms_open(hass, meters, kind):
    result = await hass.config_entries.subentries.async_init(
        (meters.entry_id, kind), context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM


async def test_same_meter_twice(hass, meters):
    data = {"stat_energy_from": "sensor.kwh"}
    assert (await add(hass, meters, "grid", data))[
        "type"
    ] is FlowResultType.CREATE_ENTRY
    result = await add(hass, meters, "grid", data)
    assert result["errors"] == {"stat_energy_from": "already_used"}


async def test_price_unit_must_fit(hass, meters):
    hass.states.async_set("sensor.p", "1", {"unit_of_measurement": "EUR/m³"})
    result = await add(
        hass,
        meters,
        "grid",
        {"stat_energy_from": "sensor.kwh", "price_entity": "sensor.p"},
    )
    assert result["errors"] == {"price_entity": "price_wrong_unit"}


async def test_absurd_date(hass, meters):
    result = await add(
        hass,
        meters,
        "grid",
        {"stat_energy_from": "sensor.kwh", "price": 1, "backfill_from": "0202-01-01"},
    )
    assert result["errors"] == {"backfill_from": "invalid_date"}
