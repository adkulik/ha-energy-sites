"""Websocket commands used by the browser part."""

from collections.abc import Callable
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later
from homeassistant.util.hass_dict import HassKey

from .const import CONF_FORECAST, CONF_URL_PATH, DOMAIN, ISSUE_FRONTEND, VERSION
from .dashboard import async_announce
from .forecast import async_get_forecasts
from .models import SiteConfigEntry, build_prefs, fixed_costs

DATA_NOTIFIER: HassKey[SiteNotifier] = HassKey(f"{DOMAIN}_notifier")


class SiteNotifier:
    """Send the current sites to every open browser."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize."""
        self.hass = hass
        self._listeners: set[Callable[[], None]] = set()
        self._cancel: CALLBACK_TYPE | None = None

    @callback
    def async_listen(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Call the listener after changes."""
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    @callback
    def async_changed(self) -> None:
        """Announce a change once a reload has settled."""
        if not self._listeners:
            return
        if self._cancel:
            self._cancel()

        @callback
        def fire(_now: Any) -> None:
            self._cancel = None
            for listener in list(self._listeners):
                listener()
            # Afterwards, so that the pages are rebuilt with the new meters
            async_announce(self.hass)

        self._cancel = async_call_later(self.hass, 0.5, fire)


@callback
def sites_payload(hass: HomeAssistant) -> dict[str, Any]:
    """Describe all loaded sites."""
    entries: list[SiteConfigEntry] = hass.config_entries.async_loaded_entries(DOMAIN)
    return {
        "version": VERSION,
        "sites": [
            {
                "id": entry.entry_id.lower(),
                "entry_id": entry.entry_id,
                "name": entry.title,
                "url_path": entry.data[CONF_URL_PATH],
                "prefs": build_prefs(
                    list(entry.subentries.values()), entry.runtime_data.cost_entities
                ),
                "fixed_costs": fixed_costs(list(entry.subentries.values())),
            }
            for entry in entries
        ],
    }


@callback
@websocket_api.websocket_command({vol.Required("type"): "energy_sites/subscribe"})
def ws_subscribe(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Send the sites now and after every change."""

    @callback
    def send() -> None:
        connection.send_message(
            websocket_api.event_message(msg["id"], sites_payload(hass))
        )

    connection.subscriptions[msg["id"]] = hass.data[DATA_NOTIFIER].async_listen(send)
    connection.send_result(msg["id"])
    send()


@websocket_api.websocket_command({vol.Required("type"): "energy_sites/solar_forecast"})
@websocket_api.async_response
async def ws_solar_forecast(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return the forecasts the sites use."""
    wanted = {
        entry_id
        for entry in hass.config_entries.async_loaded_entries(DOMAIN)
        for subentry in entry.subentries.values()
        for entry_id in subentry.data.get(CONF_FORECAST) or []
    }
    connection.send_result(msg["id"], await async_get_forecasts(hass, wanted))


@callback
@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "energy_sites/report_health",
        vol.Required("ok"): bool,
    }
)
def ws_report_health(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Raise or clear the repair about an incompatible frontend."""
    if msg["ok"]:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_FRONTEND)
    else:
        ir.async_create_issue(
            hass,
            DOMAIN,
            ISSUE_FRONTEND,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_FRONTEND,
            learn_more_url="https://github.com/adkulik/ha-energy-sites/issues",
        )
    connection.send_result(msg["id"])


@callback
def async_setup(hass: HomeAssistant) -> None:
    """Register the commands."""
    hass.data[DATA_NOTIFIER] = SiteNotifier(hass)
    websocket_api.async_register_command(hass, ws_subscribe)
    websocket_api.async_register_command(hass, ws_solar_forecast)
    websocket_api.async_register_command(hass, ws_report_health)
