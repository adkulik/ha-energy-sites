import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const source = readFileSync(
  new URL("../../custom_components/energy_sites/frontend/energy-sites.js", import.meta.url)
);
const {
  SiteRegistry, buildViews, currentMonth, fillLines, monthStart, probe, siteIdOfKey,
  statementLines, subscribeSites, toCsv,
} = await import(`data:text/javascript;base64,${source.toString("base64")}`);

const ID = "01mb0gf1yjap7jybs683fsthst";
const prefs = (over = {}) => ({
  energy_sources: [], device_consumption: [], device_consumption_water: [],
  device_consumption_gas: [], ...over,
});
const site = (id, over) => ({ id, name: id, prefs: prefs(over) });

class Connection {
  constructor() { this.sent = []; }
  sendMessagePromise(message) {
    this.sent.push(message.type);
    return this.answers[message.type]();
  }
}
// As Home Assistant does it: look, create, store, read back
const open = (conn, key) => {
  if (conn[key]) return conn[key];
  const collection = { prefs: undefined, refreshed: 0, refresh() { this.refreshed += 1; } };
  conn[key] = collection;
  return conn[key];
};

test("keys", () => {
  assert.equal(siteIdOfKey(`_energy_site_${ID}`), ID);
  assert.equal(siteIdOfKey(`_energy_site_${ID}_now`), ID);
  assert.equal(siteIdOfKey("_energy_dashboard"), undefined);
  assert.equal(siteIdOfKey("_energy_site_my_own"), undefined);
  assert.equal(siteIdOfKey(Symbol("x")), undefined);
});

test("a site never gets the main settings", async () => {
  const registry = new SiteRegistry();
  const conn = new Connection();
  registry.attach(conn);
  const early = open(conn, `_energy_site_${ID}`);
  assert.deepEqual(early.prefs, prefs());
  early.prefs = { main: true };
  assert.deepEqual(early.prefs, prefs());

  registry.update({ sites: [site("01mb0gf1yjap7jybs683fsthst", { device_consumption: [{ stat_consumption: "x" }] })] });
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(early.refreshed, 1);
  assert.equal(early.prefs.device_consumption.length, 1);
  early.prefs = undefined;
  assert.equal(early.prefs.device_consumption.length, 1);
  assert.equal(open(conn, `_energy_site_${ID}_now`).prefs.device_consumption.length, 1);

  registry.update({ sites: [] });
  assert.deepEqual(early.prefs, prefs());
  assert.deepEqual(open(conn, `_energy_site_${"d".repeat(26)}`).prefs, prefs());

  const main = open(conn, "_energy_dashboard");
  main.prefs = { main: true };
  assert.deepEqual(main.prefs, { main: true });
  assert.equal(conn.missing, undefined);
  assert.equal(typeof conn.sendMessagePromise, "function");
});

test("collections that exist already are taken over", () => {
  const registry = new SiteRegistry();
  const conn = new Connection();
  const existing = open(conn, `_energy_site_${ID}`);
  existing.prefs = { main: true };
  registry.attach(conn);
  assert.deepEqual(conn[`_energy_site_${ID}`].prefs, prefs());
});

test("an unhealthy frontend empties every site", () => {
  const registry = new SiteRegistry();
  const conn = new Connection();
  registry.attach(conn);
  registry.update({ sites: [site("01mb0gf1yjap7jybs683fsthst", { device_consumption: [{ stat_consumption: "x" }] })] });
  const collection = open(conn, `_energy_site_${ID}`);
  registry.setHealth(false);
  assert.deepEqual(collection.prefs, prefs());
});

const fakeDocument = () => {
  globalThis.document = {
    createElement: () => ({ style: {}, append() {}, remove() {} }), body: { append() {} }, querySelector: () => null,
  };
};

test("probe", async () => {
  fakeDocument();
  const run = async (createCard) => {
    const registry = new SiteRegistry();
    const conn = new Connection();
    registry.attach(conn);
    return probe(registry, conn, {}, () => createCard(conn), { timeout: 60, interval: 5 });
  };
  const key = "_energy_site_probe";
  assert.equal(await run((conn) => { const c = open(conn, key); c.state = { prefs: c.prefs }; return {}; }), true);
  assert.equal(await run((conn) => { open(conn, key).state = { prefs: { main: true } }; return {}; }), false);
  assert.equal(await run(() => ({})), false);
  assert.equal(await run((conn) => { void open(conn, key).prefs; return {}; }), true);
  assert.equal(await run((conn) => { open(conn, key); return {}; }), false);
  assert.equal(await run(() => { throw new Error("gone"); }), false);
});

test("forecasts are merged, and errors stay harmless", async () => {
  const make = (main, own) => {
    const registry = new SiteRegistry();
    const conn = new Connection();
    conn.answers = { "energy/solar_forecast": main, "energy_sites/solar_forecast": own, other: async () => 1 };
    registry.wrapForecast(conn);
    registry.update({ sites: [site("01mb0gf1yjap7jybs683fsthst", { energy_sources: [{ type: "solar", config_entry_solar_forecast: ["f"] }] })] });
    return [registry, conn];
  };
  const ask = (conn) => conn.sendMessagePromise({ type: "energy/solar_forecast" });
  const fail = async () => { throw new Error("no"); };
  let [registry, conn] = make(async () => ({ m: 1 }), async () => ({ f: 2 }));
  assert.deepEqual(await ask(conn), { m: 1, f: 2 });
  assert.equal(await conn.sendMessagePromise({ type: "other" }), 1);
  registry.update({ sites: [] });
  assert.deepEqual(await ask(conn), { m: 1 });
  [, conn] = make(async () => ({ m: 1 }), fail);
  assert.deepEqual(await ask(conn), { m: 1 });
  [, conn] = make(fail, async () => ({ f: 2 }));
  assert.deepEqual(await ask(conn), { f: 2 });
  [, conn] = make(fail, fail);
  await assert.rejects(ask(conn));
});

test("views", () => {
  const paths = (over) => buildViews(site("01mb0gf1yjap7jybs683fsthst", over), (p) => p, "S").map((v) => v.path);
  assert.deepEqual(paths({}), []);
  assert.deepEqual(paths({ energy_sources: [{ type: "grid" }] }), ["electricity", "statement"]);
  assert.deepEqual(paths({ energy_sources: [{ type: "grid", stat_rate: "p" }] }), ["overview", "electricity", "now", "statement"]);
  assert.deepEqual(paths({ energy_sources: [{ type: "gas" }, { type: "water" }] }), ["overview", "gas", "water", "statement"]);
  assert.deepEqual(paths({ device_consumption_water: [{}] }), ["water", "statement"]);
  const now = buildViews(site("01mb0gf1yjap7jybs683fsthst", { energy_sources: [{ type: "grid", stat_rate: "p" }] }), (p) => p, "S")[2];
  assert.deepEqual(now.strategy, { type: "power", collection_key: `energy_site_${ID}_now` });
});

test("months in the time zone of the home", () => {
  assert.equal(monthStart(2026, 0, "Europe/Budapest").toISOString(), "2025-12-31T23:00:00.000Z");
  assert.equal(monthStart(2026, 6, "Europe/Budapest").toISOString(), "2026-06-30T22:00:00.000Z");
  assert.equal(monthStart(2026, 12, "America/New_York").toISOString(), "2027-01-01T05:00:00.000Z");
  assert.equal(monthStart(2026, -1, "UTC").toISOString(), "2025-12-01T00:00:00.000Z");
  assert.deepEqual(currentMonth("Pacific/Auckland", new Date("2026-12-31T12:00:00Z")), { year: 2027, month: 0 });
});

test("statement lines", () => {
  const t = { import: "in", export: "out", charged: "c", discharged: "d" };
  const lines = statementLines(prefs({
    energy_sources: [
      { type: "grid", stat_energy_from: "i", stat_energy_to: "e", stat_cost: "ic", stat_compensation: "ec" },
      { type: "battery", stat_energy_from: "bo", stat_energy_to: "bi" },
      { type: "gas", stat_energy_from: "g", stat_cost: null },
    ],
    device_consumption: [{ stat_consumption: "x", name: "X" }],
  }), t);
  assert.deepEqual(lines.sources.map((l) => l.stat), ["i", "e", "bo", "bi", "g"]);
  const start = new Date(1000);
  const [i, e, , , g] = fillLines(lines.sources, {
    i: [{ start: 0, state: 10, change: 1 }, { start: 1000, state: 15, change: 5 }],
    ic: [{ start: 1000, change: 50 }],
    e: [{ start: 1000, state: 3, change: 3 }], ec: [{ start: 1000, change: 6 }],
  }, start);
  assert.deepEqual([i.opening, i.closing, i.usage, i.cost], [10, 15, 5, 50]);
  assert.deepEqual([e.opening, e.cost], [null, -6]);
  assert.deepEqual([g.usage, g.cost], [null, null]);
});

test("csv", () => {
  assert.equal(toCsv([["a\"b", 1.23456, null], ["=1+1", -2, "é"]], ","), "\"a\"\"b\";1,235;\r\n\"'=1+1\";-2;\"é\"");
  assert.equal(toCsv([["a", 1.5]], "."), "\"a\",1.5");
});

test("costs of the main settings stay out of a site", () => {
  const registry = new SiteRegistry();
  const conn = new Connection();
  registry.attach(conn);
  const data = { prefs: {}, info: { cost_sensors: { "sensor.m": "sensor.m_cost" }, x: 1 } };
  const collection = { get state() { return data; }, subscribe(listener) { listener(data); return "off"; } };
  conn[`_energy_site_${ID}`] ?? (conn[`_energy_site_${ID}`] = collection);
  conn[`_energy_site_${ID}`] = collection;
  const pinned = conn[`_energy_site_${ID}`];
  const seen = [];
  assert.equal(pinned.subscribe((value) => seen.push(value)), "off");
  assert.equal(seen.length, 1);
  assert.deepEqual(seen[0].info, { cost_sensors: {}, x: 1 });
  assert.equal(pinned.state, seen[0]);
  assert.deepEqual(data.info.cost_sensors, { "sensor.m": "sensor.m_cost" });
});

test("subscribing is retried, and repeated after a reconnect", async () => {
  let ready; let calls = 0;
  const conn = {
    addEventListener: (name, listener) => { ready = listener; },
    subscribeMessage: async (listener) => { calls += 1; if (calls < 3) throw new Error("unknown_command"); listener({ sites: [] }); },
  };
  const registry = new SiteRegistry();
  await subscribeSites(conn, registry, async () => {});
  assert.equal(calls, 3);
  await registry.loaded;
  await ready();
  assert.equal(calls, 4);
});

test("readings of a meter that resets are left out", () => {
  const [line] = fillLines([{ stat: "m" }], { m: [{ start: 0, state: 5, change: 1 }, { start: 1000, state: 3, change: 90 }] }, new Date(1000));
  assert.deepEqual([line.opening, line.closing, line.usage], [null, null, 90]);
});
