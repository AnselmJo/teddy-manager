// Service Worker: macht die App installierbar, hält die Oberfläche offline verfügbar
// und spielt aufs Handy geladene Tonies auch ohne Verbindung (mit Spulen).
const CACHE = "tm-__V__";
const OFF = "tm-offline";   // aufs Handy geladene Tonies – bleibt bei Updates erhalten
const API = "tm-api";       // letzter bekannter Stand für die Anzeige ohne Netz
const SHELL = ["/", "/static/style.css?v=__V__", "/static/i18n.js?v=__V__", "/static/app.js?v=__V__", "/static/admin.js?v=__V__", "/static/vendor/icons.svg?v=__V__", "/static/vendor/Sortable.min.js", "/static/icons/icon.svg?v=2"];
const PLAY = /^\/api\/tags\/[0-9a-f]{16}\/play$/;
const LAST = [/^\/api\/tags$/, /^\/api\/tonies$/, /^\/api\/tonies\/\d+$/, /^\/api\/kids$/, /^\/api\/settings$/, /^\/api\/tags\/[0-9a-f]{16}\/chapters$/, /^\/img\//];

self.addEventListener("install", (e) => { e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL))); self.skipWaiting(); });
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => ![CACHE, OFF, API].includes(k)).map((k) => caches.delete(k)))));
  self.clients.claim();
});

// Teil einer gespeicherten Datei liefern (der Player fragt mit „Range“, damit er spulen kann)
async function ranged(req, hit) {
  const range = req.headers.get("range");
  if (!range) return hit;
  const blob = await hit.blob();
  const m = /bytes=(\d*)-(\d*)/.exec(range) || [];
  let start = m[1] ? +m[1] : 0, end = m[2] ? +m[2] : blob.size - 1;
  if (!m[1] && m[2]) { start = Math.max(0, blob.size - +m[2]); end = blob.size - 1; }
  end = Math.min(end, blob.size - 1);
  if (start > end) return new Response(null, { status: 416, headers: { "Content-Range": `bytes */${blob.size}` } });
  return new Response(blob.slice(start, end + 1), { status: 206, headers: {
    "Content-Type": hit.headers.get("Content-Type") || "audio/ogg", "Content-Range": `bytes ${start}-${end}/${blob.size}`,
    "Content-Length": String(end - start + 1), "Accept-Ranges": "bytes" } });
}

// Ohne Netz: letzte Antwort, markiert, damit die App einen Hinweis zeigt
async function fallback(req, hit) {
  hit = hit || (await caches.match(req, { cacheName: API })) || (await caches.match(req, { cacheName: OFF }));
  if (!hit) return Response.error();
  const headers = new Headers(hit.headers);
  headers.set("X-TM-Offline", "1");
  return new Response(await hit.blob(), { status: hit.status, headers });
}

// Unterwegs hängt eine Verbindung zur Heimnetz-Adresse oft lange, statt sofort zu scheitern.
// Darum: Netz nur kurz abwarten, dann den gespeicherten Stand nehmen und eine Weile direkt offline bleiben.
// Der Zustand wird auch im Cache gemerkt, weil der Browser den Service Worker jederzeit neu starten kann.
let offlineUntil = 0;
const timeout = (ms) => new Promise((_, rej) => setTimeout(() => rej(new Error("timeout")), ms));
async function isOffline() {
  if (Date.now() < offlineUntil) return true;
  const r = await caches.match("/__offline", { cacheName: API });
  const until = r ? +(await r.text()) : 0;
  if (Date.now() < until) { offlineUntil = until; return true; }
  return false;
}
function setOffline() {
  offlineUntil = Date.now() + 20000;
  caches.open(API).then((c) => c.put("/__offline", new Response(String(offlineUntil))));
}
function setOnline() {
  if (!offlineUntil) return;
  offlineUntil = 0;
  caches.open(API).then((c) => c.delete("/__offline"));
}
async function netOrCache(req, cacheName, { wait, key, mark, store }) {
  const cached = () => caches.match(key || req, { cacheName });
  const use = (c) => (mark ? fallback(req, c) : c);
  if (await isOffline()) { const c = await cached(); if (c) return use(c); if (mark) return Response.error(); }
  const net = fetch(req).then((r) => {
    if (mark || key) setOnline();   // nur echte Server-Antworten zählen (Dateien kommen evtl. aus dem Browser-Cache)
    if (r.ok && store) { const copy = r.clone(); caches.open(cacheName).then((c) => c.put(key || req, copy)); }
    return r;
  });
  try {
    return await Promise.race([net, timeout(wait)]);
  } catch (e) {
    const c = await cached();
    if (c) { setOffline(); return use(c); }
    // nichts gespeichert: Oberfläche weiter abwarten (langsamer erster Start), Daten höchstens 15 s
    try { return await (mark ? Promise.race([net, timeout(15000)]) : net); } catch (e2) { setOffline(); return Response.error(); }
  }
}

self.addEventListener("fetch", (e) => {
  const req = e.request, u = new URL(req.url);
  if (req.method !== "GET" || u.origin !== location.origin) return;
  if (PLAY.test(u.pathname)) {
    if (u.searchParams.has("fresh")) return;   // gerade aufs Handy laden: immer vom Server
    e.respondWith(caches.open(OFF).then((c) => c.match(u.origin + u.pathname)).then((hit) => (hit ? ranged(req, hit) : fetch(req))));
    return;
  }
  if (req.mode === "navigate" && u.pathname === "/") {   // App-Start: Seite selbst, auch ohne Netz
    e.respondWith(netOrCache(req, CACHE, { wait: 3000, key: "/", store: true }));
    return;
  }
  if (LAST.some((r) => r.test(u.pathname))) { e.respondWith(netOrCache(req, API, { wait: 3000, mark: true, store: true })); return; }
  if (u.pathname.startsWith("/api/")) {
    e.respondWith(isOffline().then((off) => (off ? Response.error() : fetch(req))));   // gerade kein Netz: nicht hängen lassen
    return;
  }
  if (u.pathname === "/share") return;
  const shell = SHELL.includes(u.pathname + u.search) || u.pathname.startsWith("/static/");
  e.respondWith(netOrCache(req, CACHE, { wait: 3000, store: shell }));
});
