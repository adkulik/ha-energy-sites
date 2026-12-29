"""Cost arithmetic."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.energy_sites.costs import (
    billing_unit,
    convert_amount,
    energy_delta,
    fixed_cost_between,
    price_denominator,
)

TZ = ZoneInfo("Europe/Budapest")


def at(*args):
    return datetime(*args, tzinfo=TZ)


def test_energy_delta():
    assert energy_delta(10, 12, increasing=True, reset=False) == 2
    assert energy_delta(100, 3, increasing=True, reset=False) == 3
    assert energy_delta(100, 95, increasing=True, reset=False) == -5
    assert energy_delta(10, 4, increasing=False, reset=False) == -6
    assert energy_delta(10, 4, increasing=False, reset=True) == 4


def test_units():
    assert billing_unit("Wh") == "kWh"
    assert billing_unit("L") == "m³"
    assert billing_unit("ft³") == "ft³"
    assert convert_amount(1500, "Wh", "kWh") == 1.5
    assert convert_amount(1000, "L", "m³") == pytest.approx(1)
    assert convert_amount(1, "kWh", "m³") is None
    assert price_denominator("EUR/MWh") == "MWh"
    assert price_denominator("HUF/kWh") == "kWh"
    assert price_denominator("HUF") is None
    assert price_denominator("EUR/night") is None


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (at(2026, 1, 1), at(2026, 2, 1), 310),
        (at(2026, 1, 1), at(2026, 3, 1), 620),
        (at(2026, 1, 1), at(2026, 1, 2), 10),
        (at(2026, 3, 1), at(2026, 4, 1), 310),
        (at(2026, 10, 1), at(2026, 11, 1), 310),
        (at(2026, 12, 15), at(2027, 1, 15), 310 * 17 / 31 + 310 * 14 / 31),
        (at(2026, 1, 2), at(2026, 1, 1), 0),
    ],
)
def test_fixed_cost(start, end, expected):
    assert fixed_cost_between(310, start, end, TZ) == pytest.approx(expected)


def test_fixed_cost_hours_add_up_over_dst():
    start, end = at(2026, 10, 1), at(2026, 11, 1)
    total, moment = 0.0, start.timestamp()
    while moment < end.timestamp():
        total += fixed_cost_between(
            100,
            datetime.fromtimestamp(moment, TZ),
            datetime.fromtimestamp(moment + 3600, TZ),
            TZ,
        )
        moment += 3600
    assert total == pytest.approx(100)
