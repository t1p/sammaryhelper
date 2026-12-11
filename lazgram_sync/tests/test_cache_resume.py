"""Regression against isolated real PostgreSQL; LazGram is an in-memory stub."""
import json
import asyncio
import subprocess
from pathlib import Path

import asyncpg
import pytest

from lazgram_sync.config import ChatTarget,LazgramConfig,SyncJobConfig
from lazgram_sync.mapping import build_tg_map_message
from lazgram_sync.sync import run_sync
from mcp_archive_server.db import ArchiveConfig,ArchiveDB


@pytest.mark.asyncio
async def test_partial_refresh_and_interrupted_incremental_never_skip_gap(temp_postgres,tmp_path,monkeypatch):
    root=Path(__file__).resolve().parents[2]
    conf=temp_postgres
    admin=await asyncpg.connect(**conf)
    try:
        await admin.execute("DO $$ BEGIN CREATE ROLE tg_archive_ro; EXCEPTION WHEN duplicate_object THEN NULL; END $$")
        for name in ["002_tg_map.sql","003_tg_map_message_cache.sql","004_chat_sync_state.sql"]:
            subprocess.run(["psql","-h",conf["host"],"-p",str(conf["port"]),"-U",conf["user"],
                "-d",conf["database"],"-v","ON_ERROR_STOP=1","-v","map_pw=test-only", "-f",str(root/"migrations"/name)],
                check=True,capture_output=True)
        # Existing production grants on chat/cache/log, separate from new account SELECT.
        await admin.execute("GRANT SELECT,INSERT,UPDATE ON tg_map.chat,tg_map.chat_alias,tg_map.sync_run TO tg_map_rw; GRANT USAGE ON ALL SEQUENCES IN SCHEMA tg_map TO tg_map_rw")
        await admin.execute("TRUNCATE tg_map.chat_sync_state,tg_map.message_cache,tg_map.chat_alias,tg_map.chat CASCADE")
        await admin.execute("INSERT INTO tg_map.chat(account_key,chat_id,source) VALUES('igor',100,'test')")
        await admin.execute("INSERT INTO tg_map.message_cache(account_key,chat_id,message_id,sent_at,raw_json) SELECT 'igor',100,i,to_timestamp(1700000000+i),'{}'::jsonb FROM generate_series(1,100) i")
        await admin.execute("INSERT INTO tg_map.chat_sync_state(account_key,chat_id,last_message_id,oldest_message_id,sync_head_id,is_complete,history_complete) VALUES('igor',100,100,1,100,true,true)")
        path=tmp_path/"chats.json"
        path.write_text(json.dumps({"account_id":"79253010707","chats":[{"chat_id":100}]}))
        monkeypatch.setenv("TG_ARCHIVE_CHATS_FILE",str(path))
        monkeypatch.setenv("TG_ARCHIVE_DB_HOST",conf["host"])
        monkeypatch.setenv("TG_ARCHIVE_DB_PORT",str(conf["port"]))
        monkeypatch.setenv("TG_ARCHIVE_DB_NAME",conf["database"])
        pgpass=tmp_path/"pgpass";pgpass.write_text(f"{conf['host']}:{conf['port']}:{conf['database']}:tg_map_rw:test-only\n");pgpass.chmod(0o600)
        monkeypatch.setenv("PGPASSFILE",str(pgpass))
        monkeypatch.delenv("TG_MAP_RW_PASSWORD",raising=False)
        # A limited read-through must not move the fully processed head or claim complete.
        db=ArchiveDB(ArchiveConfig(**conf))
        messages=[build_tg_map_message({"id":i,"date":1700000000+i},100,"igor") for i in range(400,380,-1)]
        await db._write_to_cache(messages,state={"cursor":381,"complete":False,"limit_reason":"requested_limit"},chat_id=100,account_key="igor")
        state=await admin.fetchrow("SELECT * FROM tg_map.chat_sync_state WHERE chat_id=100")
        assert state["sync_head_id"]==100 and not state["is_complete"] and state["history_complete"]

        class Client:
            def __init__(self,*a,**kw):pass
            async def __aenter__(self):return self
            async def __aexit__(self,*a):pass
            async def history(self,chat_id=None,username=None,limit=100,from_message_id=None):
                top=400 if from_message_id is None else from_message_id
                return {"chatId":100,"messages":[{"id":i,"date":1700000000+i} for i in range(top,max(0,top-limit),-1)]}
        monkeypatch.setattr("lazgram_sync.sync.LazgramClient",Client)
        job=SyncJobConfig(account_id="79253010707",since=None,chats=[ChatTarget(chat_id=100)],max_pages=1)
        config=LazgramConfig(account="prod",mcp_script="stub")
        result=await run_sync(job,config)
        assert result.results[0].error is None
        state=await admin.fetchrow("SELECT * FROM tg_map.chat_sync_state WHERE chat_id=100")
        assert state["sync_head_id"]==100 and state["incremental_boundary_id"]==100
        assert state["pending_head_id"]==400 and state["incremental_cursor"]==301
        assert not state["is_complete"]
        for _ in range(5):
            result=await run_sync(job,config)
            assert result.results[0].error is None
            state=await admin.fetchrow("SELECT * FROM tg_map.chat_sync_state WHERE chat_id=100")
            if state["incremental_cursor"] is None:break
        assert state["sync_head_id"]==400 and state["incremental_cursor"] is None
        assert state["is_complete"]
        assert await admin.fetchval("SELECT count(*) FROM tg_map.message_cache WHERE chat_id=100")==400
        class Offline(Client):
            async def history(self,**kwargs):raise RuntimeError("offline")
        monkeypatch.setattr("lazgram_sync.sync.LazgramClient",Offline)
        path.write_text(json.dumps({"account_id":"79253010707","chats":[{"chat_id":100},{"chat_id":101}]}))
        job.chats.append(ChatTarget(chat_id=101))
        failed=await run_sync(job,config)
        assert len(failed.results)==1 and failed.results[0].error=="offline"
        assert await admin.fetchval("SELECT count(*) FROM tg_map.message_cache WHERE chat_id=100")==400
    finally:
        await admin.close()


@pytest.mark.asyncio
async def test_cancellation_records_interruption_and_preserves_checkpoint(temp_postgres,tmp_path,monkeypatch):
    root=Path(__file__).resolve().parents[2]
    conf=temp_postgres
    admin=await asyncpg.connect(**conf)
    try:
        await admin.execute("DO $$ BEGIN CREATE ROLE tg_archive_ro; EXCEPTION WHEN duplicate_object THEN NULL; END $$")
        for name in ["002_tg_map.sql","003_tg_map_message_cache.sql","004_chat_sync_state.sql"]:
            subprocess.run(["psql","-h",conf["host"],"-p",str(conf["port"]),"-U",conf["user"],
                "-d",conf["database"],"-v","ON_ERROR_STOP=1","-v","map_pw=test-only","-f",str(root/"migrations"/name)],
                check=True,capture_output=True)
        await admin.execute("GRANT SELECT,INSERT,UPDATE ON tg_map.chat,tg_map.chat_alias,tg_map.sync_run TO tg_map_rw; GRANT USAGE ON ALL SEQUENCES IN SCHEMA tg_map TO tg_map_rw")
        await admin.execute("TRUNCATE tg_map.chat_sync_state,tg_map.message_cache,tg_map.chat_alias,tg_map.chat CASCADE")
        path=tmp_path/"chats.json"
        path.write_text(json.dumps({"account_id":"79253010707","chats":[{"chat_id":100},{"chat_id":101}]}))
        monkeypatch.setenv("TG_ARCHIVE_CHATS_FILE",str(path))
        for key,value in {"HOST":conf["host"],"PORT":str(conf["port"]),"NAME":conf["database"]}.items():
            monkeypatch.setenv("TG_ARCHIVE_DB_"+key,value)
        pgpass=tmp_path/"pgpass"
        pgpass.write_text(f"{conf['host']}:{conf['port']}:{conf['database']}:tg_map_rw:test-only\n")
        pgpass.chmod(0o600)
        monkeypatch.setenv("PGPASSFILE",str(pgpass))
        monkeypatch.delenv("TG_MAP_RW_PASSWORD",raising=False)
        waiting=asyncio.Event()
        calls=[]
        class Client:
            def __init__(self,*a,**kw):pass
            async def __aenter__(self):return self
            async def __aexit__(self,*a):pass
            async def history(self,chat_id=None,from_message_id=None,**kwargs):
                calls.append(chat_id)
                if from_message_id is None:
                    return {"chatId":chat_id,"messages":[{"id":i,"date":1700000000+i} for i in range(300,200,-1)]}
                waiting.set()
                await asyncio.Future()
        monkeypatch.setattr("lazgram_sync.sync.LazgramClient",Client)
        job=SyncJobConfig(account_id="79253010707",since=None,chats=[ChatTarget(chat_id=100),ChatTarget(chat_id=101)],max_pages=3,backfill=True)
        task=asyncio.create_task(run_sync(job,LazgramConfig(account="prod",mcp_script="stub")))
        try:
            await asyncio.wait_for(waiting.wait(),5)
            run=await admin.fetchrow("SELECT * FROM tg_map.sync_run ORDER BY id DESC LIMIT 1")
            assert run["status"]=="running" and run["finished_at"] is None
            before=dict(await admin.fetchrow("SELECT * FROM tg_map.chat_sync_state WHERE chat_id=100"))
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        after=dict(await admin.fetchrow("SELECT * FROM tg_map.chat_sync_state WHERE chat_id=100"))
        assert after.pop("last_error")=="CancelledError"
        before.pop("last_error")
        assert after==before and after["resume_from_message_id"]==201
        assert await admin.fetchval("SELECT count(*) FROM tg_map.message_cache WHERE chat_id=100")==100
        run=await admin.fetchrow("SELECT * FROM tg_map.sync_run WHERE id=$1",run["id"])
        assert run["status"]=="interrupted" and run["error"]=="CancelledError"
        assert run["finished_at"] is not None and run["rows_written"]==100
        assert calls==[100,100]
        assert await admin.fetchval("SELECT pg_try_advisory_lock(hashtext('tg-archive:igor'))")
        await admin.execute("SELECT pg_advisory_unlock(hashtext('tg-archive:igor'))")
    finally:
        await admin.close()
