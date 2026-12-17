/**
 * Shared site utilities: Deep Dive HTML + calendar-safe date formatting
 * (index, archive).
 */
function formatSiteCalendarDate(isoOrStr, opts) {
  opts = opts || { month: 'short', day: 'numeric', year: 'numeric' };
  if (isoOrStr == null || isoOrStr === '') return '—';
  var s = String(isoOrStr).trim();
  var m = s.match(/^(\d{4})-(\d{2})-(\d{2})(?:$|[^0-9])/);
  if (m) {
    var y = parseInt(m[1], 10);
    var mo = parseInt(m[2], 10) - 1;
    var d = parseInt(m[3], 10);
    return new Date(y, mo, d).toLocaleDateString('en-US', opts);
  }
  var dt = new Date(s);
  if (isNaN(dt.getTime())) return s;
  return dt.toLocaleDateString('en-US', opts);
}

function parseSiteDateForSort(isoOrStr) {
  if (isoOrStr == null || isoOrStr === '') return 0;
  var s = String(isoOrStr).trim();
  var m = s.match(/^(\d{4})-(\d{2})-(\d{2})(?:$|[^0-9])/);
  if (m) {
    return new Date(parseInt(m[1], 10), parseInt(m[2], 10) - 1, parseInt(m[3], 10)).getTime();
  }
  var dt = new Date(s);
  return isNaN(dt.getTime()) ? 0 : dt.getTime();
}

function escapeDeepDiveText(s) {
  if (s == null || s === '') return '';
  return String(s)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

function isDeepDiveV2(dd) {
  if (!dd) return false;
  if (Number(dd.schema_version) >= 2) return true;
  var kt = dd.key_takeaways_detailed;
  return !(Array.isArray(kt) && kt.length > 0);
}

function renderDeepDiveQuotes(ev) {
  return (
    '<div style="margin-bottom: 2rem; padding: 1.25rem; background: rgba(15,52,96,0.45); border: 1px solid rgba(0,212,255,0.25); border-radius: 8px;">' +
    '<h4 style="color: #00d4ff; margin-bottom: 0.75rem; font-size: 1.1rem;">🎙️ From the source</h4>' +
    '<div style="color: #e8e8e8; line-height: 1.75; font-size: 0.92rem; white-space: pre-wrap;">' +
    escapeDeepDiveText(ev) + '</div></div>'
  );
}

function renderDeepDiveFalsifiers(fals) {
  if (!Array.isArray(fals) || fals.length === 0) return '';
  var falsHtml = fals.map(function(line) {
    return '<li style="margin-bottom: 0.5rem; line-height: 1.6; color: #e8e8e8;">' + escapeDeepDiveText(line) + '</li>';
  }).join('');
  return (
    '<div style="margin-bottom: 2rem; padding: 1.25rem; background: rgba(251,191,36,0.06); border: 1px solid rgba(251,191,36,0.25); border-radius: 8px;">' +
    '<h4 style="color: #fbbf24; margin-bottom: 0.75rem; font-size: 1.1rem;">🔭 What would change our view</h4>' +
    '<p style="color: #9ca3af; font-size: 0.82rem; margin: 0 0 0.6rem;">Concrete signals that would weaken or flip the thesis.</p>' +
    '<ul style="padding-left: 1.5rem; margin: 0;">' + falsHtml + '</ul></div>'
  );
}

function renderDeepDiveTickers(dd) {
  var allowedTickers = dd.key_tickers;
  if (!Array.isArray(allowedTickers) || allowedTickers.length === 0 || !dd.ticker_analysis) return '';
  var allowedSet = {};
  allowedTickers.forEach(function(t) { allowedSet[String(t).toUpperCase()] = true; });
  var tickerKeys = Object.keys(dd.ticker_analysis).filter(function(t) {
    return allowedSet[String(t).toUpperCase()];
  });
  if (tickerKeys.length === 0) return '';
  var v2 = isDeepDiveV2(dd);
  var tickersHtml = tickerKeys.map(function(ticker) {
    var a = dd.ticker_analysis[ticker] || {};
    if (v2) {
      var line = a.rationale || a.why || '';
      return '<div style="margin-bottom: 0.75rem; padding: 0.75rem 1rem; background: rgba(255,255,255,0.03); border-radius: 8px;">' +
        '<span style="background: rgba(0,212,255,0.2); color: #00d4ff; padding: 0.25rem 0.75rem; border-radius: 4px; font-weight: 600; font-size: 0.9rem;">' +
        escapeDeepDiveText(ticker) + '</span>' +
        '<p style="color: #e8e8e8; line-height: 1.5; margin: 0.5rem 0 0; font-size: 0.9rem;">' + escapeDeepDiveText(line) + '</p></div>';
    }
    return '<div style="margin-bottom: 1rem; padding: 1rem; background: rgba(255,255,255,0.03); border-radius: 8px;">' +
      '<div style="display: flex; align-items: center; gap: 0.75rem; margin-bottom: 0.5rem;">' +
      '<span style="background: rgba(0,212,255,0.2); color: #00d4ff; padding: 0.25rem 0.75rem; border-radius: 4px; font-weight: 600; font-size: 0.9rem;">' + ticker + '</span></div>' +
      '<p style="color: #e8e8e8; line-height: 1.5; margin-bottom: 0.5rem; font-size: 0.9rem;"><strong style="color: #00d4ff;">Rationale:</strong> ' + (a.rationale || 'N/A') + '</p>' +
      '<p style="color: #a8b2d1; line-height: 1.5; margin-bottom: 0.5rem; font-size: 0.9rem;"><strong>Positioning:</strong> ' + (a.positioning || 'N/A') + '</p>' +
      '<p style="color: #f44336; line-height: 1.5; font-size: 0.85rem;"><strong>Risk:</strong> ' + (a.risk || 'N/A') + '</p></div>';
  }).join('');
  return (
    '<div style="margin-bottom: 1.25rem;">' +
    '<h4 style="color: #00d4ff; margin-bottom: 0.75rem; font-size: 1.05rem;">📈 Tickers</h4>' + tickersHtml + '</div>'
  );
}

function generateDeepDiveHTML(dd) {
  if (!dd) return '';
  var sections = [];
  var v2 = isDeepDiveV2(dd);
  var ev = (dd.episode_evidence || '').trim();
  var fals = dd.falsification_tracks;

  if (v2) {
    if (dd.overview) {
      sections.push(
        '<div style="margin-bottom: 2rem; padding: 1.25rem; background: rgba(0,212,255,0.05); border-left: 3px solid #00d4ff; border-radius: 8px;">' +
        '<h4 style="color: #00d4ff; margin-bottom: 0.75rem; font-size: 1.1rem;">✨ What&apos;s new</h4>' +
        '<p style="color: #9ca3af; font-size: 0.82rem; margin: 0 0 0.6rem;">Mechanisms and claims not already on the Insight card.</p>' +
        '<p style="color: #e8e8e8; line-height: 1.7; font-size: 0.95rem;">' + escapeDeepDiveText(dd.overview) + '</p></div>'
      );
    }
    if (ev) sections.push(renderDeepDiveQuotes(ev));
    sections.push(renderDeepDiveFalsifiers(fals));
    if (dd.investment_thesis) {
      var implBlock =
        '<div style="margin-bottom: 2rem; padding: 1.25rem; background: rgba(123,44,191,0.08); border: 1px solid rgba(123,44,191,0.25); border-radius: 8px;">' +
        '<h4 style="color: #c084fc; margin-bottom: 0.75rem; font-size: 1.1rem;">💡 Investment implication</h4>' +
        '<p style="color: #e8e8e8; line-height: 1.7; font-size: 0.95rem; margin-bottom: 0.75rem;">' +
        escapeDeepDiveText(dd.investment_thesis) + '</p>' +
        renderDeepDiveTickers(dd) + '</div>';
      sections.push(implBlock);
    }
    if (dd.catalysts && dd.catalysts.length > 0) {
      var watchHtml = dd.catalysts.map(function(c) {
        return '<li style="margin-bottom: 0.5rem; line-height: 1.6; color: #ffc107;">' + escapeDeepDiveText(c) + '</li>';
      }).join('');
      sections.push(
        '<div style="margin-bottom: 2rem;">' +
        '<h4 style="color: #ffc107; margin-bottom: 0.75rem; font-size: 1.1rem;">📅 Watchlist</h4>' +
        '<ul style="padding-left: 1.5rem; margin: 0;">' + watchHtml + '</ul></div>'
      );
    }
    return sections.join('');
  }

  // Legacy v1 layout (older deep dives with key_takeaways_detailed)
  if (ev) sections.push(renderDeepDiveQuotes(ev));
  sections.push(renderDeepDiveFalsifiers(fals));
  if (dd.overview) {
    sections.push(
      '<div style="margin-bottom: 2rem; padding: 1.25rem; background: rgba(0,212,255,0.05); border-left: 3px solid #00d4ff; border-radius: 8px;">' +
      '<h4 style="color: #00d4ff; margin-bottom: 0.75rem; font-size: 1.1rem;">📋 Overview</h4>' +
      '<p style="color: #e8e8e8; line-height: 1.7; font-size: 0.95rem;">' + dd.overview + '</p></div>'
    );
  }
  if (dd.key_takeaways_detailed && dd.key_takeaways_detailed.length > 0) {
    var takeawaysHtml = dd.key_takeaways_detailed.map(function(t) {
      return '<li style="margin-bottom: 0.5rem; line-height: 1.6; color: #e8e8e8;">' + t + '</li>';
    }).join('');
    sections.push(
      '<div style="margin-bottom: 2rem;">' +
      '<h4 style="color: #00d4ff; margin-bottom: 0.75rem; font-size: 1.1rem;">🎯 Key Takeaways</h4>' +
      '<ul style="padding-left: 1.5rem; margin: 0;">' + takeawaysHtml + '</ul></div>'
    );
  }
  if (dd.investment_thesis) {
    sections.push(
      '<div style="margin-bottom: 2rem;">' +
      '<h4 style="color: #00d4ff; margin-bottom: 0.75rem; font-size: 1.1rem;">💡 Investment Thesis</h4>' +
      '<p style="color: #a8b2d1; line-height: 1.7; font-size: 0.95rem;">' + dd.investment_thesis + '</p></div>'
    );
  }
  var legacyTickers = renderDeepDiveTickers(dd);
  if (legacyTickers) {
    sections.push('<div style="margin-bottom: 2rem;">' + legacyTickers + '</div>');
  }
  if (dd.catalysts && dd.catalysts.length > 0) {
    var catalystsHtml = dd.catalysts.map(function(c) {
      return '<li style="margin-bottom: 0.5rem; line-height: 1.6; color: #ffc107;">' + c + '</li>';
    }).join('');
    sections.push(
      '<div style="margin-bottom: 2rem;">' +
      '<h4 style="color: #ffc107; margin-bottom: 0.75rem; font-size: 1.1rem;">📅 Catalysts & Timeline</h4>' +
      '<ul style="padding-left: 1.5rem; margin: 0;">' + catalystsHtml + '</ul></div>'
    );
  }
  return sections.join('');
}

function parseNotableQuotes(raw) {
  if (!raw) return [];
  if (typeof raw === 'string') {
    try { raw = JSON.parse(raw); } catch (e) { return []; }
  }
  if (!Array.isArray(raw)) return [];
  return raw.map(function(q) {
    if (!q) return null;
    if (typeof q === 'string') return { speaker: '', quote: q };
    return { speaker: q.speaker || q.name || '', quote: q.quote || q.text || '', paraphrase: !!q.paraphrase };
  }).filter(function(q) { return q && q.quote; }).slice(0, 3);
}

function isInvestorFiller(text) {
  return /^\s*(?:[\w-]+\s+){0,3}investors?\s+(?:should|must|need to|may want to)\b/i.test(text || '');
}

/** Headline is the one-sentence thesis. Under it: recap paragraphs and named quotes. */
function renderInsightRecapHTML(item) {
  if (!item) return '';
  var html = '';
  if (item.title) {
    html += '<div class="insight-title" style="font-weight:600;color:#e8e8e8;margin-bottom:0.35rem;">' +
      escapeDeepDiveText(item.title) + '</div>';
  }
  var thesis = (item.key_takeaway || '').trim();
  if (thesis && !isInvestorFiller(thesis)) {
    html += '<p class="insight-thesis" style="color:#e8e8e8;line-height:1.55;margin:0 0 0.75rem;font-size:1rem;">' +
      escapeDeepDiveText(thesis) + '</p>';
  }
  var summary = item.summary || '';
  var paras = String(summary).split(/\n\s*\n/).map(function(p) { return p.trim(); }).filter(Boolean);
  if (!paras.length && String(summary).trim()) paras = [String(summary).trim()];
  if (paras.length) {
    html += '<div class="insight-recap">';
    paras.forEach(function(p) {
      html += '<p style="color:#c5cde0;line-height:1.65;margin:0 0 0.7rem;font-size:0.92rem;">' +
        escapeDeepDiveText(p) + '</p>';
    });
    html += '</div>';
  }
  var quotes = parseNotableQuotes(item.notable_quotes);
  if (quotes.length) {
    html += '<div class="insight-quotes" style="margin-top:0.15rem;">';
    quotes.forEach(function(q) {
      if (q.paraphrase) {
        // Oct 23 2026 (c21): a summary of what the speaker said, not a direct quote:
        // no quote marks and no "Speaker:" label (the line names the speaker itself).
        html += '<p class="insight-paraphrase" style="margin:0.4rem 0;padding:0.3rem 0.7rem;border-left:2px solid rgba(156,163,175,0.45);color:#c5cde0;font-size:0.9rem;line-height:1.5;">' +
          escapeDeepDiveText(q.quote) + '</p>';
        return;
      }
      var who = q.speaker
        ? '<span style="color:#00d4ff;font-weight:600;">' + escapeDeepDiveText(q.speaker) + ':</span> '
        : '';
      html += '<blockquote style="margin:0.4rem 0;padding:0.3rem 0.7rem;border-left:2px solid rgba(0,212,255,0.45);color:#e8e8e8;font-size:0.9rem;line-height:1.5;">' +
        who + '&ldquo;' + escapeDeepDiveText(q.quote) + '&rdquo;</blockquote>';
    });
    html += '</div>';
  }
  return html;
}


/* ------------------------------------------------------------------------------------------
 * Dec 16 2026 (Jared, 7:16 PM CT; mockups /workspace/cos/proposals/mockups_1216 b_*):
 * new podcast card + deep dive for the home page.
 *   Card: show + named speaker, score badge, thesis line, 3-4 bullets with numbers, one quote,
 *         Deep dive button.
 *   Deep dive: full summary, What's new, From the source, What would change the view.
 * No "Investment implication", no ticker blocks, no positioning, on either one.
 * ------------------------------------------------------------------------------------------ */
function cleanSpeakerName(s) {
  return String(s == null ? '' : s).replace(/\s*\([^)]*\)/g, '').replace(/\s+/g, ' ').trim();
}

function isGenericSpeaker(s) {
  var t = String(s || '').trim().toLowerCase();
  if (!t) return true;
  return /^(?:one|a|an|the|another|other|first|second|third)?\s*(?:host|co-?host|guest|speaker|narrator|interviewer|panelist|moderator|unknown|unnamed)s?(?:\s*\d+)?$/.test(t);
}

/** Named speaker(s) for the card's source line: guest_name, else the named voices in the quotes. */
function podcastNamedSpeaker(item) {
  if (!item) return '';
  var g = cleanSpeakerName(item.guest_name);
  if (g && !isGenericSpeaker(g)) {
    var org = cleanSpeakerName(item.guest_org);
    return g + (org ? ', ' + org : '');
  }
  var counts = {}, order = [];
  parseNotableQuotes(item.notable_quotes).forEach(function(q) {
    if (q.paraphrase) return;
    var n = cleanSpeakerName(q.speaker);
    if (isGenericSpeaker(n)) return;
    if (!(n in counts)) { counts[n] = 0; order.push(n); }
    counts[n]++;
  });
  order.sort(function(a, b) { return counts[b] - counts[a]; });
  if (!order.length) return '';
  return order.length > 2 ? order.slice(0, 2).join(', ') + ' +' + (order.length - 2) : order.join(' & ');
}

/** Ditka89's showrunner score, when the export has attached one; null otherwise. */
function podcastCardScore(item) {
  if (!item) return null;
  var keys = ['score', 'showrunner_score', 'redteam_score', 'ditka_score', 'total_score'];
  for (var i = 0; i < keys.length; i++) {
    var v = item[keys[i]];
    if (v === null || v === undefined || v === '') continue;
    var n = Number(v);
    if (isFinite(n)) return Math.round(n);
  }
  return null;
}

function isPodcastTopPick(item) {
  var v = item && item.top_pick;
  return v === true || v === 1 || v === '1' || v === 'true';
}

function podcastScoreBadgeHTML(item) {
  var s = podcastCardScore(item);
  if (s === null) return '';
  var top = isPodcastTopPick(item);
  return '<div class="pc-score' + (top ? ' pc-top-pick' : '') + '" title="Insight score, 0-100' +
    (top ? ' (top pick)' : '') + '"><b>' + s + '</b><span>' + (top ? 'Top pick' : 'Score') + '</span></div>';
}

/** Sentence split that keeps "U.S." / "Dr." / "Inc." style abbreviations together. */
function splitSummarySentences(text) {
  var parts = String(text || '').replace(/\s+/g, ' ').trim().split(/(?<=[.!?]["\u201d\u2019)]?)\s+(?=["\u201c\u2018(]?[A-Z0-9$])/);
  var out = [];
  parts.forEach(function(p) {
    p = p.trim();
    if (!p) return;
    var prev = out.length ? out[out.length - 1] : '';
    if (prev && /(?:^|[\s.(])(?:[A-Z]|Mr|Mrs|Ms|Dr|St|Inc|Corp|Co|Jr|Sr|vs|No|Gen|Sen|Rep|Gov|Prof)\.$/.test(prev)) {
      out[out.length - 1] = prev + ' ' + p;
    } else {
      out.push(p);
    }
  });
  return out;
}

function _pcWords(s) {
  var w = {};
  String(s || '').toLowerCase().replace(/[^a-z0-9 ]+/g, ' ').split(' ').forEach(function(x) { if (x.length > 3) w[x] = 1; });
  return w;
}

function _pcOverlap(a, b) {
  var wa = _pcWords(a), wb = _pcWords(b), n = 0, hit = 0;
  Object.keys(wa).forEach(function(k) { n++; if (wb[k]) hit++; });
  return n ? hit / n : 0;
}

/** 3-4 short bullets from the summary: one per paragraph, favoring sentences with numbers. */
function podcastCardBullets(item, thesis) {
  var summary = String((item && item.summary) || '');
  var paras = summary.split(/\n\s*\n/).map(function(p) { return p.trim(); }).filter(Boolean);
  var cands = [];
  paras.forEach(function(p, pi) {
    splitSummarySentences(p).forEach(function(s, si) {
      if (s.length < 40 || s.length > 300) return;
      if (thesis && _pcOverlap(s, thesis) > 0.6) return;
      var hasNum = /\d/.test(s);
      if (!hasNum && /^(?:the|this|in this|in the)\s+(?:episode|conversation|discussion|interview)\b/i.test(s)) return;
      var sc = 0;
      if (hasNum) sc += 3;
      if (/[$%\u20ac\u00a3]|\b(?:percent|billion|million|trillion|bps|basis points)\b/i.test(s)) sc += 1;
      if (si === 0) sc += 0.5;
      // Meta lines ("The episode's central argument...") and unnamed-host lines read weakest.
      if (/^(?:the|this|in this|in the)\s+(?:episode|conversation|discussion|interview)/i.test(s)) sc -= 3;
      if (/\b(?:one host|the hosts|a second major thread)\b/i.test(s)) sc -= 2;
      if (s.length > 220) sc -= 1.5;
      sc -= s.length / 400;
      cands.push({ s: s, sc: sc, pi: pi, si: si });
    });
  });
  var picked = [], used = {};
  paras.forEach(function(_, pi) {
    var best = null;
    cands.forEach(function(c) { if (c.pi === pi && (!best || c.sc > best.sc)) best = c; });
    if (best) { picked.push(best); used[best.pi + ':' + best.si] = 1; }
  });
  if (picked.length > 4) {
    picked.sort(function(a, b) { return b.sc - a.sc; });
    picked = picked.slice(0, 4);
  }
  if (picked.length < 3) {
    cands.slice().sort(function(a, b) { return b.sc - a.sc; }).forEach(function(c) {
      if (picked.length < 3 && !used[c.pi + ':' + c.si]) { picked.push(c); used[c.pi + ':' + c.si] = 1; }
    });
  }
  picked.sort(function(a, b) { return a.pi - b.pi || a.si - b.si; });
  return picked.map(function(c) { return c.s; });
}

/** One quote for the card: first direct quote with a named speaker, else any quote. */
function podcastCardQuote(item) {
  var qs = parseNotableQuotes(item && item.notable_quotes);
  var pick = null;
  qs.forEach(function(q) { if (!pick && !q.paraphrase && !isGenericSpeaker(cleanSpeakerName(q.speaker))) pick = q; });
  if (!pick) qs.forEach(function(q) { if (!pick && !q.paraphrase) pick = q; });
  if (!pick && qs.length) pick = qs[0];
  return pick;
}

function podcastSourceLine(item, dateStr) {
  var bits = [];
  if (item.source_name) bits.push(escapeDeepDiveText(item.source_name));
  if (dateStr) bits.push(escapeDeepDiveText(dateStr));
  var who = podcastNamedSpeaker(item);
  if (who) bits.push(escapeDeepDiveText(who));
  return bits.join(' &bull; ');
}

function podcastThesis(item) {
  var t = String((item && item.key_takeaway) || '').trim();
  if (t && !isInvestorFiller(t)) return t;
  var first = splitSummarySentences(String((item && item.summary) || '').split(/\n\s*\n/)[0] || '')[0];
  return first || '';
}

/** Home page podcast card (HTML string). */
function renderPodcastCardHTML(item, dateStr) {
  if (!item) return '';
  var id = parseInt(item.id, 10);
  var thesis = podcastThesis(item);
  var html = '<article class="pc" data-insight-id="' + (isFinite(id) ? id : '') + '">';
  html += '<div class="pc-top"><div class="pc-source">' + podcastSourceLine(item, dateStr) + '</div>' +
    podcastScoreBadgeHTML(item) + '</div>';
  if (item.title) html += '<h3 class="pc-title">' + escapeDeepDiveText(item.title) + '</h3>';
  if (thesis) html += '<p class="pc-thesis">' + escapeDeepDiveText(thesis) + '</p>';
  var bullets = podcastCardBullets(item, thesis);
  if (bullets.length) {
    html += '<ul class="pc-meat">' + bullets.map(function(b) {
      return '<li>' + escapeDeepDiveText(b) + '</li>';
    }).join('') + '</ul>';
  }
  var q = podcastCardQuote(item);
  if (q) {
    if (q.paraphrase) {
      html += '<p class="pc-quote pc-paraphrase">' + escapeDeepDiveText(q.quote) + '</p>';
    } else {
      var who = cleanSpeakerName(q.speaker);
      html += '<blockquote class="pc-quote">' + (who && !isGenericSpeaker(who) ? '<b>' + escapeDeepDiveText(who) + ':</b> ' : '') +
        '&ldquo;' + escapeDeepDiveText(q.quote) + '&rdquo;</blockquote>';
    }
  }
  html += '<div class="pc-foot"><span class="pc-meta">Deep dive: full summary, source quotes, what would change the view</span>' +
    (isFinite(id) ? '<button type="button" class="pc-dd-btn" onclick="event.stopPropagation(); showDeepDiveModal(' + id + ')">&#128269; Deep dive</button>' : '') +
    '</div></article>';
  return html;
}

function _ddParas(text) {
  var paras = String(text || '').split(/\n\s*\n/).map(function(p) { return p.trim(); }).filter(Boolean);
  return paras.map(function(p) { return '<p>' + escapeDeepDiveText(p) + '</p>'; }).join('');
}

/** Source line for the deep dive header: show, date, speaker, Ditka score when present. */
function podcastDeepDiveSourceLine(item, dateStr) {
  var bits = [];
  if (item.source_name) bits.push(item.source_name);
  if (dateStr) bits.push(dateStr);
  var who = podcastNamedSpeaker(item);
  if (who) bits.push(who);
  var s = podcastCardScore(item);
  if (s !== null) bits.push('Score ' + s + (isPodcastTopPick(item) ? ' (top pick)' : ''));
  return bits.join(' \u2022 ');
}

/** New deep dive: full summary, What's new, From the source, What would change the view. */
function generatePodcastDeepDiveHTML(item, dd) {
  item = item || {};
  dd = dd || {};
  var out = [];
  var summary = item.summary || '';
  if (String(summary).trim()) {
    out.push('<div class="dd-sec dd-summary"><h4>&#128221; Full summary</h4>' + _ddParas(summary) + '</div>');
  }
  if (dd.overview && String(dd.overview).trim()) {
    out.push('<div class="dd-sec dd-box dd-new"><h4>&#10024; What&rsquo;s new</h4>' + _ddParas(dd.overview) + '</div>');
  }
  var ev = String(dd.episode_evidence || '').trim();
  if (ev) {
    var lines = ev.split(/\n+/).map(function(l) { return l.trim(); }).filter(Boolean).map(function(l) {
      var m = l.match(/^([^:]{2,80}):\s+([\s\S]+)$/);
      if (m) {
        var who = cleanSpeakerName(m[1]);
        if (who && !isGenericSpeaker(who)) {
          return '<div><b>' + escapeDeepDiveText(who) + ':</b> ' + escapeDeepDiveText(m[2]) + '</div>';
        }
        return '<div>' + escapeDeepDiveText(m[2]) + '</div>';
      }
      return '<div>' + escapeDeepDiveText(l) + '</div>';
    });
    out.push('<div class="dd-sec dd-src"><h4>&#127897;&#65039; From the source</h4>' + lines.join('') + '</div>');
  }
  var fals = Array.isArray(dd.falsification_tracks) ? dd.falsification_tracks.filter(function(x) { return x && String(x).trim(); }) : [];
  if (fals.length) {
    out.push('<div class="dd-sec dd-change"><h4>&#128301; What would change the view</h4><ul>' +
      fals.map(function(f) { return '<li>' + escapeDeepDiveText(f) + '</li>'; }).join('') + '</ul></div>');
  }
  if (!out.length) {
    return '<div style="padding: 2rem; text-align: center; color: #8892b0;">Deep dive content not available for this insight.</div>';
  }
  return '<div class="dd-new-format">' + out.join('') + '</div>';
}
