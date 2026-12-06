-- G(ai)ndolf 2026-12-06: Invest Like the Best EP.450 (podcast_episodes.id 748,
-- David George) is on the site as 2026-12-02. The official air date is
-- 2025-12-02.
--
-- Source (publisher page, fetched 2026-12-06):
--   https://colossus.com/episode/inside-a16z-growth/
--   also https://joincolossus.com/episode/inside-a16z-growth/
--   Visible date: 12.02.2025
--   JSON-LD datePublished: 2025-12-02T10:48:57+00:00
--
-- Official Megaphone RSS (https://feeds.megaphone.fm/CLS2859450455) currently
-- omits EP.450 (gap between EP.449 on 2025-11-25 and EP.451 on 2025-12-09),
-- so a re-fetch will not correct this row. The 10 other Invest Like the Best
-- episodes on the site match the RSS dates; no other year bug on this feed.
--
-- There is no episode-date field in pipeline/summary_overrides.json. Patching
-- site/data/data.js or podcast_summaries.json will be overwritten by the
-- nightly export. Canonical fix is podcast_episodes.episode_date (and
-- published_date), then latest_insights.source_date, then export
-- (docs/DATE_CONSISTENCY.md).
--
-- Likely cause: the episode was ingested without an RSS sidecar date, and
-- pipeline/analyze_transcript.py clamps an AI-inferred date before the
-- 2026-02-01 cutoff to date.today() when no sidecar is present. If that ran
-- around 2026-12-02, the stored date would be 2026-12-02.
--
-- Policy note: the pipeline cutoff is 2026-02-01, and the site currently has
-- no pre-cutoff cards (earliest published summary is 2026-04-29). Correcting
-- this date will make 748 the only 2025 card. This SQL only fixes the date;
-- it does not archive or remove the episode. Flag that question separately
-- if you want it taken off the site.
--
-- After running (backup dashboard.db first):
--   python3 pipeline/sync_insight_dates.py
--   python3 pipeline/export_data.py
-- Then ship the export as usual.
--
-- Side effects on the next export (dates are joined from episode_date):
--   insight 756 source_date / episode_release_date
--   pundit 90 and guest "David George" last_episode_date and last_proof_cite
--     (this card is currently their "last" episode)
--   Overton terms 264 "Autonomy" and 371 "Quality time" last_mentioned_*
--     (last_mentioned_episode_id is 748). After the fix those "last mentioned"
--     dates will read 2025-12-02, which can be earlier than first_detected.
--     Recompute last_mentioned from later real mentions if the live DB has
--     them; this file does not guess at a replacement episode id.

BEGIN;

UPDATE podcast_episodes
   SET episode_date = '2025-12-02',
       published_date = '2025-12-02'
 WHERE id = 748
   AND episode_title LIKE '%EP.450%'
   AND date(episode_date) = date('2026-12-02');

UPDATE latest_insights
   SET source_date = '2025-12-02'
 WHERE podcast_episode_id = 748
   AND date(source_date) = date('2026-12-02');

UPDATE podcast_guests
   SET last_episode_date = '2025-12-02',
       updated_at = CURRENT_TIMESTAMP
 WHERE date(last_episode_date) = date('2026-12-02')
   AND (
        last_episode_id = 748
        OR last_episode_title LIKE '%Invest Like the Best, EP.450%'
       );

-- Stored Overton last_mentioned_date, for consistency with the episode join
-- used at export. Does not change last_mentioned_episode_id.
UPDATE overton_terms
   SET last_mentioned_date = '2025-12-02'
 WHERE last_mentioned_episode_id = 748
   AND date(last_mentioned_date) = date('2026-12-02');

COMMIT;
