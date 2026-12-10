/* Liquidity Pulse history: opens from the ticker on the home page (button, or the #liquidity-chart link).
 * Data comes from data/liquidity_ticker.json and data/_raw/liquidity_ticker_history.csv, read in the browser,
 * so the chart updates with each market-data refresh. Market liquidity gauge only. In-house model, not advice. */
(function () {
  'use strict';
  var L = window.LiquidityHistory;
  if (!L) return;
  var SVGNS = 'http://www.w3.org/2000/svg';
  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  var COLORS = { on: '#34d399', off: '#f87171', mid: '#8892b0', line: '#00d4ff' };

  var dlg, state = null, view = 'score', loading = null, opener = null, hoverIdx = null;

  function minus(n) { return String(n).replace('-', '\u2212'); }
  function signed(n) { return n > 0 ? '+' + n : minus(n); }
  function fmtDate(iso, withYear) {
    var p = iso.split('-');
    return MONTHS[+p[1] - 1] + ' ' + (+p[2]) + (withYear ? ', ' + p[0] : '');
  }
  function bandClass(b) { return b === 'Risk-On' ? 'lp-on' : (b === 'Risk-Off' ? 'lp-off' : 'lp-mid'); }
  function fmtRaw(id, v) {
    if (v == null) return '';
    if (id === 'net_liq') return '$' + (v / 1e6).toFixed(2) + 'T';
    if (id === 'truflation' || id === 'hy_oas') return v.toFixed(2) + '%';
    if (id === 'dxy') return v.toFixed(2);
    return v.toFixed(1);
  }
  function el(tag, attrs, text) {
    var e = document.createElement(tag);
    if (attrs) Object.keys(attrs).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    if (text != null) e.textContent = text;
    return e;
  }
  function sv(tag, attrs) {
    var e = document.createElementNS(SVGNS, tag);
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    return e;
  }

  function build() {
    if (dlg) return;
    dlg = el('dialog', { id: 'lp-modal', 'aria-labelledby': 'lp-title' });
    dlg.innerHTML =
      '<div class="lp-head"><div class="lp-head-text">' +
      '<h2 id="lp-title">Liquidity Pulse history</h2>' +
      '<p class="lp-sub">A daily gauge of market liquidity built from six inputs. At or below \u221215 is Risk-Off, at or above +15 is Risk-On.</p>' +
      '</div><button type="button" class="lp-close" id="lp-close" aria-label="Close">\u00d7</button></div>' +
      '<div class="lp-scroll">' +
      '<div class="lp-headline" id="lp-headline" aria-live="polite">Loading\u2026</div>' +
      '<div class="lp-toggle" id="lp-toggle" role="group" aria-label="Chart view"></div>' +
      '<div class="lp-readout" id="lp-readout"></div>' +
      '<div class="lp-chart" id="lp-chart"></div>' +
      '<p class="lp-note" id="lp-short-note" hidden></p>' +
      '<p class="lp-note" id="lp-view-note"></p>' +
      '<p class="lp-note lp-fine">Each input is compared with its own past year (a z-score, capped at \u00b13). The score is the average of the six, flipped and scaled to \u00b1100, so negative means Risk-Off. Net Liquidity is flipped so that a higher line always means more Risk-Off. In-house model, not advice. Market liquidity gauge only.</p>' +
      '</div>' +
      '<div class="lp-foot"><span>Want new research in your inbox?</span><button type="button" class="lp-link" id="lp-to-signup">Sign up by email \u2193</button></div>';
    document.body.appendChild(dlg);
    dlg.querySelector('#lp-close').addEventListener('click', close);
    dlg.querySelector('#lp-to-signup').addEventListener('click', function () {
      close();
      var t = document.getElementById('signup');
      if (t) t.scrollIntoView({ behavior: 'smooth', block: 'center' });
      var f = document.getElementById('signup-email');
      if (f) setTimeout(function () { f.focus({ preventScroll: true }); }, 400);
    });
    dlg.addEventListener('click', function (e) { if (e.target === dlg) close(); });
    dlg.addEventListener('close', function () {
      document.body.classList.remove('lp-open');
      if (location.hash === '#liquidity-chart') history.replaceState(null, '', location.pathname + location.search);
      if (opener && opener.focus) opener.focus();
    });
    var tg = dlg.querySelector('#lp-toggle');
    [{ id: 'score', label: 'Score' }].concat(L.INPUTS).forEach(function (o) {
      var b = el('button', { type: 'button', 'data-view': o.id, 'aria-pressed': o.id === 'score' ? 'true' : 'false' }, o.label);
      b.addEventListener('click', function () { view = o.id; hoverIdx = null; syncToggle(); draw(); });
      tg.appendChild(b);
    });
    if (window.ResizeObserver) new ResizeObserver(function () { if (dlg.open && state) draw(); }).observe(dlg.querySelector('#lp-chart'));
    else window.addEventListener('resize', function () { if (dlg.open && state) draw(); });
  }

  function syncToggle() {
    var bs = dlg.querySelectorAll('#lp-toggle button');
    for (var i = 0; i < bs.length; i++) bs[i].setAttribute('aria-pressed', bs[i].getAttribute('data-view') === view ? 'true' : 'false');
  }

  function load() {
    if (state) return Promise.resolve(state);
    if (loading) return loading;
    var bust = '?t=' + Date.now();
    loading = Promise.all([
      fetch('./data/liquidity_ticker.json' + bust, { cache: 'no-cache' }).then(function (r) { if (!r.ok) throw new Error('ticker ' + r.status); return r.json(); }),
      fetch('./data/_raw/liquidity_ticker_history.csv' + bust, { cache: 'no-cache' }).then(function (r) { if (!r.ok) throw new Error('history ' + r.status); return r.text(); })
    ]).then(function (res) {
      var rows = L.computeHistory(L.parseCsv(res[1]));
      if (!rows.length) throw new Error('no history');
      state = { ticker: res[0], rows: rows, firstFull: L.firstFullIndex(rows), regime: L.regimeStart(rows) };
      return state;
    }).catch(function (e) { loading = null; throw e; });
    return loading;
  }

  function headline() {
    var t = state.ticker, rows = state.rows, last = rows[rows.length - 1];
    var score = (t && typeof t.score === 'number') ? t.score : last.score;
    var band = (t && t.band && t.band !== 'Unavailable') ? t.band : L.bandOf(score);
    var h = dlg.querySelector('#lp-headline');
    h.innerHTML = '';
    h.appendChild(el('span', { class: 'lp-big ' + bandClass(band) }, signed(score)));
    h.appendChild(el('span', { class: 'lp-bandname ' + bandClass(band) }, band));
    var since = '';
    if (state.regime && state.regime.band === band) {
      since = state.regime.fromStartOfData ? 'since at least ' + fmtDate(state.regime.date, true) : 'since ' + fmtDate(state.regime.date, true);
    }
    var asOf = t && t.as_of_ct ? t.as_of_ct.slice(0, 10) : last.date;
    var parts = [];
    if (since) parts.push(since);
    parts.push('as of ' + fmtDate(asOf, true));
    if (t && t.stale) parts.push('latest refresh failed, showing last good reading');
    h.appendChild(el('span', { class: 'lp-since' }, parts.join(' \u00b7 ')));
  }

  function draw() {
    var host = dlg.querySelector('#lp-chart');
    var rows = state.rows, ff = state.firstFull, isScore = view === 'score';
    var inp = L.INPUTS.filter(function (i) { return i.id === view; })[0];
    function val(r) { return isScore ? r.score : (r.z[view] == null ? null : r.z[view]); }
    var W = Math.max(260, host.clientWidth || 640), H = W < 520 ? 260 : 330;
    var m = { l: W < 520 ? 34 : 40, r: 10, t: 10, b: 24 };
    var iw = W - m.l - m.r, ih = H - m.t - m.b;
    var lo, hi, i, v;
    if (isScore) {
      lo = -60; hi = 60;
      for (i = 0; i < rows.length; i++) { v = rows[i].score; if (v < lo) lo = v; if (v > hi) hi = v; }
      lo = Math.floor(lo / 20) * 20; hi = Math.ceil(hi / 20) * 20;
    } else { lo = -3; hi = 3; }
    var d0 = rows[0].day, d1 = rows[rows.length - 1].day;
    function X(day) { return m.l + (d1 === d0 ? 0 : (day - d0) / (d1 - d0) * iw); }
    function Y(val2) { return m.t + (hi - val2) / (hi - lo) * ih; }

    var svg = sv('svg', { width: W, height: H, viewBox: '0 0 ' + W + ' ' + H, role: 'img', tabindex: '0',
      'aria-label': (isScore ? 'Liquidity Pulse score by day' : inp.name + ' signed z-score by day') + ', ' + fmtDate(rows[0].date, true) + ' to ' + fmtDate(rows[rows.length - 1].date, true) });
    if (isScore) {
      svg.appendChild(sv('rect', { x: m.l, y: m.t, width: iw, height: Y(15) - m.t, fill: 'rgba(52,211,153,0.09)' }));
      svg.appendChild(sv('rect', { x: m.l, y: Y(15), width: iw, height: Y(-15) - Y(15), fill: 'rgba(136,146,176,0.07)' }));
      svg.appendChild(sv('rect', { x: m.l, y: Y(-15), width: iw, height: m.t + ih - Y(-15), fill: 'rgba(248,113,113,0.10)' }));
      [[15, 'Risk-On'], [-15, 'Risk-Off']].forEach(function (z) {
        svg.appendChild(sv('line', { x1: m.l, x2: m.l + iw, y1: Y(z[0]), y2: Y(z[0]), stroke: 'rgba(255,255,255,0.28)', 'stroke-dasharray': '3 4' }));
      });
      var zl = [[(hi + 15) / 2, 'Risk-On', COLORS.on], [0, 'Neutral', COLORS.mid], [(lo - 15) / 2, 'Risk-Off', COLORS.off]];
      zl.forEach(function (z) {
        var t = sv('text', { x: m.l + 6, y: Y(z[0]) + 4, fill: z[2], 'font-size': 11, opacity: 0.85 });
        t.textContent = z[1]; svg.appendChild(t);
      });
    }
    // y grid + labels
    var step = isScore ? 20 : 1;
    for (v = Math.ceil(lo / step) * step; v <= hi; v += step) {
      svg.appendChild(sv('line', { x1: m.l, x2: m.l + iw, y1: Y(v), y2: Y(v), stroke: v === 0 ? 'rgba(255,255,255,0.3)' : 'rgba(255,255,255,0.07)' }));
      var yl = sv('text', { x: m.l - 6, y: Y(v) + 4, 'text-anchor': 'end', fill: '#8892b0', 'font-size': 11 });
      yl.textContent = minus(v); svg.appendChild(yl);
    }
    // x month ticks
    var lastMonth = '', every = W < 520 ? 2 : 1;
    rows.forEach(function (r) {
      var mk = r.date.slice(0, 7);
      if (mk === lastMonth) return;
      lastMonth = mk;
      var mi = +r.date.slice(5, 7) - 1;
      if (mi % every !== 0) return;
      var xx = X(r.day), anchor = xx < m.l + 14 ? 'start' : 'middle';
      var xt = sv('text', { x: Math.min(xx, W - 14), y: H - 7, 'text-anchor': anchor, fill: '#8892b0', 'font-size': 11 });
      xt.textContent = MONTHS[mi]; svg.appendChild(xt);
    });
    // line, dashed where lookback is short
    function path(from, to) {
      var d = '';
      for (var k = from; k <= to && k < rows.length; k++) {
        var vv = val(rows[k]); if (vv == null) continue;
        d += (d ? 'L' : 'M') + X(rows[k].day).toFixed(1) + ' ' + Y(vv).toFixed(1);
      }
      return d;
    }
    if (ff > 0) {
      var dd = path(0, Math.min(ff, rows.length - 1));
      if (dd) svg.appendChild(sv('path', { d: dd, fill: 'none', stroke: COLORS.line, 'stroke-width': 2, 'stroke-dasharray': '5 4', opacity: 0.8 }));
    }
    if (ff < rows.length) svg.appendChild(sv('path', { d: path(ff, rows.length - 1), fill: 'none', stroke: COLORS.line, 'stroke-width': 2, 'stroke-linejoin': 'round' }));
    // marker
    var mark = sv('g', {});
    var vline = sv('line', { y1: m.t, y2: m.t + ih, stroke: 'rgba(255,255,255,0.35)' });
    var dot = sv('circle', { r: 4.5, fill: COLORS.line, stroke: '#0a192f', 'stroke-width': 2 });
    mark.appendChild(vline); mark.appendChild(dot); svg.appendChild(mark);

    function show(idx) {
      var r = rows[idx], vv = val(r);
      if (vv == null) return;
      var x = X(r.day);
      vline.setAttribute('x1', x); vline.setAttribute('x2', x);
      dot.setAttribute('cx', x); dot.setAttribute('cy', Y(vv));
      var ro = dlg.querySelector('#lp-readout');
      ro.innerHTML = '';
      ro.appendChild(el('strong', null, fmtDate(r.date, true)));
      if (isScore) {
        ro.appendChild(el('span', { class: bandClass(r.band) }, signed(r.score) + ' \u00b7 ' + r.band));
      } else {
        ro.appendChild(el('span', null, inp.label + ' ' + fmtRaw(view, r.raw[view]) + ' \u00b7 signed z ' + (vv > 0 ? '+' : '') + minus(vv.toFixed(2))));
      }
      if (idx < ff) ro.appendChild(el('span', { class: 'lp-dim' }, 'short lookback'));
    }
    function idxAt(clientX) {
      var rect = svg.getBoundingClientRect();
      var frac = (clientX - rect.left - m.l) / iw;
      var day = d0 + Math.max(0, Math.min(1, frac)) * (d1 - d0), best = 0, bd = Infinity;
      for (var k = 0; k < rows.length; k++) { var dist = Math.abs(rows[k].day - day); if (dist < bd) { bd = dist; best = k; } }
      return best;
    }
    function move(e) { hoverIdx = idxAt(e.clientX); show(hoverIdx); }
    svg.addEventListener('pointermove', move);
    svg.addEventListener('pointerdown', move);
    svg.addEventListener('keydown', function (e) {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      e.preventDefault();
      var cur = hoverIdx == null ? rows.length - 1 : hoverIdx;
      hoverIdx = Math.max(0, Math.min(rows.length - 1, cur + (e.key === 'ArrowLeft' ? -1 : 1)));
      show(hoverIdx);
    });
    host.innerHTML = '';
    host.appendChild(svg);
    show(hoverIdx == null ? rows.length - 1 : hoverIdx);

    var sn = dlg.querySelector('#lp-short-note');
    if (ff > 0 && ff < rows.length) {
      sn.hidden = false;
      sn.textContent = 'Dashed line, before ' + fmtDate(rows[ff].date, true) + ': the lookback is short there, so read it as approximate.';
    } else { sn.hidden = true; }
    dlg.querySelector('#lp-view-note').textContent = isScore
      ? 'Daily score, ' + fmtDate(rows[0].date, true) + ' to ' + fmtDate(rows[rows.length - 1].date, true) + '. Pick an input above to see its line.'
      : inp.name + ': signed z-score. Above 0 pushes the score toward Risk-Off, below 0 toward Risk-On.';
  }

  function open(from) {
    build();
    opener = from || document.activeElement;
    if (!dlg.open) { dlg.showModal(); document.body.classList.add('lp-open'); }
    var done = function () { headline(); syncToggle(); draw(); };
    if (state) { done(); return; }
    load().then(done).catch(function (e) {
      console.warn('Liquidity history unavailable:', e);
      dlg.querySelector('#lp-headline').textContent = 'The history chart could not load right now. Please try again later.';
    });
  }
  function close() { if (dlg && dlg.open) dlg.close(); }

  function init() {
    var btn = document.getElementById('lt-history-btn');
    if (btn) btn.addEventListener('click', function () { open(btn); });
    function fromHash() { if (location.hash === '#liquidity-chart') open(btn); }
    window.addEventListener('hashchange', fromHash);
    fromHash();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})();
