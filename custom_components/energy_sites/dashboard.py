"""The dashboard of a site, managed by the integration."""

from typing import Any

from homeassistant.components import frontend
from homeassistant.components.lovelace.const import DOMAIN as LOVELACE_DOMAIN
from homeassistant.components.lovelace.const import (
    LOVELACE_DATA,
    MODE_YAML,
)
from homeassistant.components.lovelace.dashboard import LovelaceConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.json import json_bytes, json_fragment
from homeassistant.util import slugify

from .const import CONF_ICON, CONF_SIDEBAR, CONF_URL_PATH, DEFAULT_ICON, DOMAIN
from .models import SiteConfigEntry


class SiteDashboard(LovelaceConfig):
    """Read-only dashboard that asks our strategy for its content."""

    def __init__(self, hass: HomeAssistant, url_path: str, entry_id: str) -> None:
        """Initialize."""
        super().__init__(hass, url_path, {"title": url_path})
        self._content = {
            "strategy": {"type": "custom:energy-sites", "site": entry_id.lower()}
        }

    @property
    def mode(self) -> str:
        """Report YAML mode: the frontend then offers no editing."""
        return MODE_YAML

    async def async_get_info(self) -> dict[str, Any]:
        """Return info."""
        return {"mode": self.mode, "views": 0}

    async def async_load(self, force: bool) -> dict[str, Any]:
        """Return the content."""
        return self._content

    async def async_json(self, force: bool) -> json_fragment:
        """Return the content as JSON."""
        return json_fragment(json_bytes(self._content))

    @callback
    def async_changed(self) -> None:
        """Tell open browsers that the content changed."""
        self._config_updated()


@callback
def async_free_url_path(hass: HomeAssistant, name: str) -> str:
    """Return an unused dashboard address for a site."""
    base = f"energy-site-{slugify(name, separator='-') or 'site'}"
    used: set[str | None] = {
        entry.data.get(CONF_URL_PATH)
        for entry in hass.config_entries.async_entries(DOMAIN)
    }
    if lovelace := hass.data.get(LOVELACE_DATA):
        used |= set(lovelace.dashboards)
    path, number = base, 2
    while path in used or frontend.async_panel_exists(hass, path):
        path, number = f"{base}-{number}", number + 1
    return path


@callback
def async_announce(hass: HomeAssistant) -> None:
    """Let open dashboards of sites rebuild themselves."""
    for dashboard in hass.data[LOVELACE_DATA].dashboards.values():
        if isinstance(dashboard, SiteDashboard):
            dashboard.async_changed()


@callback
def async_register(hass: HomeAssistant, entry: SiteConfigEntry) -> None:
    """Register or update the dashboard of a site."""
    url_path = entry.data[CONF_URL_PATH]
    dashboards = hass.data[LOVELACE_DATA].dashboards
    dashboard = dashboards.get(url_path)
    if not isinstance(dashboard, SiteDashboard):
        if dashboard or frontend.async_panel_exists(hass, url_path):
            # Someone else took the address while this site was not loaded
            url_path = async_free_url_path(hass, entry.title)
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_URL_PATH: url_path}
            )
        dashboard = SiteDashboard(hass, url_path, entry.entry_id)
        dashboards[url_path] = dashboard
    frontend.async_register_built_in_panel(
        hass,
        LOVELACE_DOMAIN,
        sidebar_title=entry.title,
        sidebar_icon=entry.options.get(CONF_ICON, DEFAULT_ICON),
        frontend_url_path=url_path,
        config={"mode": MODE_YAML},
        show_in_sidebar=entry.options.get(CONF_SIDEBAR, True),
        update=True,
    )


@callback
def async_unregister(hass: HomeAssistant, entry: SiteConfigEntry) -> None:
    """Remove the dashboard of a site."""
    url_path = entry.data[CONF_URL_PATH]
    dashboards = hass.data[LOVELACE_DATA].dashboards
    if isinstance(dashboards.get(url_path), SiteDashboard):
        dashboards.pop(url_path)
        frontend.async_remove_panel(hass, url_path, warn_if_unknown=False)
