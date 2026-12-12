"""Доступ к архивной базе Sammaryhelper (PostgreSQL).

Схема (см. Sammaryhelper/db_handler.py) создаётся и заполняется самим
приложением Sammaryhelper — этот модуль её не меняет (только SELECT).
Единственное исключение — on-demand запись в tg_map.message_cache
(роль tg_map_rw) при LazGram live-fallback на MISS, см. _write_to_cache().
"""

from __future__ import annotations

import asyncio
import datetime
import math
import importlib.util
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import asyncpg

from lazgram_sync.config import LazgramConfig, require_allowed_chat
from lazgram_sync.lazgram_client import LazgramClient, LazgramError
from lazgram_sync.mapping import build_tg_map_message
from lazgram_sync.history import read_history
from utils.cache_flags import parse_lazgram_cache_enabled

DEFAULT_DB_ENV_FILE = Path.home() / ".config" / "tg-archive" / "db.env"

logger = logging.getLogger(__name__)


def _read_db_env_file(path: Path) -> dict[str, str]:
    """Читает простой файл вида KEY=VALUE (без экспортов, без кавычек-магии).
    Не падает, если файла нет — это резервный источник пароля, не обязательный."""
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


def parse_accounts(env_value: Optional[str]) -> dict[str, str]:
    """Разбирает TG_ARCHIVE_ACCOUNTS="prod:79253010707,test:..." в словарь
    {lazgram_key: archive_account_id}. Пустая/отсутствующая переменная -> {}."""
    result: dict[str, str] = {}
    if not env_value:
        return result
    for pair in env_value.split(","):
        pair = pair.strip()
        if not pair:
            continue
        key, sep, archive_id = pair.partition(":")
        if not sep:
            raise ValueError(
                f"Некорректная запись в TG_ARCHIVE_ACCOUNTS: {pair!r} "
                "(ожидается 'lazgram_key:archive_account_id')"
            )
        result[key.strip()] = archive_id.strip()
    return result


def resolve_account_id(value: Optional[str], accounts: dict[str, str]) -> Optional[str]:
    """Переводит алиас аккаунта в нотации Lazgram (например "prod") в
    account_id архива. Числовой account_id пропускается как есть (это и
    есть раскодированное значение). Неизвестный нечисловой алиас — явная
    ошибка, а не пустой список (см. B3 задания)."""
    if not value:
        return None
    if value in accounts:
        return accounts[value]
    if value.isdigit() or value in accounts.values():
        return value
    raise ValueError(
        f"Неизвестный алиас аккаунта {value!r}. Известные: {sorted(accounts) or '(TG_ARCHIVE_ACCOUNTS не задан)'}"
    )

# Типы диалогов, которые Sammaryhelper пишет в столбец dialogs.type.
_TYPE_ALIASES = {
    "channel": "Канал",
    "канал": "Канал",
    "group": "Чат",
    "chat": "Чат",
    "чат": "Чат",
    "group_chat": "Чат",
    "private": "Личка",
    "dm": "Личка",
    "личка": "Личка",
}


def normalize_chat_type(chat_type: Optional[str]) -> Optional[str]:
    """Приводит удобный для агента тип чата ("channel"/"group"/"private" и
    их русские аналоги) к значению, реально хранящемуся в БД."""
    if not chat_type:
        return None
    return _TYPE_ALIASES.get(chat_type.strip().lower(), chat_type)


@dataclass
class ArchiveConfig:
    host: str = "localhost"
    port: int = 5432
    database: str = "telegram_summarizer"
    user: str = "tg_archive_ro"
    password: str = ""
    accounts: dict[str, str] = None  # type: ignore[assignment]
    lazgram_cache_enabled: bool = True
    cache_ttl_seconds: float = 3600

    def __post_init__(self):
        if not math.isfinite(self.cache_ttl_seconds) or self.cache_ttl_seconds < 0:
            raise ValueError("TG_ARCHIVE_CACHE_TTL_SECONDS должен быть конечным числом >= 0")

    @classmethod
    def load(cls) -> "ArchiveConfig":
        """Строит конфиг подключения.

        Приоритет:
        1. Переменные окружения TG_ARCHIVE_DB_* (рекомендуемый способ для
           отдельно запускаемого MCP-сервера).
        2. Файл конфигурации Sammaryhelper (Sammaryhelper/configs/<name>.py
           с переменной db_settings), путь к которому задан в
           TG_ARCHIVE_DB_CONFIG_FILE — удобно, если сервер разворачивается
           на той же машине (x200), где уже настроен сам Sammaryhelper.
        3. Значения по умолчанию (без пароля и без user=postgres —
           read-only роль обязана быть указана явно, никакого суперюзерского
           дефолта тут быть не должно).

        Пароль отдельно: TG_ARCHIVE_DB_PASSWORD, иначе ~/.config/tg-archive/db.env
        (TG_ARCHIVE_DB_PASSWORD=...), иначе файл конфигурации Sammaryhelper.
        """
        defaults = cls(accounts={})

        config_file = os.environ.get("TG_ARCHIVE_DB_CONFIG_FILE")
        file_settings: dict[str, Any] = {}
        if config_file and os.path.exists(config_file):
            spec = importlib.util.spec_from_file_location("sammaryhelper_db_config", config_file)
            module = importlib.util.module_from_spec(spec)
            assert spec.loader is not None
            spec.loader.exec_module(module)
            file_settings = getattr(module, "db_settings", {}) or {}

        def pick(env_var: str, file_key: str, default: Any) -> Any:
            if env_var in os.environ:
                return os.environ[env_var]
            return file_settings.get(file_key, default)

        db_env_file = _read_db_env_file(DEFAULT_DB_ENV_FILE)
        password = (
            os.environ.get("TG_ARCHIVE_DB_PASSWORD")
            or db_env_file.get("TG_ARCHIVE_DB_PASSWORD")
            or file_settings.get("password")
        )
        if not password:
            raise RuntimeError(
                "Пароль read-only роли не найден: задайте TG_ARCHIVE_DB_PASSWORD, "
                f"или положите его в {DEFAULT_DB_ENV_FILE}, или в конфиг Sammaryhelper."
            )

        lazgram_cache_enabled = parse_lazgram_cache_enabled(
            os.environ.get("LAZGRAM_CACHE_ENABLED")
        )

        return cls(
            host=str(pick("TG_ARCHIVE_DB_HOST", "host", defaults.host)),
            port=int(pick("TG_ARCHIVE_DB_PORT", "port", defaults.port)),
            database=str(pick("TG_ARCHIVE_DB_NAME", "database", defaults.database)),
            user=str(pick("TG_ARCHIVE_DB_USER", "user", defaults.user)),
            password=password,
            accounts=parse_accounts(os.environ.get("TG_ARCHIVE_ACCOUNTS")),
            lazgram_cache_enabled=lazgram_cache_enabled,
            cache_ttl_seconds=float(os.environ.get("TG_ARCHIVE_CACHE_TTL_SECONDS", "3600")),
        )


class ArchiveDB:
    """Read-only обёртка над архивной БД Sammaryhelper."""

    def __init__(self, config: Optional[ArchiveConfig] = None):
        self.config = config or ArchiveConfig.load()
        self.pool: Optional[asyncpg.Pool] = None

    async def connect(self) -> None:
        self.pool = await asyncpg.create_pool(
            host=self.config.host,
            port=self.config.port,
            database=self.config.database,
            user=self.config.user,
            password=self.config.password,
            min_size=1,
            max_size=5,
        )
        async with self.pool.acquire() as conn:
            ro = await conn.fetchval("SHOW default_transaction_read_only")
        if ro != "on":
            logger.warning(
                "default_transaction_read_only=%s: сервер запущен не под read-only ролью "
                "(ожидалась tg_archive_ro). Продолжаю в read-only режиме на уровне кода, "
                "но физической защиты от записи на уровне БД нет.",
                ro,
            )

    async def close(self) -> None:
        if self.pool is not None:
            await self.pool.close()
            self.pool = None

    async def list_accounts(self) -> list[dict[str, Any]]:
        query = """
            SELECT account_id,
                   COUNT(*) AS dialogs_count,
                   MAX(updated_at) AS last_synced
            FROM dialogs
            GROUP BY account_id
            ORDER BY dialogs_count DESC
        """
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(query)
        return [dict(r) for r in rows]

    async def search_dialogs(
        self,
        query: Optional[str],
        chat_type: Optional[str] = None,
        account_id: Optional[str] = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        conditions = []
        params: list[Any] = []

        if query:
            params.append(f"%{query}%")
            conditions.append(f"name ILIKE ${len(params)}")
        if chat_type:
            params.append(normalize_chat_type(chat_type))
            conditions.append(f"type = ${len(params)}")
        if account_id:
            params.append(account_id)
            conditions.append(f"account_id = ${len(params)}")

        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        params.append(limit)
        sql = f"""
            SELECT id, name, type, folder_id, account_id, updated_at
            FROM dialogs
            {where}
            ORDER BY updated_at DESC
            LIMIT ${len(params)}
        """
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)
        return [dict(r) for r in rows]

    async def list_dialogs(
        self,
        chat_type: Optional[str] = None,
        account_id: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        conditions = []
        params: list[Any] = []

        if chat_type:
            params.append(normalize_chat_type(chat_type))
            conditions.append(f"type = ${len(params)}")
        if account_id:
            params.append(account_id)
            conditions.append(f"account_id = ${len(params)}")

        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        params.extend([limit, offset])
        sql = f"""
            SELECT id, name, type, folder_id, account_id, updated_at
            FROM dialogs
            {where}
            ORDER BY name
            LIMIT ${len(params) - 1} OFFSET ${len(params)}
        """
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)
        return [dict(r) for r in rows]

    async def get_dialog(
        self,
        dialog_id: Optional[int] = None,
        name: Optional[str] = None,
        account_id: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        conditions = []
        params: list[Any] = []

        if dialog_id is not None:
            params.append(dialog_id)
            conditions.append(f"id = ${len(params)}")
        elif name:
            params.append(f"%{name}%")
            conditions.append(f"name ILIKE ${len(params)}")
        else:
            return None

        if account_id:
            params.append(account_id)
            conditions.append(f"account_id = ${len(params)}")

        sql = f"""
            SELECT id, name, type, folder_id, account_id, data, created_at, updated_at
            FROM dialogs
            WHERE {' AND '.join(conditions)}
            ORDER BY updated_at DESC
            LIMIT 1
        """
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(sql, *params)
        return dict(row) if row else None

    async def get_message_stats_for_dialog(self, dialog_id: int, account_id: Optional[str] = None) -> dict[str, Any]:
        conditions = ["dialog_id = $1"]
        params: list[Any] = [dialog_id]
        if account_id:
            params.append(account_id)
            conditions.append(f"account_id = ${len(params)}")
        sql = f"""
            SELECT COUNT(*) AS messages_count, MIN(date) AS oldest, MAX(date) AS newest
            FROM messages
            WHERE {' AND '.join(conditions)}
        """
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow(sql, *params)
        return dict(row) if row else {"messages_count": 0, "oldest": None, "newest": None}

    def freshness(self, cached_at, source="cache", reason=None):
        now = datetime.datetime.now(datetime.timezone.utc)
        if cached_at is not None and cached_at.tzinfo is None:
            cached_at = cached_at.replace(tzinfo=datetime.timezone.utc)
        age = max(0, (now - cached_at).total_seconds()) if cached_at else None
        stale = source != "live" and (age is None or age >= self.config.cache_ttl_seconds)
        result = {"source": source, "cached_at": cached_at.isoformat() if cached_at else None,
                  "age_seconds": age, "ttl_seconds": self.config.cache_ttl_seconds,
                  "stale": stale, "confidence": "low" if stale else "high"}
        if reason:
            result["reason"] = reason
        return result

    async def get_cached_messages(self, chat_id: int, limit: int = 20,
                                  account_id: Optional[str] = None) -> dict[str, Any]:
        if not self.config.lazgram_cache_enabled:
            return {"has_cached": False, "messages": []}
        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT m.message_id, m.chat_id, m.sender_id, m.text, m.sent_at,
                       m.raw_json, m.cached_at
                FROM tg_map.message_cache m
                JOIN tg_map.account a ON a.account_key = m.account_key
                WHERE m.chat_id = $1
                  AND (($3::text IS NOT NULL AND a.archive_account_id = $3)
                    OR ($3::text IS NULL AND m.account_key = $4))
                ORDER BY m.sent_at DESC, m.message_id DESC LIMIT $2
            """, chat_id, limit, account_id,
                os.environ.get("TG_ARCHIVE_CACHE_ACCOUNT_KEY", "igor"))
        timestamps = [r["cached_at"] for r in rows if r.get("cached_at")]
        return {"has_cached": bool(rows), "messages": [dict(r) for r in rows],
                "cached_at": min(timestamps) if timestamps else None}

    async def get_sync_state(self, chat_id, account_id=None):
        async with self.pool.acquire() as conn:
            row = await conn.fetchrow("""
                SELECT s.* FROM tg_map.chat_sync_state s
                JOIN tg_map.account a USING (account_key)
                WHERE s.chat_id=$1 AND (($2::text IS NOT NULL AND a.archive_account_id=$2)
                  OR ($2::text IS NULL AND s.account_key=$3))
            """, chat_id, account_id, os.environ.get("TG_ARCHIVE_CACHE_ACCOUNT_KEY", "igor"))
        return dict(row) if row else {}

    async def get_recent_messages(self, dialog_id: int, account_id: Optional[str] = None,
                                  limit: int = 20) -> dict[str, Any]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise ValueError("limit должен быть целым числом от 1 до 1000")
        cached = await self.get_cached_messages(dialog_id, limit, account_id)
        freshness = self.freshness(cached.get("cached_at"))
        state = await self.get_sync_state(dialog_id, account_id) if cached["has_cached"] and len(cached["messages"]) < limit else {}
        incomplete = len(cached["messages"]) < limit and not state.get("is_complete", False)
        if cached["has_cached"] and not freshness["stale"] and not incomplete:
            return {"coverage": "cached", "source": "cache", "messages": cached["messages"],
                    "cached_at": cached["cached_at"], "_freshness": freshness, "sync_state": state}

        error = None
        if self.config.lazgram_cache_enabled:
            live = await self._try_lazgram_fallback(dialog_id, limit, account_id=account_id)
            if live is not None and not live.get("error"):
                return live
            error = live.get("error") if live else "LazGram недоступен"
        if cached["has_cached"]:
            return {"coverage": "cached", "source": "cache", "messages": cached["messages"],
                    "cached_at": cached.get("cached_at"), "stale": freshness["stale"], "incomplete": incomplete,
                    "sync_state": state, "reason": error,
                    "_freshness": self.freshness(cached.get("cached_at"), reason=error)}

        async with self.pool.acquire() as conn:
            rows = await conn.fetch("""
                SELECT id, sender_id, sender_name, text, date FROM public.messages
                WHERE dialog_id = $1 AND ($2::text IS NULL OR account_id = $2)
                ORDER BY date DESC, id DESC LIMIT $3
            """, dialog_id, account_id, limit)
        result = {"coverage": "archive" if rows else "none", "source": "archive",
                  "messages": [dict(r) for r in rows],
                  "hint": "Архивный снапшот; свежесть сообщений не подтверждена",
                  "_freshness": self.freshness(None, "archive", error)}
        if error:
            result["reason"] = error
        return result

    async def resolve_chat(
        self,
        query: str,
        account_id: str,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Порядок разрешения: числовой id -> username -> точный lower(alias)
        из tg_map.chat_alias -> ILIKE по title_live/title_archive.
        Останавливается на первом шаге, давшем хоть один результат."""
        async with self.pool.acquire() as conn:
            query_stripped = query.strip()

            # 1. числовой id
            try:
                chat_id = int(query_stripped)
            except ValueError:
                chat_id = None
            if chat_id is not None:
                rows = await conn.fetch(
                    """
                    SELECT v.* FROM tg_map.v_chat v
                    JOIN tg_map.account a ON a.account_key = v.account_key
                    WHERE a.archive_account_id = $1 AND v.chat_id = $2
                    """,
                    account_id,
                    chat_id,
                )
                if rows:
                    return self._chat_candidates(rows, "id")

            # 2. username (точное совпадение, без учёта регистра и "@")
            username = query_stripped.lstrip("@")
            rows = await conn.fetch(
                """
                SELECT v.* FROM tg_map.v_chat v
                JOIN tg_map.account a ON a.account_key = v.account_key
                WHERE a.archive_account_id = $1 AND lower(v.username) = lower($2)
                """,
                account_id,
                username,
            )
            if rows:
                return self._chat_candidates(rows, "username")

            # 3. точный алиас (историческое или текущее название целиком)
            rows = await conn.fetch(
                """
                SELECT v.* FROM tg_map.v_chat v
                JOIN tg_map.account a ON a.account_key = v.account_key
                JOIN tg_map.chat_alias al
                     ON al.account_key = v.account_key AND al.chat_id = v.chat_id
                WHERE a.archive_account_id = $1 AND lower(al.alias) = lower($2)
                """,
                account_id,
                query_stripped,
            )
            if rows:
                return self._chat_candidates(rows, "alias_exact")

            # 4. частичное совпадение по названию (архивному или текущему)
            rows = await conn.fetch(
                """
                SELECT v.* FROM tg_map.v_chat v
                JOIN tg_map.account a ON a.account_key = v.account_key
                WHERE a.archive_account_id = $1
                  AND (v.title_live ILIKE $2 OR v.title_archive ILIKE $2)
                LIMIT $3
                """,
                account_id,
                f"%{query_stripped}%",
                limit,
            )
            return self._chat_candidates(rows, "title_ilike")

    def _chat_candidates(self, rows: list[Any], match_kind: str) -> list[dict[str, Any]]:
        candidates = [{**dict(r), "match_kind": match_kind,
                       "_freshness": self.freshness(r.get("last_seen"), "cache"),
                       "title_confidence": "low" if not r.get("title_live") else "cached"}
                      for r in rows]
        for candidate in candidates:
            if candidate["_freshness"]["stale"]:
                candidate["_freshness"]["reason"] = "metadata_refresh_unavailable"
        if len(candidates) == 1:
            candidates[0]["unambiguous"] = True
        return candidates

    async def search_messages(
        self,
        query: str,
        dialog_id: Optional[int] = None,
        account_id: Optional[str] = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        conditions = ["m.text ILIKE $1"]
        params: list[Any] = [f"%{query}%"]
        if dialog_id is not None:
            params.append(dialog_id)
            conditions.append(f"m.dialog_id = ${len(params)}")
        if account_id:
            params.append(account_id)
            conditions.append(f"m.account_id = ${len(params)}")
        params.append(limit)
        sql = f"""
            SELECT m.id, m.dialog_id, d.name AS dialog_name, m.sender_id,
                   m.sender_name, m.text, m.date
            FROM messages m
            LEFT JOIN dialogs d ON d.id = m.dialog_id AND d.account_id = m.account_id
            WHERE {' AND '.join(conditions)}
            ORDER BY m.date DESC
            LIMIT ${len(params)}
        """
        async with self.pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)
        return [dict(r) for r in rows]

    async def _try_lazgram_fallback(self, chat_id: int, limit: int = 20,
                                     account_id: Optional[str] = None) -> dict[str, Any]:
        try:
            account_key = os.environ.get("TG_ARCHIVE_CACHE_ACCOUNT_KEY", "igor")
            require_allowed_chat(chat_id, account_id, account_key if account_id is None else None)
            async with self.pool.acquire() as conn:
                account = await conn.fetchrow("""
                    SELECT account_key, archive_account_id, lazgram_account FROM tg_map.account
                    WHERE ($1::text IS NOT NULL AND archive_account_id=$1)
                       OR ($1::text IS NULL AND account_key=$2)
                """, account_id, account_key)
            if not account or not account["lazgram_account"]:
                return {"error": "account_mapping_missing"}
            account_key, profile = account["account_key"], account["lazgram_account"]
            require_allowed_chat(chat_id, account["archive_account_id"], account_key)
            configured_profile = os.environ.get("LAZGRAM_PROFILE")
            if configured_profile is not None and configured_profile != profile:
                return {"error": "profile_mapping_mismatch"}
            config = LazgramConfig.load(cli_overrides={"account": profile})
            config.validate()
            timeout = float(os.environ.get("LAZGRAM_FALLBACK_TIMEOUT_S", "15"))
            if not math.isfinite(timeout) or timeout <= 0:
                raise ValueError("LAZGRAM_FALLBACK_TIMEOUT_S должен быть > 0")
            data = await asyncio.wait_for(self._fetch_lazgram_history(config, chat_id, limit), timeout)
            if data.get("chatId", chat_id) != chat_id:
                raise ValueError("LazGram вернул другой chatId")
            messages = [build_tg_map_message(m, chat_id, account_key) for m in data.get("messages", [])][:limit]
            written = True
            write_error = None
            try:
                await self._write_to_cache(messages, state=data, chat_id=chat_id, account_key=account_key)
            except Exception as exc:
                written = False
                write_error = type(exc).__name__
                logger.warning("cache_write_failed chat_id=%s error_type=%s", chat_id, write_error)
            now = datetime.datetime.now(datetime.timezone.utc)
            result = {"coverage": "cached" if messages else "none", "source": "live",
                      "cached_at": now if written and messages else None,
                      "cache_written": written, "sync_state": {k: data.get(k) for k in ("complete", "limit_reason", "cursor", "pages")},
                      "messages": [{"id": m["message_id"], "sender_id": m["sender_id"],
                                    "sender_name": str(m["sender_id"]), "text": m["text"],
                                    "date": m["sent_at"]} for m in messages],
                      "_freshness": self.freshness(now, "live")}
            if write_error:
                result["cache_write_error"] = write_error
            return result
        except asyncio.TimeoutError:
            return {"error": "LazGram timeout"}
        except ValueError as exc:
            return {"error": str(exc)}
        except LazgramError as exc:
            # LazGram error is read-only protocol status; never log message bodies.
            return {"error": str(exc)}
        except Exception as exc:
            logger.warning("live_read_failed chat_id=%s error_type=%s", chat_id, type(exc).__name__)
            return {"error": type(exc).__name__}

    @staticmethod
    async def _fetch_lazgram_history(
        lazgram_config: LazgramConfig,
        chat_id: int,
        limit: int,
    ) -> dict[str, Any]:
        """Отдельная корутина, чтобы `asyncio.wait_for` мог прервать весь
        жизненный цикл клиента (subprocess start + handshake + tools/call),
        а не только сам вызов tools/call."""
        async with LazgramClient(lazgram_config) as client:
            return await read_history(client, chat_id, limit=limit, max_pages=100)

    async def _write_to_cache(self, messages: list[dict[str, Any]], *, state=None, chat_id=None, account_key="igor") -> None:
        """Пишет сообщения в tg_map.message_cache. Используется отдельное соединение (не пул).

        Параметры подготовлены функцией build_tg_map_message и готовы к прямой вставке.
        """
        if not messages and state is None:
            return

        # Создаём отдельное соединение для записи (не из пула)
        conn = None
        try:
            conn = await asyncpg.connect(
                host=self.config.host,
                port=self.config.port,
                database=self.config.database,
                user="tg_map_rw",  # Роль с правами на запись
                password=self._get_write_password(),
                passfile=os.environ.get("PGPASSFILE"),
                timeout=30,
            )

            # ON CONFLICT DO UPDATE для идемпотентности — тот же паттерн, что
            # и batch-синк (lazgram_sync/sync.py): повторная live-выгрузка
            # того же сообщения обновляет text/sender_id/raw_json и cached_at
            # вместо молчаливого игнорирования (DO NOTHING скрыл бы правки
            # сообщения, сделанные в Telegram между вызовами).
            insert_sql = """
                INSERT INTO tg_map.message_cache
                    (account_key, chat_id, message_id, sender_id, text, sent_at, raw_json, cached_at)
                VALUES ($1, $2, $3, $4, $5, $6, $7, now())
                ON CONFLICT (account_key, chat_id, message_id) DO UPDATE
                SET text = EXCLUDED.text,
                    sender_id = EXCLUDED.sender_id,
                    raw_json = EXCLUDED.raw_json,
                    sent_at = EXCLUDED.sent_at,
                    cached_at = now()
            """

            async with conn.transaction():
                if state is not None:
                    await conn.execute("""
                        INSERT INTO tg_map.chat(account_key,chat_id,source,is_live)
                        VALUES($1,$2,'lazgram',true)
                        ON CONFLICT(account_key,chat_id) DO UPDATE SET is_live=true
                    """, account_key,chat_id)
                for msg in messages:
                    await conn.execute(
                    insert_sql,
                    msg["account_key"],
                    msg["chat_id"],
                    msg["message_id"],
                    msg["sender_id"],
                    msg["text"],
                    msg["sent_at"],
                    msg["raw_json"],
                )

                if state is not None:
                    await conn.execute("""
                        INSERT INTO tg_map.chat_sync_state
                          (account_key,chat_id,last_message_id,oldest_message_id,resume_from_message_id,
                           is_complete,hit_limit,limit_reason,synced_at,last_error,history_complete,sync_head_id)
                        SELECT $1,$2,max(message_id),min(message_id),$3,$4,$5,$6,now(),NULL,$4,
                          CASE WHEN $4 THEN max(message_id) END
                        FROM tg_map.message_cache WHERE account_key=$1 AND chat_id=$2
                        ON CONFLICT (account_key,chat_id) DO UPDATE SET
                          last_message_id=EXCLUDED.last_message_id,
                          oldest_message_id=EXCLUDED.oldest_message_id,
                          resume_from_message_id=COALESCE(tg_map.chat_sync_state.resume_from_message_id,EXCLUDED.resume_from_message_id),
                          history_complete=tg_map.chat_sync_state.history_complete OR EXCLUDED.history_complete,
                          sync_head_id=CASE WHEN EXCLUDED.is_complete THEN GREATEST(tg_map.chat_sync_state.sync_head_id,EXCLUDED.sync_head_id)
                            ELSE tg_map.chat_sync_state.sync_head_id END,
                          is_complete=EXCLUDED.is_complete OR (tg_map.chat_sync_state.is_complete
                            AND EXCLUDED.last_message_id <= tg_map.chat_sync_state.sync_head_id),
                          hit_limit=CASE WHEN EXCLUDED.is_complete THEN false
                            WHEN tg_map.chat_sync_state.backfill_started THEN tg_map.chat_sync_state.hit_limit ELSE EXCLUDED.hit_limit END,
                          limit_reason=CASE WHEN EXCLUDED.is_complete THEN NULL
                            WHEN tg_map.chat_sync_state.backfill_started THEN tg_map.chat_sync_state.limit_reason ELSE EXCLUDED.limit_reason END,
                          synced_at=now(),last_error=NULL
                    """, account_key,chat_id,state.get("cursor"),state.get("complete",False),
                        state.get("limit_reason") in {"max_pages","no_progress"}, state.get("limit_reason"))

            logger.info(f"Написано {len(messages)} сообщений в tg_map.message_cache")

        finally:
            if conn is not None:
                await conn.close()

    def _get_write_password(self) -> Optional[str]:
        # Native asyncpg handles PGPASSFILE, wildcard entries and escaped colons.
        return os.environ.get("TG_MAP_RW_PASSWORD")

    async def get_stats(self) -> dict[str, Any]:
        """Свежесть архива по живому кэшу (tg_map.message_cache) и журналу синка
        (tg_map.sync_run). Старый импорт (public.dialogs/messages) возвращается
        отдельным блоком historical_import и на «свежесть» не влияет."""
        async with self.pool.acquire() as conn:
            dialogs_by_type = await conn.fetch(
                "SELECT type, COUNT(*) AS count FROM dialogs GROUP BY type ORDER BY count DESC"
            )
            totals = await conn.fetchrow(
                """
                SELECT
                    (SELECT COUNT(*) FROM dialogs) AS dialogs_count,
                    (SELECT COUNT(*) FROM messages) AS messages_count,
                    (SELECT MAX(updated_at) FROM dialogs) AS dialogs_last_synced,
                    (SELECT MAX(date) FROM messages) AS newest_message_date,
                    (SELECT MIN(date) FROM messages) AS oldest_message_date
                """
            )
            cache = await conn.fetchrow(
                """
                SELECT COUNT(*) AS messages_count,
                       COUNT(DISTINCT (account_key, chat_id)) AS chats_count,
                       MAX(sent_at) AS newest_message_at,
                       MIN(sent_at) AS oldest_message_at,
                       MAX(cached_at) AS last_cached_at
                FROM tg_map.message_cache
                """
            )
            last_success = await self._fetch_sync_run(
                conn, "WHERE status = 'success' ORDER BY id DESC LIMIT 1"
            )
            last_run = await self._fetch_sync_run(conn, "ORDER BY id DESC LIMIT 1")
        return {
            "live_cache": {
                "source": "tg_map.message_cache",
                **dict(cache),
                "last_success_sync": last_success,
                "last_sync_run": last_run,
            },
            "historical_import": {
                "note": "исторический импорт (public.dialogs/messages), не обновляется синком",
                "dialogs_by_type": [dict(r) for r in dialogs_by_type],
                **dict(totals),
            },
        }

    @staticmethod
    async def _fetch_sync_run(conn, tail: str) -> Optional[dict[str, Any]]:
        """Строка tg_map.sync_run или None, если таблицы/прав нет: статистика не должна падать."""
        try:
            row = await conn.fetchrow(
                "SELECT id, source, status, started_at, finished_at, rows_seen, rows_written, error "
                f"FROM tg_map.sync_run {tail}"
            )
        except (asyncpg.InsufficientPrivilegeError, asyncpg.UndefinedTableError):
            return {"unavailable": True}
        return dict(row) if row else None
