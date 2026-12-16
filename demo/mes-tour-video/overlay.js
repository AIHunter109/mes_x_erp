// overlay.js: the tour's on-screen layer, injected into every page of the recording.
//
// Passed to Clipy as --init-script, so it runs before the MES page's own scripts on every load (including the first
// one, which happens before the driver attaches). The driver (record_tour.mjs) calls window.__tour.* to show:
//   - captions (one line plus an optional smaller line) at the bottom
//   - a chapter chip at the top left ("2 · On the shop floor")
//   - full-screen title and chapter cards, optionally with a product photo
//   - a pointer that follows the real mouse (headless Chromium draws none) and a ripple on every click
//   - a spotlight ring around an element, and a smooth zoom into it
//   - the label sheet: the barcodes printed on the parts, with each part's photo, the label being scanned highlighted
// Nothing here talks to ERPNext or changes what the MES does; it only draws on top of the page.
(function () {
  "use strict";
  if (window.__tour) return;
  const COVER_KEY = "mes-tour:cover";
  const STATE_KEY = "mes-tour:state";
  const BRAND = "#f2711c";

  const css = `
  #tour-root{position:fixed;inset:0;pointer-events:none;z-index:2147483600;font:15px/1.35 "Segoe UI",system-ui,-apple-system,Roboto,sans-serif}
  #tour-root *{box-sizing:border-box}
  .tour-cap{position:absolute;left:50%;bottom:34px;transform:translate(-50%,16px);opacity:0;max-width:min(1100px,86vw);
    background:rgba(17,22,31,.92);color:#fff;border-radius:14px;padding:14px 24px 15px;box-shadow:0 10px 34px rgba(0,0,0,.28);
    transition:opacity .35s ease,transform .35s ease;text-align:center;border-left:5px solid ${BRAND}}
  .tour-cap.on{opacity:1;transform:translate(-50%,0)}
  .tour-cap b{display:block;font-size:22px;font-weight:600;letter-spacing:.005em}
  .tour-cap span{display:block;font-size:15px;color:#c9d2de;margin-top:4px}
  .tour-cap.right{left:calc(50% - 210px)}
  .tour-chip{position:absolute;left:18px;top:62px;background:rgba(17,22,31,.86);color:#fff;border-radius:999px;padding:6px 14px 6px 8px;
    font-size:13px;font-weight:600;display:flex;gap:8px;align-items:center;opacity:0;transition:opacity .4s}
  .tour-chip.on{opacity:1}
  .tour-chip i{font-style:normal;background:${BRAND};border-radius:999px;width:22px;height:22px;display:grid;place-items:center}
  .tour-card{position:absolute;inset:0;background:radial-gradient(1200px 700px at 30% 20%,#1d2a3d 0%,#0e141d 70%);color:#fff;
    display:grid;grid-template-columns:1fr auto;align-items:center;gap:40px;padding:0 9vw;opacity:0;transition:opacity .55s ease;pointer-events:auto}
  .tour-card.on{opacity:1}
  .tour-card.solo{grid-template-columns:1fr}
  .tour-card .k{color:${BRAND};font-weight:700;letter-spacing:.14em;text-transform:uppercase;font-size:15px}
  .tour-card h1{font-size:54px;line-height:1.08;margin:14px 0 14px;font-weight:700;letter-spacing:-.01em}
  .tour-card p{font-size:21px;color:#c3ccd8;max-width:760px;margin:0}
  .tour-card ul{list-style:none;padding:0;margin:26px 0 0;display:grid;gap:10px;font-size:18px;color:#dfe6ef}
  .tour-card li{display:flex;gap:12px;align-items:center}
  .tour-card li i{font-style:normal;width:28px;height:28px;border-radius:999px;background:#25344a;display:grid;place-items:center;font-size:14px;color:${BRAND};font-weight:700}
  .tour-card figure{margin:0;width:min(34vw,440px);aspect-ratio:1;border-radius:22px;overflow:hidden;background:#e9ecef;box-shadow:0 30px 70px rgba(0,0,0,.45)}
  .tour-card figure img{width:100%;height:100%;object-fit:cover}
  .tour-card figcaption{font-size:14px;color:#9fb0c4;margin-top:12px;text-align:center}
  .tour-ptr{position:absolute;left:0;top:0;width:26px;height:26px;transform:translate(-3px,-2px);transition:opacity .3s;opacity:0;
    filter:drop-shadow(0 2px 3px rgba(0,0,0,.35))}
  .tour-ptr.on{opacity:1}
  .tour-rip{position:absolute;width:46px;height:46px;margin:-23px 0 0 -23px;border-radius:50%;border:3px solid ${BRAND};
    animation:tour-rip .55s ease-out forwards}
  @keyframes tour-rip{from{transform:scale(.3);opacity:1}to{transform:scale(1.5);opacity:0}}
  .tour-spot{position:absolute;border-radius:12px;box-shadow:0 0 0 4px ${BRAND},0 0 0 9999px rgba(10,14,20,.38);transition:all .45s ease;opacity:0}
  .tour-spot.on{opacity:1}
  .tour-labels{position:absolute;top:0;right:0;bottom:0;width:420px;background:#fffdf7;border-left:1px solid #e3d9c4;
    box-shadow:-14px 0 40px rgba(0,0,0,.18);transform:translateX(102%);transition:transform .5s cubic-bezier(.2,.8,.2,1);display:flex;flex-direction:column}
  .tour-labels.on{transform:none}
  .tour-labels header{background:#1b2430;color:#fff;padding:12px 16px;font-weight:600;font-size:14px;display:flex;gap:8px;align-items:center}
  .tour-labels header small{font-weight:400;color:#aeb8c6;margin-left:auto}
  .tour-labels .list{overflow:hidden;padding:12px;display:grid;gap:10px;align-content:start;position:relative;flex:1}
  .tour-lab{display:grid;grid-template-columns:74px 1fr;gap:10px;align-items:center;background:#fff;border:1.5px solid #e6dcc8;border-radius:10px;padding:8px 10px;transition:all .3s}
  .tour-lab img.ph{width:74px;height:74px;object-fit:cover;border-radius:8px;background:#eef0f2}
  .tour-lab .nm{font-size:13px;font-weight:600;color:#1b2430;line-height:1.2}
  .tour-lab .md{font-size:11px;color:#7b8592;margin-top:1px}
  .tour-lab svg{display:block;width:100%;height:40px;margin-top:6px}
  .tour-lab .cd{font:12px Consolas,ui-monospace,monospace;color:#1b2430;margin-top:2px;letter-spacing:.04em}
  .tour-lab.cur{border-color:${BRAND};box-shadow:0 0 0 3px rgba(242,113,28,.25);transform:scale(1.02)}
  .tour-lab.done{opacity:.55}
  .tour-lab.done .cd:after{content:"  \\2713 scanned";color:#2e9e5b;font-family:"Segoe UI",sans-serif;font-weight:600}
  .tour-lab .beam{position:absolute;left:0;right:0;height:3px;background:rgba(230,40,40,.85);box-shadow:0 0 10px rgba(255,0,0,.8);top:0;opacity:0}
  .tour-lab.cur .beam{animation:tour-beam .7s ease-in-out 2}
  .tour-lab .bcw{position:relative}
  @keyframes tour-beam{0%{top:4px;opacity:1}50%{top:36px;opacity:1}100%{top:4px;opacity:0}}
  .tour-flash{position:absolute;inset:0;background:#fff;opacity:0;pointer-events:none}
  .tour-flash.go{animation:tour-fl .35s ease-out}
  @keyframes tour-fl{from{opacity:.5}to{opacity:0}}
  html.tour-zoomable body{transition:transform .9s cubic-bezier(.3,.7,.2,1);transform-origin:0 0}
  `;

  const POINTER = '<svg viewBox="0 0 26 26" width="26" height="26"><path d="M3 2 L3 21 L8.2 16.4 L11.6 24 L15 22.5 L11.7 15 L19 15 Z" fill="#fff" stroke="#111" stroke-width="1.6" stroke-linejoin="round"/></svg>';

  // ---------------------------------------------------------------- Code 128-B (same table as make_station_demo.py)
  const C128 = ("212222 222122 222221 121223 121322 131222 122213 122312 132212 221213 221312 231212 112232 122132 122231 113222 " +
    "123122 123221 223211 221132 221231 213212 223112 312131 311222 321122 321221 312212 322112 322211 212123 212321 " +
    "232121 111323 131123 131321 112313 132113 132311 211313 231113 231311 112133 112331 132131 113123 113321 133121 " +
    "313121 211331 231131 213113 213311 213131 311123 311321 331121 312113 312311 332111 314111 221411 431111 111224 " +
    "111422 121124 121421 141122 141221 112214 112412 122114 122411 142112 142211 241211 221114 413111 241112 134111 " +
    "111242 121142 121241 114212 124112 124211 411212 421112 421211 212141 214121 412121 111143 111341 131141 114113 " +
    "114311 411113 411311 113141 114131 311141 411131 211412 211214 211232").split(" ");
  function code128(text) {
    const vals = [104].concat(Array.from(String(text)).map((c) => Math.min(94, Math.max(0, c.charCodeAt(0) - 32))));
    let check = vals[0];
    for (let i = 1; i < vals.length; i++) check += i * vals[i];
    const widths = vals.concat([check % 103]).map((v) => C128[v]).join("") + "2331112";
    let x = 10, bars = "";
    for (let i = 0; i < widths.length; i++) {
      const w = +widths[i];
      if (i % 2 === 0) bars += '<rect x="' + x + '" y="0" width="' + w + '" height="1"/>';
      x += w;
    }
    return '<svg viewBox="0 0 ' + (x + 10) + ' 1" preserveAspectRatio="none" shape-rendering="crispEdges"><rect width="' + (x + 10) +
      '" height="1" fill="#fff"/><g fill="#111">' + bars + "</g></svg>";
  }

  const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  let root, cap, chip, card, ptr, spot, labels, flashEl;
  const st = { caption: null, chapter: null, labels: null, zoom: null };

  function save() {
    try { sessionStorage.setItem(STATE_KEY, JSON.stringify({ chapter: st.chapter })); } catch (e) { /* private mode */ }
  }

  function build() {
    if (root && root.isConnected) return;
    const style = document.createElement("style");
    style.id = "tour-style";
    style.textContent = css;
    (document.head || document.documentElement).appendChild(style);
    root = document.createElement("div");
    root.id = "tour-root";
    root.innerHTML = '<div class="tour-spot"></div><div class="tour-labels"></div><div class="tour-chip"></div><div class="tour-cap"></div>' +
      '<div class="tour-card solo"></div><div class="tour-ptr">' + POINTER + '</div><div class="tour-flash"></div>';
    // A sibling of <body>, so zooming the body never moves the overlay.
    document.documentElement.appendChild(root);
    document.documentElement.classList.add("tour-zoomable");
    [spot, labels, chip, cap, card, ptr, flashEl] = [".tour-spot", ".tour-labels", ".tour-chip", ".tour-cap", ".tour-card", ".tour-ptr", ".tour-flash"].map((s) => root.querySelector(s));
    let cover = null;
    try { cover = sessionStorage.getItem(COVER_KEY); } catch (e) { cover = null; }
    if (cover) { card.innerHTML = cover; card.classList.add("on"); }
    try { const saved = JSON.parse(sessionStorage.getItem(STATE_KEY) || "{}"); if (saved.chapter) setChapter(saved.chapter); } catch (e) { /* ignore */ }
    document.addEventListener("mousemove", (e) => { ptr.style.left = e.clientX + "px"; ptr.style.top = e.clientY + "px"; ptr.classList.add("on"); }, true);
    document.addEventListener("mousedown", (e) => {
      const r = document.createElement("div");
      r.className = "tour-rip"; r.style.left = e.clientX + "px"; r.style.top = e.clientY + "px";
      root.appendChild(r); setTimeout(() => r.remove(), 700);
    }, true);
  }

  function ready(fn) {
    if (document.documentElement && (document.head || document.body)) return fn();
    document.addEventListener("DOMContentLoaded", fn, { once: true });
  }

  function cardHtml(o) {
    const fig = o.image ? '<div><figure><img src="' + esc(o.image) + '" alt=""></figure>' + (o.imageCaption ? '<figcaption>' + esc(o.imageCaption) + "</figcaption>" : "") + "</div>" : "";
    const li = (o.points || []).map((p, i) => "<li><i>" + (i + 1) + "</i>" + esc(p) + "</li>").join("");
    return "<div>" + (o.kicker ? '<div class="k">' + esc(o.kicker) + "</div>" : "") + "<h1>" + esc(o.title || "") + "</h1>" +
      (o.text ? "<p>" + esc(o.text) + "</p>" : "") + (li ? "<ul>" + li + "</ul>" : "") + "</div>" + fig;
  }

  function setChapter(c) {
    st.chapter = c;
    if (!chip) return;
    if (!c) { chip.classList.remove("on"); return; }
    chip.innerHTML = "<i>" + esc(c.n) + "</i>" + esc(c.title);
    chip.classList.add("on");
  }

  function rectOf(target) {
    if (!target) return null;
    if (typeof target === "string") {
      const el = document.querySelector(target);
      if (!el) return null;
      target = el;
    }
    if (target.getBoundingClientRect) {
      const r = target.getBoundingClientRect();
      // getBoundingClientRect includes the zoom transform; undo it so the zoom math works on page coordinates.
      const z = st.zoom;
      if (!z) return { x: r.left, y: r.top, w: r.width, h: r.height };
      return { x: (r.left - z.tx) / z.s, y: (r.top - z.ty) / z.s, w: r.width / z.s, h: r.height / z.s };
    }
    return target;
  }

  const api = {
    /** Caption at the bottom. sub: an optional smaller second line. */
    caption(text, sub, opts) {
      build();
      if (!text) { cap.classList.remove("on"); st.caption = null; return; }
      const show = () => {
        cap.innerHTML = "<b>" + esc(text) + "</b>" + (sub ? "<span>" + esc(sub) + "</span>" : "");
        cap.classList.toggle("right", !!(opts && opts.avoidRight));
        cap.classList.add("on");
      };
      if (cap.classList.contains("on") && st.caption !== text) { cap.classList.remove("on"); setTimeout(show, 260); } else show();
      st.caption = text;
    },
    chapter(c) { build(); setChapter(c); save(); },
    /** Full-screen card. o: {kicker, title, text, points[], image, imageCaption}. persist: keep it over the next page load. */
    card(o, persist) {
      build();
      card.className = "tour-card" + (o && o.image ? "" : " solo");
      card.innerHTML = cardHtml(o || {});
      requestAnimationFrame(() => card.classList.add("on"));
      try { if (persist) sessionStorage.setItem(COVER_KEY, card.innerHTML); } catch (e) { /* ignore */ }
    },
    hideCard() {
      build();
      card.classList.remove("on");
      try { sessionStorage.removeItem(COVER_KEY); } catch (e) { /* ignore */ }
    },
    /** Keep a plain dark cover over the next page load, so a navigation never flashes white. */
    coverNext(o) {
      build();
      card.className = "tour-card" + (o && o.image ? "" : " solo");
      card.innerHTML = cardHtml(o || {});
      card.classList.add("on");
      try { sessionStorage.setItem(COVER_KEY, card.innerHTML); } catch (e) { /* ignore */ }
    },
    spot(target, pad) {
      build();
      const r = rectOf(target);
      if (!r) { spot.classList.remove("on"); return false; }
      const p = pad == null ? 8 : pad;
      const z = st.zoom || { s: 1, tx: 0, ty: 0 };
      Object.assign(spot.style, { left: (r.x * z.s + z.tx - p) + "px", top: (r.y * z.s + z.ty - p) + "px", width: (r.w * z.s + 2 * p) + "px", height: (r.h * z.s + 2 * p) + "px" });
      spot.classList.add("on");
      return true;
    },
    unspot() { build(); spot.classList.remove("on"); },
    /** Zoom the page so `target` fills about `fill` of the viewport (never more than maxScale). */
    zoom(target, fill, maxScale) {
      build();
      const r = rectOf(target);
      if (!r) return false;
      const vw = innerWidth, vh = innerHeight, f = fill || 0.7;
      const s = Math.max(1, Math.min(maxScale || 1.8, (vw * f) / r.w, (vh * f) / r.h));
      let tx = vw / 2 - (r.x + r.w / 2) * s, ty = vh / 2 - (r.y + r.h / 2) * s;
      tx = Math.min(0, Math.max(vw - vw * s, tx));
      ty = Math.min(0, Math.max(vh - document.documentElement.scrollHeight * s, ty));
      st.zoom = { s: s, tx: tx, ty: ty };
      document.body.style.transform = "translate(" + tx + "px," + ty + "px) scale(" + s + ")";
      return true;
    },
    unzoom() { build(); st.zoom = null; if (document.body) document.body.style.transform = ""; },
    /** The label sheet. items: [{code, name, mode, image}] */
    labels(title, items, sub) {
      build();
      st.labels = items;
      labels.innerHTML = "<header>&#127991; " + esc(title) + (sub ? "<small>" + esc(sub) + "</small>" : "") + '</header><div class="list">' +
        items.map((x, i) => '<div class="tour-lab" data-i="' + i + '">' + (x.image ? '<img class="ph" src="' + esc(x.image) + '" alt="">' : '<div class="ph"></div>') +
          '<div><div class="nm">' + esc(x.name) + '</div><div class="md">' + esc(x.mode || "") + '</div><div class="bcw">' + code128(x.code) +
          '<div class="beam"></div></div><div class="cd">' + esc(x.code) + "</div></div></div>").join("") + "</div>";
      labels.classList.add("on");
    },
    /** Highlight label i (scrolling the list so it is in view) and show the scanner beam. */
    labelScan(i) {
      build();
      const all = labels.querySelectorAll(".tour-lab");
      all.forEach((el, k) => el.classList.toggle("cur", k === i));
      const el = all[i];
      if (el) {
        const list = labels.querySelector(".list");
        const off = Math.max(0, el.offsetTop - 60);
        Array.from(list.children).forEach((c) => { c.style.transition = "transform .45s ease"; c.style.transform = "translateY(" + (-off) + "px)"; });
      }
    },
    labelDone(i) { build(); const el = labels.querySelectorAll(".tour-lab")[i]; if (el) { el.classList.remove("cur"); el.classList.add("done"); } },
    hideLabels() { build(); labels.classList.remove("on"); },
    flash() { build(); flashEl.classList.remove("go"); void flashEl.offsetWidth; flashEl.classList.add("go"); },
    hidePointer() { build(); ptr.classList.remove("on"); },
    rect(sel) { const r = rectOf(sel); return r ? { x: r.x, y: r.y, w: r.w, h: r.h } : null; },
  };

  window.__tour = api;
  ready(build);
})();
