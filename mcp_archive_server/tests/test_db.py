"""Tests for mcp_archive_server/db.py"""

import asyncio
import datetime
import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from mcp_archive_server.db import ArchiveConfig, ArchiveDB
from utils.cache_flags import parse_lazgram_cache_enabled


@pytest.fixture(autouse=True)
def configured_allowlist(tmp_path, monkeypatch):
    path=tmp_path/"chats.json"
    path.write_text(json.dumps({"account_id":"79253010707","chats":[{"chat_id":100}]}))
    monkeypatch.setenv("TG_ARCHIVE_CHATS_FILE",str(path))


def _mapped_db(config):
    db=ArchiveDB(config)
    conn=AsyncMock()
    conn.fetchrow.return_value={"account_key":"igor","archive_account_id":"79253010707","lazgram_account":"prod"}
    db.pool=MagicMock()
    db.pool.acquire.return_value.__aenter__=AsyncMock(return_value=conn)
    db.pool.acquire.return_value.__aexit__=AsyncMock()
    return db


def test_parse_lazgram_cache_enabled_true_variants():
    assert parse_lazgram_cache_enabled("true") is True
    assert parse_lazgram_cache_enabled("True") is True
    assert parse_lazgram_cache_enabled("1") is True
    assert parse_lazgram_cache_enabled("yes") is True


def test_parse_lazgram_cache_enabled_false_variants():
    assert parse_lazgram_cache_enabled("false") is False
    assert parse_lazgram_cache_enabled("False") is False
    assert parse_lazgram_cache_enabled("0") is False
    assert parse_lazgram_cache_enabled("no") is False


def test_parse_lazgram_cache_enabled_default():
    assert parse_lazgram_cache_enabled(None) is True
    assert parse_lazgram_cache_enabled("") is True


def test_parse_lazgram_cache_enabled_unknown_defaults_to_false():
    assert parse_lazgram_cache_enabled("maybe") is False
    assert parse_lazgram_cache_enabled("invalid") is False


def test_archive_config_default_cache_enabled():
    config = ArchiveConfig()
    assert config.lazgram_cache_enabled is True


def test_archive_config_from_bool():
    config = ArchiveConfig(lazgram_cache_enabled=False)
    assert config.lazgram_cache_enabled is False

    config = ArchiveConfig(lazgram_cache_enabled=True)
    assert config.lazgram_cache_enabled is True


# ===== Тесты cache-hit path (с mock asyncpg) =====


@pytest.mark.asyncio
async def test_get_cached_messages_returns_rows_when_enabled():
    """Проверить, что get_cached_messages возвращает строки из кэша."""
    config = ArchiveConfig(lazgram_cache_enabled=True)
    db = _mapped_db(config)

    # Mock pool.acquire() контекст
    mock_conn = AsyncMock()
    now = datetime.datetime.now(datetime.timezone.utc)
    mock_rows = [
        {"message_id": 1, "chat_id": 100, "sender_id": 200, "text": "msg1", "sent_at": now, "raw_json": {}, "cached_at": now},
        {"message_id": 2, "chat_id": 100, "sender_id": 200, "text": "msg2", "sent_at": now, "raw_json": {}, "cached_at": now},
    ]
    mock_conn.fetch = AsyncMock(return_value=mock_rows)

    db.pool = MagicMock()
    db.pool.acquire = MagicMock()
    db.pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
    db.pool.acquire.return_value.__aexit__ = AsyncMock(return_value=None)

    result = await db.get_cached_messages(chat_id=100, limit=20)
    assert result["has_cached"] is True
    assert len(result["messages"]) == 2
    assert result["messages"][0]["message_id"] == 1


@pytest.mark.asyncio
async def test_get_cached_messages_disabled():
    """Проверить, что get_cached_messages возвращает пусто при cache_enabled=false."""
    config = ArchiveConfig(lazgram_cache_enabled=False)
    db = _mapped_db(config)

    result = await db.get_cached_messages(chat_id=100, limit=20)
    assert result["has_cached"] is False
    assert result["messages"] == []


@pytest.mark.asyncio
async def test_get_recent_messages_cache_hit():
    """Проверить, что get_recent_messages возвращает coverage='cached' при наличии кэша."""
    config = ArchiveConfig(lazgram_cache_enabled=True)
    db = _mapped_db(config)

    # Mock cache hit
    mock_conn = AsyncMock()
    cached_msg = {
        "id": 1,
        "message_id": 1,
        "chat_id": 100,
        "sender_id": 200,
        "text": "cached message",
        "sent_at": datetime.datetime.now(datetime.timezone.utc),
        "raw_json": {},
        "cached_at": datetime.datetime.now(datetime.timezone.utc),
    }
    mock_conn.fetch = AsyncMock(return_value=[cached_msg])
    mock_conn.fetchrow = AsyncMock(return_value=None)

    db.pool = MagicMock()
    db.pool.acquire = MagicMock()
    db.pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
    db.pool.acquire.return_value.__aexit__ = AsyncMock(return_value=None)

    result = await db.get_recent_messages(dialog_id=100)
    assert result["coverage"] == "cached"
    assert len(result["messages"]) == 1
    assert "cached_at" in result


@pytest.mark.asyncio
async def test_get_recent_messages_fallback_to_archive():
    """Проверить, что get_recent_messages падает на public.messages когда кэш пуст."""
    config = ArchiveConfig(lazgram_cache_enabled=True)
    db = _mapped_db(config)

    # Mock: кэш пуст, но архив есть
    mock_conn = AsyncMock()

    # First call: get_cached_messages returns empty
    cache_result = []
    # Second call: search_messages returns archive data
    archive_result = [
        {"id": 1, "sender_id": 200, "sender_name": "200", "text": "archive message", "date": datetime.datetime.now()}
    ]

    mock_conn.fetch = AsyncMock(side_effect=[cache_result, archive_result])
    mock_conn.fetchval = AsyncMock(return_value=True)  # EXISTS returns True

    db.pool = MagicMock()
    db.pool.acquire = MagicMock()
    db.pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
    db.pool.acquire.return_value.__aexit__ = AsyncMock(return_value=None)

    result = await db.get_recent_messages(dialog_id=100)
    assert result["coverage"] == "archive"
    assert "hint" in result  # Hint about cache not having data


@pytest.mark.asyncio
async def test_get_recent_messages_flag_false_only_public():
    """Проверить, что при cache_enabled=false используется только public.messages."""
    config = ArchiveConfig(lazgram_cache_enabled=False)
    db = _mapped_db(config)

    mock_conn = AsyncMock()
    archive_result = [
        {"id": 1, "sender_id": 200, "sender_name": "200", "text": "message", "date": datetime.datetime.now()}
    ]
    mock_conn.fetch = AsyncMock(return_value=archive_result)

    db.pool = MagicMock()
    db.pool.acquire = MagicMock()
    db.pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
    db.pool.acquire.return_value.__aexit__ = AsyncMock(return_value=None)

    result = await db.get_recent_messages(dialog_id=100)
    # Should not call tg_map.message_cache, only public.messages
    assert result["coverage"] == "archive"
    assert result["source"] == "archive"
    assert len(result["messages"]) == 1


# ===== Тесты 3-level fallback с LazGram =====


@pytest.mark.asyncio
async def test_get_recent_messages_with_source_field():
    """Проверить, что ответ содержит поле source."""
    config = ArchiveConfig(lazgram_cache_enabled=True)
    db = _mapped_db(config)

    mock_conn = AsyncMock()
    cached_msg = {
        "id": 1,
        "message_id": 1,
        "chat_id": 100,
        "sender_id": 200,
        "text": "cached",
        "sent_at": datetime.datetime.now(datetime.timezone.utc),
        "raw_json": {},
        "cached_at": datetime.datetime.now(datetime.timezone.utc),
    }
    mock_conn.fetch = AsyncMock(return_value=[cached_msg])
    mock_conn.fetchrow = AsyncMock(return_value=None)

    db.pool = MagicMock()
    db.pool.acquire = MagicMock()
    db.pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
    db.pool.acquire.return_value.__aexit__ = AsyncMock(return_value=None)

    result = await db.get_recent_messages(dialog_id=100)
    assert result["source"] == "cache"
    assert result["coverage"] == "cached"


@pytest.mark.asyncio
async def test_get_recent_messages_archive_with_source():
    """Проверить source='archive' для данных из public.messages."""
    config = ArchiveConfig(lazgram_cache_enabled=True)
    db = _mapped_db(config)

    mock_conn = AsyncMock()
    # Кэш пуст
    cache_result = []
    # Архив есть
    archive_result = [
        {"id": 1, "sender_id": 200, "sender_name": "200", "text": "archive msg", "date": datetime.datetime.now()}
    ]

    mock_conn.fetch = AsyncMock(side_effect=[cache_result, archive_result])

    db.pool = MagicMock()
    db.pool.acquire = MagicMock()
    db.pool.acquire.return_value.__aenter__ = AsyncMock(return_value=mock_conn)
    db.pool.acquire.return_value.__aexit__ = AsyncMock(return_value=None)

    result = await db.get_recent_messages(dialog_id=100)
    assert result["source"] == "archive"
    assert result["coverage"] == "archive"


@pytest.mark.asyncio
async def test_try_lazgram_fallback_success(monkeypatch):
    """Проверить успешный вызов LazGram fallback и кэширование."""
    config = ArchiveConfig(lazgram_cache_enabled=True)
    db = _mapped_db(config)

    # Mock LazgramClient
    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)

    # Моделируем ответ LazGram
    mock_client.history = AsyncMock(
        return_value={
            "chatId": 100,
            "messages": [
                {
                    "id": 1,
                    "senderId": 200,
                    "text": "Hello from LazGram",
                    "date": 1700000000,
                    "isOutgoing": False,
                }
            ],
        }
    )

    # Mock LazgramClient конструктор
    def mock_lazgram_client_init(config):
        return mock_client

    monkeypatch.setattr("mcp_archive_server.db.LazgramClient", mock_lazgram_client_init)

    # Mock LazgramConfig.load
    mock_config = MagicMock()
    mock_config.validate = MagicMock()

    def mock_load(cli_overrides=None):
        return mock_config

    monkeypatch.setattr("mcp_archive_server.db.LazgramConfig.load", mock_load)

    # Mock окружение
    monkeypatch.setenv("LAZGRAM_SYNC_ACCOUNT", "test_account")

    # Mock DB write (should not fail)
    db._write_to_cache = AsyncMock()

    result = await db._try_lazgram_fallback(chat_id=100, limit=20)

    assert result is not None
    assert result["source"] == "live"
    assert result["coverage"] == "cached"
    assert len(result["messages"]) == 1
    assert result["messages"][0]["text"] == "Hello from LazGram"

    # Проверяем, что попытались записать в кэш
    db._write_to_cache.assert_called_once()


@pytest.mark.asyncio
async def test_try_lazgram_fallback_unavailable(monkeypatch):
    """Проверить graceful handling при недоступности LazGram."""
    config = ArchiveConfig(lazgram_cache_enabled=True)
    db = _mapped_db(config)

    # Mock LazgramClient с ошибкой
    from mcp_archive_server.db import LazgramError

    def mock_lazgram_client_init(config):
        raise LazgramError("Connection refused")

    monkeypatch.setattr("mcp_archive_server.db.LazgramClient", mock_lazgram_client_init)

    # Mock LazgramConfig.load
    mock_config = MagicMock()
    mock_config.validate = MagicMock()

    def mock_load(cli_overrides=None):
        return mock_config

    monkeypatch.setattr("mcp_archive_server.db.LazgramConfig.load", mock_load)

    # Mock окружение
    monkeypatch.setenv("LAZGRAM_SYNC_ACCOUNT", "test_account")

    result = await db._try_lazgram_fallback(chat_id=100, limit=20)

    # Should return None gracefully, not raise
    assert result["error"]


@pytest.mark.asyncio
async def test_try_lazgram_fallback_empty_response(monkeypatch):
    """Проверить handling пустого ответа от LazGram."""
    config = ArchiveConfig(lazgram_cache_enabled=True)
    db = _mapped_db(config)

    # Mock LazgramClient
    mock_client = AsyncMock()
    mock_client.__aenter__ = AsyncMock(return_value=mock_client)
    mock_client.__aexit__ = AsyncMock(return_value=None)
    mock_client.history = AsyncMock(return_value={"chatId": 100, "messages": []})

    def mock_lazgram_client_init(config):
        return mock_client

    monkeypatch.setattr("mcp_archive_server.db.LazgramClient", mock_lazgram_client_init)

    # Mock LazgramConfig.load
    mock_config = MagicMock()
    mock_config.validate = MagicMock()

    def mock_load(cli_overrides=None):
        return mock_config

    monkeypatch.setattr("mcp_archive_server.db.LazgramConfig.load", mock_load)

    # Mock окружение
    monkeypatch.setenv("LAZGRAM_SYNC_ACCOUNT", "test_account")

    result = await db._try_lazgram_fallback(chat_id=100, limit=20)

    assert result is not None
    assert result["source"] == "live"
    assert result["coverage"] == "none"
    assert result["messages"] == []


@pytest.mark.asyncio
async def test_try_lazgram_fallback_timeout(monkeypatch):
    """Если LazGram подвис (не ответил вовсе), fallback не должен блокировать
    запрос агента — должен вернуть None по таймауту (graceful MISS), а не
    висеть бесконечно."""
    config = ArchiveConfig(lazgram_cache_enabled=True)
    db = _mapped_db(config)

    async def hanging_fetch(lazgram_config, chat_id, limit):
        await asyncio.sleep(10)  # дольше таймаута теста
        return {"messages": []}

    monkeypatch.setattr(db, "_fetch_lazgram_history", hanging_fetch)

    mock_config = MagicMock()
    mock_config.validate = MagicMock()
    monkeypatch.setattr("mcp_archive_server.db.LazgramConfig.load", lambda cli_overrides=None: mock_config)
    monkeypatch.setenv("LAZGRAM_SYNC_ACCOUNT", "test_account")
    monkeypatch.setenv("LAZGRAM_FALLBACK_TIMEOUT_S", "0.05")

    result = await asyncio.wait_for(db._try_lazgram_fallback(chat_id=100, limit=20), timeout=2)

    assert result["error"]


@pytest.mark.asyncio
async def test_write_to_cache_on_conflict_updates_existing_row():
    """Повторная запись того же (account_key, chat_id, message_id) должна
    обновлять text/sender_id/raw_json/cached_at (ON CONFLICT DO UPDATE), а не
    молча игнорировать изменения — так же, как это делает batch-синк
    (lazgram_sync/sync.py)."""
    config = ArchiveConfig(lazgram_cache_enabled=True)
    db = _mapped_db(config)
    db._get_write_password = MagicMock(return_value="")

    mock_conn = AsyncMock()
    mock_conn.execute = AsyncMock()
    mock_conn.transaction = MagicMock()
    mock_conn.transaction.return_value.__aenter__ = AsyncMock()
    mock_conn.transaction.return_value.__aexit__ = AsyncMock()
    mock_conn.close = AsyncMock()

    with patch("mcp_archive_server.db.asyncpg.connect", AsyncMock(return_value=mock_conn)):
        await db._write_to_cache([
            {
                "account_key": "igor",
                "chat_id": 100,
                "message_id": 1,
                "sender_id": 200,
                "text": "edited text",
                "sent_at": datetime.datetime.now(datetime.timezone.utc),
                "raw_json": "{}",
            }
        ])

    mock_conn.execute.assert_called_once()
    sql = mock_conn.execute.call_args[0][0]
    assert "ON CONFLICT (account_key, chat_id, message_id) DO UPDATE" in sql
    assert "SET text = EXCLUDED.text" in sql


@pytest.mark.asyncio
async def test_try_lazgram_fallback_uses_profile_not_cache_key(monkeypatch):
    """Регресс: LazGram-профиль (сокет lazgram/<profile>.sock, по умолчанию prod)
    не должен браться из LAZGRAM_SYNC_ACCOUNT — это ключ строк кэша (igor)."""
    config = ArchiveConfig(lazgram_cache_enabled=True)
    db = _mapped_db(config)

    seen = {}

    def spy_load(cli_overrides=None):
        seen["overrides"] = cli_overrides
        m = MagicMock()
        m.validate = MagicMock()
        return m

    async def fake_fetch(lazgram_config, chat_id, limit):
        return {"messages": []}

    monkeypatch.setattr("mcp_archive_server.db.LazgramConfig.load", spy_load)
    monkeypatch.setattr(db, "_fetch_lazgram_history", fake_fetch)
    monkeypatch.setenv("LAZGRAM_SYNC_ACCOUNT", "igor")
    monkeypatch.delenv("LAZGRAM_PROFILE", raising=False)

    await db._try_lazgram_fallback(chat_id=100, limit=3)
    assert seen["overrides"] == {"account": "prod"}

    monkeypatch.setenv("LAZGRAM_PROFILE", "test")
    result = await db._try_lazgram_fallback(chat_id=100, limit=3)
    assert result["error"] == "profile_mapping_mismatch"
    assert seen["overrides"] == {"account": "prod"}


@pytest.mark.asyncio
async def test_stale_cache_refresh_and_failure_keeps_cache():
    db = ArchiveDB(ArchiveConfig(cache_ttl_seconds=60))
    old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=1)
    db.get_sync_state = AsyncMock(return_value={})
    db.get_cached_messages = AsyncMock(return_value={"has_cached": True, "cached_at": old, "messages": [{"id": 1}]})
    db._try_lazgram_fallback = AsyncMock(return_value={"source": "live", "messages": [{"id": 2}]})
    assert (await db.get_recent_messages(100))["source"] == "live"
    db._try_lazgram_fallback.return_value = {"error": "LazGram timeout"}
    result = await db.get_recent_messages(100)
    assert result["messages"] == [{"id": 1}]
    assert result["_freshness"]["stale"] is True
    assert result["reason"] == "LazGram timeout"


@pytest.mark.asyncio
async def test_fresh_cache_does_not_call_live():
    db = ArchiveDB(ArchiveConfig(cache_ttl_seconds=60))
    now = datetime.datetime.now(datetime.timezone.utc)
    db.get_cached_messages = AsyncMock(return_value={"has_cached": True, "cached_at": now, "messages": [{"id": 1}]})
    db._try_lazgram_fallback = AsyncMock()
    assert (await db.get_recent_messages(100, limit=1))["source"] == "cache"
    db._try_lazgram_fallback.assert_not_called()
    with pytest.raises(ValueError):
        await db.get_recent_messages(100, limit=-1)


def test_cache_ttl_validation_and_resolver_freshness():
    with pytest.raises(ValueError):
        ArchiveConfig(cache_ttl_seconds=float("nan"))
    db = ArchiveDB(ArchiveConfig(cache_ttl_seconds=60))
    row = db._chat_candidates([{"chat_id": 1, "last_seen": None}], "id")[0]
    assert row["_freshness"]["stale"] is True
    assert row["_freshness"]["confidence"] == "low"
    assert row["_freshness"]["reason"] == "metadata_refresh_unavailable"


@pytest.mark.asyncio
async def test_thin_fresh_cache_refills_unless_complete():
    db=ArchiveDB(ArchiveConfig())
    now=datetime.datetime.now(datetime.timezone.utc)
    db.get_cached_messages=AsyncMock(return_value={"has_cached":True,"cached_at":now,"messages":[{"id":1}]})
    db.get_sync_state=AsyncMock(return_value={"is_complete":False})
    db._try_lazgram_fallback=AsyncMock(return_value={"source":"live","messages":[{"id":1},{"id":2}]})
    assert (await db.get_recent_messages(100,limit=2))["source"]=="live"
    db.get_sync_state.return_value={"is_complete":True}
    db._try_lazgram_fallback.reset_mock()
    assert (await db.get_recent_messages(100,limit=2))["source"]=="cache"
    db._try_lazgram_fallback.assert_not_called()


@pytest.mark.asyncio
async def test_allowlist_fails_closed_before_lazgram(monkeypatch,tmp_path):
    db=ArchiveDB(ArchiveConfig())
    fetch=AsyncMock()
    monkeypatch.setattr(db,"_fetch_lazgram_history",fetch)
    load=MagicMock()
    monkeypatch.setattr("mcp_archive_server.db.LazgramConfig.load",load)
    for chat_id in [None,999,True]:
        assert "chat_not_allowed" in (await db._try_lazgram_fallback(chat_id))["error"]
    for content in [None,"{",'{"account_id":"x","chats":[]}']:
        path=tmp_path/"bad.json"
        if content is not None: path.write_text(content)
        elif path.exists(): path.unlink()
        monkeypatch.setenv("TG_ARCHIVE_CHATS_FILE",str(path))
        assert "allowlist_unavailable" in (await db._try_lazgram_fallback(100))["error"]
    fetch.assert_not_called()
    load.assert_not_called()


@pytest.mark.asyncio
async def test_stale_resolve_never_calls_live():
    db=ArchiveDB(ArchiveConfig(cache_ttl_seconds=60))
    conn=AsyncMock()
    conn.fetch.return_value=[{"chat_id":100,"last_seen":datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(hours=1)}]
    db.pool=MagicMock()
    db.pool.acquire.return_value.__aenter__=AsyncMock(return_value=conn)
    db.pool.acquire.return_value.__aexit__=AsyncMock()
    db._try_lazgram_fallback=AsyncMock()
    row=(await db.resolve_chat("100","79253010707"))[0]
    assert row["_freshness"]["stale"]
    assert row["_freshness"]["reason"]=="metadata_refresh_unavailable"
    assert row["_freshness"]["source"]!="live"
    db._try_lazgram_fallback.assert_not_called()


@pytest.mark.asyncio
async def test_default_account_profile_mismatch_never_reads_or_writes(monkeypatch):
    db=_mapped_db(ArchiveConfig())
    fetch=AsyncMock();write=AsyncMock();load=MagicMock()
    monkeypatch.setattr(db,"_fetch_lazgram_history",fetch)
    monkeypatch.setattr(db,"_write_to_cache",write)
    monkeypatch.setattr("mcp_archive_server.db.LazgramConfig.load",load)
    monkeypatch.setenv("LAZGRAM_PROFILE","test")
    assert (await db._try_lazgram_fallback(100))["error"]=="profile_mapping_mismatch"
    fetch.assert_not_called();write.assert_not_called();load.assert_not_called()


def _stats_db(fetchrow_side_effect, dialogs_by_type=None):
    db = ArchiveDB(ArchiveConfig())
    conn = AsyncMock()
    conn.fetch.return_value = dialogs_by_type or [{"type": "Чат", "count": 2}]
    conn.fetchrow.side_effect = fetchrow_side_effect
    db.pool = MagicMock()
    db.pool.acquire.return_value.__aenter__ = AsyncMock(return_value=conn)
    db.pool.acquire.return_value.__aexit__ = AsyncMock()
    return db, conn


def test_get_stats_reports_freshness_from_cache_and_sync_run():
    old = datetime.datetime(2026, 11, 2, 13, 27, 58)
    new = datetime.datetime(2026, 12, 12, 11, 35, 31)
    totals = {
        "dialogs_count": 2018, "messages_count": 88034, "dialogs_last_synced": old,
        "newest_message_date": old, "oldest_message_date": datetime.datetime(2018, 1, 8),
    }
    cache = {
        "messages_count": 50471, "chats_count": 10, "newest_message_at": new,
        "oldest_message_at": old, "last_cached_at": new,
    }
    ok_run = {"id": 42, "source": "lazgram_sync", "status": "success", "started_at": new,
              "finished_at": new, "rows_seen": 10, "rows_written": 10, "error": None}
    failed_run = {**ok_run, "id": 43, "status": "failed", "error": "boom"}
    db, conn = _stats_db([totals, cache, ok_run, failed_run])

    stats = asyncio.run(db.get_stats())

    assert stats["live_cache"]["newest_message_at"] == new
    assert stats["live_cache"]["messages_count"] == 50471
    assert stats["live_cache"]["last_success_sync"]["id"] == 42
    assert stats["live_cache"]["last_sync_run"]["status"] == "failed"
    # the old import is a separate block and does not leak into the freshness fields
    assert stats["historical_import"]["newest_message_date"] == old
    assert stats["historical_import"]["messages_count"] == 88034
    assert stats["historical_import"]["dialogs_by_type"] == [{"type": "Чат", "count": 2}]
    assert "newest_message_date" not in stats and "dialogs_last_synced" not in stats
    queries = " ".join(c.args[0] for c in conn.fetchrow.call_args_list)
    assert "tg_map.message_cache" in queries and "tg_map.sync_run" in queries
    assert "status = 'success'" in conn.fetchrow.call_args_list[2].args[0]


def test_get_stats_survives_missing_sync_run_access():
    import asyncpg

    totals = {"dialogs_count": 0, "messages_count": 0, "dialogs_last_synced": None,
              "newest_message_date": None, "oldest_message_date": None}
    cache = {"messages_count": 0, "chats_count": 0, "newest_message_at": None,
             "oldest_message_at": None, "last_cached_at": None}
    db, _ = _stats_db([
        totals, cache,
        asyncpg.InsufficientPrivilegeError("denied"),
        asyncpg.UndefinedTableError("missing"),
    ])

    stats = asyncio.run(db.get_stats())

    assert stats["live_cache"]["last_success_sync"] == {"unavailable": True}
    assert stats["live_cache"]["last_sync_run"] == {"unavailable": True}
    assert stats["live_cache"]["newest_message_at"] is None


def test_get_stats_empty_sync_run_is_none():
    totals = {"dialogs_count": 0, "messages_count": 0, "dialogs_last_synced": None,
              "newest_message_date": None, "oldest_message_date": None}
    cache = {"messages_count": 0, "chats_count": 0, "newest_message_at": None,
             "oldest_message_at": None, "last_cached_at": None}
    db, _ = _stats_db([totals, cache, None, None])
    stats = asyncio.run(db.get_stats())
    assert stats["live_cache"]["last_success_sync"] is None
