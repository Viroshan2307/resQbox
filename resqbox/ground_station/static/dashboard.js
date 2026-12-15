// resQbox ground station dashboard: renders the snapshot pushed over /ws.
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
let S = null, selected = null, map = null, layers = {}, fitted = false, clockSkew = 0;

function initMap() {
  try {
    map = L.map("map", { zoomControl: true }).setView([11.265, 78.32], 12);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(map);
    layers.static = L.layerGroup().addTo(map);
    layers.dyn = L.layerGroup().addTo(map);
  } catch (e) {
    $("#map").innerHTML = '<p class="muted" style="padding:20px">Map unavailable (no internet for map tiles). Everything else still works.</p>';
  }
}

function state(a) {
  if (a.resolved_at) return ["resolved", "RESOLVED"];
  if (a.escalated_at && !a.volunteer_id) return ["escalated", "DISPATCHER NEEDED"];
  if (a.volunteer_id) return ["volunteer", "VOLUNTEER COMING"];
  if (a.dispatched_at) return ["dispatched", "AMBULANCE DISPATCHED"];
  return ["new", "NEW"];
}
const ago = (ts) => { const s = Math.max(0, (Date.now() / 1000 - clockSkew) - ts); return s < 60 ? `${s.toFixed(0)}s` : `${Math.floor(s / 60)}m ${Math.floor(s % 60)}s`; };
const clock = (ts) => new Date(ts * 1000).toLocaleTimeString();

function render() {
  if (!S) return;
  const vols = Object.fromEntries(S.volunteers.map((v) => [v.id, v]));
  // banner
  const esc_ = S.alerts.filter((a) => a.escalated_at && !a.volunteer_id && !a.resolved_at);
  $("#banner").innerHTML = esc_.map((a) => `<div class="esc">⚠ Alert #${a.id} needs a human dispatcher: no volunteer has accepted after ${S.timers.dispatcher_flag_s}s.</div>`).join("");
  // alert list
  if (S.alerts.length) {
    if (selected === null || !S.alerts.find((a) => a.id === selected)) selected = S.alerts[0].id;
    $("#alerts").innerHTML = S.alerts.map((a) => {
      const [cls, label] = state(a);
      return `<div class="card ${a.id === selected ? "sel" : ""}" data-id="${a.id}">
        <div class="row"><b>#${a.id} ${esc(a.device_label)}</b><span class="chip ${cls}">${label}</span></div>
        <div class="row muted"><span>${a.flags.join(" + ")} · first via ${esc(a.first_path)}</span><span class="since" data-ts="${a.crash_time}">${ago(a.crash_time)} ago</span></div></div>`;
    }).join("");
    document.querySelectorAll("#alerts .card").forEach((el) => el.onclick = () => { selected = +el.dataset.id; render(); });
  }
  renderDetail(vols);
  renderMap(vols);
  // rejected
  $("#rejected").innerHTML = S.rejected.length ? `<table><tr><th>time</th><th>via</th><th>reason</th></tr>` +
    S.rejected.map((r) => `<tr><td>${clock(r.ts)}</td><td>${esc(r.path)}</td><td>${esc(r.reason)}</td></tr>`).join("") + `</table>` : '<p class="muted">None.</p>';
}

function renderDetail(vols) {
  const a = S.alerts.find((x) => x.id === selected);
  if (!a) { $("#detail").innerHTML = ""; return; }
  const r = a.report;
  const t0 = a.crash_time;
  const rel = (ts) => `+${(ts - t0).toFixed(1)}s`;
  const accepted = a.volunteer_id ? vols[a.volunteer_id] : null;
  const paths = [...new Set(a.receptions.map((x) => x.path.split(":")[0]))];
  $("#detail").innerHTML = `
    <h2>Alert #${a.id} detail</h2>
    <div class="card" style="cursor:default">
      <div class="row"><h3>${esc(a.device_label)} <span class="muted">${a.device_id_hex}</span></h3>
        <span class="chip sev-${a.severity || "unknown"}" title="Heuristic hint from peak g, speed and rollover; not a medical triage">severity: ${a.severity || "unknown"}</span></div>
      <div class="facts">
        <div><span>since crash</span><b class="since" data-ts="${a.crash_time}">${ago(a.crash_time)}</b></div>
        <div><span>ambulance ETA</span><b>${a.eta_min ?? "–"} min</b></div>
        <div><span>volunteer</span><b>${accepted ? esc(accepted.name.split(" ").slice(0, 2).join(" ")) : "none yet"}</b></div>
        <div><span>position</span><b>${a.lat.toFixed(5)}, ${a.lon.toFixed(5)}</b></div>
        <div><span>copies received</span><b>${a.receptions.length}</b></div>
        <div><span>paths</span><b>${paths.map((p) => `<span class="path-${p}">${p}</span>`).join(", ")}</b></div>
      </div>
      ${r ? `<div class="muted">Full report: ${r.peak_g.toFixed(1)} g peak · ${r.speed_before_kmh.toFixed(0)} km/h before · tilt ${r.tilt_deg}° · ${r.vehicle_type} · ${r.occupants} occupant(s)${r.hazardous_cargo ? " · <b style='color:var(--red)'>HAZARDOUS CARGO</b>" : ""} · box battery ${r.battery_pct}% · detected ${r.detect_ms} ms after impact</div>` : '<div class="muted">Full report not received yet.</div>'}
      <div style="margin-top:8px">${a.resolved_at ? "" : `<button data-resolve="${a.id}">Close alert</button>`}</div>
    </div>
    <h2>Timeline <span class="muted">(seconds after the box sent the alert)</span></h2>
    <ul class="timeline">${a.events.map((e) => `<li class="${e.kind}"><span class="t">${rel(e.ts)}</span>${esc(e.text)}</li>`).join("")}</ul>
    <h2>Volunteers by distance</h2>
    <table><tr><th>#</th><th>vehicle</th><th>distance</th><th>status</th><th></th></tr>
    ${a.ranked_volunteers.map((v, i) => {
      const n = a.notified.indexOf(v.id);
      const st = a.volunteer_id === v.id ? '<b style="color:var(--green)">accepted</b>' : n >= 0 ? `notified (${n + 1})` : "–";
      const btn = !a.volunteer_id && !a.resolved_at ? `<button data-accept="${a.id}:${v.id}" title="Simulate this driver pressing Accept in a phone app">Accept (app)</button>` : "";
      return `<tr><td>${i + 1}</td><td>${esc(v.name)}</td><td>${v.distance_km} km ${v.compass}</td><td>${st}</td><td>${btn}</td></tr>`;
    }).join("")}</table>
    <h2>Mock control-room hand-offs</h2>
    ${a.handoffs.map((h) => `<details><summary><b>${h.service}</b> ${esc(h.payload.service_name)} <span class="muted">${clock(h.ts)}${h.payload.update ? " · update: " + esc(h.payload.update) : ""}</span></summary><pre>${esc(JSON.stringify(h.payload, null, 2))}</pre></details>`).join("")}
    <h2>Copies received</h2>
    <table><tr><th>at</th><th>packet</th><th>path</th><th>retry</th><th></th></tr>
    ${a.receptions.map((x) => `<tr><td>${rel(x.received_at)}</td><td>${x.ptype}</td><td class="path-${x.path.split(":")[0]}">${esc(x.path)}</td><td>${x.retry}</td><td class="muted">${x.duplicate ? "duplicate, merged" : "first"}</td></tr>`).join("")}</table>`;
  document.querySelectorAll("[data-accept]").forEach((b) => b.onclick = async () => {
    const [aid, vid] = b.dataset.accept.split(":");
    await fetch(`/api/alerts/${aid}/accept`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ volunteer_id: +vid }) });
  });
  document.querySelectorAll("[data-resolve]").forEach((b) => b.onclick = () => fetch(`/api/alerts/${b.dataset.resolve}/resolve`, { method: "POST" }));
}

function renderMap(vols) {
  if (!map) return;
  layers.static.clearLayers(); layers.dyn.clearLayers();
  S.ambulance_bases.forEach((b) => L.marker([b.lat, b.lon], { icon: L.divIcon({ className: "", html: '<div class="bmark">✚</div>', iconSize: [18, 18] }) })
    .bindTooltip(esc(b.name)).addTo(layers.static));
  const acc = new Set(S.alerts.filter((a) => !a.resolved_at).map((a) => a.volunteer_id));
  S.volunteers.forEach((v) => L.marker([v.lat, v.lon], { icon: L.divIcon({ className: "", html: `<div class="vmark ${v.kind === "ambulance" ? "amb" : ""} ${acc.has(v.id) ? "acc" : ""}"></div>`, iconSize: [14, 14] }) })
    .bindTooltip(esc(v.name)).addTo(layers.static));
  S.alerts.filter((a) => !a.resolved_at).forEach((a) => {
    L.marker([a.lat, a.lon], { icon: L.divIcon({ className: "", html: '<div class="pulse"></div>', iconSize: [18, 18] }), zIndexOffset: 1000 })
      .bindTooltip(`#${a.id} ${esc(a.device_label)}`).addTo(layers.dyn).on("click", () => { selected = a.id; render(); });
    if (a.volunteer_id && vols[a.volunteer_id]) {
      const v = vols[a.volunteer_id];
      L.polyline([[v.lat, v.lon], [a.lat, a.lon]], { color: "#3fb950", dashArray: "6 6", weight: 3 }).addTo(layers.dyn);
    }
  });
  if (!fitted && S.alerts.length) { map.setView([S.alerts[0].lat, S.alerts[0].lon], 13); fitted = true; }
}

function connect() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  ws.onopen = () => { $("#conn").className = "conn on"; $("#conn").textContent = "live"; };
  ws.onclose = () => { $("#conn").className = "conn off"; $("#conn").textContent = "offline"; setTimeout(connect, 1500); };
  ws.onmessage = (m) => {
    const msg = JSON.parse(m.data);
    if (msg.type === "snapshot") { S = msg.data; clockSkew = Date.now() / 1000 - S.now; render(); }
  };
}

async function pollSim() {
  try {
    const r = await (await fetch("/api/sim")).json();
    const s = r.satellite;
    if (s) {
      $("#satstats").textContent = `sat up ${s.stats.up_sent} (${s.stats.up_lost} lost) · down ${s.stats.down_sent} (${s.stats.down_lost} lost) · delay ${s.delay_min}-${s.delay_max}s`;
      $("#loss").value = String(s.loss);
      $("#block").classList.toggle("on", s.blocked);
      $("#block").textContent = s.blocked ? "Satellite BLOCKED" : "Block satellite";
    } else $("#satstats").textContent = "satellite simulator not running";
    const l = r.lora;
    $("#lorastats").textContent = l ? `LoRa SF${l.sf} · ${l.range_km} km · ${l.nodes} nodes` : "";
  } catch (e) {}
}
$("#loss").onchange = (e) => fetch("/api/sim/satellite", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ loss: +e.target.value }) }).then(pollSim);
$("#block").onclick = () => fetch("/api/sim/satellite", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ blocked: !$("#block").classList.contains("on") }) }).then(pollSim);

setInterval(() => document.querySelectorAll(".since").forEach((el) => el.textContent = ago(+el.dataset.ts) + (el.tagName === "SPAN" ? " ago" : "")), 1000);
setInterval(pollSim, 2000);
initMap(); connect(); pollSim();
