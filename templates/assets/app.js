/* master.charts — single page app. Data: data/results.json (+ charts/, feed, market, breadth, backtest). */
(function () {
  "use strict";
  if (window.MC_STARTED) return;        // asked for twice on a slow connection (see index.html) and both copies came
  window.MC_STARTED = true;

  // ------------------------------------------------------------------ state & storage
  const S = { R: null, rows: [], bySym: {}, feed: null, market: null, breadth: null, charts: {}, bt: {} };
  // Each user profile keeps its own copy of everything saved (watchlist, notes, screens, settings).
  // The first profile ("Hitesh Personal", called "Me" before) uses the original keys, so data saved before profiles existed stays with it.
  const profiles = {
    list() { try { const v = JSON.parse(localStorage.getItem("bp__profiles") || "null"); if (Array.isArray(v) && v.length) { if (v[0] === "Me") v[0] = "Hitesh Personal"; return v; } return ["Hitesh Personal"]; } catch (e) { return ["Hitesh Personal"]; } },
    current() { let c = null; try { c = localStorage.getItem("bp__profile"); } catch (e) { /* */ } const l = this.list(); return l.includes(c) ? c : l[0]; },
    prefix(name) { const n = name || this.current(); return n === this.list()[0] ? "bp_" : "bp_u:" + n + ":"; },
    save(l) { try { localStorage.setItem("bp__profiles", JSON.stringify(l)); } catch (e) { /* */ } },
    use(name) { try { localStorage.setItem("bp__profile", name); } catch (e) { /* */ } },
  };
  const store = {
    get(k, d) { try { const v = localStorage.getItem(profiles.prefix() + k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem(profiles.prefix() + k, JSON.stringify(v)); } catch (e) { /* private mode */ } sync.touch(); },
    del(k) { try { localStorage.removeItem(profiles.prefix() + k); } catch (e) { /* */ } sync.touch(); },
  };

  // ------------------------------------------------------------------ profile sync through a private GitHub repo
  // window.MC_SYNC = {repo, token} comes from assets/sync-config.js (written at build time from the PROFILE_TOKEN
  // secret). Each profile is one file, profiles/<name>.json = {name, updated, data: {key: raw value}}; the list of
  // profiles is profiles/_list.json. The newer copy wins (cloud or this browser); every change is saved within seconds.
  const sync = {
    cfg: (typeof window !== "undefined" && window.MC_SYNC && window.MC_SYNC.token && window.MC_SYNC.repo) ? window.MC_SYNC : null,
    shas: {}, timer: null, busy: null, state: "off", msg: "", at: null, ready: false, dirty: false,
    get on() { return !!this.cfg; },
    file(name) { return "profiles/" + (String(name).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "user") + ".json"; },
    updKey(name) { return "bp__upd:" + name; },
    localUpd(name) { try { return +(localStorage.getItem(this.updKey(name)) || 0); } catch (e) { return 0; } },
    setLocalUpd(name, t) { try { localStorage.setItem(this.updKey(name), String(t)); } catch (e) { /* */ } },
    b64(s) { return btoa(unescape(encodeURIComponent(s))); },
    unb64(s) { return decodeURIComponent(escape(atob(String(s).replace(/\n/g, "")))); },
    async api(path, opt = {}) {
      const ctl = new AbortController(); const tm = setTimeout(() => ctl.abort(), 12000);
      try {
        return await fetch(`${this.cfg.api || "https://api.github.com"}/repos/${this.cfg.repo}/contents/${path}`, { ...opt, cache: "no-store", signal: ctl.signal,
          headers: { Authorization: "Bearer " + this.cfg.token, Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", ...(opt.body ? { "Content-Type": "application/json" } : {}) } });
      } finally { clearTimeout(tm); }
    },
    async getFile(path) {
      const r = await this.api(path + "?t=" + Date.now());
      if (r.status === 404) { delete this.shas[path]; return null; }
      if (!r.ok) throw new Error("GitHub said " + r.status);
      const j = await r.json(); this.shas[path] = j.sha;
      return JSON.parse(this.unb64(j.content));
    },
    async putFile(path, obj, retry = true) {
      const body = { message: `${obj.name || "profiles"}: saved from master.charts`, content: this.b64(JSON.stringify(obj)) };
      if (this.shas[path]) body.sha = this.shas[path];
      const r = await this.api(path, { method: "PUT", body: JSON.stringify(body) });
      if ((r.status === 409 || r.status === 422) && retry) { try { await this.getFile(path); } catch (e) { /* */ } return this.putFile(path, obj, false); }
      if (!r.ok) throw new Error("GitHub said " + r.status);
      const j = await r.json(); this.shas[path] = j.content && j.content.sha;
    },
    keysOf(name) {
      const pre = profiles.prefix(name), first = pre === "bp_";
      const out = [];
      try { for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); if (k && k.startsWith(pre) && !(first && (k.startsWith("bp__") || k.startsWith("bp_u:") || k === "bp_theme"))) out.push(k); } } catch (e) { /* */ }
      return out;
    },
    dump(name) {
      const pre = profiles.prefix(name), data = {};
      for (const k of this.keysOf(name)) data[k.slice(pre.length)] = localStorage.getItem(k);
      return { name, updated: this.localUpd(name) || Date.now(), data };
    },
    load(name, obj) {
      const pre = profiles.prefix(name);
      try { for (const k of this.keysOf(name)) localStorage.removeItem(k); for (const [k, v] of Object.entries(obj.data || {})) localStorage.setItem(pre + k, v); } catch (e) { /* */ }
      this.setLocalUpd(name, obj.updated || Date.now());
    },
    // cloud + this browser's never-synced data: lists are joined, keyed things combined (the cloud wins a clash)
    merge(cloud, local) {
      const out = { ...local, ...cloud };
      const P = (s, d) => { try { const v = JSON.parse(s); return v ?? d; } catch (e) { return d; } };
      if (local.watchlist) { const a = P(cloud.watchlist, []), b = P(local.watchlist, []); out.watchlist = JSON.stringify([...a, ...b.filter((x) => !a.includes(x))]); }
      for (const k of ["wl_meta", "notes", "screens"]) if (local[k]) out[k] = JSON.stringify({ ...P(local[k], {}), ...P(cloud[k], {}) });
      if (local.palerts) { const a = P(cloud.palerts, []), ids = new Set(a.map((x) => x.id)); out.palerts = JSON.stringify([...a, ...P(local.palerts, []).filter((x) => !ids.has(x.id))]); }
      return out;
    },
    status(state, msg) { this.state = state; this.msg = msg || ""; if (state === "ok") this.at = new Date(); const el = document.getElementById("pf-sync"); if (el) el.innerHTML = this.label(); const b = document.getElementById("profile"); if (b) b.classList.toggle("pf-err", state === "err"); },
    label() {
      if (!this.on) return "Saved in this browser only — cloud sync is not set up.";
      if (this.state === "ok") return `☁ Saved to your GitHub · ${this.at ? this.at.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" }) : ""} — opens the same on any device`;
      if (this.state === "saving") return "☁ Saving…";
      if (this.state === "err") return `⚠ Not saved to GitHub yet (${esc(this.msg)}). Your changes are kept here and will be sent again.`;
      return "☁ Connecting…";
    },
    touch() {                                    // a change in this browser: stamp it, save it soon
      if (!this.ready) return;
      this.setLocalUpd(profiles.current(), Date.now());
      this.dirty = true;
      if (!this.on) return;
      clearTimeout(this.timer); this.status("saving");
      this.timer = setTimeout(() => this.push(), 2500);
    },
    async push() {
      if (!this.on) return;
      if (this.busy) { await this.busy; }
      const name = profiles.current();
      this.busy = (async () => {
        try { this.dirty = false; await this.putFile(this.file(name), this.dump(name)); this.status("ok"); }
        catch (e) { this.dirty = true; this.status("err", /fetch|network/i.test(e.message || "") ? "can't reach GitHub — offline?" : e.message || "offline"); clearTimeout(this.timer); this.timer = setTimeout(() => this.push(), 30000); }
      })();
      await this.busy; this.busy = null;
    },
    async flush() { if (this.on && this.dirty) { clearTimeout(this.timer); await this.push(); } },
    deleted() { try { return JSON.parse(localStorage.getItem("bp__deleted") || "[]"); } catch (e) { return []; } },
    forget(name) { const d = this.deleted(); if (!d.includes(name)) d.push(name); try { localStorage.setItem("bp__deleted", JSON.stringify(d)); localStorage.removeItem(this.updKey(name)); } catch (e) { /* */ } },
    unforget(name) { try { localStorage.setItem("bp__deleted", JSON.stringify(this.deleted().filter((x) => x !== name))); } catch (e) { /* */ } },
    async pushList() {
      if (!this.on) return;
      try {
        const cur = await this.getFile("profiles/_list.json").catch(() => null);
        const mine = profiles.list();
        const deleted = [...new Set([...((cur && cur.deleted) || []), ...this.deleted()])].filter((n) => !mine.includes(n));
        await this.putFile("profiles/_list.json", { name: "profile list", profiles: mine, deleted, updated: Date.now() });
      } catch (e) { this.status("err", e.message); }
    },
    async remove(name) {
      if (!this.on) return;
      const p = this.file(name);
      try { if (!this.shas[p]) await this.getFile(p); if (this.shas[p]) await this.api(p, { method: "DELETE", body: JSON.stringify({ message: `${name}: deleted from master.charts`, sha: this.shas[p] }) }); delete this.shas[p]; } catch (e) { /* the list no longer names it */ }
    },
    // at start (and when the tab comes back): bring this browser and GitHub to the newer copy
    async pull() {
      if (!this.on) { this.ready = true; return false; }
      let changed = false;
      try {
        const lst = await this.getFile("profiles/_list.json");
        const local = profiles.list();
        if (lst && Array.isArray(lst.profiles)) {
          const gone = new Set([...(lst.deleted || []), ...this.deleted()]);
          gone.delete(local[0]);                                  // the first user is never removed
          let merged = [...local, ...lst.profiles.filter((n) => !local.includes(n))].filter((n) => !gone.has(n));
          for (const n of local.filter((x) => gone.has(x))) {     // deleted on another device: drop its data here too
            const pre = profiles.prefix(n);
            try { Object.keys(localStorage).filter((k) => k.startsWith(pre)).forEach((k) => localStorage.removeItem(k)); } catch (e) { /* */ }
          }
          if (merged.join("|") !== local.join("|")) {
            const cur = profiles.current();
            profiles.save(merged); changed = true;
            if (!merged.includes(cur)) profiles.use(merged[0]);
          }
          if (merged.join("|") !== lst.profiles.join("|")) await this.pushList();
        } else await this.pushList();
        const name = profiles.current(), path = this.file(name);
        const cloud = await this.getFile(path);
        const mine = this.localUpd(name), hasLocal = this.keysOf(name).length > 0;
        if (cloud && !mine && hasLocal) {
          // this browser holds data saved before sync existed: combine it with the cloud copy, never throw it away
          const merged = this.merge(cloud.data || {}, this.dump(name).data);
          const obj = { name, updated: Date.now(), data: merged };
          this.load(name, obj); await this.putFile(path, obj); changed = true;
        } else if (cloud && (cloud.updated || 0) > mine) { this.load(name, cloud); changed = true; }
        else if (hasLocal && (!cloud || mine > (cloud.updated || 0))) { if (!mine) this.setLocalUpd(name, Date.now()); await this.putFile(path, this.dump(name)); }
        this.status("ok");
      } catch (e) { this.status("err", e.name === "AbortError" ? "GitHub did not answer" : e.message || "offline"); }
      this.ready = true;
      return changed;
    },
  };
  const $ = (sel, el) => (el || document).querySelector(sel);
  const $$ = (sel, el) => Array.from((el || document).querySelectorAll(sel));
  const app = () => $("#app");
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const STAGES = ["forming", "fresh", "climbing", "played"];
  const STAGE_NAME = { forming: "Forming", fresh: "Fresh breakout", climbing: "Climbing", played: "Played out" };
  const STAGE_TIP = {
    forming: "An open base that passes the screen today, still under its pivot (the highest close of the base).",
    fresh: "Closed above the pivot of a qualifying base within the last few sessions.",
    climbing: "Broke out earlier and is still holding — has not hit the played-out rule.",
    played: "The breakout fell back: hit the played-out rule (by default a close 8% under the pivot, or a close under the 50-day line).",
  };

  // field labels + explanations (used by tooltips, the screen editor, list view)
  const F = {
    baseWk: ["Base", "wk", "How long the base has lasted, in weeks (sessions ÷ 5), from the day after the pivot day."],
    baseDepth: ["Depth", "%", "How far the base fell from its pivot to its lowest low, in %."],
    pivot: ["Pivot", "₹", "The base's lid: its highest close. A close above it that holds is a breakout."],
    low: ["Base low", "₹", "Lowest low inside the base."],
    coil: ["Tightening", "", "Average daily range in the 2nd half of the base ÷ the 1st half. Under 1 = the price is coiling tighter."],
    dry: ["Dry-up", "", "Average volume in the 2nd half of the base ÷ the 1st half. Under 1 = sellers drying up."],
    ud: ["Up/down vol", "", "Volume on up days ÷ volume on down days inside the base. Above 1 = accumulation."],
    net: ["Up/down net", "", "(up-day volume − down-day volume) ÷ total, from −1 to +1."],
    ext: ["To pivot", "%", "Close vs the pivot, in %. Negative = still under the lid."],
    level: ["Level", "", "1 = the base began at the all-time high (blue sky). 2, 3… = inner bases nested below a higher pivot."],
    overhead: ["Overhead", "%", "Distance from this pivot up to the next pivot above it (resistance)."],
    nested: ["Inner bases", "", "Open bases nested inside this one."],
    squats: ["Squats", "", "Days whose high went above the pivot but closed back under it."],
    shakeouts: ["Shakeouts", "", "New base lows that closed back above the old low and were never closed under again."],
    dryDepth: ["Dryness depth", "", "Quietest 3-day volume ÷ the base's median volume. Low = very quiet."],
    quietAgo: ["Quiet day", "sess ago", "Sessions since the quietest 3-day stretch."],
    tcount: ["Contractions", "", "Number of pullbacks (zigzag) inside the base — the T-count of a VCP."],
    tdecr: ["Each tighter", "", "1 if every pullback was shallower than the one before."],
    tlast: ["Last contraction", "%", "Depth of the latest pullback, in %."],
    rs: ["RS", "", "Relative strength rating 1–99: weighted 3/6/9/12-month return (40/20/20/20) ranked against every NSE and BSE stock."],
    rsMom: ["RS Δ1m", "", "Change in RS rating over the last month (21 sessions)."],
    vs50: ["vs 50D", "%", "Close vs the 50-day simple moving average."],
    vs150: ["vs 150D", "%", "Close vs the 150-day simple moving average."],
    vs200: ["vs 200D", "%", "Close vs the 200-day simple moving average."],
    fromHigh: ["Off 52w high", "%", "How far under the highest close of the last 52 weeks."],
    aboveLow: ["Above 52w low", "%", "How far above the 52-week low."],
    fromAth: ["Off ATH", "%", "How far under the all-time high close."],
    mcap: ["Mcap", "₹cr", "Market capitalisation in ₹ crore."],
    turn: ["Turnover", "₹cr", "Median daily traded value over 20 sessions, ₹ crore."],
    liquid: ["Liquid", "", "Passes the liquidity floor (price, median turnover, market cap)."],
    listedSess: ["Sessions listed", "", "Trading sessions since listing (or since 2012)."],
    listedWk: ["Weeks listed", "wk", "Weeks since listing."],
    tt: ["Trend template", "", "Minervini trend template: close > 50 > 150 > 200-day, 200-day rising, ≥30% above the 52w low, within 25% of the high, RS ≥ 70."],
    vol1050: ["Vol 10/50", "", "10-day average volume ÷ 50-day average. Under 1 = quieter lately."],
    atr1050: ["ATR 10/50", "", "10-day average true range ÷ 50-day. Under 1 = tightening."],
    ud50: ["U/D vol 50d", "", "Up-day ÷ down-day volume over 50 sessions."],
    price: ["Price", "₹", "Last close."],
  };
  const tipOf = (k) => (F[k] ? F[k][2] : "");
  const labOf = (k) => (F[k] ? F[k][0] : k);

  // ------------------------------------------------------------------ formatting
  const n2 = (x, d = 2) => (x === null || x === undefined || Number.isNaN(x) ? "—" : (+x).toFixed(d));
  const pct = (x, d = 1, plus = true) => {
    if (x === null || x === undefined) return "—";
    const t = (+x).toFixed(d), zero = +t === 0;                 // never "-0.0%" or "+0.0%"
    return `${plus && x > 0 && !zero ? "+" : ""}${zero ? t.replace("-", "") : t}%`;
  };
  // one way to write dates everywhere: "Tue, 22 Dec 2026", "22 Dec 2026", or "22 Dec" within the current data year
  const dMed = (d) => new Date(d + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
  const dFull = (d) => new Date(d + "T00:00:00").toLocaleDateString("en-IN", { weekday: "short" }) + ", " + dMed(d);
  const dMin = (d) => (d.slice(0, 4) === S.R.asof.slice(0, 4) ? new Date(d + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" }) : dMed(d));
  const t12 = (hm) => { const [h, m] = hm.split(":"); return `${h % 12 || 12}:${m} ${h < 12 ? "am" : "pm"}`; };
  const updatedAt = () => { const [d, hm] = String(S.R.generated || "").split(" "); return hm ? `${d === S.R.asof ? "" : dMin(d) + ", "}${t12(hm)} IST` : d; };
  const asofHTML = () => `Data as of <b>${esc(dFull(S.R.asof))}</b> close · updated ${esc(updatedAt())} · ${S.rows.length.toLocaleString("en-IN")} stocks`;
  const inr = (x) => (x === null || x === undefined ? "—" : "₹" + (+x).toLocaleString("en-IN", { maximumFractionDigits: x >= 1000 ? 0 : 2, minimumFractionDigits: x >= 1000 ? 0 : 2 }));
  const crore = (x) => (x === null || x === undefined ? "—" : x >= 100000 ? "₹" + (x / 100000).toFixed(2).replace(/\.?0+$/, "") + "L cr" : x >= 1000 ? "₹" + (x / 1000).toFixed(2).replace(/\.?0+$/, "") + "K cr" : "₹" + Math.round(x).toLocaleString("en-IN") + " cr");
  const cls = (x) => (x > 0 ? "pos" : x < 0 ? "neg" : "");
  const info = (k, extra) => `<i class="i" data-tip="${esc(extra || tipOf(k))}">i</i>`;
  const label = (types, num, wk) => [types && types.length ? types.join("+") : null, num ? "B" + num : null, Math.round(wk) + "w"].filter(Boolean).join(" · ");

  // ------------------------------------------------------------------ data
  // Now and then a request never gets an answer, or stops halfway, and the browser waits for it forever: the page stayed
  // on the old one after a tap on Home. So: no answer in 8 s, a failure or a stall asks again, up to five times, and the first
  // whole answer wins. Every other try leaves the credentials out: browsers send those over a connection of their own, so a
  // connection that died quietly can't swallow every try.
  const TRIES = 5;
  function getJSON(url) {
    return new Promise((ok, no) => {
      const ctls = [];
      let n = 0, open = 0, coming = 0, over = false, tm = null;
      const end = (f, v) => { if (over) return; over = true; clearTimeout(tm); ctls.forEach((c) => c.abort()); f(v); };
      const again = (ms) => { clearTimeout(tm); if (!over && n < TRIES) tm = setTimeout(ask, ms); };
      async function ask() {
        const i = n++, ctl = new AbortController();
        let got = false;
        open++; ctls.push(ctl); again(8000);
        const late = setTimeout(() => ctl.abort(), 45000);
        try {
          const r = await fetch(url, { cache: i ? "no-store" : "no-cache", credentials: i % 2 ? "omit" : "same-origin", signal: ctl.signal });
          clearTimeout(late);
          if (r.status >= 500) throw new Error(url + " " + r.status);
          if (!r.ok) return end(no, new Error(url + " " + r.status));
          got = true; coming++; clearTimeout(tm);                 // it answers: no more asking while the data keeps coming
          end(ok, await (await readAll(r)).json());
        } catch (e) {
          clearTimeout(late); open--; if (got) coming--;
          if (over || coming) return;
          if (n < TRIES) again(700); else if (!open) end(no, e);
        }
      }
      ask();
    });
  }
  // the whole answer; an error when nothing more arrives for 10 s
  async function readAll(r) {
    const rd = r.body.getReader(), parts = [];
    for (;;) {
      let tm = null;
      const x = await Promise.race([rd.read(), new Promise((ok) => { tm = setTimeout(ok, 10000); })]).finally(() => clearTimeout(tm));
      if (!x) { rd.cancel().catch(() => {}); throw new Error("stopped halfway"); }
      if (x.done) return new Response(new Blob(parts));
      parts.push(x.value);
    }
  }

  function unpack(arr, fields) { const o = {}; fields.forEach((k, i) => (o[k] = arr[i])); return o; }

  // an RS rating needs a year of trading behind it: BananaPatterns shows NA until then
  function unpackSM(arr) {
    const m = unpack(arr, S.R.fields.sm);
    if (m.listedSess !== null && m.listedSess !== undefined && m.listedSess < S.R.universe.min_history_days) m.rs = m.rsMom = null;
    return m;
  }

  function prepRow(r) {
    r.SM = unpackSM(r.sm);
    for (const f of r.f) { f.M = unpack(f.m, S.R.fields.m); f.label = label(f.types, f.num, f.M.baseWk); }
    for (const e of r.e) {
      e.M = unpack(e.m, S.R.fields.m); e.SMb = unpackSM(e.sm);
      e.PO = {}; S.R.fields.po.forEach((k, i) => (e.PO[k] = e.po[i]));
      e.label = label(e.types, e.num, e.M.baseWk);
    }
  }

  async function loadMain() {
    // results dates, F&O, surveillance and latest filings: the site works without them
    const extra = getJSON("data/extras.json").catch(() => null);
    S.R = await getJSON("data/results.json");
    S.X = { isin: {}, bse: {}, inv: {}, res: {}, fo: [], sv: {}, an: {}, cats: [], ind: {}, ...((await extra) || {}) };
    S.fo = new Set(S.X.fo);
    S.rows = S.R.rows;
    S.rows.forEach(prepRow);
    S.bySym = {};
    for (const r of S.rows) S.bySym[r.s] = r;
    $("#asof").innerHTML = asofHTML();
    try { S.feed = await getJSON("data/feed.json"); } catch (e) { S.feed = {}; }
  }

  // ------------------------------------------------------------------ live (delayed) intraday prices
  // A job runs every 15 minutes while NSE is open and writes live.json to the repository's `live` branch.
  // Its prices are used only while they are newer than the last end-of-day build (S.R.asof).
  function liveURL() {
    const h = location.hostname, seg = location.pathname.split("/").filter(Boolean)[0];
    const repo = h.endsWith(".github.io") && seg ? h.split(".")[0] + "/" + seg : "Hitesh-bonam/master-charts-setup";
    return `https://raw.githubusercontent.com/${repo}/live/live.json?t=${Math.floor(Date.now() / 120000)}`;
  }
  async function loadLive() {
    try {
      const ctl = new AbortController(); const tm = setTimeout(() => ctl.abort(), 5000);
      const r = await fetch(liveURL(), { cache: "no-cache", signal: ctl.signal });
      clearTimeout(tm);
      if (r.ok) S.live = await r.json();
    } catch (e) { /* one failed download: keep the prices already here */ }
    showMarketStatus();
  }
  const liveOn = () => !!(S.live && S.live.day && S.live.day > S.R.asof);
  const liveQ = (sym) => (liveOn() ? (S.live.q || {})[sym] || null : null);        // [o, h, l, last, vol, chg%]
  // the price a card shows: today's delayed live price when there is one (same as the stock page), else the last close
  const dShortY = (d) => dMed(d).replace(/ \d{4}$/, "");          // 22 Dec
  const pxNow = (r) => { const q = liveQ(r.s); return q ? { c: q[3], chg: q[5], tip: `Live, ${S.live.t.slice(11)} IST (delayed)` } : { c: r.c, chg: r.chg, old: liveOn() ? dShortY(S.R.asof) : "", tip: liveOn() ? `No live price for this stock today: close on ${S.R.asof}` : `Close on ${S.R.asof}` }; };
  const pxHTML = (r) => { const p = pxNow(r); return `<div class="px" title="${esc(p.tip)}"><b>${inr(p.c)}</b><div class="${cls(p.chg)}">${pct(p.chg, 2)}${p.old ? ` <span class="muted tiny">${esc(p.old)}</span>` : ""}</div></div>`; };
  const chartLiveKey =(sym) => (sym.startsWith("IDX_") ? "^" + sym.slice(4) : sym.endsWith("_NS") ? sym.slice(0, -3) + ".NS" : sym);
  function istNowParts() {
    const p = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", weekday: "short", hour: "2-digit", minute: "2-digit", hour12: false }).formatToParts(new Date());
    const g = (t) => (p.find((x) => x.type === t) || {}).value;
    return { wd: g("weekday"), m: +g("hour") * 60 + +g("minute"), day: new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date()) };
  }
  // today's holiday from the list, unless today has a live price after all (a date NSE moved, or Diwali's Muhurat session)
  const holidayToday = () => { const d = istNowParts().day; return S.live && S.live.day === d ? null : (S.R.holidays || {})[d] || null; };
  function marketIsOpen() {
    const { wd, m, day } = istNowParts();
    if (wd === "Sat" || wd === "Sun" || holidayToday()) return false;
    // a holiday missing from the list: the job looked today, well after the opening bell, and nothing had traded
    if (S.live && S.live.open === false && S.live.day !== day && String(S.live.t).slice(0, 10) === day && S.live.t.slice(11) >= "09:30") return false;
    return m >= 9 * 60 + 15 && m <= 15 * 60 + 30;
  }
  function showMarketStatus() {
    const el = $("#asof"); if (!el) return;
    const open = marketIsOpen();
    let t = asofHTML();
    const st = `<span class="mk-dot ${open ? "on" : ""}"></span><b>Market ${open ? "open" : "closed"}</b>${!open && holidayToday() ? ` today for ${esc(holidayToday())}` : ""}`;
    if (liveOn()) t = `${st} · prices at <b>${esc(t12(S.live.t.slice(11)))} IST</b> on ${esc(dFull(S.live.day))} <span class="muted">(delayed up to ~20 min; ${open ? "prices and today's candle update every 15 min" : "the end-of-day build replaces them after the close"})</span> · bases and screens use the ${esc(dMin(S.R.asof))} close`;
    else t = `${st} · ${t}`;
    el.innerHTML = t;
  }

  const nextWeekday = (day) => { const x = new Date(day + "T00:00:00Z"); do x.setUTCDate(x.getUTCDate() + 1); while (x.getUTCDay() % 6 === 0); return x.toISOString().slice(0, 10); };
  // one download per chart, however many places ask for it at the same moment
  const chartBusy = {};
  function chartOf(sym) {
    if (S.charts[sym]) return Promise.resolve(S.charts[sym]);
    return chartBusy[sym] || (chartBusy[sym] = loadChart(sym).finally(() => { delete chartBusy[sym]; }));
  }
  // The charts of cards: only a few downloads at a time, and none for a card on a page already left. Without this, Home's own
  // data waited behind dozens of charts of the page before it, and on a slow connection each waiting chart asked again and again.
  // (HTTP/1.1 gives a site six connections, so two stay free; HTTP/2 shares one, so more can run together.)
  const cardQ = [];
  let cardsOn = 0;
  const cardSlots = () => { const n = performance.getEntriesByType("navigation")[0]; return n && /^h[23]/.test(n.nextHopProtocol) ? 12 : 4; };
  function cardChart(sym, el) {
    if (S.charts[sym]) return Promise.resolve(S.charts[sym]);
    return new Promise((ok, no) => { cardQ.push({ sym, el, ok, no }); nextCard(); });
  }
  function nextCard() {
    while (cardQ.length && cardsOn < cardSlots()) {
      const j = cardQ.shift();
      if (!j.el.isConnected) continue;
      cardsOn++;
      chartOf(j.sym).then(j.ok, j.no).finally(() => { cardsOn--; nextCard(); });
    }
  }
  async function loadChart(sym) {
    const isIdx = sym.startsWith("IDX_") || sym.endsWith("_NS");
    const d = await getJSON(`data/charts/${encodeURIComponent(sym)}.json`);
    if (!d.dates) {
      // the site was updated while this page was open: the file has a newer day than our calendar, so load the new build first
      if (d.g0 - S.R.cal0 + d.c.length > S.R.cal.length) await checkNewBuild(true);
      d.dates = d.c.map((_, i) => S.R.cal[d.g0 - S.R.cal0 + i]);
      for (let i = 1; i < d.dates.length; i++) if (!d.dates[i] && d.dates[i - 1]) d.dates[i] = nextWeekday(d.dates[i - 1]);   // new build not reachable yet
    }
    d.isIdx = isIdx;
    liveBar(sym, d);
    S.charts[sym] = d;
    return d;
  }
  // today's candle, from the delayed prices: added after the last end-of-day bar, or replaced when newer prices arrive
  function liveBar(sym, d) {
    const bars = [d.dates, d.o, d.h, d.l, d.c, d.v];
    if (d.live) { bars.forEach((a) => a.pop()); delete d.live; }
    Object.keys(d).forEach((k) => { if (k[0] === "_") delete d[k]; });      // weekly and monthly candles and the averages are worked out again
    const lq = liveQ(chartLiveKey(sym));
    if (!lq || d.dates[d.dates.length - 1] >= S.live.day) return;
    [S.live.day, ...lq.slice(0, 5)].forEach((x, i) => bars[i].push(x));
    d.live = S.live.t;
  }
  // new prices: every 3 minutes while the market is open (until the day's last prices are in), else every 10,
  // and when the tab comes back. The charts already here get the new candle without being downloaded again.
  let liveAt = 0, liveBusy = false;
  async function newPrices(minGap) {
    if (liveBusy || Date.now() - liveAt < minGap) return;
    liveBusy = true;
    try {
      const before = S.live && S.live.t;
      await loadLive();
      if (!S.live || S.live.t === before) return;
      for (const [s, d] of Object.entries(S.charts)) liveBar(s, d);
      checkPriceAlerts();
      refresh();
    } finally { liveAt = Date.now(); liveBusy = false; }
  }

  // ------------------------------------------------------------------ screens
  function allScreens() {
    const out = {};
    for (const [k, v] of Object.entries(S.R.screens)) out[k] = { ...v, preset: true };
    for (const [k, v] of Object.entries(store.get("screens", {}))) out[k] = { ...v, slug: "c-" + slugify(k), preset: false };
    return out;
  }
  // a screen made of other screens: {combine: [names], mode: "any" | "all"}; a part that no longer exists is left out
  const partsOf = (sc) => (sc.combine || []).map((k) => [k, S.R.screens[k] || store.get("screens", {})[k]]).filter(([, v]) => v && !v.combine);
  const slugify = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  function screenBySlug(slug) {
    const all = allScreens();
    for (const [k, v] of Object.entries(all)) if (v.slug === slug) return [k, v];
    const first = Object.keys(all)[0];
    return [first, all[first]];
  }

  const MA_DAYS = { vs50: 50, vs150: 150, vs200: 200 };   // a rule on a moving average needs that many days of trading
  const shortMA = (mm, sc) => (S.R.ma_full_days ? Object.keys(MA_DAYS).find((k) => sc.rules && sc.rules[k] && (mm.listedSess || 0) < MA_DAYS[k]) : null);
  const SHOWN_DP = { coil: 2, dry: 2, ud: 2, baseDepth: 2, rs: 0, baseWk: 1, fromHigh: 2, aboveLow: 2, vs50: 2, vs200: 2, vs150: 2, ext: 1 };
  function passes(mm, sc) {
    const floors = store.get("floors", null);
    if (floors) {
      if ((mm.price ?? 0) < floors.price) return false;
      if ((mm.turn ?? 0) < floors.turn) return false;
      if (mm.mcap !== null && mm.mcap !== undefined && mm.mcap < floors.mcap) return false;
    } else if (!mm.liquid) return false;
    if (!sc.ignore_history_floor && (mm.listedSess || 0) < S.R.universe.min_history_days) return false;
    if (shortMA(mm, sc)) return false;
    const roundShown = S.R.round_shown !== false;   // compare rules on the values as shown, like the daily build (scanner/bases.py)
    for (const [k, [lo, hi]] of Object.entries(sc.rules || {})) {
      let x = mm[k];
      if (x === null || x === undefined || Number.isNaN(x)) return false;
      if (roundShown && SHOWN_DP[k] !== undefined) { const f = Math.pow(10, SHOWN_DP[k]); x = Math.round((x + 1e-12) * f) / f; }
      if (lo !== null && lo !== undefined && x < lo - 1e-9) return false;
      if (hi !== null && hi !== undefined && x > hi + 1e-9) return false;
    }
    return true;
  }

  function failReasons(mm, sc) {
    const out = [];
    const floors = store.get("floors", null);
    if (floors) {
      if ((mm.price ?? 0) < floors.price) out.push(`price is under your ₹${floors.price} floor`);
      if ((mm.turn ?? 0) < floors.turn) out.push(`turnover is under your ₹${floors.turn} cr floor`);
      if (mm.mcap !== null && mm.mcap !== undefined && mm.mcap < floors.mcap) out.push(`market cap is under your ₹${floors.mcap} cr floor`);
    } else if (!mm.liquid) out.push("below the liquidity floor (price, turnover or market cap)");
    if (!sc.ignore_history_floor && (mm.listedSess || 0) < S.R.universe.min_history_days) out.push(`listed under ${S.R.universe.min_history_days} sessions`);
    else if (shortMA(mm, sc)) out.push(`listed under ${MA_DAYS[shortMA(mm, sc)]} sessions, so it has no ${MA_DAYS[shortMA(mm, sc)]}-day average yet`);
    const v = (k, x) => (["rs", "rsMom", "level", "tcount", "tdecr", "tt", "squats", "shakeouts"].includes(k) ? String(Math.round(x)) : n2(x, 2).replace(/\.?0+$/, "")) + (F[k] && F[k][1] === "%" ? "%" : F[k] && F[k][1] === "wk" ? " wk" : "");
    for (const [k, [lo, hi]] of Object.entries(sc.rules || {})) {
      const x = mm[k];
      const has = (y) => y !== null && y !== undefined;
      const need = has(lo) && has(hi) ? `needs ${v(k, lo)} to ${v(k, hi)}` : has(lo) ? `needs ${v(k, lo)} or more` : `needs ${v(k, hi)} or less`;
      if (x === null || x === undefined || Number.isNaN(x)) { out.push(k === "rs" ? "no RS rating yet (needs about a year of trading)" : `${labOf(k)} not available yet`); continue; }
      if (!((has(lo) && x < lo - 1e-9) || (has(hi) && x > hi + 1e-9))) continue;
      if (k === "tt") out.push("does not pass the Minervini trend template");
      else if (k === "tdecr") out.push("its pullbacks do not each get shallower");
      else if (k === "listedWk") out.push(x > (hi ?? Infinity) ? `listed ${Math.round(x)} weeks ago; this screen is for stocks listed under ${v(k, hi).replace(" wk", "")} weeks` : `listed only ${Math.round(x)} weeks ago; needs ${v(k, lo)}`);
      else if (k === "level" && lo === 1 && hi === 1) out.push(`the base is not at the all-time high (it is a level-${Math.round(x)} inner base)`);
      else out.push(`${labOf(k)} is ${v(k, x)}, ${need}`);
    }
    return out;
  }
  /** why a stock is not on a screen: the open base that misses by the fewest rules */
  function whyNot(r, sc) {
    if (sc.combine) {
      const rule = playedRule(), on = [], off = [];
      for (const [k, v] of partsOf(sc)) { const st = stageOf(r, v, rule); if (st.length) on.push(`${k} (${st.map((x) => STAGE_NAME[x.stage]).join(", ")})`); else off.push(`${k}: ${whyNot(r, v)[0] || "not on this screen"}`); }
      return off.length ? off : [`on ${on.join(" and ")}, but not at the same stage`];
    }
    // rules about the stock itself (listing age, RS, moving averages, liquidity) come first: they fail whatever its bases
    const smRules = Object.fromEntries(Object.entries(sc.rules || {}).filter(([k]) => S.R.fields.sm.includes(k)));
    const stockWhy = failReasons({ ...r.SM }, { ...sc, rules: smRules });
    if (!r.f.length) return [...stockWhy, ...(stockWhy.length ? [] : ["no open base right now (it is at a new high, or its base is under 2 weeks old)"])];
    if (stockWhy.length) return stockWhy;
    let best = null;
    for (const f of r.f) { const w = failReasons({ ...r.SM, ...f.M }, sc); if (!best || w.length < best.w.length) best = { f, w }; }
    return best.w.length ? best.w.map((x) => `${best.f.label}: ${x}`) : [];
  }

  function playedRule() { return store.get("played", S.R.stages.played_out); }
  function playedOff(e, rule) {
    const offs = [];
    const P = e.PO;
    if (rule.below_pivot_pct !== null && rule.below_pivot_pct !== undefined && P["d" + rule.below_pivot_pct]) offs.push(P["d" + rule.below_pivot_pct]);
    if (rule.below_ma !== null && rule.below_ma !== undefined && P["m" + rule.below_ma]) offs.push(P["m" + rule.below_ma]);
    if (rule.gain_pct !== null && rule.gain_pct !== undefined && P["g" + rule.gain_pct]) offs.push(P["g" + rule.gain_pct]);
    if (rule.atr_trail_mult !== null && rule.atr_trail_mult !== undefined && P["a" + (+rule.atr_trail_mult).toFixed(1)]) offs.push(P["a" + (+rule.atr_trail_mult).toFixed(1)]);
    if (!offs.length) return null;
    offs.sort((a, b) => a[0] - b[0]);
    return offs[0];
  }
  function playedWhy(e, rule, off) {
    const P = e.PO;
    if (rule.below_pivot_pct && P["d" + rule.below_pivot_pct] && P["d" + rule.below_pivot_pct][0] === off[0]) return `closed ${rule.below_pivot_pct}% under its pivot`;
    if (rule.below_ma && P["m" + rule.below_ma] && P["m" + rule.below_ma][0] === off[0]) return `closed below its ${rule.below_ma}-day line`;
    if (rule.gain_pct && P["g" + rule.gain_pct] && P["g" + rule.gain_pct][0] === off[0]) return `reached +${rule.gain_pct}% (profit target)`;
    return "hit its ATR trailing stop";
  }

  /** stage of one stock for one screen -> {stage, base|ep, M} or null */
  function stageOf(r, sc, rule) {
    if (sc.combine) {
      const parts = partsOf(sc), by = {};
      for (const [k, v] of parts) for (const x of stageOf(r, v, rule)) (by[x.stage] = by[x.stage] || []).push({ ...x, from: k });
      // "all": on every one of the screens at the same stage
      return STAGES.filter((s) => by[s] && (sc.mode !== "all" || by[s].length === parts.length)).map((s) => ({ ...by[s][0], from: by[s].map((x) => x.from) }));
    }
    const st = S.R.stages;
    let best = null;
    const fits = [];
    for (const f of r.f) {
      if (!passes({ ...r.SM, ...f.M }, sc)) continue;
      fits.push(f);
      if (!best || f.M.level < best.M.level) best = f;
    }
    const out = [];
    if (best) out.push({ stage: "forming", base: best, M: best.M, fits });
    const byDay = {};
    for (const e of r.e) {
      if (!passes({ ...e.SMb, ...e.M }, sc)) continue;
      if (!byDay[e.bo] || e.pivot < byDay[e.bo].pivot) byDay[e.bo] = e;
    }
    const days = Object.keys(byDay).sort();
    if (days.length && (st.played_any_episode || st.live_any_episode)) {
      // every qualifying breakout is judged on its own (as BananaPatterns lists them): an older one that
      // played out stays under Played out while a newer one is fresh or climbing
      const seen = {};
      days.slice().reverse().forEach((d, i) => {
        const e = byDay[d];
        const off = playedOff(e, rule);
        if (off && off[0] <= e.since) {
          if (!seen.played && e.since - off[0] <= st.played_lookback_sessions && (i === 0 || st.played_any_episode)) { seen.played = 1; out.push({ stage: "played", ep: e, M: e.M, off, why: playedWhy(e, rule, off) }); }
        } else if (i === 0 || st.live_any_episode) {
          const k = e.since < st.fresh_sessions ? "fresh" : "climbing";
          if (!seen[k]) { seen[k] = 1; out.push({ stage: k, ep: e, M: e.M }); }
        }
      });
      return out;
    }
    if (days.length) {
      const e = byDay[days[days.length - 1]];
      const off = playedOff(e, rule);
      if (off && off[0] <= e.since) {
        if (e.since - off[0] <= st.played_lookback_sessions) out.push({ stage: "played", ep: e, M: e.M, off, why: playedWhy(e, rule, off) });
      } else if (e.since < st.fresh_sessions) out.push({ stage: "fresh", ep: e, M: e.M });
      else out.push({ stage: "climbing", ep: e, M: e.M });
    }
    return out;
  }

  function earlierBest(r, abbr, rule, before) {
    let best = null;
    for (const e of r.e) {
      if (abbr && !(e.types || []).includes(abbr)) continue;
      if (before && e.bo >= before) continue;
      const off = playedOff(e, rule);
      let gain;
      if (off && off[0] <= e.since) gain = (off[1] / e.pivot - 1) * 100; else gain = e.ext;
      if (gain === null || gain === undefined) continue;
      if (!best || gain > best.gain) best = { num: e.num, gain, bo: e.bo, live: !(off && off[0] <= e.since) };
    }
    return best;
  }

  function computeScreen(sc) {
    const rule = playedRule();
    const res = { forming: [], fresh: [], climbing: [], played: [] };
    for (const r of S.rows) for (const x of stageOf(r, sc, rule)) res[x.stage].push({ r, ...x });
    return res;
  }

  // tags
  function tagsOf(r, x) {
    const t = [];
    const sq = x.base ? (x.base.sq || []) : [];
    const lastSq = sq.length ? sq[sq.length - 1] : null;
    if (lastSq && sessionsSince(lastSq) <= (S.R.tags.squat_lookback_sessions || 20))
      t.push(["amber", "Squat", `Went above the pivot during the day on ${lastSq} but closed back under it (hollow amber ring on the chart).`]);
    if (r.fpd && sessionsSince(r.fpd) <= 10) t.push(["red", "Failed poke", `Closed above the pivot on ${r.fpd}, but not above the highest price of the base, and closed back under the pivot within 5 sessions. The base goes on, with that close as its new pivot (red dot).`]);
    if (x.base && (x.M.shakeouts || 0) > 0) t.push(["blue", "Shakeout", "Undercut the base's low, closed back above it and never closed under that day's low again (blue dot under the candle)."]);
    const q = quadrant(r.SM.rs, r.SM.rsMom);
    if (q === "pow") t.push(["green", "Powering up", "Strong and gaining: RS at or above 50 and rising over the last month."]);
    if (q === "turn") t.push(["blue", "Turning up", "Weak but improving: RS under 50 and rising over the last month."]);
    if (r.SM.tt) t.push(["green", "Trend template", tipOf("tt")]);
    if (x.base && x.M.level === 1) t.push(["green", "Blue sky", "The base started at the stock's all-time high — no overhead supply."]);
    if (x.M && (x.M.tcount || 0) >= 2 && x.M.tdecr) t.push(["", `${x.M.tcount}T tighter`, "Contractions get shallower one after another — the VCP signature."]);
    return t;
  }
  function quadrant(rs, mom) {
    if (rs === null || mom === null || rs === undefined || mom === undefined) return null;
    const split = 50;
    return rs >= split ? (mom >= 0 ? "pow" : "cool") : (mom >= 0 ? "turn" : "fall");
  }
  function sessionsSince(date) {
    const cal = S.R.cal;
    let i = cal.length - 1;
    while (i >= 0 && cal[i] > date) i--;
    return cal.length - 1 - i;
  }

  // ------------------------------------------------------------------ watchlist
  const wl = () => store.get("watchlist", []);
  const wlMeta = () => store.get("wl_meta", {});
  function toggleWatch(sym) {
    const w = wl();
    const meta = wlMeta();
    const i = w.indexOf(sym);
    if (i >= 0) { w.splice(i, 1); delete meta[sym]; }
    else {
      w.push(sym);
      const r = S.bySym[sym];
      meta[sym] = { d: S.R.asof, c: r ? r.c : null };   // the session it was added on, and its close that day
    }
    store.set("watchlist", w);
    store.set("wl_meta", meta);
    updateWlCount();
    $$(`.star[data-sym="${sym}"]`).forEach((b) => b.classList.toggle("on", w.includes(sym)));
  }
  function updateWlCount() { const n = wl().length; $("#wl-count").textContent = n ? n : ""; fitNav(); }
  // the top menu never gets cut off: if it doesn't fit beside the search box, it moves to its own row
  function fitNav() {
    const top = $(".top"), nav = $(".nav");
    if (!top || !nav || window.innerWidth <= 720) { if (top) top.classList.remove("nav-wrap"); return; }   // phones: swipeable menu row
    top.classList.remove("nav-wrap");
    if (nav.scrollWidth > nav.clientWidth + 1) top.classList.add("nav-wrap");
  }
  window.addEventListener("resize", () => requestAnimationFrame(fitNav));
  if ("ResizeObserver" in window) { let lastW = 0; new ResizeObserver(() => { const w = document.documentElement.clientWidth; if (w !== lastW) { lastW = w; requestAnimationFrame(fitNav); } }).observe(document.documentElement); }
  document.fonts && document.fonts.ready.then(fitNav);       // the menu's width changes once the web font has loaded
  const star = (sym) => `<button class="star ${wl().includes(sym) ? "on" : ""}" data-sym="${esc(sym)}" title="Watchlist">★</button>`;

  // ------------------------------------------------------------------ cards
  const daysTo = (d) => Math.round((Date.parse(d) - Date.parse(todayIST())) / 864e5);        // calendar days from today; negative = past
  const QTR = { "03": ["Q4", "Jan–Mar"], "06": ["Q1", "Apr–Jun"], "09": ["Q2", "Jul–Sep"], 12: ["Q3", "Oct–Dec"] };
  const qOf = (p) => QTR[p.slice(5)] || ["", p];
  /** last and next results day as of today: a "next" day that has passed since the last build counts as the last one */
  function resOf(sym) {
    const x = S.X.res[sym];
    if (!x) return {};
    if (x.n && daysTo(x.n) < 0) return { l: x.n, lp: x.np };
    return x;
  }
  const indQ = (ind) => { const g = ind && S.X.ind[ind]; return g ? quadrant(g[0], g[1]) : null; };
  const QUADS = { pow: ["Powering up", "strong and gaining"], turn: ["Turning up", "weak but improving"], cool: ["Cooling off", "strong but losing pace"], fall: ["Falling back", "weak and getting weaker"] };
  const indDot = (ind) => { const q = indQ(ind); return q ? `<i class="qd ${q}" data-tip="${esc(`${ind}: ${QUADS[q][0].toLowerCase()} (${QUADS[q][1]}). Industry RS ${Math.round(S.X.ind[ind][0])}, ${S.X.ind[ind][1] > 0 ? "+" : ""}${Math.round(S.X.ind[ind][1])} over the last month.`)}"></i>` : ""; };
  const tvSym = (r) => `${r.ser ? "NSE" : "BSE"}:${r.s.replace(/\.B$/, "").replace(/[&-]/g, "_")}`;          // TradingView writes M&M as M_M
  const tvLink = (r) => `https://www.tradingview.com/chart/?symbol=${encodeURIComponent(tvSym(r))}`;
  // Investing.com: one button that opens the stock's chart. Its candlestick chart needs its own page name (PANORAMA is PANM there),
  // which can't be worked out; where we don't know it, its second chart page opens, whose address is built from the exchange symbol
  // (a BSE-only stock: its BSE code) and the chart's settings, exactly as Investing's own "copy a shareable link" button writes it.
  function invLink(r) {
    const page = S.X.inv[r.s];
    if (page) return `https://in.investing.com/equities/${page.replace(/(\?|$)/, "-chart$1")}`;
    const ex = r.ser ? "NSEI" : "BSE", code = r.ser ? r.s : S.X.bse[r.s] || r.code;
    if (!code) return `https://in.investing.com/search/?q=${encodeURIComponent(S.X.isin[r.s] || r.n || r.s)}`;
    const end = Date.parse(todayIST()), t = `${ex}:${code}`, key = "asset_price_close_adj";
    const q = { chartType: "timeseries", fullTickers: [t], assets: [{ ticker: t, assetName: r.n || r.s }], metricKeys: [key],
      metricsList: [{ key, charts: true, currency: "trading", datatype: "number", default_period: "D", format: "$[$$]", name: "Price Close (Div & Split Adjusted)", periods: ["D"], presentment: "quote", screener: true, category: "valuation", export_restrictions: false }],
      scaleYAxis: false, showPointLabels: false, startDate: end - 365 * 864e5, endDate: end, dateRangeType: "365D", reportingPeriodType: "D",
      hasCrossSectionMetricsOnly: false, includePeers: [], peers: [], currencyCode: "INR" };
    return `https://in.investing.com/pro/${ex}:${encodeURIComponent(code)}/charts/q/${btoa(encodeURIComponent(JSON.stringify(q)))}`;
  }
  // Google Finance opens a stock's own page from its exchange symbol (Investing.com's page names are its own).
  // It has no NSE SME stocks: those open on Screener.in instead.
  const isSme = (r) => r.ser === "SM" || r.ser === "ST";
  const gfLink = (r) => `https://www.google.com/finance/quote/${r.ser || !S.X.bse[r.s] ? encodeURIComponent(r.s) + ":NSE" : S.X.bse[r.s] + ":BOM"}`;
  const slugOf = (t) => String(t).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  const bseLink = (r) => `https://www.bseindia.com/stock-share-price/${slugOf(r.n || r.s)}/${slugOf(r.s)}/${S.X.bse[r.s]}/`;
  const nseLink = (r) => `https://www.nseindia.com/get-quotes/equity?symbol=${encodeURIComponent(r.s)}`;
  const scrLink = (r) => `https://www.screener.in/company/${encodeURIComponent(r.ser ? r.s : S.X.bse[r.s] || r.s)}/`;      // a BSE-only company is listed there by its code
  /** small labels about the company: results, newest filing, F&O, surveillance */
  function factsHTML(r) {
    const out = [];
    const x = resOf(r.s);
    if (x.n) {
      const d = daysTo(x.n), [q, mon] = qOf(x.np);
      out.push(`<span class="pill ${d <= 7 ? "amber" : ""}" data-tip="${esc(`The board meets on ${dMed(x.n)} to approve the ${mon} results.`)}">${q} results ${d === 0 ? "today" : d === 1 ? "tomorrow" : "due " + esc(dMin(x.n))}</span>`);
    }
    if (x.l) { const [q, mon] = qOf(x.lp); out.push(`<span class="pill" data-tip="${esc(`${mon} results came out on ${dMed(x.l)}.`)}">${q} results · ${esc(dMin(x.l))}</span>`); }
    const a = (S.X.an[r.s] || [])[0];
    if (a && daysTo(a[0]) >= -14) {
      const cat = S.X.cats[a[1]];
      const inner = `${esc(cat)} · ${esc(dMin(a[0]))}`, tip = esc(`Newest filing that matters: ${a[2]}. Click to open it.`);
      out.push(/^https:\/\//.test(a[3]) ? `<a class="pill ${cat === "Red flags & legal" ? "red" : "blue"}" href="${esc(a[3])}" target="_blank" rel="noopener" data-tip="${tip}">${inner} ↗</a>` : `<span class="pill blue" data-tip="${tip}">${inner}</span>`);
    }
    if (S.fo.has(r.s)) out.push(`<span class="pill" data-tip="Has futures and options on NSE.">F&amp;O</span>`);
    const sv = S.X.sv[r.s];
    if (sv) out.push(`<span class="pill red" data-tip="${esc("Under exchange surveillance: " + sv.join(", ") + ". The exchange adds limits such as higher margins or trade-to-trade to such stocks.")}">${esc(sv[0])}${sv.length > 1 ? " +" + (sv.length - 1) : ""}</span>`);
    return out.join("");
  }

  // the numbers under each card's chart; each user can choose which ones to see, or hide them all
  const MEAS = [["bo", "Breakout day"], ["pivot"], ["ext", "Now vs pivot"], ["peak", "Peak since breakout"], ["vx", "Breakout volume"], ["baseWk"], ["baseDepth"], ["coil"], ["dry"], ["ud"], ["tcount"],
    ["rs"], ["vs50"], ["vs200"], ["fromHigh"], ["mcap"], ["turn"], ["rv", "Relative volume"], ["band", "Price band"]];
  const measures = () => { const m = store.get("measures", null) || {}; return { on: m.on !== false, off: Array.isArray(m.off) ? m.off : [] }; };
  function metricsHTML(r, x) {
    const pref = measures();
    if (!pref.on) return "";
    const M = x.M, SM = r.SM;
    const cells = [];
    const put = (k, html) => { if (!pref.off.includes(k)) cells.push(html); };
    const c = (k, v, extra) => put(k, `<div><span>${labOf(k)}${info(k, extra)}</span><b>${v}</b></div>`);
    if (x.stage === "forming") {
      c("pivot", inr(M.pivot)); c("ext", `<span class="${cls(M.ext)}">${pct(M.ext)}</span>`);
      c("baseWk", n2(M.baseWk, 1) + "w"); c("baseDepth", pct(M.baseDepth, 1, false));
      c("coil", n2(M.coil)); c("dry", n2(M.dry)); c("ud", n2(M.ud));
      c("tcount", M.tcount ?? "—", tipOf("tcount") + (M.cons && x.base.cons ? " Depths: " + x.base.cons.map((d) => d + "%").join(" → ") : ""));
    } else {
      const e = x.ep;
      put("bo", `<div><span>Breakout${info("", "The day it closed above the pivot, from a base that passed the screen the day before. If it soon closes back under, it counts as a failed poke and leaves this list.")}</span><b>${esc(dMin(e.bo))}</b></div>`);
      c("pivot", inr(e.pivot));
      put("ext", `<div><span>From pivot${info("", "Today's close vs the pivot it broke out of.")}</span><b class="${cls(e.ext)}">${pct(e.ext)}</b></div>`);
      put("peak", `<div><span>Peak${info("", "Highest high since the breakout, vs the pivot.")}</span><b>${pct(e.peak, 0)}</b></div>`);
      put("vx", `<div><span>BO volume${info("", "Breakout-day volume ÷ the 20-day median volume.")}</span><b>${e.vx ? n2(e.vx, 1) + "×" : "—"}</b></div>`);
      c("baseWk", n2(M.baseWk, 1) + "w"); c("baseDepth", pct(M.baseDepth, 1, false)); c("coil", n2(M.coil));
    }
    c("rs", `${SM.rs ?? "NA"} <small class="${cls(SM.rsMom)}">${SM.rsMom > 0 ? "+" : ""}${SM.rsMom ?? ""}</small>`);
    c("vs50", `<span class="${cls(SM.vs50)}">${pct(SM.vs50)}</span>`);
    c("vs200", `<span class="${cls(SM.vs200)}">${pct(SM.vs200)}</span>`);
    c("fromHigh", pct(-SM.fromHigh, 1));
    c("mcap", crore(SM.mcap)); c("turn", SM.turn !== null ? "₹" + n2(SM.turn, SM.turn < 10 ? 2 : 0) + " cr" : "—");
    put("rv", `<div><span>Rel vol${info("", "Today's volume ÷ the 20-day median volume.")}</span><b>${r.rv ? n2(r.rv, 1) + "×" : "—"}</b></div>`);
    put("band", `<div><span>Price band${info("", "NSE circuit band. T2T = trade-to-trade (BE series): no intraday squaring off.")}</span><b>${r.band ? esc(r.band) + (/^\d/.test(r.band) ? "%" : "") : "—"}${r.ser === "BE" ? " · T2T" : ""}</b></div>`);
    return cells.length ? `<div class="metrics">${cells.join("")}</div>` : "";
  }

  function cardHTML(x, scName, sc) {
    const r = x.r;
    const lab = x.stage === "forming" ? x.base.label : x.ep.label;
    const eb = earlierBest(r, sc.abbr, playedRule(), x.stage === "forming" ? null : x.ep.bo);
    const tags = tagsOf(r, x).map(([c, t, tip]) => `<span class="pill ${c}" data-tip="${esc(tip)}">${esc(t)}</span>`).join("");
    const more = (x.fits || []).length > 1 ? `<span class="pill green" data-tip="${esc("More than one open base passes this screen: " + x.fits.map((f) => `${f.label} under ${inr(f.M.pivot)}`).join("; ") + ". The card shows the outermost one.")}">${x.fits.length} bases match</span>` : "";
    const from = x.from && x.from.length ? `<span class="pill" data-tip="The screens this stock is on at this stage">${esc(x.from.join(" + "))}</span>` : "";
    const playedNote = x.stage === "played" ? `<span class="pill" data-tip="${esc(STAGE_TIP.played)}">Played out: ${esc(x.why)}</span>` : "";
    return `<div class="card scard" data-sym="${esc(r.s)}" data-stage="${x.stage}">
      <div class="hd">
        <div>
          <div class="row" style="gap:6px">${star(r.s)}<a class="sym" href="#/stock/${encodeURIComponent(r.s)}">${esc(r.s)}</a>
            <span class="pill" data-tip="${esc(STAGE_TIP[x.stage])}" style="background:var(--${x.stage});color:var(--on-fill)">${STAGE_NAME[x.stage]}</span>
            <span class="pill green" data-tip="Pattern types this base matches · base number: the stock's breakouts of the last 12 months, counted in order · base length">${esc(lab)}</span></div>
          <div class="nm" title="${esc(r.n)}${r.ind ? " · " + esc(r.ind) : ""}">${indDot(r.ind)}${esc(r.n)}${r.ind ? " · " + esc(r.ind) : ""}</div>
        </div>
        ${pxHTML(r)}
      </div>
      <canvas data-chart="${esc(r.s)}"></canvas>
      <div class="tags">${from}${playedNote}${more}${tags}${factsHTML(r)}</div>
      ${metricsHTML(r, x)}
      <div class="ft">
        <span>${eb && eb.num ? `Earlier bases · <b class="${cls(eb.gain)}" data-tip="Best earlier ${esc(sc.abbr || "")} breakout: pivot → played-out close (or today's close if still live)">B${eb.num} ${eb.gain > 0 ? "+" : ""}${Math.round(eb.gain)}%</b>` : ""}</span>
        <span><a href="#/stock/${encodeURIComponent(r.s)}">Details</a> · <a href="${tvLink(r)}" target="_blank" rel="noopener">TradingView ↗</a> · ${isSme(r) ? `<a href="${scrLink(r)}" target="_blank" rel="noopener">Screener.in ↗</a>` : `<a href="${gfLink(r)}" target="_blank" rel="noopener">Google Finance ↗</a>`}</span>
      </div>
    </div>`;
  }

  // lazy chart rendering
  let io = null;
  function observeCharts(root, pivotOf) {
    if (io) io.disconnect();
    io = new IntersectionObserver((ents) => {
      for (const en of ents) {
        if (!en.isIntersecting) continue;
        const cv = en.target;
        io.unobserve(cv);
        const sym = cv.dataset.chart;
        // a chart file can fail to load for a moment (slow network, site mid-update): retry once, then offer a retry link
        const load = (tries) => cardChart(sym, cv).then((d) => {
          const opts = { bars: S.chartBars || 190, compact: true, pivot: pivotOf(sym), lines: store.get("lines", ["sma50", "sma200"]), showCons: false };
          BChart.draw(cv, d, opts);
          cv._d = d; cv._o = opts;
        }).catch((e) => {
          if (tries > 0) { setTimeout(() => load(tries - 1), 1500); return; }
          console.warn("chart", sym, e);
          if (!cv.isConnected) return;
          const msg = Object.assign(document.createElement("a"), { href: "javascript:void 0", className: "muted tiny chart-retry", textContent: "Chart didn't load — tap to retry" });
          msg.onclick = () => { msg.replaceWith(cv); load(1); };
          cv.replaceWith(msg);
        });
        load(1);
      }
    }, { rootMargin: "300px" });
    $$("canvas[data-chart]", root).forEach((c) => io.observe(c));
  }

  // ------------------------------------------------------------------ SCREENS PAGE
  const SORTS = {
    pivot: ["Nearest the pivot", (x) => Math.abs(x.stage === "forming" ? x.M.ext : x.ep.ext)],
    rs: ["RS rating", (x) => -(x.r.SM.rs || 0)],
    coil: ["Tightest (tightening)", (x) => x.M.coil ?? 9],
    dry: ["Driest volume", (x) => x.M.dry ?? 9],
    recent: ["Newest breakout / base", (x) => (x.ep ? x.ep.since : x.M.baseWk * 5)],
    longest: ["Longest base", (x) => -(x.M.baseWk || 0)],
    shallow: ["Shallowest base", (x) => x.M.baseDepth ?? 99],
    mcap: ["Market cap", (x) => -(x.r.SM.mcap || 0)],
    relvol: ["Volume today", (x) => -(x.r.rv || 0)],
    rsmom: ["RS gaining fastest", (x) => -(x.r.SM.rsMom || -99)],
  };

  // every filter of the Screens page: [what the chip says, does this stock pass]
  const NEWS_DAYS = 14;
  const RES_F = { due7: ["Results due in 7 days", (x) => !!x.n && daysTo(x.n) <= 7], due30: ["Results due in 30 days", (x) => !!x.n && daysTo(x.n) <= 30],
    no7: ["No results due in 7 days", (x) => !(x.n && daysTo(x.n) <= 7)], out7: ["Results out in the last 7 days", (x) => !!x.l && daysTo(x.l) >= -7],
    out30: ["Results out in the last 30 days", (x) => !!x.l && daysTo(x.l) >= -30], out60: ["Results out in the last 60 days", (x) => !!x.l && daysTo(x.l) >= -60] };
  const NEWS_F = () => ({ any3: ["Any in the last 3 days", (a) => a.some((y) => daysTo(y[0]) >= -3)], any7: ["Any in the last 7 days", (a) => a.some((y) => daysTo(y[0]) >= -7)],
    ...Object.fromEntries(S.X.cats.map((c, i) => ["c:" + c, [c, (a) => a.some((y) => y[1] === i && daysTo(y[0]) >= -NEWS_DAYS)]])) });
  const SV_F = { none: ["Not under surveillance", (v) => !v.length], any: ["Under any surveillance", (v) => v.length > 0], ASM: ["ASM", (v) => v.some((y) => y.startsWith("ASM"))],
    GSM: ["GSM", (v) => v.some((y) => y.startsWith("GSM"))], ESM: ["ESM", (v) => v.some((y) => y.startsWith("ESM"))], other: ["Insolvency or high pledge", (v) => v.some((y) => y === "Insolvency" || y === "High pledge")] };
  const FILTERS = {
    sec: [(v) => v, (r, v) => r.sec === v], ind: [(v) => v, (r, v) => r.ind === v], ix: [(v) => v, (r, v) => (r.ix || []).includes(v)],
    rs: [(v) => `RS ${v} or more`, (r, v) => (r.SM.rs || 0) >= +v],
    band: [(v) => (v === "No Band" ? "No price band" : `${v}% price band`), (r, v) => String(r.band || "") === v],
    wl: [() => "In my watchlist", (r) => wl().includes(r.s)],
    quad: [(v) => (QUADS[v] || [v])[0], (r, v) => quadrant(r.SM.rs, r.SM.rsMom) === v],
    res: [(v) => (RES_F[v] || [v])[0], (r, v) => !RES_F[v] || RES_F[v][1](resOf(r.s))],
    news: [(v) => `Filing: ${(NEWS_F()[v] || [v])[0]}`, (r, v) => { const f = NEWS_F()[v]; return !f || f[1](S.X.an[r.s] || []); }],
    fo: [(v) => (v === "yes" ? "F&O stocks" : "Not in F&O"), (r, v) => S.fo.has(r.s) === (v === "yes")],
    sv: [(v) => (SV_F[v] || [v])[0], (r, v) => !SV_F[v] || SV_F[v][1](S.X.sv[r.s] || [])],
  };
  const MORE_F = ["rs", "quad", "res", "news", "fo", "sv", "band"];
  const activeF = (flt) => Object.keys(FILTERS).filter((k) => flt[k]);
  const passF = (r, flt) => activeF(flt).every((k) => FILTERS[k][1](r, flt[k]));

  // a small drop-down panel: <details class="menu">; one open at a time, closes on a click elsewhere or Escape
  const closeMenus = (but) => $$("details.menu[open]").forEach((d) => { if (d !== but) d.open = false; });
  document.addEventListener("click", (e) => closeMenus(e.target.closest && e.target.closest("details.menu")));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeMenus(); });
  document.addEventListener("toggle", (e) => {          // keep the panel inside the window
    const d = e.target;
    if (!d.matches || !d.matches("details.menu") || !d.open) return;
    const box = $(".menu-box", d); box.style.left = "0px";
    const over = box.getBoundingClientRect().right - (document.documentElement.clientWidth - 8);
    if (over > 0) box.style.left = -Math.min(over, d.getBoundingClientRect().left - 8) + "px";
  }, true);

  // ---- the list as a file, or on the clipboard
  function listRows(items) {
    const d = (v, n = 2) => (v === null || v === undefined || Number.isNaN(v) ? "" : +(+v).toFixed(n));
    return items.map((x) => {
      const r = x.r, e = x.ep || {}, M = x.M, z = resOf(r.s);
      return { Symbol: r.s, Name: r.n, Exchange: r.ser ? "NSE" : "BSE", Stage: STAGE_NAME[x.stage], Base: x.stage === "forming" ? x.base.label : x.ep.label, Close: d(r.c), "1-day %": d(r.chg),
        Pivot: d(x.stage === "forming" ? M.pivot : e.pivot), "Vs pivot %": d(x.stage === "forming" ? M.ext : e.ext), "Broke out on": e.bo || "", "Base weeks": d(M.baseWk, 1), "Depth %": d(M.baseDepth, 1),
        Tightening: d(M.coil), "Volume dry-up": d(M.dry), "Up/down volume": d(M.ud), RS: d(r.SM.rs, 0), "RS change 1m": d(r.SM.rsMom, 0), "From 52w high %": d(-r.SM.fromHigh, 1),
        "Market cap cr": d(r.SM.mcap, 0), "Turnover cr": d(r.SM.turn), "Relative volume": d(r.rv), Sector: r.sec || "", Industry: r.ind || "", "Last results": z.l || "", "Next results": z.n || "",
        "F&O": S.fo.has(r.s) ? "Yes" : "No", Surveillance: (S.X.sv[r.s] || []).join("; ") };
    });
  }
  function toCSV(rows) {
    if (!rows.length) return "";
    const cell = (v) => { let t = String(v ?? ""); if (typeof v === "string" && /^[=+@\-\t]/.test(t)) t = "'" + t; return /[",\n]/.test(t) ? `"${t.replace(/"/g, '""')}"` : t; };
    const cols = Object.keys(rows[0]);
    return [cols.map(cell).join(","), ...rows.map((r) => cols.map((k) => cell(r[k])).join(","))].join("\r\n");
  }
  function saveFile(name, text) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob(["\ufeff" + text], { type: "text/csv;charset=utf-8" }));      // the mark makes Excel read ₹ and names correctly
    a.download = name;
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  }
  async function copyText(t) {
    try { await navigator.clipboard.writeText(t); return true; } catch (e) { /* no permission: the older way */ }
    const x = Object.assign(document.createElement("textarea"), { value: t }); x.style.cssText = "position:fixed;opacity:0";
    document.body.append(x); x.select(); let ok = false; try { ok = document.execCommand("copy"); } catch (e) { /* */ } x.remove();
    return ok;
  }

  function screensPage(slug, q) {
    const [name, sc] = screenBySlug(slug);
    const all = allScreens();
    const res = computeScreen(sc);
    const stage = q.get("stage") || store.get("stage", "forming");
    const view = q.get("view") || store.get("view", "cards");
    const sort = store.get("sort", "pivot");
    const flt = store.get("filters", {});
    const sectors = Array.from(new Set(S.rows.map((r) => r.sec).filter(Boolean))).sort();
    const inds = Array.from(new Set(S.rows.filter((r) => !flt.sec || r.sec === flt.sec).map((r) => r.ind).filter(Boolean))).sort();

    const tabs = Object.entries(all).map(([k, v]) =>
      `<a class="tab ${k === name ? "on" : ""}" href="#/s/${v.slug}">${esc(k)}${v.preset ? "" : " ✎"}</a>`).join("") +
      `<a class="tab" href="#/s/${sc.slug}?edit=new" title="Build your own screen, combine screens, or add a ready-made one">+ New screen</a>` + LIST_TABS();
    const lastFresh = res.fresh.filter((x) => x.ep.since === 0).length;
    const opt = (o, v) => Object.entries(o).map(([k, t]) => `<option value="${esc(k)}" ${k === String(v || "") ? "selected" : ""}>${esc(Array.isArray(t) ? t[0] : t)}</option>`).join("");
    const pref = measures();
    if (!S.scrQ || S.scrQ.slug !== sc.slug) S.scrQ = { slug: sc.slug, q: "" };       // the search box: kept while on this screen
    const rule = playedRule();
    const ruleText = [rule.below_pivot_pct ? `${rule.below_pivot_pct}% under pivot` : null, rule.below_ma ? `under ${rule.below_ma}-day` : null,
      rule.gain_pct ? `+${rule.gain_pct}% target` : null, rule.atr_trail_mult ? `${rule.atr_trail_mult}× ATR trail` : null].filter(Boolean).join(" or ") || "never";

    app().innerHTML = `
      <div class="tabs">${tabs}</div>
      <div class="screen-head">
        <div><h1>${esc(name)}</h1><p class="blurb">${esc(sc.blurb || "")}</p></div>
        <div class="row">
          <button class="btn" id="edit-btn">Edit rules</button>
          ${sc.preset ? `<a class="btn" href="#/backtest?s=${sc.slug}">Backtest this screen</a>` : ""}
          <div class="seg" id="view-seg">${["cards", "list", "breakup"].map((v) => `<button data-v="${v}" class="${v === view ? "on" : ""}">${v[0].toUpperCase() + v.slice(1)}</button>`).join("")}</div>
        </div>
      </div>
      <div id="editor"></div>
      <div class="stages">${STAGES.map((s) => `<div class="card stage ${s} ${s === stage ? "on" : ""}" data-s="${s}" data-tip="${esc(STAGE_TIP[s])}">
          <div class="n">${res[s].length}${s === "fresh" && lastFresh ? `<small>${lastFresh} last session</small>` : ""}</div><div class="l">${STAGE_NAME[s]}</div></div>`).join("")}</div>
      <div class="layout">
        <div>
          <div class="toolbar tb-scr"><div class="tb-f">
            <input id="scr-q" type="search" placeholder="Find a stock in this screen…" value="${esc(S.scrQ.q)}" autocomplete="off" spellcheck="false">
            <label>Sort <select id="sort">${Object.entries(SORTS).map(([k, v]) => `<option value="${k}" ${k === sort ? "selected" : ""}>${v[0]}</option>`).join("")}</select></label>
            <label>Sector <select id="f-sec"><option value="">All</option>${sectors.map((s) => `<option ${s === flt.sec ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></label>
            <label>Industry <select id="f-ind"><option value="">All</option>${inds.map((s) => `<option ${s === flt.ind ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></label>
            <label>Index <select id="f-ix"><option value="">All</option>${(S.R.index_lists || []).map((s) => `<option ${s === flt.ix ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></label></div>
            <button class="btn small ${S.moreF ? "on" : ""}" id="more-f" aria-expanded="${!!S.moreF}">More filters${MORE_F.some((k) => flt[k]) ? ` <b class="cnt">${MORE_F.filter((k) => flt[k]).length}</b>` : ""} ▾</button>
            <label><input type="checkbox" id="f-wl" ${flt.wl ? "checked" : ""}> Watchlist</label>
            <label data-tip="When does a breakout count as played out? Applies to every screen.">Played out <button class="btn small" id="played-btn">${esc(ruleText)}</button></label>
            <label>Chart <select id="bars">${[[63, "3M"], [126, "6M"], [190, "9M"], [252, "1Y"], [500, "2Y"]].map(([b, t]) => `<option value="${b}" ${b === (S.chartBars || 190) ? "selected" : ""}>${t}</option>`).join("")}</select></label>
            <details class="menu" id="meas"><summary class="btn small">Measures ${pref.on ? "" : "off "}▾</summary><div class="menu-box">
              <label class="big"><input type="checkbox" id="meas-on" ${pref.on ? "checked" : ""}> Show measures under the charts</label>
              <div class="menu-grid">${MEAS.map(([k, t]) => `<label><input type="checkbox" data-m="${k}" ${pref.off.includes(k) ? "" : "checked"}> ${esc(t || labOf(k))}</label>`).join("")}</div>
              <p class="muted tiny">Applies to every stock card. Breakout measures show only after a breakout.</p></div></details>
            <details class="menu" id="dl"><summary class="btn small">Download ▾</summary><div class="menu-box narrow">
              <button data-d="csv">Download as CSV (Excel)</button><button data-d="sym">Copy the symbols</button><button data-d="tv">Copy for a TradingView watchlist</button>
              <p class="muted tiny" id="dl-msg">The stocks shown below, in this order.</p></div></details>
          </div>
          <div class="toolbar tb-scr f-more" id="f-more" ${S.moreF ? "" : "hidden"}>
            <label>Min RS <input id="f-rs" type="number" min="1" max="99" style="width:60px" value="${flt.rs || ""}"></label>
            <label data-tip="The stock's strength (RS) and whether it is rising or falling over the last month.">Strength <select id="f-quad"><option value="">Any</option>${opt(QUADS, flt.quad)}</select></label>
            <label data-tip="From the board-meeting notices and filings companies send to NSE. A next date shows once the company announces it; companies that file only at BSE have none.">Results <select id="f-res"><option value="">Any</option>${opt(RES_F, flt.res)}</select></label>
            <label data-tip="Companies' filings with NSE that matter, without routine paperwork. A category means the last ${NEWS_DAYS} days.">Filings <select id="f-news"><option value="">Any</option>${opt(NEWS_F(), flt.news)}</select></label>
            <label data-tip="Stocks with futures and options on NSE.">F&amp;O <select id="f-fo"><option value="">Any</option>${opt({ yes: "Only F&O", no: "Not in F&O" }, flt.fo)}</select></label>
            <label data-tip="NSE's daily surveillance file: GSM, ASM, ESM, insolvency and high promoter pledge.">Surveillance <select id="f-sv"><option value="">Any</option>${opt(SV_F, flt.sv)}</select></label>
            <label>Band <select id="f-band"><option value="">Any</option>${["2", "5", "10", "20", "No Band"].map((b) => `<option value="${b}" ${b === flt.band ? "selected" : ""}>${b === "No Band" ? "No band" : b + "%"}</option>`).join("")}</select></label>
          </div>
          <div class="chips" id="chips"></div>
          <div id="played-box"></div>
          <div id="list"></div>
        </div>
        <aside class="card feed" id="feed"></aside>
      </div>`;

    // feed
    const feed = (S.feed || {})[name];
    const fd = $("#feed");
    if (!sc.preset) fd.innerHTML = `<h3>What changed</h3><p class="muted">The daily feed follows the built-in screens. Your screen updates live from today's data.</p>`;
    else if (!feed || !feed.length) fd.innerHTML = `<h3>What changed</h3><p class="muted">No changes recorded yet — the feed fills in from the second daily run.</p>`;
    else {
      let html = `<h3>What changed</h3>`;
      let day = null;
      for (const ev of feed.slice(0, 200)) {
        if (ev.d !== day) { day = ev.d; html += `<div class="day">${esc(dFull(day))}</div>`; }
        html += `<div class="ev"><i class="k ${esc(ev.k)}"></i><a href="#/stock/${encodeURIComponent(ev.s)}">${esc(ev.s)}</a> ${esc(ev.t)}</div>`;
      }
      fd.innerHTML = html;
    }

    // filtering + sorting
    const key = (SORTS[sort] || SORTS.pivot)[1];
    const filtered = res[stage].filter((x) => passF(x.r, flt)).sort((a, b) => key(a) - key(b));
    let items = filtered;
    const pivotOf = (sym) => { const x = items.find((y) => y.r.s === sym); return x ? (x.stage === "forming" ? x.M.pivot : x.ep.pivot) : null; };
    const list = $("#list");
    const hit = (r, t) => r.s.includes(t) || String(r.n).toUpperCase().includes(t);
    const drawChips = (t) => {
      const on = activeF(flt);
      const n = items.length, all_ = res[stage].length;
      const other = t && !n ? STAGES.filter((s) => s !== stage).map((s) => [s, res[s].filter((x) => hit(x.r, t))]).filter(([, l]) => l.length) : [];
      $("#chips").innerHTML = (view === "breakup" ? "" : `<span class="muted tiny">${n === all_ ? `${n} ${n === 1 ? "stock" : "stocks"}` : `<b>${n}</b> of ${all_} shown`}</span>`) +
        on.map((k) => `<button class="chip" data-k="${k}" title="Remove this filter">${esc(FILTERS[k][0](flt[k]))} ×</button>`).join("") +
        (on.length > 1 ? `<button class="chip clear" data-k="*">Clear all</button>` : "") +
        other.map(([s, l]) => `<a class="chip" href="#/s/${sc.slug}?stage=${s}">${esc(l.slice(0, 3).map((x) => x.r.s).join(", "))}${l.length > 3 ? "…" : ""} ${l.length > 1 ? "are" : "is"} in ${STAGE_NAME[s]} →</a>`).join("");
      $$("#chips [data-k]").forEach((c) => (c.onclick = () => { if (c.dataset.k === "*") store.set("filters", {}); else { const f = store.get("filters", {}); delete f[c.dataset.k]; store.set("filters", f); } rerender(); }));
      $$("#chips a").forEach((c) => (c.onclick = () => { const s = new URLSearchParams(c.getAttribute("href").split("?")[1]).get("stage"); store.set("stage", s); }));
    };
    /** why a searched stock isn't in the list */
    const missing = (t) => {
      const cand = S.bySym[t] || S.rows.find((r) => hit(r, t));
      if (!cand) return `<p class="muted">No stock here matches “${esc(S.scrQ.q)}”.</p>`;
      const link = `<a href="#/stock/${encodeURIComponent(cand.s)}"><b>${esc(cand.s)}</b></a>`;
      if (res[stage].some((x) => x.r === cand)) return `<p class="muted">${link} is in ${STAGE_NAME[stage]}, but your filters hide it.</p>`;
      if (STAGES.some((s) => res[s].some((x) => x.r === cand))) return `<p class="muted">${link} is not in ${STAGE_NAME[stage]}. See the link above for where it is.</p>`;
      const why = whyNot(cand, sc);
      return `<p class="muted">${link} is not on this screen today${why.length ? `: ${esc(why.slice(0, 3).join("; "))}.` : "."}</p>`;
    };
    const drawList = () => {
      const t = S.scrQ.q.trim().toUpperCase();
      items = t ? filtered.filter((x) => hit(x.r, t)) : filtered;
      try { sessionStorage.setItem("bp_walk", JSON.stringify({ name: `${name} · ${STAGE_NAME[stage]}`, syms: items.map((x) => x.r.s) })); } catch (e) { /* */ }
      drawChips(t);
      if (view === "breakup") { renderBreakup(list, res); return; }
      if (!items.length) { list.innerHTML = t ? missing(t) : `<p class="muted">Nothing here${activeF(flt).length ? " with these filters" : " today"}.</p>`; return; }
      if (view === "list") { renderList(list, items); return; }
      let shown = 0;
      const PAGE = 24;
      const where = [sc.slug, stage, sort, JSON.stringify(flt), t].join("|");      // Back, or a change of measures, keeps the cards you had loaded
      const keep = S.scrShown && S.scrShown.where === where ? S.scrShown.n : PAGE;
      list.innerHTML = `<div class="cards" id="cards"></div><div class="more"></div>`;
      const more = (_, n = PAGE) => {
        const chunk = items.slice(shown, shown + n).map((x) => cardHTML(x, name, sc)).join("");
        $("#cards").insertAdjacentHTML("beforeend", chunk);
        shown += n;
        S.scrShown = { where, n: shown };
        $(".more", list).innerHTML = shown < items.length ? `<button class="btn" id="more">Show more (${items.length - shown})</button>` : "";
        const mb = $("#more"); if (mb) mb.onclick = more;
        observeCharts(list, pivotOf);
      };
      more(null, keep);
    };
    drawList();

    // events
    $$(".stage").forEach((el) => (el.onclick = () => { store.set("stage", el.dataset.s); go(`#/s/${sc.slug}?stage=${el.dataset.s}`); }));
    $$("#view-seg button").forEach((b) => (b.onclick = () => { store.set("view", b.dataset.v); go(`#/s/${sc.slug}?stage=${stage}&view=${b.dataset.v}`); }));
    $("#sort").onchange = (e) => { store.set("sort", e.target.value); rerender(); };
    const setF = (k, v) => { const f = store.get("filters", {}); f[k] = v; if (k === "sec") f.ind = ""; store.set("filters", f); rerender(); };
    $("#f-sec").onchange = (e) => setF("sec", e.target.value);
    $("#f-ind").onchange = (e) => setF("ind", e.target.value);
    $("#f-ix").onchange = (e) => setF("ix", e.target.value);
    $("#f-rs").onchange = (e) => setF("rs", e.target.value);
    $("#f-band").onchange = (e) => setF("band", e.target.value);
    $("#f-wl").onchange = (e) => setF("wl", e.target.checked);
    for (const k of ["quad", "res", "news", "fo", "sv"]) $("#f-" + k).onchange = (e) => setF(k, e.target.value);
    $("#more-f").onclick = () => { S.moreF = !S.moreF; $("#f-more").hidden = !S.moreF; $("#more-f").classList.toggle("on", S.moreF); $("#more-f").setAttribute("aria-expanded", S.moreF); };
    let tq = null;
    $("#scr-q").oninput = (e) => { S.scrQ.q = e.target.value; clearTimeout(tq); tq = setTimeout(() => { if (list.isConnected) drawList(); }, 150); };   // kept at once: a price refresh may redraw the page
    const setM = () => {
      const off = $$("#meas [data-m]").filter((c) => !c.checked).map((c) => c.dataset.m);
      store.set("measures", { on: $("#meas-on").checked, off });
      $("#meas summary").textContent = `Measures ${$("#meas-on").checked ? "" : "off "}▾`;
      if (view === "cards") drawList();
    };
    $$("#meas input").forEach((c) => (c.onchange = setM));
    $$("#dl button").forEach((b) => (b.onclick = async () => {
      const say = (t) => { const m = $("#dl-msg"); if (m) m.textContent = t; };
      if (!items.length) return say("The list is empty.");
      if (b.dataset.d === "csv") { const f = `${sc.slug}-${stage}-${S.R.asof}.csv`; saveFile(f, toCSV(listRows(items))); return say(`Saved ${items.length} stocks as ${f}`); }
      const ok = await copyText(items.map((x) => (b.dataset.d === "tv" ? tvSym(x.r) : x.r.s)).join(b.dataset.d === "tv" ? "," : "\n"));
      say(ok ? `Copied ${items.length} symbols${b.dataset.d === "tv" ? ". Paste them into “Add symbol” in TradingView" : ""}` : "Your browser didn't allow copying");
    }));
    $("#bars").onchange = (e) => { S.chartBars = +e.target.value; rerender(); };
    $("#played-btn").onclick = () => playedEditor($("#played-box"));
    $("#edit-btn").onclick = () => screenEditor($("#editor"), name, sc);
    if (q.get("edit")) screenEditor($("#editor"), q.get("edit") === "new" ? "" : name, q.get("edit") === "new" ? { rules: { ...(sc.rules || {}) }, blurb: "" } : sc, true);
  }

  function renderList(el, items) {
    const cols = [["s", "Stock"], ["stage", "Stage"], ["lab", "Base"], ["c", "Price"], ["chg", "1d %"], ["pivot", "Pivot"], ["ext", "vs pivot"],
      ["baseWk", "Weeks"], ["baseDepth", "Depth"], ["coil", "Tight."], ["dry", "Dry"], ["rs", "RS"], ["rsMom", "ΔRS"], ["mcap", "Mcap cr"], ["res", "Results"], ["ind", "Industry"]];
    const rows = items.map((x) => ({
      s: x.r.s, stage: STAGE_NAME[x.stage], lab: x.stage === "forming" ? x.base.label : x.ep.label, c: x.r.c, chg: x.r.chg,
      pivot: x.stage === "forming" ? x.M.pivot : x.ep.pivot, ext: x.stage === "forming" ? x.M.ext : x.ep.ext, baseWk: x.M.baseWk,
      baseDepth: x.M.baseDepth, coil: x.M.coil, dry: x.M.dry, rs: x.r.SM.rs, rsMom: x.r.SM.rsMom, mcap: x.r.SM.mcap, res: resOf(x.r.s).n || resOf(x.r.s).l || "", ind: x.r.ind || "",
    }));
    sortableTable(el, cols, rows, (k, v, row) => {
      if (k === "s") return `${star(v)} <a href="#/stock/${encodeURIComponent(v)}">${esc(v)}</a>`;
      if (k === "chg" || k === "ext") return `<span class="${cls(v)}">${pct(v)}</span>`;
      if (k === "c" || k === "pivot") return n2(v);
      if (k === "res") return v ? `${daysTo(v) >= 0 ? "due " : ""}${esc(dMin(v))}` : "—";
      if (k === "mcap") return v ? Math.round(v).toLocaleString("en-IN") : "—";
      if (typeof v === "number") return n2(v, k === "rs" || k === "rsMom" ? 0 : 2);
      return esc(v);
    }, "listv");
  }

  function renderBreakup(el, res) {
    const by = store.get("breakup_by", "sec");
    const groups = {};
    for (const s of STAGES) for (const x of res[s]) {
      const keys = by === "ix" ? (x.r.ix || []) : [x.r[by] || "—"];
      for (const g of keys) { groups[g] = groups[g] || { forming: 0, fresh: 0, climbing: 0, played: 0, n: 0 }; groups[g][s]++; groups[g].n++; }
    }
    const total = {};
    for (const r of S.rows) { const keys = by === "ix" ? (r.ix || []) : [r[by] || "—"]; for (const g of keys) total[g] = (total[g] || 0) + 1; }
    const rows = Object.entries(groups).map(([g, v]) => ({ g, ...v, tot: total[g] || 0, share: v.n / Math.max(1, total[g] || 1) * 100 }));
    el.innerHTML = `<div class="card breakup"><div class="row"><b>Stage by</b>
      <div class="seg" id="bu-seg">${[["sec", "Sector"], ["ind", "Industry"], ["nind", "NSE industry"], ["ix", "Index"]].map(([k, t]) => `<button data-k="${k}" class="${k === by ? "on" : ""}">${t}</button>`).join("")}</div>
      <span class="muted tiny">How many stocks of each group are on this screen, by stage.</span></div><div id="bu-tbl"></div></div>`;
    sortableTable($("#bu-tbl"), [["g", "Group"], ["n", "On screen"], ["tot", "Stocks"], ["share", "% of group"], ["forming", "Forming"], ["fresh", "Fresh"], ["climbing", "Climbing"], ["played", "Played"], ["bar", "Mix"]],
      rows.map((r) => ({ ...r, bar: r.n })), (k, v, row) => {
        if (k === "share") return n2(v, 1) + "%";
        if (k === "bar") return `<div class="bar-stack">${STAGES.map((s) => `<i style="width:${row[s] / Math.max(1, row.n) * 100}%;background:var(--${s})"></i>`).join("")}</div>`;
        return esc(v);
      }, "", "n");
    $$("#bu-seg button").forEach((b) => (b.onclick = () => { store.set("breakup_by", b.dataset.k); rerender(); }));
  }

  function sortableTable(el, cols, rows, fmt, klass, defSort) {
    let sk = defSort || null, sd = -1;
    const draw = () => {
      if (sk) rows.sort((a, b) => {
        const x = a[sk], y = b[sk];
        if (typeof x === "number" || typeof y === "number") return ((x ?? -1e18) - (y ?? -1e18)) * sd;
        return String(x ?? "").localeCompare(String(y ?? "")) * sd;
      });
      el.innerHTML = `<div class="card" style="overflow:auto;max-height:75vh"><table class="t ${klass || ""}"><thead><tr>${cols.map(([k, t]) =>
        `<th data-k="${k}" class="${typeof rows[0]?.[k] === "number" ? "num" : ""}">${esc(t)}${sk === k ? (sd < 0 ? " ↓" : " ↑") : ""}</th>`).join("")}</tr></thead><tbody>${
        rows.map((r) => `<tr>${cols.map(([k]) => `<td class="${typeof r[k] === "number" ? "num" : ""}">${fmt(k, r[k], r)}</td>`).join("")}</tr>`).join("")}</tbody></table>
        ${rows.length ? "" : `<p class="muted" style="padding:12px">Nothing to show.</p>`}</div>`;
      $$("th", el).forEach((th) => (th.onclick = () => { const k = th.dataset.k; sd = sk === k ? -sd : -1; sk = k; draw(); }));
    };
    draw();
  }

  // ------------------------------------------------------------------ NSE / BSE: every listed stock in one list
  const LIST_TABS = (on) => `<span class="tab-sep"></span>` + [["nse", "NSE · all stocks"], ["bse", "BSE · all stocks"]]
    .map(([k, t]) => `<a class="tab tab-list ${on === k ? "on" : ""}" href="#/s/all-${k}" title="Every stock trading on ${k.toUpperCase()}">${t}</a>`).join("");
  async function allStocksPage(kind, q, myRoute) {
    const all = allScreens();
    const tabs = Object.entries(all).map(([k, v]) => `<a class="tab" href="#/s/${v.slug}">${esc(k)}${v.preset ? "" : " ✎"}</a>`).join("") + LIST_TABS(kind);
    const X = kind === "nse" ? 1 : 2, EX = kind.toUpperCase();
    app().innerHTML = `<div class="tabs">${tabs}</div><div class="loading">Loading every ${EX} stock…</div>`;
    if (!S.allStocks) { try { S.allStocks = await getJSON("data/all_stocks.json"); } catch (e) { S.allStocks = null; } }
    if (myRoute !== undefined && myRoute !== routeSeq) return;              // moved on while it loaded
    if (!S.allStocks || !S.allStocks.rows) {
      app().innerHTML = `<div class="tabs">${tabs}</div><h1>${EX} · all stocks</h1><p class="muted">The full list appears after the next daily update.</p>`;
      return;
    }
    const F_ = ["s", "n", "x", "c", "chg", "t", "mcap", "sec", "d", "code"];
    const base = S.allStocks.rows.map((a) => { const o = {}; F_.forEach((k, i) => (o[k] = a[i])); const r = S.bySym[o.s];
      const lq = liveQ(o.s); if (lq) { o.c = lq[3]; o.chg = lq[5]; o.d = S.allStocks.asof; }      /* today's delayed price, as on the stock page */
      o.rs = r ? r.SM.rs : null; o.site = !!r; o.new = r ? -r.SM.listedSess : null; return o; }).filter((o) => o.x & X);
    const st = store.get("list_" + kind, { q: "", sec: "", sort: "mcap", dir: -1, only: false });
    const secs = Array.from(new Set(base.map((o) => o.sec).filter(Boolean))).sort();
    const both = base.filter((o) => o.x === 3).length;
    app().innerHTML = `<div class="tabs">${tabs}</div>
      <div class="screen-head"><div><h1>${EX} · all stocks</h1>
        <p class="blurb">Every company share that traded on ${EX} in the last ${S.allStocks.counts ? S.allStocks.counts.days.length + " sessions" : "two weeks"}: <b>${base.length.toLocaleString("en-IN")}</b> stocks${kind === "bse" ? `, ${both.toLocaleString("en-IN")} of them also on NSE` : `, ${both.toLocaleString("en-IN")} of them also on BSE`}. Prices as of the ${esc(dFull(S.allStocks.asof))} close. Stocks with a chart on this site link to it; the rest open on TradingView.</p>
        <p class="muted tiny">${kind === "nse" ? "NSE's own “stocks traded” figure counts every security: ETFs, government bonds, gold bonds, REITs and InvITs as well. This list is company shares only (ISIN starting INE, series EQ, BE, BZ, SM or ST)." : "BSE's “listed companies” figure (about 5,900) includes companies that are suspended or didn't trade. This list is company shares that actually traded (ISIN starting INE), without bonds, ETFs and funds."}${S.allStocks.source === "site prices" ? " Today the exchange files couldn't be read, so this shows the stocks the site holds prices for." : ""}</p></div></div>
      <div class="toolbar">
        <input id="al-q" type="search" placeholder="Search symbol or name…" value="${esc(st.q)}" style="width:240px" autocomplete="off" spellcheck="false">
        <label>Sector <select id="al-sec"><option value="">All</option>${secs.map((x) => `<option ${x === st.sec ? "selected" : ""}>${esc(x)}</option>`).join("")}</select></label>
        <div class="seg" id="al-view"><button data-v="cards" class="${st.view !== "list" ? "on" : ""}">Charts</button><button data-v="list" class="${st.view === "list" ? "on" : ""}">List</button></div>
        <label>Sort <select id="al-sort">${[["mcap", "Market cap"], ["chg", "1-day change"], ["t", "Turnover"], ["rs", "RS"], ["new", "Newest first"], ["s", "Symbol"]].map(([v, t]) => `<option value="${v}" ${st.sort === v ? "selected" : ""}>${t}</option>`).join("")}</select></label>
        <label id="al-bars-l" style="${st.view === "list" ? "display:none" : ""}">Chart <select id="al-bars">${[[63, "3M"], [126, "6M"], [190, "9M"], [252, "1Y"], [500, "2Y"]].map(([b, t]) => `<option value="${b}" ${b === (S.chartBars || 190) ? "selected" : ""}>${t}</option>`).join("")}</select></label>
        <label id="al-only-l" style="${st.view !== "list" ? "display:none" : ""}"><input type="checkbox" id="al-only" ${st.only ? "checked" : ""}> Only stocks with a chart here</label>
        <span class="muted tiny" id="al-n"></span>
      </div>
      <div id="al-tbl"></div>`;
    const COLS = [["s", "Stock"], ["n", "Name"], ["x", "Exchanges"], ["c", "Close"], ["chg", "1D"], ["t", "Turnover"], ["mcap", "Mcap"], ["rs", "RS"], ["sec", "Sector"]];
    const CPAGE = 24, start = () => (st.view !== "list" ? CPAGE : 300);
    S.alShown = S.alShown || {};
    let shown = S.alShown[kind + st.view] || start();          // Back keeps the cards you had loaded
    const draw = () => {
      S.alShown[kind + st.view] = shown;
      const qq = st.q.trim().toUpperCase();
      let rows = base.filter((o) => (!qq || o.s.includes(qq) || String(o.n).toUpperCase().includes(qq)) && (!st.sec || o.sec === st.sec) && (!st.only || o.site));
      const k = st.sort, d = st.dir;
      rows.sort((a, b) => { const x = a[k], y = b[k]; if (typeof x === "number" || typeof y === "number") return ((x ?? -1e18) - (y ?? -1e18)) * d; return String(x ?? "").localeCompare(String(y ?? "")) * d; });
      if (st.view !== "list") {
        const sites = rows.filter((o) => o.site);
        const no = rows.length - sites.length;
        $("#al-n").textContent = `${sites.length.toLocaleString("en-IN")} charts${no ? ` · ${no.toLocaleString("en-IN")} more without price history here (see List)` : ""}`;
        const scr = allScreens(), rule = playedRule();
        $("#al-tbl").innerHTML = `<div class="cards" id="cards">${sites.slice(0, shown).map((o) => stockCard(S.bySym[o.s], scr, rule)).join("")}</div>
          ${sites.length ? "" : '<p class="muted">No stock matches.</p>'}
          ${sites.length > shown ? `<p style="text-align:center"><button class="btn" id="al-more">Show ${Math.min(CPAGE, sites.length - shown)} more (${(sites.length - shown).toLocaleString("en-IN")} left)</button></p>` : ""}`;
        observeCharts(app(), (sym) => { const r = S.bySym[sym]; return r && r.f[0] ? r.f[0].M.pivot : null; });
        const m = $("#al-more"); if (m) m.onclick = () => { shown += CPAGE; draw(); };
        return;
      }
      $("#al-n").textContent = `${rows.length.toLocaleString("en-IN")} shown`;
      const cell = (c, o) => {
        if (c === "s") return o.site ? `${star(o.s)} <a href="#/stock/${encodeURIComponent(o.s)}"><b>${esc(o.s)}</b></a>` : `<a href="${/^\d+$/.test(o.s) ? `https://www.screener.in/company/${o.s}/` : tvLink({ s: o.s, ser: o.x & 1 })}" target="_blank" rel="noopener"><b>${esc(o.s)}</b> ↗</a>`;
        if (c === "n") return `<span class="al-name">${esc(o.n)}</span>`;
        if (c === "x") return `${o.x & 1 ? '<span class="pill">NSE</span> ' : ""}${o.x & 2 ? '<span class="pill">BSE</span>' : ""}`;
        if (c === "c") return o.c == null ? "—" : n2(o.c) + (o.d !== S.allStocks.asof ? ` <span class="muted tiny" title="last traded">${esc(o.d.slice(5).split("-").reverse().join("/"))}</span>` : "");
        if (c === "chg") return `<span class="${cls(o.chg)}">${o.chg == null ? "—" : pct(o.chg, 2)}</span>`;
        if (c === "t") return o.t == null ? "—" : "₹" + n2(o.t, o.t < 10 ? 2 : 0) + " cr";
        if (c === "mcap") return o.mcap == null ? "—" : crore(o.mcap);
        if (c === "rs") return o.rs ?? (o.site ? "NA" : "—");
        return esc(o[c] || "—");
      };
      $("#al-tbl").innerHTML = `<div class="card" style="overflow:auto"><table class="t al-all"><thead><tr>${COLS.map(([c, t]) => `<th data-k="${c}" class="${["c", "chg", "t", "mcap", "rs"].includes(c) ? "num" : ""}">${esc(t)}${st.sort === c ? (st.dir < 0 ? " ↓" : " ↑") : ""}</th>`).join("")}</tr></thead>
        <tbody>${rows.slice(0, shown).map((o) => `<tr>${COLS.map(([c]) => `<td class="${["c", "chg", "t", "mcap", "rs"].includes(c) ? "num" : ""}">${cell(c, o)}</td>`).join("")}</tr>`).join("")}</tbody></table>
        ${rows.length ? "" : '<p class="muted" style="padding:12px">No stock matches.</p>'}</div>
        ${rows.length > shown ? `<p style="text-align:center"><button class="btn" id="al-more">Show ${Math.min(500, rows.length - shown)} more (${(rows.length - shown).toLocaleString("en-IN")} left)</button></p>` : ""}`;
      $$("#al-tbl th").forEach((th) => (th.onclick = () => { const c = th.dataset.k; st.dir = st.sort === c ? -st.dir : (["s", "n", "sec"].includes(c) ? 1 : -1); st.sort = c; store.set("list_" + kind, st); const so = $("#al-sort"); if ([...so.options].some((x) => x.value === c)) so.value = c; draw(); }));
      const m = $("#al-more"); if (m) m.onclick = () => { shown += 500; draw(); };
    };
    let tq = null;
    $$("#al-view button").forEach((bt) => (bt.onclick = () => { st.view = bt.dataset.v; store.set("list_" + kind, st); $$("#al-view button").forEach((x) => x.classList.toggle("on", x === bt)); $("#al-only-l").style.display = st.view !== "list" ? "none" : ""; $("#al-bars-l").style.display = st.view === "list" ? "none" : ""; shown = start(); draw(); }));
    $("#al-bars").onchange = (e) => { S.chartBars = +e.target.value; draw(); };
    $("#al-sort").onchange = (e) => { st.sort = e.target.value; st.dir = st.sort === "s" ? 1 : -1; shown = start(); store.set("list_" + kind, st); draw(); };
    $("#al-q").oninput = (e) => { clearTimeout(tq); tq = setTimeout(() => { st.q = e.target.value; shown = start(); store.set("list_" + kind, st); draw(); }, 150); };
    $("#al-sec").onchange = (e) => { st.sec = e.target.value; shown = start(); store.set("list_" + kind, st); draw(); };
    $("#al-only").onchange = (e) => { st.only = e.target.checked; shown = start(); store.set("list_" + kind, st); draw(); };
    draw();
  }

  function playedEditor(box) {
    if (box.innerHTML) { box.innerHTML = ""; return; }
    const r = playedRule();
    const sel = (id, opts, v) => `<select id="${id}">${opts.map(([val, t]) => `<option value="${val}" ${String(val) === String(v ?? "") ? "selected" : ""}>${t}</option>`).join("")}</select>`;
    box.innerHTML = `<div class="card editor"><b>A breakout has played out when it…</b>
      <div class="row" style="margin-top:8px">
        <label>closes under its pivot by ${sel("po-d", [["", "—"], [3, "3%"], [5, "5%"], [8, "8%"], [10, "10%"], [15, "15%"]], r.below_pivot_pct)}</label>
        <label>or closes under its ${sel("po-m", [["", "—"], [10, "10-day"], [20, "20-day"], [50, "50-day"]], r.below_ma)} line</label>
        <label>or gains ${sel("po-g", [["", "—"], [20, "20%"], [25, "25%"], [30, "30%"], [50, "50%"]], r.gain_pct)}</label>
        <label>or hits an ATR trail ${sel("po-a", [["", "—"], [2, "2×"], [2.5, "2.5×"], [3, "3×"]], r.atr_trail_mult)}</label>
        <button class="btn primary" id="po-save">Apply</button><button class="btn" id="po-reset">Default</button></div>
      <p class="muted tiny">The moving-average rule only counts after the price has closed above the line once. Played-out stocks stay listed for ${S.R.stages.played_lookback_sessions} sessions.</p></div>`;
    const v = (id) => { const x = $(id).value; return x === "" ? null : +x; };
    $("#po-save").onclick = () => { store.set("played", { below_pivot_pct: v("#po-d"), below_ma: v("#po-m"), gain_pct: v("#po-g"), atr_trail_mult: v("#po-a") }); rerender(); };
    $("#po-reset").onclick = () => { store.del("played"); rerender(); };
  }

  const EDIT_FIELDS = ["baseWk", "baseDepth", "coil", "dry", "ud", "net", "ext", "level", "overhead", "squats", "shakeouts", "dryDepth", "tcount", "tdecr", "tlast",
    "rs", "rsMom", "vs50", "vs150", "vs200", "fromHigh", "aboveLow", "fromAth", "mcap", "turn", "listedWk", "tt", "vol1050", "atr1050", "ud50", "price"];

  // ready-made screens to add with one click (they become your own screens, free to edit)
  const LIBRARY = [
    ["Tight and dry", "Range and volume have both shrunk: the quiet just before a move.", { coil: [null, 0.6], dry: [null, 0.6], baseWk: [3, null], baseDepth: [null, 35], rs: [60, null] }],
    ["Leaders near the pivot", "Top-tenth strength, sitting within 5% of the pivot.", { rs: [90, null], ext: [-5, null], baseWk: [3, null], vs50: [0, null] }],
    ["First to turn", "Strength jumped in the last month while the base is still open.", { rsMom: [15, null], rs: [50, null], baseWk: [5, null], vs50: [0, null] }],
    ["Shakeout and back", "Dipped under the base's low, scared holders out, then closed back above it.", { shakeouts: [1, null], rs: [70, null], ext: [-8, null], coil: [null, 0.8], vs200: [0, null] }],
    ["Big companies, clean bases", "Market cap of ₹20,000 crore or more, a shallow base and a rising trend.", { mcap: [20000, null], baseWk: [5, null], baseDepth: [null, 20], vs200: [0, null] }],
    ["Long quiet bases", "Half a year or longer sideways, now tightening.", { baseWk: [26, null], coil: [null, 0.8], baseDepth: [null, 40], vs200: [0, null] }],
    ["Buyers in control", "Up-day volume clearly beats down-day volume inside the base.", { ud: [1.5, null], baseWk: [4, null], rs: [60, null], baseDepth: [null, 35] }],
    ["At the all-time high", "The base started at the highest price ever, so nobody above is waiting to sell.", { level: [1, 1], ext: [-10, null], baseWk: [4, null], rs: [70, null] }],
  ].map(([n, blurb, rules]) => ({ n, blurb, rules, ignore_history_floor: false }));

  function screenEditor(box, name, sc, isNew) {
    if (box.innerHTML && !isNew) { box.innerHTML = ""; return; }
    // leaving the editor: a reload must not open it again
    const leave = () => { box.innerHTML = ""; if (/[?&]edit=/.test(location.hash)) history.replaceState(null, "", location.hash.split("?")[0]); };
    const nameOk = (nm, input) => {
      if (!nm) { input.focus(); return false; }
      if (S.R.screens[nm]) { alert("That name is a built-in screen — pick another."); return false; }
      const same = Object.keys(store.get("screens", {})).find((k) => k !== name && (k === nm || slugify(k) === slugify(nm)));
      if (same) { alert(`You already have a screen called “${same}” — pick another name.`); return false; }
      if (!slugify(nm)) { alert("Use at least one letter or number in the name."); return false; }
      return true;
    };
    const editing = !!name && !sc.preset;
    const save = (nm, v) => {
      const all = store.get("screens", {});
      if (editing && name !== nm) {
        delete all[name];
        for (const o of Object.values(all)) if (o.combine) o.combine = o.combine.map((k) => (k === name ? nm : k));      // screens made of this one follow the new name
      }
      all[nm] = v;
      store.set("screens", all);
      const h = "#/s/c-" + slugify(nm);
      if (location.hash === h) rerender(); else go(h);
    };
    const remove = () => {
      const all = store.get("screens", {});
      const used = Object.entries(all).filter(([, o]) => (o.combine || []).includes(name)).map(([k]) => k);
      if (used.length && !confirm(`“${name}” is part of ${used.map((k) => `“${k}”`).join(", ")}. Delete it anyway?`)) return;
      delete all[name];
      store.set("screens", all); go("#/s");
    };
    const modes = !name ? `<div class="seg" id="se-mode">${[["rules", "Set the rules"], ["combine", "Combine screens"], ["library", "Ready-made"]].map(([k, t]) => `<button data-k="${k}">${t}</button>`).join("")}</div>` : "";
    const wireModes = (on) => $$("#se-mode button").forEach((b) => { b.classList.toggle("on", b.dataset.k === on); b.onclick = () => ({ rules: draw, combine: drawCombine, library: drawLibrary })[b.dataset.k](); });
    const count = (v) => { const c = computeScreen(v); return STAGES.map((s) => `${c[s].length} ${STAGE_NAME[s].toLowerCase()}`).join(" · "); };

    const drawCombine = () => {
      const pool = Object.entries(allScreens()).filter(([k, v]) => !v.combine && k !== name);
      const pick = new Set((sc.combine || []).filter((k) => pool.some(([p]) => p === k)));
      let mode = sc.mode === "all" ? "all" : "any";
      box.innerHTML = `<div class="card editor">${modes}
        <div class="row"><b>${editing ? "Edit: " + esc(name) : "Combine screens"}</b><input type="text" id="se-name" placeholder="Screen name" value="${esc(editing ? name : "")}"></div>
        <p class="muted tiny">Pick two or more screens and see their stocks as one list.</p>
        <div class="pick">${pool.map(([k]) => `<label><input type="checkbox" value="${esc(k)}" ${pick.has(k) ? "checked" : ""}> ${esc(k)}</label>`).join("")}</div>
        <div class="row" style="margin-top:10px"><span>Show stocks on</span><div class="seg" id="se-any">${[["any", "any of them"], ["all", "all of them"]].map(([k, t]) => `<button data-k="${k}">${t}</button>`).join("")}</div>
          <span class="muted tiny" id="se-count"></span></div>
        <div class="row" style="margin-top:10px"><span style="flex:1"></span><button class="btn" id="se-cancel">Close</button>
          ${editing ? `<button class="btn" id="se-del">Delete screen</button>` : ""}<button class="btn primary" id="se-save">Save screen</button></div></div>`;
      const upd = () => {
        $$("#se-any button").forEach((b) => b.classList.toggle("on", b.dataset.k === mode));
        $("#se-count").textContent = pick.size < 2 ? "Pick at least two screens" : count({ combine: [...pick], mode });
        $("#se-save").disabled = pick.size < 2;
      };
      $$(".pick input", box).forEach((c) => (c.onchange = () => { if (c.checked) pick.add(c.value); else pick.delete(c.value); upd(); }));
      $$("#se-any button").forEach((b) => (b.onclick = () => { mode = b.dataset.k; upd(); }));
      $("#se-cancel").onclick = leave;
      if (editing) $("#se-del").onclick = remove;
      $("#se-save").onclick = () => {
        const nm = $("#se-name").value.trim() || [...pick].join(mode === "all" ? " + " : " or ");
        if (!nameOk(nm, $("#se-name"))) return;
        save(nm, { blurb: `Stocks on ${mode === "all" ? "all" : "any"} of: ${[...pick].join(", ")}${mode === "all" ? ", at the same stage" : ""}.`, combine: [...pick], mode, rules: {} });
      };
      wireModes("combine"); upd();
    };

    const drawLibrary = () => {
      const mine = store.get("screens", {});
      box.innerHTML = `<div class="card editor">${modes}
        <div class="row"><b>Ready-made screens</b><span class="muted tiny">Add one and it becomes your own screen: change its rules or delete it any time.</span><span style="flex:1"></span><button class="btn" id="se-cancel">Close</button></div>
        <div class="lib">${LIBRARY.map((l, i) => `<div class="lib-i"><b>${esc(l.n)}</b><p>${esc(l.blurb)}</p><p class="muted tiny">${esc(count(l))}</p>
          ${mine[l.n] ? `<a class="btn small" href="#/s/c-${slugify(l.n)}">Added · open it</a>` : `<button class="btn small" data-i="${i}">Add this screen</button>`}</div>`).join("")}</div></div>`;
      $("#se-cancel").onclick = leave;
      $$(".lib [data-i]", box).forEach((b) => (b.onclick = () => { const l = LIBRARY[+b.dataset.i]; if (nameOk(l.n, b)) save(l.n, { blurb: l.blurb, rules: JSON.parse(JSON.stringify(l.rules)), ignore_history_floor: l.ignore_history_floor }); }));
      wireModes("library");
    };
    if (sc.combine) { drawCombine(); return; }
    const rules = { ...(sc.rules || {}) };
    const draw = () => {
      box.innerHTML = `<div class="card editor">${modes}
        <div class="row"><b>${isNew || !name ? "New screen" : sc.preset ? "Copy & edit: " + esc(name) : "Edit: " + esc(name)}</b>
          <input type="text" id="se-name" placeholder="Screen name" value="${esc(sc.preset || isNew ? "" : name)}">
          <input type="text" id="se-blurb" placeholder="Description (optional)" style="flex:1" value="${esc(sc.preset ? "" : sc.blurb || "")}"></div>
        <p class="muted tiny">Each rule keeps stocks whose value is between min and max (leave a side empty for no limit). Base rules are judged on the base; a breakout counts if base + stock passed the day before it broke out. The liquidity floor (₹${S.R.universe.min_mcap_cr} cr market cap, ₹${S.R.universe.min_turnover_cr} cr median turnover, price ≥ ₹${S.R.universe.min_price}) always applies.</p>
        <div class="rules">${Object.entries(rules).map(([k, [lo, hi]]) => `<div class="rule"><span>${labOf(k)}${info(k)}</span>
          <input type="number" step="any" data-k="${k}" data-side="0" value="${lo ?? ""}" placeholder="min">
          <input type="number" step="any" data-k="${k}" data-side="1" value="${hi ?? ""}" placeholder="max"></div>`).join("")}</div>
        <div class="row" style="margin-top:10px"><select id="se-add"><option value="">+ Add a rule…</option>${EDIT_FIELDS.filter((k) => !(k in rules)).map((k) => `<option value="${k}">${labOf(k)}</option>`).join("")}</select>
          <label class="tiny"><input type="checkbox" id="se-ipo" ${sc.ignore_history_floor ? "checked" : ""}> allow stocks listed under ${S.R.universe.min_history_days} sessions</label>
          <span style="flex:1"></span>
          <button class="btn" id="se-cancel">Close</button>
          ${!sc.preset && name ? `<button class="btn" id="se-del">Delete screen</button>` : ""}
          <button class="btn primary" id="se-save">Save screen</button></div></div>`;
      $$(".rule input", box).forEach((inp) => (inp.onchange = () => {
        const k = inp.dataset.k, side = +inp.dataset.side;
        const v = inp.value === "" ? null : +inp.value;
        rules[k] = [...rules[k]]; rules[k][side] = v;
      }));
      $("#se-add").onchange = (e) => { if (e.target.value) { rules[e.target.value] = [null, null]; draw(); } };
      $("#se-cancel").onclick = leave;
      const del = $("#se-del");
      if (del) del.onclick = remove;
      $("#se-save").onclick = () => {
        const nm = $("#se-name").value.trim();
        if (!nameOk(nm, $("#se-name"))) return;
        const clean = {};
        for (const [k, v] of Object.entries(rules)) if (v[0] !== null || v[1] !== null) clean[k] = v;
        save(nm, { blurb: $("#se-blurb").value.trim(), rules: clean, ignore_history_floor: $("#se-ipo").checked });
      };
      wireModes("rules");
    };
    draw();
  }

  // ------------------------------------------------------------------ STOCK PAGE
  // moving-average buttons on the stock chart
  const BIG_MAS = [
    "ema9", "ema21",
    // "ema20",                                        // taken off on request: EMA 21 is used instead
    // "sma10", "sma20", "sma50", "sma150", "sma200",   // simple MAs: taken off the stock chart on request (uncomment to bring back)
  ];
  // a share that trades too little to have a chart here: its price from the exchanges' files, and where to see its chart
  async function quotePage(sym, rt) {
    const o = (await allList()).find((x) => x.s === sym);
    if (rt !== routeSeq) return;
    if (!o) {
      app().innerHTML = `<h1>${esc(sym)}</h1><p class="muted">No share with this symbol traded on NSE or BSE in the last few sessions. A company listing today appears here after the evening update.
        <a href="${tvLink({ s: sym, ser: 1 })}" target="_blank" rel="noopener">Look on TradingView ↗</a> · <a href="${gfLink({ s: sym, ser: 1 })}" target="_blank" rel="noopener">Google Finance ↗</a></p>`;
      return;
    }
    const nse = o.x & 1, num = /^\d+$/.test(sym), r = { s: sym, n: o.n, ser: nse ? 1 : null, code: o.code };
    const page = num ? o.code || sym : nse ? sym : o.code || sym;
    app().innerHTML = `<div class="stock-top"><div class="sp-title">
        <h1>${esc(o.n)} <span class="muted sp-sym">${esc(sym)}</span></h1>
        <div class="sp-links">${nse ? `<a class="pill" href="${nseLink(r)}" target="_blank" rel="noopener">NSE ↗</a>` : ""}
          ${o.code ? `<a class="pill" href="https://www.bseindia.com/stock-share-price/${slugOf(o.n || sym)}/${slugOf(sym)}/${esc(o.code)}/" target="_blank" rel="noopener">BSE ↗</a>` : ""}</div>
        <div class="muted">${esc(o.sec || "")}</div></div>
      <div class="sp-price"><b style="font-size:22px">${inr(o.c)}</b> <span class="${cls(o.chg)}">(${pct(o.chg, 2)})</span>
        <div class="muted tiny">close of ${esc(dMin(o.d))} · ₹${n2(o.t, 2)} cr traded · mcap ${crore(o.mcap)}</div></div></div>
      <div class="card" style="padding:16px"><p style="margin-top:0">This share is very small or hardly trades, so it has no chart or screens here. It gets them automatically once it trades enough.</p>
        <div class="row">${num ? "" : `<a class="btn small" href="${tvLink(r)}" target="_blank" rel="noopener">TradingView ↗</a>`}
        <a class="btn small" href="https://www.screener.in/company/${encodeURIComponent(page)}/" target="_blank" rel="noopener">Screener.in ↗</a>
        ${nse || o.code || S.X.inv[sym] ? `<a class="btn small" href="${esc(invLink(r))}" target="_blank" rel="noopener" title="Opens this stock's chart on Investing.com">Investing ↗</a>` : ""}</div></div>`;
  }
  async function stockPage(sym) {
    const rt = routeSeq;
    const kept = S.auto && S.view && S.view.sym === sym ? S.view.get() : null;      // an automatic refresh: the chart as it was
    S.view = null;
    const r = S.bySym[sym];
    if (!r) return quotePage(sym, rt);
    if (!S.market) { try { S.market = await getJSON("data/market.json"); } catch (e) { S.market = {}; } }
    if (rt !== routeSeq) return;          // the user moved on while this loaded: never draw over the page they're on now
    const rule = playedRule();
    const scr = allScreens();
    const SM = r.SM;
    const walk = (() => { try { return JSON.parse(sessionStorage.getItem("bp_walk") || "null"); } catch (e) { return null; } })();
    const wi = walk ? walk.syms.indexOf(sym) : -1;
    const stRows = Object.entries(scr).map(([k, sc]) => {
      const st = stageOf(r, sc, rule);
      const why = st.length ? [] : whyNot(r, sc);
      // live stages first; a played-out breakout next to a live one is marked as the earlier breakout, each with its date
      const ord = { forming: 0, fresh: 1, climbing: 2, played: 3 };
      const live = st.some((x) => x.stage !== "played" && x.stage !== "forming");
      const dd = (d) => (d ? new Date(d + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" }) : "");
      const line = (x) => {
        const lab = x.stage === "forming" ? x.base.label : x.ep.label;
        const when = x.stage === "forming" ? `under ${inr(x.M.pivot)}` : `${x.stage === "played" && live ? "earlier breakout, " : "broke out "}${dd(x.ep.bo)} over ${inr(x.ep.pivot)}`;
        return `<div class="st-line"><span class="st-badge st-${x.stage}">${STAGE_NAME[x.stage]}</span><span class="st-lab">${esc(lab)}</span><span class="muted st-when">${esc(when)}${x.why ? " · " + esc(x.why) : ""}</span></div>`;
      };
      return `<tr><td><a href="#/s/${sc.slug}">${esc(k)}</a></td><td>${st.length ? st.slice().sort((a, b) => ord[a.stage] - ord[b.stage]).map(line).join("")
        : `<span class="muted">Not on this screen</span>${why.length ? `<div class="tiny muted sp-why">${why.slice(0, 3).map(esc).join("<br>")}${why.length > 3 ? `<br>+${why.length - 3} more` : ""}</div>` : ""}`}</td></tr>`;
    }).join("");
    const notes = store.get("notes", {});
    const lq = liveQ(r.s), wlm = wlMeta()[r.s] || {}, nAl = store.get("palerts", []).filter((a) => a.s === r.s && !a.hit).length;
    const pop = (id, label, tip, body) => `<div class="sp-pop"><button class="btn small" data-pop="${id}" aria-expanded="false" title="${tip}">${label} <span class="sp-car">▾</span></button><div class="sp-pan card" id="pan-${id}" hidden>${body}</div></div>`;
    app().innerHTML = `
      <div class="sp-bar">
        <h1>${star(r.s)} <span class="sp-nm" title="${esc(r.n)}">${esc(r.n)}</span> <span class="muted sp-sym">${esc(r.s)}</span></h1>
        <div class="sp-now"><b>${inr(lq ? lq[3] : r.c)}</b> <span class="${cls(lq ? lq[5] : r.chg)}">(${pct(lq ? lq[5] : r.chg, 2)})</span>${lq ? `<span class="tiny muted" title="Delayed price"><span class="mk-dot ${marketIsOpen() ? "on" : ""}"></span>${marketIsOpen() ? "Live" : "Last"} ${esc(S.live.t.slice(11))}</span>` : ""}</div>
        ${wi >= 0 ? `<div class="walk" title="You are going through ${esc(walk.name)}"><button class="btn small" id="walk-p" title="Previous stock of ${esc(walk.name)}" ${wi === 0 ? "disabled" : ""}>‹</button><span class="muted tiny"><span class="walk-nm">${esc(walk.name)} · </span>${wi + 1} of ${walk.syms.length}</span><button class="btn small" id="walk-n" title="Next stock of ${esc(walk.name)}" ${wi === walk.syms.length - 1 ? "disabled" : ""}>›</button></div>` : ""}
        <div class="sp-acts">
          <a class="btn small" href="#/price-alerts?s=${encodeURIComponent(r.s)}" title="Get told when the price reaches a level">🔔<span class="sp-w"> Price alert</span>${nAl ? ` (${nAl})` : ""}</a>
          <button class="btn small" id="notes-btn">${notes[r.s] ? "Notes ✎" : "Notes"}</button>
          ${pop("info", "Details", "Company, volume, results and exchange pages", `<div class="sp-price">
            ${lq ? `<div class="tiny"><span class="mk-dot ${marketIsOpen() ? "on" : ""}"></span>${marketIsOpen() ? "Live" : "Last"} · ${esc(S.live.t.slice(11))} IST, delayed · H ${n2(lq[1])} L ${n2(lq[2])}</div>
            <div class="muted tiny">${esc(dMin(S.R.asof))} close ${inr(r.c)} (${pct(r.chg, 2)}) · mcap ${crore(SM.mcap)}</div>` : `<div class="muted tiny">mcap ${crore(SM.mcap)} · as of ${esc(dMed(S.R.asof))}</div>`}
            <div class="muted tiny">O ${n2(r.o)} H ${n2(r.h)} L ${n2(r.l)} · Vol ${r.v.toLocaleString("en-IN")} (${n2(r.rv, 1)}× median) · ₹${n2(r.t1)} cr traded</div>
            ${wlm.d ? `<div class="tiny sp-added">★ In your watchlist since ${esc(new Date(wlm.d + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }))}${wlm.c ? ` at ${inr(wlm.c)} · <span class="${cls(r.c - wlm.c)}">${pct((r.c / wlm.c - 1) * 100)}</span> since` : ""}</div>` : ""}</div>
            <div class="muted sp-sec">${esc(r.sec || "")}${r.ind ? " · " + indDot(r.ind) + esc(r.ind) : ""}${r.nind ? " · NSE: " + esc(r.nind) : ""}${(r.ix || []).length ? " · " + esc(r.ix.slice(0, 4).join(", ")) : ""}</div>
            <div class="tags sp-facts">${factsHTML(r)}</div>
            <div class="sp-links">${r.ser ? `<a class="pill" href="${nseLink(r)}" target="_blank" rel="noopener">NSE ↗</a>` : ""}
              ${S.X.bse[r.s] ? `<a class="pill" href="${bseLink(r)}" target="_blank" rel="noopener">BSE ↗</a>` : ""}
              ${r.band ? `<span class="pill" data-tip="NSE price band (circuit limit)">${/^\d/.test(r.band) ? `${esc(r.band)}%${r.ser === "BE" ? " · T2T" : ""} band` : "No price band"}</span>` : ""}</div>`)}
        </div>
      </div>
      <div id="notes-box"></div>
      <div class="sp-ctl">
        <div class="seg" id="tfm">${[["D", "Daily"], ["W", "Weekly"], ["M", "Monthly"]].map(([k, t]) => `<button data-k="${k}" title="${t} candles">${t[0]}<span class="sp-w">${t.slice(1)}</span></button>`).join("")}</div>
        <div class="seg" id="rng">${["Fit", "1W", "1M", "3M", "6M", "YTD", "12M", "18M", "3Y", "5Y", "Max"].map((t) => `<button data-r="${t}">${t}</button>`).join("")}</div>
        <div class="sp-acts">
          ${pop("links", "Open in", "This stock on other websites", `<a href="${tvLink(r)}" target="_blank" rel="noopener">TradingView ↗</a>
            ${isSme(r) ? "" : `<a href="${gfLink(r)}" target="_blank" rel="noopener">Google Finance ↗</a>`}
            <a href="${scrLink(r)}" target="_blank" rel="noopener">Screener.in ↗</a>
            <a href="${esc(invLink(r))}" target="_blank" rel="noopener" title="Opens this stock's chart on Investing.com">Investing ↗</a>`)}
          ${pop("opts", "Options", "Choose what the chart shows", `<div class="sp-oh">Lines</div>
            <div class="row"><div class="seg" id="mas">${BIG_MAS.map((m) => `<button data-m="${m}">${m.replace("sma", "MA ").replace("ema", "EMA ")}</button>`).join("")}</div>
            <label><input type="checkbox" id="rsl"> RS line</label></div>
            <div class="sp-oh">On the chart</div>
            <div class="sp-og"><label><input type="checkbox" id="bss" checked> Bases</label><label><input type="checkbox" id="cons" checked> Contractions</label>
            <label><input type="checkbox" id="anns"> Announcements</label><label><input type="checkbox" id="logs"> Log</label></div>
            <div class="sp-oh">Move the chart</div>
            <div class="seg" id="navb">${[["out", "−", "Zoom out"], ["in", "+", "Zoom in"], ["left", "←", "Back in time"], ["right", "→", "Forward in time"], ["last", "⇥", "Latest bar"]].map(([k, t, tip]) => `<button data-n="${k}" title="${tip}">${t}</button>`).join("")}</div>
            <div class="sp-oh">Signs</div>
            <div class="tiny muted sp-key"><span style="color:var(--squat)">○</span> squat · <span style="color:var(--down)">●</span> failed poke · <span style="color:var(--ma1)">●</span> shakeout</div>`)}
          <button class="btn small" id="fs" title="Full screen">⤢</button>
        </div>
      </div>
      <div class="card bigchart" id="bigcard"><div class="chart-tip" id="ctip"></div><canvas id="big"></canvas>
        <div class="muted tiny" style="padding:4px 6px"><b>Drag</b> to move · <b>scroll / pinch</b> to zoom · <b>double-click</b> for the latest bar · arrow keys. Boxes = bases (pivot to low; green = all-time-high level, grey = inner) · dashed line = current pivot · HVQ/HVY/HVE = highest volume of the quarter / year / ever</div></div>
      <div class="sp-tabs" id="sp-tabs">${[["moves", "Stage moves"], ["bc", "Base characteristics"], ["sm", "Stock measures"], ["peers", "Peers"]].map(([k, t]) => `<button data-t="${k}">${t}</button>`).join("")}</div>
      <div id="sp-tab"></div>
      <h3 style="margin:18px 0 8px">Announcements <span class="muted tiny" id="sp-ann-n"></span></h3><div id="sp-ann"></div>
      <div class="card" style="margin-top:16px"><h3 style="padding:12px 14px 0">On each screen</h3><table class="t">${stRows}</table></div>`;

    // the chart takes the height that is left, so all of it is on the screen without scrolling
    const fitBig = () => {
      const c = $("#big"); if (!c || document.fullscreenElement) return;
      const top = c.getBoundingClientRect().top + window.scrollY, phone = innerWidth <= 760;
      $("#bigcard").style.setProperty("--bigh", Math.round(Math.max(phone ? 320 : 360, Math.min(900, innerHeight - top - 14))) + "px");
    };
    S.fitBig = fitBig; fitBig();
    // Details, Open in, Options: one open at a time; a click outside or Esc closes it
    const openPop = (id) => $$("[data-pop]").forEach((b) => {
      const on = b.dataset.pop === id, pan = $("#pan-" + b.dataset.pop);
      b.setAttribute("aria-expanded", on); pan.hidden = !on; pan.style.left = pan.style.right = "";
      if (on) {                            // never past the edge of the screen
        const w = document.documentElement.clientWidth, x = b.parentNode.getBoundingClientRect();
        pan.style.right = Math.min(0, x.right - Math.max(pan.offsetWidth + 12, Math.min(x.right, w - 12))) + "px";
      }
    });
    const popNow = () => { const b = $('[data-pop][aria-expanded="true"]'); return b ? b.dataset.pop : null; };
    $$("[data-pop]").forEach((b) => (b.onclick = () => openPop(popNow() === b.dataset.pop ? null : b.dataset.pop)));
    S.closePop = (e) => { if (!popNow()) return; if (e.type === "keydown") { if (e.key !== "Escape") return; const b = $('[data-pop="' + popNow() + '"]'); openPop(null); b.focus(); } else if (!e.target.closest(".sp-pop")) openPop(null); };
    if (kept && kept.pop) openPop(kept.pop);

    // notes (kept in this browser)
    $("#notes-btn").onclick = () => {
      const box = $("#notes-box");
      if (box.innerHTML) { box.innerHTML = ""; return; }
      box.innerHTML = `<div class="card editor"><b>Your notes on ${esc(r.s)}</b> <span class="muted tiny">${sync.on ? "saved for " + esc(profiles.current()) + ", on every device" : "saved in this browser only"}</span>
        <textarea id="notes-t" rows="3" style="width:100%;margin-top:6px">${esc(store.get("notes", {})[r.s] || "")}</textarea></div>`;
      $("#notes-t").oninput = (e) => { const all = store.get("notes", {}); if (e.target.value.trim()) all[r.s] = e.target.value; else delete all[r.s]; store.set("notes", all); $("#notes-btn").textContent = all[r.s] ? "Notes ✎" : "Notes"; };
      $("#notes-t").focus();
    };
    if (wi >= 0) {
      const p = $("#walk-p"), n = $("#walk-n");
      if (p) p.onclick = () => go("#/stock/" + encodeURIComponent(walk.syms[wi - 1]));
      if (n) n.onclick = () => go("#/stock/" + encodeURIComponent(walk.syms[wi + 1]));
    }

    // chart. Until its data is here the range and timeframe buttons already answer: the choice is remembered and used below
    let picked = null;                    // a range chosen before the chart is here, whichever timeframe it is on
    const range0 = kept ? kept.range : store.get("bigtf", "D") !== "D" ? "Max" : store.get("bigrange", "12M");
    const early = (sel, key, dflt, attr) => {
      const bs = $$(sel), cur = attr === "r" ? range0 : store.get(key, dflt);
      bs.forEach((b) => {
        b.classList.toggle("on", b.dataset[attr] === (cur === "1Y" ? "12M" : cur));
        b.onclick = () => { store.set(key, b.dataset[attr]); picked = attr === "r" ? b.dataset.r : null; bs.forEach((x) => x.classList.toggle("on", x === b)); };
      });
    };
    early("#rng button", "bigrange", "12M", "r");
    early("#tfm button", "bigtf", "D", "k");
    const boxes = ["bss", "cons", "logs"], ticks = () => Object.fromEntries(boxes.map((k) => [k, $("#" + k).checked]));
    if (kept) boxes.forEach((k) => { $("#" + k).checked = kept[k]; });
    S.view = { sym, get: () => ({ ...(kept || {}), ...(picked || !kept ? { range: picked || range0, bars: 0 } : {}), tfm: store.get("bigtf", "D"), gen: S.R.generated, pop: popNow(), ...ticks() }) };
    const D = await chartOf(sym);
    if (rt !== routeSeq) return;
    const cvRef = { cv: $("#big") };
    const opts = { bars: 252, lines: ((l) => (l.length ? l : ["ema9", "ema21"]))(store.get("biglines", ["ema9", "ema21"]).filter((m) => BIG_MAS.includes(m))), showCons: true, showBases: true };
    const pivotNow = r.f.length ? r.f.reduce((a, f) => (f.M.level >= a.M.level ? f : a)).M.pivot : null;
    let tfm = store.get("bigtf", "D"), d = D;
    const agg = (mode) => {
      const key = "_" + mode;
      if (D[key]) return D[key];
      const out = { dates: [], o: [], h: [], l: [], c: [], v: [], bases: [], marks: {}, hv: {}, cons: [], isIdx: D.isIdx };
      let cur = null;
      const bk = [];                       // daily bar -> weekly / monthly bar
      D.c.forEach((c, i) => {
        const dt = D.dates[i]; if (!dt) { bk.push(Math.max(0, out.c.length - 1)); return; }
        let k = dt.slice(0, 7);
        if (mode === "W") { const x = new Date(dt + "T00:00:00Z"); x.setUTCDate(x.getUTCDate() - ((x.getUTCDay() + 6) % 7)); k = x.toISOString().slice(0, 10); }
        if (cur !== k) { cur = k; out.dates.push(dt); out.o.push(D.o[i]); out.h.push(D.h[i]); out.l.push(D.l[i]); out.c.push(c); out.v.push(D.v[i]); }
        else { const j = out.c.length - 1; out.h[j] = Math.max(out.h[j], D.h[i]); out.l[j] = Math.min(out.l[j], D.l[i]); out.c[j] = c; out.v[j] += D.v[i]; out.dates[j] = dt; }
        bk.push(out.c.length - 1);
      });
      // the daily bases, drawn on the weekly / monthly candles that hold their days
      out.bases = (D.bases || []).map((b) => ({ ...b, a: bk[Math.max(0, Math.min(bk.length - 1, b.a))], b: bk[Math.max(0, Math.min(bk.length - 1, b.b))] }));
      out.bk = bk;
      return (D[key] = out);
    };
    let rsIdx = null;
    const rsLine = async (dd) => {
      if (!rsIdx) { try { const ix = await chartOf("IDX_CRSLDX"); rsIdx = {}; ix.dates.forEach((x, i) => (rsIdx[x] = ix.c[i])); } catch (e) { rsIdx = {}; } }
      return dd.c.map((c, i) => { const b = rsIdx[dd.dates[i]]; return b ? c / b : null; });
    };
    const span = (t) => {
      const N = d.c.length, per = tfm === "W" ? 5 : tfm === "M" ? 21 : 1;
      if (t === "Max") return N;
      if (t === "YTD") { const y = d.dates[N - 1].slice(0, 4); return Math.max(tfm === "D" ? 5 : 2, N - d.dates.findIndex((x) => x && x.startsWith(y))); }
      if (t === "Fit") {
        const open = (D.bases || []).filter((b) => b.forming).map((b) => b.a);
        return open.length && tfm === "D" ? Math.min(N, Math.max(40, Math.round((N - Math.min(...open)) * 1.08))) : Math.min(N, Math.round(252 / per));
      }
      return Math.max(tfm === "D" ? 5 : 4, Math.min(N, Math.round({ "1W": 5, "1M": 21, "3M": 63, "6M": 126, "12M": 252, "18M": 378, "3Y": 756, "5Y": 1260 }[t] / per)));
    };
    let range = store.get("bigrange", "12M");
    if (range === "1Y") range = "12M";
    const draw = () => BChart.draw(cvRef.cv, d, opts);
    const attach = () => {   // a fresh canvas, so listeners bound to the other timeframe's data go away
      const n = cvRef.cv.cloneNode(false); cvRef.cv.replaceWith(n); cvRef.cv = n;
      BChart.attachHover(n, d, opts, $("#ctip"), () => $$("#rng button").forEach((x) => x.classList.toggle("on", false)));
    };
    const setTf = async (k) => {
      tfm = k; store.set("bigtf", k);
      d = k === "D" ? D : agg(k);
      opts.showBases = $("#bss").checked; opts.showCons = k === "D" && $("#cons").checked;
      opts.pivot = pivotNow; opts.mark = null; opts.end = null; opts.hover = null;
      opts.rs = $("#rsl").checked ? await rsLine(d) : null;
      if (rt !== routeSeq) return;
      if (k !== "D") {                       // weekly / monthly open with the whole history on screen
        range = "Max";
      } else {
        range = store.get("bigrange", "12M") === "1Y" ? "12M" : store.get("bigrange", "12M");
      }
      $$("#rng button").forEach((x) => x.classList.toggle("on", x.dataset.r === range));
      opts.bars = span(range);
      $$("#tfm button").forEach((b) => b.classList.toggle("on", b.dataset.k === k));
      attach();
      draw();
    };
    $$("#mas button").forEach((b) => b.classList.toggle("on", opts.lines.includes(b.dataset.m)));
    $$("#rng button").forEach((x) => x.classList.toggle("on", x.dataset.r === range));
    if (store.get("bigrs", false)) $("#rsl").checked = true;
    opts.log = $("#logs").checked;
    await setTf(tfm);
    if (rt !== routeSeq) return;
    const back = picked ? { range: picked } : kept && kept.tfm === tfm ? kept : null;
    const zoomed = back && back.bars && back.gen === S.R.generated;       // (bar numbers only fit the build they came from)
    if (back && (zoomed || back.range)) {
      if (zoomed) { opts.bars = back.bars; opts.end = back.end; opts.mark = back.mark; } else { range = back.range; opts.bars = span(range); }
      $$("#rng button").forEach((x) => x.classList.toggle("on", !zoomed && x.dataset.r === range));
      draw();
    }
    S.view = { sym, get: () => { const on = $("#rng button.on"); return { tfm, range: on ? on.dataset.r : null, bars: on ? 0 : opts.bars, end: opts.end, mark: opts.mark, gen: S.R.generated, pop: popNow(), ...ticks() }; } };
    $$("#rng button").forEach((b) => (b.onclick = () => {
      range = b.dataset.r; opts.bars = span(range); opts.end = null; store.set("bigrange", range);
      $$("#rng button").forEach((x) => x.classList.toggle("on", x === b)); draw();
    }));
    $$("#tfm button").forEach((b) => (b.onclick = () => setTf(b.dataset.k)));
    $$("#navb button").forEach((b) => (b.onclick = () => cvRef.cv._nav && cvRef.cv._nav(b.dataset.n)));
    if (!document.fullscreenEnabled) $("#fs").style.display = "none";      // iPhones have no full screen for a page element
    $("#fs").onclick = () => { const c = $("#bigcard"); (document.fullscreenElement ? document.exitFullscreen() : c.requestFullscreen()).catch(() => {}); };
    document.onfullscreenchange = () => setTimeout(draw, 120);
    $("#bss").onchange = (e) => { opts.showBases = e.target.checked; draw(); };
    $("#cons").onchange = (e) => { opts.showCons = e.target.checked && tfm === "D"; draw(); };
    $("#logs").onchange = (e) => { opts.log = e.target.checked; draw(); };
    $("#rsl").onchange = async (e) => { opts.rs = e.target.checked ? await rsLine(d) : null; store.set("bigrs", e.target.checked); if (rt === routeSeq) draw(); };
    $$("#mas button").forEach((b) => (b.onclick = () => {
      b.classList.toggle("on"); opts.lines = $$("#mas button.on").map((x) => x.dataset.m); store.set("biglines", opts.lines); draw();
    }));
    const wm = wlMeta()[r.s];
    if (wm && wm.d) { opts.addedOn = wm.d; opts.addedAt = wm.c; }
    let annSet = null;
    const annBox = $("#sp-ann"), annN = $("#sp-ann-n"), annChk = $("#anns");
    annChk.checked = store.get("biganns", true);
    annBox.innerHTML = '<p class="muted">Loading announcements…</p>';
    annData().then((all) => {            // a big file: the chart and the tabs don't wait for it
      if (!annBox.isConnected) return;   // the user is already on another page
      const myAnn = all.filter((x) => x.sym === r.s && x.kind !== "bm");
      annN.textContent = myAnn.length ? `${myAnn.length} in the last 45 days, newest first` : "";
      annBox.innerHTML = myAnn.length ? `<div class="card an-card">${myAnn.map(annLine).join("")}</div>` : `<p class="muted">No filings in the last 45 days.</p>`;
      annSet = new Set(myAnn.map((x) => x.t.slice(0, 10)));
      opts.annDates = annChk.checked ? annSet : null;
      draw();
    });
    annChk.onchange = (e) => { store.set("biganns", e.target.checked); opts.annDates = e.target.checked ? annSet : null; draw(); };
    draw();

    // ---------------- tabs under the chart
    const yearAgo = S.R.cal[Math.max(0, S.R.cal.length - 253)];
    const cols = [
      ...r.f.map((f) => ({ kind: "f", x: f, M: f.M, SMx: SM, pivot: f.M.pivot, bo: null, start: f.start })),
      ...r.e.filter((e) => e.num && e.bo >= yearAgo).map((e) => ({ kind: "e", x: e, M: e.M, SMx: e.SMb, pivot: e.pivot, bo: e.bo, start: e.start })),
    ].sort((a, b) => b.x.num - a.x.num);   // newest first, with the same numbers as the labels on the chart
    cols.forEach((c) => (c.no = c.x.num));
    const dmy = (s) => (s ? s.slice(8, 10) + "/" + s.slice(5, 7) + "/" + s.slice(0, 4) : "");
    const BC_ROWS = {
      pivot: ["Pivot (₹)", "The ceiling the stock had to clear — this base's breakout line.", (c) => "₹" + (+c.pivot).toLocaleString("en-IN", { maximumFractionDigits: 2 })],
      bo: ["Breakout date", "The day it closed above that ceiling. A base still forming says so.", (c) => (c.bo ? dmy(c.bo) : "still forming")],
      fits: ["Screens it fits", "VCP, Sky (Blue sky), MYB (Multi-year breakouts), IPO (IPO base). None = the base passes no screen's rules; the On each screen table below says why.", (c) => ((c.x.types || []).length ? esc(c.x.types.join(" + ")) : '<span class="muted">None</span>')],
      mcap: ["Market cap", "Company size in ₹ crore, on the breakout day (today for a forming base).", (c) => crore(c.SMx && c.SMx.mcap)],
      age: ["Base age", "How long it has been pausing (sessions ÷ 5).", (c) => n2(c.M.baseWk, 1).replace(/\.0$/, "") + " wk"],
      depth: ["Base max depth", "The biggest dip inside the base, from the pivot.", (c) => pct(c.M.baseDepth, 2, false)],
      coil: ["Tightening (ATR ratio)", "Average true range in the base's 2nd half ÷ its 1st half. Under 1 = the base is tightening.", (c) => n2(c.M.coil) + "×"],
      dry: ["Volume dry-up", "Volume in the base's 2nd half ÷ 1st half. Under 1 = drying up inside the base.", (c) => n2(c.M.dry) + "×"],
      ud: ["Up/down volume ratio", "Up-day ÷ down-day volume across the base. Above 1 = buyers heavier.", (c) => n2(c.M.ud) + "×"],
      label: ["Base label", "Screens it fits · base number · length.", (c) => esc(c.x.label)],
      level: ["Level", "1 = at the all-time high; 2, 3 … = nested inside a higher base.", (c) => c.M.level ?? "—"],
      overhead: ["Overhead", "Room up to the next pivot above, %.", (c) => pct(c.M.overhead, 1, false)],
      squats: ["Squats", "Days whose high crossed the pivot but closed back under.", (c) => c.M.squats ?? "—"],
      shakeouts: ["Shakeouts", "Dips under the base low that closed back above it.", (c) => c.M.shakeouts ?? "—"],
      tcount: ["Contractions", "Pullbacks inside the base (zigzag).", (c) => c.M.tcount ?? "—"],
      tlast: ["Last contraction", "Depth of the latest pullback, %.", (c) => pct(c.M.tlast, 1, false)],
      dryDepth: ["Dryness depth", "Quietest 3-day volume ÷ the base's median volume.", (c) => n2(c.M.dryDepth)],
      rs: ["RS rating", "RS on the breakout day (today for a forming base).", (c) => (c.SMx && c.SMx.rs) ?? "NA"],
      vx: ["Breakout volume", "Breakout-day volume ÷ the 20-day median.", (c) => (c.kind === "e" && c.x.vx ? n2(c.x.vx, 1) + "×" : "—")],
      peak: ["Peak gain", "Highest high since the breakout, vs the pivot.", (c) => (c.kind === "e" ? pct(c.x.peak, 1) : "—")],
      ext: ["Now vs pivot", "Today's close vs the pivot.", (c) => pct(c.kind === "e" ? c.x.ext : c.M.ext, 1)],
    };
    const BC_DEF = ["pivot", "bo", "fits", "mcap", "age", "depth", "coil", "dry", "ud"];
    const pctNA = (v) => (v === null || v === undefined ? "NA" : pct(v, 2));
    const ret = (s, k) => { const a = (S.market.rets || {})[s]; return a ? a[k] : null; };
    const SMR = {
      mcap: ["Mcap", "Company size in ₹ crore.", (x) => x.SM.mcap, (v) => crore(v)],
      t1: ["1d turnover", "Rupees traded on NSE that day, ₹ crore (BSE for a stock listed only there).", (x) => x.t1, (v) => (v === null || v === undefined ? "NA" : "₹" + n2(v, v < 10 ? 1 : 0) + "cr")],
      turn: ["Median turnover", "Median daily traded value over 20 sessions, ₹ crore.", (x) => x.SM.turn, (v) => (v === null || v === undefined ? "NA" : "₹" + n2(v, v < 10 ? 1 : 0) + "cr")],
      rs: ["RS", "Strength against every listed stock, 1–99. 99 = strongest.", (x) => x.SM.rs, (v) => (v ?? "NA")],
      rsMom: ["RS Δ1m", "Change in the RS rating over a month.", (x) => x.SM.rsMom, (v) => (v ?? "NA")],
      r1w: ["1w gain", "Price change over the last week (5 sessions).", (x) => ret(x.s, 0), pctNA],
      r1m: ["1m gain", "Price change over the last month (21 sessions).", (x) => ret(x.s, 1), pctNA],
      r3m: ["3m gain", "Price change over the last 3 months (63 sessions).", (x) => ret(x.s, 2), pctNA],
      vs50: ["vs 50-MA", "Close vs the 50-day average, %.", (x) => ((x.SM.listedSess ?? 999) >= 50 ? x.SM.vs50 : null), pctNA],
      vs150: ["vs 150-MA", "Close vs the 150-day average, %.", (x) => ((x.SM.listedSess ?? 999) >= 150 ? x.SM.vs150 : null), pctNA],
      vs200: ["vs 200-MA", "Close vs the 200-day average, %.", (x) => ((x.SM.listedSess ?? 999) >= 200 ? x.SM.vs200 : null), pctNA],
      fromHigh: ["From 52w high", "How far under the highest close of the last 52 weeks, %.", (x) => x.SM.fromHigh, (v) => (v === null || v === undefined ? "NA" : n2(v, 2) + "%")],
      aboveLow: ["Above 52w low", "How far above the 52-week low, %.", (x) => x.SM.aboveLow, pctNA],
      fromAth: ["Off ATH", "How far under the all-time high close, %.", (x) => x.SM.fromAth, (v) => (v === null || v === undefined ? "NA" : n2(v, 2) + "%")],
      rv: ["Rel vol", "Today's volume ÷ the 20-day median.", (x) => x.rv, (v) => (v ? n2(v, 1) + "×" : "NA")],
      vol1050: ["Vol 10/50", "10-day ÷ 50-day average volume.", (x) => x.SM.vol1050, (v) => (v ?? "NA")],
      atr1050: ["ATR 10/50", "10-day ÷ 50-day average true range.", (x) => x.SM.atr1050, (v) => (v ?? "NA")],
      ud50: ["U/D vol 50d", "Up-day ÷ down-day volume over 50 sessions.", (x) => x.SM.ud50, (v) => (v ?? "NA")],
      listedWk: ["Weeks listed", "Weeks since listing.", (x) => x.SM.listedWk, (v) => (v ?? "NA")],
    };
    const SM_DEF = ["mcap", "t1", "rs", "r1w", "r1m", "vs50", "vs200", "fromHigh"];
    const univ = () => store.get("sp_univ", "liquid");
    const groupRows = (key) => S.rows.filter((x) => x[key] && x[key] === r[key] && (univ() === "all" || x.SM.liquid || x.s === r.s));
    const median = (a) => { a = a.filter((v) => v !== null && v !== undefined && isFinite(v)).sort((x, y) => x - y); if (!a.length) return null; const m = a.length >> 1; return a.length % 2 ? a[m] : (a[m - 1] + a[m]) / 2; };
    const editRows = (box, all, chosen, keyName, done) => {
      if (box.innerHTML) { box.innerHTML = ""; return; }
      box.innerHTML = `<div class="card editor sp-rows">${Object.entries(all).map(([k, v]) => `<label class="tiny"><input type="checkbox" data-k="${k}" ${chosen.includes(k) ? "checked" : ""}> ${esc(v[0])}</label>`).join("")}
        <button class="btn small" id="rows-def">Default rows</button></div>`;
      $$("input", box).forEach((i) => (i.onchange = () => { const c = $$("input:checked", box).map((x) => x.dataset.k); store.set(keyName, c); done(true); }));
      $("#rows-def", box).onclick = () => { store.del(keyName); done(false); };
    };
    const ordinal = (n) => n + (n % 100 > 10 && n % 100 < 14 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th");
    // ---------------- stage moves: everything that happened to each base in the last 12 months, newest first
    const calIx = (d) => S.R.cal.indexOf(d);
    const calAdd = (d, n) => { const i = calIx(d); return i < 0 ? null : S.R.cal[Math.min(S.R.cal.length - 1, i + n)]; };
    const dm = (s) => (s ? new Date(s + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" }) : "");
    const dmList = (a) => { const t = a.map(dm); return t.length > 1 ? t.slice(0, -1).join(", ") + " and " + t[t.length - 1] : t[0] || ""; };
    function stageMoves() {
      const freshN = S.R.stages.fresh_sessions || 5;
      const now = [], ev = [];
      const bn = (c) => (c.x.num ? `B${c.x.num}` : "");
      cols.forEach((c, i) => {
        const M = c.M, pv = inr(c.pivot);
        if (c.kind === "f") {
          const f = c.x, sq = (f.sq || []), so = (f.so || []);
          now.push({ i, st: "forming", h: `under ${pv}`, b: bn(c),
            s: `${n2(Math.abs(M.ext), 1)}% ${M.ext <= 0 ? "below" : "above"} the pivot`,
            t: `Base from ${dm(f.start)} · ${n2(M.baseWk, 0)} week${Math.round(M.baseWk) === 1 ? "" : "s"} long · ${n2(M.baseDepth, 0)}% deep${sq.length ? ` · tested the pivot ${sq.length} time${sq.length === 1 ? "" : "s"}` : ""}.` });
          if (sq.length) ev.push({ i, d: sq[sq.length - 1], k: "squat", h: "Squat", t: `Went above the ${pv} pivot and closed back under${sq.length > 1 ? ` — ${sq.length} times: ${dmList(sq)}` : ""}.` });
          if (so.length) ev.push({ i, d: so[so.length - 1], k: "shake", h: "Shakeout", t: `Dipped under the base low and closed back above it${so.length > 1 ? ` — ${so.length} times: ${dmList(so)}` : ""}.` });
          if (f.fp) ev.push({ i, d: f.fp[0], k: "fpoke", h: "Failed poke", t: `Closed above the ${inr(f.fp[1])} pivot, then back under it on ${dm(f.fp[2])}. The pivot is now ${pv}.` });
          ev.push({ i, d: f.start, k: "join", h: "New base", t: `A new base under ${pv} — ${n2(M.baseWk, 0)} weeks, ${n2(M.baseDepth, 1)}% deep, ${M.level > 1 ? `level ${M.level} (inside a higher base)` : "starting from the all-time high"}.` });
        } else {
          const e = c.x, off = playedOff(e, rule), played = off && off[0] <= e.since;
          const boLine = `Closed ${inr(e.boc)} above the ${pv} pivot${e.chg != null ? ` (${pct(e.chg, 1)} that day)` : ""}${e.vx ? `, on ${n2(e.vx, 1)}× its median volume` : ""}.`;
          if (played) {
            const pd = calAdd(e.bo, off[0]);
            ev.push({ i, d: pd, k: "played", h: "Played out", t: `${playedWhy(e, rule, off).replace(/^./, (x) => x.toUpperCase())} at ${inr(off[1])} — ${pct((off[1] / e.pivot - 1) * 100, 1)} from the pivot; the best it got was ${pct(e.peak, 1)}.` });
          } else {
            now.push({ i, st: e.since < freshN ? "fresh" : "climbing", h: e.since < freshN ? `over the ${pv} pivot` : `from the ${pv} pivot`, b: bn(c),
              s: `${pct(e.ext, 1)} from the pivot · best ${pct(e.peak, 1)}`, t: `Broke out ${e.since === 0 ? "today" : `${dm(e.bo)}, ${e.since} session${e.since === 1 ? "" : "s"} ago`}.` });
          }
          if (e.since >= freshN && (!played || off[0] >= freshN)) ev.push({ i, d: calAdd(e.bo, freshN), k: "climb", h: "Climbing", t: `Held the breakout past the first ${freshN} sessions.` });
          if (e.fp) ev.push({ i, d: e.bo, k: "fpoke", h: "Back inside", t: `Closed back at or under the ${pv} pivot within 10 sessions of this breakout, without a new high over the base.` });
          ev.push({ i, d: e.bo, k: "bo", h: "Breakout", t: boLine });
          ev.push({ i, d: e.start, k: "join", h: "New base", t: `A new base under ${pv} — ${n2(M.baseWk, 0)} weeks, ${n2(M.baseDepth, 1)}% deep.` });
        }
      });
      const rank = { played: 0, climb: 1, bo: 2, fpoke: 3, squat: 4, shake: 5, join: 6 };
      ev.sort((a, b) => (a.d < b.d ? 1 : a.d > b.d ? -1 : rank[a.k] - rank[b.k]));
      return { now, ev };
    }
    const markCol = async (c) => {
      if (tfm !== "D") await setTf("D");
      const bs = D.bases || [];
      const b = bs.find((b) => Math.abs(b.p - c.pivot) < 0.011 && (c.kind === "f" ? b.forming : !b.forming && D.dates[b.b] === c.bo)) || bs.find((b) => Math.abs(b.p - c.pivot) < 0.011);
      if (!b) return;
      opts.mark = b;
      const len = b.b - b.a + 1, N = D.c.length;
      opts.bars = Math.min(N, Math.max(40, Math.round(len * 1.5) + 20));
      const end = Math.min(N - 1, b.b + Math.round(opts.bars * 0.2));
      opts.end = end >= N - 1 ? null : end;
      $$("#rng button").forEach((x) => x.classList.toggle("on", false));
      draw();
      cvRef.cv.scrollIntoView({ behavior: "smooth", block: "center" });
    };
    const tabs = {
      moves() {
        const { now, ev } = stageMoves();
        const nBo = cols.filter((c) => c.kind === "e").length;
        const el = $("#sp-tab");
        el.innerHTML = `<div class="card sm-moves"><div class="sm-h"><b>${esc(r.n)}</b><div class="muted tiny">Stage moves · the last 12 months</div></div>
          <p class="muted tiny" style="margin:6px 0 10px">${nBo ? `${nBo} breakout${nBo === 1 ? "" : "s"} in the last 12 months.` : "No breakouts in the last 12 months."}</p>
          ${now.map((x) => `<div class="mv-now" data-i="${x.i}"><span class="mv-chev">›</span><div><div><span class="muted tiny">Now</span> <b style="color:var(--${x.st})">${esc(STAGE_NAME[x.st])}</b> · ${esc(x.h)} ${x.b ? `<span class="pill tiny">${esc(x.b)}</span>` : ""}</div><div class="tiny"><b>${esc(x.s)}</b></div><div class="muted tiny">${esc(x.t)}</div></div></div>`).join("")}
          ${!now.length ? `<p class="muted tiny">Nothing live right now: no open base and no breakout still holding.</p>` : ""}
          <div class="mv-list">${ev.map((x) => `<div class="mv-ev" data-i="${x.i}"><div class="mv-d">${esc(dm(x.d))}</div><i class="k ${x.k === "climb" ? "climb" : x.k === "shake" ? "join" : x.k}"></i><div><b>${esc(x.h)}</b> ${cols[x.i].x.num ? `<span class="muted tiny">B${cols[x.i].x.num}</span>` : ""}<div class="tiny">${esc(x.t)}</div></div></div>`).join("")}</div>
          <p class="muted tiny">Tap a line to see that base on the chart. Dates are market days; “played out” follows your played-out rule (${esc(Object.entries(rule).filter(([, v]) => v !== null && v !== undefined && v !== "").map(([k, v]) => ({ below_pivot_pct: `${v}% under the pivot`, below_ma: `under the ${v}-day line`, gain_pct: `+${v}%`, atr_trail_mult: `${v}× ATR trail` }[k] || "")).filter(Boolean).join(", ") || "none")}).</p></div>`;
        $$(".mv-now, .mv-ev", el).forEach((x) => (x.onclick = () => { $$(".mv-now, .mv-ev", el).forEach((y) => y.classList.toggle("sel", y.dataset.i === x.dataset.i)); markCol(cols[+x.dataset.i]); }));
      },
      bc(keepEditor) {
        const chosen = store.get("bc_rows", BC_DEF).filter((k) => BC_ROWS[k]);
        const el = $("#sp-tab");
        const ed = keepEditor ? $("#bc-rows") && $("#bc-rows").innerHTML : "";
        el.innerHTML = `<div class="row sp-tabhead"><button class="btn small" id="bc-edit">Edit rows</button><span style="flex:1"></span><span class="muted tiny">Live and forming bases, and breakouts of the last 12 months</span></div><div id="bc-rows"></div>
          ${cols.length ? `<div class="card sp-bc" style="overflow:auto"><table class="t sp-tbl"><thead><tr><th></th>${cols.map((c, i) => `<th class="num sp-col" data-i="${i}">Base ${c.no}</th>`).join("")}</tr></thead><tbody>
          ${chosen.map((k) => `<tr><td>${esc(BC_ROWS[k][0])} ${info("", BC_ROWS[k][1])}</td>${cols.map((c, i) => `<td class="num sp-col" data-i="${i}">${BC_ROWS[k][2](c)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
          <p class="muted tiny">Tap a base to mark it on the chart. Each base's label reads like <b>VCP+Sky · B3 · 12w</b>: the screens it passes, its base number (B1 = the first breakout of the last 12 months, B2 the next, and so on; bases still open come last) and its length. A label with no screen name, such as <b>B1 · 6w</b>, means that base passes none of the screens' rules — see <b>On each screen</b> below for the reason.</p>` : `<p class="muted">No live or forming bases, and no breakouts in the last 12 months.</p>`}`;
        $("#bc-edit").onclick = () => editRows($("#bc-rows"), BC_ROWS, chosen, "bc_rows", (keep) => { tabs.bc(keep); if (keep) $("#bc-edit").click(); });
        const mark = (c) => {
          const bs = D.bases || [];
          const b = bs.find((b) => Math.abs(b.p - c.pivot) < 0.011 && (c.kind === "f" ? b.forming : !b.forming && D.dates[b.b] === c.bo))
            || bs.find((b) => Math.abs(b.p - c.pivot) < 0.011);
          if (!b) return;
          opts.mark = b;
          const len = b.b - b.a + 1, N = D.c.length;
          opts.bars = Math.min(N, Math.max(40, Math.round(len * 1.5) + 20));
          const end = Math.min(N - 1, b.b + Math.round(opts.bars * 0.2));
          opts.end = end >= N - 1 ? null : end;
          $$("#rng button").forEach((x) => x.classList.toggle("on", false));
          draw();
          cvRef.cv.scrollIntoView({ behavior: "smooth", block: "center" });
        };
        $$(".sp-col", el).forEach((td) => (td.onclick = async () => {
          const c = cols[+td.dataset.i];
          $$(".sp-col", el).forEach((x) => x.classList.toggle("sel", x.dataset.i === td.dataset.i));
          if (tfm !== "D") await setTf("D");
          mark(c);
        }));
      },
      sm(keepEditor) {
        const chosen = store.get("sm_rows", SM_DEF).filter((k) => SMR[k]);
        const gi = groupRows("ind"), gs = groupRows("sec");
        const sortBy = tabs._smSort || null;
        const rank = (grp, k) => {
          const v = SMR[k][2](r); if (v === null || v === undefined) return null;
          const vals = grp.map((x) => SMR[k][2](x)).filter((x) => x !== null && x !== undefined);
          return { r: vals.filter((x) => x > v).length + 1, n: vals.length };
        };
        const frac = (k) => { const g = sortBy === "ind" ? gi : gs; const rk = rank(g, k); return rk ? rk.r / Math.max(1, rk.n) : 9; };
        const rowsK = sortBy ? chosen.slice().sort((a, b) => frac(a) - frac(b)) : chosen;
        const cell = (grp, k) => { const rk = rank(grp, k); const m = median(grp.map((x) => SMR[k][2](x))); return `<td class="num"><div>${rk ? `<b>${rk.r}</b><span class="muted">/${rk.n}</span>` : "—"}</div><div class="muted tiny">${m === null ? "—" : SMR[k][3](k === "rs" || k === "rsMom" ? Math.round(m) : m)}</div></td>`; };
        const liq = univ() === "liquid" ? "liquid " : "";
        $("#sp-tab").innerHTML = `<div class="row sp-tabhead"><button class="btn small" id="sm-edit">Edit rows</button>
          <select id="sp-univ"><option value="liquid" ${univ() === "liquid" ? "selected" : ""}>Liquid universe</option><option value="all" ${univ() === "all" ? "selected" : ""}>All stocks</option></select></div><div id="sm-rows"></div>
          <div class="card" style="overflow:auto"><table class="t sp-tbl"><thead><tr><th></th><th class="num">${esc(r.s)}</th>
            <th class="num sp-sort" data-s="ind" data-tip="${esc(`${r.s}'s rank among the ${gi.length} ${liq}names in ${r.ind || "its industry"} (highest first); under it, the industry's median. Click to order the rows by this rank.`)}">Industry${sortBy === "ind" ? " ↓" : ""}<div class="muted tiny">rank · median</div></th>
            <th class="num sp-sort" data-s="sec" data-tip="${esc(`${r.s}'s rank among the ${gs.length} ${liq}names in ${r.sec || "its sector"} (highest first); under it, the sector's median. Click to order the rows by this rank.`)}">Sector${sortBy === "sec" ? " ↓" : ""}<div class="muted tiny">rank · median</div></th></tr></thead><tbody>
          ${rowsK.map((k) => `<tr><td>${esc(SMR[k][0])} ${info("", SMR[k][1])}</td><td class="num"><b>${SMR[k][3](SMR[k][2](r))}</b></td>${cell(gi, k)}${cell(gs, k)}</tr>`).join("")}</tbody></table></div>
          <p class="muted tiny">A rank like 12/80 reads: 12th highest of the group's 80 ${liq}names. The small figure under it is the group's median. Click Industry or Sector to order the rows by rank.${r.ind ? "" : " This stock has no industry on file."}</p>`;
        $("#sm-edit").onclick = () => editRows($("#sm-rows"), SMR, chosen, "sm_rows", (keep) => { tabs.sm(); if (keep) $("#sm-edit").click(); });
        $("#sp-univ").onchange = (e) => { store.set("sp_univ", e.target.value); tabs.sm(); };
        $$(".sp-sort").forEach((th) => (th.onclick = () => { tabs._smSort = tabs._smSort === th.dataset.s ? null : th.dataset.s; tabs.sm(); }));
      },
      peers() {
        const grp = groupRows("ind").slice().sort((a, b) => (b.SM.rs ?? -1) - (a.SM.rs ?? -1) || (b.SM.mcap || 0) - (a.SM.mcap || 0));
        const me = grp.findIndex((x) => x.s === r.s);
        const all = tabs._peersAll;
        const Q = { pow: ["Powering up", "Strong and gaining"], cool: ["Cooling off", "Strong but losing steam"], turn: ["Turning up", "Weak but improving"], fall: ["Falling back", "Weak and getting weaker"] };
        const item = (x, i) => { const q = quadrant(x.SM.rs, x.SM.rsMom); return `<a class="sp-peer ${x.s === r.s ? "me" : ""}" href="#/stock/${encodeURIComponent(x.s)}"><span class="muted">#${i + 1}</span><span class="nm"><b>${esc(x.n)}</b> <span class="muted tiny">${esc(x.s)}</span></span><span>RS ${x.SM.rs ?? "—"}</span>${q ? `<span class="pill ${q === "pow" ? "green" : q === "fall" ? "red" : ""}" data-tip="${esc(Q[q][1])}">${Q[q][0]}</span>` : "<span></span>"}<span class="${cls(x.chg)} tiny">${pct(x.chg, 2)}</span></a>`; };
        const shown = all ? grp.map(item) : [...grp.slice(0, 10).map(item), ...(me >= 10 ? [`<div class="muted" style="padding:2px 12px">···</div>`, item(grp[me], me)] : [])];
        $("#sp-tab").innerHTML = r.ind ? `<div class="row sp-tabhead"><b>${esc(r.ind)}</b><select id="sp-univ"><option value="liquid" ${univ() === "liquid" ? "selected" : ""}>Liquid universe</option><option value="all" ${univ() === "all" ? "selected" : ""}>All stocks</option></select></div>
          <div class="card sp-peers">${shown.join("")}</div>
          ${grp.length > 10 ? `<button class="btn small" id="peers-all" style="margin-top:8px">${all ? "Show top 10" : `See all ${grp.length} in ${esc(r.ind)} ›`}</button>` : ""}
          <p class="muted tiny">${esc(r.n)} is ${ordinal(me + 1)} of ${grp.length} in ${esc(r.ind)}${univ() === "liquid" ? ", liquid names only" : ""}, ranked by RS rating.</p>`
          : `<p class="muted">No industry on file for this stock.</p>`;
        const pa = $("#peers-all"); if (pa) pa.onclick = () => { tabs._peersAll = !tabs._peersAll; tabs.peers(); };
        const u = $("#sp-univ"); if (u) u.onchange = (e) => { store.set("sp_univ", e.target.value); tabs.peers(); };
      },
    };
    const showTab = (k) => { if (!tabs[k]) k = "bc"; store.set("sp_tab", k); $$("#sp-tabs button").forEach((b) => b.classList.toggle("on", b.dataset.t === k)); tabs[k](); };
    $$("#sp-tabs button").forEach((b) => (b.onclick = () => showTab(b.dataset.t)));
    showTab(store.get("sp_tab", "moves"));
  }
  // ------------------------------------------------------------------ MARKET
  async function marketPage(tab, q) {
    const rt = routeSeq;
    if (!S.market) S.market = await getJSON("data/market.json");
    if (rt !== routeSeq) return;          // the user moved on while this loaded: never draw over the page they're on now
    const tabs = [["breadth", "Breadth"], ["rotation", "Rotation"], ["strength", "Strength map"], ["indices", "Indices"], ["compare", "Compare"]];
    tab = tab || "breadth";
    app().innerHTML = `<h1>Market</h1><div class="tabs">${tabs.map(([k, t]) => `<a class="tab ${k === tab ? "on" : ""}" href="#/market/${k}">${t}</a>`).join("")}</div><div id="mk"></div>`;
    const el = $("#mk");
    if (tab === "breadth") return breadthTab(el);
    if (tab === "rotation") return rotationTab(el);
    if (tab === "strength") return strengthTab(el);
    if (tab === "indices") return indicesTab(el);
    if (tab === "compare") return compareTab(el, q);
  }

  async function breadthTab(el) {
    if (!S.breadth) S.breadth = await getJSON("data/breadth.json");
    if (!el.isConnected) return;
    const B = S.breadth;
    const tf = store.get("btf", 252);
    const N = B.dates.length;
    const i0 = tf === 0 ? 0 : Math.max(0, N - tf);
    const xs = B.dates.slice(i0);
    const s = (k) => (B.series[k] || []).slice(i0);
    const last = (k, back = 0) => { const a = B.series[k] || []; return a[a.length - 1 - back]; };
    const sumRows = [["n", "Stocks in the universe"], ["up", "% up today"], ["sma20", "% above 20-day"], ["sma50", "% above 50-day"], ["sma200", "% above 200-day"], ["uptrend", "% in confirmed uptrend"], ["tt", "% on trend template"], ["nh", "New 52-week highs"], ["nl", "New 52-week lows"], ["ath5", "% within 5% of ATH"], ["bo", "Base breakouts"], ["sq", "Squats"]];
    el.innerHTML = `<div class="row" style="margin-bottom:10px"><div class="seg" id="tf">${[[21, "1M"], [63, "3M"], [126, "6M"], [252, "1Y"], [504, "2Y"], [1260, "5Y"], [0, "Max"]].map(([v, t]) => `<button data-v="${v}" class="${v === tf ? "on" : ""}">${t}</button>`).join("")}</div>
      <span class="muted tiny">Universe: every stock with price ≥ ₹${S.R.universe.min_price} and median turnover ≥ ₹${S.R.universe.min_turnover_cr} cr. Each day's numbers use only that day's data.</span></div>
      <div class="card" style="margin-bottom:14px;overflow:auto"><table class="t"><tr><th></th><th class="num">Today</th><th class="num">1 week ago</th><th class="num">1 month ago</th><th class="num">3 months ago</th></tr>
        ${sumRows.map(([k, t]) => `<tr><td>${t}</td>${[0, 5, 21, 63].map((b) => `<td class="num">${last(k, b) == null ? "—" : t[0] === "%" ? n2(last(k, b), 1) + "%" : last(k, b).toLocaleString("en-IN")}</td>`).join("")}</tr>`).join("")}</table></div>
      <div class="mgrid">
        <div class="card mcard"><h3>% of stocks above their moving averages <select id="ma-set"><option value="sma">SMA 10/20/50/200</option><option value="sma2">SMA 100/150/200</option><option value="ema">EMA 10/21/50/200</option></select></h3><canvas id="c-ma"></canvas></div>
        <div class="card mcard"><h3>Nifty 500 vs % in confirmed uptrend${info("", "Confirmed uptrend: close above the 150 and 200-day SMAs with the 150 above the 200.")}</h3><canvas id="c-up"></canvas></div>
        <div class="card mcard"><h3>Net new 52-week highs</h3><canvas id="c-nnh"></canvas></div>
        <div class="card mcard"><h3>New highs and new lows</h3><canvas id="c-hl"></canvas></div>
        <div class="card mcard"><h3>% within <select id="ath-x">${[0, 1, 2, 3, 5, 10, 15, 25].map((x) => `<option value="${x}" ${x === 5 ? "selected" : ""}>${x}%</option>`).join("")}</select> of the all-time high</h3><canvas id="c-ath"></canvas></div>
        <div class="card mcard"><h3>Base breakouts and squats (5-day total)</h3><canvas id="c-bo"></canvas></div>
        <div class="card mcard"><h3>12-month range: % in the top / bottom quarter</h3><canvas id="c-rng"></canvas></div>
        <div class="card mcard"><h3>% of stocks up / down each day (10-day average)</h3><canvas id="c-ud"></canvas></div>
      </div>`;
    const avg = (a, n) => a.map((_, i) => { if (i < n - 1) return null; let s2 = 0; for (let j = i - n + 1; j <= i; j++) s2 += a[j] || 0; return +(s2 / n).toFixed(1); });
    const sum = (a, n) => a.map((_, i) => { let s2 = 0; for (let j = Math.max(0, i - n + 1); j <= i; j++) s2 += a[j] || 0; return s2; });
    const C = ["var(--ma1)", "var(--up)", "var(--squat)", "var(--down)"].map((v) => getComputedStyle(document.documentElement).getPropertyValue(v.slice(4, -1)).trim());
    const drawMA = () => {
      const set = $("#ma-set").value;
      const keys = set === "sma" ? ["sma10", "sma20", "sma50", "sma200"] : set === "sma2" ? ["sma100", "sma150", "sma200"] : ["ema10", "ema21", "ema50", "ema200"];
      BChart.lines($("#c-ma"), xs, keys.map((k, i) => ({ name: k.toUpperCase(), v: s(k), color: C[i % 4] })), { min: 0, max: 100, fmt: (t) => t + "%" });
    };
    drawMA();
    $("#ma-set").onchange = drawMA;
    const n5 = s("n500");
    BChart.lines($("#c-up"), xs, [{ name: "% confirmed uptrend", v: s("uptrend"), color: C[1] }, { name: "Nifty 500 (scaled)", v: scaleTo(n5, s("uptrend")), color: C[0], width: 1 }], { fmt: (t) => t + "%" });
    BChart.lines($("#c-nnh"), xs, [{ name: "Net new highs", v: s("nnh"), color: C[0], bars: true }], { zero: 0 });
    BChart.lines($("#c-hl"), xs, [{ name: "New highs", v: s("nh"), color: C[1] }, { name: "New lows", v: s("nl"), color: C[3] }], { min: 0 });
    const drawAth = () => BChart.lines($("#c-ath"), xs, [{ name: "% within " + $("#ath-x").value + "% of ATH", v: s("ath" + $("#ath-x").value), color: C[1] }], { min: 0, fmt: (t) => t + "%" });
    drawAth(); $("#ath-x").onchange = drawAth;
    BChart.lines($("#c-bo"), xs, [{ name: "Breakouts", v: sum(s("bo"), 5), color: C[1] }, { name: "Squats", v: sum(s("sq"), 5), color: C[2] }], { min: 0 });
    BChart.lines($("#c-rng"), xs, [{ name: "Top quarter", v: s("rngTop"), color: C[1] }, { name: "Bottom quarter", v: s("rngBot"), color: C[3] }], { min: 0, fmt: (t) => t + "%" });
    BChart.lines($("#c-ud"), xs, [{ name: "% up", v: avg(s("up"), 10), color: C[1] }, { name: "% down", v: avg(s("down"), 10), color: C[3] }], { fmt: (t) => t + "%" });
    $$("#tf button").forEach((b) => (b.onclick = () => { store.set("btf", +b.dataset.v); breadthTab(el); }));
  }
  function scaleTo(a, ref) {
    const av = a.filter((x) => x !== null && x !== undefined), rv = ref.filter((x) => x !== null && x !== undefined);
    if (!av.length || !rv.length) return a;
    const amin = Math.min(...av), amax = Math.max(...av), rmin = Math.min(...rv), rmax = Math.max(...rv);
    return a.map((x) => (x === null || x === undefined ? null : rmin + (x - amin) / ((amax - amin) || 1) * (rmax - rmin)));
  }

  function rotationTab(el) {
    const by = store.get("rot_by", "industries");
    const minN = store.get("rot_min", 5);
    const groups = (S.market[by] || []).filter((g) => g.n >= minN && g.rs !== null && g.rsMom !== null);
    el.innerHTML = `<div class="row" style="margin-bottom:10px"><div class="seg" id="rot-by">${[["sectors", "Sectors"], ["industries", "Industries"], ["nse_industries", "NSE industries"]].map(([k, t]) => `<button data-k="${k}" class="${k === by ? "on" : ""}">${t}</button>`).join("")}</div>
      <label class="tiny">Min stocks in group <input type="number" id="rot-min" value="${minN}" min="1" style="width:60px"></label>
      <span class="muted tiny">x = the group's median RS rating, y = its median RS change over a month. Top-right = leading and getting stronger.</span></div>
      <div class="card mcard tall"><canvas id="rot"></canvas></div><div id="rot-tbl" style="margin-top:14px"></div><div id="rot-members"></div>`;
    const color = (g) => ({ pow: "#16a34a", turn: "#2563eb", cool: "#d97706", fall: "#dc2626" })[quadrant(g.rs, g.rsMom)];
    BChart.scatter($("#rot"), groups.map((g) => ({ x: g.rs, y: g.rsMom, label: g.g, color: color(g), r: Math.min(10, 3 + Math.sqrt(g.n)) })), { xmin: 1, xmax: 99, ysym: true, xsplit: 50 });
    sortableTable($("#rot-tbl"), [["g", "Group"], ["n", "Stocks"], ["rs", "Median RS"], ["rsMom", "RS Δ1m"], ["chg", "Median 1d %"], ["q", "Quadrant"]],
      groups.map((g) => ({ g: g.g, n: g.n, rs: g.rs, rsMom: g.rsMom, chg: g.chg, q: { pow: "Powering up", turn: "Turning up", cool: "Cooling off", fall: "Falling back" }[quadrant(g.rs, g.rsMom)] })),
      (k, v) => (k === "g" ? `<a href="javascript:void 0" data-g="${esc(v)}">${esc(v)}</a>` : k === "chg" ? `<span class="${cls(v)}">${pct(v, 2)}</span>` : esc(v ?? "—")), "", "rs");
    el.onclick = (e) => {
      const a = e.target.closest("[data-g]");
      if (!a) return;
      const g = groups.find((x) => x.g === a.dataset.g);
      $("#rot-members").innerHTML = `<h2>${esc(g.g)}</h2><div id="rm"></div>`;
      sortableTable($("#rm"), [["s", "Stock"], ["n", "Name"], ["rs", "RS"], ["rsMom", "ΔRS"], ["chg", "1d %"], ["vs200", "vs 200D"]],
        g.members.map((s2) => S.bySym[s2]).filter(Boolean).map((r) => ({ s: r.s, n: r.n, rs: r.SM.rs, rsMom: r.SM.rsMom, chg: r.chg, vs200: r.SM.vs200 })),
        (k, v) => (k === "s" ? `<a href="#/stock/${encodeURIComponent(v)}">${esc(v)}</a>` : k === "chg" || k === "vs200" ? `<span class="${cls(v)}">${pct(v)}</span>` : esc(v ?? "—")), "", "rs");
      $("#rot-members").scrollIntoView({ behavior: "smooth" });
    };
    $$("#rot-by button").forEach((b) => (b.onclick = () => { store.set("rot_by", b.dataset.k); rotationTab(el); }));
    $("#rot-min").onchange = (e) => { store.set("rot_min", +e.target.value || 1); rotationTab(el); };
  }

  function strengthTab(el) {
    const sec = store.get("str_sec", "");
    const sectors = Array.from(new Set(S.rows.map((r) => r.sec).filter(Boolean))).sort();
    const onlyWl = store.get("str_wl", false);
    const pts = S.rows.filter((r) => (onlyWl ? wl().includes(r.s) : r.SM.liquid) && r.SM.rs !== null && r.SM.rsMom !== null && (!sec || r.sec === sec));
    el.innerHTML = `<div class="row" style="margin-bottom:10px"><label>Sector <select id="str-sec"><option value="">All</option>${sectors.map((s) => `<option ${s === sec ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></label>
      <label class="tiny"><input type="checkbox" id="str-wl" ${onlyWl ? "checked" : ""}> My watchlist only</label>
      <span class="muted tiny">${onlyWl ? "Your watchlist" : "Every liquid stock"}: RS rating (across) vs its change over the last month (up). Top right = strong and getting stronger. Click a dot to open the stock.</span></div>
      <div class="card mcard tall"><canvas id="str"></canvas></div>
      <div class="stats" style="margin-top:14px">${["pow", "turn", "cool", "fall"].map((qd) => `<div class="card stat"><b>${pts.filter((r) => quadrant(r.SM.rs, r.SM.rsMom) === qd).length}</b><span>${{ pow: "Powering up", turn: "Turning up", cool: "Cooling off", fall: "Falling back" }[qd]}</span></div>`).join("")}</div>`;
    const col = { pow: "#16a34a", turn: "#2563eb", cool: "#d97706", fall: "#dc2626" };
    const cv = $("#str");
    const top = new Set(onlyWl ? pts.map((r) => r.s) : pts.slice().sort((a, b) => b.SM.rsMom - a.SM.rsMom).slice(0, 25).map((r) => r.s));
    BChart.scatter(cv, pts.map((r) => ({ x: r.SM.rs, y: r.SM.rsMom, label: top.has(r.s) ? r.s : "", color: col[quadrant(r.SM.rs, r.SM.rsMom)], r: 2.5, sym: r.s })), { xmin: 1, xmax: 99, ysym: true });
    cv.onclick = (e) => {
      const g = cv._sc; if (!g) return;
      const rc = cv.getBoundingClientRect();
      let best = null, bd = 64;
      for (const p of g.pts) { const dx = g.tx(p.x) - (e.clientX - rc.left), dy = g.ty(p.y) - (e.clientY - rc.top); const dd = dx * dx + dy * dy; if (dd < bd) { bd = dd; best = p; } }
      if (best) go("#/stock/" + encodeURIComponent(best.sym));
    };
    $("#str-sec").onchange = (e) => { store.set("str_sec", e.target.value); strengthTab(el); };
    $("#str-wl").onchange = (e) => { store.set("str_wl", e.target.checked); strengthTab(el); };
  }

  function indicesTab(el) {
    const rows = (S.market.indices || []).map((x) => ({ name: x.name, tk: x.tk, c: x.c, r1d: x.r1d, r1w: x.r1w, r1m: x.r1m, r3m: x.r3m, r6m: x.r6m, r1y: x.r1y, rytd: x.rytd, rs: x.rs, rsMom: x.rsMom, vs50: x.vs50, vs200: x.vs200, fromHigh: x.fromHigh }));
    el.innerHTML = `<p class="ix-asof"><b>Prices as of the ${esc(dFull(S.market.asof || S.R.asof))} close</b> <span class="muted">· last updated ${esc(updatedAt())}</span></p>
      <p class="muted">Every NSE index we track, plus BSE Sensex and India VIX. RS = the index's weighted 3/6/9/12-month return ranked against all stocks. Click a name for its chart.</p><div id="ix-tbl"></div><div id="ix-chart"></div>`;
    sortableTable($("#ix-tbl"), [["name", "Index"], ["c", "Close"], ["r1d", "1D"], ["r1w", "1W"], ["r1m", "1M"], ["r3m", "3M"], ["r6m", "6M"], ["r1y", "1Y"], ["rytd", "YTD"], ["rs", "RS"], ["rsMom", "ΔRS"], ["vs50", "vs 50D"], ["vs200", "vs 200D"], ["fromHigh", "Off 52w high"]],
      rows, (k, v, row) => k === "name" ? `<a href="javascript:void 0" data-tk="${esc(row.tk)}">${esc(v)}</a>` : k === "c" ? n2(v) : k === "rs" || k === "rsMom" ? esc(v ?? "—") : k === "fromHigh" ? pct(-v) : `<span class="${cls(v)}">${pct(v)}</span>`, "heat", "r1m");
    el.onclick = async (e) => {
      const a = e.target.closest("[data-tk]");
      if (!a) return;
      const tk = a.dataset.tk;
      const name = tk.replace("^", "IDX_").replace(/\./g, "_").replace(/&/g, "and");
      const d = await chartOf(name);
      if (!el.isConnected) return;
      $("#ix-chart").innerHTML = `<h2>${esc(a.textContent)}</h2><div class="card bigchart"><div class="chart-tip" id="ictip"></div><canvas id="ixc"></canvas></div>`;
      const opts = { bars: 252, lines: ["sma50", "sma200"] };
      BChart.draw($("#ixc"), d, opts); BChart.attachHover($("#ixc"), d, opts, $("#ictip"));
      $("#ix-chart").scrollIntoView({ behavior: "smooth" });
    };
  }

  async function compareTab(el, q) {
    const syms = (q.get("s") || store.get("cmp", "IDX_CRSLDX,RELIANCE,HDFCBANK")).split(",").map((s) => s.trim().toUpperCase()).filter(Boolean);
    const per = +(q.get("p") || store.get("cmp_p", 252));
    el.innerHTML = `<div class="row" style="margin-bottom:10px"><input type="text" id="cmp-in" style="width:420px" value="${esc(syms.join(", "))}" placeholder="Symbols, comma separated (indices: IDX_NSEI, IDX_CRSLDX …)">
      <div class="seg" id="cmp-p">${[[21, "1M"], [63, "3M"], [126, "6M"], [252, "1Y"], [520, "2Y"]].map(([v, t]) => `<button data-v="${v}" class="${v === per ? "on" : ""}">${t}</button>`).join("")}</div>
      <button class="btn primary" id="cmp-go">Compare</button></div>
      <div class="card mcard tall"><canvas id="cmp"></canvas></div><p class="muted tiny">Returns rebased to 0% at the start of the period.</p>`;
    const colors = ["#2563eb", "#16a34a", "#d97706", "#db2777", "#7c3aed", "#0d9488", "#dc2626", "#64748b"];
    const series = [];
    let xs = null;
    for (const [i, s] of syms.entries()) {
      try {
        const d = await chartOf(s);
        const n = Math.min(per, d.c.length - 1);
        const base = d.c[d.c.length - 1 - n];
        const v = d.c.slice(-n - 1).map((x) => +((x / base - 1) * 100).toFixed(2));
        if (!xs || v.length > xs.length) xs = d.dates.slice(-n - 1);
        series.push({ name: s, v, color: colors[i % colors.length] });
      } catch (e) { /* unknown symbol */ }
    }
    if (!el.isConnected) return;
    const L = xs ? xs.length : 0;
    series.forEach((s) => { while (s.v.length < L) s.v.unshift(null); });
    if (xs) BChart.lines($("#cmp"), xs, series, { zero: 0, fmt: (t) => t + "%" });
    const run = () => { const v = $("#cmp-in").value.replace(/\s/g, ""); store.set("cmp", v); go(`#/market/compare?s=${encodeURIComponent(v)}&p=${per}`); };
    $("#cmp-go").onclick = run;
    $$("#cmp-p button").forEach((b) => (b.onclick = () => { store.set("cmp_p", +b.dataset.v); go(`#/market/compare?s=${encodeURIComponent(syms.join(","))}&p=${b.dataset.v}`); }));
  }

  // ------------------------------------------------------------------ WATCHLIST
  // health of the whole watchlist at the last close, and what changed for its stocks that day
  function wlSummary(el, w) {
    const rs = w.map((s) => S.bySym[s]).filter(Boolean);
    const N = rs.length;
    if (!N) { el.innerHTML = ""; return; }
    const has = (r, k, n) => (r.SM.listedSess ?? 999) >= n && r.SM[k] !== null && r.SM[k] !== undefined;
    const tiles = [
      ["Relative strength", "Average RS rating of your stocks (1–99; 50 = middle of the market). The small figure is its change over the last month.", null, (() => { const a = rs.filter((r) => r.SM.rs != null); const m = a.length ? a.reduce((t, r) => t + r.SM.rs, 0) / a.length : null; const dm = a.filter((r) => r.SM.rsMom != null); const mm = dm.length ? dm.reduce((t, r) => t + r.SM.rsMom, 0) / dm.length : null; return [m === null ? "—" : Math.round(m), mm === null ? "" : `${mm >= 0 ? "+" : ""}${n2(mm, 1)} in a month`, mm]; })()],
      ["Above the 50-day", "Closed above their 50-day moving average.", rs.filter((r) => has(r, "vs50", 50) && r.SM.vs50 > 0)],
      ["Above the 200-day", "Closed above their 200-day moving average.", rs.filter((r) => has(r, "vs200", 200) && r.SM.vs200 > 0)],
      ["Confirmed uptrend", "Pass the strict trend template: price over the 50, 150 and 200-day lines, the lines stacked in order with the 200-day rising, at least 30% above the 52-week low, within 25% of the high, and RS 70 or more. (The Market page counts an easier rule under this name.)", rs.filter((r) => r.SM.tt)],
      ["Within 10% of the high", "Closed within 10% of their 52-week high.", rs.filter((r) => r.SM.fromHigh != null && r.SM.fromHigh <= 10)],
      ["Up at the last close", "Closed higher than the session before.", rs.filter((r) => r.chg > 0)],
    ];
    const latest = S.R.asof;
    const evs = allAlerts().filter((a) => a.d === latest && w.includes(a.s));
    const movers = rs.filter((r) => Math.abs(r.chg || 0) >= 5 || (r.rv || 0) >= 2.5).sort((a, b) => Math.abs(b.chg) - Math.abs(a.chg));
    el.innerHTML = `<div class="wl-tiles">${tiles.map(([t, tip, list, own]) => {
        if (own) return `<div class="card wl-tile" data-tip="${esc(tip)}"><div class="muted tiny">${esc(t)}</div><b>${own[0]}</b><div class="tiny ${cls(own[2])}">${esc(own[1])}</div></div>`;
        const p = Math.round((list.length / N) * 100);
        return `<div class="card wl-tile" data-tip="${esc(tip + " " + (list.length ? list.map((r) => r.s).join(", ") : ""))}"><div class="muted tiny">${esc(t)}</div><b>${list.length}<span class="muted" style="font-weight:400;font-size:13px"> of ${N}</span></b><div class="wl-bar"><i style="width:${p}%"></i></div><div class="muted tiny">${p}%</div></div>`;
      }).join("")}</div>
      <div class="card wl-chg"><b>What changed since the last close</b> <span class="muted tiny">${esc(new Date(latest + "T00:00:00").toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" }))}</span>
        ${evs.length || movers.length ? `<div class="wl-chg-l">${evs.map((a) => `<div><i class="k ${esc(a.k)}"></i><a href="#/stock/${encodeURIComponent(a.s)}"><b>${esc(a.s)}</b></a> ${esc(a.t)} <span class="muted tiny">${a.screens.map(esc).join(" · ")}</span></div>`).join("")}
          ${movers.map((r) => `<div><i class="k ${r.chg >= 0 ? "bo" : "played"}"></i><a href="#/stock/${encodeURIComponent(r.s)}"><b>${esc(r.s)}</b></a> moved <span class="${cls(r.chg)}">${pct(r.chg, 1)}</span> to ${inr(r.c)}${(r.rv || 0) >= 1.5 ? ` on ${n2(r.rv, 1)}× its median volume` : ""}.</div>`).join("")}</div>`
        : `<p class="muted tiny">No stage changes, and no moves of 5% or more, for your stocks at the last close.</p>`}</div>`;
  }

  // one chart card for any stock: its live screen stage if it has one, else its open base, else a plain chart
  function stockCard(r, scr, rule) {
    let x = null, scName = null, sc = null;
    for (const [k, v] of Object.entries(scr)) { const st = stageOf(r, v, rule); if (st.length) { x = st[0]; scName = k; sc = v; break; } }
    if (!x) {
      const f = r.f[0];
      if (f) { x = { stage: "forming", base: f, M: f.M }; sc = { abbr: null }; scName = ""; }
    }
    if (x) return cardHTML({ r, ...x }, scName, sc);
    return `<div class="card scard"><div class="hd"><div>${star(r.s)} <a class="sym" href="#/stock/${encodeURIComponent(r.s)}">${esc(r.s)}</a><div class="nm">${esc(r.n)}</div></div>${pxHTML(r)}</div><canvas data-chart="${esc(r.s)}"></canvas><p class="muted tiny">No open base right now: at a new high, or the newest rest is younger than two weeks.</p><div class="tags">${factsHTML(r)}</div></div>`;
  }

  function watchlistPage() {
    const w = wl();
    const rule = playedRule();
    const scr = allScreens();
    app().innerHTML = `<h1>Watchlist</h1><p class="muted">${sync.on ? `Saved for <b>${esc(profiles.current())}</b> on your GitHub — the same on every device.` : "Saved in this browser only."} Star any stock to add it; the day you add it and its close that day are remembered.</p>
      <div id="wl-sum"></div><div id="wl-tbl"></div><h2 style="margin-top:20px">Strength map <span class="muted tiny" style="font-weight:400">your stocks: RS rating (across) vs its change over the last month (up)</span></h2><div class="card mcard tall" id="wl-mapbox"><canvas id="wl-map"></canvas></div>
      <h2 style="margin-top:20px">Cards</h2><div class="cards" id="cards"></div>`;
    if (!w.length) { $("#cards").outerHTML = `<p class="muted">Your watchlist is empty.</p>`; $("#wl-mapbox").style.display = "none"; return; }
    const meta = wlMeta();
    wlSummary($("#wl-sum"), w);
    const trs = w.map((sym) => S.bySym[sym]).filter(Boolean).map((r) => { const m = meta[r.s] || {}; const lq = liveQ(r.s); const now = lq ? lq[3] : r.c; return { s: r.s, n: r.n, added: m.d || "", at: m.c ?? null, c: now, since: m.c ? (now / m.c - 1) * 100 : null, rs: r.SM.rs, chg: lq ? lq[5] : liveOn() ? null : r.chg }; });   // no trade seen today: never yesterday's move under "Today"
    sortableTable($("#wl-tbl"), [["s", "Stock"], ["n", "Name"], ["added", "Added on"], ["at", "Close then"], ["c", liveOn() ? `Now (${S.live.t.slice(11)})` : "Close now"], ["since", "Since added"], ["chg", liveOn() ? "Today" : "1D"], ["rs", "RS"]], trs,
      (k, v) => (k === "s" ? `${star(v)} <a href="#/stock/${encodeURIComponent(v)}">${esc(v)}</a>` : k === "added" ? (v ? esc(new Date(v + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" })) : '<span class="muted" title="Added before dates were recorded">—</span>') : k === "at" || k === "c" ? (v === null ? "—" : n2(v)) : k === "since" || k === "chg" ? `<span class="${cls(v)}">${v === null ? "—" : pct(v)}</span>` : esc(v ?? "—")), "", "added");
    const pts = w.map((sym) => S.bySym[sym]).filter((r) => r && r.SM.rs !== null && r.SM.rsMom !== null);
    const colQ = { pow: "#1a8a4a", turn: "#2563eb", cool: "#d99200", fall: "#d2392f" };
    if (pts.length) {
      const cv = $("#wl-map");
      BChart.scatter(cv, pts.map((r) => ({ x: r.SM.rs, y: r.SM.rsMom, label: r.s, color: colQ[quadrant(r.SM.rs, r.SM.rsMom)], r: 4, sym: r.s })), { xmin: 1, xmax: 99, ysym: true, xsplit: 50 });
      cv.onclick = (e) => { const g = cv._sc; if (!g) return; const rc = cv.getBoundingClientRect(); let best = null, bd = 100; for (const p of g.pts) { const dx = g.tx(p.x) - (e.clientX - rc.left), dy = g.ty(p.y) - (e.clientY - rc.top); const dd = dx * dx + dy * dy; if (dd < bd) { bd = dd; best = p; } } if (best) go("#/stock/" + encodeURIComponent(best.sym)); };
    } else $("#wl-mapbox").innerHTML = '<p class="muted" style="padding:12px">None of your stocks has an RS rating yet (it needs about a year of trading).</p>';
    $("#cards").innerHTML = w.map((sym) => S.bySym[sym]).filter(Boolean).map((r) => stockCard(r, scr, rule)).join("");
    observeCharts(app(), (sym) => { const r = S.bySym[sym]; return r && r.f[0] ? r.f[0].M.pivot : null; });
  }

  // ------------------------------------------------------------------ BACKTEST
  async function backtestPage(q) {
    const rt = routeSeq;
    const presets = Object.entries(S.R.screens);
    const slug = q.get("s") || presets[0][1].slug;
    const entry = presets.find(([, v]) => v.slug === slug) || presets[0];
    app().innerHTML = `<h1>Backtest</h1><div class="tabs">${presets.map(([k, v]) => `<a class="tab ${v.slug === entry[1].slug ? "on" : ""}" href="#/backtest?s=${v.slug}">${esc(k)}</a>`).join("")}</div><div id="bt" class="loading">Loading ${esc(entry[0])} breakouts since ${esc(S.R.screens[entry[0]] ? "" : "")}…</div>`;
    let Fd = S.bt[slug];
    try {
      if (!Fd) { Fd = await getJSON(`data/backtest/${slug}.json`); S.bt[slug] = Fd; }
    } catch (e) {
      if (rt !== routeSeq) return;
      $("#bt").outerHTML = `<p class="muted">The backtest files are built by the monthly run (<code>python -m scanner.run --backtest yes</code>). Not available yet.</p>`;
      return;
    }
    if (rt !== routeSeq) return;
    const D = Fd.defaults;
    const saved = store.get("bt_opts", {});
    const o = { ...D, chase_pct: null, be_pct: null, target_pct: null, hold_sessions: null, squat_exit: false, from: Fd.dates[Fd.dates_from], to: "", ...saved };
    const sel = (id, opts, v) => `<select id="${id}">${opts.map(([val, t]) => `<option value="${val}" ${String(val) === String(v ?? "") ? "selected" : ""}>${t}</option>`).join("")}</select>`;
    $("#bt").outerHTML = `<div class="bt-grid"><form class="card bt-form" id="btf" onsubmit="return false">
      <label>Entry ${sel("o-entry", [["breakout", "As it breaks out (at the pivot)"], ["next_open", "Next morning's open after a close above"]], o.entry)}</label>
      <label>Chase limit — skip entries more than X% above the pivot ${sel("o-chase", [["", "No limit"], [1, "1%"], [2, "2%"], [3, "3%"], [5, "5%"], [10, "10%"]], o.chase_pct)}</label>
      <label>Stop loss below entry ${sel("o-stop", [["", "No stop"]].concat(Fd.stops.map((s) => [s, s + "%"])), o.stop_pct)}</label>
      <label>Sell on a close below ${sel("o-line", [["", "No line exit"]].concat(Fd.lines.map((l) => [l, l.toUpperCase().replace(/(\D+)(\d+)/, "$1 $2")])), o.line)}</label>
      <label>…sell at ${sel("o-lx", [["next_open", "the next open"], ["close", "that close"]], o.line_exit)}</label>
      <label>Break-even stop after a close up ${sel("o-be", [["", "Off"]].concat(Fd.be.map((b) => [b, b + "%"])), o.be_pct)}</label>
      <label>Take profit at ${sel("o-tgt", [["", "No target"]].concat((Fd.targets || []).map((t) => [t, "+" + t + "%"])), o.target_pct)}</label>
      <label>Sell after holding ${sel("o-hold", [["", "No time limit"]].concat((Fd.holds || []).map((h) => [h, h + " sessions"])), o.hold_sessions)}</label>
      <label class="chk"><input type="checkbox" id="o-sq" ${o.squat_exit ? "checked" : ""}> Sell if the breakout day closes back under the pivot (squat)</label>
      <label>Cost per order (brokerage + taxes + slippage), % <input type="number" step="0.05" id="o-cost" value="${o.cost_pct}"></label>
      <label>Starting capital ₹ <input type="number" step="10000" id="o-cap" value="${o.capital}"></label>
      <label>Max positions <input type="number" id="o-pos" value="${o.positions}" min="1" max="100"></label>
      <label>Position sizing ${sel("o-size", [["risk", "By risk (needs a stop)"], ["equal", "Equal money per slot"]], o.sizing)}</label>
      <label>Risk per trade, % of equity <input type="number" step="0.25" id="o-risk" value="${o.risk_pct}"></label>
      <label>Cap per position, % of equity <input type="number" step="5" id="o-capp" value="${o.cap_pct}"></label>
      <label>Max % of the stock's median daily turnover <input type="number" step="1" id="o-turn" value="${o.turnover_pct}"></label>
      <label>From <input type="date" id="o-from" value="${o.from || ""}"></label>
      <label>To <input type="date" id="o-to" value="${o.to || ""}"></label>
      <div class="row"><button class="btn primary" id="o-run">Run backtest</button><button class="btn" id="o-reset">Defaults</button></div>
      <div class="row"><button class="btn" id="o-cmp" type="button">Compare all screens with these settings</button></div>
      <details><summary class="muted">How this backtest works</summary><div class="tiny" style="color:var(--ink)">
        <p>Daily prices. Every breakout is judged with only what was known the day before it: the base and the stock had to pass the screen that day.</p>
        <p><b>Entry.</b> "As it breaks out" buys at the pivot when the day's high crosses it, or at the open if the stock gaps above. "Next morning's open" buys after a close above the pivot (squat days are not bought). Several pivots crossed the same day count as one trade, at the lowest pivot.</p>
        <p><b>Stop</b> is a resting order X% under the entry: fills at the stop, or the open if the stock gaps below. On the entry day the stop is not hit if the stock closed above its open.</p>
        <p><b>Line exit:</b> a close below the moving average sells next morning (or at that close). The line only counts after the price has closed above it.</p>
        <p><b>Break-even:</b> once a close is X% above entry, the stop moves up to the entry price.</p>
        <p><b>Take profit:</b> a resting sell X% above entry, live from the day after entry; it fills at the target, or at the open if the stock gaps above it. If a stop and the target are both touched the same day, the stop counts (the safe assumption). <b>Time limit:</b> sell at the close N sessions after entry.</p>
        <p>Circuit-locked days (one price all day) allow no entry and no exit. At most N positions; when more breakouts arrive than slots, highest RS first, then the most liquid. One position per stock. Size = risk ÷ stop distance, capped by the per-position cap, cash on hand and the turnover cap. Sale money is usable the next day. Costs are charged on every buy and sell. Open trades are valued at the last close. Equity is marked at month ends.</p>
        <p class="muted">Delisted and suspended NSE stocks are included up to their last trading day, so the results are not flattered by survivors only. Past results don't promise future ones.</p></div></details>
    </form><div id="bt-out"></div></div>`;
    const read = () => {
      const v = (id) => $(id).value;
      const num = (id) => (v(id) === "" ? null : +v(id));
      return { entry: v("#o-entry"), chase_pct: num("#o-chase"), stop_pct: num("#o-stop"), line: v("#o-line") || null, line_exit: v("#o-lx"), be_pct: num("#o-be"),
        target_pct: num("#o-tgt"), hold_sessions: num("#o-hold"), squat_exit: $("#o-sq").checked, cost_pct: +v("#o-cost"), capital: +v("#o-cap"), positions: Math.max(1, +v("#o-pos")), sizing: v("#o-size"),
        risk_pct: +v("#o-risk"), cap_pct: +v("#o-capp"), turnover_pct: num("#o-turn"), from: v("#o-from"), to: v("#o-to") };
    };
    // settings that can't be run, in words
    const wrong = (opt) => (!opt.stop_pct && !opt.line ? "Pick a stop, a line exit, or both — otherwise trades never close."
      : !(opt.capital > 0) ? "Enter a starting capital above ₹0."
      : !(opt.cost_pct >= 0 && opt.cost_pct < 100) ? "The cost per order must be between 0% and 100%."
      : opt.from && opt.to && opt.from > opt.to ? "The From date is after the To date." : "");
    const runIt = () => {
      const opt = read(), no = wrong(opt);
      if (no) { $("#bt-out").innerHTML = `<p class="neg">${no}</p>`; return; }
      store.set("bt_opts", opt);
      const t0 = performance.now();
      const res = BT.run(Fd, opt);
      renderBT(res, Fd, opt, performance.now() - t0);
    };
    $("#o-run").onclick = runIt;
    $("#o-cmp").onclick = async () => {
      const opt = read(), no = wrong(opt);
      if (no) { $("#bt-out").innerHTML = `<p class="neg">${no}</p>`; return; }
      const out = $("#bt-out");
      const rows = [];
      for (const [name, v] of presets) {
        out.innerHTML = `<p class="muted">Loading and running ${esc(name)} (${rows.length + 1} of ${presets.length})…</p>`;
        try {
          if (!S.bt[v.slug]) S.bt[v.slug] = await getJSON(`data/backtest/${v.slug}.json`);
        } catch (e) { continue; }
        const r = BT.run(S.bt[v.slug], opt);
        rows.push({ name, slug: v.slug, mult: r.multiple, cagr: r.cagr, dd: r.maxdd, trades: r.trades, win: r.win, gain: r.avgGain, loss: r.avgLoss,
          pf: r.pf, exp: r.stats.expectancy });
      }
      if (!out.isConnected) return;
      out.innerHTML = `<h2>All screens, same settings</h2><div id="cmp"></div><p class="muted tiny">Click a screen to open its full backtest. Run backtest shows the current screen again.</p>`;
      sortableTable($("#cmp"), [["name", "Screen"], ["mult", "Multiple"], ["cagr", "CAGR"], ["dd", "Max DD"], ["trades", "Trades"], ["win", "Won"], ["gain", "Avg gain"], ["loss", "Avg loss"], ["pf", "Profit factor"], ["exp", "Per trade"]], rows,
        (k, v, r) => (k === "name" ? `<a href="#/backtest?s=${r.slug}">${esc(v)}</a>` : k === "mult" ? n2(v, 2) + "×" : k === "trades" ? v.toLocaleString() : k === "win" ? n2(v, 0) + "%" : k === "pf" ? (v ? n2(v, 2) : "—") : `<span class="${cls(v)}">${pct(v)}</span>`));
    };
    $("#o-reset").onclick = () => { store.del("bt_opts"); backtestPage(q); };
    runIt();
  }

  function renderBT(res, Fd, o, ms) {
    const el = $("#bt-out");
    const stat = (v, t, c) => `<div class="card stat"><b class="${c || ""}">${v}</b><span>${t}</span></div>`;
    el.innerHTML = `<div class="stats">
        ${stat(n2(res.multiple, 2) + "×", "Money multiplied")}${stat(pct(res.cagr), "CAGR", cls(res.cagr))}${stat(pct(res.maxdd), "Max drawdown (month-end)", "neg")}${stat(res.pf ? n2(res.pf, 2) : "—", "Profit factor")}
        ${stat(res.trades.toLocaleString(), "Trades (" + res.open + " open)")}${stat(n2(res.win, 0) + "%", "Won")}${stat(pct(res.avgGain), "Average gain", "pos")}${stat(pct(res.avgLoss), "Average loss", "neg")}
      </div>
      <p class="muted tiny">₹${Math.round(o.capital).toLocaleString("en-IN")} → ₹${Math.round(res.final).toLocaleString("en-IN")} · ${res.candidates.toLocaleString()} breakouts considered · average hold ${Math.round(res.avgDays)} sessions · ran in ${Math.round(ms)} ms</p>
      <div class="stats">
        ${stat(pct(res.stats.expectancy), "Average per trade", cls(res.stats.expectancy))}${stat(pct(res.stats.median), "Median trade", cls(res.stats.median))}${stat(res.stats.payoff ? n2(res.stats.payoff, 2) + "×" : "—", "Win size ÷ loss size")}${stat(res.stats.maxLoseStreak, "Longest losing streak")}
        ${stat(pct(res.stats.best), "Best trade", "pos")}${stat(pct(res.stats.worst), "Worst trade", "neg")}${stat(Math.round(res.stats.avgWinDays), "Sessions held, winners")}${stat(Math.round(res.stats.avgLossDays), "Sessions held, losers")}
      </div>
      <div class="card mcard tall" style="margin:14px 0"><h3>Equity vs Nifty 500 (log scale)</h3><canvas id="eq"></canvas></div>
      <div class="card mcard" style="margin:14px 0"><h3>Drawdown from the peak (month-end)</h3><canvas id="ddc"></canvas></div>
      <div class="bt-two"><div><h2>How trades ended</h2><div id="why"></div></div>
        <div><h2>Spread of returns</h2><div id="hist" class="hist"></div></div></div>
      <h2>Year by year</h2><div id="yrs"></div>
      <h2>Trades <span class="muted tiny">newest first</span></h2><div id="trd"></div>`;
    const xs = res.curve.map((c) => c[0]);
    const eq = res.curve.map((c) => c[1]);
    const b0 = Fd.bench[xs[0]];
    const bench = xs.map((m) => (Fd.bench[m] && b0 ? Fd.bench[m] / b0 * o.capital : null));
    BChart.lines($("#eq"), xs, [{ name: "Strategy", v: eq, color: "#16a34a", width: 2 }, { name: "Nifty 500", v: bench, color: "#9ca3af" }],
      { log: true, fmt: (t) => "₹" + (t >= 1e7 ? (t / 1e7).toFixed(1) + "cr" : (t / 1e5).toFixed(1) + "L") });
    const yrs = Object.entries(res.years).map(([y, v]) => {
      const bm = Object.keys(Fd.bench).filter((m) => m.startsWith(y));
      const prevY = Object.keys(Fd.bench).filter((m) => m < y + "-01").pop();
      const bs = prevY ? Fd.bench[prevY] : Fd.bench[bm[0]], be = Fd.bench[bm[bm.length - 1]];
      return { y, ret: (v.end / v.start - 1) * 100, bench: bs && be ? (be / bs - 1) * 100 : null, end: v.end };
    });
    BChart.lines($("#ddc"), res.stats.dd.map((d) => d[0]), [{ name: "Drawdown", v: res.stats.dd.map((d) => d[1]), color: "#dc2626", width: 1.5 }],
      { fmt: (t) => t.toFixed(0) + "%" });
    const WHY = { stop: "Stop loss", line: "Below the line", breakeven: "Break-even stop", target: "Took profit", time: "Time limit", squat: "Squat", end: "End of data" };
    const whys = Object.entries(res.stats.byWhy).map(([k, b]) => ({ why: WHY[k] || k, n: b.n, share: b.n / Math.max(1, res.trades) * 100, avg: b.sum / b.n, win: b.win / b.n * 100, days: b.days / b.n }));
    sortableTable($("#why"), [["why", "Exit"], ["n", "Trades"], ["share", "Share"], ["avg", "Average"], ["win", "Won"], ["days", "Sessions"]], whys,
      (k, v) => (k === "why" ? esc(v) : k === "n" ? v.toLocaleString() : k === "share" || k === "win" ? n2(v, 0) + "%" : k === "days" ? Math.round(v) : `<span class="${cls(v)}">${pct(v)}</span>`));
    const hmax = Math.max(1, ...res.stats.hist.map((h) => h.n));
    const hlab = (h) => (h.lo === -Infinity ? `under ${h.hi}%` : h.hi === Infinity ? `${h.lo}% +` : `${h.lo}% to ${h.hi}%`);
    $("#hist").innerHTML = res.stats.hist.map((h) => `<div class="hrow"><span class="hl">${hlab(h)}</span><span class="hb ${h.hi <= 0 ? "neg-bg" : "pos-bg"}" style="width:${(h.n / hmax * 100).toFixed(1)}%"></span><span class="hn">${h.n}</span></div>`).join("");
    sortableTable($("#yrs"), [["y", "Year"], ["ret", "Strategy"], ["bench", "Nifty 500"], ["end", "Equity at year end"]], yrs,
      (k, v) => (k === "y" ? v : k === "end" ? "₹" + Math.round(v).toLocaleString("en-IN") : `<span class="${cls(v)}">${pct(v)}</span>`));
    const trades = res.trades_list.slice(0, 600).map((t) => ({ sym: t.sym, in: Fd.dates[t.g], out: t.xg === null ? "open" : Fd.dates[Math.min(t.xg, Fd.dates.length - 1)],
      entry: t.entry, exit: t.exit, ret: t.ret, days: t.days, why: t.why, rs: t.rs }));
    sortableTable($("#trd"), [["sym", "Stock"], ["in", "Bought"], ["entry", "At"], ["out", "Sold"], ["exit", "At"], ["ret", "Return"], ["days", "Sessions"], ["why", "Exit"], ["rs", "RS"]], trades,
      (k, v) => (k === "sym" ? `<a href="#/stock/${encodeURIComponent(v)}">${esc(v)}</a>` : k === "ret" ? `<span class="${cls(v)}">${pct(v)}</span>` : k === "entry" || k === "exit" ? (v === null ? "—" : n2(v)) : (k === "in" || k === "out") && /^\d{4}-/.test(v) ? esc(dMed(v)) : esc(v)));
  }

  // ------------------------------------------------------------------ announcements
  async function annData() {
    if (!S.ann) { try { S.ann = (await getJSON("data/announcements.json")).items || []; } catch (e) { S.ann = []; } }
    return S.ann;
  }
  const ANN_CATS = ["Results", "Order wins", "New capacity", "Deals", "Fundraising & payouts", "Red flags & legal", "Management", "Shareholding & ratings", "Board meetings", "Others"];
  const annWhen = (t) => {
    const today = new Date(Date.now() + 5.5 * 3600e3).toISOString().slice(0, 10);
    const d = t.slice(0, 10), hm = t.slice(11, 16);
    const [h, m] = hm.split(":").map(Number);
    const tm = `${((h + 11) % 12) + 1}:${String(m).padStart(2, "0")} ${h < 12 ? "am" : "pm"}`;
    return [d === today ? "Today" : new Date(d + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" }), tm];
  };
  const annLine = (x) => `<div class="an-line"><b>${esc(x.subj || x.cat)}</b> ${esc(x.desc || "")} ${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">filing ↗</a>` : ""} <span class="muted tiny">· ${esc(annWhen(x.t).join(" "))}</span></div>`;

  // small 3-month line of closes, drawn when it scrolls into view
  function sparkDraw(cv, d) {
    cv._re = () => sparkDraw(cv, d);
    const dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
    if (!W || !H) return;
    cv.width = W * dpr; cv.height = H * dpr;
    const ctx = cv.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const c = d.c.slice(-63).filter((x) => x !== null);
    if (c.length < 2) return;
    const lo = Math.min(...c), hi = Math.max(...c), up = c[c.length - 1] >= c[0];
    ctx.strokeStyle = getComputedStyle(document.documentElement).getPropertyValue(up ? "--up" : "--down").trim(); ctx.lineWidth = 1.4;
    ctx.beginPath();
    c.forEach((v, i) => { const x = i / (c.length - 1) * (W - 2) + 1, y = H - 2 - (hi > lo ? (v - lo) / (hi - lo) : 0.5) * (H - 4); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
    ctx.stroke();
  }
  let sio = null;
  function sparks(root) {
    if (sio) sio.disconnect();
    sio = new IntersectionObserver((ents) => ents.forEach((en) => {
      if (!en.isIntersecting) return;
      sio.unobserve(en.target);
      cardChart(en.target.dataset.spark, en.target).then((d) => sparkDraw(en.target, d)).catch(() => {});
    }), { rootMargin: "200px" });
    $$("canvas[data-spark]", root).forEach((c) => sio.observe(c));
  }

  // ------------------------------------------------------------------ HOME
  const HOME_IDX = [["^NSEI", "Nifty 50"], ["^BSESN", "BSE Sensex"], ["NIFTYMIDCAP150.NS", "Nifty Midcap 150"], ["NIFTYSMLCAP250.NS", "Nifty Smallcap 250"],
    ["NIFTY_MICROCAP250.NS", "Nifty Microcap 250"], ["^CRSLDX", "Nifty 500"], ["^NSEBANK", "Nifty Bank"], ["^INDIAVIX", "India VIX"]];
  const BROAD_IDX = new Set(["^NSEI", "^BSESN", "^NSMIDCP", "^CNX100", "^CNX200", "^CRSLDX", "^NSEMDCP50", "NIFTYMIDCAP150.NS", "NIFTYSMLCAP250.NS", "NIFTY_MICROCAP250.NS", "^INDIAVIX"]);
  const fmt2 = (x) => (x === null || x === undefined ? "—" : (+x).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
  const idxFile = (tk) => tk.replace("^", "IDX_").replace(/\./g, "_").replace(/&/g, "and");
  const TYPE_NAME = { MYB: "Multi-year breakout", VCP: "VCP", Sky: "Blue sky", IPO: "IPO base" };

  function miniBars(cv, a, b) {          // last N sessions: a% (green, from the top) vs b% (red, from the bottom)
    cv._re = () => miniBars(cv, a, b);
    const dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
    if (!W || !H) return;
    cv.width = W * dpr; cv.height = H * dpr;
    const ctx = cv.getContext("2d"); ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H);
    const cs = getComputedStyle(document.documentElement);
    const up = cs.getPropertyValue("--up").trim(), dn = cs.getPropertyValue("--down").trim();
    const n = a.length, bw = W / n;
    a.forEach((x, i) => {
      const y = b[i];
      if (x === null || x === undefined) return;
      const ha = (x / 100) * H, hb = ((y ?? 100 - x) / 100) * H;
      ctx.globalAlpha = i === n - 1 ? 1 : 0.55;
      ctx.fillStyle = up; ctx.fillRect(i * bw + 1, H - ha, Math.max(1, bw - 2), ha);
      ctx.fillStyle = dn; ctx.fillRect(i * bw + 1, 0, Math.max(1, bw - 2), Math.min(hb, H - ha));
    });
    ctx.globalAlpha = 1;
  }

  async function homePage(q) {
    const rt = routeSeq;
    const [mk, br, tfb] = await Promise.all([S.market || getJSON("data/market.json"), S.breadth || getJSON("data/breadth.json"),
      S.tf || getJSON("data/tf_breakouts.json").catch(() => ({ W: [], M: [] }))]);
    if (rt !== routeSeq) return;          // the user moved on while this loaded: never draw over the page they're on now
    S.market = mk; S.breadth = br; S.tf = tfb;
    const M = S.market, B = S.breadth, asof = S.R.asof, cal = S.R.cal, TF = S.tf;
    const tfToday = (k) => (TF[k] || []).filter((x) => x.today && S.bySym[x.s]);
    const ser = (k) => B.series[k] || [];
    const last = (k, back = 0) => { const a = ser(k); return a[a.length - 1 - back]; };
    const nU = last("n") || 0, upP = last("up") || 0, dnP = last("down") || 0;
    const mood = upP >= 65 ? ["Strong day", "pos"] : upP <= 35 ? ["Weak day", "neg"] : ["Mixed day", ""];
    const inds = (M.industries || []).filter((g) => g.chg !== null);
    const indUp = inds.filter((g) => g.chg > 0).length;
    // breakouts: any base, first close above its pivot on the day (one per stock, lowest pivot)
    const iAsof = cal.length - 1;
    const boSince = (n) => { const d0 = cal[Math.max(0, iAsof - n + 1)]; const out = []; for (const r of S.rows) { if (!r.SM.liquid) continue; const es = r.e.filter((e) => e.bo >= d0); if (es.length) out.push({ r, e: es.reduce((a, e) => (e.bo > a.bo || (e.bo === a.bo && e.pivot < a.pivot) ? e : a)) }); } return out; };
    const bo1 = boSince(1), bo5 = boSince(5), bo21 = boSince(21);
    const idxRows = Object.fromEntries((M.indices || []).map((x) => [x.tk, x]));
    const range = store.get("home_ir", 21);

    app().innerHTML = `<div class="home">
      <section class="h-sum card">
        <div><span class="lbl">Market</span><b>${marketIsOpen() ? `<span class="mk-dot on"></span>Open${liveOn() ? " · prices " + esc(S.live.t.slice(11)) + " IST" : ""}` : `Closed · ${esc(new Date(asof + "T00:00:00").toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" }))}`}</b><span class="muted tiny">${nU.toLocaleString()} liquid stocks</span></div>
        <div><span class="lbl">${mood[0]}</span><b class="${mood[1]}">${n2(upP, 0)}%</b><span class="muted tiny">of stocks up</span></div>
        <div><span class="lbl">Industries up</span><b>${indUp}</b><span class="muted tiny">of ${inds.length}</span></div>
        <div><a href="#breakouts" class="lbl">Breakouts</a><b>${bo1.length}</b><span class="muted tiny">on ${esc(new Date(asof + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" }))} · ${tfToday("W").length} weekly · ${tfToday("M").length} monthly</span></div>
        <div><a href="#filings" class="lbl">Filings that matter</a><b id="h-fn">—</b><span class="muted tiny">after ${new Date(asof + "T00:00:00").toLocaleDateString("en-IN", { weekday: "short" })} close</span></div>
      </section>

      <div class="h-head"><h2>Indices <span class="muted tiny" style="font-weight:400">${liveOn() ? `prices at ${esc(S.live.t.slice(11))} IST, delayed · RS, 1W and 1M` : "as of"} ${liveOn() ? "to" : ""} the ${esc(new Date(asof + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" }))} close</span></h2><div class="seg" id="h-ir">${[[21, "1 month"], [63, "3 months"], [126, "6 months"], [252, "1 year"]].map(([v, t]) => `<button data-v="${v}" class="${v === range ? "on" : ""}">${t}</button>`).join("")}</div></div>
      <div class="h-idx">${HOME_IDX.map(([tk, nm]) => { const x = idxRows[tk], lq = liveQ(tk), px = lq ? lq[3] : x && x.c, chg = lq ? lq[5] : x && x.r1d; return `<div class="card h-ic" data-tk="${esc(tk)}">
          <div class="row" style="justify-content:space-between"><b>${esc(nm)}</b><span class="muted tiny">${liveOn() && !lq ? esc(dShortY(asof)) + " close · " : ""}${tk === "^BSESN" ? "BSE" : "NSE"}</span></div>
          <div class="row" style="justify-content:space-between;align-items:baseline"><span class="h-px">${px ? fmt2(px) : "—"}</span><span class="${cls(chg)}">${px ? pct(chg, 2) : ""}</span></div>
          <div class="muted tiny h-ohlc wait">${px ? ["O", "H", "L", "C"].map((k) => k + " " + fmt2(px)).join(" · ") : "&nbsp;"}</div>
          <canvas></canvas>
          <div class="muted tiny">${x && x.rs !== null && tk !== "^INDIAVIX" ? "RS " + x.rs + " · " : ""}${x ? "1W " + pct(x.r1w) + " · 1M " + pct(x.r1m) : "not in today's data"}</div></div>`; }).join("")}</div>

      <div class="h-head"><h2>Breadth <span class="muted tiny" style="font-weight:400">how many stocks are taking part · bars = last 20 sessions</span></h2><a class="btn small" href="#/market/breadth">Full charts</a></div>
      <div class="h-br">${[
        ["1D", "Advancing", "Declining", "up", "down"],
        ["Vs today's open", "Above it", "Below it", "aboveOpen", "belowOpen"],
        ["52W", "New high", "New low", "nh", "nl"],
        ["20D MA", "Above", "Below", "sma20", null],
        ["50D MA", "Above", "Below", "sma50", null],
        ["200D MA", "Above", "Below", "sma200", null]].map(([t, la, lb, ka, kb]) => {
          let a = last(ka), b = kb ? last(kb) : (a === null || a === undefined ? null : 100 - a), ca, cb;
          if (ka === "nh") { const tot = (a || 0) + (b || 0); ca = a; cb = b; a = tot ? a / tot * 100 : 0; b = tot ? 100 - a : 0; }
          else { ca = Math.round((a || 0) * nU / 100); cb = Math.round((b || 0) * nU / 100); }
          return `<div class="card h-bc" data-a="${ka}" data-b="${kb || ""}"><div class="row" style="justify-content:space-between"><b>${t}</b></div>
            <div class="row h-bl"><span class="pos">${esc(la)}</span><span class="neg">${esc(lb)}</span></div>
            <div class="h-split"><i style="width:${n2(a, 1)}%"></i><i class="r" style="width:${n2(b, 1)}%"></i></div>
            <div class="row h-bl"><b class="pos">${n2(a, 0)}% <small class="muted">(${ca ?? "—"})</small></b><b class="neg"><small class="muted">(${cb ?? "—"})</small> ${n2(b, 0)}%</b></div>
            <canvas class="h-mb"></canvas></div>`; }).join("")}</div>

      <div class="h-head"><h2>Leaders and laggards <span class="muted tiny" style="font-weight:400">click a column to sort · a group to see its stocks</span></h2>
        <div class="row"><div class="seg" id="h-lv">${[["table", "Table"], ["map", "Map"]].map(([k, t]) => `<button data-k="${k}" class="${k === store.get("home_lv", "table") ? "on" : ""}">${t}</button>`).join("")}</div>
        <div class="seg" id="h-lf">${[["lead", "Leading"], ["lag", "Lagging"], ["all", "All"], ["green", "Green in all four"], ["red", "Red in all four"], ["custom", "Custom"]].map(([k, t]) => `<button data-k="${k}" class="${k === store.get("home_lf", "lead") ? "on" : ""}">${t}</button>`).join("")}</div>
        <label class="tiny">Groups with at least <select id="h-min">${[1, 3, 5, 10, 20].map((v) => `<option value="${v}" ${v === store.get("home_min", 3) ? "selected" : ""}>${v === 1 ? "no minimum" : v + " stocks"}</option>`).join("")}</select></label></div></div>
      <div id="h-cust"></div>
      <div class="h-ll"><div id="h-g1"></div><div id="h-g2"></div><div id="h-g3"></div></div>
      <p class="muted tiny">Read across a row: green all the way means the group has led for three months; green only under 1D means the move is new.</p>
      <div id="h-members"></div>

      <div class="h-head" id="breakouts"><h2>Breakouts <span class="muted tiny" style="font-weight:400">closed above a base's pivot · liquid stocks</span></h2>
        <div class="row"><div class="seg" id="h-btf" title="Daily, weekly or monthly chart">${[["D", "D"], ["W", "W"], ["M", "M"]].map(([k, t]) => `<button data-k="${k}" class="${k === store.get("home_btf", "D") ? "on" : ""}">${t}</button>`).join("")}</div>
        <div class="seg" id="h-bp">${[[1, "Today"], [5, "This week"], [21, "This month"]].map(([v, t]) => `<button data-v="${v}" class="${v === store.get("home_bp", 1) ? "on" : ""}">${t}</button>`).join("")}</div>
        <div class="seg" id="h-bg">${[["screen", "By screen"], ["ind", "By industry"], ["mcap", "By market cap"]].map(([k, t]) => `<button data-k="${k}" class="${k === store.get("home_bg", "screen") ? "on" : ""}">${t}</button>`).join("")}</div></div></div>
      <div id="h-bo"></div>

      <div class="h-head" id="filings"><h2>Filings that matter <span class="muted" id="h-fn2"></span></h2>
        <div class="row"><span class="pill" id="h-rf">Results filed —</span><span class="pill" id="h-rd">Results due today —</span>
        <label class="tiny"><input type="checkbox" id="h-fw" ${store.get("home_fw", false) ? "checked" : ""}> Watchlist only</label>
        <label class="tiny"><input type="checkbox" id="h-fall" ${store.get("home_fall", false) ? "checked" : ""}> Include routine filings</label></div></div>
      <div class="seg h-fc" id="h-fc"></div>
      <div id="h-fl"></div>
      <p class="muted tiny">From NSE's public announcements feed, collected through the day and shown here with the evening update. Each line is the exchange's own description of the filing; open "filing" for the document.</p>
    </div>`;

    // index cards
    const drawIdx = () => $$(".h-ic").forEach(async (el) => {
      const tk = el.dataset.tk;
      try {
        const d = await chartOf(idxFile(tk));
        const k = d.c.length - 1;
        $(".h-ohlc", el).classList.remove("wait");      // until now: an unseen line of the same length, so nothing below moves
        $(".h-ohlc", el).textContent = `O ${fmt2(d.o[k])} · H ${fmt2(d.h[k])} · L ${fmt2(d.l[k])} · C ${fmt2(d.c[k])}`;
        BChart.draw($("canvas", el), d, { bars: Math.min(range, d.c.length), compact: true, lines: [], showBases: false });
      } catch (e) { $("canvas", el).replaceWith(Object.assign(document.createElement("div"), { className: "muted tiny", textContent: "chart builds with the next run" })); }
      el.onclick = () => go("#/market/indices");
    });
    drawIdx();
    $$("#h-ir button").forEach((b) => (b.onclick = () => { store.set("home_ir", +b.dataset.v); homePage(q); }));

    // breadth mini bars
    $$(".h-bc").forEach((el) => {
      const ka = el.dataset.a, kb = el.dataset.b;
      let a = ser(ka).slice(-20), b = kb ? ser(kb).slice(-20) : a.map((x) => (x === null ? null : 100 - x));
      if (ka === "nh") { const aa = a, bb = b; a = aa.map((x, i) => { const t = (x || 0) + (bb[i] || 0); return t ? x / t * 100 : 50; }); b = a.map((x) => 100 - x); }
      miniBars($("canvas", el), a, b);
      el.onclick = () => go("#/market/breadth");
    });

    // leaders and laggards
    const lf = store.get("home_lf", "lead"), minN = store.get("home_min", 3);
    const pick = (rows) => {
      rows = rows.filter((g) => (g.n || 99) >= minN);
      const four = (g) => [g.chg ?? g.r1d, g.r1w, g.r1m, g.r3m];
      if (lf === "green") rows = rows.filter((g) => four(g).every((v) => v > 0));
      if (lf === "red") rows = rows.filter((g) => four(g).every((v) => v < 0));
      if (lf === "custom") { const cu = store.get("home_cust", ["any", "any", "any", "any"]); rows = rows.filter((g) => four(g).every((v, i) => cu[i] === "any" || (cu[i] === "up" ? v > 0 : v < 0))); }
      const key = (g) => g.chg ?? g.r1d ?? 0;
      rows = rows.slice().sort((a, b) => key(b) - key(a));
      if (lf === "lag") rows.reverse();
      return rows;
    };
    const lv = store.get("home_lv", "table"), mapBy = store.get("home_mapby", "d1");
    const grpMap = (el, title, rows, isIdx) => {
      const all = pick(rows);
      const val = (g) => ({ d1: g.chg ?? g.r1d, w1: g.r1w, m1: g.r1m, m3: g.r3m }[mapBy]);
      const mx = Math.max(1, ...all.map((g) => Math.abs(val(g) || 0)));
      el.innerHTML = `<div class="card h-gt"><div class="row" style="justify-content:space-between;padding:10px 12px 6px"><b>${esc(title)} <span class="muted">${all.length}</span></b>
        <div class="seg h-mapby">${[["d1", "1D"], ["w1", "1W"], ["m1", "1M"], ["m3", "3M"]].map(([k, t]) => `<button data-k="${k}" class="${k === mapBy ? "on" : ""}">${t}</button>`).join("")}</div></div>
        <div class="h-map">${all.map((g) => { const v = val(g); const a = Math.min(0.85, 0.12 + Math.abs(v || 0) / mx * 0.73);
          return `<a href="javascript:void 0" ${isIdx ? "" : `data-hg="${esc(g.g)}" data-hk="${esc(title)}"`} class="h-tile" style="flex-grow:${isIdx ? 1 : Math.max(1, Math.sqrt(g.n || 1))};background:color-mix(in srgb, var(${v >= 0 ? "--up" : "--down"}) ${Math.round(a * 100)}%, var(--card))" data-tip="${esc(`${g.g}: ${pct(v)} · RS ${g.rs ?? "—"}${g.n ? " · " + g.n + " stocks" : ""}`)}"><b>${esc(g.g)}</b><span>${pct(v)}</span></a>`; }).join("")}</div></div>`;
      $$(".h-mapby button", el).forEach((b) => (b.onclick = () => { store.set("home_mapby", b.dataset.k); homePage(q); }));
    };
    const grpTable = (el, title, rows, isIdx) => {
      if (lv === "map") return grpMap(el, title, rows, isIdx);
      const all = pick(rows), showAll = el._all;
      const shown = showAll || lf === "all" ? all : all.slice(0, 8);
      const total = rows.filter((g) => (g.n || 99) >= minN);
      const upN = total.filter((g) => (g.chg ?? g.r1d) > 0).length;
      el.innerHTML = `<div class="card h-gt"><div class="row" style="justify-content:space-between;padding:10px 12px 0"><b>${esc(title)} <span class="muted">${total.length}</span></b><span class="muted tiny">${upN} up on the day</span></div><div class="tbl"></div>
        ${all.length > 8 && lf !== "all" ? `<button class="btn small h-more" style="margin:8px 12px">${showAll ? "Show fewer" : "Show all " + all.length}</button>` : ""}</div>`;
      const one = { Industries: "Industry", Sectors: "Sector", "Sector indices": "Index" }[title] || title;
      const cols = isIdx ? [["g", one], ["rs", "RS"], ["d1", "1D"], ["w1", "1W"], ["m1", "1M"], ["m3", "3M"]]
        : [["g", one], ["rs", "RS"], ["upx", "Up"], ["d1", "1D"], ["w1", "1W"], ["m1", "1M"], ["m3", "3M"]];
      const data = shown.map((g) => ({ g: g.g, rs: g.rs, upx: g.up !== undefined ? g.up : null, n: g.n, d1: g.chg ?? g.r1d, w1: g.r1w, m1: g.r1m, m3: g.r3m, tk: g.tk }));
      const hc = (v) => (v === null || v === undefined ? "" : v > 0 ? `style="background:color-mix(in srgb, var(--up) ${Math.min(30, 6 + Math.abs(v) * 3)}%, transparent)"` : `style="background:color-mix(in srgb, var(--down) ${Math.min(30, 6 + Math.abs(v) * 3)}%, transparent)"`);
      sortableTable($(".tbl", el), cols, data, (k, v, r) => {
        if (k === "g") return isIdx ? `<span class="h-gn">${esc(v)}</span>` : `<a class="h-gn" title="${esc(v)}" href="javascript:void 0" data-hg="${esc(v)}" data-hk="${esc(title)}">${esc(v)}</a>`;
        if (k === "upx") return v === null ? "—" : `<span title="${v} of ${r.n} stocks up">${v}/${r.n}</span>`;
        if (k === "rs") return esc(v ?? "—");
        return `<span class="hcell ${cls(v)}" ${hc(v)}>${pct(v)}</span>`;
      }, "compact");
      const m = $(".h-more", el); if (m) m.onclick = () => { el._all = !el._all; grpTable(el, title, rows, isIdx); };
    };
    const secIdx = (M.indices || []).filter((x) => !BROAD_IDX.has(x.tk)).map((x) => ({ g: x.name.replace("Nifty ", "Nifty "), rs: x.rs, r1d: x.r1d, r1w: x.r1w, r1m: x.r1m, r3m: x.r3m, tk: x.tk }));
    grpTable($("#h-g1"), "Industries", M.industries || [], false);
    grpTable($("#h-g2"), "Sectors", M.sectors || [], false);
    grpTable($("#h-g3"), "Sector indices", secIdx, true);
    $$("#h-lf button").forEach((b) => (b.onclick = () => { store.set("home_lf", b.dataset.k); homePage(q); }));
    $$("#h-lv button").forEach((b) => (b.onclick = () => { store.set("home_lv", b.dataset.k); homePage(q); }));
    if (lf === "custom") {
      const cu = store.get("home_cust", ["any", "any", "any", "any"]);
      $("#h-cust").innerHTML = `<div class="card editor row" style="gap:14px;margin-bottom:10px"><b>Custom:</b>${["1D", "1 week", "1 month", "3 months"].map((t, i) => `<label class="tiny">${t} <select data-i="${i}">${[["any", "any"], ["up", "up"], ["down", "down"]].map(([v, tt]) => `<option value="${v}" ${cu[i] === v ? "selected" : ""}>${tt}</option>`).join("")}</select></label>`).join("")}
        <span class="muted tiny">Show the groups that moved this way in every period you pick.</span></div>`;
      $$("#h-cust select").forEach((s) => (s.onchange = () => { const c = store.get("home_cust", ["any", "any", "any", "any"]); c[+s.dataset.i] = s.value; store.set("home_cust", c); homePage(q); }));
    }
    $("#h-min").onchange = (e) => { store.set("home_min", +e.target.value); homePage(q); };
    $(".h-ll").onclick = (e) => {
      const a = e.target.closest("[data-hg]"); if (!a) return;
      const src = a.dataset.hk === "Sectors" ? M.sectors : M.industries;
      const g = (src || []).find((x) => x.g === a.dataset.hg); if (!g) return;
      $("#h-members").innerHTML = `<h3>${esc(g.g)} <span class="muted tiny">${g.n} stocks</span></h3><div id="h-mt"></div>`;
      sortableTable($("#h-mt"), [["s", "Stock"], ["n", "Name"], ["rs", "RS"], ["chg", "1D"], ["vs50", "vs 50D"], ["vs200", "vs 200D"]],
        g.members.map((s) => S.bySym[s]).filter(Boolean).map((r) => ({ s: r.s, n: r.n, rs: r.SM.rs, chg: r.chg, vs50: r.SM.vs50, vs200: r.SM.vs200 })),
        (k, v) => (k === "s" ? `${star(v)} <a href="#/stock/${encodeURIComponent(v)}">${esc(v)}</a>` : k === "n" ? esc(v) : k === "rs" ? esc(v ?? "—") : `<span class="${cls(v)}">${pct(v)}</span>`), "", "rs");
      $("#h-members").scrollIntoView({ behavior: "smooth", block: "nearest" });
    };

    // breakouts
    const bp = store.get("home_bp", 1), bg = store.get("home_bg", "screen"), btf = store.get("home_btf", "D");
    const tfList = (k) => (TF[k] || []).filter((x) => S.bySym[x.s] && (bp === 1 ? x.today : true)).map((x) => ({
      r: S.bySym[x.s], e: { pivot: x.pivot, ext: x.ext, bo: asof, types: [], M: { baseWk: k === "W" ? x.bars : x.bars * 4.35 }, tf: k, bars: x.bars } }));
    const list = btf === "D" ? (bp === 1 ? bo1 : bp === 5 ? bo5 : bo21) : tfList(btf);
    $("#h-bp").style.display = btf === "D" ? "" : "none";
    const groupOf = (x) => {
      if (bg === "ind") return x.r.ind || "Other";
      if (bg === "mcap") { const m = x.r.SM.mcap || 0; return m >= 20000 ? "Large cap (₹20,000 cr+)" : m >= 5000 ? "Mid cap (₹5,000–20,000 cr)" : m >= 1000 ? "Small cap (₹1,000–5,000 cr)" : "Micro cap (under ₹1,000 cr)"; }
      const t = x.e.types || [];
      for (const k of ["MYB", "VCP", "Sky", "IPO"]) if (t.includes(k)) return TYPE_NAME[k];
      return "No named screen";
    };
    const order = ["Multi-year breakout", "VCP", "Blue sky", "IPO base", "No named screen"];
    const grp = {};
    for (const x of list) (grp[groupOf(x)] = grp[groupOf(x)] || []).push(x);
    const keys = Object.keys(grp).sort((a, b) => (bg === "screen" ? order.indexOf(a) - order.indexOf(b) : grp[b].length - grp[a].length));
    $("#h-bo").innerHTML = list.length ? keys.map((k) => `<div class="h-bgh"><b>${esc(k)}</b> <span class="muted">${grp[k].length}</span></div>
      <div class="h-bos">${grp[k].sort((a, b) => (b.r.SM.rs || 0) - (a.r.SM.rs || 0)).map(({ r, e }) => `<a class="card h-bk" href="#/stock/${encodeURIComponent(r.s)}">
        <div class="row" style="justify-content:space-between"><b>${esc(r.s)}</b>${((p) => `<span title="${esc(p.tip)}"><b>${n2(p.c)}</b> <span class="${cls(p.chg)}">${pct(p.chg, 2)}</span></span>`)(pxNow(r))}</div>
        <div class="muted tiny nm">${esc(r.n)}</div><canvas data-chart="${esc(r.s)}" data-pv="${e.pivot}"></canvas>
        <div class="tiny h-bm"><span>pivot ${n2(e.pivot)}</span><span>${e.tf === "M" ? e.bars + "-month base" : Math.round(e.M.baseWk) + "-week base"}${e.tf ? ` <b class="muted">${e.tf === "W" ? "weekly" : "monthly"} chart</b>` : ""}</span><span>Rel vol ${r.rv ? n2(r.rv, 1) + "×" : "—"}</span><span class="${cls(e.ext)}">${Math.abs(e.ext) < 0.5 ? "at its pivot" : pct(e.ext, 0) + " vs pivot"}</span><span>RS ${r.SM.rs ?? "—"}</span>${bp > 1 ? `<span class="muted">${esc(e.bo.slice(5))}</span>` : ""}</div></a>`).join("")}</div>`).join("")
      : `<p class="muted">No breakouts in this period.</p>`;
    observeCharts($("#h-bo"), (sym) => { const c = $(`canvas[data-chart="${CSS.escape(sym)}"]`, $("#h-bo")); return c ? +c.dataset.pv : null; });
    $$("#h-bp button").forEach((b) => (b.onclick = () => { store.set("home_bp", +b.dataset.v); homePage(q); }));
    $$("#h-btf button").forEach((b) => (b.onclick = () => { store.set("home_btf", b.dataset.k); homePage(q); }));
    $$("#h-bg button").forEach((b) => (b.onclick = () => { store.set("home_bg", b.dataset.k); homePage(q); }));
    if (q && q.get("b")) $("#breakouts").scrollIntoView();

    // filings that matter
    const ann = await annData();
    if (rt !== routeSeq) return;
    const lastClose = asof + "T15:30";
    const today = new Date(Date.now() + 5.5 * 3600e3).toISOString().slice(0, 10);
    const incl = store.get("home_fall", false), onlyWl = store.get("home_fw", false);
    const pool = ann.filter((x) => x.kind !== "bm" && (incl || x.matter) && (!onlyWl || wl().includes(x.sym)));
    const since = pool.filter((x) => x.t >= lastClose);
    $("#h-fn").textContent = since.length;
    $("#h-fn2").textContent = pool.length;
    $("#h-rf").textContent = `Results filed ${ann.filter((x) => x.kind === "res" && x.t >= lastClose).length}`;
    $("#h-rd").textContent = `Results due today ${ann.filter((x) => x.kind === "bm" && x.meet === today).length}`;
    let fc = store.get("home_fc", "since");
    const counts = { since: since.length, all: pool.length };
    for (const c of ANN_CATS) counts[c] = pool.filter((x) => x.cat === c).length;
    $("#h-fc").innerHTML = [["since", `Since ${new Date(asof + "T00:00:00").toLocaleDateString("en-IN", { weekday: "short" })} 3:30 pm`], ["all", "All"], ...ANN_CATS.filter((c) => counts[c]).map((c) => [c, c])]
      .map(([k, t]) => `<button data-k="${esc(k)}" class="${k === fc ? "on" : ""}">${esc(t)} <span class="muted">${counts[k] || 0}</span></button>`).join("");
    const drawF = () => {
      const list = fc === "since" ? since : fc === "all" ? pool : pool.filter((x) => x.cat === fc);
      const by = new Map();
      for (const x of list) { const k = x.sym || x.co; if (!by.has(k)) by.set(k, []); by.get(k).push(x); }
      const rows = [...by.values()];
      const lim = drawF.all ? rows.length : 60;
      $("#h-fl").innerHTML = rows.length ? `<div class="card" style="overflow:auto"><table class="t h-ft"><thead><tr><th>Stock</th><th>Chart</th><th>Filed</th><th>What it says</th><th class="num">1D</th></tr></thead><tbody>
        ${rows.slice(0, lim).map((xs) => { const x = xs[0], r = S.bySym[x.sym]; const [d, tm] = annWhen(x.t); return `<tr>
          <td>${r ? `${star(r.s)} <a href="#/stock/${encodeURIComponent(r.s)}"><b>${esc(r.n)}</b></a><div class="muted tiny">${esc(r.s)}${r.ind ? " · " + esc(r.ind) : ""}</div>` : `<b>${esc(x.co)}</b><div class="muted tiny">${esc(x.sym || "not in the universe")}</div>`}</td>
          <td>${r ? `<canvas class="an-spark" data-spark="${esc(r.s)}"></canvas>` : ""}</td>
          <td class="tiny"><b>${esc(d)}</b><div class="muted">${esc(tm)}</div></td>
          <td class="an-what">${xs.map(annLine).join("")}</td>
          <td class="num ${cls(r && pxNow(r).chg)}">${r ? pct(pxNow(r).chg, 2) : "—"}</td></tr>`; }).join("")}</tbody></table></div>
        ${rows.length > lim ? `<button class="btn small" id="h-fmore" style="margin-top:8px">Show all ${rows.length}</button>` : ""}`
        : `<p class="muted">No filings ${fc === "since" ? "since the last close" : "here"} yet. The feed fills in as NSE publishes them.</p>`;
      const m = $("#h-fmore"); if (m) m.onclick = () => { drawF.all = true; drawF(); };
      sparks($("#h-fl"));
    };
    drawF();
    $$("#h-fc button").forEach((b) => (b.onclick = () => { fc = b.dataset.k; store.set("home_fc", fc); $$("#h-fc button").forEach((x) => x.classList.toggle("on", x === b)); drawF.all = false; drawF(); }));
    $("#h-fw").onchange = (e) => { store.set("home_fw", e.target.checked); homePage(q); };
    $("#h-fall").onchange = (e) => { store.set("home_fall", e.target.checked); homePage(q); };
    if (location.hash.includes("filings") || (q && q.get("f"))) $("#filings").scrollIntoView();
  }
  // ------------------------------------------------------------------ LEARN
  // The anatomy of each screen's setup, drawn as a small chart; every concept card lights up its part of it.
  // Every number comes from the live screen settings, so the page never disagrees with the screens.
  function learnPage(q) {
    const scr = S.R.screens;
    const U = S.R.universe;
    const rule = (name, k) => ((scr[name] || {}).rules || {})[k] || [null, null];
    const lo = (name, k, d) => (rule(name, k)[0] ?? d), hi = (name, k, d) => (rule(name, k)[1] ?? d);
    const x = (v) => (+v).toString();
    const VCP = "VCP", SKY = "Blue sky", MYB = "Multi-year breakouts", IPO = "IPO base";
    const played = playedRule();
    const ruleTxt = (rules) => Object.entries(rules).map(([k, [a, b]]) => `${labOf(k)} ${a !== null && a !== undefined ? (b !== null && b !== undefined ? `${a} to ${b}` : `≥ ${a}`) : `≤ ${b}`}`).join(" · ");

    // ---- the four setups: intro line, the concepts (id, title, text) and the drawing
    const KINDS = {
      vcp: { name: VCP, label: "VCP", intro: "A market leader that pauses, then coils tighter and quieter until it breaks out.", concepts: [
        ["up", "Prior uptrend", `It is already a leader before it rests: RS ${lo(VCP, "rs", 70)} or better.`],
        ["base", "The base", `A real pause of ${lo(VCP, "baseWk", 3)}+ weeks that never falls more than ${hi(VCP, "baseDepth", 35)}% from its high.`],
        ["con", "Contractions", `In the best bases each pull-back is smaller than the one before (the Minervini VCP screen demands it). The tightening dial: the daily range in the base's 2nd half is at most ${hi(VCP, "coil", 0.9)}× the 1st half's.`],
        ["vol", "Volume dry-up", `Trading in the 2nd half fades to ${hi(VCP, "dry", 0.9)}× the 1st half or less: sellers are running out. Best when up days still carry more volume than down days.`],
        ["piv", "The pivot", "The highest close of the base: the lid the price has to clear."],
        ["bo", "Breakout", "A close above the pivot that holds. The pattern is complete on that day."],
        ["climb", "Climbing", "Sellers are gone and buyers lead. From here it moves through the same stages you see on the Screens page."]] },
      sky: { name: SKY, label: "Blue sky", intro: "Basing at its all-time high: above every price it has ever traded, so every owner is in profit and nobody is waiting to sell into a rally.", concepts: [
        ["sky", "Blue sky", "It sits at its all-time high. There is open sky above and no old price levels to fight through."],
        ["trap", "No trapped sellers", "Everyone who owns it is in profit, so nobody is holding on just to sell at break-even."],
        ["base", "Basing at the high", `A pause right under the all-time high by a leader (RS ${lo(SKY, "rs", 70)}+), coiling within ${Math.abs(lo(SKY, "ext", -20))}% of the trigger.`],
        ["piv", "The pivot", "The all-time high itself is the ceiling to clear."],
        ["bo", "Breakout", "A close into new highs: price discovering ground it has never traded on."],
        ["climb", "Climbing", "With no overhead supply the air is clean. The same stages as on the Screens page follow."]] },
      myb: { name: MYB, label: "Multi-year", intro: "A base of a year or more finally releasing: a long, slow coil turning back up.", concepts: [
        ["base", "The long wait", `${lo(MYB, "baseWk", 52)}+ weeks inside the base. The longer the build-up, the bigger the move it can feed.`],
        ["ma", "Above the 200-day line", "Price is back above its long-term average: the downtrend is over."],
        ["up", "Strength returning", `RS ${lo(MYB, "rs", 60)}+: it is beating most of the market again, not just bouncing.`],
        ["piv", "The pivot", `The old lid, with price coiling within ${Math.abs(lo(MYB, "ext", -20))}% of it.`],
        ["bo", "Breakout", "A close through a lid that held for a year or longer."],
        ["climb", "Climbing", "Years of supply have been absorbed. The same stages as on the Screens page follow."]] },
      ipo: { name: IPO, label: "IPO base", intro: "A young company's first proper base after listing: the first time it sets up.", concepts: [
        ["list", "Recently listed", `Listed under ${hi(IPO, "listedWk", 50)} weeks ago: too young for a long record, and often still under-owned.`],
        ["base", "Its first real base", `The first proper pause: ${lo(IPO, "baseWk", 3)}+ weeks, never deeper than ${hi(IPO, "baseDepth", 35)}%. There is no RS rule here, because RS needs about a year of prices.`],
        ["ma", "Holding its 50-day line", "Above its 50-day average: the young uptrend is intact."],
        ["piv", "The pivot", `The top of that first base, with price coiling within ${Math.abs(lo(IPO, "ext", -20))}% of it.`],
        ["bo", "Breakout", "A close above it, often the start of a young stock's first big run."],
        ["climb", "Climbing", "The same stages as on the Screens page, from its first setup on."]] },
    };
    const kind = KINDS[q && q.get("k")] ? q.get("k") : "vcp";
    const K = KINDS[kind];

    // ---- the drawing (viewBox 640 × 300): price path, base box, pivot line, volume, labels; groups by concept id
    const g = (id, inner) => `<g class="an-g" data-c="${id}">${inner}</g>`;
    const t = (xx, yy, s, cls = "") => `<text x="${xx}" y="${yy}" class="an-t ${cls}">${s}</text>`;
    const vols = (bars) => bars.map(([xx, h, up]) => `<rect x="${xx}" y="${292 - h}" width="9" height="${h}" class="${up ? "an-vu" : "an-vd"}"/>`).join("");
    const SVG = {
      vcp: () =>
        g("up", `<path d="M20 230 L60 205 L95 185 L130 150 L160 120" class="an-p"/>${t(28, 250, "prior uptrend")}`) +
        g("base", `<rect x="160" y="88" width="250" height="122" rx="6" class="an-box"/>${t(232, 228, "FORMING A BASE", "an-cap")}`) +
        g("con", `<path d="M160 100 L200 190 L240 104 L280 160 L320 108 L350 140 L380 110 L400 124" class="an-p"/>${t(196, 205, "−25%", "an-sm")}${t(276, 176, "−15%", "an-sm")}${t(346, 156, "−8%", "an-sm")}${t(300, 82, "swings tighten", "an-sm")}`) +
        g("piv", `<line x1="150" y1="98" x2="600" y2="98" class="an-pv"/>${t(464, 116, "pivot — the lid it must clear")}`) +
        g("bo", `<path d="M400 124 L430 96 L450 70" class="an-p an-bo"/>${t(464, 136, "BREAKOUT ↑", "an-cap an-up")}`) +
        g("climb", `<path d="M450 70 L480 78 L510 52 L540 60 L580 30 L610 22" class="an-p"/>${t(520, 82, "CLIMBING", "an-cap")}`) +
        g("vol", vols([[165, 40, 0], [185, 34, 0], [205, 30, 1], [225, 26, 1], [245, 22, 0], [265, 20, 1], [285, 16, 0], [305, 14, 1], [325, 12, 1], [345, 10, 0], [365, 9, 1], [385, 8, 1], [435, 46, 1], [455, 34, 1]]) + t(160, 246, "volume dries up in the base — buying stays the heavier side", "an-sm")),
      sky: () =>
        g("sky", `<rect x="120" y="14" width="500" height="64" rx="6" class="an-sky"/>${t(250, 50, "OPEN SKY — nothing ever traded up here", "an-cap")}`) +
        `<path d="M20 250 L60 220 L100 200 L140 150 L170 98" class="an-p"/>` +
        g("trap", `${t(24, 274, "every owner is in profit")}<path d="M20 262 L170 262" class="an-line"/>`) +
        g("base", `<rect x="170" y="88" width="250" height="90" rx="6" class="an-box"/><path d="M170 98 L210 160 L250 104 L290 140 L330 104 L370 124 L410 106" class="an-p"/>${t(230, 196, "BASING AT THE HIGH", "an-cap")}`) +
        g("piv", `<line x1="150" y1="98" x2="600" y2="98" class="an-pv"/>${t(424, 114, "the all-time high = its pivot")}`) +
        g("bo", `<path d="M410 106 L440 92 L460 66" class="an-p an-bo"/>${t(452, 136, "BREAKOUT ↑", "an-cap an-up")}`) +
        g("climb", `<path d="M460 66 L500 70 L530 44 L570 50 L610 24" class="an-p"/>${t(540, 92, "CLIMBING", "an-cap")}`),
      myb: () =>
        `<path d="M20 60 L60 90 L100 150 L130 200" class="an-p an-dim"/>` +
        g("base", `<rect x="130" y="96" width="330" height="140" rx="6" class="an-box"/><path d="M130 200 L160 230 L190 180 L220 220 L250 170 L280 205 L310 150 L340 180 L370 130 L400 150 L430 110 L455 118" class="an-p"/>${t(200, 254, "52+ WEEKS IN A BASE", "an-cap")}`) +
        g("ma", `<path d="M60 120 C160 210 300 230 460 150 S560 110 620 96" class="an-ma"/>${t(486, 166, "200-day line")}`) +
        g("up", `${t(352, 92, "turning back up", "an-sm")}<path d="M370 130 L430 110" class="an-p an-hl2"/>`) +
        g("piv", `<line x1="20" y1="104" x2="620" y2="104" class="an-pv"/>${t(30, 98, "pivot — the lid of a very old base")}`) +
        g("bo", `<path d="M455 118 L480 96 L500 74" class="an-p an-bo"/>${t(474, 136, "BREAKOUT ↑", "an-cap an-up")}`) +
        g("climb", `<path d="M500 74 L530 80 L560 54 L610 34" class="an-p"/>${t(540, 96, "CLIMBING", "an-cap")}`),
      ipo: () =>
        g("list", `<line x1="60" y1="40" x2="60" y2="270" class="an-line"/>${t(66, 268, "listing day")}<path d="M60 150 L80 120 L100 104" class="an-p"/>`) +
        g("base", `<rect x="100" y="96" width="230" height="110" rx="6" class="an-box"/><path d="M100 104 L140 180 L180 120 L220 160 L260 112 L300 132 L325 112" class="an-p"/>${t(140, 224, "ITS FIRST REAL BASE", "an-cap")}`) +
        g("ma", `<path d="M80 200 C160 196 250 180 330 150 S480 110 620 70" class="an-ma"/>${t(360, 170, "50-day line — holding above it")}`) +
        g("piv", `<line x1="90" y1="104" x2="600" y2="104" class="an-pv"/>${t(350, 98, "pivot — the top of its first base")}`) +
        g("bo", `<path d="M325 112 L350 92 L370 70" class="an-p an-bo"/>${t(380, 128, "BREAKOUT ↑", "an-cap an-up")}`) +
        g("climb", `<path d="M370 70 L410 78 L450 50 L500 56 L560 30 L610 24" class="an-p"/>${t(470, 84, "CLIMBING", "an-cap")}`),
    };

    // ---- the funnel and the stages (numbers from the live settings)
    const funnel = [
      ["The liquidity floor", `Market cap ₹${U.min_mcap_cr} cr+ and a median day of ₹${U.min_turnover_cr} cr+ traded: only names that really trade every day.`],
      ["A leader in an uptrend", `RS ${lo(VCP, "rs", 70)}+, above its 50- and 200-day lines, within ${hi(VCP, "fromHigh", 30)}% of its 52-week high.`],
      ["A real base", `${lo(VCP, "baseWk", 3)}+ weeks old and never deeper than ${hi(VCP, "baseDepth", 35)}%.`],
      ["Coiling quietly", `Daily range ≤ ${hi(VCP, "coil", 0.9)}× and volume ≤ ${hi(VCP, "dry", 0.9)}× the base's first half.`],
    ];
    const playedTxt = [played.below_pivot_pct ? `a close ${played.below_pivot_pct}% under the pivot` : "", played.below_ma ? `a close under the ${played.below_ma}-day line` : "", played.gain_pct ? `a gain of ${played.gain_pct}%` : "", played.atr_trail_mult ? `a ${played.atr_trail_mult}× ATR trailing stop` : ""].filter(Boolean).join(" or ") || "your played-out rule";
    const stages = [
      ["forming", "Forming", "Pausing in a tightening range under its lid."],
      ["fresh", "Breaks out", "Closes above the pivot."],
      ["fresh", "Fresh breakout", `The first ${S.R.stages.fresh_sessions || 5} sessions after the breakout.`],
      ["climbing", "Climbing", "The breakout is holding."],
      ["played", "Played out", `Fell back by the played-out rule (now: ${playedTxt}).`],
    ];

    app().innerHTML = `<div class="learn">
      <h1>How it works</h1>
      <p class="lead">We run a handful of screens, and each one hunts a different kind of setup. Pick one to see its anatomy: what it looks for, and why.</p>
      <div class="lrn-pills">${Object.entries(KINDS).map(([k, v]) => `<a class="lrn-pill ${k === kind ? "on" : ""}" href="#/learn?k=${k}">${esc(v.label)}</a>`).join("")}</div>
      <div class="card lrn-anat">
        <div class="lrn-anat-h"><h2>The anatomy of a breakout</h2><p>${esc(K.intro)} <span class="muted">Tap a concept to light it up on the chart.</span></p></div>
        <div class="lrn-anat-b">
          <svg viewBox="0 0 640 300" class="an-svg" role="img" aria-label="Anatomy of a ${esc(K.label)} breakout">${SVG[kind]()}</svg>
          <ol class="lrn-cons">${K.concepts.map(([id, h, d], i) => `<li data-c="${id}"><b><span class="lrn-n">${i + 1}</span>${esc(h)}</b><span>${esc(d)}</span></li>`).join("")}</ol>
        </div>
        <p class="muted tiny" style="margin:8px 0 0">Rules of this screen right now: ${esc(ruleTxt((scr[K.name] || {}).rules || {}))}. <a href="#/s/${esc((scr[K.name] || {}).slug || "")}">See today's ${esc(K.name)} list →</a></p>
      </div>

      <h2 class="lrn-sec">How we narrow the market down <span class="muted">from the whole market to a handful</span></h2>
      <p>The same checks run across the whole market every evening: a stock earns its place, it doesn't land on a hunch. Every number below is a dial you can move with <b>Edit rules</b>.</p>
      <div class="lrn-funnel">${funnel.map(([h, d], i) => `<div class="card lrn-step" style="--w:${100 - i * 9}%"><span class="lrn-n big">${i + 1}</span><div><b>${esc(h)}</b><p>${esc(d)}</p></div></div>`).join("")}</div>
      <div class="card lrn-cta"><div><b>Don't take our word for it.</b><p class="muted">Test every screen on years of data, with your own stop, exit and position rules.</p></div><a class="btn primary" href="#/backtest">Backtest →</a></div>

      <h2 class="lrn-sec">After the breakout <span class="muted">forming, breaking out, climbing, played out</span></h2>
      <p>Once a stock clears its pivot, the screens follow what the price does next, stage by stage. These are the stages you see on every screen.</p>
      <div class="lrn-stages">${stages.map(([c, h, d], i) => `<div class="lrn-stage"><span class="lrn-dot" style="background:var(--${c})">${i + 1}</span><b>${esc(h)}</b><p>${esc(d)}</p></div>`).join("")}</div>
      <p class="muted tiny">A stock can sit in two stages at once: an older breakout that played out stays under Played out while a newer one is fresh or climbing. You can change the played-out rule on any screen page (pivot %, moving average, profit target, ATR trail).</p>

      <h2 class="lrn-sec">Under the hood</h2>
      <p>Every trading day after the NSE close, a free GitHub Action takes the official NSE end-of-day file for every listed equity (new listings join the day they appear), plus BSE-only stocks, finds the bases each stock has built, decides which screens it fits and at what stage, and publishes this site. While the market is open, prices and today's candle on every chart also update every 15 minutes (delayed up to about 20 minutes).</p>
      <h3>What is a base?</h3>
      <p>A base starts on a <b>peak close</b>: a close higher than every close after it. That close is the base's <b>pivot</b> (its lid). The base lasts until a close goes above the pivot and holds: the <b>breakout</b>. After a failed poke the base keeps its first day, and its pivot moves up to that close. Bases nest. A stock pulling back from an all-time high is in a level-1 base (blue sky: nobody above is waiting to sell). A smaller base that forms on its right side, with a higher low, is an inner base (level 2, 3 …) with its own lower pivot. If the base around it breaks down, a breakout from the inner base that had gained under 4% leaves the lists too.</p>
      <p>Bases are numbered <b>B1, B2 …</b> in the order they appear; counting the breakouts of the last 12 months, then the bases still open. A late-stage base (B5+) fails more often than an early one.</p>
      <h3>The measures</h3>
      <table class="t">${Object.entries(F).map(([k, [tt, u, d]]) => `<tr><td><b>${esc(tt)}</b>${u ? ` <span class="muted">(${esc(u)})</span>` : ""}</td><td>${esc(d)}</td></tr>`).join("")}</table>
      <h3>Marks on the charts</h3><ul>
        <li><b>Squat</b> (hollow amber ring): the day's high went above the pivot but the close fell back under it.</li>
        <li><b>Failed poke</b> (red dot): closed above the pivot, but not above the highest price of the base, and closed back under the pivot within 5 sessions. The base goes on and its pivot moves up to that close. If the base then breaks down before the price closes higher, that close counts as its breakout after all, and the stock shows under Played out.</li>
        <li><b>Shakeout</b> (blue dot under the candle): undercut the base's low, closed back above it, and was never closed under again.</li>
        <li><b>HVQ / HVY / HVE</b>: the highest volume of the quarter / the year / ever.</li></ul>
      <h3>Every screen's rules</h3>${Object.entries(scr).map(([k, v]) => `<p><b>${esc(k)}</b> — ${esc(v.blurb || "")}<br><span class="muted tiny">${esc(v.combine ? `${v.mode === "all" ? "On all of" : "On any of"}: ${v.combine.join(", ")}` : ruleTxt(v.rules || {}))}</span></p>`).join("")}
      <p>Every screen also needs the liquidity floor: market cap ≥ ₹${U.min_mcap_cr} cr, median daily turnover ≥ ₹${U.min_turnover_cr} cr and price ≥ ₹${U.min_price}. A rule is checked on the value as shown (a tightening of 0.904 shows as 0.90× and passes "≤ 0.90"). Build your own screens with <b>+ New screen</b>.</p>
      <h3>RS rating</h3><p>Each stock's 3, 6, 9 and 12-month returns are weighted 40/20/20/20 and ranked against every NSE and BSE stock that day, from 1 (weakest) to 99 (strongest). A stock needs a full year of prices to be ranked; before that it shows NA.</p>
      <h3>Alerts, watchlist and users</h3><ul>
        <li><b>Recent alerts</b>: every new base, fresh breakout, start of a climb and played-out stock, once, on the day it happens.</li>
        <li><b>Price alerts</b>: a stock and a level; you are told the first time your condition comes true.</li>
        <li><b>Watchlist</b>: remembers the day and price you added each stock, with its health at the last close.</li>
        <li><b>Users</b>: each user's watchlist, alerts, notes and settings are kept apart${sync.on ? " and saved to your GitHub, the same on every device" : ""}.</li></ul>
      <h3>Data</h3><p>Stock list: NSE's EQUITY_L and price bands. Index membership: niftyindices.com. Prices: NSE's and BSE's daily files, with Yahoo Finance as a fallback and for intraday prices. Share counts: NSE's daily market-cap file. Sectors: Yahoo Finance. After a demerger the older prices are scaled so the chart has no false gap. Educational only, not investment advice.</p>
    </div>`;

    // light up a concept on the drawing
    const svg = $(".an-svg");
    const light = (id) => { $$(".lrn-cons li").forEach((li) => li.classList.toggle("on", li.dataset.c === id)); svg.classList.toggle("focus", !!id); $$(".an-g", svg).forEach((gg) => gg.classList.toggle("hl", gg.dataset.c === id)); };
    $$(".lrn-cons li").forEach((li) => { li.onclick = () => light(li.classList.contains("on") ? null : li.dataset.c); li.onmouseenter = () => light(li.dataset.c); });
    $(".lrn-cons").onmouseleave = () => { const on = $(".lrn-cons li.on.pinned"); if (!on) light(null); };
    $$(".an-g", svg).forEach((gg) => (gg.onclick = () => light(gg.dataset.c)));
  }

  // ------------------------------------------------------------------ search
  // every share of both exchanges, as objects (the list of the "all stocks" pages); empty when it can't be had
  async function allList() {
    if (!S.allStocks) { try { S.allStocks = await getJSON("data/all_stocks.json"); } catch (e) { S.allStocks = null; } }
    if (!S.allStocks || !S.allStocks.rows) return [];
    const F = ["s", "n", "x", "c", "chg", "t", "mcap", "sec", "d", "code"];
    return S.allStocks.list || (S.allStocks.list = S.allStocks.rows.map((a) => Object.fromEntries(F.map((k, i) => [k, a[i]]))));
  }

  function setupSearch() {
    const inp = $("#search"), box = $("#search-results");
    let sel = 0, hits = [];
    const show = () => {
      const q = inp.value.trim().toUpperCase();
      if (!q) { box.style.display = "none"; return; }
      // stocks with a page of their own first, then every other share of NSE and BSE; an exact symbol always on top
      const others = ((S.allStocks || {}).list || []).filter((o) => !S.bySym[o.s]);
      const find = (list) => { const a = [], b = []; for (const r of list) { if (r.s.startsWith(q)) a.push(r); else if (r.s.includes(q) || (r.n || "").toUpperCase().includes(q)) b.push(r); } return a.concat(b); };
      hits = find(S.rows).slice(0, 12); const more = find(others);
      hits = hits.slice(0, Math.max(8, 12 - more.length)).concat(more).slice(0, 12);
      const ex = hits.concat(more).find((r) => r.s === q); if (ex) hits = [ex, ...hits.filter((r) => r !== ex)].slice(0, 12);
      sel = 0;
      box.innerHTML = hits.map((r, i) => `<a href="#/stock/${encodeURIComponent(r.s)}" class="${i === 0 ? "sel" : ""}"><b>${esc(r.s)}</b><span class="muted tiny">${esc((r.n || "").slice(0, 34))}</span></a>`).join("") || `<div class="muted" style="padding:8px">No match</div>`;
      box.style.display = "block";
    };
    const all = () => allList().then(() => { if (inp.value.trim() && document.activeElement === inp) show(); });
    inp.addEventListener("focus", all);
    inp.addEventListener("input", () => { show(); if (!(S.allStocks || {}).list) all(); });
    inp.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        sel = Math.max(0, Math.min(hits.length - 1, sel + (e.key === "ArrowDown" ? 1 : -1)));
        $$("a", box).forEach((a, i) => a.classList.toggle("sel", i === sel)); e.preventDefault();
      } else if (e.key === "Enter" && hits[sel]) { go("#/stock/" + encodeURIComponent(hits[sel].s)); inp.value = ""; box.style.display = "none"; inp.blur(); }
      else if (e.key === "Escape") { box.style.display = "none"; }
    });
    document.addEventListener("click", (e) => { if (!e.target.closest(".search")) box.style.display = "none"; else if (e.target.closest("a")) { inp.value = ""; box.style.display = "none"; } });
    document.addEventListener("keydown", (e) => { if (e.key === "/" && document.activeElement.tagName !== "INPUT") { e.preventDefault(); inp.focus(); } });
  }

  // ------------------------------------------------------------------ tooltips, theme, router
  function setupTips() {
    const tip = $("#tooltip");
    document.addEventListener("mouseover", (e) => {
      const t = e.target.closest("[data-tip]");
      if (!t || !t.dataset.tip) { tip.style.display = "none"; return; }
      tip.textContent = t.dataset.tip;
      tip.style.display = "block";
      const r = t.getBoundingClientRect();
      const w = Math.min(300, tip.offsetWidth);
      tip.style.left = Math.max(6, Math.min(window.innerWidth - w - 6, r.left + r.width / 2 - w / 2)) + "px";
      tip.style.top = (r.bottom + 6 + tip.offsetHeight > window.innerHeight ? r.top - tip.offsetHeight - 6 : r.bottom + 6) + "px";
    });
    document.addEventListener("click", (e) => {
      const b = e.target.closest(".star");
      if (b) { e.preventDefault(); toggleWatch(b.dataset.sym); }
    });
  }

  async function setupWhatsNew() {
    const b = $("#whatsnew"); if (!b) return;
    let items = [];
    try { items = await getJSON("assets/whatsnew.json"); } catch (e) { b.style.display = "none"; return; }
    const seen = store.get("wn_seen", "");
    if (items.length && items[0].d > seen) b.classList.add("dot");
    b.onclick = () => {
      const box = $("#wn-box");
      if (box.style.display === "block") { box.style.display = "none"; return; }
      box.innerHTML = `<div class="row" style="justify-content:space-between"><b>What's new</b><button class="icon-btn" id="wn-x">×</button></div>` +
        items.map((x) => `<div class="wn-item"><div class="muted tiny">${esc(new Date(x.d + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }))}</div><b>${esc(x.t)}</b><p>${esc(x.s)}</p></div>`).join("");
      box.style.display = "block";
      $("#wn-x").onclick = () => (box.style.display = "none");
      if (items.length) { store.set("wn_seen", items[0].d); b.classList.remove("dot"); }
    };
  }

  function setupTheme() {
    $("#theme").onclick = () => {
      const dark = document.documentElement.classList.toggle("dark");
      store.set("theme_", dark);
      try { localStorage.setItem("bp_theme", dark ? "dark" : "light"); } catch (e) { /* */ }
      rerender();
    };
  }

  // ------------------------------------------------------------------ recent alerts
  // One alert per stock, per kind, on the day it happened (the daily build compares each day with the one before,
  // so a stock that keeps forming or keeps climbing is not alerted again the next day).
  const ALERT_KINDS = [["join", "New base forming"], ["bo", "Fresh breakout"], ["climb", "Climbing started"], ["played", "Played out"], ["other", "Squats, failed pokes, left a screen"]];
  const alertKind = (k) => (["join", "bo", "climb", "played"].includes(k) ? k : "other");
  function allAlerts() {
    const by = new Map();
    for (const [screen, evs] of Object.entries(S.feed || {})) {
      for (const ev of evs || []) {
        const key = ev.d + "|" + ev.s + "|" + ev.k;
        const x = by.get(key);
        if (x) { if (!x.screens.includes(screen)) x.screens.push(screen); }
        else by.set(key, { ...ev, screens: [screen] });
      }
    }
    const order = { bo: 0, climb: 1, join: 2, played: 3 };
    return [...by.values()].sort((a, b) => (a.d < b.d ? 1 : a.d > b.d ? -1 : (order[a.k] ?? 9) - (order[b.k] ?? 9) || (a.s < b.s ? -1 : 1)));
  }
  function newAlertCount() {
    const seen = store.get("alerts_seen", "");
    const kinds = store.get("alerts_kinds", ["join", "bo", "climb", "played"]);
    return allAlerts().filter((a) => a.d > seen && kinds.includes(alertKind(a.k))).length;
  }
  function updateAlertCount() { const el = $("#al-count"); if (el) { const n = newAlertCount(); el.textContent = n ? n : ""; } }
  function alertsPage(q) {
    const all = allAlerts();
    const seenBefore = store.get("alerts_seen", "");
    const kinds = store.get("alerts_kinds", ["join", "bo", "climb", "played"]);
    const screen = q.get("screen") || "";
    const onlyWl = store.get("alerts_wl", false);
    const w = wl();
    const items = all.filter((a) => kinds.includes(alertKind(a.k)) && (!screen || a.screens.includes(screen)) && (!onlyWl || w.includes(a.s)));
    const latest = all.length ? all[0].d : "";
    const nice = dFull;
    let html = `<h1>Recent alerts</h1>
      <p class="muted">Every stock that started a new stage on one of the screens: a new base forming, a fresh breakout, the day it started climbing, or the day it played out.
      Each stock is alerted once, on the day it happens — not again the next day while it stays in that stage. The last ${new Set(all.map((a) => a.d)).size || 0} market days are kept.</p>
      <div class="card al-bar">
        ${ALERT_KINDS.map(([k, t]) => `<label class="al-k"><input type="checkbox" data-k="${k}" ${kinds.includes(k) ? "checked" : ""}> <i class="k ${k === "other" ? "squat" : k}"></i>${esc(t)}</label>`).join("")}
        <label>Screen <select id="al-screen"><option value="">All screens</option>${Object.keys(S.feed || {}).map((s) => `<option ${s === screen ? "selected" : ""}>${esc(s)}</option>`).join("")}</select></label>
        <label><input type="checkbox" id="al-wl" ${onlyWl ? "checked" : ""}> My watchlist only</label>
      </div>`;
    if (!all.length) html += `<p class="muted">No alerts yet — they fill in from the second daily run.</p>`;
    else if (!items.length) html += `<p class="muted">No alerts match these filters.</p>`;
    let day = null;
    for (const a of items.slice(0, 1500)) {
      if (a.d !== day) {
        if (day) html += `</div>`;
        day = a.d;
        const n = items.filter((x) => x.d === day).length;
        html += `<h3 class="al-day">${esc(nice(day))} <span class="muted tiny">${n} alert${n === 1 ? "" : "s"}</span>${day > seenBefore ? ' <span class="al-new">NEW</span>' : ""}</h3><div class="card al-list">`;
      }
      const r = S.bySym[a.s];
      html += `<div class="al-row"><i class="k ${esc(a.k)}"></i>${star(a.s)}<span class="al-tag ${esc(alertKind(a.k))}">${esc((ALERT_KINDS.find(([k]) => k === alertKind(a.k)) || [0, a.k])[1].split(",")[0])}</span>
        <a class="al-sym" href="#/stock/${encodeURIComponent(a.s)}">${esc(a.s)}</a> <span class="al-t">${esc(a.t)}</span>
        <span class="muted tiny al-sc">${a.screens.map(esc).join(" · ")}${r ? ` · now ${inr(pxNow(r).c)}` : ""}</span></div>`;
    }
    if (day) html += `</div>`;
    app().innerHTML = html;
    $$(".al-k input").forEach((c) => (c.onchange = () => { store.set("alerts_kinds", $$(".al-k input").filter((x) => x.checked).map((x) => x.dataset.k)); alertsPage(q); updateAlertCount(); }));
    $("#al-screen").onchange = (e) => go(e.target.value ? "#/alerts?screen=" + encodeURIComponent(e.target.value) : "#/alerts");
    $("#al-wl").onchange = (e) => { store.set("alerts_wl", e.target.checked); alertsPage(q); };
    if (latest) store.set("alerts_seen", latest);
    updateAlertCount();
  }

  // ------------------------------------------------------------------ price alerts
  // Kept per user in this browser. Each alert is checked against every daily bar from the day it was set,
  // then against the delayed live prices during the day. Once it fires it stays fired until re-armed.
  const PA_COND = {
    touch: ["Candle touches the level", "the level is inside the day's range (low to high): crosses it, or touches it and turns back. A jump over the level at the open does not count", (b, L) => b.l <= L && L <= b.h, (b) => b.c],
    touch_up: ["Touches or crosses above", "the day's high reaches the level", (b, L) => b.h >= L, (b) => b.h],
    close_up: ["Closes above", "a daily close at or above the level", (b, L) => b.c >= L, (b) => b.c],
    touch_down: ["Touches or falls below", "the day's low reaches the level", (b, L) => b.l <= L, (b) => b.l],
    close_down: ["Closes below", "a daily close at or below the level", (b, L) => b.c <= L, (b) => b.c],
  };
  // what the candle did at the level, in words (for the "touches" alert; also shown for the others)
  function paWhat(b, L, live) {
    if (live) return b.h >= L && b.l <= L ? "traded through it today" : b.c >= L ? "is above it today" : "is below it today";
    if (b.o < L && b.c >= L) return "crossed above it and closed above";
    if (b.o > L && b.c <= L) return "crossed below it and closed below";
    if (b.c >= L) return b.l <= L ? "dipped to it and closed back above" : "closed above it";
    return b.h >= L ? "touched it and closed back below" : "closed below it";
  }
  const todayIST = () => new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(new Date());
  const dayAfter = (d) => new Date(Date.parse(d + "T00:00:00Z") + 864e5).toISOString().slice(0, 10);   // the candle that already fired must not fire again
  const paList = () => store.get("palerts", []);
  const paSave = (l) => { store.set("palerts", l); updatePaCount(); };
  function updatePaCount() { const el = $("#pa-count"); if (el) { const n = paList().filter((a) => a.hit && !a.seen).length; el.textContent = n ? n : ""; } fitNav(); }
  let paBusy = false;
  async function checkPriceAlerts() {
    if (paBusy || !S.R) return; paBusy = true;
    try {
      const l = paList(); let changed = false; const fired = [];
      for (const a of l) {
        if (a.hit) continue;
        const r = S.bySym[a.s], C = PA_COND[a.cond];
        if (!r || !C) { if (a.note !== "not tracked") { a.note = "not tracked"; changed = true; } continue; }
        if (a.note) { delete a.note; changed = true; }
        const from = a.from, thru = a.thru || "";
        // end-of-day bars from the day the alert was set, not yet checked
        if (S.R.asof >= from && S.R.asof > thru) {
          let bars = [];
          const firstNew = S.R.cal.find((d) => d >= from && d > thru);
          if (firstNew === S.R.asof) bars = [{ d: r.d || S.R.asof, o: r.o, h: r.h, l: r.l, c: r.c }];
          else {
            try { const D = await chartOf(a.s); D.dates.forEach((d, i) => { if (d && d >= from && d > thru && d <= S.R.asof) bars.push({ d, o: D.o[i], h: D.h[i], l: D.l[i], c: D.c[i] }); }); }
            catch (e) { bars = [{ d: S.R.asof, o: r.o, h: r.h, l: r.l, c: r.c }]; }
          }
          const b = bars.find((x) => C[2](x, a.lvl));
          if (b) { a.hit = { d: b.d, px: C[3](b), what: paWhat(b, a.lvl), lo: b.l, hi: b.h }; a.seen = false; fired.push(a); }
          a.thru = S.R.asof; changed = true;
          if (a.hit) continue;
        }
        // today's delayed live prices (a close condition waits for the close)
        const lq = liveQ(a.s);
        if (lq && S.live.day >= from) {
          const b = { d: S.live.day, o: lq[0], h: lq[1], l: lq[2], c: lq[3] };
          const isClose = a.cond.startsWith("close");
          if ((!isClose || !marketIsOpen()) && C[2](b, a.lvl)) { a.hit = { d: b.d, px: C[3](b), live: S.live.t.slice(11), what: paWhat(b, a.lvl, marketIsOpen()), lo: b.l, hi: b.h }; a.seen = false; fired.push(a); changed = true; }
        }
      }
      if (changed) paSave(l);
      if (fired.length && "Notification" in window && Notification.permission === "granted") {
        for (const a of fired.slice(0, 5)) { try { new Notification(`${a.s}: ${PA_COND[a.cond][0].toLowerCase()} ₹${a.lvl}`, { body: `${a.msg ? a.msg + " — " : ""}${a.hit.what ? a.hit.what + ", " : ""}${a.hit.live ? "at " + a.hit.live + " IST" : "on " + a.hit.d}, price ₹${a.hit.px}` }); } catch (e) { /* */ } }
      }
      updatePaCount();
      if (location.hash.startsWith("#/price-alerts") && fired.length) priceAlertsPage(new URLSearchParams(location.hash.split("?")[1] || ""));
    } finally { paBusy = false; }
  }
  function priceAlertsPage(q) {
    const pre = (q.get("s") || "").toUpperCase();
    const flt = store.get("pa_filter", "all");
    const l = paList();
    const nowPx = (s) => { const lq = liveQ(s); return lq ? lq[3] : S.bySym[s] ? S.bySym[s].c : null; };
    // which alerts the Telegram job (scanner/notify_alerts.py) has already messaged you about
    if (sync.on && S.tgSent === undefined) {
      S.tgSent = null;
      sync.getFile("profiles/_notified.json").then((j) => { S.tgSent = (j && j.sent) || {}; if (location.hash.startsWith("#/price-alerts")) priceAlertsPage(q); }).catch(() => { S.tgSent = {}; });
    }
    const tgAt = (a) => (S.tgSent || {})[`${a.id}|${a.from}|${a.lvl}|${a.cond}`];
    const shown = l.filter((a) => flt === "all" || (flt === "hit" ? a.hit : !a.hit));
    shown.sort((x, y) => (!!y.hit - !!x.hit) || ((y.hit && !y.seen) - (x.hit && !x.seen)) || (y.created || "").localeCompare(x.created || ""));
    const dShort = (d) => (d ? new Date(d + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "—");
    const condSel = (v, id) => `<select ${id ? `id="${id}"` : "class=\"pa-e-cond\""}>${Object.entries(PA_COND).map(([k, c]) => `<option value="${k}" ${k === v ? "selected" : ""}>${esc(c[0])}</option>`).join("")}</select>`;
    const row = (a) => {
      const px = nowPx(a.s), dist = px && a.lvl ? (a.lvl / px - 1) * 100 : null;
      const st = a.hit ? `<span class="pill green">Triggered</span> ${esc(dShort(a.hit.d))}${a.hit.live ? ` ${esc(a.hit.live)} IST` : ""}${a.hit.what ? ` — ${esc(a.hit.what)}` : ""}<div class="muted tiny">${a.hit.lo != null ? `day's range ${inr(a.hit.lo)}–${inr(a.hit.hi)} · ` : ""}${a.cond === "touch" ? "close" : "at"} ${inr(a.hit.px)}</div>${tgAt(a) ? `<div class="tiny pa-tg">📨 Sent to Telegram · ${esc(tgAt(a))}</div>` : ""}${a.seen ? "" : ' <span class="al-new">NEW</span>'}`
        : a.note ? `<span class="pill">Not tracked</span> <span class="muted tiny">not in today's stock list</span>` : `<span class="pill">Waiting</span>`;
      return `<tr data-id="${esc(a.id)}"><td>${star(a.s)} <a href="#/stock/${encodeURIComponent(a.s)}"><b>${esc(a.s)}</b></a><div class="muted tiny">${esc((S.bySym[a.s] || {}).n || "")}</div></td>
        <td class="pa-v-cond">${esc(PA_COND[a.cond] ? PA_COND[a.cond][0] : a.cond)}</td><td class="num pa-v-lvl"><b>${inr(a.lvl)}</b></td>
        <td class="num">${inr(px)}${liveQ(a.s) ? ' <span class="muted tiny">live</span>' : ""}</td><td class="num ${dist === null ? "" : Math.abs(dist) < 2 ? "neg" : ""}">${dist === null ? "—" : pct(dist, 1)}</td>
        <td class="pa-v-msg">${esc(a.msg || "")}</td><td class="tiny">${esc(dShort(a.from))}</td><td>${st}</td>
        <td class="pa-act"><button class="btn small pa-edit">Edit</button>${a.hit ? '<button class="btn small pa-rearm" title="Watch for the next time it happens">Re-arm</button>' : ""}<button class="btn small pa-del" title="Delete">🗑</button></td></tr>`;
    };
    const nHit = l.filter((a) => a.hit).length;
    app().innerHTML = `<h1>Price alerts</h1>
      <p class="muted">Add a stock and a price. From the day you add it, every day's candle is checked: you're told the first time your condition comes true.
      During market hours the delayed live prices (updated every 15 minutes) are checked too; a "closes" alert waits for the day's close.
      Alerts are saved for <b>${esc(profiles.current())}</b> ${sync.on ? "on your GitHub, the same on every device" : "in this browser"}. There is no set limit: thousands fit.</p>
      <div class="card pa-form">
        <label>Stock <input id="pa-s" list="pa-syms" value="${esc(pre)}" placeholder="e.g. ARMEE" autocomplete="off" spellcheck="false"></label>
        <datalist id="pa-syms">${S.rows.map((r) => `<option value="${esc(r.s)}">${esc(r.n)}</option>`).join("")}</datalist>
        <label>When the price ${condSel("touch", "pa-c")}</label>
        <label>Level ₹ <input id="pa-l" type="number" step="0.05" min="0" style="width:110px"></label>
        <label style="flex:1 1 220px">Message <input id="pa-m" maxlength="200" placeholder="optional, e.g. pivot of the 6-week base" style="width:100%"></label>
        <button class="btn primary" id="pa-add">Add alert</button>
        <div class="muted tiny" id="pa-hint" style="flex-basis:100%"></div>
      </div>
      <div class="row pa-bar">
        <div class="seg" id="pa-f">${[["all", `All (${l.length})`], ["wait", `Waiting (${l.length - nHit})`], ["hit", `Triggered (${nHit})`]].map(([k, t]) => `<button data-f="${k}" class="${k === flt ? "on" : ""}">${t}</button>`).join("")}</div>
        <span style="flex:1"></span>
        ${"Notification" in window ? (Notification.permission === "granted" ? '<span class="muted tiny">🔔 Browser pop-ups are on (while the site is open in a tab)</span>' : Notification.permission === "denied" ? '<span class="muted tiny">Browser pop-ups are blocked for this site in your browser settings</span>' : '<button class="btn small" id="pa-notif">🔔 Turn on browser pop-ups</button>') : ""}
        <button class="btn small" id="pa-exp" title="Download your alerts as a file (a backup, or to move them to another browser)">Export</button>
        <label class="btn small" title="Load alerts from an exported file">Import<input type="file" id="pa-imp" accept=".json" style="display:none"></label>
      </div>
      ${shown.length ? `<div class="card" style="overflow:auto"><table class="t pa-t"><thead><tr><th>Stock</th><th>Condition</th><th class="num">Level</th><th class="num">Price now</th><th class="num">Distance</th><th>Message</th><th>Since</th><th>Status</th><th></th></tr></thead><tbody>${shown.map(row).join("")}</tbody></table></div>`
        : `<p class="muted">${l.length ? "No alerts in this view." : "No price alerts yet. Add one above, or use the 🔔 Price alert button on any stock's page."}</p>`}`;
    const hint = () => {
      const s = $("#pa-s").value.trim().toUpperCase(), r = S.bySym[s];
      $("#pa-hint").innerHTML = r ? `${esc(r.n)} · ${liveQ(s) ? `now ${inr(nowPx(s))} (live, ${esc(S.live.t.slice(11))} IST)` : `last close ${inr(r.c)} on ${esc(dMed(S.R.asof))}`}${r.f.length ? ` · nearest pivot ${inr(r.f.reduce((a, f) => (f.M.level >= a.M.level ? f : a)).M.pivot)} <button class="btn small" id="pa-usepv">Use it</button>` : ""}` : s ? "Not in today's list of stocks: check the symbol (NSE symbols, e.g. RELIANCE)." : "";
      const u = $("#pa-usepv"); if (u) u.onclick = () => { $("#pa-l").value = r.f.reduce((a, f) => (f.M.level >= a.M.level ? f : a)).M.pivot; $("#pa-c").value = "close_up"; };
    };
    $("#pa-s").oninput = hint; hint();
    if (pre) $("#pa-l").focus();
    $("#pa-add").onclick = () => {
      const s = $("#pa-s").value.trim().toUpperCase(), lvl = parseFloat($("#pa-l").value);
      if (!S.bySym[s]) { $("#pa-hint").innerHTML = '<span class="neg">Pick a stock from the list.</span>'; return; }
      if (!(lvl > 0)) { $("#pa-hint").innerHTML = '<span class="neg">Enter a price level.</span>'; return; }
      const l2 = paList();
      l2.push({ id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6), s, lvl: Math.round(lvl * 100) / 100, cond: $("#pa-c").value, msg: $("#pa-m").value.trim(), from: todayIST(), created: new Date().toISOString(), hit: null });
      paSave(l2); checkPriceAlerts().then(() => priceAlertsPage(new URLSearchParams()));
      if (location.hash !== "#/price-alerts") history.replaceState(null, "", "#/price-alerts");
    };
    $$("#pa-f button").forEach((b) => (b.onclick = () => { store.set("pa_filter", b.dataset.f); priceAlertsPage(q); }));
    const nb = $("#pa-notif"); if (nb) nb.onclick = async () => { try { await Notification.requestPermission(); } catch (e) { /* */ } priceAlertsPage(q); };
    $("#pa-exp").onclick = () => { const b = new Blob([JSON.stringify(paList(), null, 1)], { type: "application/json" }); const u = URL.createObjectURL(b); const x = document.createElement("a"); x.href = u; x.download = `price-alerts-${profiles.current()}-${todayIST()}.json`; x.click(); setTimeout(() => URL.revokeObjectURL(u), 2000); };
    $("#pa-imp").onchange = async (e) => {
      const f = e.target.files[0]; if (!f) return;
      try { const got = JSON.parse(await f.text()); if (!Array.isArray(got)) throw 0; const l2 = paList(); const ids = new Set(l2.map((a) => a.id)); got.filter((a) => a && a.s && a.lvl && PA_COND[a.cond] && !ids.has(a.id)).forEach((a) => l2.push(a)); paSave(l2); checkPriceAlerts(); priceAlertsPage(q); }
      catch (err) { alert("That file isn't an exported price-alerts file."); }
    };
    const upd = (id, fn) => { const l2 = paList(); const a = l2.find((x) => x.id === id); if (a) fn(a, l2); paSave(l2); };
    $$(".pa-t tr[data-id]").forEach((tr) => {
      const id = tr.dataset.id, a = l.find((x) => x.id === id);
      $(".pa-del", tr).onclick = () => { if (confirm(`Delete the alert on ${a.s} at ₹${a.lvl}?`)) { upd(id, (x, l2) => l2.splice(l2.indexOf(x), 1)); priceAlertsPage(q); } };
      const ra = $(".pa-rearm", tr); if (ra) ra.onclick = () => { upd(id, (x) => { const t = todayIST(); x.from = x.hit && x.hit.d >= t ? dayAfter(x.hit.d) : t; x.hit = null; x.seen = true; x.thru = ""; }); checkPriceAlerts().then(() => priceAlertsPage(q)); };
      $(".pa-edit", tr).onclick = () => {
        $(".pa-v-cond", tr).innerHTML = condSel(a.cond);
        $(".pa-v-lvl", tr).innerHTML = `<input class="pa-e-lvl" type="number" step="0.05" value="${a.lvl}" style="width:100px">`;
        $(".pa-v-msg", tr).innerHTML = `<input class="pa-e-msg" maxlength="200" value="${esc(a.msg || "")}" style="width:100%">`;
        $(".pa-act", tr).innerHTML = '<button class="btn small primary pa-ok">Save</button><button class="btn small pa-no">Cancel</button>';
        $(".pa-no", tr).onclick = () => priceAlertsPage(q);
        $(".pa-ok", tr).onclick = () => {
          const lvl = parseFloat($(".pa-e-lvl", tr).value), cond = $(".pa-e-cond", tr).value, msg = $(".pa-e-msg", tr).value.trim();
          if (!(lvl > 0)) return;
          upd(id, (x) => { const moved = x.lvl !== lvl || x.cond !== cond; x.msg = msg; if (moved) { x.lvl = Math.round(lvl * 100) / 100; x.cond = cond; x.hit = null; x.from = todayIST(); x.thru = ""; } });
          checkPriceAlerts().then(() => priceAlertsPage(q));
        };
      };
    });
    // opening the page marks triggered alerts as seen (the NEW tags stay on screen until you leave)
    if (l.some((a) => a.hit && !a.seen)) { const l2 = paList(); l2.forEach((a) => { if (a.hit) a.seen = true; }); store.set("palerts", l2); updatePaCount(); }
  }

  // ------------------------------------------------------------------ user profiles (like browser profiles)
  function setupProfiles() {
    const btn = $("#profile"), box = $("#pf-box");
    if (!btn) return;
    const cur = profiles.current();
    btn.innerHTML = `<span class="pf-av">${esc(cur.slice(0, 1).toUpperCase())}</span><span class="pf-name">${esc(cur)}</span>`;
    btn.title = "User: " + cur + " — switch user";
    const draw = () => {
      const l = profiles.list(), c = profiles.current();
      box.innerHTML = `<div class="row" style="justify-content:space-between"><b>Who's using master.charts?</b><button class="icon-btn" id="pf-x">×</button></div>
        <p class="muted tiny">Each user has their own watchlist, price alerts, notes, screens and settings.</p>
        <p class="tiny pf-sync" id="pf-sync">${sync.label()}</p>
        ${l.map((n, i) => `<div class="pf-row ${n === c ? "on" : ""}"><button class="pf-pick" data-n="${esc(n)}"><span class="pf-av">${esc(n.slice(0, 1).toUpperCase())}</span>${esc(n)}${n === c ? ' <span class="muted tiny">· in use</span>' : ""}<span class="muted tiny pf-wl">${(() => { try { const v = JSON.parse(localStorage.getItem(profiles.prefix(n) + "watchlist") || "[]"); return v.length + " in watchlist"; } catch (e) { return ""; } })()}</span></button>${i > 0 ? `<button class="icon-btn pf-del" data-n="${esc(n)}" title="Delete this user and their saved data">🗑</button>` : ""}</div>`).join("")}
        ${l.length < 8 ? `<div class="row pf-add"><input id="pf-new" maxlength="20" placeholder="New user's name"><button class="btn small primary" id="pf-add">Add user</button></div>` : ""}`;
      $("#pf-x").onclick = () => (box.style.display = "none");
      $$(".pf-pick", box).forEach((b) => (b.onclick = async () => { if (b.dataset.n !== profiles.current()) { b.disabled = true; await sync.flush(); profiles.use(b.dataset.n); location.reload(); } else box.style.display = "none"; }));
      $$(".pf-del", box).forEach((b) => (b.onclick = async () => {
        const n = b.dataset.n;
        if (!confirm(`Delete user "${n}" and their watchlist, notes and settings on every device? This can't be undone.`)) return;
        b.disabled = true;
        const pre = profiles.prefix(n);
        try { Object.keys(localStorage).filter((k) => k.startsWith(pre)).forEach((k) => localStorage.removeItem(k)); } catch (e) { /* */ }
        profiles.save(profiles.list().filter((x) => x !== n));
        sync.forget(n);
        await sync.remove(n); await sync.pushList();
        if (profiles.current() === n || n === c) { profiles.use(profiles.list()[0]); location.reload(); } else draw();
      }));
      const add = $("#pf-add");
      if (add) {
        const doAdd = () => {
          const n = $("#pf-new").value.trim().replace(/[:]/g, "");
          if (!n) return;
          const l2 = profiles.list();
          if (l2.some((x) => x.toLowerCase() === n.toLowerCase())) { $("#pf-new").value = ""; $("#pf-new").placeholder = "That name is taken"; return; }
          add.disabled = true;
          (async () => { await sync.flush(); sync.unforget(n); profiles.save([...l2, n]); await sync.pushList(); profiles.use(n); location.reload(); })();
        };
        add.onclick = doAdd;
        $("#pf-new").onkeydown = (e) => { if (e.key === "Enter") doAdd(); };
      }
    };
    btn.onclick = () => { if (box.style.display === "block") { box.style.display = "none"; return; } draw(); box.style.display = "block"; };
  }

  function go(hash) { if (location.hash === hash) rerender(); else { scrollMem[location.hash.slice(1) || "/"] = window.scrollY; navByClick = true; location.hash = hash; } }
  function rerender() { route(); }
  // a redraw nobody asked for (new live prices, a new build, the profile from another device): never while someone is typing or
  // editing, not on pages without live prices, and the stock page puts its chart back the way it was
  let refreshT = null, usedAt = 0;
  for (const ev of ["keydown", "input", "pointerdown"]) window.addEventListener(ev, () => { usedAt = Date.now(); }, { passive: true, capture: true });
  function refresh() {
    clearTimeout(refreshT); refreshT = null;
    const sec = location.hash.slice(2).split(/[/?]/)[0], a = document.activeElement;
    if (sec === "backtest" || sec === "learn") return;
    const typing = Date.now() - usedAt < 60000 && a && app().contains(a) && a.matches("input:not([type=checkbox]):not([type=radio]):not([type=button]), textarea, select");
    const editing = $$(".editor input:not([type=checkbox]), .pa-form input, .pa-form textarea, .pa-e-lvl").some((e) => e.offsetParent && (e.matches(".pa-e-lvl") || e.value !== e.defaultValue));
    if (typing || editing) { refreshT = setTimeout(refresh, 5000); return; }
    S.auto = true;           // (the page reads it before its first wait)
    route();
    S.auto = false;
  }

  let routeSeq = 0;
  async function route() {
    const h = location.hash.slice(1) || "/";
    const myRoute = ++routeSeq;
    const [path, qs] = h.split("?");
    const q = new URLSearchParams(qs || "");
    const parts = path.split("/").filter(Boolean);
    const section = parts[0] || "home";
    $$(".nav a").forEach((a) => a.classList.toggle("on", a.dataset.nav === ({ home: "home", s: "screens", stock: "screens", market: "market", alerts: "alerts", "price-alerts": "palerts", backtest: "backtest", watchlist: "watchlist", learn: "learn" }[section] || "")));
    const back = !navByClick && scrollMem[h] != null;     // Back / Forward: return to where you were on that page
    navByClick = false;
    if (!back) window.scrollTo({ top: section === "s" ? window.scrollY : 0 });
    const backY = back ? scrollMem[h] : 0;
    let placed = false;
    if (back) {
      userMoved = false;
      const t0 = Date.now();
      const place = () => {
        if (myRoute !== routeSeq || userMoved || placed) return;
        if (document.documentElement.scrollHeight >= backY + window.innerHeight - 40) { window.scrollTo({ top: backY }); if (Math.abs(window.scrollY - backY) < 50) placed = true; }
        if (!placed && Date.now() - t0 < 15000) setTimeout(place, 60);
      };
      setTimeout(place, 30);
    }
    try {
      if (section === "home") await homePage(q);
      else if (section === "s" && /^all-(nse|bse)$/.test(parts[1] || "")) await allStocksPage(parts[1].slice(4), q, myRoute);
      else if (section === "s") screensPage(parts[1] || Object.values(S.R.screens)[0].slug, q);
      else if (section === "stock") await stockPage(decodeURIComponent(parts[1] || ""));
      else if (section === "market") await marketPage(parts[1], q);
      else if (section === "backtest") await backtestPage(q);
      else if (section === "watchlist") watchlistPage();
      else if (section === "alerts") alertsPage(q);
      else if (section === "price-alerts") priceAlertsPage(q);
      else if (section === "learn") learnPage(q);
      else screensPage(Object.values(S.R.screens)[0].slug, q);
    } catch (e) {
      if (myRoute !== routeSeq) return;        // the user already moved to another page: drop this one quietly
      console.error(e);
      app().innerHTML = `<p class="neg">Something went wrong: ${esc(e.message)}</p>`;
    }
    if (back && myRoute === routeSeq) {
      const go2 = () => { if (myRoute === routeSeq && !userMoved) { placed = true; window.scrollTo({ top: backY }); } };
      go2(); requestAnimationFrame(go2); setTimeout(go2, 150);   // again once late images/charts have sized the page
    }
  }
  // remember each page's scroll position, so Back returns to the same card
  const scrollMem = {};
  let navByClick = false, scrollT = null, userMoved = false;     // userMoved: never pull the page back from under someone scrolling
  for (const ev of ["wheel", "touchmove", "keydown", "pointerdown"]) window.addEventListener(ev, () => { userMoved = true; }, { passive: true, capture: true });
  history.scrollRestoration = "manual";
  window.addEventListener("scroll", () => { clearTimeout(scrollT); const h = location.hash.slice(1) || "/"; scrollT = setTimeout(() => { if ((location.hash.slice(1) || "/") === h) scrollMem[h] = window.scrollY; }, 80); }, { passive: true });
  document.addEventListener("click", (e) => { const a = e.target.closest && e.target.closest('a[href^="#"]'); if (a) { scrollMem[location.hash.slice(1) || "/"] = window.scrollY; navByClick = (a.getAttribute("href").slice(1) || "/") !== (location.hash.slice(1) || "/"); } }, true);   // a link to the page already open changes nothing

  let resizeT = null;
  ["pointerdown", "keydown"].forEach((k) => document.addEventListener(k, (e) => S.closePop && $(".sp-pop") && S.closePop(e)));
  window.addEventListener("resize", () => {
    clearTimeout(resizeT);
    resizeT = setTimeout(() => { if ($("#bigcard") && S.fitBig) S.fitBig(); $$("canvas").forEach((c) => c._re && c._re()); }, 150);     // every chart, or it stays stretched
  });

  async function start() {
    // this user's saved data from GitHub runs alongside the data download; the page shows as soon as the data is in
    const pulled = sync.pull();
    setupTips(); setupTheme(); setupSearch(); updateWlCount(); setupWhatsNew(); setupProfiles();
    // another device may have changed this user: check again whenever the tab comes back; save before it goes away
    document.addEventListener("visibilitychange", async () => {
      if (!sync.on) return;
      if (document.visibilityState === "hidden") { if (sync.dirty) sync.push(); return; }
      if (sync.dirty) return;
      if (await sync.pull()) { updateWlCount(); if (typeof updateAlertCount === "function") { updateAlertCount(); updatePaCount(); } setupProfiles(); refresh(); }
    });
    for (let k = 1; ; k++) {
      try { await loadMain(); break; } catch (e) {
        app().innerHTML = `<div class="loading">The data didn't load. Check your connection: it keeps trying by itself.<br><br><button class="btn primary" id="ld-again">Try again</button></div>`;
        $("#ld-again").onclick = () => location.reload();
        // again after a few seconds, or as soon as the connection is back
        await new Promise((next) => { const t = setTimeout(next, Math.min(2000 * k, 15000)); window.addEventListener("online", () => { clearTimeout(t); next(); }, { once: true }); });
      }
    }
    updateAlertCount(); updatePaCount();
    window.addEventListener("hashchange", route);
    route();
    // then, without holding the page up: the profile from GitHub, and today's delayed prices
    pulled.then((changed) => { if (changed) { updateWlCount(); updateAlertCount(); updatePaCount(); setupProfiles(); refresh(); } checkPriceAlerts(); });
    loadLive().then(() => { liveAt = Date.now(); if (liveOn()) { for (const [s, d] of Object.entries(S.charts)) liveBar(s, d); refresh(); } checkPriceAlerts(); });
    setInterval(() => newPrices((marketIsOpen() || (liveOn() && S.live.open) ? 3 : 10) * 60 * 1000 - 5000), 60 * 1000);
    setInterval(() => checkNewBuild(), 10 * 60 * 1000);
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") { newPrices(60 * 1000); checkNewBuild(); } });
  }
  // a page left open picks up the evening build by itself: every 10 minutes, and whenever the tab comes back
  let lastBuildCheck = 0;
  // force: a chart file is newer than this page, so don't wait for the usual minute between checks
  let buildCheck = null, lastForced = 0;
  function checkNewBuild(force) {
    if (buildCheck) return buildCheck;
    if (force ? Date.now() - lastForced < 15000 : Date.now() - lastBuildCheck < 60000) return Promise.resolve();
    if (force) lastForced = Date.now();
    lastBuildCheck = Date.now();
    return (buildCheck = loadNewBuild().finally(() => { buildCheck = null; }));
  }
  async function loadNewBuild() {
    try {
      const r = await fetch("data/results.json?t=" + Date.now(), { cache: "no-store" });
      if (!r.ok) return;
      const j = await r.json();
      if (!j.generated || j.generated === S.R.generated) return;
      S.charts = {}; S.market = null; S.breadth = null; S.tf = null; S.allStocks = null; S.bt = {}; S.ann = null;
      await loadMain();
      await loadLive();
      updateAlertCount(); checkPriceAlerts();
      refresh();
    } catch (e) { /* offline: try again later */ }
  }
  start();
})();
