"""Оркестрация одного прогона синка: LazGram -> Sammaryhelper.db_handler.

Алгоритм на чат:
1. Разрешить chatId (через lazgram_history с username — сервис резолвит сам)
   и подтянуть title/type из lazgram_chats (кешируется на весь прогон).
2. Пагинация lazgram_history назад (fromMessageId), пока не упрёмся в
   `since`, в пустую страницу или в max_pages (защита от бесконечного
   ухода в историю на дату, которой не существует).
3. cache_dialogs()/cache_messages() тем же DatabaseHandler, что и сам
   Sammaryhelper — то есть тот же формат данных, тот же upsert.
"""

from __future__ import annotations

import dataclasses
import asyncio
import datetime
import logging
import os

import asyncpg
from typing import Any, Optional

from Sammaryhelper.db_handler import DatabaseHandler

from .config import ChatTarget, LazgramConfig, SyncJobConfig, require_allowed_job
from .lazgram_client import LazgramClient
from .history import read_history
from .mapping import (
    build_dialog,
    build_message,
    build_placeholder_dialog,
    build_tg_map_chat,
    build_tg_map_chat_alias,
    build_tg_map_message,
)

logger = logging.getLogger(__name__)


@dataclasses.dataclass
class ChatSyncResult:
    chat_id: Optional[int]
    label: str
    messages_fetched: int = 0
    messages_written: int = 0
    pages_fetched: int = 0
    hit_max_pages: bool = False
    error: Optional[str] = None
    dialog_found_in_chats_list: bool = True


@dataclasses.dataclass
class SyncSummary:
    account_id: str
    dry_run: bool = False
    account_id_warning: Optional[str] = None
    results: list[ChatSyncResult] = dataclasses.field(default_factory=list)

    @property
    def total_messages(self) -> int:
        return sum(r.messages_fetched for r in self.results)


def _to_epoch(dt: Optional[datetime.datetime]) -> Optional[float]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.timestamp()
    return dt.replace(tzinfo=datetime.timezone.utc).timestamp()


async def _write_to_tg_map(
    connection_pool: Any,
    account_key: str,
    chat: dict[str, Any],
    messages: list[dict[str, Any]],
    chat_id: int,
) -> None:
    """Запись чата и сообщений в схему tg_map (message_cache)."""
    async with connection_pool.acquire() as conn, conn.transaction():
        # Вставляем чат в tg_map.chat
        chat_row = build_tg_map_chat(chat, account_key)
        await conn.execute(
            """
            INSERT INTO tg_map.chat (account_key, chat_id, chat_type, username, title_live, source, is_live)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            ON CONFLICT (account_key, chat_id) DO UPDATE
            SET title_live = EXCLUDED.title_live,
                is_live = EXCLUDED.is_live
            """,
            chat_row["account_key"],
            chat_row["chat_id"],
            chat_row["chat_type"],
            chat_row["username"],
            chat_row["title_live"],
            chat_row["source"],
            chat_row["is_live"],
        )

        # Вставляем алиасы в tg_map.chat_alias
        aliases = build_tg_map_chat_alias(chat, account_key)
        for alias in aliases:
            await conn.execute(
                """
                INSERT INTO tg_map.chat_alias (account_key, chat_id, alias, source)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (account_key, chat_id, alias) DO NOTHING
                """,
                alias["account_key"],
                alias["chat_id"],
                alias["alias"],
                alias["source"],
            )

        # Вставляем сообщения в tg_map.message_cache
        for message in messages:
            msg_row = build_tg_map_message(message, chat_id, account_key)
            await conn.execute(
                """
                INSERT INTO tg_map.message_cache
                (account_key, chat_id, message_id, sender_id, text, sent_at, raw_json, cached_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, now())
                ON CONFLICT (account_key, chat_id, message_id) DO UPDATE
                SET text = EXCLUDED.text,
                    sender_id = EXCLUDED.sender_id,
                    raw_json = EXCLUDED.raw_json,
                    sent_at = EXCLUDED.sent_at,
                    cached_at = now()
                """,
                msg_row["account_key"],
                msg_row["chat_id"],
                msg_row["message_id"],
                msg_row["sender_id"],
                msg_row["text"],
                msg_row["sent_at"],
                msg_row["raw_json"],
            )


async def _fetch_since(
    client: LazgramClient,
    target: ChatTarget,
    max_pages: int,
) -> tuple[Optional[int], list[dict[str, Any]], int, bool]:
    since_ts = _to_epoch(target.since)
    messages: list[dict[str, Any]] = []
    chat_id = target.chat_id
    username = target.username
    from_message_id: Optional[int] = None
    pages = 0
    hit_max_pages = False

    for page in range(max_pages):
        pages = page + 1
        resp = await client.history(
            chat_id=chat_id, username=username if chat_id is None else None, from_message_id=from_message_id
        )
        chat_id = resp.get("chatId", chat_id)
        page_messages = resp.get("messages", [])
        if not page_messages:
            break

        stop = False
        for m in page_messages:
            m_date = m.get("date")
            if since_ts is not None and isinstance(m_date, (int, float)) and m_date < since_ts:
                stop = True
                continue
            messages.append(m)

        next_from = page_messages[-1].get("id")
        if stop or next_from is None or next_from == from_message_id:
            break
        from_message_id = next_from
    else:
        hit_max_pages = True

    return chat_id, messages, pages, hit_max_pages


async def sync_chat(
    client: LazgramClient,
    db: DatabaseHandler,
    account_id: str,
    target: ChatTarget,
    chats_by_id: dict[int, dict[str, Any]],
    chats_by_username: dict[str, dict[str, Any]],
    existing_folders: dict[int, Any],
    max_pages: int,
    dry_run: bool,
    cache_enabled: bool = True,
    account_key: str = "igor",
) -> ChatSyncResult:
    result = ChatSyncResult(chat_id=target.chat_id, label=target.label())
    try:
        chat_id, messages, pages, hit_max_pages = await _fetch_since(client, target, max_pages)
        result.chat_id = chat_id
        result.pages_fetched = pages
        result.hit_max_pages = hit_max_pages
        result.messages_fetched = len(messages)

        if chat_id is None:
            result.error = "LazGram не вернул chatId (чат не найден/не резолвится)"
            return result

        chat_meta = chats_by_id.get(chat_id) or (chats_by_username.get(target.username) if target.username else None)
        if chat_meta:
            dialog = build_dialog(chat_meta, existing_folders.get(chat_id))
        else:
            result.dialog_found_in_chats_list = False
            dialog = build_placeholder_dialog(chat_id, existing_folders.get(chat_id))

        if not dry_run:
            # Всегда пишем в public.dialogs/messages (для совместимости)
            await db.cache_dialogs([dialog], account_id)
            if messages:
                mapped = [build_message(m) for m in messages]
                await db.cache_messages(mapped, chat_id, account_id)

            # Если кэш включен, дополнительно пишем в tg_map
            if cache_enabled and chat_meta:
                await _write_to_tg_map(
                    db.connection_pool,
                    account_key,  # account_key из параметра функции
                    chat_meta,
                    messages,
                    chat_id,
                )

        return result
    except Exception as e:  # noqa: BLE001 — один упавший чат не должен рушить весь прогон
        result.error = str(e)
        logger.warning("Синк чата %s завершился ошибкой: %s", target.label(), e)
        return result


async def run_sync(
    job: SyncJobConfig,
    lazgram_config: Optional[LazgramConfig] = None,
    dry_run: bool = False,
    db_config: Optional[Any] = None,
    lazgram_extra_env: Optional[dict[str, str]] = None,
) -> SyncSummary:
    require_allowed_job(job)
    if job.cache_enabled and db_config is None:
        return await _run_cache_sync(job, lazgram_config, dry_run, lazgram_extra_env)
    lazgram_config = lazgram_config or LazgramConfig.load()
    lazgram_config.validate()

    summary = SyncSummary(account_id=job.account_id, dry_run=dry_run)

    # Логируем статус кэширования
    if not job.cache_enabled:
        logger.warning(
            "LAZGRAM_CACHE_ENABLED=false: синк работает в режиме совместимости, "
            "пишет только в public.dialogs/messages. tg_map.message_cache не заполняется."
        )
    else:
        logger.info("LAZGRAM_CACHE_ENABLED=true: кэшируем сообщения в tg_map.message_cache")

    db = DatabaseHandler()
    if db_config is None:
        from mcp_archive_server.db import ArchiveConfig  # переиспользуем те же TG_ARCHIVE_DB_* настройки

        db_config = ArchiveConfig.load()
    db.config = dataclasses.asdict(db_config)
    await db.init_connection()

    try:
        existing_accounts = await db.connection_pool.fetch("SELECT DISTINCT account_id FROM dialogs")
        existing_ids = {r["account_id"] for r in existing_accounts}
        if existing_ids and job.account_id not in existing_ids:
            summary.account_id_warning = (
                f"account_id='{job.account_id}' из конфига не встречается среди уже "
                f"закешированных ({sorted(existing_ids)}). Сообщения лягут в отдельный, "
                "не связанный с прежним архивом раздел — проверьте, что account_id в "
                "конфиге синка совпадает с тем, что уже в Postgres для этого Telegram-аккаунта."
            )
            logger.warning(summary.account_id_warning)

        existing_folders: dict[int, Any] = {}
        cached_dialogs = await db.get_cached_dialogs(job.account_id)
        for d in cached_dialogs:
            folder = d.get("folder")
            if folder:
                existing_folders[d["id"]] = folder

        async with LazgramClient(lazgram_config, extra_env=lazgram_extra_env) as client:
            chats_list = await client.chats(limit=200)
            chats_by_id = {c["id"]: c for c in chats_list}
            chats_by_username = {c["username"]: c for c in chats_list if c.get("username")}

            for target in job.chats:
                result = await sync_chat(
                    client,
                    db,
                    job.account_id,
                    target,
                    chats_by_id,
                    chats_by_username,
                    existing_folders,
                    job.max_pages,
                    dry_run,
                    cache_enabled=job.cache_enabled,
                    account_key=job.account_key,
                )
                summary.results.append(result)

        # Записываем итоги синка в tg_map.sync_run (если кэш включен)
        if job.cache_enabled and not dry_run:
            total_written = sum(r.messages_fetched for r in summary.results if r.error is None)
            total_seen = sum(r.messages_fetched for r in summary.results)
            await db.connection_pool.execute(
                """
                INSERT INTO tg_map.sync_run
                (source, started_at, finished_at, rows_seen, rows_written, status)
                VALUES ('lazgram_sync', now() - interval '1 second', now(), $1, $2, 'success')
                """,
                total_seen,
                total_written,
            )

        return summary
    finally:
        await db.close()


async def _save_sync_state(pool, account_key, chat_id, cursor, *, complete=False,
                           reason=None, error=None, backfill=False, head=None, boundary=None):
    # Only a completed bridge can advance sync_head_id; max(cache) is diagnostic.
    finished = complete or reason in {"since_boundary","incremental_boundary"}
    async with pool.acquire() as conn:
        await conn.execute("""
            INSERT INTO tg_map.chat_sync_state AS s
              (account_key,chat_id,last_message_id,oldest_message_id,resume_from_message_id,
               is_complete,hit_limit,limit_reason,synced_at,last_error,backfill_started,
               sync_head_id,pending_head_id,incremental_boundary_id,incremental_cursor,history_complete)
            SELECT $1,$2,max(message_id),min(message_id),CASE WHEN $7 THEN $3::bigint END,
              $4,$5,$6,now(),NULL,$7,CASE WHEN $10 THEN $8::bigint END,
              CASE WHEN NOT $10 THEN $8::bigint END,
              CASE WHEN NOT $7 AND NOT $10 THEN $9::bigint END,
              CASE WHEN NOT $7 AND NOT $10 THEN $3::bigint END,$4
            FROM tg_map.message_cache WHERE account_key=$1 AND chat_id=$2
            ON CONFLICT(account_key,chat_id) DO UPDATE SET
              last_message_id=EXCLUDED.last_message_id,oldest_message_id=EXCLUDED.oldest_message_id,
              resume_from_message_id=CASE WHEN $7 THEN
                CASE WHEN s.backfill_started THEN LEAST(s.resume_from_message_id,EXCLUDED.resume_from_message_id)
                  ELSE EXCLUDED.resume_from_message_id END ELSE s.resume_from_message_id END,
              backfill_started=s.backfill_started OR $7,
              sync_head_id=CASE WHEN $10 THEN GREATEST(s.sync_head_id,$8) ELSE s.sync_head_id END,
              pending_head_id=CASE WHEN $10 THEN NULL ELSE COALESCE(s.pending_head_id,$8) END,
              incremental_boundary_id=CASE WHEN $7 THEN s.incremental_boundary_id
                WHEN $10 THEN NULL ELSE COALESCE(s.incremental_boundary_id,$9) END,
              incremental_cursor=CASE WHEN $7 THEN s.incremental_cursor
                WHEN $10 THEN NULL ELSE $3 END,
              history_complete=s.history_complete OR $4,
              is_complete=(s.history_complete OR $4) AND $10
                AND COALESCE(EXCLUDED.last_message_id <= GREATEST(s.sync_head_id,$8),true),
              hit_limit=CASE WHEN $7 THEN EXCLUDED.hit_limit ELSE s.hit_limit END,
              limit_reason=EXCLUDED.limit_reason,synced_at=now(),last_error=NULL
        """, account_key,chat_id,cursor,complete,
            reason in {"max_pages","requested_limit","no_progress","since_boundary"},reason,
            backfill,head,boundary,finished)


async def _run_cache_sync(job, config=None, dry_run=False, extra_env=None):
    """Основной sync пишет только tg_map под tg_map_rw; старый public-путь остаётся при cache_enabled=false."""
    config = config or LazgramConfig.load()
    config.validate()
    summary = SyncSummary(account_id=job.account_id,dry_run=dry_run)
    pool = await asyncpg.create_pool(host=os.environ.get("TG_ARCHIVE_DB_HOST","localhost"),
        port=int(os.environ.get("TG_ARCHIVE_DB_PORT","5432")),
        database=os.environ.get("TG_ARCHIVE_DB_NAME","telegram_summarizer"),
        user="tg_map_rw",password=os.environ.get("TG_MAP_RW_PASSWORD"),
        passfile=os.environ.get("PGPASSFILE"),min_size=1,max_size=2,
        server_settings={"statement_timeout":"10000"})
    try:
        async with pool.acquire() as lock:
            account=await lock.fetchrow("SELECT archive_account_id,lazgram_account FROM tg_map.account WHERE account_key=$1",job.account_key)
            if not account or account["archive_account_id"] != job.account_id or account["lazgram_account"] != config.account:
                raise ValueError("account_key/account_id/LazGram profile не соответствуют tg_map.account")
            locked=await lock.fetchval("SELECT pg_try_advisory_lock(hashtext($1))","tg-archive:"+job.account_key)
            if not locked:
                raise RuntimeError("Другой sync этого аккаунта уже работает")
            started_at = datetime.datetime.now(datetime.timezone.utc)
            run_id = None
            active_chat = None
            status, error = "failed", None
            try:
                if not dry_run:
                    run_id = await lock.fetchval("""INSERT INTO tg_map.sync_run(source,started_at,status)
                        VALUES('lazgram_sync',$1,'running') RETURNING id""",started_at)
                async with LazgramClient(config,extra_env=extra_env) as client:
                    for target in job.chats:
                        active_chat = target.chat_id
                        result=ChatSyncResult(target.chat_id,target.label())
                        summary.results.append(result)
                        try:
                            state=await lock.fetchrow("SELECT * FROM tg_map.chat_sync_state WHERE account_key=$1 AND chat_id=$2",job.account_key,target.chat_id) if target.chat_id is not None else None
                            meta=await lock.fetchrow("SELECT chat_id AS id,chat_type AS type,title_live AS title,username FROM tg_map.chat WHERE account_key=$1 AND chat_id=$2",job.account_key,target.chat_id) if target.chat_id is not None else None
                            incremental_pending = state is not None and state.get("incremental_cursor") is not None
                            backfilling = not incremental_pending and (job.backfill or not state or state.get("sync_head_id") is None or (
                                state.get("backfill_started",False) and state.get("limit_reason") in {"checkpoint","max_pages","requested_limit"}))
                            resuming = incremental_pending or (backfilling and state and state.get("backfill_started",False))
                            head = state.get("pending_head_id") if resuming else None
                            boundary = (state.get("incremental_boundary_id") if incremental_pending else state.get("sync_head_id")) if state and not backfilling else None
                            cursor = state["incremental_cursor"] if incremental_pending else (state["resume_from_message_id"] if resuming else None)
                            async def write_page(chat_id,messages,cursor):
                                nonlocal head
                                if head is None and messages:
                                    head=max(m["id"] for m in messages)
                                result.chat_id=chat_id
                                result.messages_fetched += len(messages)
                                result.pages_fetched += 1
                                if dry_run:
                                    return
                                chat=dict(meta) if meta else {"id":chat_id}
                                await _write_to_tg_map(pool,job.account_key,chat,messages,chat_id)
                                result.messages_written += len(messages)
                                # A crash between data commit and checkpoint only replays one idempotent page.
                                await _save_sync_state(pool,job.account_key,chat_id,cursor,reason="checkpoint",backfill=backfilling,head=head,boundary=boundary)
                            data=await read_history(client,target.chat_id,target.username,
                                limit=job.max_pages*100,max_pages=job.max_pages,since=_to_epoch(target.since),
                                from_message_id=cursor, stop_id=boundary,
                                on_page=write_page)
                            result.chat_id=data["chatId"]
                            result.messages_fetched=len(data["messages"])
                            result.pages_fetched=data["pages"]
                            result.hit_max_pages=data["limit_reason"] in {"max_pages","requested_limit"}
                            if not dry_run and result.chat_id is not None:
                                await _save_sync_state(pool,job.account_key,result.chat_id,data["cursor"],
                                    complete=data["complete"],reason=data["limit_reason"],backfill=backfilling,head=head,boundary=boundary)
                            logger.info("chat_sync chat_id=%s rows=%s pages=%s reason=%s",result.chat_id,result.messages_fetched,result.pages_fetched,data["limit_reason"])
                            active_chat = None
                        except Exception as exc:
                            result.error=str(exc)
                            logger.warning("chat_sync_failed chat_id=%s error_type=%s",target.chat_id,type(exc).__name__)
                            if not dry_run and result.chat_id is not None:
                                await pool.execute("""INSERT INTO tg_map.chat_sync_state(account_key,chat_id,last_error)
                                    VALUES($1,$2,$3) ON CONFLICT(account_key,chat_id)
                                    DO UPDATE SET last_error=EXCLUDED.last_error""",job.account_key,result.chat_id,type(exc).__name__)
                            break
                failed=any(r.error for r in summary.results)
                status = "partial" if failed else "success"
                error = "Ошибка одного или нескольких чатов" if failed else None
            except BaseException as exc:
                status = "interrupted" if isinstance(exc,(asyncio.CancelledError,KeyboardInterrupt)) else "failed"
                error = type(exc).__name__
                raise
            finally:
                try:
                    if run_id is not None:
                        if status == "interrupted" and active_chat is not None:
                            await lock.execute("""INSERT INTO tg_map.chat_sync_state(account_key,chat_id,last_error)
                                VALUES($1,$2,$3) ON CONFLICT(account_key,chat_id)
                                DO UPDATE SET last_error=EXCLUDED.last_error""",job.account_key,active_chat,error)
                        await lock.execute("""UPDATE tg_map.sync_run SET finished_at=now(),rows_seen=$2,
                            rows_written=$3,status=$4,error=$5 WHERE id=$1""",run_id,summary.total_messages,
                            sum(r.messages_written for r in summary.results),status,error)
                finally:
                    await lock.execute("SELECT pg_advisory_unlock(hashtext($1))","tg-archive:"+job.account_key)
    finally:
        await pool.close()
    return summary
