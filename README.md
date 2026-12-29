<p align="center"><img src="https://raw.githubusercontent.com/adkulik/ha-energy-sites/main/custom_components/energy_sites/brand/icon.png" alt="Energy Sites logo" width="128"></p>

# Energy Sites

[![HACS Custom](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=adkulik&repository=ha-energy-sites&category=integration)
[![GitHub release](https://img.shields.io/github/v/release/adkulik/ha-energy-sites)](https://github.com/adkulik/ha-energy-sites/releases)
[![License](https://img.shields.io/github/license/adkulik/ha-energy-sites)](LICENSE)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-adkulik-FFDD00?logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/adkulik)
[![GitHub Sponsors](https://img.shields.io/badge/GitHub%20Sponsors-adkulik-EA4AAA?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/adkulik)

Several independent Energy dashboards in one Home Assistant: one for each apartment, building, tenant or solar installation.

Home Assistant has a single Energy configuration, so the meters of all your properties end up in one total. Energy Sites gives every site its own dashboard, built from Home Assistant's own energy pages.

## What each site gets

- **Home Assistant's own energy pages:** summary, electricity, gas, water and live power, with the date picker and comparison.
- **Its own meters:** grid, return to grid, solar, batteries, gas, water and individual devices, as many as you need.
- **Its own costs:** fixed price or price sensor, price for returned energy, and a fixed monthly cost.
- **Past costs:** calculated from the history of the meter, from a day you choose.
- **A monthly statement:** meter readings, quantities and costs, with CSV download and printing.
- **Solar production forecast**, from any integration that offers one to the Energy dashboard.

Your existing Energy dashboard and its settings are never changed.

## Installation

Needs Home Assistant 2026.12 or newer.

1. Open **Settings → Marketplace** and search for **Energy Sites**, or use this button:

   [![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=adkulik&repository=ha-energy-sites&category=integration)
2. Download it and restart Home Assistant if asked.
3. Go to **Settings → Devices & services → Add integration** and choose **Energy Sites**, or use this button:

   [![Open your Home Assistant instance and start setting up Energy Sites.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=energy_sites)

If it is not listed yet, add `https://github.com/adkulik/ha-energy-sites` in the Marketplace as a custom repository of type **Integration**.

## Setting up a site

1. Add the integration and give the site a name. Its dashboard appears in the sidebar.
2. On the page of the integration, add the meters with the buttons at the top.
3. For another site, add the integration again.

A meter must have statistics, which is also what the Energy dashboard requires. A new sensor needs a few minutes for that.

### Costs

- Prices are per kWh for energy and per m³ for volume. Meters in ft³ or gallons use their own unit.
- Price sensors with units such as `EUR/MWh` are converted.
- The fixed monthly cost is spread evenly over the month and added to the cost of the meter.
- If a price sensor is unavailable, the consumption is priced when the price returns.
- If you change the currency of Home Assistant, the cost sensors start at zero again.
- If another integration already tracks the money, choose its statistic instead of a price.

### Past costs

Fill in **Calculate past costs from** on the form of the meter. The calculation starts within about ten minutes, after Home Assistant has recorded the first live value. Hours already counted live are not changed. With a price sensor, its hourly average is used, and hours before its first value stay without a cost.

A later change of the price or the meter does not rewrite past costs. To calculate them again, choose another day.

### Single cards on your own dashboard

Home Assistant's energy cards can show a site on any dashboard. Open the options of the site to see its key, and enter it as `collection_key`:

```yaml
type: energy-distribution
collection_key: energy_site_01abc...
```

## Good to know

- **This is not access control.** Hiding a dashboard does not stop another user of your Home Assistant from reading its data. Give tenants the statement, not a login.
- **It depends on internal parts of Home Assistant's frontend.** The first dashboard you open after loading the page checks that they still work. If an update changes them, the dashboards show a message instead of figures, and a repair issue appears. Your costs are still recorded.
- **Before you remove the integration or disable all sites, remove single cards that use a site key.** Without the integration they show your main Energy data.
- Dashboards of sites are managed by the integration and cannot be edited.
- The statement is an overview, not an invoice.

## Support

This integration is free and will stay free. If you find it useful, you can support further development:

<a href="https://buymeacoffee.com/adkulik"><img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me a Coffee" height="50"></a>
<a href="https://github.com/sponsors/adkulik"><img src="https://raw.githubusercontent.com/adkulik/ha-energy-sites/main/images/github-sponsors-button.png" alt="Sponsor on GitHub" height="50"></a>

## License

[MIT](LICENSE)
