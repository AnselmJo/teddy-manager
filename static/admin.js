"use strict";
/* Verwaltung: Zustand, sichere Verbindung, Sicherung, Update, Übernahme vorhandener Figuren, NFC am Handy. Nutzt die Helfer aus app.js. */

const infoRow = (ic, title, sub, extra = "", cls = "") => h("li", { class: "row nav-row" }, icon(ic, cls),
  h("div", { class: "main" }, h("div", { class: "t" }, title), sub ? h("div", { class: "s wrap" }, sub) : ""), extra);
const steps = (...texts) => h("ol", { class: "steps-text" }, ...texts.map((x) => h("li", {}, x)));
const lead = (text) => h("p", { class: "muted small" }, text);

/* ---------- Zustand ---------- */
async function viewHealth() {
  setHeader(t("health"), "#einstellungen");
  const st = await api("/api/status");
  const url = h("input", { type: "url", autocomplete: "off", placeholder: st.notify.on ? "•••••• " + t("saved") : "https://ntfy.sh/…" });
  let kind = st.notify.type;
  const hint = h("p", { class: "muted small" });
  const drawHint = () => { hint.textContent = t(kind === "ntfy" ? "ntfyText" : "webhookText"); url.placeholder = st.notify.on ? "•••••• " + t("saved") : kind === "ntfy" ? "https://ntfy.sh/…" : "http://homeassistant.local:8123/api/webhook/…"; };
  drawHint();
  const notify = h("details", { class: "card fold", open: location.hash.endsWith("?melden") },
    h("summary", {}, icon("message-square"), h("span", { class: "grow" }, t("notify")), h("span", { class: "muted small" }, st.notify.on ? t("importOn") : t("importOff")), icon("chevron-down", "muted fold-ic")),
    lead(t("notifyText")), segChoice([["ntfy", "ntfy"], ["webhook", "Webhook"]], kind, (k) => { kind = k; drawHint(); }), hint,
    h("label", { class: "field" }, t("address"), url),
    h("div", { class: "btns" },
      btn("check", t("save"), async () => {
        if (!url.value.trim()) return;
        await api("/api/notify", { method: "POST", json: { url: url.value, type: kind } });
        await api("/api/notify/test", { method: "POST" }); toast(t("notifySent")); viewHealth();
      }, "btn primary"),
      st.notify.on ? btn("message-square", t("test"), async () => { await api("/api/notify/test", { method: "POST" }); toast(t("notifySent")); }) : "",
      st.notify.on ? btn("trash-2", t("turnOff"), async () => { await api("/api/notify", { method: "POST", json: { url: "", type: kind } }); viewHealth(); }) : ""));
  const enc = st.compat;
  const encoder = h("details", { class: "card fold" },
    h("summary", {}, icon("wand"), h("span", { class: "grow" }, t("encoder")), h("span", { class: "muted small" }, enc.encoder === "teddycloud" ? "TeddyCloud" : "Teddy Manager"), icon("chevron-down", "muted fold-ic")),
    lead(t("encoderText")), enc.encoder === "fallback" ? h("p", { class: "warn-text small" }, t("encoderFallback"), " ", srv(enc.encoder_error)) : "",
    segChoice([["auto", t("encoderAuto")], ["own", t("encoderOwn")]], enc.encoder_setting, async (m) => { await api("/api/encoder", { method: "POST", json: { mode: m } }); toast(t("saved")); viewHealth(); }));
  show("einstellungen",
    h("ul", { class: "list card nav-list" },
      ...(st.problems.length ? st.problems.map((p) => infoRow("triangle-alert", t("prob_" + p.kind), srv(p.info), "", "err-ic")) : [infoRow("circle-check", t("allGood"), "", "", "ok-ic")]),
      enc.ok === false ? infoRow("info", t("compatTitle"), t("compatText")) : "",
      navRow("refresh-cw", t("checkAgain"), "", null, async () => { await api("/api/status/check", { method: "POST" }).catch(() => {}); viewHealth(); })),
    notify, encoder,
    h("ul", { class: "list card nav-list" },
      navRow("undo-2", t("journal"), "", "#einstellungen/protokoll"),
      navRow("file-down", t("report"), "", null, openReport),
      h("li", { class: "row nav-row clickable", onclick: async () => { await api("/api/metrics", { method: "POST", json: { on: !st.metrics } }); viewHealth(); } },
        icon(st.metrics ? "circle-check" : "circle"), h("div", { class: "main" }, h("div", { class: "t" }, t("metrics")), h("div", { class: "s wrap" }, t("metricsText"))))),
    st.notices.length ? h("h3", {}, t("notices")) : "",
    st.notices.length ? h("ul", { class: "list card nav-list" }, ...st.notices.map((n) => infoRow(n.ok ? "circle-check" : "triangle-alert", n.resolved ? t("resolved", { x: t("prob_" + n.kind) }) : t("prob_" + n.kind), dot(relTime(n.ts), srv(n.info)), "", n.ok ? "ok-ic" : "err-ic"))) : "");
}

async function openReport() {
  const text = await api("/api/report");
  openSheet(t("report"), lead(t("reportText")), h("textarea", { rows: 14, readonly: true, class: "code" }, text),
    h("div", { class: "btns" }, btn("copy", t("copy"), async () => { if (await copyText(text)) toast(t("copied")); }, "btn primary"),
      h("a", { class: "btn", href: "https://github.com/AnselmJo/teddy-manager/issues/new/choose", target: "_blank", rel: "noopener" }, icon("external-link"), "GitHub")));
}

async function viewJournal() {
  setHeader(t("journal"), "#einstellungen/zustand");
  const entries = (await api("/api/journal")).entries.filter((e) => e.before !== e.after);
  const nice = (s) => (s ? decodeURI(s.replace(/^lib:\/\//, "")) : t("empty"));
  show("einstellungen", lead(t("journalText")), h("ul", { class: "list card nav-list" },
    ...entries.map((e) => infoRow(e.action === "release" ? "undo-2" : "pencil", e.name, h("span", {}, relTime(e.ts), h("br"), t("before"), ": ", nice(e.before), h("br"), t("after"), ": ", nice(e.after))))),
  entries.length ? "" : h("p", { class: "empty" }, t("nothing")));
}

/* ---------- Sichere Verbindung ---------- */
async function viewHttps() {
  setHeader(t("https"), "#einstellungen");
  const secure = location.protocol === "https:";
  const st = secure ? {} : await api("/api/https/prepare", { method: "POST" }).catch((e) => ({ error: e.message }));
  if (secure) {
    return show("einstellungen", h("div", { class: "card" }, h("p", {}, icon("lock", "ok-ic"), " ", t("httpsOn")), installHint()));
  }
  if (st.error || !st.enabled || !st.port) {
    return show("einstellungen", h("div", { class: "card" }, h("p", {}, icon("triangle-alert"), " ", st.error || t("httpsOff"))));
  }
  const target = `https://${location.hostname}:${st.port}/`;
  const state = h("div", {});
  const probe = () => new Promise((ok) => {
    const img = new Image();
    const end = setTimeout(() => ok(false), 5000);
    img.onload = () => { clearTimeout(end); ok(true); };
    img.onerror = () => { clearTimeout(end); ok(false); };
    img.src = `${target}static/icons/icon-192.png?${Date.now()}`;
  });
  const check = async (loud) => {
    const ok = await probe();
    state.replaceChildren(ok
      ? h("div", {}, h("p", {}, icon("circle-check", "ok-ic"), " ", t("httpsReady")), h("a", { class: "btn primary block", href: target }, icon("lock"), t("httpsOpen")))
      : h("div", {}, loud ? h("p", { class: "warn-text small" }, t("httpsNotYet")) : "", btn("refresh-cw", t("httpsCheck"), () => check(true), "btn block")));
  };
  const ios = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const android = /Android/.test(navigator.userAgent);
  const dl = (file) => h("a", { class: "btn primary block", href: "/api/https/" + file, download: ios ? null : file }, icon("download"), t("httpsGet"));
  const guide = {
    ios: () => [dl("teddy-manager.mobileconfig"), steps(t("httpsIos1"), t("httpsIos2"), t("httpsIos3"))],
    android: () => [dl("teddy-manager.crt"), steps(t("httpsAnd1"), t("httpsAnd2"))],
    pc: () => [dl("teddy-manager.crt"), steps(t("httpsPc1"), t("httpsPc2"))],
  };
  const body = h("div", {});
  const pick = (k) => body.replaceChildren(...guide[k]());
  const first = ios ? "ios" : android ? "android" : "pc";
  pick(first);
  show("einstellungen",
    h("div", { class: "card" }, h("p", {}, t("httpsWhy")), h("ul", { class: "plain" }, ...["httpsWhy1", "httpsWhy2", "httpsWhy3"].map((k) => h("li", {}, icon("check", "sm"), " ", t(k))))),
    st.own ? "" : h("div", { class: "card" }, h("h3", { class: "first" }, t("httpsStep1")),
      segChoice([["ios", "iPhone / iPad"], ["android", "Android"], ["pc", "PC / Mac"]], first, pick), body, lead(t("httpsSafe")), h("p", { class: "muted small mono" }, "SHA-256 ", st.fingerprint)),
    h("div", { class: "card" }, h("h3", { class: "first" }, t(st.own ? "httpsOpen" : "httpsStep2")), state));
  check(false);
}

function installHint() {
  if (window.matchMedia("(display-mode: standalone)").matches) return "";
  const ios = /iPad|iPhone|iPod/.test(navigator.userAgent);
  return h("div", {}, S.install ? btn("smartphone", t("installApp"), async () => { S.install.prompt(); S.install = null; }, "btn primary block") : lead(t(ios ? "installIos" : "installOther")));
}
window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); S.install = e; });

/* ---------- Sicherung ---------- */
async function viewBackup(st) {
  setHeader(t("storage"), "#einstellungen");
  const size = await api("/api/backup/size");
  const pass = h("input", { type: "password", autocomplete: "new-password", placeholder: t("optional") });
  let songs = false;
  const file = h("input", { type: "file", accept: ".tmbackup,.tar,.sqlite,application/octet-stream", hidden: true });
  file.addEventListener("change", () => file.files[0] && restoreSheet(file.files[0]));
  show("einstellungen",
    h("ul", { class: "list card nav-list" },
      infoRow("hard-drive", "Teddy Manager", "", h("span", { class: "muted small" }, fmtBytes(st.usage))),
      infoRow("hard-drive", t("free"), "", h("span", { class: "muted small" }, fmtBytes(st.free)))),
    h("div", { class: "card" }, h("h3", { class: "first" }, t("backup")), lead(t("backupText")),
      segChoice([[false, `${t("backupSmall")} · ${fmtBytes(size.small)}`], [true, `${t("backupBig")} · ${fmtBytes(size.big)}`]], songs, (v) => { songs = v; }),
      h("label", { class: "field" }, t("backupPass"), pass), lead(t("backupPassText")),
      btn("download", t("backupGet"), async () => {
        const { ticket } = await api("/api/backup/prepare", { method: "POST", json: { password: pass.value, media: songs } });
        location.href = "/api/backup/download?ticket=" + encodeURIComponent(ticket);
      }, "btn primary block")),
    h("div", { class: "card" }, h("h3", { class: "first" }, t("restore")), lead(t("restoreText")), file, btn("rotate-ccw", t("restorePick"), () => file.click(), "btn block")));
}

function restoreSheet(file) {
  const pass = h("input", { type: "password", autocomplete: "off", placeholder: t("restorePass") });
  const go = btn("rotate-ccw", t("restore"), async () => {
    go.disabled = true;
    const form = new FormData();
    form.append("file", file); form.append("password", pass.value);
    try {
      const r = await api("/api/restore", { method: "POST", form });
      openSheet(t("restore"), h("p", {}, icon("circle-check", "ok-ic"), " ", t("restoreDone", { t: r.tonies, m: r.media })),
        r.missing ? h("p", { class: "warn-text small" }, t("restoreMissing", { n: r.missing }), " ", r.titles.join(", ")) : "", lead(t("restoreAfter")),
        btn("check", "OK", () => { closeSheet(); location.hash = "#tonies"; }, "btn primary block"));
    } finally { go.disabled = false; }
  }, "btn primary block");
  openSheet(t("restore"), h("p", {}, h("b", {}, file.name), " · ", fmtBytes(file.size)), h("p", { class: "warn-text small" }, t("restoreWarn")), h("label", { class: "field" }, t("backupPass"), pass), go);
}

/* ---------- Update aus der App ---------- */
function updateButton(version) {
  const label = h("span", {}, t("updNow", { x: version }));
  const b = h("button", { class: "btn primary block", onclick: async () => {
    if (!confirm(t("updAsk"))) return;
    b.disabled = true;
    label.textContent = t("updRunning");
    try { await api("/api/update", { method: "POST" }); } catch (e) { b.disabled = false; return; }
    const before = (await api("/api/health", { quiet: true }).catch(() => ({}))).version, end = Date.now() + 15 * 60000;
    while (Date.now() < end) {
      await new Promise((r) => setTimeout(r, 3000));
      const now = await fetch("/api/health", { cache: "no-store" }).then((r) => r.json(), () => null);
      if (now && now.version !== before) { toast(t("updDone", { x: now.version })); return setTimeout(() => location.reload(), 1200); }
      const s = now && await api("/api/update", { quiet: true }).catch(() => null);
      if (s && (s.step === "error" || s.step === "current" || s.step === "done")) {
        b.disabled = false; label.textContent = t("updNow", { x: version });
        return toast(s.step === "error" ? `${t("updFailed")} (${s.error})` : t("upd_current"), { err: s.step === "error", ms: 9000 });
      }
    }
  } }, icon("refresh-cw"), label);
  return b;
}

/* ---------- Vorhandene Figuren übernehmen ---------- */
async function openAdopt() {
  const { figures } = await api("/api/adopt");
  const picked = new Set(figures.map((f) => f.uid)), names = {};
  const go = btn("check", t("adoptGo"), async () => {
    go.disabled = true;
    try {
      const r = await api("/api/adopt", { method: "POST", json: { figures: [...picked].map((uid) => ({ uid, name: names[uid] })) } });
      closeSheet();
      toast(r.failed.length ? t("adoptFailed", { x: r.failed.map((f) => f.name).join(", ") }) : t("adoptDone", { n: r.adopted.length }), { err: r.failed.length > 0 });
      if (location.hash === "#tonies" || !location.hash) viewTonies(); else location.hash = "#tonies";
    } finally { go.disabled = false; }
  }, "btn primary block");
  openSheet(t("adopt"), lead(t("adoptText")), h("ul", { class: "list" }, ...figures.map((f) => {
    const box = h("input", { type: "checkbox", checked: true, "aria-label": f.name, onchange: () => { box.checked ? picked.add(f.uid) : picked.delete(f.uid); go.disabled = !picked.size; } });
    return h("li", { class: "row" }, box, thumb(f.picture, f.radio ? "radio" : "circle"),
      h("input", { type: "text", value: f.name, maxlength: 60, "aria-label": t("name"), oninput: (e) => { names[f.uid] = e.target.value; } }));
  })), figures.length ? go : h("p", { class: "empty" }, t("nothing")));
}

/* ---------- Figur mit dem Handy lesen (Android, nur über HTTPS) ---------- */
const nfcOk = () => "NDEFReader" in window && window.isSecureContext;
/* Android nennt die Kennung mit dem letzten Byte zuerst: …:04:E0 */
function nfcUid(serial) {
  const hex = String(serial || "").toUpperCase().replace(/[^0-9A-F]/g, "");
  if (hex.length !== 16) return null;
  return hex.startsWith("E0") ? hex : hex.endsWith("E0") ? hex.match(/../g).reverse().join("") : null;
}
async function nfcScan(onUid) {
  const stop = new AbortController();
  const reader = new NDEFReader();
  await reader.scan({ signal: stop.signal });
  reader.onreading = (e) => { const uid = nfcUid(e.serialNumber); if (uid) { stop.abort(); onUid(uid); } else toast(t("nfcWrong"), { err: true }); };
  reader.onreadingerror = () => toast(t("nfcFailed"), { err: true });
  return () => stop.abort();
}
