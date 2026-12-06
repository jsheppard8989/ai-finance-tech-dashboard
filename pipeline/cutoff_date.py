"""
Hard stop: do not download, analyze, or otherwise process anything older than Feb 2026.
Used by curate, fetch_latest, and analyze_transcript.
"""
# Episodes with published_date or episode_date before this are skipped everywhere.
CUTOFF_DATE_ISO = "2026-02-01"

def is_before_cutoff(published_date_str: str) -> bool:
    """True if the episode is before the cutoff (should be skipped)."""
    if not published_date_str or not isinstance(published_date_str, str):
        return False  # Unknown date: allow (or could treat as skip; we allow to avoid blocking)
    pub = (published_date_str.strip() or "")[:10]
    if len(pub) < 10:
        return False
    return pub < CUTOFF_DATE_ISO

def should_skip_episode_date(episode_date) -> bool:
    """True if this episode is before the Feb 2026 cutoff and must not be analyzed or published.

    Accepts a datetime.date, datetime.datetime, or YYYY-MM-DD string. Unknown/empty
    dates are not skipped (same as is_before_cutoff). Pre-cutoff dates are skipped
    whether or not an RSS sidecar is present — we never restamp them to today().
    """
    if episode_date is None:
        return False
    if hasattr(episode_date, "strftime"):
        return episode_date.strftime("%Y-%m-%d") < CUTOFF_DATE_ISO
    return is_before_cutoff(str(episode_date))

