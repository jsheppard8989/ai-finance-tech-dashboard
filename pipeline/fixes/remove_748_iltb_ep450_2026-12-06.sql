-- 2026-12-06 Jared: "Just ditch that old episode and let's move on."
-- Remove Invest Like the Best EP.450 (David George, aired 2025-12-02, card 748)
-- from the public site. Keep the episode row for rss_guid dedupe so a re-fetch
-- does not re-ingest it. Do not touch episode 751 / insight 760 (Michael Dell EP.503).
--
-- Ran on the live dashboard.db 2026-12-06 after backup
--   /Users/jaredsheppard/dashboard-db-backups/dashboard.db.backup-20261206-131731-pre-remove-748
-- Then: export_data.py / publish_site.py. Also see pipeline/episode_excludes.json
-- so archive.html does not keep the archived insight.

BEGIN;

UPDATE latest_insights
   SET display_on_main = 0,
       archived_date = '2026-12-06',
       archived_reason = 'Removed from public site 2026-12-06: Jared decided to ditch Invest Like the Best EP.450 (David George, aired 2025-12-02).',
       source_date = '2025-12-02'
 WHERE id = 756
   AND podcast_episode_id = 748;

UPDATE podcast_episodes
   SET added_to_site = 0,
       episode_date = '2025-12-02',
       published_date = '2025-12-02'
 WHERE id = 748
   AND episode_title LIKE '%EP.450%';

UPDATE podcast_guests
   SET last_episode_id = 551,
       last_episode_title = 'David George & Jack Altman on AI, Autonomy, and the Next $25 Trillion',
       last_podcast_name = 'The a16z Show',
       last_episode_date = '2026-10-04',
       updated_at = CURRENT_TIMESTAMP
 WHERE id = 131523
   AND name = 'David George'
   AND last_episode_id = 748;

DELETE FROM appearances
 WHERE id = 1387
   AND entity_id = 90
   AND source_type = 'podcast'
   AND source_id = 748
   AND role = 'guest_primary';

UPDATE overton_terms
   SET last_mentioned_date = first_detected_date,
       last_mentioned_episode_id = first_detected_episode_id
 WHERE id = 371
   AND last_mentioned_episode_id = 748;

COMMIT;
