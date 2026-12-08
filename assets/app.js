/* Bản Tin Vàng & Kinh Tế — đọc data/*.json và hiển thị.
 * Mọi nội dung từ dữ liệu (tin RSS, văn bản AI) được gắn bằng textContent, không dùng innerHTML.
 */
"use strict";

(() => {
  const TZ = "Asia/Ho_Chi_Minh";

  const CATEGORIES = {
    "vang": "Vàng",
    "tien-te": "Tiền tệ – Ngân hàng",
    "chung-khoan": "Chứng khoán",
    "vi-mo": "Vĩ mô",
    "doanh-nghiep": "Doanh nghiệp",
    "bat-dong-san": "Bất động sản",
    "hang-hoa": "Hàng hóa – Năng lượng",
    "quoc-te": "Quốc tế",
  };

  const state = { dates: [], current: null, filter: "all", report: null };

  // ------------------------------------------------------------------ tiện ích DOM

  const $ = (sel) => document.querySelector(sel);

  function h(tag, props, ...children) {
    const node = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v == null || v === false) continue;
        if (k === "class") node.className = v;
        else if (k === "text") node.textContent = v;
        else if (k === "style") node.setAttribute("style", v);
        else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
        else node.setAttribute(k, v === true ? "" : String(v));
      }
    }
    for (const c of children.flat()) {
      if (c == null || c === false || c === "") continue;
      node.append(c instanceof Node ? c : String(c));
    }
    return node;
  }

  /** replaceChildren nhưng bỏ qua null/false (replaceChildren sẽ in chữ "null"). */
  function fill(el, ...nodes) {
    el.replaceChildren(...nodes.flat().filter((n) => n != null && n !== false && n !== ""));
  }

  function safeUrl(u) {
    try {
      const url = new URL(u);
      return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
    } catch {
      return null;
    }
  }

  function extLink(url, text, cls) {
    const href = safeUrl(url);
    return href
      ? h("a", { href, target: "_blank", rel: "noopener noreferrer", class: cls }, text)
      : h("span", { class: cls }, text);
  }

  // ------------------------------------------------------------------ định dạng số & ngày

  const nf = (min, max = min) =>
    new Intl.NumberFormat("vi-VN", { minimumFractionDigits: min, maximumFractionDigits: max });
  const NF = { m2: nf(2), chg: nf(0, 2), usd: nf(1), int: nf(0), d2: nf(2), pct: nf(2) };

  const million = (v) => (v == null ? "—" : NF.m2.format(v / 1e6));

  /** Mũi tên tăng/giảm. fmt: hàm định dạng giá trị tuyệt đối. */
  function change(v, fmt, { suffix = "", label = "" } = {}) {
    if (v == null || Number.isNaN(v)) return null;
    if (v === 0) return h("span", { class: "chg flat", title: label ? `${label}: không đổi` : null }, "—");
    const up = v > 0;
    const text = `${up ? "▲" : "▼"} ${fmt(Math.abs(v))}${suffix}`;
    return h("span", {
      class: `chg ${up ? "up" : "down"}`,
      title: label ? `${label}: ${up ? "tăng" : "giảm"} ${fmt(Math.abs(v))}${suffix}` : null,
    }, text);
  }

  const dateOf = (ymd) => new Date(`${ymd}T12:00:00+07:00`);

  function parts(date, opts) {
    const out = {};
    for (const p of new Intl.DateTimeFormat("vi-VN", { timeZone: TZ, ...opts }).formatToParts(date)) out[p.type] = p.value;
    return out;
  }

  function fmtDay(ymd) {
    const p = parts(dateOf(ymd), { weekday: "long", day: "2-digit", month: "2-digit", year: "numeric" });
    const weekday = p.weekday ? p.weekday.charAt(0).toUpperCase() + p.weekday.slice(1) : "";
    return `${weekday}, ${p.day}/${p.month}/${p.year}`;
  }

  function fmtShortDay(ymd) {
    const p = parts(dateOf(ymd), { day: "2-digit", month: "2-digit", year: "numeric" });
    return `${p.day}/${p.month}/${p.year}`;
  }

  function fmtStamp(iso, withYear = false) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    const p = parts(d, { hour: "2-digit", minute: "2-digit", day: "2-digit", month: "2-digit", year: "numeric", hourCycle: "h23" });
    return `${p.hour}:${p.minute} ${p.day}/${p.month}${withYear ? "/" + p.year : ""}`;
  }

  // ------------------------------------------------------------------ tải dữ liệu

  async function loadJSON(url) {
    const res = await fetch(url, { cache: "no-cache" });
    if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
    return res.json();
  }

  function setStatus(text, kind = "") {
    const el = $("#status");
    el.className = `status${kind ? " is-" + kind : ""}`;
    el.textContent = text || "";
  }

  function toggleSections(show) {
    for (const id of ["#overview-section", "#rail", "#stories"]) $(id).hidden = !show;
  }

  async function init() {
    bindUI();
    try {
      const idx = await loadJSON("data/index.json");
      state.dates = Array.isArray(idx.dates) ? idx.dates : [];
    } catch {
      state.dates = [];
    }
    const wanted = new URLSearchParams(location.search).get("d");
    await show(wanted && state.dates.includes(wanted) ? wanted : null, false);
  }

  async function show(date, push = true) {
    setStatus("Đang tải bản tin…");
    try {
      const url = date ? `data/archive/${date}.json` : "data/latest.json";
      const report = await loadJSON(url);
      state.report = report;
      state.current = report.date;
      if (!state.dates.includes(report.date)) state.dates = [report.date, ...state.dates].sort().reverse();
      if (push) {
        const u = new URL(location.href);
        if (report.date === state.dates[0]) u.searchParams.delete("d");
        else u.searchParams.set("d", report.date);
        history.pushState({ date: report.date }, "", u);
      }
      render(report);
    } catch (err) {
      console.error(err);
      toggleSections(false);
      const local = location.protocol === "file:";
      setStatus(
        local
          ? "Không đọc được dữ liệu khi mở trực tiếp file HTML. Hãy chạy một máy chủ web tĩnh, ví dụ: python -m http.server, rồi mở http://localhost:8000."
          : "Chưa có dữ liệu bản tin. Bản tin đầu tiên sẽ được tạo lúc 08:00 sáng (giờ Việt Nam).",
        "error",
      );
    }
  }

  // ------------------------------------------------------------------ hiển thị

  function render(r) {
    document.title = `Bản tin ${fmtShortDay(r.date)} · Vàng & Kinh Tế`;
    $("#edition-date").textContent = fmtDay(r.date);
    renderNav();
    renderTicker(r.market || {});
    renderOverview(r);
    renderGoldDomestic(r.market || {});
    renderGoldWorld(r.market || {});
    renderFx(r.market || {});
    renderAiCards(r);
    renderStories(r);
    renderFooter(r);
    toggleSections(true);

    if (r.ai && r.ai.enabled) setStatus("");
    else setStatus(
      "Hôm nay chưa có phần tóm tắt AI. Danh sách dưới đây được xếp hạng tự động theo mức độ liên quan, nội dung là phần mở đầu (sapo) của bài báo gốc.",
      "warn",
    );
  }

  function renderNav() {
    const sel = $("#date-select");
    fill(sel, ...state.dates.map((d, i) =>
      h("option", { value: d }, i === 0 ? `${fmtShortDay(d)} (mới nhất)` : fmtShortDay(d))));
    sel.value = state.current;
    const i = state.dates.indexOf(state.current);
    $("#prev-day").disabled = i < 0 || i >= state.dates.length - 1;
    $("#next-day").disabled = i <= 0;
  }

  function tick(label, value, unit, chg) {
    return h("div", { class: "tick" },
      h("span", { class: "tick-label" }, label),
      h("span", { class: "tick-value" }, value, unit ? h("small", null, unit) : null),
      chg);
  }

  function renderTicker(m) {
    const items = [];
    const rows = (m.gold_domestic && m.gold_domestic.rows) || [];
    const bar = rows.find((x) => x.name === "Vàng miếng SJC");
    const ring = rows.find((x) => x.name.startsWith("Vàng nhẫn"));
    const fmtChg = (v) => NF.chg.format(v / 1e6);
    if (bar) items.push(tick("Vàng miếng SJC · bán", million(bar.sell), "tr", change(bar.sell_change, fmtChg)));
    if (ring) items.push(tick("Vàng nhẫn SJC · bán", million(ring.sell), "tr", change(ring.sell_change, fmtChg)));
    if (m.gold_world) items.push(tick("Vàng thế giới", NF.usd.format(m.gold_world.price), "USD/oz",
      change(m.gold_world.change_pct, (v) => NF.pct.format(v), { suffix: "%" })));
    if (m.derived && m.derived.spread_sjc_vs_world != null)
      items.push(tick("Chênh lệch SJC – thế giới", million(m.derived.spread_sjc_vs_world), "tr"));
    const usd = m.fx && m.fx.rows && m.fx.rows.find((x) => x.code === "USD");
    if (usd) items.push(tick("USD/VND · Vietcombank bán", NF.int.format(usd.sell), "",
      change(usd.sell_change, (v) => NF.int.format(v))));
    fill($("#ticker"), ...items);
    $(".ticker").hidden = items.length === 0;
  }

  function renderOverview(r) {
    const sec = $("#overview-section");
    const hasOverview = Boolean(r.overview);
    $("#overview").textContent = r.overview || "";
    $("#overview").hidden = !hasOverview;
    const hl = r.highlights || [];
    fill($("#highlights"), ...hl.map((t) => h("li", null, t)));
    $("#highlights").hidden = hl.length === 0;
    sec.dataset.empty = String(!hasOverview && hl.length === 0);
    sec.style.display = !hasOverview && hl.length === 0 ? "none" : "";
  }

  function sourceLine(src, extra) {
    if (!src) return null;
    const updated = src.updated ? ` · cập nhật ${fmtStamp(src.updated, true)}` : "";
    return h("p", { class: "src" }, "Nguồn: ", extLink(src.url, src.source), extra || "", updated);
  }

  function renderGoldDomestic(m) {
    const box = $("#gold-domestic");
    const g = m.gold_domestic;
    if (!g || !g.rows || !g.rows.length) {
      fill(box, h("p", { class: "empty-note" }, "Chưa lấy được giá vàng trong nước."));
      return;
    }
    const fmtChg = (v) => NF.chg.format(v / 1e6);
    const table = h("table", { class: "mtable" },
      h("thead", null, h("tr", null, h("th", { scope: "col" }, "Loại"), h("th", { scope: "col" }, "Mua vào"), h("th", { scope: "col" }, "Bán ra"))),
      h("tbody", null, g.rows.map((row) => h("tr", null,
        h("th", { scope: "row" }, row.name),
        h("td", null, million(row.buy), change(row.buy_change, fmtChg, { label: "Mua vào" })),
        h("td", null, million(row.sell), change(row.sell_change, fmtChg, { label: "Bán ra" })),
      ))));
    const cmp = m.compared_with ? h("p", { class: "subnote" }, `Thay đổi so với bản tin ${fmtShortDay(m.compared_with)}.`) : null;
    fill(box, table, sourceLine(g, g.branch ? ` (${g.branch})` : ""), cmp);
  }

  function renderGoldWorld(m) {
    const box = $("#gold-world");
    const w = m.gold_world;
    if (!w) {
      fill(box, h("p", { class: "empty-note" }, "Chưa lấy được giá vàng thế giới."));
      return;
    }
    const chg = w.change != null
      ? change(w.change, (v) => `${NF.usd.format(v)} (${NF.pct.format(Math.abs(w.change_pct))}%)`)
      : null;
    const kv = [];
    if (m.derived) {
      kv.push(h("dt", null, "Quy đổi theo tỷ giá VCB"), h("dd", null, `${million(m.derived.world_vnd_per_luong)} tr/lượng`));
      if (m.derived.spread_sjc_vs_world != null)
        kv.push(h("dt", null, "Vàng miếng SJC cao hơn"), h("dd", null, `${million(m.derived.spread_sjc_vs_world)} tr/lượng`));
    }
    fill(box, 
      h("div", { class: "big-number" }, h("strong", null, NF.usd.format(w.price)), chg),
      h("p", { class: "subnote" }, w.label || ""),
      kv.length ? h("dl", { class: "kv" }, kv) : null,
      kv.length ? h("p", { class: "subnote", style: "margin-top:8px" }, "Quy đổi chưa gồm thuế, phí; 1 lượng = 37,5 g.") : null,
      sourceLine(w),
    );
  }

  function renderFx(m) {
    const box = $("#fx");
    const fx = m.fx;
    if (!fx || !fx.rows || !fx.rows.length) {
      fill(box, h("p", { class: "empty-note" }, "Chưa lấy được tỷ giá."));
      return;
    }
    const fmt = (code, v) => (v == null ? "—" : (code === "JPY" ? NF.d2 : NF.int).format(v));
    const table = h("table", { class: "mtable" },
      h("thead", null, h("tr", null, h("th", { scope: "col" }, "Ngoại tệ"), h("th", { scope: "col" }, "Mua CK"), h("th", { scope: "col" }, "Bán ra"))),
      h("tbody", null, fx.rows.map((row) => h("tr", null,
        h("th", { scope: "row" }, row.code),
        h("td", null, fmt(row.code, row.transfer)),
        h("td", null, fmt(row.code, row.sell), change(row.sell_change, (v) => fmt(row.code, v), { label: "Bán ra" })),
      ))));
    fill(box, table, sourceLine(fx));
  }

  function renderAiCards(r) {
    $("#gold-outlook").textContent = r.gold_outlook || "";
    $("#outlook-card").hidden = !r.gold_outlook;
    const wl = r.watchlist || [];
    fill($("#watchlist"), ...wl.map((t) => h("li", null, t)));
    $("#watch-card").hidden = wl.length === 0;
  }

  function renderStories(r) {
    const items = r.items || [];
    const list = $("#story-list");
    fill(list, ...items.map((it, i) => storyNode(it, i)));

    // Bộ lọc chủ đề
    const counts = {};
    for (const it of items) counts[it.category] = (counts[it.category] || 0) + 1;
    if (state.filter !== "all" && !counts[state.filter]) state.filter = "all";
    const btn = (key, label, n) => h("button", {
      type: "button", class: "filter-btn", "data-filter": key,
      "aria-pressed": String(state.filter === key),
      onclick: () => { state.filter = key; applyFilter(); },
    }, label, h("span", { class: "count" }, String(n)));
    const order = Object.keys(CATEGORIES).filter((k) => counts[k]);
    fill($("#filters"), btn("all", "Tất cả", items.length), ...order.map((k) => btn(k, CATEGORIES[k], counts[k])));
    $("#filters").hidden = order.length < 2;
    applyFilter();
  }

  function storyNode(it, i) {
    const cat = CATEGORIES[it.category] ? it.category : "vi-mo";
    const src = it.source || {};
    const meta = h("div", { class: "story-meta" },
      h("span", { class: `cat cat-${cat}` }, CATEGORIES[cat]),
      src.published ? h("time", { datetime: src.published }, fmtStamp(src.published)) : null,
      !it.ai ? h("span", { class: "raw-note" }, "sapo gốc") : null,
    );

    const figures = (it.key_figures || []).length
      ? h("ul", { class: "figures", "aria-label": "Số liệu chính" }, it.key_figures.map((f) => h("li", null, f)))
      : null;

    const also = (it.also || []).filter((a) => safeUrl(a.url));
    const cite = h("p", { class: "cite" },
      "Nguồn: ", extLink(src.url, src.name || "Bài gốc"),
      it.original_title && it.original_title !== it.headline
        ? [" — ", h("span", { class: "orig" }, `“${it.original_title}”`)]
        : null,
      also.length
        ? h("span", { class: "also" }, "Cùng đưa tin: ",
          also.flatMap((a, k) => (k ? [", ", extLink(a.url, a.name)] : [extLink(a.url, a.name)])))
        : null,
    );

    return h("li", {
      class: `story${it.rank === 1 ? " is-top" : ""}`,
      "data-cat": cat,
      style: `--i:${i}`,
    },
    h("div", { class: "story-rank", "aria-hidden": "true" }, String(it.rank || i + 1).padStart(2, "0")),
    h("article", { class: "story-body" },
      meta,
      h("h3", { class: "story-title" }, extLink(src.url, it.headline)),
      h("p", { class: "story-summary" }, it.summary),
      figures,
      it.impact ? h("p", { class: "impact" }, h("b", null, "Tác động"), it.impact) : null,
      cite,
    ));
  }

  function applyFilter() {
    for (const b of document.querySelectorAll(".filter-btn")) b.setAttribute("aria-pressed", String(b.dataset.filter === state.filter));
    for (const li of document.querySelectorAll(".story")) li.hidden = state.filter !== "all" && li.dataset.cat !== state.filter;
  }

  function renderFooter(r) {
    const list = (r.sources || []).map((s) => h("li", null,
      extLink(s.home, s.name, s.ok ? "" : "off")));
    fill($("#source-list"), ...list);

    const bits = [`Tạo lúc ${fmtStamp(r.generated_at, true)}`];
    if (r.stats) bits.push(`quét ${NF.int.format(r.stats.articles_recent)} bài trong ${r.stats.window_hours} giờ qua`);
    if (r.ai && r.ai.enabled && r.ai.model) bits.push(`mô hình ${r.ai.model}`);
    $("#run-meta").textContent = bits.join(" · ") + ".";
  }

  // ------------------------------------------------------------------ sự kiện

  function bindUI() {
    $("#theme-toggle").addEventListener("click", () => {
      const root = document.documentElement;
      const next = root.dataset.theme === "dark" ? "light" : "dark";
      root.dataset.theme = next;
      try { localStorage.setItem("theme", next); } catch { /* bỏ qua */ }
    });
    $("#prev-day").addEventListener("click", () => {
      const i = state.dates.indexOf(state.current);
      if (i >= 0 && i < state.dates.length - 1) show(state.dates[i + 1]);
    });
    $("#next-day").addEventListener("click", () => {
      const i = state.dates.indexOf(state.current);
      if (i > 0) show(state.dates[i - 1]);
    });
    $("#date-select").addEventListener("change", (e) => show(e.target.value));
    window.addEventListener("popstate", () => {
      const d = new URLSearchParams(location.search).get("d");
      show(d && state.dates.includes(d) ? d : null, false);
    });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
