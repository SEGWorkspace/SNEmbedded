// In-vehicle HMI view: an instrument cluster and a centre display, drawn live from the signals.
//
// The view shows what the target reports (TGT_* signals: active screen, displayed speed and gear,
// volume, warnings) whenever the target is answering, so it is a picture of the HMI the driver
// would see. When the target is silent it falls back to the simulated inputs and says so.
// Clicking the centre display sends real touch events (Touch_X/Y/State) to the target.
import { HmiApi } from "./api.js";
import { enumLabel } from "./model.js";
const api = new HmiApi(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host || "localhost:8600"}/api/ws`);
const values = new Map();
const signals = new Map();
let targetLive = false;
let dirty = true;
// ------------------------------------------------------------------ value helpers
const num = (name, fallback = 0) => values.get(name) ?? fallback;
const lbl = (name, fallback = "") => {
    const s = signals.get(name);
    const v = values.get(name);
    if (!s || v === undefined)
        return fallback;
    return enumLabel(s, v) ?? fallback;
};
const on = (name) => num(name) !== 0;
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const pad2 = (n) => String(n).padStart(2, "0");
function clock() {
    const d = new Date();
    return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}
// ------------------------------------------------------------------ icons (inline SVG, drawn here)
const I = {
    turnL: `<svg viewBox="0 0 48 48"><path d="M4 24 22 8v10h22v12H22v10z"/></svg>`,
    turnR: `<svg viewBox="0 0 48 48"><path d="M44 24 26 8v10H4v12h22v10z"/></svg>`,
    highBeam: `<svg viewBox="0 0 48 48"><path d="M20 10c-8 0-12 6-12 14s4 14 12 14z" fill="none" stroke="currentColor" stroke-width="3.5"/><path d="M26 12h16M26 20h16M26 28h16M26 36h16" stroke="currentColor" stroke-width="3.5"/></svg>`,
    lowBeam: `<svg viewBox="0 0 48 48"><path d="M20 10c-8 0-12 6-12 14s4 14 12 14z" fill="none" stroke="currentColor" stroke-width="3.5"/><path d="M26 16l16 4M26 24l16 4M26 32l16 4" stroke="currentColor" stroke-width="3.5"/></svg>`,
    park: `<svg viewBox="0 0 48 48"><circle cx="24" cy="24" r="17" fill="none" stroke="currentColor" stroke-width="3.5"/><path d="M8 10a22 22 0 0 0 0 28M40 10a22 22 0 0 1 0 28" fill="none" stroke="currentColor" stroke-width="3"/><text x="24" y="31" text-anchor="middle" font-size="20" font-weight="700" fill="currentColor">P</text></svg>`,
    belt: `<svg viewBox="0 0 48 48"><circle cx="24" cy="9" r="5"/><path d="M16 18h16l-2 16h-4l-1 10h-2l-1-10h-4z"/><path d="M14 16 34 40" stroke="currentColor" stroke-width="4"/></svg>`,
    door: `<svg viewBox="0 0 48 48"><path d="M10 30c0-6 4-16 10-16h14l4 16v8H10z" fill="none" stroke="currentColor" stroke-width="3.5"/><path d="M38 22l8-6" stroke="currentColor" stroke-width="3.5"/></svg>`,
    battery: `<svg viewBox="0 0 48 48"><rect x="6" y="14" width="34" height="20" rx="3" fill="none" stroke="currentColor" stroke-width="3.5"/><rect x="40" y="20" width="4" height="8"/><rect x="10" y="18" width="7" height="12"/></svg>`,
    aeb: `<svg viewBox="0 0 48 48"><path d="M24 4 45 42H3z" fill="none" stroke="currentColor" stroke-width="3.5" stroke-linejoin="round"/><path d="M14 34h20l-2-6H16z"/><text x="24" y="24" text-anchor="middle" font-size="11" font-weight="800" fill="currentColor">!</text></svg>`,
    lane: `<svg viewBox="0 0 48 48"><path d="M12 44 18 4M36 44 30 4" stroke="currentColor" stroke-width="3.5" stroke-dasharray="6 4"/><path d="M18 34h12l-1-8H19z"/></svg>`,
    acc: `<svg viewBox="0 0 48 48"><path d="M10 34a16 16 0 1 1 28 0" fill="none" stroke="currentColor" stroke-width="3.5"/><path d="M24 30 32 16" stroke="currentColor" stroke-width="3.5"/><circle cx="24" cy="30" r="3"/></svg>`,
    hazard: `<svg viewBox="0 0 48 48"><path d="M24 4 45 42H3z" fill="none" stroke="currentColor" stroke-width="4" stroke-linejoin="round"/><path d="M24 17 34 35H14z" fill="none" stroke="currentColor" stroke-width="3"/></svg>`,
    person: `<svg viewBox="0 0 24 24"><circle cx="12" cy="8" r="4"/><path d="M4 21c0-5 4-7 8-7s8 2 8 7z"/></svg>`,
    speaker: `<svg viewBox="0 0 24 24"><path d="M3 9h4l5-4v14l-5-4H3z"/><path d="M16 8a5 5 0 0 1 0 8M18.5 5.5a9 9 0 0 1 0 13" fill="none" stroke="currentColor" stroke-width="1.8"/></svg>`,
    mute: `<svg viewBox="0 0 24 24"><path d="M3 9h4l5-4v14l-5-4H3z"/><path d="M16 9l5 6M21 9l-5 6" stroke="currentColor" stroke-width="1.8"/></svg>`,
    bt: `<svg viewBox="0 0 24 24"><path d="M7 7l10 10-5 5V2l5 5L7 17" fill="none" stroke="currentColor" stroke-width="1.8"/></svg>`,
    lte: `<svg viewBox="0 0 24 24"><rect x="3" y="15" width="3" height="5"/><rect x="8" y="11" width="3" height="9"/><rect x="13" y="7" width="3" height="13"/><rect x="18" y="3" width="3" height="17"/></svg>`,
    media: `<svg viewBox="0 0 24 24"><path d="M9 18V5l11-2v13" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/></svg>`,
    nav: `<svg viewBox="0 0 24 24"><path d="M12 2 20 21l-8-4-8 4z"/></svg>`,
    phone: `<svg viewBox="0 0 24 24"><path d="M6 3h3l2 5-2.5 1.5a11 11 0 0 0 6 6L16 13l5 2v3a3 3 0 0 1-3 3A16 16 0 0 1 3 6a3 3 0 0 1 3-3z"/></svg>`,
    climate: `<svg viewBox="0 0 24 24"><path d="M12 2v20M3.3 7l17.4 10M3.3 17 20.7 7" stroke="currentColor" stroke-width="1.8"/></svg>`,
    car: `<svg viewBox="0 0 24 24"><path d="M4 15l2-6a2 2 0 0 1 2-1h8a2 2 0 0 1 2 1l2 6v4h-2v-2H6v2H4z"/></svg>`,
    gear: `<svg viewBox="0 0 24 24"><path d="M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8zm9 5v-2l-2.2-.6-.6-1.5 1.1-2-1.4-1.4-2 1.1-1.5-.6L13 3h-2l-.6 2.2-1.5.6-2-1.1-1.4 1.4 1.1 2-.6 1.5L3 11v2l2.2.6.6 1.5-1.1 2 1.4 1.4 2-1.1 1.5.6L11 21h2l.6-2.2 1.5-.6 2 1.1 1.4-1.4-1.1-2 .6-1.5z"/></svg>`,
    camera: `<svg viewBox="0 0 24 24"><path d="M4 7h4l2-2h4l2 2h4v12H4z"/><circle cx="12" cy="13" r="3.5" fill="#000"/></svg>`,
    home: `<svg viewBox="0 0 24 24"><path d="M3 11 12 3l9 8v10h-6v-6H9v6H3z"/></svg>`,
    fan: `<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="2"/><path d="M12 10c0-5 1-8 4-8 2 0 3 2 1 4l-5 4zM14 12c5 0 8 1 8 4 0 2-2 3-4 1l-4-5zM12 14c0 5-1 8-4 8-2 0-3-2-1-4l5-4zM10 12c-5 0-8-1-8-4 0-2 2-3 4-1l4 5z"/></svg>`,
    seat: `<svg viewBox="0 0 24 24"><path d="M7 3h4l1 10h6l1 8h-3l-1-5H9z"/></svg>`,
    play: `<svg viewBox="0 0 24 24"><path d="M7 4v16l13-8z"/></svg>`,
    pause: `<svg viewBox="0 0 24 24"><path d="M6 4h4v16H6zM14 4h4v16h-4z"/></svg>`,
    next: `<svg viewBox="0 0 24 24"><path d="M5 4v16l10-8zM16 4h3v16h-3z"/></svg>`,
    prev: `<svg viewBox="0 0 24 24"><path d="M19 4v16L9 12zM5 4h3v16H5z"/></svg>`,
    plug: `<svg viewBox="0 0 24 24"><path d="M9 2v5M15 2v5M6 7h12v4a6 6 0 0 1-12 0zM12 17v5"/></svg>`,
    wiper: `<svg viewBox="0 0 48 48"><path d="M6 36a22 22 0 0 1 36 0" fill="none" stroke="currentColor" stroke-width="3.5"/><path d="M24 36 12 16" stroke="currentColor" stroke-width="3.5"/></svg>`,
};
// ------------------------------------------------------------------ static data for the screens
const TRACKS = {
    Radio: [{ title: "Morning Drive", artist: "FM 98.3 · City Radio", art: "#c0392b,#8e44ad" }],
    USB: [
        { title: "Northern Lights", artist: "Arctic Lane", art: "#16a085,#2c3e50" },
        { title: "Long Road Home", artist: "The Mileposts", art: "#d35400,#2c3e50" },
    ],
    Bluetooth: [{ title: "Phone Audio", artist: "Bluetooth device", art: "#2980b9,#1b2631" }],
    Streaming: [
        { title: "Midnight Highway", artist: "Neon Drive", art: "#8e44ad,#e84393" },
        { title: "Open Skies", artist: "Altitude", art: "#00b894,#0984e3" },
        { title: "City Pulse", artist: "Metro Nine", art: "#fdcb6e,#e17055" },
    ],
    Phone: [{ title: "Call audio", artist: "Phone", art: "#636e72,#2d3436" }],
};
const CONTACTS = ["Anita Sharma", "Office reception", "Rahul (work)", "Service centre", "Home"];
const HOME_TILES = ["Media", "Navigation", "Phone", "Climate", "Vehicle", "Settings"];
// ------------------------------------------------------------------ build the DOM
function buildCluster() {
    const c = $("#cluster");
    const ticks = [];
    // speedometer: 240° sweep, 0..200 km/h
    for (let v = 0; v <= 200; v += 10) {
        const a = ((-210 + (v / 200) * 240) * Math.PI) / 180;
        const major = v % 20 === 0;
        const r1 = 196, r2 = major ? 176 : 186;
        ticks.push(`<line x1="${220 + r1 * Math.cos(a)}" y1="${220 + r1 * Math.sin(a)}" x2="${220 + r2 * Math.cos(a)}" y2="${220 + r2 * Math.sin(a)}" class="${major ? "tk major" : "tk"}"/>`);
        if (major && v % 40 === 0)
            ticks.push(`<text x="${220 + 154 * Math.cos(a)}" y="${226 + 154 * Math.sin(a)}" class="tkl">${v}</text>`);
    }
    c.innerHTML = `
    <div class="tt-row">
      <i class="tt green blink-slow" data-tt="turnL">${I.turnL}</i>
      <i class="tt blue" data-tt="highBeam">${I.highBeam}</i>
      <i class="tt green" data-tt="lowBeam">${I.lowBeam}</i>
      <i class="tt red" data-tt="park">${I.park}</i>
      <i class="tt red" data-tt="belt">${I.belt}</i>
      <i class="tt red" data-tt="door">${I.door}</i>
      <i class="tt amber" data-tt="battery">${I.battery}</i>
      <i class="tt red" data-tt="aeb">${I.aeb}</i>
      <i class="tt green" data-tt="lane">${I.lane}</i>
      <i class="tt green" data-tt="acc">${I.acc}</i>
      <i class="tt green" data-tt="wiper">${I.wiper}</i>
      <i class="tt red" data-tt="hazard">${I.hazard}</i>
      <i class="tt green blink-slow" data-tt="turnR">${I.turnR}</i>
    </div>
    <div class="cl-body">
      <div class="cl-left">
        <div class="mini-card">
          <div class="mc-label">Drive mode</div><div class="mc-val" id="c-mode">Normal</div>
        </div>
        <div class="mini-card">
          <div class="mc-label">Outside</div><div class="mc-val" id="c-amb">—</div>
        </div>
        <div class="mini-card speed-limit-card">
          <div class="limit-sign" id="c-limit"><span>—</span></div>
        </div>
      </div>
      <div class="gauge">
        <svg viewBox="0 0 440 440" class="gauge-svg">
          <defs>
            <linearGradient id="arcGrad" x1="0" x2="1"><stop offset="0" stop-color="#7c5c0e"/><stop offset="1" stop-color="#f3c74b"/></linearGradient>
            <radialGradient id="dial" cx="50%" cy="45%" r="60%"><stop offset="0" stop-color="#1d2026"/><stop offset="1" stop-color="#07080a"/></radialGradient>
          </defs>
          <circle cx="220" cy="220" r="210" fill="url(#dial)"/>
          <path id="g-track" class="g-track" d=""/>
          <path id="g-arc" class="g-arc" d=""/>
          <path id="g-acc" class="g-acc" d=""/>
          ${ticks.join("")}
        </svg>
        <div class="g-center">
          <div class="g-speed" id="c-speed">0</div>
          <div class="g-unit" id="c-unit">km/h</div>
          <div class="g-gears" id="c-gears">${["P", "R", "N", "D", "S"].map((g) => `<span data-g="${g}">${g}</span>`).join("")}</div>
        </div>
      </div>
      <div class="cl-right">
        <div class="power">
          <div class="pw-label">POWER</div>
          <div class="pw-bar"><div class="pw-fill" id="c-power"></div><div class="pw-regen" id="c-regen"></div><div class="pw-zero"></div></div>
          <div class="pw-label">CHARGE</div>
        </div>
        <div class="adas" id="c-adas">
          <svg viewBox="0 0 200 220" class="road">
            <path id="ln-l" class="ln" d="M60 220 L88 10"/>
            <path id="ln-r" class="ln" d="M140 220 L112 10"/>
            <g id="lead-car"><rect x="88" y="52" width="24" height="16" rx="4" class="lead"/></g>
            <rect x="82" y="170" width="36" height="26" rx="6" class="ego"/>
          </svg>
          <div class="acc-set" id="c-accset"></div>
        </div>
      </div>
    </div>
    <div class="cl-bottom">
      <div class="soc"><div class="soc-bar"><div class="soc-fill" id="c-soc"></div></div><span id="c-socpct">—</span></div>
      <div class="cb-item"><span class="cb-l">Range</span><span id="c-range">—</span></div>
      <div class="cb-item"><span class="cb-l">ODO</span><span id="c-odo">—</span></div>
      <div class="cb-item" id="c-charge"></div>
      <div class="cb-item cb-time" id="c-time">--:--</div>
    </div>
    <div class="cl-alert" id="c-alert"><div class="ca-icon" id="c-alert-icon"></div><div class="ca-text" id="c-alert-text"></div></div>
    <div class="off-screen"><div class="off-logo">MAGNA</div><div class="off-clock" id="c-offclock"></div></div>
  `;
    // arcs
    $("#g-track", c).setAttribute("d", arcPath(220, 220, 200, -210, 30));
}
function buildCentre() {
    const c = $("#centre");
    c.innerHTML = `
    <div class="sb">
      <span class="sb-time" id="s-time">--:--</span>
      <span class="sb-profile">${I.person}<span id="s-profile">Driver</span></span>
      <span class="sb-gap"></span>
      <span class="sb-temp" id="s-amb"></span>
      <span class="sb-ic">${I.bt}</span><span class="sb-ic">${I.lte}</span>
      <span class="sb-vol" id="s-vol"></span>
      <span class="sb-lang" id="s-lang">EN</span>
    </div>
    <div class="screen" id="screen">
      <div class="scr" data-scr="Home">
        <div class="tiles">${HOME_TILES.map((t) => `<div class="tile" data-tile="${t}">${tileHtml(t)}</div>`).join("")}</div>
      </div>
      <div class="scr" data-scr="Media">
        <div class="media">
          <div class="art" id="m-art"><span id="m-art-txt"></span></div>
          <div class="m-info">
            <div class="m-src" id="m-src">Streaming</div>
            <div class="m-title" id="m-title">—</div>
            <div class="m-artist" id="m-artist">—</div>
            <div class="m-prog"><div class="m-prog-fill" id="m-prog"></div></div>
            <div class="m-times"><span id="m-pos">0:00</span><span>3:42</span></div>
            <div class="m-ctrl"><i>${I.prev}</i><i class="m-play" id="m-play">${I.pause}</i><i>${I.next}</i></div>
          </div>
        </div>
        <div class="m-sources">${["Radio", "USB", "Bluetooth", "Streaming", "Phone"].map((s) => `<span data-src="${s}">${s}</span>`).join("")}</div>
      </div>
      <div class="scr" data-scr="Navigation">
        <svg viewBox="0 0 1460 520" class="map" preserveAspectRatio="xMidYMid slice">
          <rect width="1460" height="520" class="map-bg"/>
          <path d="M0 400 C300 380 500 300 760 300 S1200 200 1460 160" class="road-major"/>
          <path d="M700 0 L760 300 L820 520" class="road-major"/>
          <path d="M0 120 L1460 90" class="road-minor"/><path d="M200 0 L260 520" class="road-minor"/><path d="M1100 0 L1050 520" class="road-minor"/>
          <path d="M300 0 C340 200 420 380 300 520" class="road-minor"/>
          <path d="M120 0 L120 520" class="road-minor"/><path d="M0 250 L1460 240" class="road-minor"/>
          <rect x="880" y="330" width="160" height="110" rx="8" class="park-area"/>
          <path d="M820 520 L760 300 C900 290 1050 240 1240 200" class="route"/>
          <g transform="translate(796 440) rotate(-15)"><path d="M0 -22 16 18 0 10 -16 18z" class="me"/></g>
          <circle cx="1240" cy="200" r="12" class="dest"/>
        </svg>
        <div class="turn-card"><div class="turn-arrow">↱</div><div><div class="turn-dist">400 m</div><div class="turn-road">Turn right onto Ring Road</div></div></div>
        <div class="eta-card"><b id="n-eta">14:05</b> arrival · 12 km · 18 min</div>
      </div>
      <div class="scr" data-scr="Climate">
        <div class="clim">
          <div class="clim-zone"><div class="cz-l">Driver</div><div class="cz-t" id="k-td">—</div><div class="cz-seat" id="k-sd"></div></div>
          <div class="clim-mid">
            <div class="fan-big">${I.fan}<div class="fan-bars" id="k-fan"></div></div>
            <div class="clim-btns" id="k-btns"></div>
            <div class="clim-dist" id="k-dist"></div>
          </div>
          <div class="clim-zone"><div class="cz-l">Passenger</div><div class="cz-t" id="k-tp">—</div><div class="cz-seat" id="k-sp"></div></div>
        </div>
      </div>
      <div class="scr" data-scr="Phone">
        <div class="phone">
          <div class="ph-head">${I.phone}<span>Recent calls</span></div>
          <div class="ph-list">${CONTACTS.map((n, i) => `<div class="ph-row" data-row="${i}"><span class="ph-av">${n[0]}</span><span>${n}</span><span class="ph-call">${I.phone}</span></div>`).join("")}</div>
        </div>
      </div>
      <div class="scr" data-scr="Settings">
        <div class="settings" id="st-list"></div>
      </div>
      <div class="scr" data-scr="Vehicle">
        <div class="vehicle">
          <svg viewBox="0 0 300 520" class="car-top">
            <rect x="60" y="20" width="180" height="480" rx="70" class="body"/>
            <rect x="80" y="130" width="140" height="80" rx="14" class="glass"/>
            <rect x="80" y="330" width="140" height="70" rx="14" class="glass"/>
            <rect id="v-hood" x="80" y="30" width="140" height="90" rx="30" class="panel"/>
            <rect id="v-trunk" x="80" y="410" width="140" height="80" rx="30" class="panel"/>
            <rect id="v-fl" x="52" y="140" width="14" height="110" rx="5" class="door"/>
            <rect id="v-fr" x="234" y="140" width="14" height="110" rx="5" class="door"/>
            <rect id="v-rl" x="52" y="260" width="14" height="100" rx="5" class="door"/>
            <rect id="v-rr" x="234" y="260" width="14" height="100" rx="5" class="door"/>
          </svg>
          <div class="v-info" id="v-info"></div>
        </div>
      </div>
      <div class="scr" data-scr="Camera">
        <div class="cam">
          <svg viewBox="0 0 1460 520" class="cam-svg" preserveAspectRatio="none">
            <defs><linearGradient id="camSky" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#3a4250"/><stop offset=".45" stop-color="#262b33"/><stop offset="1" stop-color="#15171b"/></linearGradient></defs>
            <rect width="1460" height="520" fill="url(#camSky)"/>
            <path d="M0 250 L1460 230 L1460 520 L0 520z" fill="#1d2024"/>
            <path d="M380 520 L640 250 M1080 520 L820 250" class="cam-guide g"/>
            <path d="M480 420 L980 420" class="cam-guide y"/>
            <path d="M420 480 L1040 480" class="cam-guide r"/>
            <path d="M560 330 L900 330" class="cam-guide g"/>
            <path d="M620 520 C640 400 700 300 760 250 M840 520 C820 400 800 300 760 250" class="cam-path"/>
          </svg>
          <div class="cam-note">Check surroundings for safety</div>
          <div class="cam-gear" id="cam-gear">R</div>
        </div>
      </div>
      <div class="ripple" id="ripple"></div>
      <div class="toast" id="lock-toast">Some functions are only available when the vehicle is parked</div>
      <div class="vol-pop" id="vol-pop"><span id="vp-ic"></span><div class="vp-bar"><div class="vp-fill" id="vp-fill"></div></div><span id="vp-num">0</span></div>
    </div>
    <div class="dock">
      <div class="dk-temp" id="d-td">—</div>
      <i class="dk-ic" id="d-sd">${I.seat}</i>
      <span class="dk-sep"></span>
      <i class="dk-ic" data-dk="Home">${I.home}</i>
      <i class="dk-ic" data-dk="Media">${I.media}</i>
      <i class="dk-ic" data-dk="Navigation">${I.nav}</i>
      <i class="dk-ic" data-dk="Phone">${I.phone}</i>
      <i class="dk-ic" data-dk="Climate">${I.climate}</i>
      <i class="dk-ic" data-dk="Vehicle">${I.car}</i>
      <i class="dk-ic" data-dk="Settings">${I.gear}</i>
      <span class="dk-sep"></span>
      <span class="dk-fan">${I.fan}<b id="d-fan">0</b></span>
      <span class="dk-ac" id="d-ac">A/C</span>
      <i class="dk-ic" id="d-sp">${I.seat}</i>
      <div class="dk-temp" id="d-tp">—</div>
    </div>
    <div class="off-screen"><div class="off-logo">MAGNA</div><div class="off-clock" id="s-offclock"></div></div>
  `;
}
function tileHtml(t) {
    switch (t) {
        case "Media":
            return `<div class="t-head">${I.media}Media</div><div class="t-art" id="t-art"></div><div class="t-big" id="t-media">—</div><div class="t-sub" id="t-media2"></div>`;
        case "Navigation":
            return `<div class="t-head">${I.nav}Navigation</div><div class="t-big">↱ 400 m</div><div class="t-sub">Ring Road · ETA <span id="t-eta"></span></div>`;
        case "Phone":
            return `<div class="t-head">${I.phone}Phone</div><div class="t-big">${CONTACTS[0]}</div><div class="t-sub">Last call · 09:12</div>`;
        case "Climate":
            return `<div class="t-head">${I.climate}Climate</div><div class="t-big" id="t-clim">—</div><div class="t-sub" id="t-clim2"></div>`;
        case "Vehicle":
            return `<div class="t-head">${I.car}Vehicle</div><div class="t-big" id="t-veh">—</div><div class="t-sub" id="t-veh2"></div>`;
        default:
            return `<div class="t-head">${I.gear}Settings</div><div class="t-big" id="t-set">—</div><div class="t-sub" id="t-set2"></div>`;
    }
}
function arcPath(cx, cy, r, a0, a1) {
    const p = (a) => [cx + r * Math.cos((a * Math.PI) / 180), cy + r * Math.sin((a * Math.PI) / 180)];
    const [x0, y0] = p(a0), [x1, y1] = p(a1);
    const large = Math.abs(a1 - a0) > 180 ? 1 : 0;
    return `M${x0.toFixed(1)} ${y0.toFixed(1)} A${r} ${r} 0 ${large} 1 ${x1.toFixed(1)} ${y1.toFixed(1)}`;
}
// ------------------------------------------------------------------ render
let lastVolume = -1;
let volTimer = 0;
let lastTouchAck = -1;
let lastScreen = "";
let mediaStart = performance.now();
let lastTrackKey = "";
function render() {
    const ign = lbl("Ignition", "ON");
    const off = ign === "OFF";
    const stage = $("#stage");
    stage.classList.toggle("ign-off", off);
    stage.classList.toggle("ign-acc", ign === "ACC");
    // theme + brightness: what the target reports, else what was requested
    let theme = targetLive ? lbl("TGT_Theme", "Auto") : lbl("ThemeRequest", "Auto");
    if (theme === "Auto")
        theme = lbl("DayNight", "Night") === "Day" ? "Day" : "Night";
    stage.dataset.theme = theme;
    const bright = targetLive ? num("TGT_Brightness", 80) : 80;
    $("#centre").style.filter = `brightness(${(0.45 + 0.55 * bright / 100).toFixed(3)})`;
    const imperial = lbl("Units") === "Imperial";
    const t = clock();
    for (const id of ["#c-time", "#s-time", "#c-offclock", "#s-offclock"])
        $(id).textContent = t;
    renderCluster(imperial);
    renderCentre(imperial);
    const src = $("#vb-source");
    src.textContent = targetLive ? "showing what the target reports (TGT_* feedback)" : "target not answering · showing simulated inputs";
    src.className = "vb-source " + (targetLive ? "ok" : "warn");
}
function renderCluster(imperial) {
    const speedKmh = targetLive ? num("TGT_DisplayedSpeed") : num("VehicleSpeed");
    const speed = imperial ? speedKmh * 0.621371 : speedKmh;
    $("#c-speed").textContent = String(Math.round(speed));
    $("#c-unit").textContent = imperial ? "mph" : "km/h";
    const frac = Math.min(1, speedKmh / 200);
    $("#g-arc").setAttribute("d", frac > 0.002 ? arcPath(220, 220, 200, -210, -210 + 240 * frac) : "");
    const accOn = on("AccActive");
    const setSp = num("AccSetSpeed");
    $("#g-acc").setAttribute("d", accOn && setSp > 0 ? arcPath(220, 220, 212, -210 + 240 * Math.min(1, setSp / 200) - 1.2, -210 + 240 * Math.min(1, setSp / 200) + 1.2) : "");
    const gear = targetLive ? lbl("TGT_DisplayedGear", "P") : lbl("GearPosition", "P");
    $$("#c-gears span").forEach((s) => s.classList.toggle("on", s.dataset.g === gear));
    $("#c-mode").textContent = lbl("DriveMode", "Normal");
    $("#cluster").dataset.mode = lbl("DriveMode", "Normal");
    const amb = num("AmbientTemp", 22);
    $("#c-amb").textContent = imperial ? `${Math.round(amb * 1.8 + 32)} °F` : `${amb.toFixed(0)} °C`;
    const limit = num("SpeedLimitSign");
    const lim = $("#c-limit");
    lim.classList.toggle("none", limit <= 0);
    lim.querySelector("span").textContent = limit > 0 ? String(Math.round(imperial ? limit * 0.621371 : limit)) : "";
    lim.classList.toggle("over", limit > 0 && speedKmh > limit + 2);
    // power / regen
    const accel = num("AccelPedal"), brake = num("BrakePedal");
    const moving = speedKmh > 1;
    $("#c-power").style.height = `${Math.min(100, accel)}%`;
    $("#c-regen").style.height = `${moving ? Math.min(100, brake) * 0.6 : 0}%`;
    // telltales
    const turn = lbl("TurnIndicator", "Off");
    const hazard = on("Hazard");
    const head = lbl("Headlamp", "Off");
    const tt = {
        turnL: hazard || turn === "Left",
        turnR: hazard || turn === "Right",
        highBeam: head === "HighBeam",
        lowBeam: head === "LowBeam" || head === "Auto",
        park: lbl("ParkBrake") === "Applied",
        belt: targetLive ? on("TGT_SeatbeltChime") || lbl("SeatBeltDriver") === "Unfastened" : lbl("SeatBeltDriver") === "Unfastened",
        door: targetLive ? on("TGT_DoorOpenWarning") : ["DoorFL", "DoorFR", "DoorRL", "DoorRR", "Trunk", "Hood"].some((d) => lbl(d) === "Open"),
        battery: targetLive ? on("TGT_LowBatteryWarning") : num("BatterySoC", 100) < 15,
        aeb: (targetLive ? lbl("TGT_AebDisplayed", "None") : lbl("AebWarning", "None")) !== "None",
        lane: lbl("LaneAssistActive") === "On",
        acc: accOn,
        wiper: !["Off", ""].includes(lbl("WiperMode", "Off")),
        hazard,
    };
    $$("[data-tt]").forEach((e) => e.classList.toggle("lit", !!tt[e.dataset.tt]));
    $("[data-tt=belt]").classList.toggle("blink", targetLive && on("TGT_SeatbeltChime"));
    // ADAS
    const ldw = lbl("LaneDepartureWarning", "None");
    const laneOn = lbl("LaneAssistActive") === "On";
    $("#ln-l").setAttribute("class", "ln" + (ldw === "Left" ? " warn" : laneOn ? " active" : ""));
    $("#ln-r").setAttribute("class", "ln" + (ldw === "Right" ? " warn" : laneOn ? " active" : ""));
    const lead = $("#lead-car");
    const dist = num("AccTargetDistance", 60);
    lead.style.display = on("AccTargetDetected") ? "" : "none";
    lead.setAttribute("transform", `translate(0 ${Math.max(0, Math.min(90, 90 - dist * 0.9))})`);
    $("#c-accset").innerHTML = accOn ? `<b>${Math.round(imperial ? setSp * 0.621371 : setSp)}</b> ${imperial ? "mph" : "km/h"} set${on("AccTargetDetected") ? ` · ${dist.toFixed(0)} m` : ""}` : "ACC off";
    $("#c-accset").classList.toggle("on", accOn);
    // battery and trip
    const soc = num("BatterySoC", 80);
    const socFill = $("#c-soc");
    socFill.style.width = `${Math.max(0, Math.min(100, soc))}%`;
    socFill.classList.toggle("low", soc < 15);
    $("#c-socpct").textContent = `${soc.toFixed(0)} %`;
    const range = num("RangeKm", soc * 4.2);
    $("#c-range").textContent = imperial ? `${Math.round(range * 0.621371)} mi` : `${Math.round(range)} km`;
    const odo = num("Odometer");
    $("#c-odo").textContent = imperial ? `${Math.round(odo * 0.621371).toLocaleString()} mi` : `${Math.round(odo).toLocaleString()} km`;
    const cs = lbl("ChargingState", "NotConnected");
    $("#c-charge").innerHTML = cs === "Charging" ? `${I.plug}<span>Charging ${num("ChargePower").toFixed(0)} kW</span>` : cs === "Connected" || cs === "Complete" || cs === "Fault" ? `${I.plug}<span>${cs === "Connected" ? "Plugged in" : cs}</span>` : "";
    // central alert (highest priority first)
    const aeb = targetLive ? lbl("TGT_AebDisplayed", "None") : lbl("AebWarning", "None");
    let alert = null;
    if (aeb === "Brake")
        alert = ["crit", I.aeb, "BRAKE!"];
    else if (aeb === "Prewarn")
        alert = ["warn", I.aeb, "Collision warning"];
    else if (tt.belt && targetLive && on("TGT_SeatbeltChime"))
        alert = ["crit", I.belt, "Fasten seat belt"];
    else if (tt.door && speedKmh > 3)
        alert = ["warn", I.door, "Door open"];
    else if (tt.battery)
        alert = ["warn", I.battery, "Battery low · charge soon"];
    const box = $("#c-alert");
    box.className = "cl-alert" + (alert ? " show " + alert[0] : "");
    if (alert) {
        $("#c-alert-icon").innerHTML = alert[1];
        $("#c-alert-text").textContent = alert[2];
    }
}
function renderCentre(imperial) {
    const screen = targetLive ? lbl("TGT_ActiveScreen", "Home") : "Home";
    if (screen !== lastScreen) {
        $$(".scr").forEach((s) => s.classList.toggle("active", s.dataset.scr === screen));
        lastScreen = screen;
    }
    $$("[data-dk]").forEach((e) => e.classList.toggle("on", e.dataset.dk === screen));
    const focus = Math.round(targetLive ? num("TGT_RotaryFocus") : num("Rotary_Position"));
    const mod = (n, m) => ((n % m) + m) % m;
    // status bar
    $("#s-profile").textContent = lbl("ActiveProfile", "Driver");
    const amb = num("AmbientTemp", 22);
    $("#s-amb").textContent = imperial ? `${Math.round(amb * 1.8 + 32)}°F` : `${amb.toFixed(0)}°C`;
    $("#s-lang").textContent = lbl("Language", "EN");
    const vol = targetLive ? num("TGT_Volume") : 10;
    $("#s-vol").innerHTML = `${vol === 0 ? I.mute : I.speaker}<span>${vol}</span>`;
    // volume pop-up whenever the target's volume changes
    if (lastVolume >= 0 && vol !== lastVolume) {
        const pop = $("#vol-pop");
        pop.classList.add("show");
        $("#vp-ic").innerHTML = vol === 0 ? I.mute : I.speaker;
        $("#vp-fill").style.width = `${(vol / 40) * 100}%`;
        $("#vp-num").textContent = String(vol);
        window.clearTimeout(volTimer);
        volTimer = window.setTimeout(() => pop.classList.remove("show"), 1800);
    }
    lastVolume = vol;
    // touch feedback where the finger is
    const ack = num("TGT_TouchAck");
    const pressed = lbl("Touch_State", "Released") !== "Released";
    const rip = $("#ripple");
    if (pressed || (lastTouchAck >= 0 && ack !== lastTouchAck)) {
        rip.style.left = `${(num("Touch_X") / 1919) * 100}%`;
        rip.style.top = `${(num("Touch_Y") / 719) * 100}%`;
        if (ack !== lastTouchAck) {
            rip.classList.remove("go");
            void rip.offsetWidth;
            rip.classList.add("go");
        }
    }
    rip.classList.toggle("held", pressed);
    lastTouchAck = ack;
    // parked-only lock
    $("#lock-toast").classList.toggle("show", (targetLive ? on("TGT_ParkedOnlyLock") : num("VehicleSpeed") > 5) && ["Settings", "Phone"].includes(screen));
    // media
    const source = lbl("MediaSource", "Streaming");
    const list = TRACKS[source] ?? TRACKS.Streaming;
    const trackIdx = mod(seekCount, list.length);
    const tr = list[trackIdx];
    const key = source + trackIdx;
    if (key !== lastTrackKey) {
        lastTrackKey = key;
        mediaStart = performance.now();
    }
    const playing = lbl("MediaCommand", "Play") !== "Pause";
    const [c1, c2] = tr.art.split(",");
    for (const el of [$("#m-art"), $("#t-art")])
        el.style.background = `linear-gradient(135deg, ${c1}, ${c2})`;
    $("#m-art-txt").textContent = tr.title.split(" ").map((w) => w[0]).join("");
    $("#m-src").textContent = source;
    $("#m-title").textContent = tr.title;
    $("#m-artist").textContent = tr.artist;
    $("#m-play").innerHTML = playing ? I.pause : I.play;
    if (!playing)
        mediaStart = performance.now() - mediaPos * 1000;
    mediaPos = playing ? ((performance.now() - mediaStart) / 1000) % 222 : mediaPos;
    $("#m-prog").style.width = `${(mediaPos / 222) * 100}%`;
    $("#m-pos").textContent = `${Math.floor(mediaPos / 60)}:${pad2(Math.floor(mediaPos % 60))}`;
    $$("[data-src]").forEach((e) => e.classList.toggle("on", e.dataset.src === source));
    $("#t-media").textContent = tr.title;
    $("#t-media2").textContent = `${tr.artist} · ${source}`;
    // home tiles + rotary focus
    $$(".tile").forEach((e, i) => e.classList.toggle("focus", i === mod(focus, HOME_TILES.length)));
    const eta = new Date(Date.now() + 18 * 60000);
    const etaTxt = `${pad2(eta.getHours())}:${pad2(eta.getMinutes())}`;
    $("#t-eta").textContent = etaTxt;
    $("#n-eta").textContent = etaTxt;
    // climate
    const td = num("TempDriver", 21), tp = num("TempPassenger", 21);
    const fmtT = (x) => (imperial ? `${Math.round(x * 1.8 + 32)}°` : `${x.toFixed(1)}°`);
    $("#k-td").textContent = fmtT(td);
    $("#k-tp").textContent = fmtT(tp);
    $("#d-td").textContent = fmtT(td);
    $("#d-tp").textContent = fmtT(tp);
    const fan = Math.round(num("FanLevel"));
    $("#d-fan").textContent = String(fan);
    $("#k-fan").innerHTML = Array.from({ length: 7 }, (_, i) => `<span class="${i < fan ? "on" : ""}" style="height:${14 + i * 7}px"></span>`).join("");
    const sh = (n) => `<span class="heat">${"〰".repeat(Math.max(0, Math.round(n)))}</span>`;
    $("#k-sd").innerHTML = `${I.seat}${sh(num("SeatHeatDriver"))}`;
    $("#k-sp").innerHTML = `${I.seat}${sh(num("SeatHeatPassenger"))}`;
    $("#d-sd").classList.toggle("on", num("SeatHeatDriver") > 0);
    $("#d-sp").classList.toggle("on", num("SeatHeatPassenger") > 0);
    const btn = (name, text) => `<span class="cbtn ${lbl(name) === "On" ? "on" : ""}">${text}</span>`;
    $("#k-btns").innerHTML = btn("AcOn", "A/C") + btn("ClimateAuto", "AUTO") + btn("Recirculation", "Recirc") + btn("DefrostFront", "Front defrost") + btn("DefrostRear", "Rear defrost");
    $("#k-dist").textContent = `Air: ${lbl("AirDistribution", "Face")}`;
    $("#d-ac").classList.toggle("on", lbl("AcOn") === "On");
    $("#t-clim").textContent = `${fmtT(td)} · ${fmtT(tp)}`;
    $("#t-clim2").textContent = `Fan ${fan} · A/C ${lbl("AcOn", "Off")}${lbl("ClimateAuto") === "On" ? " · AUTO" : ""}`;
    // phone list focus
    $$(".ph-row").forEach((e, i) => e.classList.toggle("focus", i === mod(focus, CONTACTS.length)));
    // settings
    const rows = [
        ["Display brightness", `${(targetLive ? num("TGT_Brightness", 80) : 80).toFixed(0)} %`],
        ["Theme", targetLive ? lbl("TGT_Theme", "Auto") : lbl("ThemeRequest", "Auto")],
        ["Volume", String(vol)],
        ["Language", lbl("Language", "EN")],
        ["Units", lbl("Units", "Metric")],
        ["Profile", lbl("ActiveProfile", "Driver")],
        ["Drive mode", lbl("DriveMode", "Normal")],
    ];
    $("#st-list").innerHTML = rows
        .map(([k, v], i) => `<div class="st-row ${i === mod(focus, rows.length) ? "focus" : ""}"><span>${k}</span><b>${v}</b><span class="chev">›</span></div>`)
        .join("");
    $("#t-set").textContent = `${lbl("ActiveProfile", "Driver")} profile`;
    $("#t-set2").textContent = `${rows[1][1]} theme · ${lbl("Language", "EN")} · ${lbl("Units", "Metric")}`;
    // vehicle status
    const doors = [["v-fl", "DoorFL"], ["v-fr", "DoorFR"], ["v-rl", "DoorRL"], ["v-rr", "DoorRR"], ["v-hood", "Hood"], ["v-trunk", "Trunk"]];
    let open = 0;
    for (const [id, sig] of doors) {
        const o = lbl(sig) === "Open";
        if (o)
            open++;
        $(`#${id}`).classList.toggle("open", o);
    }
    const soc = num("BatterySoC", 80);
    $("#v-info").innerHTML = `
    <div class="vi-big">${soc.toFixed(0)}<small>%</small></div><div class="vi-l">Battery · ${Math.round(num("RangeKm", soc * 4.2))} km range</div>
    <div class="vi-row"><span>Doors</span><b class="${open ? "bad" : ""}">${open ? `${open} open` : "All closed"}</b></div>
    <div class="vi-row"><span>Charging</span><b>${lbl("ChargingState", "NotConnected").replace("NotConnected", "Not connected")}</b></div>
    <div class="vi-row"><span>Park brake</span><b>${lbl("ParkBrake", "Applied")}</b></div>
    <div class="vi-row"><span>Headlamps</span><b>${lbl("Headlamp", "Off")}</b></div>
    <div class="vi-row"><span>Odometer</span><b>${Math.round(num("Odometer")).toLocaleString()} km</b></div>`;
    $("#t-veh").textContent = `${soc.toFixed(0)} % · ${Math.round(num("RangeKm", soc * 4.2))} km`;
    $("#t-veh2").textContent = open ? `${open} door(s) open` : "All doors closed";
    // camera
    $("#cam-gear").textContent = targetLive ? lbl("TGT_DisplayedGear", "R") : lbl("GearPosition", "R");
}
let mediaPos = 0;
let seekCount = 0;
let lastSeekNext = 0, lastSeekPrev = 0;
function trackSeeks() {
    const n = num("SWC_SeekNext"), p = num("SWC_SeekPrev");
    if (n && !lastSeekNext)
        seekCount++;
    if (p && !lastSeekPrev)
        seekCount--;
    lastSeekNext = n;
    lastSeekPrev = p;
}
// ------------------------------------------------------------------ touch input on the centre display
function setupTouch() {
    const scr = $("#screen");
    let down = false;
    let last = 0;
    const xy = (e) => {
        const r = scr.getBoundingClientRect();
        return {
            x: Math.round(Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * 1919),
            y: Math.round(Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)) * 719),
        };
    };
    const send = (e, state) => {
        const { x, y } = xy(e);
        api.send("set", { values: { Touch_X: x, Touch_Y: y, Touch_State: state, Touch_Display: "Centre" } });
    };
    scr.addEventListener("pointerdown", (e) => {
        scr.setPointerCapture(e.pointerId);
        down = true;
        send(e, "Pressed");
    });
    scr.addEventListener("pointermove", (e) => {
        if (!down || performance.now() - last < 25)
            return;
        last = performance.now();
        send(e, "Moving");
    });
    const up = (e) => {
        if (!down)
            return;
        down = false;
        send(e, "Released");
    };
    scr.addEventListener("pointerup", up);
    scr.addEventListener("pointercancel", up);
}
// ------------------------------------------------------------------ fit the 2400×760 stage to the window
function fit() {
    const vp = $("#viewport");
    const s = Math.min(vp.clientWidth / 2400, vp.clientHeight / 760);
    $("#stage").style.transform = `scale(${s})`;
}
// ------------------------------------------------------------------ wiring
function loadModel(m) {
    signals.clear();
    for (const p of m.pdus)
        for (const s of p.signals)
            signals.set(s.name, { ...s, pdu: p.name });
}
function applyStatus(s) {
    const rx = s.pdus.filter((p) => p.name.startsWith("TGT_"));
    targetLive = s.running && rx.some((p) => p.rx > 0 && !p.timed_out);
    dirty = true;
}
api.on("open", async () => {
    try {
        const hello = await api.request("hello");
        loadModel(hello.model);
        for (const [k, v] of Object.entries(hello.values))
            values.set(k, v);
        applyStatus(hello.status);
    }
    catch (e) {
        console.error(e);
    }
});
api.on("close", () => {
    targetLive = false;
    $("#vb-source").textContent = "engine not reachable · reconnecting…";
});
api.on("values", (m) => {
    for (const [k, v] of Object.entries(m.values))
        values.set(k, v);
    trackSeeks();
    dirty = true;
});
api.on("status", (m) => applyStatus(m));
buildCluster();
buildCentre();
setupTouch();
fit();
window.addEventListener("resize", fit);
api.connect();
// Redraw on changes, and once a second for the clock and media progress.
let lastFull = 0;
function frame(ts) {
    if (dirty || ts - lastFull > 250) {
        dirty = false;
        lastFull = ts;
        if (signals.size)
            render();
    }
    requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
