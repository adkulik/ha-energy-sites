"""Fixtures."""

from types import MappingProxyType

import pytest
from homeassistant.config_entries import ConfigSubentry
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.energy_sites.const import DOMAIN


@pytest.fixture(autouse=True)
def _custom(recorder_mock, enable_custom_integrations):
    """Recorder first, then custom integrations."""


def subentry(subentry_type, /, title="Meter", **data):
    """Build a subentry."""
    return ConfigSubentry(
        data=MappingProxyType(data),
        subentry_type=subentry_type,
        title=title,
        unique_id=None,
    )


def site(*subentries, name="Flat", options=None):
    """Build a site."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=name,
        data={"url_path": "energy-site-flat"},
        options=options or {"icon": "mdi:home", "show_in_sidebar": True},
    )
    for item in subentries:
        entry.subentries = MappingProxyType(
            {**entry.subentries, item.subentry_id: item}
        )
    return entry
