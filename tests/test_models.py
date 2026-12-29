"""Preference builder."""

from custom_components.energy_sites.models import build_prefs, cost_specs, fixed_costs

from .conftest import subentry


def test_prefs():
    grid = subentry(
        "grid",
        stat_energy_from="sensor.imp",
        stat_energy_to="sensor.exp",
        price=30,
        export_price=5,
        stat_rate="sensor.power",
        name="Main",
    )
    solar = subentry(
        "solar", stat_energy_from="sensor.pv", config_entry_solar_forecast=["abc"]
    )
    battery = subentry(
        "battery",
        stat_energy_from="sensor.out",
        stat_energy_to="sensor.in",
        stat_soc="sensor.soc",
    )
    gas = subentry("gas", stat_energy_from="sensor.gas", stat_cost="sensor.gas_cost")
    fridge = subentry(
        "device",
        kind="electricity",
        stat_consumption="sensor.fridge",
        included_in_stat="sensor.other",
    )
    tap = subentry("device", kind="water", stat_consumption="sensor.tap")
    prefs = build_prefs(
        [grid, solar, battery, gas, fridge, tap],
        {
            (grid.subentry_id, "cost"): "sensor.c",
            (grid.subentry_id, "compensation"): "sensor.d",
        },
    )
    g, s, b, gs = prefs["energy_sources"]
    assert g["stat_cost"] == "sensor.c"
    assert g["stat_compensation"] == "sensor.d"
    assert g["number_energy_price"] is None
    assert g["name"] == "Main"
    assert g["stat_rate"] == "sensor.power"
    assert s["config_entry_solar_forecast"] == ["abc"]
    assert b["stat_soc"] == "sensor.soc"
    assert gs["stat_cost"] == "sensor.gas_cost"
    # Not hidden behind a device this site does not have
    assert prefs["device_consumption"] == [{"stat_consumption": "sensor.fridge"}]
    assert prefs["device_consumption_water"] == [{"stat_consumption": "sensor.tap"}]
    assert prefs["device_consumption_gas"] == []


def test_empty_site():
    assert build_prefs([], {})["energy_sources"] == []


def test_cost_specs():
    grid = subentry(
        "grid",
        stat_energy_from="sensor.imp",
        stat_energy_to="sensor.exp",
        price=0,
        export_price_entity="sensor.p",
        fixed_monthly_cost=100,
    )
    cost, compensation = cost_specs(grid)
    assert (cost.price, cost.fixed_monthly, cost.energy_stat) == (0, 100, "sensor.imp")
    assert (compensation.price_entity, compensation.fixed_monthly) == ("sensor.p", 0)
    assert cost_specs(subentry("grid", stat_energy_from="sensor.imp")) == []
    assert cost_specs(subentry("solar", stat_energy_from="sensor.pv")) == []
    assert (
        cost_specs(subentry("gas", stat_energy_from="sensor.g", stat_cost="sensor.c"))
        == []
    )
    (fee,) = cost_specs(
        subentry("water", stat_energy_from="sensor.w", fixed_monthly_cost=9)
    )
    assert fee.energy_stat is None
    assert fixed_costs([grid]) == {"sensor.imp": 100}
