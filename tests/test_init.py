"""Dashboard, websocket and lifecycle."""

import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

from homeassistant.components.energy.data import async_get_manager
from homeassistant.components.frontend import DATA_PANELS
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .conftest import site, subentry
from .test_sensor import KWH, setup

URL = "energy-site-flat"


async def settle(hass):
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=2))
    await hass.async_block_till_done()


async def test_lifecycle(hass, hass_ws_client):
    hass.states.async_set("sensor.m", "1", KWH)
    meter = subentry("grid", stat_energy_from="sensor.m", price=1)
    entry = site(meter)
    await setup(hass, entry)
    manager = await async_get_manager(hass)
    before = manager.data
    client = await hass_ws_client(hass)

    await client.send_json_auto_id({"type": "lovelace/config", "url_path": URL})
    result = (await client.receive_json())["result"]
    assert result == {
        "strategy": {"type": "custom:energy-sites", "site": entry.entry_id.lower()}
    }
    assert hass.data[DATA_PANELS][URL].sidebar_title == "Flat"

    await client.send_json_auto_id({"type": "energy_sites/subscribe"})
    assert (await client.receive_json())["success"]
    (payload,) = (await client.receive_json())["event"]["sites"]
    assert payload["url_path"] == URL
    cost = payload["prefs"]["energy_sources"][0]["stat_cost"]
    assert hass.states.get(cost)

    await settle(hass)
    # A renamed cost sensor is found again
    er.async_get(hass).async_update_entity(cost, new_entity_id="sensor.renamed")
    await hass.async_block_till_done()
    await settle(hass)
    (payload,) = (await client.receive_json())["event"]["sites"]
    assert payload["prefs"]["energy_sources"][0]["stat_cost"] == "sensor.renamed"

    hass.config_entries.async_remove_subentry(entry, meter.subentry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.renamed") is None
    assert URL in hass.data[DATA_PANELS]
    await settle(hass)
    (payload,) = (await client.receive_json())["event"]["sites"]
    assert payload["prefs"]["energy_sources"] == []

    await hass.config_entries.async_remove(entry.entry_id)
    await settle(hass)
    assert (await client.receive_json())["event"]["sites"] == []
    assert URL not in hass.data[DATA_PANELS]
    assert manager.data == before


async def test_not_editable(hass, hass_ws_client):
    await setup(hass, site())
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "lovelace/config/save", "url_path": URL, "config": {}}
    )
    assert not (await client.receive_json())["success"]


async def test_health_issue(hass, hass_ws_client):
    await setup(hass, site())
    client = await hass_ws_client(hass)
    for ok, present in ((False, True), (True, False)):
        await client.send_json_auto_id({"type": "energy_sites/report_health", "ok": ok})
        assert (await client.receive_json())["success"]
        assert (
            bool(
                ir.async_get(hass).async_get_issue(
                    "energy_sites", "frontend_incompatible"
                )
            )
            is present
        )


async def test_forecast(hass, hass_ws_client):
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    good, bad = MockConfigEntry(domain="good"), MockConfigEntry(domain="bad")
    good.add_to_hass(hass)
    bad.add_to_hass(hass)
    await setup(
        hass,
        site(
            subentry(
                "solar",
                stat_energy_from="sensor.pv",
                config_entry_solar_forecast=[good.entry_id, bad.entry_id, "gone"],
            )
        ),
    )
    platforms = {
        "good": AsyncMock(return_value={"wh_hours": {"x": 1}}),
        "bad": AsyncMock(side_effect=ValueError),
    }
    client = await hass_ws_client(hass)
    with patch(
        "custom_components.energy_sites.forecast._async_platforms",
        return_value=platforms,
    ):
        await client.send_json_auto_id({"type": "energy_sites/solar_forecast"})
        assert (await client.receive_json())["result"] == {
            good.entry_id: {"wh_hours": {"x": 1}}
        }


def test_translations_match():
    folder = Path(__file__).parents[1] / "custom_components/energy_sites/translations"

    def keys(value, prefix=""):
        if isinstance(value, dict):
            return {
                k for key, item in value.items() for k in keys(item, f"{prefix}.{key}")
            }
        return {prefix}

    en, hu = (
        json.loads((folder / f"{lang}.json").read_text()) for lang in ("en", "hu")
    )
    assert keys(en) == keys(hu)


async def test_address_taken_by_another_dashboard(hass):
    from homeassistant.components.lovelace.const import LOVELACE_DATA

    entry = site()
    entry.add_to_hass(hass)
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, "lovelace", {})
    other = object()
    hass.data[LOVELACE_DATA].dashboards[URL] = other
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.data[LOVELACE_DATA].dashboards[URL] is other
    assert entry.data["url_path"] == f"{URL}-2"
    await hass.config_entries.async_remove(entry.entry_id)
    assert hass.data[LOVELACE_DATA].dashboards[URL] is other
