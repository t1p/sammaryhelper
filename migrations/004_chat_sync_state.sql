-- Состояние полноты относится только к tg_map; public.* не меняется.
BEGIN;
CREATE TABLE IF NOT EXISTS tg_map.chat_sync_state (
    account_key text NOT NULL REFERENCES tg_map.account(account_key),
    chat_id bigint NOT NULL,
    last_message_id bigint,
    oldest_message_id bigint,
    resume_from_message_id bigint,
    backfill_started boolean NOT NULL DEFAULT false,
    sync_head_id bigint,
    pending_head_id bigint,
    incremental_boundary_id bigint,
    incremental_cursor bigint,
    history_complete boolean NOT NULL DEFAULT false,
    is_complete boolean NOT NULL DEFAULT false,
    hit_limit boolean NOT NULL DEFAULT false,
    limit_reason text,
    synced_at timestamptz,
    last_error text,
    PRIMARY KEY (account_key, chat_id)
);
ALTER TABLE tg_map.chat_sync_state ADD COLUMN IF NOT EXISTS backfill_started boolean NOT NULL DEFAULT false;
ALTER TABLE tg_map.chat_sync_state ADD COLUMN IF NOT EXISTS sync_head_id bigint;
ALTER TABLE tg_map.chat_sync_state ADD COLUMN IF NOT EXISTS pending_head_id bigint;
ALTER TABLE tg_map.chat_sync_state ADD COLUMN IF NOT EXISTS incremental_boundary_id bigint;
ALTER TABLE tg_map.chat_sync_state ADD COLUMN IF NOT EXISTS incremental_cursor bigint;
ALTER TABLE tg_map.chat_sync_state ADD COLUMN IF NOT EXISTS history_complete boolean NOT NULL DEFAULT false;
-- Baseline: tg_map_rw has no SELECT on account; needed for identity checks.
GRANT SELECT ON tg_map.account TO tg_map_rw;
GRANT SELECT ON tg_map.chat_sync_state TO tg_archive_ro;
GRANT SELECT, INSERT, UPDATE, DELETE ON tg_map.chat_sync_state TO tg_map_rw;
INSERT INTO tg_map.chat_sync_state
    (account_key, chat_id, last_message_id, oldest_message_id, resume_from_message_id, synced_at, limit_reason)
SELECT c.account_key, c.chat_id, max(m.message_id), min(m.message_id), min(m.message_id),
       max(m.cached_at), 'Полнота истории ещё не проверена'
FROM tg_map.chat c LEFT JOIN tg_map.message_cache m USING (account_key, chat_id)
GROUP BY c.account_key, c.chat_id
ON CONFLICT DO NOTHING;
COMMIT;
