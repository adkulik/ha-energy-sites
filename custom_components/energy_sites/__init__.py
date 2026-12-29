"""Energy Sites: independent Energy dashboards in one Home Assistant."""

from pathlib import Path

from homeassistant.components import frontend
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import EVENT_CORE_CONFIG_UPDATE, Platform
from homeassistant.core import Event, HomeAssistant, callback, valid_entity_id
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_entity_registry_updated_event
from homeassistant.helpers.typing import ConfigType

from . import dashboard, websocket
from .const import DOMAIN, STATIC_URL, VERSION
from .models import SiteConfigEntry, SiteData

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.SENSOR]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Serve the browser part."""
    websocket.async_setup(hass)
    await hass.http.async_register_static_paths(
        [StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), False)]
    )
    frontend.add_extra_js_url(hass, f"{STATIC_URL}/energy-sites.js?v={VERSION}")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: SiteConfigEntry) -> bool:
    """Set up a site."""
    entry.runtime_data = SiteData()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    dashboard.async_register(hass, entry)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    _follow_renames(hass, entry)
    _follow_currency(hass, entry)
    hass.data[websocket.DATA_NOTIFIER].async_changed()
    return True


@callback
def _follow_renames(hass: HomeAssistant, entry: SiteConfigEntry) -> None:
    """Keep using a sensor after its entity ID changed."""
    used = {
        value
        for subentry in entry.subentries.values()
        for value in subentry.data.values()
        if isinstance(value, str) and valid_entity_id(value)
    }

    @callback
    def renamed(event: Event[er.EventEntityRegistryUpdatedData]) -> None:
        data = event.data
        if data["action"] != "update" or "old_entity_id" not in data:
            return
        old, new = data["old_entity_id"], data["entity_id"]
        for subentry in list(entry.subentries.values()):
            if old in subentry.data.values():
                hass.config_entries.async_update_subentry(
                    entry,
                    subentry,
                    data={
                        key: new if value == old else value
                        for key, value in subentry.data.items()
                    },
                )

    if used:
        entry.async_on_unload(
            async_track_entity_registry_updated_event(hass, used, renamed)
        )


@callback
def _follow_currency(hass: HomeAssistant, entry: SiteConfigEntry) -> None:
    """Restart the cost sensors when the currency changes."""
    currency = hass.config.currency

    @callback
    def changed(_event: Event) -> None:
        if hass.config.currency != currency:
            hass.config_entries.async_schedule_reload(entry.entry_id)

    entry.async_on_unload(hass.bus.async_listen(EVENT_CORE_CONFIG_UPDATE, changed))


async def _async_reload(hass: HomeAssistant, entry: SiteConfigEntry) -> None:
    """Reload a site after its meters or options changed."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: SiteConfigEntry) -> bool:
    """Unload a site."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        # Keep the panel during a reload, or open browsers would be sent away
        if entry.disabled_by:
            dashboard.async_unregister(hass, entry)
        hass.data[websocket.DATA_NOTIFIER].async_changed()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: SiteConfigEntry) -> None:
    """Remove the dashboard together with its site."""
    dashboard.async_unregister(hass, entry)
