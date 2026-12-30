#!/usr/bin/env python3
"""Homepage data bundle (Dec 16 2026, Jared: "Trim the homepage, way too heavy").

index.html used to load the full site/data/data.js (~8.6 MB: the whole archive, every deep dive
and the full pundit roster) just to show 12 cards. This module writes site/data/home_data.js with
only what the homepage renders:

  * mainContent (the main cards, Overton terms, definitions)
  * deep dives for the main-page cards only (opened from the card's Deep Dive button)
  * the top HOME_PUNDITS pundits (the homepage shows 12; the full roster stays on archive.html)
  * priceSnapshot, suggestedTerms, podcastGuests, generatedAt/chartsVersion, portfolio ({})

The full data.js, archive.json and pundits.json are still written unchanged for archive.html,
debait.html and the pipeline checks. home_data.js has the same "const dashboardData = {...};"
shape as data.js, so publish_guard.parse_data_js reads both.

CLI (regenerate from an existing data.js, no DB needed):
    python3 pipeline/home_bundle.py [site/data/data.js] [site/data/home_data.js]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HOME_PUNDITS = 12
HOME_CARDS = 12
# Hard cap; test_home_bundle.py and publish_site.validate_site_bundle enforce it.
MAX_HOME_BUNDLE_BYTES = 400_000

# Homepage guest-card cite fields (must match guest_cite_publish_filter._CITE_FIELDS).
# When pundit_appearances.json is missing, these are preserved from the prior home_data.js
# so an automated export cannot silently wipe committed cites.
HOME_GUEST_CITE_FIELDS = (
    "last_episode_title",
    "last_podcast_name",
    "last_episode_date",
    "last_proof_cite",
    "last_proof_snippet",
    "last_main_idea",
    "supporting_takeaway",
)

KEY_ORDER = (
    "schemaVersion", "generatedAt", "chartsVersion", "homeBundle", "priceSnapshot", "tickerScores",
    "mainContent", "deepDives", "suggestedTerms", "podcastGuests", "pundits", "portfolio",
)


def _date_key(item: dict) -> str:
    for k in ("episode_release_date", "source_date", "added_date"):
        v = item.get(k)
        if v:
            return str(v)[:10]
    return ""


def home_insight_ids(main_content: dict) -> list[str]:
    """Ids of the cards index.html shows: display_on_main == 1, newest first, first HOME_CARDS."""
    insights = [i for i in (main_content or {}).get("insights") or [] if isinstance(i, dict)]
    shown = [i for i in insights if i.get("display_on_main") == 1]
    shown.sort(key=_date_key, reverse=True)
    return [str(i.get("id")) for i in shown[:HOME_CARDS]]


def _attach_appearance_episodes(pundits: list, appearance_by_id: dict | None) -> list:
    if not appearance_by_id:
        return list(pundits)
    out = []
    for p in pundits:
        if not isinstance(p, dict):
            out.append(p)
            continue
        row = dict(p)
        apps = appearance_by_id.get(str(row.get("id")))
        if apps is None:
            apps = appearance_by_id.get(row.get("id"))
        if apps:
            row["_appearance_episodes"] = apps
        out.append(row)
    return out


def sidecar_usable(appearance_by_id: dict | None) -> bool:
    """True when pundit_appearances.json (or an in-memory stand-in) has rows to filter on."""
    return isinstance(appearance_by_id, dict) and bool(appearance_by_id)


def count_cited_home_pundits(pundits: list | None) -> int:
    n = 0
    for p in pundits or []:
        if isinstance(p, dict) and str(p.get("last_main_idea") or "").strip():
            n += 1
    return n


def _load_prior_home_pundits(path: Path | None) -> list | None:
    if path is None or not path.is_file():
        return None
    try:
        data = parse_dashboard_js(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    pundits = data.get("pundits")
    return pundits if isinstance(pundits, list) else None


def preserve_home_guest_cites(home_pundits: list, prior_pundits: list | None) -> list:
    """Copy cite fields from a prior home_data.js slice onto the new card list by id.

    Card list/order/scores stay on home_pundits; only HOME_GUEST_CITE_FIELDS are restored.
    Cards with no prior row (new ids) keep whatever the filter produced.
    """
    if not prior_pundits:
        return list(home_pundits)
    prior_by_id: dict[str, dict] = {}
    for p in prior_pundits:
        if isinstance(p, dict) and p.get("id") is not None:
            prior_by_id[str(p["id"])] = p
    out = []
    for p in home_pundits:
        if not isinstance(p, dict):
            out.append(p)
            continue
        row = dict(p)
        prior = prior_by_id.get(str(row.get("id")))
        if prior is not None:
            for field in HOME_GUEST_CITE_FIELDS:
                if field in prior:
                    row[field] = prior.get(field)
        out.append(row)
    return out


def build_home_bundle(data: dict, *, site_data_dir: Path | None = None,
                      summaries: list | None = None,
                      appearance_by_id: dict | None = None,
                      prior_home_pundits: list | None = None,
                      warn: bool = True) -> dict:
    """Return the homepage subset of a full dashboardData dict.

    Homepage pundit cards cite only publish=true speaking appearances (see
    guest_cite_publish_filter). Archive / full data.js pundits are unchanged.

    When site_data_dir is set and appearance_by_id is omitted, loads
    pundit_appearances.json the same way write_home_bundle / real export does.

    If that sidecar is missing/empty, cite fields are preserved from the prior
    home_data.js (prior_home_pundits or site_data_dir/home_data.js) so an
    automated export cannot silently clear committed guest cites.
    """
    data_dir = Path(site_data_dir) if site_data_dir is not None else None
    if summaries is None and data_dir is not None:
        loaded = _load_json_if_present(data_dir / "podcast_summaries.json")
        summaries = loaded if isinstance(loaded, list) else None
    if appearance_by_id is None and data_dir is not None:
        loaded = _load_json_if_present(data_dir / "pundit_appearances.json")
        appearance_by_id = loaded if isinstance(loaded, dict) else None

    main = data.get("mainContent") or {}
    deep = data.get("deepDives") or {}
    # Every main-page card keeps its deep dive (not just the top 12) so a card is never left
    # without its Deep Dive button if index.html's slice changes.
    main_ids = {str(i.get("id")) for i in (main.get("insights") or [])
                if isinstance(i, dict) and i.get("display_on_main") == 1}
    main_ids.update(home_insight_ids(main))
    pundits = data.get("pundits") or []
    home_pundits = list(pundits[:HOME_PUNDITS]) if isinstance(pundits, list) else []
    if home_pundits:
        from guest_cite_publish_filter import apply_home_guest_cite_filter
        home_pundits = _attach_appearance_episodes(home_pundits, appearance_by_id)
        home_pundits = apply_home_guest_cite_filter(
            home_pundits,
            archive=data.get("archive"),
            main_content=main,
            summaries=summaries,
            dashboard_data=data,
            site_data_dir=site_data_dir,
        )
        if not sidecar_usable(appearance_by_id):
            prior = prior_home_pundits
            if prior is None and data_dir is not None:
                prior = _load_prior_home_pundits(data_dir / "home_data.js")
            prior_cited = count_cited_home_pundits(prior)
            if warn:
                print(
                    "WARN home_bundle: pundit_appearances.json missing or empty; "
                    "preserving guest cite fields from committed home_data.js "
                    f"(prior cited cards: {prior_cited}). "
                    "Re-run a full DB export so the sidecar can refresh cites."
                )
            if prior:
                home_pundits = preserve_home_guest_cites(home_pundits, prior)
    return {
        "schemaVersion": data.get("schemaVersion", 2),
        "generatedAt": data.get("generatedAt") or "",
        "chartsVersion": data.get("chartsVersion"),
        "homeBundle": True,
        "priceSnapshot": data.get("priceSnapshot") or {},
        "tickerScores": [],
        "mainContent": main,
        "deepDives": {k: v for k, v in deep.items() if str(k) in main_ids},
        "suggestedTerms": data.get("suggestedTerms") or [],
        "podcastGuests": data.get("podcastGuests") or [],
        "pundits": home_pundits,
        "portfolio": data.get("portfolio") or {},
    }


def render_home_js(bundle: dict) -> str:
    lines = []
    for k in KEY_ORDER:
        if k not in bundle:
            continue
        lines.append(f"  {k}: {json.dumps(bundle[k], ensure_ascii=False, separators=(',', ':'))}")
    body = ",\n".join(lines)
    return (
        "// Auto-generated homepage data (subset of data.js; see pipeline/home_bundle.py)\n"
        "// DO NOT EDIT MANUALLY\n\n"
        "const dashboardData = {\n" + body + "\n};\n\n"
        "if (typeof module !== 'undefined' && module.exports) {\n"
        "  module.exports = dashboardData;\n"
        "}\n"
    )


def _load_json_if_present(path: Path):
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def write_home_bundle(data: dict, out_path: Path, *, site_data_dir: Path | None = None,
                      summaries: list | None = None,
                      appearance_by_id: dict | None = None) -> int:
    data_dir = site_data_dir or out_path.parent
    if summaries is None:
        summaries = _load_json_if_present(data_dir / "podcast_summaries.json")
    if appearance_by_id is None:
        appearance_by_id = _load_json_if_present(data_dir / "pundit_appearances.json")
    # Load prior cites BEFORE overwriting out_path (same path on real export).
    prior_home_pundits = _load_prior_home_pundits(out_path)
    if prior_home_pundits is None and data_dir != out_path.parent:
        prior_home_pundits = _load_prior_home_pundits(data_dir / "home_data.js")
    js = render_home_js(build_home_bundle(
        data,
        site_data_dir=data_dir,
        summaries=summaries if isinstance(summaries, list) else None,
        appearance_by_id=appearance_by_id if isinstance(appearance_by_id, dict) else None,
        prior_home_pundits=prior_home_pundits,
    ))
    size = len(js.encode("utf-8"))
    if size > MAX_HOME_BUNDLE_BYTES:
        raise RuntimeError(
            f"Refuse to write {out_path.name}: {size} bytes > cap {MAX_HOME_BUNDLE_BYTES}. "
            "The homepage bundle must stay small; check what grew in home_bundle.build_home_bundle."
        )
    out_path.write_text(js, encoding="utf-8")
    return size


def parse_dashboard_js(text: str) -> dict:
    """Parse a "const dashboardData = {...};" file (data.js or home_data.js)."""
    a = text.index("{", text.index("const dashboardData"))
    b = text.index("\n};", a)
    body = re.sub(r"(?m)^\s*//.*$", "", text[a:b + 2])
    body = re.sub(r"(?m)^(\s*)([A-Za-z_]\w*):", r'\g<1>"\g<2>":', body)
    return json.loads(body)


def main(argv: list[str]) -> int:
    here = Path(__file__).resolve().parents[1]
    src = Path(argv[1]) if len(argv) > 1 else here / "site" / "data" / "data.js"
    dst = Path(argv[2]) if len(argv) > 2 else src.with_name("home_data.js")
    data = parse_dashboard_js(src.read_text(encoding="utf-8"))
    size = write_home_bundle(data, dst, site_data_dir=src.parent)
    print(f"✓ Wrote {dst} ({size:,} bytes; full {src.name} is {src.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
