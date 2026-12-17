"""Empty Mac export PRs: timestamp-only churn is a no-op; real content changes still publish."""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import export_semantic_diff as sd  # noqa: E402

DATA_JS = '''// Auto-generated data file

const dashboardData = {{
  schemaVersion: 2,
  generatedAt: "{gen}",
  chartsVersion: "{gen}",
  priceSnapshot: {{
  "QQQ": {{
    "price": {qqq},
    "updated_at": "{gen}"
  }}
  }},
  mainContent: {{"insights": [{insights}]}},
  podcastGuests: [{{"id": {gid}, "name": "Alan Waxman", "slug": "alan-waxman"}}]
}};
'''


def _git(repo, *a):
    return subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True, text=True)


def _write(repo, gen="2026-12-16T06:55:23", qqq=600.5, insights='{"id": 1, "summary": "Alpha."}',
           gid=100, summaries=None, status_extra=None):
    d = repo / "site" / "data"
    d.mkdir(parents=True, exist_ok=True)
    (d / "data.js").write_text(DATA_JS.format(gen=gen, qqq=qqq, insights=insights, gid=gid))
    (d / "podcast_summaries.json").write_text(json.dumps(
        summaries if summaries is not None else [{"id": 10, "episode_title": "Ep", "summary": "S"}], indent=2))
    (d / "podcast_guests.json").write_text(json.dumps([{"id": gid, "name": "Alan Waxman", "slug": "alan-waxman"}]))
    st = {"last_pipeline_run": gen}
    if status_extra:
        st.update(status_extra)
    (d / "status.json").write_text(json.dumps(st, indent=2))
    (repo / "site" / "index.html").write_text(
        f'<html><script src="./data/data.js?v={abs(hash(gen)) % 10**9}"></script></html>\n')
    (repo / "site" / "charts").mkdir(exist_ok=True)
    if not (repo / "site" / "charts" / "QQQ_chart.png").exists():
        (repo / "site" / "charts" / "QQQ_chart.png").write_bytes(b"\x89PNG-one")


def _repo(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    _write(repo)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    return repo


def test_timestamp_only_churn_is_noop_and_reverted(tmp_path):
    repo = _repo(tmp_path)
    _write(repo, gen="2026-12-16T12:14:55", gid=202)  # new stamps, renumbered guest ids, new ?v=
    assert sd.changed_site_paths(repo), "fixture should dirty the tree"
    changed, paths = sd.semantic_changes(repo)
    assert not changed, paths
    sd.discard_site_churn(repo)
    assert sd.changed_site_paths(repo) == []
    assert _git(repo, "status", "--porcelain").stdout.strip() == ""


def test_new_summary_triggers_publish(tmp_path):
    repo = _repo(tmp_path)
    _write(repo, gen="2026-12-16T12:14:55",
           summaries=[{"id": 10, "episode_title": "Ep", "summary": "S"},
                      {"id": 11, "episode_title": "New", "summary": "N"}])
    changed, paths = sd.semantic_changes(repo)
    assert changed and "site/data/podcast_summaries.json" in paths


def test_changed_insight_triggers_publish(tmp_path):
    repo = _repo(tmp_path)
    _write(repo, gen="2026-12-16T12:14:55", insights='{"id": 1, "summary": "Alpha, edited."}')
    changed, paths = sd.semantic_changes(repo)
    assert changed and "site/data/data.js" in paths


def test_price_or_chart_change_still_publishes(tmp_path):
    repo = _repo(tmp_path)
    _write(repo, gen="2026-12-16T12:14:55", qqq=611.0)
    assert sd.semantic_changes(repo)[0]
    repo2 = (tmp_path / "b").mkdir() or _repo(tmp_path / "b")
    _write(repo2, gen="2026-12-16T12:14:55")
    (repo2 / "site" / "charts" / "QQQ_chart.png").write_bytes(b"\x89PNG-two")
    assert sd.semantic_changes(repo2)[0]


def test_override_text_fix_triggers_publish(tmp_path):
    repo = _repo(tmp_path)
    _write(repo, gen="2026-12-16T12:14:55",
           summaries=[{"id": 10, "episode_title": "Ep", "summary": "OpenAI fixed"}])
    assert sd.semantic_changes(repo)[0]


def test_git_push_short_circuits_before_staging():
    src = (Path(__file__).resolve().parent / "auto_pipeline.py").read_text()
    body = src[src.index("def git_push("):]
    assert body.index("semantic_changes(") < body.index('status_cmd = ["git", "status", "--porcelain"]')
    assert "skipped commit/PR" in body
