BEGIN;
DROP TABLE IF EXISTS tg_map.chat_sync_state;
REVOKE SELECT ON tg_map.account FROM tg_map_rw;
COMMIT;
