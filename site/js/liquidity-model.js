/* Liquidity Pulse history chart.
 * Reads data/liquidity_ticker.json and data/_raw/liquidity_ticker_history.csv in the browser
 * and rebuilds the daily score with the same formula as pipeline/fetch_liquidity_ticker.py,
 * so the chart updates on its own with each market-data refresh. Nothing is hardcoded.
 * Market liquidity gauge only. In-house model, not advice. */
(function (root) {
  'use strict';

  var INPUTS = [
    { id: 'move', label: 'MOVE', name: 'MOVE (bond volatility)', invert: false },
    { id: 'vix', label: 'VIX', name: 'VIX (stock volatility)', invert: false },
    { id: 'truflation', label: 'Truflation', name: 'Truflation US CPI YoY', invert: false },
    { id: 'hy_oas', label: 'HY OAS', name: 'High-yield credit spread', invert: false },
    { id: 'net_liq', label: 'Net Liquidity', name: 'Fed net liquidity', invert: true },
    { id: 'dxy', label: 'DXY', name: 'US dollar index', invert: false }
  ];
  var WINDOW_DAYS = 365, MIN_OBS = 20, MIN_INPUTS = 4, WINSOR = 3, SCALE = -100 / 3, BAND = 15;
  var MAX_FILL_DAYS = 14;
  var SHORT_LOOKBACK_DAYS = 240; // about two thirds of the 365-day window
  var DAY = 86400000;

  function toDay(iso) { var p = iso.split('-'); return Date.UTC(+p[0], +p[1] - 1, +p[2]) / DAY; }
  function toIso(day) { return new Date(day * DAY).toISOString().slice(0, 10); }

  function parseCsv(text) {
    var out = {};
    String(text).split(/\r?\n/).forEach(function (line, i) {
      line = line.trim();
      if (!line || i === 0) return;
      var p = line.split(',');
      if (p.length < 3 || !/^\d{4}-\d{2}-\d{2}$/.test(p[1])) return;
      var v = parseFloat(p[2]);
      if (!isFinite(v)) return;
      (out[p[0]] = out[p[0]] || {})[p[1]] = v;
    });
    var series = {};
    Object.keys(out).forEach(function (k) {
      series[k] = Object.keys(out[k]).sort().map(function (d) { return { d: toDay(d), v: out[k][d] }; });
    });
    return series;
  }

  function bandOf(score) { return score >= BAND ? 'Risk-On' : (score <= -BAND ? 'Risk-Off' : 'Neutral'); }

  function zFor(obs, idx, invert) {
    var last = obs[idx], cutoff = last.d - WINDOW_DAYS, n = 0, sum = 0, i;
    for (i = idx; i >= 0 && obs[i].d >= cutoff; i--) { n++; sum += obs[i].v; }
    if (n < MIN_OBS) return null;
    var mu = sum / n, ss = 0;
    for (i = idx; i >= 0 && obs[i].d >= cutoff; i--) ss += (obs[i].v - mu) * (obs[i].v - mu);
    var sd = Math.sqrt(ss / (n - 1));
    var z = sd > 0 ? (last.v - mu) / sd : 0;
    if (invert) z = -z;
    // the pipeline rounds each capped z to 2 decimals before averaging; do the same so scores match
    return { z: Math.round(Math.max(-WINSOR, Math.min(WINSOR, z)) * 100) / 100, raw: last.v, span: last.d - obs[i + 1].d };
  }

  function roundHalfEven(x) { // Python round()
    var f = Math.floor(x), diff = x - f;
    if (diff > 0.5) return f + 1;
    if (diff < 0.5) return f;
    return f % 2 === 0 ? f : f + 1;
  }

  /* series: {id: [{d,v}...]} -> [{date, score, band, z:{id}, raw:{id}, span}] one row per weekday */
  function computeHistory(series) {
    var ptr = {}, rows = [], start = Infinity, end = -Infinity;
    INPUTS.forEach(function (inp) {
      var s = series[inp.id];
      ptr[inp.id] = -1;
      if (s && s.length) { start = Math.min(start, s[0].d); end = Math.max(end, s[s.length - 1].d); }
    });
    if (!isFinite(start)) return rows;
    for (var day = start; day <= end; day++) {
      var wd = new Date(day * DAY).getUTCDay();
      var z = {}, raw = {}, used = 0, sum = 0, minSpan = Infinity;
      INPUTS.forEach(function (inp) {
        var s = series[inp.id];
        if (!s || !s.length) return;
        while (ptr[inp.id] + 1 < s.length && s[ptr[inp.id] + 1].d <= day) ptr[inp.id]++;
        var k = ptr[inp.id];
        if (k < 0 || day - s[k].d > MAX_FILL_DAYS) return;
        var r = zFor(s, k, inp.invert);
        if (!r) return;
        z[inp.id] = r.z; raw[inp.id] = r.raw; used++; sum += r.z; minSpan = Math.min(minSpan, r.span);
      });
      if (wd === 0 || wd === 6 || used < MIN_INPUTS) continue;
      var score = roundHalfEven(Math.max(-100, Math.min(100, SCALE * (sum / used))));
      rows.push({ date: toIso(day), day: day, score: score, band: bandOf(score), z: z, raw: raw, span: minSpan, used: used });
    }
    // start where all six inputs have enough history, so early points are not built from a partial set
    var first = 0;
    while (first < rows.length && rows[first].used < INPUTS.length) first++;
    return first < rows.length ? rows.slice(first) : rows;
  }

  /* first date of the unbroken run of the latest band */
  function regimeStart(rows) {
    if (!rows.length) return null;
    var b = rows[rows.length - 1].band, i = rows.length - 1;
    while (i > 0 && rows[i - 1].band === b) i--;
    return { band: b, date: rows[i].date, fromStartOfData: i === 0 };
  }

  /* index of the first row whose lookback is long enough to trust */
  function firstFullIndex(rows) {
    for (var i = 0; i < rows.length; i++) if (rows[i].span >= SHORT_LOOKBACK_DAYS) return i;
    return rows.length;
  }

  var api = { INPUTS: INPUTS, parseCsv: parseCsv, computeHistory: computeHistory, regimeStart: regimeStart, firstFullIndex: firstFullIndex, bandOf: bandOf, toDay: toDay };
  if (typeof module !== 'undefined' && module.exports) { module.exports = api; return; }
  root.LiquidityHistory = api;
})(typeof window !== 'undefined' ? window : globalThis);
