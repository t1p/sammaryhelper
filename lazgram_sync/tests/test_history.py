import pytest
from unittest.mock import AsyncMock
from lazgram_sync.history import read_history

@pytest.mark.asyncio
async def test_short_page_and_inclusive_cursor_are_not_exhaustion():
    client=AsyncMock()
    client.history.side_effect=[{"chatId":1,"messages":[{"id":5},{"id":4}]},
                                {"chatId":1,"messages":[{"id":4},{"id":3}]},
                                {"chatId":1,"messages":[]}]
    r=await read_history(client,1,limit=10)
    assert [m["id"] for m in r["messages"]]==[5,4,3]
    assert r["complete"] and r["pages"]==3

@pytest.mark.asyncio
async def test_repeated_cursor_reports_limit_without_claiming_complete():
    client=AsyncMock()
    client.history.return_value={"chatId":1,"messages":[{"id":5}]}
    r=await read_history(client,1,limit=10)
    assert not r["complete"] and r["limit_reason"]=="no_progress"
    assert len(r["messages"])==1

@pytest.mark.asyncio
async def test_since_and_page_limit_preserved():
    client=AsyncMock()
    client.history.return_value={"chatId":1,"messages":[{"id":5,"date":20},{"id":4,"date":10}]}
    r=await read_history(client,1,limit=10,since=15)
    assert len(r["messages"])==1 and r["limit_reason"]=="since_boundary"
    r=await read_history(client,1,limit=10,max_pages=1)
    assert not r["complete"] and r["limit_reason"]=="max_pages"


@pytest.mark.asyncio
async def test_incremental_refreshes_boundary_row_and_stops():
    client=AsyncMock()
    client.history.return_value={"chatId":1,"messages":[{"id":6},{"id":5},{"id":4}]}
    r=await read_history(client,1,limit=100,stop_id=5)
    assert [m["id"] for m in r["messages"]]==[6,5]
    assert r["limit_reason"]=="incremental_boundary" and not r["complete"]

@pytest.mark.asyncio
async def test_floodwait_pauses_then_retries(monkeypatch):
    from types import SimpleNamespace
    from lazgram_sync.lazgram_client import LazgramClient
    from lazgram_sync.config import LazgramConfig
    client=LazgramClient(LazgramConfig(account="test"))
    client._session=AsyncMock()
    client._session.call_tool.side_effect=[
      SimpleNamespace(isError=True,content=[SimpleNamespace(text="FLOOD_WAIT_2")]),
      SimpleNamespace(isError=False,content=[SimpleNamespace(text='{"messages":[]}')])]
    pause=AsyncMock()
    monkeypatch.setattr("lazgram_sync.lazgram_client.asyncio.sleep",pause)
    assert (await client.history(chat_id=1))["messages"]==[]
    pause.assert_awaited_once_with(3)


@pytest.mark.asyncio
async def test_sync_job_rejected_before_pool_or_subprocess(monkeypatch,tmp_path):
    import json
    from lazgram_sync.config import SyncJobConfig,ChatTarget
    from lazgram_sync.sync import run_sync
    path=tmp_path/"chats.json"
    path.write_text(json.dumps({"account_id":"acct","chats":[{"chat_id":1}]}))
    monkeypatch.setenv("TG_ARCHIVE_CHATS_FILE",str(path))
    pool=AsyncMock();client=AsyncMock()
    monkeypatch.setattr("lazgram_sync.sync.asyncpg.create_pool",pool)
    monkeypatch.setattr("lazgram_sync.sync.LazgramClient",client)
    with pytest.raises(ValueError,match="chat_not_allowed"):
        await run_sync(SyncJobConfig(account_id="acct",since=None,chats=[ChatTarget(chat_id=2)]))
    path.unlink()
    with pytest.raises(ValueError,match="allowlist_unavailable"):
        await run_sync(SyncJobConfig(account_id="acct",since=None,chats=[ChatTarget(chat_id=1)]))
    pool.assert_not_called();client.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("backfill,verified,expected_cursor",[(False,False,None),(True,False,None),(True,True,1)])
async def test_incremental_core_uses_writer_role_and_checkpoints(monkeypatch,tmp_path,backfill,verified,expected_cursor):
    import json
    from unittest.mock import MagicMock
    from lazgram_sync.config import SyncJobConfig,LazgramConfig
    from lazgram_sync.sync import run_sync
    path=tmp_path/"chats.json"
    raw={"account_id":"acct","chats":[{"chat_id":1}]}
    path.write_text(json.dumps(raw));monkeypatch.setenv("TG_ARCHIVE_CHATS_FILE",str(path))
    conn=AsyncMock()
    conn.fetchrow.side_effect=[{"archive_account_id":"acct","lazgram_account":"prod"},
        {"last_message_id":5,"sync_head_id":5,"resume_from_message_id":1,"backfill_started":verified},None]
    conn.fetchval.return_value=True
    conn.transaction=MagicMock()
    conn.transaction.return_value.__aenter__=AsyncMock()
    conn.transaction.return_value.__aexit__=AsyncMock()
    pool=MagicMock();pool.close=AsyncMock()
    pool.acquire.return_value.__aenter__=AsyncMock(return_value=conn)
    pool.acquire.return_value.__aexit__=AsyncMock()
    create=AsyncMock(return_value=pool)
    monkeypatch.setattr("lazgram_sync.sync.asyncpg.create_pool",create)
    client=AsyncMock()
    client.__aenter__.return_value=client
    client.history.side_effect=[{"chatId":1,"messages":[{"id":6 if expected_cursor is None else 0,"date":1700000000},{"id":5 if expected_cursor is None else -1,"date":1700000000}]},
                                {"chatId":1,"messages":[]}]
    monkeypatch.setattr("lazgram_sync.sync.LazgramClient",lambda *a,**kw:client)
    job=SyncJobConfig.from_dict(raw);job.backfill=backfill
    summary=await run_sync(job,LazgramConfig(account="prod",mcp_script="stub"))
    assert summary.results[0].error is None
    assert summary.results[0].messages_fetched==2
    assert client.history.await_args_list[0].kwargs["from_message_id"]==expected_cursor
    assert create.call_args.kwargs["user"]=="tg_map_rw"
    sql=[call.args[0] for call in conn.execute.await_args_list]
    assert any("INSERT INTO tg_map.chat_sync_state" in q for q in sql)
    assert any("cached_at = now()" in q for q in sql)
    assert all("public." not in q for q in sql)


@pytest.mark.asyncio
@pytest.mark.parametrize("second",[[9,8,7,6,5,4],[8,7,6,5,4,3]])
async def test_short_first_page_fills_limit_without_skipping_overfetch(second):
    client=AsyncMock()
    client.history.side_effect=[{"chatId":1,"messages":[{"id":10},{"id":9}]},
                                {"chatId":1,"messages":[{"id":i} for i in second]}]
    r=await read_history(client,1,limit=7)
    assert [m["id"] for m in r["messages"]]==[10,9,8,7,6,5,4]
    assert r["cursor"]==4
    assert client.history.await_args_list[1].kwargs["limit"]==6
