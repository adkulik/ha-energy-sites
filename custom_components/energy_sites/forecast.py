"""Solar forecasts for sites, taken from the integrations that provide them."""

import logging
from typing import Any

from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


async def _async_platforms(hass: HomeAssistant) -> dict[str, Any]:
    """Return the forecast function per integration domain."""
    try:
        from homeassistant.components.energy.websocket_api import (
            async_get_energy_platforms,
        )

        return await async_get_energy_platforms(hass)
    except Exception:
        _LOGGER.warning("Solar forecasts are not available in this version")
        return {}


async def async_forecast_entries(hass: HomeAssistant) -> dict[str, str]:
    """Return the config entries that can provide a forecast."""
    platforms = await _async_platforms(hass)
    return {
        entry.entry_id: entry.title
        for domain in platforms
        for entry in hass.config_entries.async_entries(domain)
    }


async def async_get_forecasts(
    hass: HomeAssistant, entry_ids: set[str]
) -> dict[str, Any]:
    """Return the forecast of each config entry that has one."""
    if not entry_ids:
        return {}
    platforms = await _async_platforms(hass)
    forecasts: dict[str, Any] = {}
    for entry_id in entry_ids:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain not in platforms:
            continue
        try:
            forecast = await platforms[entry.domain](hass, entry_id)
        except Exception:
            _LOGGER.warning("No solar forecast from %s", entry.title, exc_info=True)
            continue
        if forecast is not None:
            forecasts[entry_id] = forecast
    return forecasts
