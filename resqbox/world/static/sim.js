// resQbox interactive simulation front end. All state comes from the server over /ws/world.
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
// Each browser gets its own simulation ("room"), kept in the URL so a refresh or a shared link returns to it.
const ROOM = (() => {
  const u = new URL(location.href);
  let r = u.searchParams.get("room");
  if (!r || !/^[A-Za-z0-9-]{3,24}$/.test(r)) {
    r = Math.random().toString(36).slice(2, 8);
    u.searchParams.set("room", r);
    history.replaceState(null, "", u);
  }
  return r;
})();
const withRoom = (url) => url + (url.includes("?") ? "&" : "?") + "room=" + encodeURIComponent(ROOM);
const post = (url, body) => fetch(withRoom(url), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) })
  .then(async (r) => { if (!r.ok) { const j = await r.json().catch(() => ({})); toast(j.detail || r.statusText); } return r; });
const ICON = { car: "🚗", bus: "🚌", truck: "🚚", two_wheeler: "🏍️", ambulance: "🚑" };
let ST = null, W = null, STN = null, map, L_ = {}, markers = {}, ambMarkers = {}, ambPaths = {}, loraCircles = {};
let dismissed = new Set(), osrmTried = false, fitted = false, linkLayer = null;
const HOPC = ["#58a6ff", "#bc8cff", "#ff9f43", "#f85149", "#e3b341"];

function toast(msg) { const f = $("#feed"); f.insertAdjacentHTML("afterbegin", `<li class="crash">⚠ ${esc(msg)}</li>`); }
function setHTML(el, html) { if (el && el._h !== html) { el.innerHTML = html; el._h = html; } }
const fmt = (s) => s == null ? "–" : s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`;

// ---------------------------------------------------------------- map
function initMap() {
  map = L.map("map", { zoomControl: true, preferCanvas: false }).setView([11.265, 78.27], 12);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' }).addTo(map);
  L_.static = L.layerGroup().addTo(map);
  L_.dyn = L.layerGroup().addTo(map);
}

function drawStatic() {
  L_.static.clearLayers();
  ST.zones.forEach((z) => L.polygon(z.polygon, { color: "#f85149", weight: 1.5, fillColor: "#f85149", fillOpacity: 0.22 })
    .bindTooltip(esc(z.name), { sticky: true }).addTo(L_.static));
  ST.routes.forEach((r) => {
    L.polyline(r.points, { color: "#000", weight: 7, opacity: 0.5 }).addTo(L_.static);
    L.polyline(r.points, { color: "#e3b341", weight: 4, opacity: 0.9 }).bindTooltip(esc(r.name), { sticky: true }).addTo(L_.static);
  });
  ST.hospitals.forEach((h) => L.marker([h.lat, h.lon], { icon: L.divIcon({ className: "", html: '<div class="poi">🏥</div>', iconSize: [20, 20] }) })
    .bindTooltip(esc(h.name)).addTo(L_.static));
  ST.bases.forEach((b) => L.marker([b.lat, b.lon], { icon: L.divIcon({ className: "", html: '<div class="poi base">✚</div>', iconSize: [16, 16], iconAnchor: [-6, 20] }) })
    .bindTooltip(esc(b.name)).addTo(L_.static));
  $("#region").textContent = ST.region;
  $("#roadsrc").textContent = "roads: " + ST.road_source;
  if (!fitted) { map.fitBounds(L.featureGroup(ST.routes.map((r) => L.polyline(r.points))).getBounds().pad(0.05)); fitted = true; }
  $("#ctype").innerHTML = Object.entries(ST.crash_types).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("");
  if (!osrmTried && ST.road_source.startsWith("approximate")) { osrmTried = true; fetchRealRoads(); }
}

// Ask the public OSRM router (OpenStreetMap data) for the real road geometry. Optional: offline keeps the approximate roads.
async function fetchRealRoads() {
  try {
    const out = {}; let prevEnd = null;
    for (const [rid, wps] of Object.entries(ST.waypoints)) {
      const pts = wps.map((p, i) => (i === 0 && prevEnd ? prevEnd : p));
      const coords = pts.map((p) => `${p[1]},${p[0]}`).join(";");
      const r = await fetch(`https://router.project-osrm.org/route/v1/driving/${coords}?overview=full&geometries=geojson`);
      if (!r.ok) throw new Error("router " + r.status);
      const j = await r.json();
      if (!j.routes || !j.routes.length) throw new Error("no route");
      out[rid] = j.routes[0].geometry.coordinates.map((c) => [c[1], c[0]]);
      prevEnd = out[rid][out[rid].length - 1];
      await new Promise((res) => setTimeout(res, 1100));   // be polite to the public demo server
    }
    const r = await post("/api/world/roads", { routes: out, source: "OpenStreetMap via OSRM" });
    if (r.ok) toast("Loaded the real road geometry from OpenStreetMap (OSRM)");
  } catch (e) {
    console.warn("real roads unavailable, using approximate paths", e);
  }
}

function vehIcon(v) {
  const cls = ["veh", v.is_user ? "user" : "", v.board ? "board" : "", v.asleep ? "asleep" : "", v.state, v.carrying ? "carry" : "", v.held ? "held" : ""].join(" ");
  return L.divIcon({ className: "", html: `<div class="vwrap"><div class="${cls}">${ICON[v.kind] || "🚗"}</div></div>`, iconSize: [30, 30], iconAnchor: [15, 15] });
}

function drawWorld() {
  const seen = new Set();
  W.vehicles.forEach((v) => {
    seen.add(v.id);
    const key = [v.state, v.is_user, v.carrying > 0, v.kind, v.held, v.asleep].join("|");
    let m = markers[v.id];
    if (!m) {
      const drag = !!(v.is_user || v.board);
      m = markers[v.id] = L.marker([v.lat, v.lon], { icon: vehIcon(v), zIndexOffset: v.is_user ? 900 : v.board ? 800 : 500, draggable: drag }).addTo(L_.dyn);
      m.on("click", () => { $("#cveh").value = v.id; drawMoveCtl(); });
      if (drag) {
        m.on("dragstart", () => { m._drag = true; });
        m.on("dragend", async () => { const p = m.getLatLng(); await moveVehicle(v.id, p.lat, p.lng); m._drag = false; });
      }
    } else if (!m._drag) m.setLatLng([v.lat, v.lon]);
    if ((v.is_user || v.board) && m.dragging) { if (v.state === "driving") m.dragging.enable(); else m.dragging.disable(); }
    if (m._k !== key) { m.setIcon(vehIcon(v)); m._k = key; }
    m.bindTooltip(`${esc(v.name)}${v.board ? "<br><b>real ESP32 firmware (Wokwi)</b>, drag to move" + (v.asleep ? "<br><b>its Wokwi tab is quiet</b> (background tab? click it)" : "") : ""}<br>${v.state}${v.state === "driving" ? `, ${Math.round(v.speed)} km/h` : ""}<br>${v.in_network ? "mobile signal" : "<b>no mobile signal</b>"}${v.carrying ? "<br>carrying an alert copy" : ""}${v.relaying ? "<br>broadcasting station confirmation" : ""}`);
  });
  Object.keys(markers).forEach((id) => { if (!seen.has(+id)) { L_.dyn.removeLayer(markers[id]); delete markers[id]; } });
  // LoRa reach around active crashes
  const active = new Set();
  W.sessions.filter((s) => ["countdown", "sending"].includes(s.state)).forEach((s) => {
    active.add(s.id);
    if (!loraCircles[s.id]) loraCircles[s.id] = L.circle([s.lat, s.lon], { radius: W.lora.range_km * 1000, color: "#58a6ff", weight: 2, dashArray: "8 8", fillOpacity: 0.05 }).addTo(L_.dyn);
    loraCircles[s.id].setRadius(W.lora.range_km * 1000);
    loraCircles[s.id].setStyle({ opacity: s.lora_off ? 0.15 : 1, fillOpacity: s.lora_off ? 0 : 0.05 });
  });
  // LoRa reach of each firmware volunteer unit
  W.vehicles.filter((v) => v.board).forEach((v) => {
    const k = "u" + v.id;
    active.add(k);
    if (!loraCircles[k]) loraCircles[k] = L.circle([v.lat, v.lon], { radius: W.lora.range_km * 1000, color: "#3fb950", weight: 1, dashArray: "3 6", fillOpacity: 0.02 }).addTo(L_.dyn);
    loraCircles[k].setLatLng([v.lat, v.lon]).setRadius(W.lora.range_km * 1000);
  });
  Object.keys(loraCircles).forEach((id) => { if (!active.has(+id) && !active.has(id)) { L_.dyn.removeLayer(loraCircles[id]); delete loraCircles[id]; } });
  // LoRa hops (last few seconds)
  if (!linkLayer) linkLayer = L.layerGroup().addTo(map);
  linkLayer.clearLayers();
  W.links.forEach(([age, a, b, h]) => L.polyline([a, b], { color: HOPC[Math.min(h, HOPC.length - 1)], weight: 3, opacity: Math.max(0.15, 1 - age / 6) })
    .bindTooltip(h === 0 ? "direct from the crashed car" : `relay hop ${h}`).addTo(linkLayer));
  $("#lorareach").textContent = `LoRa reach ${W.lora.range_km} km`;
  // ambulances
  W.ambulances.forEach((a) => {
    if (!ambMarkers[a.id]) ambMarkers[a.id] = L.marker([a.lat, a.lon], { icon: L.divIcon({ className: "", html: '<div class="amb">🚑</div>', iconSize: [24, 24] }), zIndexOffset: 1000 }).addTo(L_.dyn);
    ambMarkers[a.id].setLatLng([a.lat, a.lon]).bindTooltip(`Ambulance ${a.id} (${a.state.replace("_", " ")})${a.eta_min != null ? `<br>ETA ${a.eta_min} min (real-world)` : ""}`);
    const pk = a.state;
    if (!ambPaths[a.id] || ambPaths[a.id]._k !== pk) {
      if (ambPaths[a.id]) L_.dyn.removeLayer(ambPaths[a.id]);
      ambPaths[a.id] = L.polyline(a.path, { color: a.state === "to_scene" ? "#fff" : "#bc8cff", weight: 3, dashArray: "4 8" }).addTo(L_.dyn);
      ambPaths[a.id]._k = pk;
    }
  });
  const live = new Set(W.ambulances.map((a) => a.id));
  Object.keys(ambMarkers).forEach((id) => { if (!live.has(+id)) { L_.dyn.removeLayer(ambMarkers[id]); L_.dyn.removeLayer(ambPaths[id]); delete ambMarkers[id]; delete ambPaths[id]; } });
  // network banner for the user's car
  const u = W.vehicles.find((v) => v.is_user);
  setHTML($("#netbanner"), !u ? "" : u.in_network
    ? `<div class="b ok">📶 Your car: mobile network available</div>`
    : `<div class="b dead">📵 NO NETWORK ZONE: resQbox black box active (LoRa + satellite standby)</div>`);
  // vehicle selector
  const opts = W.vehicles.filter((v) => v.state !== "crashed").map((v) => `<option value="${v.id}">${v.is_user ? "★ " : ""}${esc(v.name)}</option>`).join("");
  const sel = $("#cveh"), keep = sel.value;
  if (sel._h !== opts) { sel.innerHTML = opts; sel._h = opts; if ([...sel.options].some((o) => o.value === keep)) sel.value = keep; }
}

// ---------------------------------------------------------------- driver popups
function drawPopups() {
  const box = $("#popups");
  const live = W.popups.filter((p) => !dismissed.has(`${p.vehicle_id}:${p.session_id}`) && !["declined", "no_answer"].includes(p.state));
  const html = live.map((p) => {
    const k = `${p.vehicle_id}:${p.session_id}`;
    let body;
    if (p.state === "pending") body = `<div class="alert">⚠ CRASH ALERT</div>
      <div class="row"><span class="arrow" style="transform:rotate(${p.bearing}deg)">⬆</span><span><span class="dist">${p.distance_km.toFixed(1)} km</span> ${p.compass}<br><span class="small">${esc(p.flags.join(", "))}</span></span></div>
      <div class="small">${esc(p.crash_vehicle)} needs help</div>`;
    else if (p.state === "asking") body = `<div style="color:#ffcf66;font-weight:800">⏳ ACCEPT SENT TO THE BOARD</div><div class="small">Waiting for the Wokwi board to sign its Accept and send it over LoRa. If this stays, open that board's Wokwi tab.</div>`;
    else if (p.state === "accepted" && p.vehicle_state === "on_scene") body = `<div style="color:#7CFC9A;font-weight:800">✔ ARRIVED AT THE CRASH</div><div class="small">${esc(p.vehicle)} is at ${esc(p.crash_vehicle)}</div>`;
    else if (p.state === "accepted") body = `<div style="color:#7CFC9A;font-weight:800">✔ ${p.board ? "RESPONDING (accepted)" : "YOU ARE RESPONDING"}</div><div class="row"><span class="arrow" style="transform:rotate(${p.bearing}deg)">⬆</span><span class="dist">${p.distance_km.toFixed(1)} km ${p.compass}</span></div><div class="small">Carrying a copy of the alert to the network</div>`;
    else body = `<div style="color:#ffcf66;font-weight:800">STAND BY</div><div class="small">Another driver is responding to ${esc(p.crash_vehicle)}</div>`;
    const relayInfo = `<div class="info">
      <div>${p.hops === 0 ? "📶 heard directly from the crashed car" : `📶 heard via ${p.hops} relay hop${p.hops > 1 ? "s" : ""}`}</div>
      <div>${p.relaying ? "📡 relaying automatically to vehicles further away" : "📡 relay: not needed / hop limit reached"}</div>
      <div>${p.carry === "uploaded" ? "✔ alert copy uploaded to the station" : p.carry === "carrying" ? (p.in_network ? "✉ uploading alert copy…" : "✉ carrying alert copy until mobile signal returns") : ""}</div>
      ${p.state === "pending" ? (p.board ? `<div class="muted">Real ESP32 unit: its Wokwi board beeps and shows this too. Accept here or on the board: both show it.</div>` : `<div class="muted">Relaying happens automatically. Accept = you drive to help.</div>`) : ""}</div>`;
    const btns = p.state === "pending" || (p.board && p.state === "asking")
      ? `<div class="btns"><button class="go" data-ans="${k}:1">Accept</button><button data-ans="${k}:0">Decline</button></div>`
      : `<div class="btns"><button data-dismiss="${k}">Close</button></div>`;
    return `<div class="dev"><div class="hd"><span>resQbox volunteer unit${p.board ? " (Wokwi)" : ""}</span><span>LoRa</span></div><div class="small" style="color:#c9d1d9">${esc(p.vehicle)}</div><div class="scr">${body}${relayInfo}</div>${btns}</div>`;
  }).join("");
  setHTML(box, html);
}
document.addEventListener("click", (e) => {
  const a = e.target.closest("[data-ans]");
  if (a) { const [vid, sid, acc] = a.dataset.ans.split(":"); post(`/api/world/popup/${vid}/${sid}`, { accept: acc === "1" }); return; }
  const d = e.target.closest("[data-dismiss]");
  if (d) { dismissed.add(d.dataset.dismiss); drawPopups(); return; }
  const c = e.target.closest("[data-cancel]");
  if (c) { post(`/api/world/session/${c.dataset.cancel}/cancel`); return; }
  const lo = e.target.closest("[data-lora]");
  if (lo) { const [sid, off] = lo.dataset.lora.split(":"); post(`/api/world/session/${sid}/lora`, { off: off === "1" }); return; }
  const n = e.target.closest("[data-now]");
  if (n) { post(`/api/world/session/${n.dataset.now}/send_now`); return; }
  const pk = e.target.closest("[data-pkt]");
  if (pk) { openPackets(+pk.dataset.pkt); return; }
  const r = e.target.closest("[data-resolve]");
  if (r) post(`/api/alerts/${r.dataset.resolve}/resolve`);
});

// ---------------------------------------------------------------- black boxes
function boxHTML(s) {
  const led = { countdown: "red", sending: s.volunteers.length ? "amber" : "red", confirmed: "green", cancelled: "grey", not_detected: "grey", gave_up: "red" }[s.state];
  const rel = (t) => `+${Math.max(0, t - s.t_crash).toFixed(0)}s`;
  let big, st;
  if (s.state === "countdown") { big = `${Math.ceil(s.remaining)} s`; st = "Crash detected. Press CANCEL if you are OK."; }
  else if (s.state === "sending") { big = `SOS #${s.retries + 1}`; st = s.volunteers.length ? `Help coming: ${esc(s.volunteers[0])}. Waiting for station confirmation…` : (s.hardware ? "Real ESP32 firmware: sending signed packets over Wi-Fi…" : s.in_network ? "Sending over mobile network + LoRa…" : "No signal: sending over LoRa + satellite…"); }
  else if (s.state === "confirmed") {
    big = s.eta_live == null ? `ETA ${s.eta_min} min` : s.eta_live > 0 ? `ETA ${s.eta_live.toFixed(1)} min` : "AMBULANCE HERE";
    st = `Ambulance dispatched. Confirmed via ${esc(s.confirmed_via)}.<div class="sub">Station sent ETA ${s.eta_min} min; the box counts it down (real-world minutes).</div>`; }
  else if (s.state === "cancelled") { big = "CANCELLED"; st = "Logged on the box, nothing sent."; }
  else if (s.state === "not_detected") { big = "NO CRASH"; st = "Detector did not flag this event."; }
  else { big = "BEACON"; st = "Battery floor: retries stopped."; }
  const buzz = ["countdown", "sending"].includes(s.state) ? `<span class="buzz on">♪ BEEP</span>` : s.state === "confirmed" ? `<span class="buzz">♪ tone</span>` : "";
  const loraBtn = ["countdown", "sending"].includes(s.state) ? `<button class="mini ${s.lora_off ? "on" : ""}" data-lora="${s.id}:${s.lora_off ? 0 : 1}" title="Simulate a destroyed LoRa antenna on this car">${s.lora_off ? "LoRa OFF (turn on)" : "Turn LoRa off"}</button>` : "";
  const btns = `<div class="row wrap" style="margin-top:8px">${s.state === "countdown" ? `<button class="go" data-cancel="${s.id}">CANCEL (I'm OK)</button><button class="danger" data-now="${s.id}">SEND NOW</button>` : ""}${loraBtn}${s.state === "countdown" || s.state === "not_detected" || s.state === "cancelled" ? "" : `<button class="mini" data-pkt="${s.id}" title="See the exact bytes this box sends to the satellite">📦 View packet</button>`}</div>`;
  if (s.state === "sending" && s.lora_off && !s.in_network && W.sat.blocked) st += `<div class="sub" style="color:#ff9a95">LoRa off and sky blocked: nothing can get out. The box keeps retrying.</div>`;
  return `<div class="box"><div class="row between"><h3>Black box · ${esc(s.vehicle)}</h3><span class="muted small">${esc(ST.crash_types[s.crash_type] || ST.hw_crash_type)} · ${s.hardware ? (s.in_network ? "mobile signal · LoRa" : "NO SIGNAL · satellite + LoRa") : s.in_network ? "mobile signal" : "NO SIGNAL"}</span></div>
    <div class="top" style="margin-top:6px"><div class="led ${led}"></div><div class="lcd"><div class="big">${big}</div><div class="st">${st}</div></div>${buzz}</div>${btns}
    <ul class="blog">${s.log.slice().reverse().map(([t, x]) => `<li><span class="t">${rel(t)}</span>${esc(x)}</li>`).join("")}</ul></div>`;
}

function drawBoxes() {
  const ss = W.sessions.slice().reverse().slice(0, 6);
  setHTML($("#boxes"), ss.length ? `<h2 style="margin:4px 0 8px">Black box display <span class="tag">virtual device</span></h2>` + ss.map(boxHTML).join("") : "");
}

// ---------------------------------------------------------------- station
function savedHTML(s) {
  const o = s.outcome, b = o.baseline, g = o.golden_hour;
  if (o.minutes_saved == null) return "";
  const bar = (lab, v, cls) => `<div class="bar"><span class="lab">${lab}</span><span class="track"><span class="fill ${cls}" style="width:${Math.min(100, v / 90 * 100)}%;display:block"></span><span class="hr" style="left:${60 / 90 * 100}%"></span></span><span class="val">${v.toFixed(0)} min</span></div>`;
  return `<div class="saved"><div class="n">${o.minutes_saved.toFixed(0)} min</div><div class="small">faster alert than without resQbox<br><span class="muted">resQbox: ${(o.resq_alert_min * 60).toFixed(0)} s to the station · without: ~${b.total_min} min (finding the crash ${b.discovery_min} + driving ${b.to_signal_km} km to signal ${b.drive_min} + calling ${b.call_min}; assumptions)</span></div></div>
    ${g ? `<div class="bars"><div class="small muted">Golden hour: crash to hospital (white line = 60 min), projected in real-world minutes</div>
      ${bar("with resQbox", g.with_resqbox_min, g.with_resqbox_min <= 60 ? "g" : "r")}${bar("without", g.without_min, g.without_min <= 60 ? "g" : "r")}
      <div class="small muted">alert + ambulance ${g.ambulance_min} min + scene ${g.scene_min} min + to ${esc(g.hospital)} ${g.to_hospital_min} min</div></div>` : ""}`;
}

function drawStation() {
  if (!STN || !W) return;
  const bySid = Object.fromEntries(W.sessions.filter((s) => s.alert_id).map((s) => [s.alert_id, s]));
  const html = STN.alerts.map((a) => {
    const s = bySid[a.id];
    const amb = s && W.ambulances.find((x) => x.session_id === s.id);
    const chip = a.resolved_at ? ["grey", "CLOSED"] : a.escalated_at && !a.volunteer_id ? ["red", "DISPATCHER NEEDED"] : a.volunteer_id ? ["green", "VOLUNTEER COMING"] : ["amber", "AMBULANCE DISPATCHED"];
    const paths = [...new Set(a.receptions.map((r) => r.path.split(":")[0]))].join(", ");
    const uploaders = [...new Set(a.receptions.filter((r) => r.path.startsWith("relay:")).map((r) => r.path.slice(6)))];
    const vol = a.volunteer_id && a.ranked_volunteers.find((v) => v.id === a.volunteer_id);
    return `<div class="card"><div class="row between"><h3>Ground station · alert #${a.id}</h3><span class="chip ${chip[0]}">${chip[1]}</span></div>
      <div class="muted small">${esc(a.device_label)} · ${esc(a.flags.join(" + "))} · severity hint: <b>${a.severity || "?"}</b> · signature verified ✔</div>
      ${a.escalated_at && !a.volunteer_id && !a.resolved_at ? `<div class="esc">⚠ No volunteer has accepted: flagged to a human dispatcher</div>` : ""}
      <div class="facts">
        <div><span>received via</span><b>${esc(paths)}</b></div>
        ${uploaders.length ? `<div class="wide"><span>uploaded over mobile network by</span><b>${esc(uploaders.join(", "))}</b></div>` : ""}
        <div><span>ambulance</span><b>${amb ? (amb.state === "to_scene" ? `ETA ${amb.eta_min} min` : amb.state.replace("_", " ")) : "–"}</b></div>
        <div><span>volunteer</span><b>${vol ? esc(vol.name.split(" ").slice(0, 2).join(" ")) : "none yet"}</b></div>
        <div><span>hospital</span><b class="small">${amb ? esc(amb.hospital.split(" (")[0]) : "–"}</b></div>
        <div><span>copies merged</span><b>${a.receptions.length}</b></div>
        <div><span>hand-offs</span><b>${a.handoffs.map((h) => h.service).filter((v, i, x) => x.indexOf(v) === i).join(" · ")}</b></div>
      </div>
      ${s ? savedHTML(s) : ""}
      <details><summary>Station timeline (${a.events.length})</summary><ul class="timeline">${a.events.map((e) => `<li class="${e.kind}"><span class="t">+${(e.ts - a.crash_time).toFixed(0)}s</span>${esc(e.text)}</li>`).join("")}</ul></details>
      <details><summary>Mock 112 / 108 / 1033 hand-off payloads</summary>${a.handoffs.map((h) => `<pre>${esc(JSON.stringify(h.payload, null, 1))}</pre>`).join("")}</details>
      ${a.resolved_at ? "" : `<button data-resolve="${a.id}" style="margin-top:6px">Close alert</button>`}</div>`;
  }).join("");
  setHTML($("#station"), html ? `<h2 style="margin:4px 0 8px">Ground station</h2>` + html : "");
}

function drawSat() {
  const s = W.sat;
  $("#block").classList.toggle("on", s.blocked);
  $("#block").textContent = s.blocked ? "Sky BLOCKED" : "Block sky";
  if (document.activeElement !== $("#sats")) $("#sats").value = String(s.satellites);
  if (document.activeElement !== $("#loss")) { $("#loss").value = Math.round(s.loss * 100); $("#lossv").textContent = Math.round(s.loss * 100) + "%"; }
  const view = s.blocked ? `<span><i class="skydot" style="background:#f85149"></i>no sky view</span>`
    : s.in_view ? `<span><i class="skydot" style="background:#3fb950"></i>satellite in view</span>`
    : `<span><i class="skydot" style="background:#d29922"></i>next pass in ${s.next_pass_s} s (messages wait in the modem)</span>`;
  setHTML($("#sky"), `${view}<span class="muted">delay ${s.delay[0]}-${s.delay[1]} s · up ${s.stats.up_sent} (${s.stats.up_lost} lost) · down ${s.stats.down_sent} (${s.stats.down_lost} lost)</span>`);
}

function drawFeed() {
  setHTML($("#feed"), W.feed.slice().reverse().map(([t, k, x]) => `<li class="${k}"><span class="t">${new Date(t * 1000).toLocaleTimeString()}</span>${esc(x)}</li>`).join(""));
}

// ---------------------------------------------------------------- controls
$("#crashbtn").onclick = () => post("/api/world/crash", { vehicle_id: +$("#cveh").value, crash_type: $("#ctype").value });
$("#loss").oninput = (e) => { $("#lossv").textContent = e.target.value + "%"; };
$("#loss").onchange = (e) => post("/api/world/sat", { loss: +e.target.value / 100 });
$("#sats").onchange = (e) => post("/api/world/sat", { satellites: +e.target.value });
$("#block").onclick = () => post("/api/world/sat", { blocked: !W.sat.blocked });
$("#speed").onchange = (e) => post("/api/world/speed", { speedup: +e.target.value });
$("#vcount").innerHTML = [2, 3, 4, 5, 6, 8, 10, 12].map((n) => `<option value="${n}">${n}</option>`).join("");
$("#vcount").onchange = (e) => post("/api/world/vehicle_count", { n: +e.target.value });
$("#terrain").onchange = (e) => post("/api/world/lora", { terrain: e.target.value });
$("#hops").onchange = (e) => post("/api/world/lora", { max_hops: +e.target.value });
$("#zsize").onchange = (e) => post("/api/world/zones", { size: e.target.value });
function drawEnv() {
  const others = W.vehicles.filter((v) => !v.is_user).length;
  const vc = $("#vcount");
  if (document.activeElement !== vc) { if (![...vc.options].some((o) => +o.value === others)) vc.insertAdjacentHTML("beforeend", `<option value="${others}">${others}</option>`); vc.value = String(others); }
  if (document.activeElement !== $("#terrain")) $("#terrain").value = W.lora.terrain;
  if (document.activeElement !== $("#hops")) $("#hops").value = String(W.lora.max_hops);
  if (document.activeElement !== $("#zsize")) $("#zsize").value = W.zone_size;
}
$("#roomid").textContent = "your simulation: " + ROOM;
$("#addveh").onclick = () => post("/api/world/vehicles");
$("#reset").onclick = () => { dismissed.clear(); Object.values(ambMarkers).concat(Object.values(ambPaths)).forEach((m) => L_.dyn.removeLayer(m)); ambMarkers = {}; ambPaths = {}; post("/api/world/reset"); };
$("#results").onclick = () => window.open(withRoom("/api/world/results"), "_blank");

function connect() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/world?room=${encodeURIComponent(ROOM)}`);
  ws.onopen = () => { $("#conn").className = "conn on"; $("#conn").textContent = "live"; };
  ws.onclose = () => { $("#conn").className = "conn off"; $("#conn").textContent = "offline"; setTimeout(connect, 1500); };
  ws.onmessage = (m) => {
    const msg = JSON.parse(m.data);
    if (msg.type === "static") { ST = msg.data; drawStatic(); }
    else if (msg.type === "station") { STN = msg.data; drawStation(); }
    else if (msg.type === "world" && ST) {
      W = msg.data;
      $("#speed").value = String(W.speedup);
      drawWorld(); drawPopups(); drawBoxes(); drawSat(); drawEnv(); drawFeed(); drawStation(); drawMoveCtl();
    }
  };
}
// ---------------------------------------------------------------- move my car
let moveMode = false;
async function moveVehicle(vid, lat, lon) {
  const r = await post(`/api/world/vehicle/${vid}/move`, { lat, lon });
  if (r.ok) await post(`/api/world/vehicle/${vid}/hold`, { held: true });
}
function selectedVehicle() { return W && W.vehicles.find((v) => v.id === +$("#cveh").value); }
function drawMoveCtl() {
  const v = selectedVehicle();
  $("#holdbtn").textContent = v && v.held ? "▶ Drive on" : "⏸ Hold here";
  $("#holdbtn").disabled = !v;
  $("#movebtn").classList.toggle("on", moveMode);
  $("#map").classList.toggle("moving", moveMode);
  $("#movehint").textContent = moveMode ? `Click on the map to place ${v ? v.name : "the vehicle"} (nearest road).` : "You can also drag your car (★) on the map.";
}
$("#movebtn").onclick = () => { moveMode = !moveMode; drawMoveCtl(); };
$("#holdbtn").onclick = () => { const v = selectedVehicle(); if (v) post(`/api/world/vehicle/${v.id}/hold`, { held: !v.held }); };
$("#cveh").addEventListener("change", drawMoveCtl);

// ---------------------------------------------------------------- packet viewer
const FCOL = { type: "#79c0ff", device_id: "#79c0ff", msg_id: "#79c0ff", time: "#79c0ff", tag: "#7ee787",
  seq: "#d2a8ff", retry: "#d2a8ff", responder_id: "#d2a8ff", flags: "#f5c96b", status: "#f5c96b", eta_min: "#f5c96b",
  vehicle_type: "#f5c96b", occupants: "#f5c96b", hazardous_cargo: "#f5c96b", battery_pct: "#f5c96b" };
const fcol = (n) => FCOL[n] || "#ffa198";
let pktSid = null, pktTimer = null;
function packetHTML(title, note, p) {
  if (!p) return "";
  const chips = p.fields.map((f) => f.hex.split(" ").map((b) => `<span style="background:${fcol(f.name)}" title="${esc(f.label)}">${b}</span>`).join("")).join("");
  const rows = p.fields.map((f) => `<tr><td>${f.offset}${f.size > 1 ? `–${f.offset + f.size - 1}` : ""}</td><td><i style="background:${fcol(f.name)}"></i>${esc(f.label)}</td><td class="hex">${esc(f.hex)}</td><td>${esc(f.value)}</td></tr>`).join("");
  return `<h3>${title} · ${p.size} bytes</h3><div class="muted small">${note}</div><div class="bytes">${chips}</div>
    <table class="ptab"><tr><th>bytes</th><th>field</th><th>hex</th><th>meaning</th></tr>${rows}</table>`;
}
async function refreshPackets() {
  if (pktSid == null) return;
  const r = await fetch(withRoom(`/api/world/session/${pktSid}/packets`));
  if (!r.ok) { $("#pktbody").innerHTML = `<p class="muted">No packet yet.</p>`; return; }
  const d = await r.json();
  $("#pkttitle").textContent = `Packets from ${d.vehicle}`;
  const tx = d.transmissions.slice().reverse().map((t) => `<li>+${t.t}s · ${t.retry === 0 ? "first send" : "resend #" + t.retry} · ${esc(t.path)}: ${esc(t.fate)}</li>`).join("");
  setHTML($("#pktbody"), `<p class="muted small">Exactly what the black box puts on the air (${esc(d.path)}). Big-endian binary; the 8-byte tag at the end is an HMAC-SHA256 made with this box's key, so the station rejects anything forged or changed. The same bytes go out over LoRa. Satellite link: <b>simulated</b>.</p>
    ${packetHTML("⚡ Flash alert", "sent first, on every attempt", d.alert)}
    ${packetHTML("📋 Full report", "sent right after the alert, same message ID", d.report)}
    ${d.ack ? packetHTML("✅ Station confirmation received", "signed with this box's key: this is what stopped the resends", d.ack) : ""}
    <h3>Transmissions (${d.transmissions.length})</h3><ul class="txlog">${tx || "<li>none yet</li>"}</ul>`);
}
function openPackets(sid) {
  pktSid = sid; $("#pktmodal").classList.remove("hidden"); $("#pktbody")._h = null; refreshPackets();
  clearInterval(pktTimer); pktTimer = setInterval(refreshPackets, 1000);
}
function closePackets() { pktSid = null; clearInterval(pktTimer); $("#pktmodal").classList.add("hidden"); }
$("#pktclose").onclick = closePackets;
$("#pktmodal").addEventListener("click", (e) => { if (e.target.id === "pktmodal") closePackets(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closePackets(); });

initMap(); connect();
map.on("click", (e) => {
  if (!moveMode) return;
  const v = selectedVehicle();
  moveMode = false; drawMoveCtl();
  if (v) moveVehicle(v.id, e.latlng.lat, e.latlng.lng);
});
