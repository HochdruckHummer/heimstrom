const $ = (id) => document.getElementById(id);
const nf = (d) => new Intl.NumberFormat("de-DE", { minimumFractionDigits: d, maximumFractionDigits: d });
const kw = (w) => (w == null ? "–" : nf(2).format(w / 1000) + " kW");
const kwh = (v) => (v == null ? "–" : nf(1).format(v) + " kWh");
const eur = (v) => (v == null ? "–" : nf(2).format(v) + " €");
const ct = (v) => (v == null ? "–" : nf(2).format(v) + " ct/kWh");
const pct = (v) => (v == null ? "–" : nf(0).format(v * 100) + " %");
const iso = (d) => d.toLocaleDateString("sv-SE"); // YYYY-MM-DD in lokaler Zeit
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const api = (p) => fetch(p).then((r) => { if (!r.ok) throw new Error(p); return r.json(); });

const charts = {};
function chart(id, cfg) {
  charts[id]?.destroy();
  charts[id] = new Chart($(id), cfg);
}
Chart.defaults.font.family = "system-ui, -apple-system, sans-serif";
Chart.defaults.plugins.legend.position = "bottom";
Chart.defaults.maintainAspectRatio = false;  // Höhe kommt aus dem CSS (.chart)

const state = { period: "day", date: new Date(), cost: "day", price: "today", year: new Date().getFullYear() };

// ---------------------------------------------------------------- Navigation
document.querySelectorAll("nav.bottom button").forEach((b) =>
  b.addEventListener("click", () => {
    document.querySelectorAll("nav.bottom button").forEach((x) => x.classList.toggle("on", x === b));
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === b.dataset.view));
    ({ home: loadHome, report: loadReport, tax: loadTax, more: loadInfo })[b.dataset.view]();
  }));
document.querySelectorAll(".tabs").forEach((t) =>
  t.addEventListener("click", (e) => {
    const b = e.target.closest("button"); if (!b) return;
    t.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
    state[t.dataset.group] = b.dataset.v;
    ({ cost: loadCost, price: loadPrices, period: loadReport })[t.dataset.group]();
  }));

// ---------------------------------------------------------------- Zuhause
const FLOW_MIN_W = 30;
function flow(key, watt, reverse) {
  const w = Math.abs(watt), on = w > FLOW_MIN_W, line = $("fl-" + key);
  line.classList.toggle("on", on);
  line.classList.toggle("rev", on && reverse);
  // mehr Leistung = schnellerer Fluss (0,5 s bei 10 kW, 2,2 s bei 100 W)
  line.style.animationDuration = on ? `${Math.max(0.5, 3.9 - 0.85 * Math.log10(w)).toFixed(2)}s` : "";
  document.querySelector(".n-" + key).classList.toggle("active", on);
}

async function loadLive() {
  const { sample: s, online, price_ct } = await api("/api/live");
  $("status").textContent = online ? "Online" : "Offline";
  $("status").className = "pill " + (online ? "ok" : "off");
  $("price").textContent = ct(price_ct);
  if (!s) return;
  const grid = s.grid_w ?? 0, bat = s.battery_w ?? 0;
  $("grid-lbl").textContent = grid > FLOW_MIN_W ? "Netzbezug" : grid < -FLOW_MIN_W ? "Einspeisung" : "Netz";
  $("grid").textContent = kw(Math.abs(grid));
  $("pv").textContent = kw(s.pv_w);
  $("bat-lbl").textContent = bat > FLOW_MIN_W ? "Batterie entlädt" : bat < -FLOW_MIN_W ? "Batterie lädt" : "Batterie";
  $("bat").textContent = kw(Math.abs(bat));
  $("soc").textContent = s.soc_pct == null ? "" : nf(0).format(s.soc_pct) + " %";
  $("soc-arc").style.strokeDasharray = `${s.soc_pct ?? 0} 100`;
  $("house").textContent = kw(s.house_w);
  // Flussrichtung: Linien sind vom Gerät zur Mitte gezeichnet, "rev" = von der Mitte zum Gerät
  flow("pv", s.pv_w ?? 0, false);
  flow("grid", grid, grid < 0);          // Bezug: Netz -> Haus, Einspeisung: Haus -> Netz
  flow("bat", bat, bat < 0);             // Entladen: Batterie -> Haus, Laden: Haus -> Batterie
  flow("house", s.house_w ?? 0, true);
}

async function loadToday() {
  const { totals: t } = await api("/api/summary?period=day");
  $("mix-pv").textContent = kwh(t.direct);
  $("mix-bat").textContent = kwh(t.bat_discharge);
  $("mix-grid").textContent = kwh(t.grid_import);
  $("mix-total").textContent = kwh(t.house);
  chart("c-mix", {
    type: "doughnut",
    data: { labels: ["Erzeugung", "Batterie", "Netz"],
            datasets: [{ data: [t.direct, t.bat_discharge, t.grid_import],
                         backgroundColor: ["#5f9e50", css("--bat"), css("--grid")], borderWidth: 0 }] },
    options: { cutout: "70%", plugins: { legend: { display: false } } },
  });
}

async function loadWeek() {
  const rows = await api("/api/daily?days=7");
  chart("c-week", {
    type: "bar",
    data: {
      labels: rows.map((r) => new Date(r.day).toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" })),
      datasets: [
        { label: "Verbrauch", data: rows.map((r) => r.house), backgroundColor: css("--house") },
        { label: "Erzeugung", data: rows.map((r) => r.pv), backgroundColor: css("--pv") },
      ],
    },
    options: { scales: { y: { ticks: { callback: (v) => v + " kWh" } } } },
  });
}

async function loadCost() {
  const { totals: t } = await api(`/api/summary?period=${state.cost}`);
  $("avg-price").textContent = ct(t.avg_price_ct);
  $("avg-without").textContent = ct(t.avg_price_without_ct);
  $("savings").textContent = eur(t.savings_eur);
  $("revenue").textContent = eur(t.revenue_eur);
  $("cost").textContent = eur(t.cost_eur);
}

async function loadPrices() {
  const rows = await api(`/api/prices?range=${state.price}`);
  const multi = ["7d", "30d"].includes(state.price);
  const now = Date.now();
  chart("c-price", {
    type: "bar",
    data: {
      labels: rows.map((r) => new Date(r.ts).toLocaleString("de-DE",
        multi ? { day: "2-digit", month: "2-digit", hour: "2-digit" } : { hour: "2-digit", minute: "2-digit" })),
      datasets: [{ label: "ct/kWh", data: rows.map((r) => r.ct), barPercentage: 1, categoryPercentage: 1,
        backgroundColor: rows.map((r) => {
          const t = new Date(r.ts).getTime();
          return t <= now && now < t + 15 * 60e3 ? css("--on") : "#9cc3d5";
        }) }],
    },
    options: { plugins: { legend: { display: false } },
               scales: { x: { ticks: { maxTicksLimit: 8 } }, y: { title: { display: true, text: "ct/kWh" } } } },
  });
  if (!rows.length) $("c-price").getContext("2d").fillText("Noch keine Preise verfügbar", 10, 20);
}

let infoCache;
const getInfo = async () => (infoCache ??= await api("/api/info"));

async function loadHome() {
  loadLive(); loadToday(); loadWeek(); loadCost();
  const dynamic = (await getInfo()).dynamic;
  $("price-card").hidden = !dynamic;
  if (dynamic) loadPrices();
}

// ---------------------------------------------------------------- Report
function shiftDate(dir) {
  const d = new Date(state.date);
  if (state.period === "day") d.setDate(d.getDate() + dir);
  if (state.period === "week") d.setDate(d.getDate() + 7 * dir);
  if (state.period === "month") d.setMonth(d.getMonth() + dir, 1);
  if (state.period === "year") d.setFullYear(d.getFullYear() + dir, 0, 1);
  state.date = d; loadReport();
}
$("prev").onclick = () => shiftDate(-1);
$("next").onclick = () => shiftDate(1);
$("date").onchange = (e) => { state.date = new Date(e.target.value); loadReport(); };

function durationText(s) {
  const m = Math.round(s / 60), d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60);
  if (d) return `${d} Tag${d > 1 ? "e" : ""}${h ? ` ${h} Std.` : ""}`;
  if (h) return `${h} Std.${m % 60 ? ` ${m % 60} Min.` : ""}`;
  return `${m} Min.`;
}

async function loadReport() {
  $("date").value = iso(state.date);
  const r = await api(`/api/summary?period=${state.period}&date=${iso(state.date)}`);
  const t = r.totals;
  const to = new Date(new Date(r.to).getTime() - 1);
  $("sum-range").textContent = new Date(r.from).toLocaleDateString("de-DE") +
    (state.period === "day" ? "" : " – " + to.toLocaleDateString("de-DE"));
  $("s-pv").textContent = kwh(t.pv); $("s-house").textContent = kwh(t.house);
  $("s-import").textContent = kwh(t.grid_import); $("s-export").textContent = kwh(t.grid_export);
  $("s-charge").textContent = kwh(t.bat_charge); $("s-discharge").textContent = kwh(t.bat_discharge);
  $("s-direct").textContent = kwh(t.direct); $("s-scr").textContent = pct(t.self_consumption_rate);
  $("s-aut").textContent = pct(t.autarky);
  const fmtTs = (d) => new Date(d).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  const notes = r.notes || [];
  const lines = notes.map((n) =>
    `<div>${fmtTs(n.ts)} – ${fmtTs(new Date(n.ts).getTime() + n.duration_s * 1000)}: ${esc(n.note)}</div>`).join("");
  $("sum-notes").hidden = !notes.length;
  if (notes.length === 1) {
    $("sum-notes").innerHTML = "⚠ " + lines.replace(/^<div>|<\/div>$/g, "");
  } else if (notes.length) {
    const filled = notes.filter((n) => n.note.includes("aus Zählerständen nachgetragen")).length;
    const total = notes.reduce((s, n) => s + n.duration_s, 0);
    const summary = `⚠ ${notes.length} Ausfälle, zusammen ${durationText(total)}` +
      (filled === notes.length ? ", alle aus Zählerständen nachgetragen"
        : filled ? `, davon ${filled} aus Zählerständen nachgetragen` : ", Daten fehlen");
    $("sum-notes").innerHTML = `<details><summary>${summary}</summary>${lines}</details>`;
  }

  if (state.period === "day") {
    chart("c-report", {
      type: "line",
      data: {
        labels: r.series.map((x) => new Date(x.ts).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })),
        datasets: [
          { label: "PV (kW)", data: r.series.map((x) => x.pv_w / 1000), borderColor: css("--pv"),
            backgroundColor: css("--pv") + "99", fill: true, pointRadius: 0, tension: 0.3 },
          { label: "Gesamtverbrauch (kW)", data: r.series.map((x) => x.house_w / 1000), borderColor: css("--house"),
            backgroundColor: css("--house") + "88", fill: true, pointRadius: 0, tension: 0.3 },
          { label: "Ladezustand (%)", data: r.series.map((x) => x.soc_pct), borderColor: css("--soc"),
            pointRadius: 0, yAxisID: "y2", tension: 0.3 },
        ],
      },
      options: { interaction: { mode: "index", intersect: false },
        scales: { x: { ticks: { maxTicksLimit: 8 } }, y: { title: { display: true, text: "kW" }, beginAtZero: true },
                  y2: { position: "right", min: 0, max: 100, grid: { display: false }, title: { display: true, text: "%" } } } },
    });
  } else {
    const fmt = state.period === "year" ? { month: "short" } : { day: "2-digit", month: "2-digit" };
    chart("c-report", {
      type: "bar",
      data: {
        labels: r.series.map((x) => new Date(x.ts).toLocaleDateString("de-DE", fmt)),
        datasets: [
          { label: "Erzeugung", data: r.series.map((x) => x.pv), backgroundColor: css("--pv") },
          { label: "Verbrauch", data: r.series.map((x) => x.house), backgroundColor: css("--house") },
          { label: "Netzbezug", data: r.series.map((x) => x.grid_import), backgroundColor: css("--grid") },
          { label: "Einspeisung", data: r.series.map((x) => x.grid_export), backgroundColor: "#8bc48a" },
        ],
      },
      options: { scales: { y: { title: { display: true, text: "kWh" } } } },
    });
  }
}

// ---------------------------------------------------------------- Steuer
$("tprev").onclick = () => { state.year--; loadTax(); };
$("tnext").onclick = () => { state.year++; loadTax(); };
$("year").onchange = (e) => { state.year = +e.target.value; loadTax(); };

async function loadTax() {
  $("year").value = state.year;
  $("csv").href = `/api/tax.csv?year=${state.year}`;
  const r = await api(`/api/tax?year=${state.year}`);
  const head = "<tr>" + r.columns.map(([, l]) => `<th>${l}</th>`).join("") + "</tr>";
  const body = r.rows.map((row) => "<tr>" + r.columns.map(([k]) =>
    `<td>${k === "month" ? row[k] : nf(k.endsWith("eur") ? 2 : 1).format(row[k])}</td>`).join("") + "</tr>").join("");
  $("tax-table").innerHTML = head + body;
  $("tax-sources").textContent = r.sources.length
    ? "Datenquellen: " + r.sources.map((s) => `${s.source} (${s.viertelstunden} Viertelstunden)`).join(", ") +
      ". Einspeisevergütung: " + r.tariffs.map((x, n) =>
        `${n ? "ab " + new Date(x.valid_from).toLocaleDateString("de-DE") + " " : ""}${nf(2).format(x.feed_in_ct)} ct/kWh`).join(", ") + "."
    : "Für dieses Jahr liegen keine Daten vor.";
}

// ---------------------------------------------------------------- Mehr
// ---------------------------------------------------------------- EEBUS
const EB_VALUES = {
  pv_power_w: ["PV-Leistung", kw], pv_yield_wh: ["PV-Ertrag gesamt", (v) => kwh(v / 1000)],
  battery_power_w: ["Batterie (+ lädt)", kw], battery_soc_pct: ["Ladezustand", (v) => nf(0).format(v) + " %"],
  battery_charged_wh: ["Batterie geladen gesamt", (v) => kwh(v / 1000)],
  battery_discharged_wh: ["Batterie entladen gesamt", (v) => kwh(v / 1000)],
  grid_power_w: ["Netz (+ Bezug)", kw], grid_consumed_wh: ["Netzbezug gesamt", (v) => kwh(v / 1000)],
  grid_feedin_wh: ["Einspeisung gesamt", (v) => kwh(Math.abs(v) / 1000)],
};
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

async function loadEebus() {
  const s = await api("/api/eebus");
  const pill = $("eb-status");
  if (!s.reachable) {
    pill.textContent = "nicht aktiv"; pill.className = "pill";
    $("eb-body").innerHTML = `<p class="muted">Der EEBUS-Dienst ist nicht erreichbar (${esc(s.url)}).
      Er wird für die lokale Verbindung zum Wechselrichter benötigt und läuft nur auf einem Linux-Docker-Host.</p>`;
    return;
  }
  pill.textContent = s.connected ? "verbunden" : s.remote_ski ? "nicht verbunden" : "kein Gerät gewählt";
  pill.className = "pill " + (s.connected ? "ok" : "off");
  const list = [...(s.mdns || [])];
  if (s.remote_ski && !list.some((m) => m.ski === s.remote_ski))
    list.unshift({ name: "Gewähltes Gerät", ski: s.remote_ski, addresses: [`SKI ${s.remote_ski}`] });
  const devices = list.map((m) => `<tr><td>${esc(m.name.replace(/\\/g, ""))}<br><small class="muted">${esc((m.addresses || []).filter((a) => a.includes(".") || a.startsWith("SKI")).join(", "))}</small></td>
      <td>${m.ski === s.remote_ski ? "<b>gewählt</b>" : `<button class="btn small" data-ski="${esc(m.ski)}">Verbinden</button>`}</td></tr>`).join("");
  const vals = Object.entries(EB_VALUES).filter(([k]) => s.values?.[k])
    .map(([k, [label, f]]) => `<tr><td>${label}</td><td>${f(s.values[k].v)}</td></tr>`).join("");
  $("eb-body").innerHTML = `
    <table class="sum">
      <tr><td>Kopplungsstatus</td><td>${esc(s.pairing || "–")}</td></tr>
      <tr><td>Eigene Kennung (SKI)</td><td><code>${esc(s.own_ski)}</code></td></tr>
    </table>
    ${s.pairing?.includes("abgelehnt") ? `<p class="err">Der Wechselrichter vertraut Heimstrom noch nicht. Bei der Vitocharge VX3:
      ViGuide-App → EEBUS → Externes EMS → „Heimstrom-EMS“ wählen. Achtung: ersetzt eine bestehende Kopplung (z. B. gridBox).</p>` : ""}
    <h3>Gefundene EEBUS-Geräte</h3>
    <table class="grid">${devices || "<tr><td>Keine Geräte gefunden.</td></tr>"}</table>
    ${s.remote_ski ? `<p><button class="btn small" data-ski="">Verbindung trennen</button></p>` : ""}
    ${vals ? `<h3>Aktuelle Werte</h3><table class="sum">${vals}</table>` : ""}
    <details><summary>Technische Details</summary><pre>${esc(JSON.stringify({ entities: s.entities, use_cases: s.use_cases, events: (s.events || []).slice(-15) }, null, 2))}</pre></details>`;
}

$("eb-body").addEventListener("click", async (e) => {
  const ski = e.target.dataset?.ski; if (ski === undefined) return;
  if (ski && !confirm("Mit diesem Gerät per EEBUS verbinden? Am Gerät muss die Kopplung anschließend bestätigt werden.")) return;
  const r = await fetch("/api/eebus/remote", { method: "POST", headers: { "Content-Type": "application/json" },
                                              body: JSON.stringify({ ski }) });
  if (!r.ok) alert((await r.json()).detail);
  loadEebus();
});

async function loadInfo() {
  loadImport();
  loadEebus();
  loadSettings();
  const i = await getInfo();
  $("info").innerHTML = [["Datenquelle", i.driver], ["Zeitzone", i.tz]]
    .map(([k, v]) => `<tr><td>${k}</td><td>${esc(v)}</td></tr>`).join("");
}

// ---------------------------------------------------------------- Einstellungen
let tariffList = [];
const tariffText = (t) => t.mode === "dynamic"
  ? `Börse × ${nf(2).format(1 + t.vat)} + ${nf(2).format(t.surcharge_ct)} ct`
  : `Festpreis ${ct(t.import_ct)}`;

async function loadSettings() {
  const s = await api("/api/settings");
  const f = $("sys-form");
  for (const k of ["name", "pv_kwp", "battery_kwh"]) f.elements[k].value = s.system[k];
  tariffList = s.tariffs;
  const first = tariffList[0]?.valid_from;
  $("tariffs").innerHTML = "<tr><th>Gültig ab</th><th>Bezug</th><th>Einspeisung</th><th></th></tr>" +
    tariffList.map((t) => `<tr><td>${t.valid_from === first ? "Beginn" : new Date(t.valid_from).toLocaleDateString("de-DE")}</td>
      <td>${tariffText(t)}</td><td>${ct(t.feed_in_ct)}</td>
      <td><button class="btn small" data-edit="${t.valid_from}">Ändern</button>
      ${tariffList.length > 1 ? `<button class="btn small" data-tdel="${t.valid_from}">Löschen</button>` : ""}</td></tr>`).join("");
}

function tariffMode() {
  const dyn = $("tariff-form").elements.mode.value === "dynamic";
  document.querySelectorAll("#tariff-form .dyn-only, #tariff-form .l-dyn").forEach((e) => (e.hidden = !dyn));
  document.querySelectorAll("#tariff-form .l-fixed").forEach((e) => (e.hidden = dyn));
}

function editTariff(t, isNew) {
  const f = $("tariff-form"), el = f.elements;
  el.replace.value = isNew ? "" : t.valid_from;
  el.valid_from.value = isNew ? new Date().toISOString().slice(0, 10) : t.valid_from;
  el.mode.value = t.mode;
  el.import_ct.value = t.import_ct;
  el.surcharge_ct.value = t.surcharge_ct;
  el.vat_pct.value = Math.round(t.vat * 100);
  el.feed_in_ct.value = t.feed_in_ct;
  tariffMode();
  f.hidden = false;
  $("tariff-new").hidden = true;
  f.scrollIntoView({ behavior: "smooth", block: "center" });
}

const closeTariff = () => { $("tariff-form").hidden = true; $("tariff-new").hidden = false; };
const settingsChanged = () => { infoCache = null; loadSettings(); };

async function send(url, method, body) {
  const r = await fetch(url, { method, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  if (!r.ok) {
    const d = (await r.json()).detail;
    throw new Error(Array.isArray(d) ? d.map((x) => x.msg).join(", ") : d);
  }
  return r.json();
}

$("sys-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const el = e.target.elements;
  try {
    await send("/api/settings/system", "PUT", { name: el.name.value, pv_kwp: +el.pv_kwp.value, battery_kwh: +el.battery_kwh.value });
    $("sys-msg").textContent = "Gespeichert"; $("sys-msg").className = "ok";
    settingsChanged();
  } catch (err) { $("sys-msg").textContent = err.message; $("sys-msg").className = "err"; }
});

$("tariff-form").elements.mode.addEventListener("change", tariffMode);
$("tariff-cancel").addEventListener("click", closeTariff);
$("tariff-new").addEventListener("click", () => editTariff(tariffList.at(-1), true));
$("tariffs").addEventListener("click", async (e) => {
  const edit = e.target.dataset.edit, del = e.target.dataset.tdel;
  if (edit) editTariff(tariffList.find((t) => t.valid_from === edit), false);
  if (del && confirm("Diesen Tarif löschen? Für seinen Zeitraum gilt dann der vorherige Tarif.")) {
    try { await send(`/api/settings/tariffs/${del}`, "DELETE"); settingsChanged(); } catch (err) { alert(err.message); }
  }
});
$("tariff-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const el = e.target.elements;
  const body = { valid_from: el.valid_from.value, mode: el.mode.value, import_ct: +el.import_ct.value,
                 surcharge_ct: +el.surcharge_ct.value || 0, vat: (+el.vat_pct.value || 0) / 100,
                 feed_in_ct: +el.feed_in_ct.value };
  const replace = el.replace.value ? `?replace=${el.replace.value}` : "";
  try { await send(`/api/settings/tariffs${replace}`, "PUT", body); closeTariff(); settingsChanged(); }
  catch (err) { alert(err.message); }
});

// ---------------------------------------------------------------- Import
const SOURCE_LABEL = { gridx: "gridX-Historie", local: "Lokal gemessen", demo: "Demo-Daten", import: "CSV-Import" };

async function loadImport() {
  const o = await api("/api/import/overview");
  $("csv-help").textContent = o.csv_help;
  $("raw-days").textContent = o.raw_days ? `${o.raw_days} gridX-Tagesdateien gesichert. ` : "";
  $("raw-dl").hidden = !o.raw_days;
  $("overlaps").hidden = !o.overlaps.length;
  $("overlaps").textContent = o.overlaps.length
    ? "Achtung: Importierte Monatswerte überschneiden sich mit eigenen Messungen und werden dort doppelt gezählt (" +
      o.overlaps.map((x) => new Date(x.ts).toLocaleDateString("de-DE", { month: "long", year: "numeric" })).join(", ") +
      "). Lösung: diesen Zeitraum im gridX-Portal in Tages- oder 15-Minuten-Auflösung exportieren und erneut importieren."
    : "";
  $("sources").innerHTML = o.sources.length
    ? "<tr><th>Quelle</th><th>von</th><th>bis</th><th>Viertelstunden</th><th></th></tr>" +
      o.sources.map((s) => `<tr><td>${SOURCE_LABEL[s.source] ?? s.source}</td>
        <td>${new Date(s.von).toLocaleDateString("de-DE")}</td><td>${new Date(s.bis).toLocaleDateString("de-DE")}</td>
        <td>${nf(0).format(s.viertelstunden)}</td>
        <td>${s.source === "local" ? "" : `<button class="btn small" data-del="${s.source}">Löschen</button>`}</td></tr>`).join("")
    : "<tr><td>Noch keine Daten.</td></tr>";
  if (o.running) watchJob(o.running);
}

$("sources").addEventListener("click", async (e) => {
  const src = e.target.dataset?.del; if (!src) return;
  if (!confirm(`Alle Daten der Quelle „${SOURCE_LABEL[src] ?? src}“ aus der Datenbank löschen? ` +
               "Gesicherte Rohdaten-Dateien bleiben erhalten.")) return;
  await fetch(`/api/import/source/${src}`, { method: "DELETE" });
  loadImport();
});

$("gridx-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  const r = await fetch("/api/import/gridx", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: f.get("username"), password: f.get("password"), since: f.get("since") }),
  });
  e.target.password.value = "";
  const body = await r.json();
  if (!r.ok) { $("job").hidden = false; $("job-msg").textContent = body.detail; return; }
  watchJob(body.id);
});

function watchJob(id) {
  $("job").hidden = false;
  $("job-cancel").hidden = false;
  $("job-cancel").onclick = () => fetch(`/api/import/jobs/${id}/cancel`, { method: "POST" });
  const tick = async () => {
    const j = await api(`/api/import/jobs/${id}`);
    $("job-bar").style.width = Math.round((j.progress ?? 0) * 100) + "%";
    $("job-msg").textContent = j.message;
    $("job-msg").className = j.state === "error" ? "err" : j.state === "done" ? "ok" : "";
    if (j.state === "running") return setTimeout(tick, 1500);
    $("job-cancel").hidden = true;
    if (j.result?.fields && Object.keys(j.result.fields).length) {
      $("job-fields").hidden = false;
      $("job-fields").querySelector("pre").textContent = JSON.stringify(j.result.fields, null, 2);
    }
    loadImport();
  };
  tick();
}

$("file-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("file-msg").textContent = "Importiere …"; $("file-msg").className = "";
  const r = await fetch("/api/import/file", { method: "POST", body: new FormData(e.target) });
  const body = await r.json();
  $("file-msg").textContent = r.ok ? body.message : body.detail;
  $("file-msg").className = r.ok ? "ok" : "err";
  if (r.ok) { e.target.reset(); loadImport(); }
});

loadHome();
setInterval(() => document.getElementById("home").classList.contains("active") && loadLive(), 10000);
