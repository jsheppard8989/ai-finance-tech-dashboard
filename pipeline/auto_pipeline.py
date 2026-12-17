#!/usr/bin/env python3
"""
Fully automated pipeline - no approval step needed.
Runs end-to-end: fetch → transcribe → analyze → export → push to GitHub. Weekly Debait is opt-in (DEBATE_WEEKLY=1), not standing.
Sends a summary notification after completion.

Fetch step uses --queue-only: new episodes are enqueued to whisper_queue/ and
the external worker (whisper_worker.sh) transcribes them; completed transcripts
are swept from whisper_done/ on the next run. Ensure the worker is running for
transcription to complete.

Usage:
  python3 auto_pipeline.py              # Full pipeline
  python3 auto_pipeline.py --analyze-only  # Just analyze unprocessed transcripts + export
"""

import sys
import os
import json
import subprocess
from pathlib import Path
from datetime import datetime, timedelta

sys.path.insert(0, str(Path(__file__).parent))

from db_manager import get_db, DailyScore
from site_text_sanitize import strip_reader_advice
from datetime import date
from workspace_paths import PIPELINE_DIR, SITE_DIR, STATE_DIR, WORKSPACE_ROOT as WORKSPACE

LOCK_FILE = STATE_DIR / "auto_pipeline.lock"
TERM_CURATION_STATE_FILE = STATE_DIR / "term_curation_last_run.json"


def _load_dotenv(env_path: Path) -> None:
    """Load .env into os.environ (simple key=value). Used for GITHUB_PUSH_TOKEN."""
    if not env_path.exists():
        return
    try:
        with open(env_path, "r") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    k, v = line.split("=", 1)
                    k, v = k.strip(), v.strip()
                    if not k or not v:
                        continue
                    # Prefer .env for API keys when the shell left an empty placeholder.
                    prev = str(os.environ.get(k, "")).strip()
                    if k.endswith("_API_KEY") or k in ("GITHUB_PUSH_TOKEN", "MOONSHOT_API_KEY"):
                        if not prev:
                            os.environ[k] = v
                    elif k not in os.environ:
                        os.environ[k] = v
    except Exception:
        pass

def acquire_lock(max_age_hours: int = 6) -> bool:
    """
    Prevent concurrent runs by using a simple lock file.
    If the lock is older than max_age_hours, treat it as stale and replace it.
    """
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    try:
        # O_CREAT | O_EXCL ensures we fail if the file already exists
        fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        return True
    except FileExistsError:
        try:
            mtime = datetime.fromtimestamp(LOCK_FILE.stat().st_mtime)
            if now - mtime > timedelta(hours=max_age_hours):
                print(f"⚠ Stale lock detected (older than {max_age_hours}h); removing and continuing.")
                LOCK_FILE.unlink(missing_ok=True)
                return acquire_lock(max_age_hours)
        except Exception as e:
            print(f"⚠ Could not inspect existing lock file: {e}")
        print("Another auto_pipeline.py run appears to be in progress; exiting.")
        return False


def release_lock() -> None:
    """Remove the lock file if it exists."""
    try:
        LOCK_FILE.unlink(missing_ok=True)
    except Exception:
        pass

def send_notification(title: str, message: str, priority: int = 0):
    """Log-only alert (Oct 22 2026: Jared no longer wants these texted to him).

    Prints the alert (launchd captures stdout in pipeline/logs/*.out) and appends
    it to pipeline/logs/alerts.log. No iMessage is sent.
    """
    line = f"{title}: {message}".replace("\n", " | ")
    print(f"  [alert, log only] {line}")
    try:
        log_dir = PIPELINE_DIR / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(log_dir / "alerts.log", "a", encoding="utf-8") as f:
            f.write(f"{stamp} [p{priority}] {line}\n")
    except Exception as e:
        print(f"  alert log write failed: {e}")


def run_script(name: str, script: str, timeout: int = 300, extra_args: list = None) -> bool:
    """Run a pipeline script and return success. extra_args: optional list of CLI args (e.g. ['--queue-only'])."""
    print(f"\n{'='*60}")
    print(f"STEP: {name}")
    print(f"{'='*60}")
    cmd = [sys.executable, script]
    if extra_args:
        cmd.extend(extra_args)
    try:
        result = subprocess.run(
            cmd,
            capture_output=True, text=True,
            cwd=PIPELINE_DIR, timeout=timeout
        )
        print(result.stdout[-3000:] if len(result.stdout) > 3000 else result.stdout)
        if result.stderr:
            print("STDERR:", result.stderr[-1000:])
        ok = result.returncode == 0
        print(f"{'✓' if ok else '✗'} {name} {'completed' if ok else 'failed'}")
        return ok
    except subprocess.TimeoutExpired:
        print(f"✗ {name} timed out after {timeout}s")
        return False
    except Exception as e:
        print(f"✗ {name} error: {e}")
        return False


def load_term_curation_summary() -> dict:
    """Best-effort load of auto_curate_terms run summary."""
    if not TERM_CURATION_STATE_FILE.exists():
        return {}
    try:
        data = json.loads(TERM_CURATION_STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def analyze_transcripts() -> int:
    """Run AI analysis on unprocessed transcripts."""
    print("\n" + "="*60)
    print("STEP: Transcript AI Analysis")
    print("="*60)
    _load_dotenv(WORKSPACE / ".env")
    try:
        from analyze_transcript import process_all_transcripts
        result = process_all_transcripts()
        processed = result.get('processed', 0)
        print(f"✓ Analyzed {processed} new transcripts")
        return processed
    except Exception as e:
        print(f"✗ Transcript analysis failed: {e}")
        import traceback; traceback.print_exc()
        return 0


def import_newsletters() -> int:
    """Import newsletters from inbox/ into database."""
    print("\n" + "="*60)
    print("STEP: Newsletter Import")
    print("="*60)
    db = get_db()
    inbox_dir = PIPELINE_DIR / "inbox"
    imported = 0

    disruption_keywords = [
        'disruption', 'disruptive', 'paradigm shift', 'game changer',
        'breakthrough', 'transformation', 'revolutionary', 'inflection point'
    ]

    from db_manager import TickerMention

    for json_file in inbox_dir.glob("*.json"):
        try:
            with open(json_file, 'r') as f:
                data = json.load(f)

            sender = data.get('sender', 'Unknown')
            subject = data.get('subject', '')
            content = str(subject) + ' ' + str(data.get('content_preview', ''))
            is_disruption = any(kw in content.lower() for kw in disruption_keywords)

            # Insert into newsletters table directly
            with db._get_connection() as conn:
                # Check for duplicate
                existing = conn.execute(
                    "SELECT id FROM newsletters WHERE subject = ? AND sender = ?",
                    (subject[:200], sender)
                ).fetchone()
                if existing:
                    print(f"  ⏭ Already in DB: {subject[:60]}")
                    continue

                conn.execute("""
                    INSERT INTO newsletters (sender, subject, received_date,
                        content_preview, extracted_tickers, is_processed,
                        disruption_keywords_found, added_to_site)
                    VALUES (?, ?, ?, ?, ?, 1, ?, 0)
                """, (
                    sender,
                    subject[:200],
                    data.get('date', str(datetime.now().date())),
                    data.get('content_preview', '')[:1000],
                    json.dumps(data.get('extracted_tickers', [])),
                    is_disruption
                ))

            # Add ticker mentions
            for ticker in data.get('extracted_tickers', []):
                mention = TickerMention(
                    ticker=ticker,
                    source_type='newsletter',
                    source_name=sender,
                    episode_title=subject[:100],
                    context=data.get('content_preview', '')[:300],
                    is_disruption_focused=is_disruption
                )
                db.add_ticker_mention(mention)

            imported += 1
            print(f"  ✓ Imported: {sender}: {subject[:60]}")

        except Exception as e:
            print(f"  ✗ Error importing {json_file.name}: {e}")

    print(f"✓ Total newsletters imported: {imported}")
    return imported


def aggregate_scores():
    """Aggregate daily ticker scores with proper conviction and contrarian calculations."""
    print("\n" + "="*60)
    print("STEP: Aggregate Daily Scores")
    print("="*60)
    db = get_db()
    today = date.today()
    top_tickers = db.get_top_tickers(date_filter=today, limit=30)
    
    # Get all sentiment and timeframe data for today in one query
    with db._get_connection() as conn:
        cursor = conn.execute("""
            SELECT ticker, sentiment, COUNT(*) as count 
            FROM ticker_mentions 
            WHERE date(mention_date) = ?
            GROUP BY ticker, sentiment
        """, (today,))
        sentiment_rows = cursor.fetchall()
        
        cursor = conn.execute("""
            SELECT ticker, timeframe, COUNT(*) as count 
            FROM ticker_mentions 
            WHERE date(mention_date) = ?
            GROUP BY ticker, timeframe
        """, (today,))
        timeframe_rows = cursor.fetchall()
    
    # Organize sentiment data by ticker
    sentiment_by_ticker = {}
    for r in sentiment_rows:
        if r['ticker'] not in sentiment_by_ticker:
            sentiment_by_ticker[r['ticker']] = {}
        sentiment_by_ticker[r['ticker']][r['sentiment']] = r['count']
    
    # Organize timeframe data by ticker
    timeframe_by_ticker = {}
    for r in timeframe_rows:
        if r['ticker'] not in timeframe_by_ticker:
            timeframe_by_ticker[r['ticker']] = {}
        timeframe_by_ticker[r['ticker']][r['timeframe']] = r['count']
    
    scores = []
    for i, row in enumerate(top_tickers, 1):
        # Calculate conviction level from average conviction score
        avg_conviction = row.get('avg_conviction', 50) or 50
        if avg_conviction >= 70:
            conviction_level = 'high'
        elif avg_conviction >= 40:
            conviction_level = 'medium'
        else:
            conviction_level = 'low'
        
        # Get sentiment distribution for contrarian signal calculation
        sentiment_counts = sentiment_by_ticker.get(row['ticker'], {})
        bullish = sentiment_counts.get('bullish', 0)
        bearish = sentiment_counts.get('bearish', 0)
        total = sum(sentiment_counts.values())
        
        # Determine contrarian signal
        if total >= 3 and bearish > bullish:
            contrarian_signal = 'contrarian'
        elif total >= 3 and bullish > bearish * 2:
            contrarian_signal = 'crowded'
        else:
            contrarian_signal = 'neutral'
        
        # Calculate timeframe - use most common timeframe
        timeframe_counts = timeframe_by_ticker.get(row['ticker'], {})
        if timeframe_counts:
            # Sort by count descending and pick most common
            most_common = max(timeframe_counts.items(), key=lambda x: x[1])
            timeframe = most_common[0] if most_common[0] else 'unspecified'
        else:
            timeframe = 'unspecified'
        
        score = DailyScore(
            ticker=row['ticker'],
            date=today,
            total_score=row['total_score'],
            podcast_mentions=row['podcast_count'],
            newsletter_mentions=row['newsletter_count'],
            disruption_signals=0,
            unique_sources=row['unique_sources'],
            conviction_level=conviction_level,
            contrarian_signal=contrarian_signal,
            timeframe=timeframe,
            rank=i
        )
        scores.append(score)
    db.save_daily_scores(scores)
    print(f"✓ Saved {len(scores)} daily scores")
    return len(scores)


def _load_main_insight_skips() -> list[int]:
    """Permanent homepage skips from pipeline/main_insight_skips.json.

    These ids are never selected for Latest Insights. The file is the source of
    truth the next publish keeps. main_insight_pins.json is not applied.
    """
    skip_path = PIPELINE_DIR / "main_insight_skips.json"
    if not skip_path.exists():
        return []
    try:
        data = json.loads(skip_path.read_text())
    except Exception as e:
        print(f"  ⚠ Could not read {skip_path.name}: {e}")
        return []
    raw = data.get("skipped_insight_ids") or data.get("skips") or []
    skips: list[int] = []
    seen = set()
    for x in raw:
        try:
            iid = int(x)
        except (TypeError, ValueError):
            continue
        if iid not in seen:
            seen.add(iid)
            skips.append(iid)
    return skips


def sync_main_insights_with_deepdives(max_on_main: int = 12) -> int:
    """Turn on main-page display for the newest analyzed insights that have Deep Dives.

    Clears display_on_main for all non-archived rows, then enables up to ``max_on_main``
    (12) insights that have a ``deep_dive_content`` row and are not in
    ``pipeline/main_insight_skips.json``.

    "Analyzed" means the linked episode is processed (``is_processed=1``), or the
    insight has no episode row. Order is newest episode/source date, then id:
    ``COALESCE(episode_date, source_date) DESC, id DESC``. Pins in
    ``main_insight_pins.json`` are not applied, so a full pin list cannot occupy
    the homepage slots.

    Sets ``podcast_episodes.added_to_site=1`` for ANY episode that has a non-archived
    insight with a deep_dive_content row (archive-ready), regardless of whether it's on
    the main page. This decouples "site-published" from "on-main".
    """
    db = get_db()
    skips = _load_main_insight_skips()
    with db._get_connection() as conn:
        conn.execute(
            """
            UPDATE latest_insights SET display_on_main = 0
            WHERE archived_date IS NULL
            """
        )
        skip_sql = ""
        params: list = []
        if skips:
            ph = ",".join("?" * len(skips))
            skip_sql = f"AND li.id NOT IN ({ph})"
            params.extend(skips)
        params.append(max_on_main)
        rows = conn.execute(
            f"""
            SELECT li.id FROM latest_insights li
            INNER JOIN deep_dive_content ddc ON ddc.insight_id = li.id
            LEFT JOIN podcast_episodes pe ON pe.id = li.podcast_episode_id
            WHERE li.archived_date IS NULL
              AND (pe.id IS NULL OR pe.is_processed = 1)
              {skip_sql}
            ORDER BY COALESCE(pe.episode_date, li.source_date) DESC, li.id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        main_ids = [int(r["id"]) for r in rows]

        for iid in main_ids:
            conn.execute(
                "UPDATE latest_insights SET display_on_main = 1 WHERE id = ?",
                (iid,),
            )
        # Set added_to_site=1 for episodes with non-archived insight AND deep dive content
        # (archive-ready), regardless of display_on_main. This decouples "published" from "on main".
        conn.execute(
            """
            UPDATE podcast_episodes
            SET added_to_site = CASE
                WHEN id IN (
                    SELECT li.podcast_episode_id
                    FROM latest_insights li
                    INNER JOIN deep_dive_content ddc ON ddc.insight_id = li.id
                    WHERE li.archived_date IS NULL
                      AND li.podcast_episode_id IS NOT NULL
                ) THEN 1 ELSE 0 END
            WHERE id IN (
                SELECT DISTINCT podcast_episode_id FROM latest_insights
                WHERE podcast_episode_id IS NOT NULL
            )
            """
        )
        # Count episodes marked as site-published (insight + deep dive)
        site_published_count = conn.execute(
            """
            SELECT COUNT(DISTINCT pe.id)
            FROM podcast_episodes pe
            INNER JOIN latest_insights li ON li.podcast_episode_id = pe.id
            INNER JOIN deep_dive_content ddc ON ddc.insight_id = li.id
            WHERE li.archived_date IS NULL AND pe.added_to_site = 1
            """
        ).fetchone()[0]
    print(f"  ✓ Main insight list synced ({len(main_ids)} on main, {site_published_count} site-published; skips={skips})")
    return len(main_ids)


def promote_episodes_to_insights() -> int:
    """Promote newly-analyzed podcast episodes into latest_insights for website display.
    
    Picks up any podcast_episodes that are is_processed=1 but have no corresponding
    latest_insights row, and inserts insight rows with display_on_main=0 until Deep Dives
    exist; auto_pipeline calls sync_main_insights_with_deepdives() after generate_deepdives.
    """
    print("\n" + "="*60)
    print("STEP: Promote Episodes to Insights")
    print("="*60)
    db = get_db()
    promoted = 0

    with db._get_connection() as conn:
        # Find processed episodes not yet in latest_insights
        cursor = conn.execute("""
            SELECT pe.id, pe.podcast_name, pe.episode_title, pe.episode_date,
                   pe.summary, pe.key_takeaways, pe.key_tickers, pe.investment_thesis,
                   pe.transcript_path, pe.notable_quotes
            FROM podcast_episodes pe
            WHERE pe.is_processed = 1
              AND pe.id NOT IN (
                  SELECT podcast_episode_id FROM latest_insights
                  WHERE podcast_episode_id IS NOT NULL
              )
            ORDER BY pe.episode_date DESC, pe.id DESC
        """)
        episodes = cursor.fetchall()

    print(f"Found {len(episodes)} processed episodes not yet in insights")

    from analyze_transcript import is_hostile_transcript_stem

    for ep in episodes:
        ep = dict(ep)

        tp = (ep.get("transcript_path") or "").strip()
        if tp:
            stem = Path(tp).stem
            pn = (ep.get("podcast_name") or "").strip()
            if is_hostile_transcript_stem(stem) and pn in ("Unknown Podcast", "Unknown", ""):
                print(
                    f"  ⏭ Not promoting episode {ep['id']}: transcript stem is URL-like/CDN "
                    f"and podcast_name is unknown — fix or delete this row."
                )
                continue

        # Derive key_takeaway from investment_thesis or first key_takeaway bullet
        key_takeaway = ep['investment_thesis'] or ''
        if not key_takeaway and ep['key_takeaways']:
            try:
                takeaways = json.loads(ep['key_takeaways']) if isinstance(ep['key_takeaways'], str) else ep['key_takeaways']
                key_takeaway = takeaways[0] if takeaways else ''
            except Exception:
                key_takeaway = ''
        # Backstop: drop generic reader advice; fall back to the first clean bullet
        key_takeaway = strip_reader_advice(key_takeaway or '')
        if not key_takeaway and ep['key_takeaways']:
            try:
                _tk = json.loads(ep['key_takeaways']) if isinstance(ep['key_takeaways'], str) else ep['key_takeaways']
                for _b in (_tk or []):
                    _b = strip_reader_advice(_b or '') if isinstance(_b, str) else ''
                    if _b:
                        key_takeaway = _b
                        break
            except Exception:
                pass
        key_takeaway = (key_takeaway or '')[:500]

        # Derive tickers_mentioned from key_tickers JSON
        tickers = ep['key_tickers'] or '[]'

        # Sentiment rule (neutral-default): only set bullish/bearish when the
        # summary itself says a market, company, or asset should move in a
        # direction. A negative-sounding topic (conquest, censorship, acquisition)
        # is NOT a direction. Prefer an explicit analyzer sentiment if stored;
        # otherwise default to neutral.
        sentiment = 'neutral'
        text = ((ep['summary'] or '') + ' ' + (ep['investment_thesis'] or '')).lower()
        # Explicit directional phrases — not loose topic keywords
        bullish_phrases = [
            'bullish on', 'shares should rise', 'price target above', 'buy rating',
            'upgrade to buy', 'expect gains', 'upside to', 'long position',
        ]
        bearish_phrases = [
            'bearish on', 'shares should fall', 'price target below', 'sell rating',
            'downgrade to sell', 'expect losses', 'downside to', 'short position',
        ]
        if any(p in text for p in bullish_phrases):
            sentiment = 'bullish'
        elif any(p in text for p in bearish_phrases):
            sentiment = 'bearish'

        # Date consistency: source_date MUST equal episode release date so insights and pundits show the same date for the same episode.
        ep_date = ep['episode_date']
        try:
            source_date = str(ep_date) if ep_date else str(date.today())
        except Exception:
            source_date = str(date.today())

        with db._get_connection() as conn:
            # Final duplicate guard: skip if title already exists
            existing = conn.execute(
                "SELECT id FROM latest_insights WHERE title = ?",
                (ep['episode_title'],)
            ).fetchone()
            if existing:
                print(f"  ⏭ Insight already exists: '{ep['episode_title'][:60]}'")
                continue

            conn.execute("""
                INSERT INTO latest_insights
                    (title, source_type, source_name, source_date, summary,
                     key_takeaway, tickers_mentioned, sentiment,
                     display_on_main, display_order, added_date, podcast_episode_id,
                     notable_quotes)
                VALUES (?, 'podcast', ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?)
            """, (
                ep['episode_title'],
                ep['podcast_name'],
                source_date,
                (ep['summary'] or '')[:8000],
                key_takeaway,
                tickers,
                sentiment,
                str(date.today()),
                ep['id'],
                ep.get('notable_quotes') or None,
            ))
            promoted += 1
            print(
                f"  ✓ Queued insight (awaiting Deep Dive before main page): "
                f"'{ep['episode_title'][:60]}' (sentiment={sentiment})"
            )

    print(f"✓ Promoted {promoted} new podcast insight row(s) (off main until Deep Dive + sync)")
    return promoted


def promote_newsletters_to_insights() -> int:
    """Promote unshown newsletters into latest_insights using AI analysis."""
    print("\n" + "="*60)
    print("STEP: Promote Newsletters to Insights")
    print("="*60)
    db = get_db()
    promoted = 0

    # Get newsletters not yet on site
    with db._get_connection() as conn:
        rows = conn.execute("""
            SELECT id, sender, subject, received_date, content_preview
            FROM newsletters
            WHERE added_to_site = 0 AND is_processed = 1
            ORDER BY received_date DESC
        """).fetchall()

    print(f"Found {len(rows)} newsletters not yet on site")
    if not rows:
        return 0

    # Get AI client
    try:
        from analyze_transcript import get_ai_client, analyze_transcript_with_ai
        client_info = get_ai_client()
    except Exception as e:
        print(f"  ✗ Could not get AI client: {e}")
        client_info = None

    # Load full content from inbox JSON files
    inbox_dir = PIPELINE_DIR / "inbox"

    for row in rows:
        nl_id, sender, subject, received_date, content_preview = row
        nl_id = nl_id if not hasattr(nl_id, 'keys') else dict(row)['id']
        row = dict(row)
        nl_id = row['id']
        sender = row['sender']
        subject = row['subject']
        received_date = row['received_date']

        # Decode subject first
        try:
            import email.header
            decoded = email.header.decode_header(subject)
            subject_clean = ''.join(
                part.decode(enc or 'utf-8') if isinstance(part, bytes) else part
                for part, enc in decoded
            )
        except Exception:
            subject_clean = subject

        # Clean sender → human-readable publication name
        # "The Rundown AI <news@daily.therundown.ai>" → "The Rundown AI"
        # "gandolf2026 <gandolf2026@proton.me>" → use subject as publication hint
        import re as _re
        sender_name = sender
        m = _re.match(r'^(.+?)\s*<[^>]+>$', sender.strip())
        if m:
            sender_name = m.group(1).strip().strip('"')
        # If sender_name looks like an email username/handle (no spaces, ends in digits),
        # fall back to subject line as publication name (strip Fw:/Re: prefixes first)
        if not sender_name or '@' in sender_name or _re.match(r'^[a-z0-9_]+\d+$', sender_name.lower()):
            subj_clean = _re.sub(r'^(Fw|Fwd|Re):\s*', '', subject_clean, flags=_re.IGNORECASE).strip()
            if ':' in subj_clean:
                sender_name = subj_clean.split(':')[0].strip()[:50]
            else:
                sender_name = subj_clean[:50] if subj_clean else 'Newsletter'

        # Find matching inbox JSON for full content
        full_content = row.get('content_preview', '')
        for jf in inbox_dir.glob("*.json"):
            try:
                d = json.load(open(jf))
                if d.get('subject', '') == subject or subject_clean in d.get('subject', ''):
                    full_content = d.get('content', d.get('content_preview', ''))
                    break
            except Exception:
                pass

        # Strip markdown links/images to get readable text
        import re
        text = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', full_content)
        text = re.sub(r'View image:.*', '', text)
        text = re.sub(r'Follow image link:.*', '', text)
        text = re.sub(r'Caption:.*', '', text)
        text = re.sub(r'\n{3,}', '\n\n', text).strip()

        if len(text) < 100:
            print(f"  ⏭ Skipping '{subject_clean[:50]}' — content too short")
            continue

        # Use AI to generate insight title + summary if client available
        insight_title = subject_clean.strip()
        summary = text[:500]
        key_takeaway = ''
        tickers_mentioned = row.get('extracted_tickers', '[]') or '[]'

        if client_info:
            try:
                prompt = f"""You are analyzing a newsletter for investment insights.

Newsletter: {subject_clean}
From: {sender}
Content:
{text[:3000]}

Return JSON with:
- "title": punchy 8-12 word insight title (no clickbait, investment-focused)
- "summary": 2-3 sentence summary of key investment implications
- "key_takeaway": ONE sentence, under 40 words, stating the newsletter's single most important specific claim. Include at least one checkable detail (a number, date, named company or ticker, or the mechanism). State what the author claims; never tell the reader what to do. Never use "Investors should", "Investors need to", "Consider", "Invest in", "Focus on", or "Monitor". Use only facts from the newsletter; never invent numbers. BAD: "Investors should watch rising yields." GOOD shape: "[Author] says [specific claim with a number, date, or named company], because [mechanism]."
- "tickers": list of relevant ticker symbols mentioned
- "sentiment": "bullish", "bearish", or "neutral" — Default to neutral. Use bullish or bearish ONLY when the summary itself says a market, company, or asset should move in a specific direction (e.g. "shares should rise", "price target above", "downgrade to sell"). A topic that sounds negative (censorship, acquisition, layoffs) is NOT a direction; mark it neutral.
"""
                from analyze_transcript import resolve_llm_model
                client_type, client = client_info
                if client_type in ('openai', 'moonshot'):
                    model_name = resolve_llm_model(client_type)
                    resp = client.chat.completions.create(
                        model=model_name,
                        messages=[{"role": "user", "content": prompt}],
                        response_format={"type": "json_object"},
                        max_tokens=400
                    )
                    result = json.loads(resp.choices[0].message.content)
                elif client_type == 'gemini':
                    import google.generativeai as genai
                    model = genai.GenerativeModel(resolve_llm_model('gemini'))
                    resp = model.generate_content(prompt)
                    result = json.loads(resp.text)
                else:
                    result = {}

                insight_title = result.get('title', insight_title)[:200]
                summary = result.get('summary', summary)[:2000]
                key_takeaway = strip_reader_advice(result.get('key_takeaway', '') or '')[:500]
                tickers_mentioned = json.dumps(result.get('tickers', []))
                sentiment = result.get('sentiment', 'neutral')
            except Exception as e:
                print(f"  ⚠ AI analysis failed for newsletter: {e}")
                sentiment = 'neutral'
        else:
            sentiment = 'neutral'

        # Parse received_date for source_date
        try:
            from email.utils import parsedate_to_datetime
            source_date = parsedate_to_datetime(received_date).strftime('%Y-%m-%d')
        except Exception:
            source_date = str(date.today())

        # Insert insight
        with db._get_connection() as conn:
            existing = conn.execute(
                "SELECT id FROM latest_insights WHERE title = ?", (insight_title,)
            ).fetchone()
            if existing:
                print(f"  ⏭ Already exists: '{insight_title[:60]}'")
                conn.execute("UPDATE newsletters SET added_to_site=1 WHERE id=?", (nl_id,))
                continue

            conn.execute("""
                INSERT INTO latest_insights
                    (title, source_type, source_name, source_date, summary,
                     key_takeaway, tickers_mentioned, sentiment,
                     display_on_main, display_order, added_date)
                VALUES (?, 'newsletter', ?, ?, ?, ?, ?, ?, 0, 0, ?)
            """, (
                insight_title,
                sender_name,
                source_date,
                summary,
                key_takeaway,
                tickers_mentioned,
                sentiment,
                str(date.today())
            ))
            conn.execute("UPDATE newsletters SET added_to_site=1 WHERE id=?", (nl_id,))
            promoted += 1
            print(f"  ✓ Promoted: '{insight_title[:60]}'")

    print(f"✓ Promoted {promoted} newsletter insight(s)")
    return promoted


def export_website():
    """Export data.js and supporting files for the website (uses export_data for single implementation)."""
    print("\n" + "="*60)
    print("STEP: Export Website Data")
    print("="*60)
    try:
        from export_data import export_website_data, generate_website_js
        export_website_data()
        generate_website_js()
    except Exception as e:
        print(f"✗ Export failed: {e}")
        return False

    # data.js query string is bumped for all site/*.html in export_data.generate_website_js()
    return True


def _is_friday_america_chicago() -> bool:
    """True if local date is Friday in America/Chicago (matches debate_weekly.friday_iso_cst)."""
    try:
        from zoneinfo import ZoneInfo

        tz = ZoneInfo("America/Chicago")
        return datetime.now(tz).weekday() == 4
    except Exception:
        return datetime.now().weekday() == 4


def maybe_run_weekly_debate_after_export() -> bool:
    """
    debate_weekly.py reads site/data/pundits.json (written by export).

    Debait is rare — NO standing weekly cycle. Default OFF (skip) even on Fridays CST.
    Opt in only with DEBATE_WEEKLY=1 (or true/yes). Do not text Jared about skips/failures.
    """
    flag = os.environ.get("DEBATE_WEEKLY", "").strip().lower()
    if flag not in ("1", "true", "yes"):
        print("\n⏭ Skipping Weekly Debate (DEBATE_WEEKLY not set; Debait is rare / no standing weekly).")
        return True
    if not _is_friday_america_chicago():
        print("\n⏭ Skipping Weekly Debate (DEBATE_WEEKLY set but today is not Friday CT).")
        return True
    return run_script("Weekly Debate", "debate_weekly.py", timeout=7200)


def _get_timestamp_chicago_or_utc() -> str:
    """Return timestamp string in America/Chicago if available, else UTC."""
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("America/Chicago")
        return datetime.now(tz).strftime("%Y-%m-%d-%H%M")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d-%H%M")


def _git_head_branch():
    """Current branch name, or None if rev-parse failed."""
    r = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True,
        text=True,
        cwd=WORKSPACE,
        timeout=30,
    )
    if r.returncode != 0:
        return None
    return (r.stdout or "").strip() or None


def _has_uncommitted_site_changes() -> bool:
    """Return True if site/ or root state files have uncommitted changes."""
    r = subprocess.run(
        ["git", "status", "--porcelain", "--", "site/", "status.json", "pipeline_state.json",
         "pundits.json", "podcast_guests.json", "trap_map_home.json"],
        capture_output=True,
        text=True,
        cwd=WORKSPACE,
        timeout=30,
    )
    return bool((r.stdout or "").strip())


GENERATED_PATHS = ["site/", "status.json", "pipeline_state.json", "pundits.json",
                   "podcast_guests.json", "trap_map_home.json"]

_EVENING_GIT_ALERT: list[str] = []


def _alert_evening_publish(reason: str) -> None:
    """Loud, greppable failure line + notification. main() exits non-zero if any fired."""
    line = f"ALERT evening publish: {reason}"
    print(line, flush=True)
    _EVENING_GIT_ALERT.append(reason)
    try:
        send_notification("ALERT evening publish", reason[:900], priority=1)
    except Exception:
        pass


def _git(*args, timeout=120):
    return subprocess.run(["git", *args], capture_output=True, text=True, cwd=WORKSPACE, timeout=timeout)


def _git_err(r, default):
    return ((r.stderr or "") + (r.stdout or "")).strip() or default


def _abort_in_progress_ops() -> None:
    """Abort any merge/rebase/cherry-pick left behind by a previous run."""
    gitdir = Path(_git("rev-parse", "--git-dir").stdout.strip() or ".git")
    if not gitdir.is_absolute():
        gitdir = WORKSPACE / gitdir
    if (gitdir / "rebase-merge").exists() or (gitdir / "rebase-apply").exists():
        print("  Aborting in-progress rebase")
        _git("rebase", "--abort")
    if (gitdir / "MERGE_HEAD").exists():
        print("  Aborting in-progress merge")
        _git("merge", "--abort")
    if (gitdir / "CHERRY_PICK_HEAD").exists():
        _git("cherry-pick", "--abort")


def _restore_generated_paths(rels: list[str], attempts: int = 3) -> None:
    """Restore generated files to HEAD. If a path is still dirty (e.g. a chart PNG left
    behind or rewritten), delete the file and check it out again, then re-check."""
    import time
    for attempt in range(attempts):
        _git("reset", "-q", "HEAD", "--", *rels)
        for rel in rels:
            in_head = _git("cat-file", "-e", f"HEAD:{rel}").returncode == 0
            if in_head:
                if _git("checkout", "HEAD", "--", rel).returncode != 0 or attempt:
                    try:
                        (WORKSPACE / rel).unlink()
                    except FileNotFoundError:
                        pass
                    _git("checkout", "HEAD", "--", rel)
            elif (WORKSPACE / rel).is_file():
                (WORKSPACE / rel).unlink()  # untracked generated output (backed up above)
        left = (_git("status", "--porcelain", "--untracked-files=all", "--", *rels).stdout or "").strip()
        if not left:
            return
        time.sleep(1)


def _backup_and_discard_generated() -> str | None:
    """Copy dirty/untracked/conflicted generated outputs to /tmp, then restore them to HEAD.
    Only GENERATED_PATHS are touched; anything else in the checkout is left alone."""
    r = _git("status", "--porcelain", "--untracked-files=all", "--", *GENERATED_PATHS)
    lines = [l for l in (r.stdout or "").splitlines() if l.strip()]
    if not lines:
        return None
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = Path(f"/tmp/evening-publish-backup-{ts}")
    dest.mkdir(parents=True, exist_ok=True)
    import shutil
    for l in lines:
        rel = l[3:].split(" -> ")[-1].strip().strip('"')
        src = WORKSPACE / rel
        if src.is_file():
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / rel)
    (dest / "git-status.txt").write_text("\n".join(lines) + "\n")
    (dest / "diff.patch").write_text(_git("diff", "HEAD", "--", *GENERATED_PATHS).stdout or "")
    rels = [l[3:].split(" -> ")[-1].strip().strip('"') for l in lines]
    _restore_generated_paths(rels)
    left = (_git("status", "--porcelain", "--untracked-files=all", "--", *GENERATED_PATHS).stdout or "").strip()
    if left:
        raise RuntimeError(f"generated outputs still dirty after restore: {left[:300]}")
    print(f"  Backed up {len(lines)} generated path(s) to {dest} and restored them to HEAD")
    return str(dest)


def _ensure_main_before_export() -> bool:
    """
    Start every run from a clean, fast-forwarded main (no stash/autostash):
      1. Abort any in-progress merge/rebase left by a prior run
      2. Back up generated outputs (site/ + root state JSON) to /tmp, restore them to HEAD
      3. git fetch origin; checkout main; merge --ff-only origin/main
    Any failure prints 'ALERT evening publish' and returns False.
    """
    print("Pipeline: preparing clean main before export...")
    try:
        _abort_in_progress_ops()
        _backup_and_discard_generated()
        unmerged = (_git("diff", "--name-only", "--diff-filter=U").stdout or "").strip()
        if unmerged:
            _alert_evening_publish(f"unresolved conflicts outside generated outputs: {unmerged[:400]}")
            return False
        r = _git("fetch", "origin")
        if r.returncode != 0:
            _alert_evening_publish(f"git fetch failed: {_git_err(r, 'fetch failed')[:400]}")
            return False
        if _git_head_branch() != "main":
            r = _git("checkout", "main", timeout=60)
            if r.returncode != 0:
                _alert_evening_publish(f"git checkout main failed: {_git_err(r, 'checkout failed')[:400]}")
                return False
            _backup_and_discard_generated()  # generated files carried over from the side branch
        r = _git("merge", "--ff-only", "origin/main", timeout=120)
        if r.returncode != 0:
            _alert_evening_publish(f"local main cannot fast-forward to origin/main: {_git_err(r, 'non-ff')[:400]}")
            return False
    except (subprocess.TimeoutExpired, RuntimeError, OSError) as e:
        _alert_evening_publish(f"git failed while preparing main: {e}")
        return False
    print("  ✓ On clean main at origin/main")
    return True


def _ensure_checked_out_main() -> bool:
    """Publisher must run on main; never pull/rebase/commit on a side branch."""
    branch = _git_head_branch()
    if branch is None:
        msg = "git rev-parse --abbrev-ref HEAD failed"
        print(f"✗ {msg}")
        send_notification("Pipeline: Git checkout main failed", msg[:900], priority=1)
        return False
    if branch == "main":
        return True
    print(f"Git: checkout main (was on {branch})...")
    r = subprocess.run(
        ["git", "checkout", "main"],
        capture_output=True,
        text=True,
        cwd=WORKSPACE,
        timeout=60,
    )
    if r.returncode != 0:
        msg = (r.stderr or r.stdout or "git checkout main failed").strip()
        print(f"✗ {msg}")
        send_notification("Pipeline: Git checkout main failed", msg[:900], priority=1)
        return False
    return True


def _abort_push_if_not_on_main() -> bool:
    """If HEAD is not main, notify once and tell caller to return False (no git push)."""
    head = _git_head_branch()
    if head == "main":
        return False
    msg = f"Refusing git push origin main: HEAD is on '{head or '?'}', not main."
    print(f"✗ {msg}")
    send_notification(
        "Pipeline: Git push blocked — not on main",
        msg[:900],
        priority=1,
    )
    return True


def _publish_via_pr(commit_msg: str, pathspecs: list) -> tuple[bool, str]:
    """
    Create a branch + PR to land site changes when direct push to main is blocked (GH013).
    
    Returns (success, pr_url_or_error). On success, pr_url is the URL of the merged or open PR.
    """
    ts = _get_timestamp_chicago_or_utc()
    branch_name = f"publish/dashboard-export-{ts}"
    
    print(f"\n  Publishing via PR: branch {branch_name}")
    
    try:
        # Create and switch to publish branch from current HEAD (which has the commit)
        result = subprocess.run(
            ["git", "checkout", "-b", branch_name],
            capture_output=True, text=True, cwd=WORKSPACE, timeout=30
        )
        if result.returncode != 0:
            return False, f"git checkout -b failed: {result.stderr or result.stdout}"
        
        # Push branch to origin
        push_result = subprocess.run(
            ["git", "push", "-u", "origin", branch_name],
            capture_output=True, text=True, cwd=WORKSPACE, timeout=60
        )
        if push_result.returncode != 0:
            return False, f"git push branch failed: {push_result.stderr or push_result.stdout}"
        
        print(f"  ✓ Pushed branch {branch_name}")
        
        # Create PR using gh CLI
        pr_title = "Publish site: automated dashboard export"
        pr_body = f"""Automated site export via pipeline.

**Commit:** {commit_msg}

This PR was created automatically because direct push to `main` is blocked by branch protection (GH013).
The pipeline exports site data and creates this PR to land the changes.
"""
        pr_create_result = subprocess.run(
            ["gh", "pr", "create", "--base", "main", "--head", branch_name,
             "--title", pr_title, "--body", pr_body],
            capture_output=True, text=True, cwd=WORKSPACE, timeout=60
        )
        
        if pr_create_result.returncode != 0:
            err = pr_create_result.stderr or pr_create_result.stdout
            return False, f"gh pr create failed: {err}"
        
        pr_url = (pr_create_result.stdout or "").strip()
        print(f"  ✓ Created PR: {pr_url}")
        
        # Try to merge the PR
        merge_result = subprocess.run(
            ["gh", "pr", "merge", branch_name, "--merge", "--delete-branch"],
            capture_output=True, text=True, cwd=WORKSPACE, timeout=120
        )
        
        if merge_result.returncode == 0:
            print(f"  ✓ PR merged and branch deleted")
            # Switch back to main and pull
            subprocess.run(["git", "checkout", "main"], cwd=WORKSPACE, capture_output=True)
            subprocess.run(["git", "pull", "origin", "main"], cwd=WORKSPACE, capture_output=True)
            return True, pr_url
        else:
            merge_err = (merge_result.stderr or merge_result.stdout or "").strip()
            print(f"  ⚠ Auto-merge not possible: {merge_err}")
            print(f"  → PR remains open: {pr_url}")
            # Switch back to main (don't stay on publish branch)
            subprocess.run(["git", "checkout", "main"], cwd=WORKSPACE, capture_output=True)
            return False, pr_url
            
    except subprocess.TimeoutExpired:
        return False, "PR creation timed out"
    except Exception as e:
        return False, str(e)


def git_push(commit_msg: str, pathspecs=None) -> bool:
    """Commit and push changes to GitHub. On failure, log stderr and send notification.
    If GITHUB_PUSH_TOKEN is set in workspace .env, uses it for push (so cron can push without keychain).

    If pathspecs is set (e.g. [\"site\"]), only those paths are staged — use for publish_site.py so
    unrelated workspace changes are not swept into the same commit.
    
    When direct push to main is rejected (GH013 due to branch protection), falls back to
    creating a publish/* branch and PR. If the PR can be auto-merged, returns True.
    If merge fails (e.g. requires review), returns False but prints the PR URL.
    """
    print("\n" + "="*60)
    print("STEP: Push to GitHub")
    print("="*60)
    _load_dotenv(WORKSPACE / ".env")
    token = os.environ.get("GITHUB_PUSH_TOKEN", "").strip()
    original_url = None
    if token:
        try:
            r = subprocess.run(
                ["git", "config", "--get", "remote.origin.url"],
                capture_output=True, text=True, cwd=WORKSPACE, timeout=5
            )
            if r.returncode == 0 and r.stdout:
                url = r.stdout.strip()
                # Build https://USER:PAT@github.com/owner/repo.git
                if url.startswith("https://github.com/"):
                    path = url.replace("https://github.com", "", 1)
                    user = os.environ.get("GITHUB_USERNAME", "").strip() or path.strip("/").split("/")[0]
                    auth_url = f"https://{user}:{token}@github.com{path}"
                    subprocess.run(
                        ["git", "config", "remote.origin.url", auth_url],
                        check=True, cwd=WORKSPACE, capture_output=True
                    )
                    original_url = url
        except Exception:
            pass
    try:
        if not _ensure_checked_out_main():
            return False

        # Integrate remote main before commit/push so we avoid non-fast-forward rejections
        # when GitHub (or another machine) advanced main after our last fetch.
        skip_pull = os.environ.get("SKIP_GIT_PULL_BEFORE_PUSH", "").strip().lower() in (
            "1",
            "true",
            "yes",
        )
        if not skip_pull:
            print("Git: fetch + merge --ff-only origin/main (before commit/push; no autostash)...")
            r_fetch = _git("fetch", "origin")
            if r_fetch.returncode != 0:
                _alert_evening_publish(f"git fetch failed before push: {_git_err(r_fetch, 'fetch failed')[:400]}")
                return False
            r_pull = _git("merge", "--ff-only", "origin/main", timeout=180)
            if r_pull.returncode != 0:
                _alert_evening_publish(
                    "cannot fast-forward main to origin/main before push (overlapping local changes or divergence): "
                    + _git_err(r_pull, "merge --ff-only failed")[:400])
                return False
            # Belt and braces: never stage/push conflict markers.
            # Fail closed before we stage/push — same gate as publish_site.
            try:
                from market_data_io import scan_site_for_conflict_or_bad_json
                ok_scan, scan_msg = scan_site_for_conflict_or_bad_json(WORKSPACE / "site")
            except Exception as e:
                ok_scan, scan_msg = False, f"site conflict/JSON scan failed: {e}"
            if not ok_scan:
                print(f"✗ Post-pull site scan failed: {scan_msg}")
                send_notification(
                    "Pipeline: blocked push — conflict markers or bad JSON in site/",
                    scan_msg[:900],
                    priority=1,
                )
                return False

        # Evening publish guard (blocks, never just warns): refuse to commit a site/
        # export that drops Trap Map card ids / the open-linked-card script, undoes
        # an override fix, has 'bet' wording, or lacks generatedAt / priceSnapshot.
        if not pathspecs or any(str(p).rstrip("/") == "site" for p in pathspecs):
            try:
                from publish_guard import run_publish_guard
                ok_guard, guard_reasons = run_publish_guard(WORKSPACE / "site", PIPELINE_DIR, WORKSPACE)
            except Exception as e:
                ok_guard, guard_reasons = False, [f"publish guard crashed: {e}"]
                print(f"ALERT publish guard: {guard_reasons[0]}")
            if not ok_guard:
                print("✗ Publish guard blocked commit/push of site/")
                send_notification(
                    "ALERT publish guard: site publish blocked",
                    "\n".join(guard_reasons)[:900],
                    priority=1,
                )
                return False

        # Dec 16 2026 plumbing: skip empty Mac export PRs. If site/ differs from HEAD only by
        # volatile churn (timestamps, cache busters, renumbered podcast guest ids), restore
        # site/ to HEAD and do not commit, push or open a publish PR.
        if pathspecs and all(str(p).rstrip("/") == "site" for p in pathspecs):
            try:
                from export_semantic_diff import semantic_changes, discard_site_churn
                _sem_changed, _sem_paths = semantic_changes(WORKSPACE, ("site",))
            except Exception as e:
                _sem_changed, _sem_paths = True, [f"semantic diff unavailable: {e}"]
            if not _sem_changed:
                _dirty = subprocess.run(["git", "status", "--porcelain", "--", "site"],
                                        capture_output=True, text=True, cwd=WORKSPACE).stdout.strip()
                if _dirty:
                    discard_site_churn(WORKSPACE, ("site",))
                    print("Nothing changed: site/ export only touched timestamps/cache busters; "
                          "reverted that churn and skipped commit/PR.")
                    return True
                # Clean tree: fall through so any earlier unpushed local commit still gets pushed.
            elif _sem_paths and not str(_sem_paths[0]).startswith("semantic diff"):
                print(f"  Semantic site changes in: {', '.join(_sem_paths[:12])}"
                      + (" ..." if len(_sem_paths) > 12 else ""))

        status_cmd = ["git", "status", "--porcelain"]
        if pathspecs:
            status_cmd.extend(["--"] + list(pathspecs))
        result = subprocess.run(status_cmd, capture_output=True, text=True, cwd=WORKSPACE)
        if result.stdout.strip():
            if pathspecs:
                subprocess.run(
                    ["git", "add", "--"] + list(pathspecs),
                    check=True,
                    cwd=WORKSPACE,
                    capture_output=True,
                )
            else:
                subprocess.run(["git", "add", "-A"], check=True, cwd=WORKSPACE, capture_output=True)
            subprocess.run(["git", "commit", "-m", commit_msg], check=True,
                           cwd=WORKSPACE, capture_output=True)

        def _do_push() -> subprocess.CompletedProcess:
            return subprocess.run(
                ["git", "push", "origin", "main"],
                capture_output=True,
                text=True,
                cwd=WORKSPACE,
                timeout=60,
            )

        if _abort_push_if_not_on_main():
            return False

        push_result = _do_push()
        if push_result.returncode != 0:
            err = (push_result.stderr or push_result.stdout or str(push_result)).strip()
            # Remote often advances between pull and push (another clone, GitHub UI, CI).
            # One extra fetch + rebase + push usually clears "fetch first" without manual steps.
            transient = (
                "fetch first" in err.lower()
                or "non-fast-forward" in err.lower()
                or "rejected" in err.lower()
            )
            if transient and not skip_pull:
                print("Git: push rejected (remote moved); retrying after fetch + rebase (no autostash)...")
                r2 = _git("fetch", "origin")
                if r2.returncode == 0:
                    r3 = _git("rebase", "origin/main", timeout=180)
                    if r3.returncode != 0:
                        _git("rebase", "--abort")
                        _alert_evening_publish("rebase onto origin/main failed after push rejection (aborted, checkout left on main): "
                                               + _git_err(r3, "rebase failed")[:400])
                        return False
                    if r3.returncode == 0:
                        try:
                            from market_data_io import scan_site_for_conflict_or_bad_json
                            ok_scan, scan_msg = scan_site_for_conflict_or_bad_json(WORKSPACE / "site")
                        except Exception as e:
                            ok_scan, scan_msg = False, f"site conflict/JSON scan failed: {e}"
                        if not ok_scan:
                            print(f"✗ Post-retry-pull site scan failed: {scan_msg}")
                            send_notification(
                                "Pipeline: blocked push after retry — conflict markers or bad JSON in site/",
                                scan_msg[:900],
                                priority=1,
                            )
                            return False
                        if _abort_push_if_not_on_main():
                            return False
                        push_result = _do_push()
            if push_result.returncode != 0:
                err = (push_result.stderr or push_result.stdout or str(push_result)).strip()
                
                # Check for GH013 (branch protection) or similar rejection
                is_protected = (
                    "gh013" in err.lower()
                    or "protected branch" in err.lower()
                    or "required status check" in err.lower()
                    or "pull request" in err.lower() and "require" in err.lower()
                )
                
                if is_protected and pathspecs:
                    print(f"  ⚠ Direct push blocked by branch protection: {err[:200]}")
                    print("  → Attempting publish via PR...")
                    pr_ok, pr_url_or_err = _publish_via_pr(commit_msg, pathspecs)
                    if pr_ok:
                        print(f"  ✓ Site published via PR: {pr_url_or_err}")
                        return True
                    elif pr_url_or_err.startswith("http"):
                        # PR created but merge failed — PR URL available
                        print(f"\n{'='*60}")
                        print(f"PR OPEN — MANUAL MERGE REQUIRED")
                        print(f"URL: {pr_url_or_err}")
                        print(f"{'='*60}\n")
                        send_notification(
                            "Pipeline: Site PR needs merge",
                            f"Auto-merge blocked. PR open at:\n{pr_url_or_err}\n\n"
                            "Merge manually to publish site.",
                            priority=1,
                        )
                        return False
                    else:
                        print(f"✗ PR publish failed: {pr_url_or_err}")
                        send_notification(
                            "Pipeline: Site publish via PR failed",
                            f"Direct push blocked and PR creation failed.\n\n{pr_url_or_err[:500]}",
                            priority=1,
                        )
                        return False
                
                print(f"✗ Git push failed: {err}")
                send_notification(
                    "Pipeline: Git push failed",
                    "Site not updated on GitHub. From the repo root run:\n"
                    "  git fetch origin && git rebase origin/main\n"
                    "then resolve any conflicts and: git push origin main\n\n"
                    f"{err[:500]}",
                    priority=1,
                )
                return False
        if result.stdout.strip():
            print(f"✓ Pushed to GitHub: {commit_msg}")
        else:
            print("✓ Already up to date (no new commits to push)")
        return True
    except subprocess.CalledProcessError as e:
        print(f"✗ Git commit/add failed: {e}")
        send_notification("Pipeline: Git commit failed", str(e), priority=1)
        return False
    except subprocess.TimeoutExpired:
        print("✗ Git push timed out (60s)")
        send_notification("Pipeline: Git push timed out", "Run 'git push origin main' from the workspace.", priority=1)
        return False
    finally:
        if original_url:
            try:
                subprocess.run(
                    ["git", "config", "remote.origin.url", original_url],
                    check=True, cwd=WORKSPACE, capture_output=True
                )
            except Exception:
                pass


def build_summary(results: dict) -> str:
    """Build a human-readable summary of what was processed."""
    lines = ["📊 Pipeline Complete\n"]

    new_podcasts = results.get('transcripts_analyzed', 0)
    new_newsletters = results.get('newsletters_imported', 0)
    scores = results.get('scores', 0)

    if new_podcasts:
        lines.append(f"🎙️ {new_podcasts} new podcast(s) analyzed")
    if new_newsletters:
        lines.append(f"📧 {new_newsletters} newsletter(s) imported")
    if scores:
        lines.append(f"📈 {scores} tickers scored")
    terms_promoted = int(results.get("terms_promoted", 0) or 0)
    terms_review = int(results.get("terms_review", 0) or 0)
    terms_pending_after = results.get("terms_pending_after")
    if terms_promoted or terms_review or terms_pending_after is not None:
        extra = []
        if terms_promoted:
            extra.append(f"{terms_promoted} promoted")
        if terms_review:
            extra.append(f"{terms_review} flagged for review")
        if terms_pending_after is not None:
            extra.append(f"{int(terms_pending_after)} pending")
        lines.append("🪟 Overton candidates: " + ", ".join(extra))

    # Get top tickers
    try:
        db = get_db()
        top = db.get_top_tickers(date_filter=date.today(), limit=5)
        if top:
            lines.append("\nTop tickers today:")
            for t in top[:5]:
                lines.append(f"  {t['ticker']}: score {t['total_score']:.0f}")
    except Exception:
        pass

    if results.get("deep_dives_ok") is False:
        lines.append("\n⚠ Site export skipped (Deep Dive step could not run — check AI keys).")
    else:
        lines.append("\n🌐 Website export ran (see git push result for publish).")
    return "\n".join(lines)


def _main():
    if not acquire_lock():
        return

    analyze_only = "--analyze-only" in sys.argv
    ENABLE_AI_ENTITY_PIPELINE = False  # flip to True when ready

    print("="*60)
    print("AUTO PIPELINE")
    print(f"Mode: {'analyze-only' if analyze_only else 'full'}")
    print(f"Started: {datetime.now()}")
    print("="*60)

    results = {}
    errors = []

    # Ensure checkout is on main BEFORE any pipeline steps run.
    # Aborts leftover merge/rebase, backs up generated outputs to /tmp, then
    # fetch + checkout main + ff-only to origin/main. No stash/autostash.
    if not _ensure_main_before_export():
        errors.append("checkout_main")
        # _ensure_main_before_export already sent notification; skip the run cleanly
        print("\n" + "="*60)
        print("PIPELINE ABORTED — checkout not on main")
        print("="*60)
        release_lock()
        return

    try:
        if not analyze_only:
            # Full pipeline: fetch new episodes first
            if not run_script("Podcast Curation", "curate.py", timeout=120):
                errors.append("curation")

            if not run_script("Fetch & Transcribe", "fetch_latest.py", timeout=7200, extra_args=["--queue-only"]):
                errors.append("fetch")

            if not run_script("Newsletter Ingestion", "ingest.py", timeout=120):
                errors.append("ingest")

        # Always: analyze + export
        results['transcripts_analyzed'] = analyze_transcripts()

        # Optional: semantic layer AI pipeline (entities/appearances/ideas)
        if ENABLE_AI_ENTITY_PIPELINE:
            db = get_db()
            with db._get_connection() as conn:
                ep_rows = conn.execute(
                    """
                    SELECT id, transcript_path
                    FROM podcast_episodes
                    WHERE is_processed = 1
                    """
                ).fetchall()
            for row in ep_rows:
                ep_id = row["id"]
                tpath = row["transcript_path"]
                if not tpath or not (PIPELINE_DIR / Path(tpath).name).exists():
                    # Prefer absolute paths; if transcript_path is relative, best-effort resolution
                    continue
                run_script(
                    f"AI Analyze Transcript {ep_id}",
                    "ai_analyze_transcript.py",
                    timeout=600,
                    extra_args=["--episode-id", str(ep_id), "--transcript-path", tpath],
                )
        results['newsletters_imported'] = import_newsletters()
        results['insights_promoted'] = promote_episodes_to_insights()
        results['insights_promoted'] += promote_newsletters_to_insights()
        results['scores'] = aggregate_scores()

        # Opportunistic semantic-layer enrichment for pundits (net worth, bios).
        # Script is idempotent and conservative; safe to run before exporting site JSON.
        try:
            from enrich_pundits import enrich_pundits
            results['pundits_enriched'] = enrich_pundits(max_pundits=20)
        except Exception as e:
            print(f"  ⚠ Pundit enrichment skipped: {e}")
            results['pundits_enriched'] = 0

        # Deep Dives must succeed before we expose insights on the main page or publish site data.
        dd_ok = run_script("Generate Deep Dives", "generate_deepdives.py", timeout=900)
        results["deep_dives_ok"] = bool(dd_ok)
        if dd_ok:
            results["main_insights_synced"] = sync_main_insights_with_deepdives()
        else:
            errors.append("deep_dives")
            results["main_insights_synced"] = 0
            send_notification(
                "Pipeline: Deep Dives failed",
                "generate_deepdives.py could not run (no AI client). Export and git push were skipped.",
                priority=1,
            )

        run_script("Fetch Prices", "fetch_prices.py", timeout=120)
        # Nov 5 retirement: portfolio.json is a frozen historical basket record.
        # Do not reprice it or turn the public research essay into a live portfolio.
        print("Portfolio basket record is frozen; skipping price refresh")
        # Market-data cards (Compute Forward, Liquidity Ticker) are
        # refreshed by the GitHub Actions workflow .github/workflows/market-data.yml
        # (public sources, no secrets). The Mac skips them by default so the two
        # writers never fight over site/data/market_data.json or liquidity_ticker.json.
        # Set MARKET_DATA_FETCH_LOCAL=1 to run them locally (e.g. Actions outage).
        if os.environ.get("MARKET_DATA_FETCH_LOCAL", "").strip().lower() in ("1", "true", "yes"):
            run_script("Fetch GPU Index", "fetch_gpu_index.py", timeout=60)
            run_script("Fetch Compute Forward Curve", "fetch_compute_curve.py", timeout=60)
            run_script("Fetch Liquidity Ticker", "fetch_liquidity_ticker.py", timeout=90)
        else:
            print("\n⏭ Skipping GPU/Liquidity Ticker fetch (owned by GitHub Actions market-data.yml; "
                  "set MARKET_DATA_FETCH_LOCAL=1 to run locally).")
            # Never publish a stale local copy over the Action's data.
            subprocess.run(
                [
                    "git",
                    "checkout",
                    "--",
                    "site/data/market_data.json",
                    "site/data/liquidity_ticker.json",
                    "site/data/_raw/liquidity_ticker_history.csv",
                ],
                cwd=PIPELINE_DIR.parent,
                capture_output=True,
            )
        # Generate 2-week charts and price data for the website
        if not run_script("Generate Charts", "generate_charts.py", timeout=600):
            errors.append("charts")
            send_notification(
                "Pipeline: Charts failed",
                "generate_charts.py failed. Existing chart images may be stale. Check pipeline logs.",
                priority=1,
            )
        # SMS YES/NO control plane is fail-closed (TERM_PROMOTION_SMS_REPLIES).
        if os.environ.get("TERM_PROMOTION_SMS_REPLIES", "").strip().lower() in ("1", "true", "yes"):
            run_script("Process Term Promotion Replies", "process_term_promotion_replies.py", timeout=120)
        else:
            print("\n⏭ Skipping Process Term Promotion Replies (TERM_PROMOTION_SMS_REPLIES not set).")
        run_script("Auto-Curate Terms", "auto_curate_terms.py", timeout=60)
        term_summary = load_term_curation_summary()
        results["terms_promoted"] = int(term_summary.get("promoted", 0) or 0)
        results["terms_review"] = int(term_summary.get("review", 0) or 0)
        if "pending_after" in term_summary:
            results["terms_pending_after"] = int(term_summary.get("pending_after", 0) or 0)
        if "pending_before" in term_summary:
            results["terms_pending_before"] = int(term_summary.get("pending_before", 0) or 0)
        run_script("Extract Podcast Guests", "extract_guests.py", timeout=180)

        export_ok = False
        if dd_ok:
            export_ok = export_website()
            if not export_ok:
                errors.append("export")
            elif not maybe_run_weekly_debate_after_export():
                # Debait is rare; never iMessage Jared about weekly debate misses.
                errors.append("weekly_debate")
                print("  ⚠ Weekly Debate failed (no iMessage; Debait parked unless DEBATE_WEEKLY=1).")
        else:
            print("  ⏭ Skipping export and git push (no AI client for Deep Dives).")

        # Build commit message
        ts = datetime.now().strftime("%Y-%m-%d %H:%M")
        commit_msg = f"Pipeline update {ts}: {results['transcripts_analyzed']} podcasts, {results['insights_promoted']} insights, {results['newsletters_imported']} newsletters"
        pushed_ok = git_push(commit_msg, pathspecs=["site"]) if export_ok else False
        if export_ok and not pushed_ok and not _EVENING_GIT_ALERT:
            _alert_evening_publish("git push of site/ failed (see Git lines above)")
        if not export_ok and dd_ok:
            print("  ⚠ Skipping git push (export failed).")

        # Drop episode downloads once commits are published (transcripts retained)
        if pushed_ok:
            try:
                from fetch_latest import cleanup_audio_for_site_published_episodes

                cleanup_audio_for_site_published_episodes()
            except Exception as e:
                print(f"  ⚠ Post-publish audio cleanup skipped: {e}")

        # Send summary notification (success messages gated by opt-in env var)
        summary = build_summary(results)
        has_updates = (
            results.get('transcripts_analyzed', 0) > 0
            or results.get('newsletters_imported', 0) > 0
            or results.get("terms_promoted", 0) > 0
            or results.get("terms_review", 0) > 0
        )
        notify_on_success = os.environ.get("PIPELINE_NOTIFY_ON_SUCCESS", "").lower() in ("1", "true", "yes")
        if has_updates:
            if notify_on_success:
                send_notification("Pipeline Update", summary)
            else:
                print("Success iMessage disabled (PIPELINE_NOTIFY_ON_SUCCESS not set); failures still notify.")
        else:
            print("Nothing new — skipping notification")

        print("\n" + "="*60)
        print("PIPELINE COMPLETE")
        finished_at = datetime.now()
        print(f"Finished: {finished_at}")
        print("="*60)
        print(summary)

        # Write local run report for debugging/ops.
        try:
            db = get_db()
            stats = db.get_stats() if hasattr(db, "get_stats") else {}
        except Exception as e:
            print(f"  ⚠ Could not load DB stats for report: {e}")
            stats = {}

        try:
            report = {
                "last_run_iso": finished_at.isoformat(),
                "step_results": {k: (v if isinstance(v, (bool, int)) else bool(v)) for k, v in results.items()},
                "counts": stats,
                "errors": errors[:],
            }
            state_dir = STATE_DIR
            state_dir.mkdir(parents=True, exist_ok=True)
            with open(state_dir / "last_run_report.json", "w") as f:
                json.dump(report, f, indent=2, default=str)
        except Exception as e:
            print(f"  ⚠ Could not write local run report: {e}")

        # Mark successful run for catch-up logic (so "run on wake" knows we ran today)
        try:
            (STATE_DIR / "last_evening_run.txt").write_text(datetime.now().strftime("%Y-%m-%d %H:%M"))
        except Exception as e:
            print(f"  (Could not write last_evening_run.txt: {e})")

        if errors:
            print(f"\n⚠ Non-fatal errors in: {', '.join(errors)}")
    finally:
        release_lock()


def main():
    _main()
    if _EVENING_GIT_ALERT:
        print(f"ALERT evening publish: exiting 1 ({len(_EVENING_GIT_ALERT)} git failure(s))", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
