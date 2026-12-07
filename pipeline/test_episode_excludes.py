"""episode_excludes.json drops hidden cards from export without touching other episodes."""
import json

import export_data


def test_episode_excludes_file_lists_748_not_751():
    ep_ids, insight_ids = export_data._load_episode_excludes()
    assert 748 in ep_ids
    assert 756 in insight_ids
    assert 751 not in ep_ids
    assert 760 not in insight_ids


def test_drop_summary_and_archive_insight_keeps_dell_card():
    summaries = [
        {"id": 748, "podcast_name": "Invest Like the Best", "episode_title": "EP.450 David George"},
        {"id": 751, "podcast_name": "Invest Like the Best", "episode_title": "EP.503 Michael Dell"},
    ]
    archive = {
        "insights": [
            {"id": 756, "podcast_episode_id": 748, "title": "EP.450 David George"},
            {"id": 760, "podcast_episode_id": 751, "title": "EP.503 Michael Dell"},
        ]
    }
    deepdives = {
        "756": {"insight_id": 756, "podcast_episode_id": 748, "overview": "George"},
        "760": {"insight_id": 760, "podcast_episode_id": 751, "overview": "Dell"},
    }
    # Pundit id 90 must not be treated as an episode id.
    pundits = [
        {"id": 90, "name": "David George", "last_episode_title": "David George & Jack Altman"},
        {"id": 1, "name": "Someone Else", "last_episode_title": "Other"},
    ]
    export_data._drop_excluded_episodes(summaries)
    export_data._drop_excluded_episodes(archive)
    export_data._drop_excluded_episodes(deepdives)
    export_data._drop_excluded_episodes(pundits)
    assert [r["id"] for r in summaries] == [751]
    assert [r["id"] for r in archive["insights"]] == [760]
    assert "756" not in deepdives and "760" in deepdives
    assert [p["id"] for p in pundits] == [90, 1]


def test_apply_summary_overrides_also_drops_excluded_episode():
    payload = {
        "insights": [
            {"id": 756, "podcast_episode_id": 748, "title": "EP.450", "summary": "x"},
            {"id": 760, "podcast_episode_id": 751, "title": "EP.503", "summary": "y"},
        ]
    }
    export_data._apply_summary_overrides(payload)
    assert [r["id"] for r in payload["insights"]] == [760]


def test_episode_id_756_not_dropped_as_insight_756():
    """Excluded insight 756 must not hide a later episode whose podcast_episodes.id is also 756."""
    summaries = [
        {"id": 756, "podcast_name": "Latent Space", "episode_title": "Inside Ode with Anthropic's $1.5B AI Services Bet"},
        {"id": 748, "podcast_name": "Invest Like the Best", "episode_title": "EP.450 David George"},
    ]
    archive = {
        "insights": [
            {"id": 756, "podcast_episode_id": 748, "title": "EP.450 David George"},
            {"id": 765, "podcast_episode_id": 756, "title": "Inside Ode with Anthropic's $1.5B AI Services Bet"},
        ]
    }
    export_data._drop_excluded_episodes(summaries)
    export_data._drop_excluded_episodes(archive)
    assert [r["id"] for r in summaries] == [756]
    assert [r["id"] for r in archive["insights"]] == [765]
