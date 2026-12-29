/**
 * Energy Sites, browser part.
 *
 * Home Assistant keeps the data of an energy page in a "collection" stored on
 * the websocket connection under a key. This module makes sure that a
 * collection whose key belongs to a site always uses the settings of that
 * site, and never the main Energy settings. It then lets Home Assistant's own
 * energy pages do the rest.
 */

const KEY_PREFIX = "energy_site_";
const NOW_SUFFIX = "_now";
const PROBE_ID = "probe";
const PROBE_TIMEOUT = 10000;

const emptyPrefs = () => ({
  energy_sources: [],
  device_consumption: [],
  device_consumption_water: [],
  device_consumption_gas: [],
});
const EMPTY = emptyPrefs();
const PROBE = emptyPrefs();

const TEXTS = {
  en: {
    statement: "Statement",
    meter: "Meter",
    opening: "Start",
    closing: "End",
    usage: "Quantity",
    cost: "Cost",
    total: "Total",
    devices: "Devices",
    import: "from grid",
    export: "to grid",
    charged: "charged",
    discharged: "discharged",
    previous: "Previous month",
    next: "Next month",
    csv: "Download CSV",
    print: "Print",
    loading: "Loading…",
    failed: "The statement could not be loaded.",
    fee: "Fixed monthly cost, currently:",
    running: "This month is not over yet.",
    noData: "No data for this month.",
    incompatible:
      "Energy Sites does not support this Home Assistant version. This page is paused so that it cannot show wrong figures. Check for an update of Energy Sites.",
    gone: "This site no longer exists or is still starting. Reload the page in a moment.",
    addMeters: "This site has no meters yet. Add them on the page of the integration.",
    open: "Open Energy Sites",
  },
  hu: {
    statement: "Kimutatás",
    meter: "Mérő",
    opening: "Nyitó állás",
    closing: "Záró állás",
    usage: "Mennyiség",
    cost: "Költség",
    total: "Összesen",
    devices: "Fogyasztók",
    import: "vételezés",
    export: "visszatáplálás",
    charged: "töltés",
    discharged: "kisütés",
    previous: "Előző hónap",
    next: "Következő hónap",
    csv: "CSV letöltése",
    print: "Nyomtatás",
    loading: "Betöltés…",
    failed: "A kimutatást nem sikerült betölteni.",
    fee: "Fix havi díj jelenleg:",
    running: "Ez a hónap még nem zárult le.",
    noData: "Ehhez a hónaphoz nincs adat.",
    incompatible:
      "Az Energy Sites nem támogatja ezt a Home Assistant-verziót. Ez az oldal szünetel, hogy ne mutathasson hibás számokat. Nézd meg, van-e frissítés az Energy Sites-hoz.",
    gone: "Ez a helyszín már nem létezik, vagy még indul. Kicsit később töltsd újra az oldalt.",
    addMeters: "Ennek a helyszínnek még nincs mérője. Az integráció oldalán adhatsz hozzá.",
    open: "Energy Sites megnyitása",
  },
};
const texts = (hass) =>
  (hass?.locale?.language || hass?.language || "en").startsWith("hu")
    ? TEXTS.hu
    : TEXTS.en;

/** Site id of a collection key on the connection, or undefined. */
export const siteIdOfKey = (property) => {
  if (typeof property !== "string" || !property.startsWith(`_${KEY_PREFIX}`)) {
    return undefined;
  }
  let id = property.slice(KEY_PREFIX.length + 1);
  if (id.endsWith(NOW_SUFFIX)) id = id.slice(0, -NOW_SUFFIX.length);
  // Only our own keys: someone may use this prefix for something else
  return id === PROBE_ID || /^[0-9a-z]{26}$/.test(id) ? id : undefined;
};

/**
 * Home Assistant looks up a missing cost in the list of cost sensors that
 * belong to the main Energy settings. A site must not see that list.
 */
const cleaned = new WeakMap();
export const withoutMainCosts = (data) => {
  if (!data?.info?.cost_sensors) return data;
  if (!cleaned.has(data)) {
    cleaned.set(data, { ...data, info: { ...data.info, cost_sensors: {} } });
  }
  return cleaned.get(data);
};

/** Holds the sites and answers which settings a collection may use. */
export class SiteRegistry {
  constructor() {
    this.sites = new Map();
    this.healthy = undefined;
    this.collections = new Map();
    this.wrapped = new WeakSet();
    this.probeReads = 0;
    this.loaded = new Promise((resolve) => {
      this._resolveLoaded = resolve;
    });
  }

  prefsFor(id) {
    if (id === PROBE_ID) {
      this.probeReads += 1;
      return PROBE;
    }
    if (this.healthy === false) return EMPTY;
    return this.sites.get(id)?.prefs ?? EMPTY;
  }

  /** Make a collection use the settings of its site, whatever happens. */
  pin(property, id, collection) {
    if (!collection || typeof collection !== "object") return collection;
    Object.defineProperty(collection, "prefs", {
      configurable: true,
      enumerable: true,
      get: () => this.prefsFor(id),
      // Home Assistant clears or replaces this after the main settings change
      set: () => undefined,
    });
    if (!this.wrapped.has(collection)) {
      this.wrapped.add(collection);
      const { subscribe } = collection;
      if (typeof subscribe === "function") {
        collection.subscribe = (listener) =>
          subscribe.call(collection, (data) => listener(withoutMainCosts(data)));
      }
      const state = Object.getOwnPropertyDescriptor(collection, "state");
      if (state?.get) {
        Object.defineProperty(collection, "state", {
          ...state,
          configurable: true,
          get: () => withoutMainCosts(state.get.call(collection)),
        });
      }
    }
    this.collections.set(property, { id, collection });
    return collection;
  }

  /** Watch the connection for collections of sites, known or unknown. */
  attach(conn) {
    const registry = this;
    const reserve = (property, id) => {
      let current;
      Object.defineProperty(conn, property, {
        configurable: true,
        enumerable: true,
        get: () => current,
        set: (value) => {
          current = registry.pin(property, id, value);
        },
      });
    };
    for (const property of Object.keys(conn)) {
      const id = siteIdOfKey(property);
      if (id === undefined) continue;
      const existing = conn[property];
      reserve(property, id);
      conn[property] = existing;
      this.refresh(existing);
    }
    // Reading a missing property ends at the prototype. That is where Home
    // Assistant looks before it creates a collection, so reserve it there.
    Object.setPrototypeOf(
      conn,
      new Proxy(Object.getPrototypeOf(conn), {
        get(target, property, receiver) {
          const id = siteIdOfKey(property);
          if (id === undefined) return Reflect.get(target, property, receiver);
          if (!Object.hasOwn(conn, property)) reserve(property, id);
          return undefined;
        },
      })
    );
  }

  refresh(collection) {
    if (!collection?.refresh) return;
    Promise.resolve()
      .then(() => collection.refresh())
      .catch(() => undefined);
  }

  update(payload) {
    const before = this.sites;
    this.sites = new Map(payload.sites.map((site) => [site.id, site]));
    this._resolveLoaded();
    for (const { id, collection } of this.collections.values()) {
      if (
        JSON.stringify(before.get(id)?.prefs) !==
        JSON.stringify(this.sites.get(id)?.prefs)
      ) {
        this.refresh(collection);
      }
    }
  }

  setHealth(healthy) {
    this.healthy = healthy;
    if (!healthy) {
      for (const { collection } of this.collections.values()) {
        this.refresh(collection);
      }
    }
  }

  usesForecast() {
    return [...this.sites.values()].some((site) =>
      site.prefs.energy_sources.some(
        (source) => source.config_entry_solar_forecast?.length
      )
    );
  }

  /** Add the forecasts of the sites to what Home Assistant returns. */
  wrapForecast(conn) {
    const original = conn.sendMessagePromise;
    const registry = this;
    conn.sendMessagePromise = function sendMessagePromise(message, ...rest) {
      const result = original.call(this, message, ...rest);
      if (message?.type !== "energy/solar_forecast" || !registry.usesForecast()) {
        return result;
      }
      const own = original
        .call(this, { type: "energy_sites/solar_forecast" })
        .catch(() => ({}));
      return result.then(
        async (main) => ({ ...(await own), ...main }),
        async (error) => {
          const forecasts = await own;
          if (Object.keys(forecasts).length) return forecasts;
          throw error;
        }
      );
    };
  }
}

const registry = new SiteRegistry();

const sleep = (time) => new Promise((resolve) => setTimeout(resolve, time));

/** Check with a real energy card that Home Assistant still works as expected. */
export const probe = async (reg, conn, hass, createCard, options = {}) => {
  const { timeout = PROBE_TIMEOUT, interval = 50 } = options;
  const property = `_${KEY_PREFIX}${PROBE_ID}`;
  let holder;
  try {
    const card = await createCard({
      type: "energy-date-selection",
      collection_key: `${KEY_PREFIX}${PROBE_ID}`,
    });
    card.hass = hass;
    holder = document.createElement("div");
    holder.style.display = "none";
    holder.append(card);
    // Cards receive their data from the elements around them
    (document.querySelector("home-assistant")?.shadowRoot ?? document.body).append(
      holder
    );
    const until = Date.now() + timeout;
    while (Date.now() < until) {
      const state = conn[property]?.state;
      if (state) return state.prefs === PROBE;
      await sleep(interval);
    }
    // No answer yet: slow server. It counts when our settings were asked for.
    return reg.collections.has(property) && reg.probeReads > 0;
  } catch (_err) {
    return false;
  } finally {
    holder?.remove();
  }
};

/** Receive the sites, also when Home Assistant is still starting. */
export const subscribeSites = (conn, reg, wait = sleep) => {
  let attempt = 0;
  const connect = async () => {
    const current = ++attempt;
    for (let pause = 1000; current === attempt; pause = Math.min(pause * 2, 30000)) {
      try {
        await conn.subscribeMessage(
          (payload) => reg.update(payload),
          { type: "energy_sites/subscribe" },
          { resubscribe: false }
        );
        return;
      } catch (_err) {
        await wait(pause);
      }
    }
  };
  conn.addEventListener("ready", connect);
  return connect();
};

/** Check once as soon as a dashboard is open, also without a site dashboard. */
const checkWhenPossible = async () => {
  await registry.loaded;
  while (!healthCheck) {
    const { hass } = document.querySelector("home-assistant") ?? {};
    if (registry.sites.size && hass?.user && window.loadCardHelpers) {
      checkHealth(hass);
      return;
    }
    await sleep(1000);
  }
};

let healthCheck;
const checkHealth = (hass) => {
  healthCheck ??= (async () => {
    if (typeof window.loadCardHelpers !== "function") {
      registry.setHealth(false);
    } else {
      const helpers = await window.loadCardHelpers();
      registry.setHealth(
        await probe(registry, hass.connection, hass, (config) =>
          helpers.createCardElement(config)
        )
      );
    }
    if (hass.user?.is_admin) {
      hass
        .callWS({ type: "energy_sites/report_health", ok: registry.healthy })
        .catch(() => undefined);
    }
    return registry.healthy;
  })();
  return healthCheck;
};

const has = (prefs, ...types) =>
  prefs.energy_sources.some((source) => types.includes(source.type));

/** The pages of a site, chosen like Home Assistant's own Energy dashboard. */
export const buildViews = (site, title, statementTitle) => {
  const { prefs } = site;
  const key = `${KEY_PREFIX}${site.id}`;
  const electricity =
    has(prefs, "grid", "solar", "battery") || prefs.device_consumption.length > 0;
  const gas = has(prefs, "gas") || prefs.device_consumption_gas.length > 0;
  const water = has(prefs, "water") || prefs.device_consumption_water.length > 0;
  const now = [
    ...prefs.energy_sources,
    ...prefs.device_consumption,
    ...prefs.device_consumption_gas,
    ...prefs.device_consumption_water,
  ].some((item) => item.stat_rate);
  const powerSource = prefs.energy_sources.some(
    (source) =>
      source.stat_rate && ["grid", "solar", "battery"].includes(source.type)
  );
  const view = (path, type, collection_key = key) => ({
    path,
    title: title(path),
    strategy: { type, collection_key },
  });
  const views = [];
  if (powerSource || [electricity, gas, water].filter(Boolean).length > 1) {
    views.push(view("overview", "energy-overview"));
  }
  if (electricity) views.push(view("electricity", "energy"));
  if (gas) views.push(view("gas", "gas"));
  if (water) views.push(view("water", "water"));
  if (now) views.push(view("now", "power", `${key}${NOW_SUFFIX}`));
  if (views.length) {
    views.push({
      path: "statement",
      title: statementTitle,
      type: "panel",
      cards: [{ type: "custom:energy-sites-statement", site: site.id }],
    });
  }
  return views;
};

const messageView = (content, extra = []) => ({
  views: [
    {
      type: "sections",
      sections: [
        { type: "grid", cards: [{ type: "markdown", content }, ...extra] },
      ],
    },
  ],
});

const Base = globalThis.HTMLElement ?? class {};

class EnergySitesStrategy extends Base {
  static noEditor = true;

  static async generate(config, hass) {
    const t = texts(hass);
    await Promise.race([registry.loaded, sleep(PROBE_TIMEOUT)]);
    if (!(await checkHealth(hass))) return messageView(t.incompatible);
    const site = registry.sites.get(String(config.site || "").toLowerCase());
    if (!site) return messageView(t.gone);
    // The texts of the energy pages are only loaded on the Energy dashboard
    const localize =
      (await hass.loadFragmentTranslation?.("energy")?.catch(() => undefined)) ??
      hass.localize;
    const title = (path) => localize(`ui.panel.energy.title.${path}`) || path;
    const views = buildViews(site, title, t.statement);
    if (views.length) return { views };
    return messageView(t.addMeters, [
      {
        type: "button",
        name: t.open,
        icon: "mdi:plus",
        show_state: false,
        tap_action: {
          action: "navigate",
          navigation_path: "/config/integrations/integration/energy_sites",
        },
      },
    ]);
  }
}

// ---------------------------------------------------------------------------
// Monthly statement

/** Moment at which a month starts in a time zone. */
export const monthStart = (year, month, timeZone) => {
  const wall = Date.UTC(year, month, 1);
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone,
    hourCycle: "h23",
    year: "numeric",
    month: "numeric",
    day: "numeric",
    hour: "numeric",
    minute: "numeric",
    second: "numeric",
  });
  const offsetAt = (time) => {
    const p = Object.fromEntries(
      parts.formatToParts(new Date(time)).map(({ type, value }) => [type, +value])
    );
    return Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) - time;
  };
  const guess = wall - offsetAt(wall);
  return new Date(wall - offsetAt(guess));
};

export const currentMonth = (timeZone, now = new Date()) => {
  const p = Object.fromEntries(
    new Intl.DateTimeFormat("en-US", { timeZone, year: "numeric", month: "numeric" })
      .formatToParts(now)
      .map(({ type, value }) => [type, +value])
  );
  return { year: p.year, month: p.month - 1 };
};

/** Lines of the statement before any numbers are known. */
export const statementLines = (prefs, t) => {
  const sources = [];
  const add = (source, stat, suffix, costStat, sign) => {
    if (stat) sources.push({ stat, name: source.name, suffix, costStat, sign });
  };
  for (const source of prefs.energy_sources) {
    if (source.type === "grid") {
      add(source, source.stat_energy_from, t.import, source.stat_cost, 1);
      add(source, source.stat_energy_to, t.export, source.stat_compensation, -1);
    } else if (source.type === "battery") {
      add(source, source.stat_energy_from, t.discharged);
      add(source, source.stat_energy_to, t.charged);
    } else {
      add(source, source.stat_energy_from, "", source.stat_cost, 1);
    }
  }
  const devices = [
    ...prefs.device_consumption,
    ...prefs.device_consumption_gas,
    ...prefs.device_consumption_water,
  ].map((device) => ({ stat: device.stat_consumption, name: device.name }));
  return { sources, devices };
};

/** Fill the lines from monthly statistics of the previous and this month. */
export const fillLines = (lines, statistics, start) => {
  const from = start.getTime();
  const month = (stat) => (statistics[stat] || []).find((row) => row.start === from);
  const before = (stat) =>
    (statistics[stat] || []).filter((row) => row.start < from).at(-1);
  return lines.map((line) => {
    const row = month(line.stat);
    const costRow = line.costStat ? month(line.costStat) : undefined;
    const opening = before(line.stat)?.state ?? null;
    const closing = row?.state ?? null;
    // A meter that starts again every day has no meaningful readings
    const consistent =
      opening == null ||
      closing == null ||
      Math.abs(closing - opening - (row.change ?? 0)) <=
        0.01 * Math.max(1, Math.abs(row.change ?? 0));
    return {
      ...line,
      opening: consistent ? opening : null,
      closing: consistent ? closing : null,
      usage: row?.change ?? null,
      cost: costRow?.change == null ? null : costRow.change * line.sign,
    };
  });
};

export const toCsv = (rows, decimal) => {
  const separator = decimal === "," ? ";" : ",";
  const cell = (value) => {
    if (value == null) return "";
    if (typeof value === "number") {
      return String(Math.round(value * 1000) / 1000).replace(".", decimal);
    }
    // A leading = + - @ would be run as a formula by spreadsheets
    const safe = /^[=+\-@\t\r]/.test(value) ? `'${value}` : value;
    return `"${safe.replaceAll('"', '""')}"`;
  };
  return rows.map((row) => row.map(cell).join(separator)).join("\r\n");
};

const STYLE = `
  :host { display: block; padding: 16px; }
  .sheet { max-width: 900px; margin: 0 auto; padding: 16px; }
  header { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
  h2 { flex: 1; margin: 0; font-size: 1.4em; font-weight: 500; min-width: 12em; }
  button { font: inherit; color: var(--primary-color); background: none; cursor: pointer;
    border: 1px solid var(--divider-color); border-radius: 8px; padding: 8px 12px; }
  button:disabled { opacity: .4; cursor: default; }
  button:focus-visible { outline: 2px solid var(--primary-color); }
  .scroll { overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; margin-top: 16px; }
  th, td { text-align: right; padding: 8px; border-bottom: 1px solid var(--divider-color, #ccc);
    font-variant-numeric: tabular-nums; white-space: nowrap; }
  th:first-child, td:first-child { text-align: left; white-space: normal; }
  th { font-weight: 500; color: var(--secondary-text-color); }
  .total td { font-weight: 600; }
  p { color: var(--secondary-text-color); }
  @media (max-width: 600px) {
    :host { padding: 8px; }
    .sheet { padding: 12px 8px; }
    th, td { padding: 8px 3px; font-size: 12px; white-space: normal; }
    .total td { font-size: 13px; }
  }
`;
const PRINT_STYLE = `
  body { font: 11pt sans-serif; color: #000; margin: 2cm; }
  h2 { font-size: 16pt; } table { width: 100%; border-collapse: collapse; margin-top: 12pt; }
  th, td { text-align: right; padding: 5pt; border-bottom: 1px solid #999; }
  th:first-child, td:first-child { text-align: left; } .total td { font-weight: bold; }
`;

const element = (tag, text, className) => {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
};

class EnergySitesStatement extends Base {
  setConfig(config) {
    if (!config.site) throw new Error("site is required");
    this._config = config;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._start();
  }

  getCardSize() {
    return 10;
  }

  getGridOptions() {
    return { columns: "full" };
  }

  _start() {
    this.attachShadow({ mode: "open" });
    this._month = currentMonth(this._hass.config.time_zone);
    this._load();
  }

  _move(step) {
    const date = new Date(Date.UTC(this._month.year, this._month.month + step, 1));
    this._month = { year: date.getUTCFullYear(), month: date.getUTCMonth() };
    this._load();
  }

  async _load() {
    const request = (this._request = Symbol("load"));
    this._data = undefined;
    this._error = false;
    this._render();
    try {
      const data = await this._fetch();
      if (request === this._request) this._data = data;
    } catch (_err) {
      if (request === this._request) this._error = true;
    }
    if (request === this._request) this._render();
  }

  async _fetch() {
    const hass = this._hass;
    await Promise.race([registry.loaded, sleep(PROBE_TIMEOUT)]);
    const site = registry.sites.get(this._config.site);
    if (!site) throw new Error("unknown site");
    const zone = hass.config.time_zone;
    const { year, month } = this._month;
    const start = monthStart(year, month, zone);
    const lines = statementLines(site.prefs, texts(hass));
    const all = [...lines.sources, ...lines.devices];
    const ids = [
      ...new Set(all.flatMap((line) => [line.stat, line.costStat]).filter(Boolean)),
    ];
    if (!ids.length) return { site, start, sources: [], devices: [], units: {} };
    const [statistics, metadata] = await Promise.all([
      hass.callWS({
        type: "recorder/statistics_during_period",
        start_time: monthStart(year, month - 1, zone).toISOString(),
        end_time: monthStart(year, month + 1, zone).toISOString(),
        statistic_ids: ids,
        period: "month",
        units: { energy: "kWh" },
        types: ["change", "state"],
      }),
      hass.callWS({ type: "recorder/get_statistics_metadata", statistic_ids: ids }),
    ]);
    const meta = Object.fromEntries(metadata.map((item) => [item.statistic_id, item]));
    const describe = (line) => ({
      ...line,
      unit:
        meta[line.stat]?.unit_class === "energy"
          ? "kWh"
          : (meta[line.stat]?.display_unit_of_measurement ??
            meta[line.stat]?.statistics_unit_of_measurement ??
            ""),
      label: [
        line.name ||
          hass.states[line.stat]?.attributes.friendly_name ||
          meta[line.stat]?.name ||
          line.stat,
        line.suffix && `(${line.suffix})`,
      ]
        .filter(Boolean)
        .join(" "),
    });
    return {
      site,
      start,
      sources: fillLines(lines.sources, statistics, start).map(describe),
      devices: fillLines(lines.devices, statistics, start).map(describe),
    };
  }

  get _language() {
    return this._hass.locale?.language || this._hass.language || "en";
  }

  _title(site) {
    const { year, month } = this._month;
    const label = new Intl.DateTimeFormat(this._language, {
      year: "numeric",
      month: "long",
      timeZone: "UTC",
    }).format(new Date(Date.UTC(year, month, 1)));
    return site ? `${site.name}, ${label}` : label;
  }

  _number(value, unit) {
    if (value == null) return "–";
    const text = new Intl.NumberFormat(this._language, {
      maximumFractionDigits: 2,
    }).format(value);
    return unit ? `${text} ${unit}` : text;
  }

  _money(value) {
    if (value == null) return "–";
    return new Intl.NumberFormat(this._language, {
      style: "currency",
      currency: this._hass.config.currency,
    }).format(value);
  }

  _total() {
    const costs = this._data.sources.map((line) => line.cost).filter((c) => c != null);
    return costs.length ? costs.reduce((sum, cost) => sum + cost, 0) : null;
  }

  _tables(t) {
    const nodes = [];
    const table = (headings, rows) => {
      const node = element("table");
      const head = element("tr");
      headings.forEach((heading) => head.append(element("th", heading)));
      node.append(element("thead"));
      node.firstChild.append(head);
      const body = element("tbody");
      rows.forEach(({ cells, total }) => {
        const row = element("tr", null, total ? "total" : "");
        cells.forEach((cell) => row.append(element("td", cell)));
        body.append(row);
      });
      node.append(body);
      const scroll = element("div", null, "scroll");
      scroll.append(node);
      nodes.push(scroll);
    };
    const { sources, devices, site } = this._data;
    if (sources.length) {
      const total = this._total();
      table(
        [t.meter, t.opening, t.closing, t.usage, t.cost],
        [
          ...sources.map((line) => ({
            cells: [
              line.label,
              this._number(line.opening, line.unit),
              this._number(line.closing, line.unit),
              this._number(line.usage, line.unit),
              this._money(line.cost),
            ],
          })),
          ...(total == null
            ? []
            : [{ total: true, cells: [t.total, "", "", "", this._money(total)] }]),
        ]
      );
    }
    if (devices.length) {
      table(
        [t.devices, t.usage],
        devices.map((line) => ({
          cells: [line.label, this._number(line.usage, line.unit)],
        }))
      );
    }
    const fees = sources
      .filter((line) => line.sign === 1 && line.cost != null && site.fixed_costs?.[line.stat])
      .map((line) => `${line.label}: ${this._money(site.fixed_costs[line.stat])}`);
    if (fees.length) nodes.push(element("p", `${t.fee} ${fees.join(", ")}`));
    if (![...sources, ...devices].some((line) => line.usage != null)) {
      nodes.push(element("p", t.noData));
    } else if (this._isCurrent()) {
      nodes.push(element("p", t.running));
    }
    return nodes;
  }

  _isCurrent() {
    const now = currentMonth(this._hass.config.time_zone);
    return now.year === this._month.year && now.month === this._month.month;
  }

  _render() {
    const t = texts(this._hass);
    const card = document.createElement("ha-card");
    const sheet = element("div", null, "sheet");
    const header = element("header");
    const button = (label, action, disabled) => {
      const node = element("button", label);
      node.disabled = disabled;
      node.addEventListener("click", action);
      return node;
    };
    const arrow = (sign, label, action, disabled) => {
      const node = button(sign, action, disabled);
      node.setAttribute("aria-label", label);
      node.title = label;
      return node;
    };
    header.append(
      element("h2", this._title(registry.sites.get(this._config.site))),
      arrow("‹", t.previous, () => this._move(-1), false),
      arrow("›", t.next, () => this._move(1), this._isCurrent()),
      button(t.csv, () => this._download(t), !this._data),
      button(t.print, () => this._print(t), !this._data)
    );
    sheet.append(header);
    if (this._error) sheet.append(element("p", t.failed));
    else if (!this._data) sheet.append(element("p", t.loading));
    else sheet.append(...this._tables(t));
    card.append(sheet);
    this.shadowRoot.replaceChildren(element("style", STYLE), card);
  }

  _csv(t) {
    const { sources, devices } = this._data;
    const currency = this._hass.config.currency;
    const decimal = new Intl.NumberFormat(this._language)
      .formatToParts(1.5)
      .find((part) => part.type === "decimal").value;
    const total = this._total();
    return toCsv(
      [
        [t.meter, t.opening, t.closing, t.usage, "", `${t.cost} (${currency})`],
        ...sources.map((l) => [l.label, l.opening, l.closing, l.usage, l.unit, l.cost]),
        ...(total == null ? [] : [[t.total, null, null, null, null, total]]),
        ...devices.map((l) => [l.label, null, null, l.usage, l.unit, null]),
      ],
      decimal
    );
  }

  _download(t) {
    const { year, month } = this._month;
    const blob = new Blob(["\ufeff", this._csv(t)], { type: "text/csv;charset=utf-8" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = `${this._data.site.url_path}-${year}-${String(month + 1).padStart(2, "0")}.csv`;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  }

  _print(t) {
    const frame = document.createElement("iframe");
    frame.style.cssText = "position:fixed;width:0;height:0;border:0";
    document.body.append(frame);
    const page = frame.contentDocument;
    page.title = this._title(this._data.site);
    page.head.append(element("style", PRINT_STYLE));
    page.body.append(element("h2", page.title), ...this._tables(t));
    frame.contentWindow.addEventListener("afterprint", () => frame.remove());
    frame.contentWindow.focus();
    frame.contentWindow.print();
  }
}

// ---------------------------------------------------------------------------

const define = (name, type) => {
  if (!customElements.get(name)) customElements.define(name, type);
};

if (globalThis.window?.hassConnection && !window.energySites) {
  window.energySites = registry;
  window.hassConnection.then(({ conn }) => {
    try {
      registry.attach(conn);
      registry.wrapForecast(conn);
    } catch (_err) {
      registry.setHealth(false);
      healthCheck = Promise.resolve(false);
    }
    subscribeSites(conn, registry);
    checkWhenPossible();
  });
  define("ll-strategy-dashboard-energy-sites", EnergySitesStrategy);
  define("energy-sites-statement", EnergySitesStatement);
}
