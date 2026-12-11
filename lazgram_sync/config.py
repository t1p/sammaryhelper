"""Конфигурация синка: как запускать lazgram-mcp.mjs, и что синхронизировать.

Управление кэшем:
- LAZGRAM_CACHE_ENABLED (true|false|1|0): включить/выключить запись в tg_map.message_cache.
  По умолчанию true. Если false, lazgram_sync пишет только в public.dialogs/messages (старое поведение).
"""

from __future__ import annotations

import datetime
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from utils.cache_flags import parse_lazgram_cache_enabled


@dataclass
class LazgramConfig:
    """Как достучаться до LazGram MCP-сервера (stdio)."""

    node_bin: str = "node"
    mcp_script: str = ""
    account: str = ""
    initiator: str = "sammaryhelper-sync"
    timeout_ms: int = 30000

    @classmethod
    def load(cls, cli_overrides: Optional[dict] = None) -> "LazgramConfig":
        defaults = cls()
        cli_overrides = cli_overrides or {}

        def pick(cli_key: str, env_var: str, default: Any, cast=str) -> Any:
            if cli_overrides.get(cli_key) is not None:
                return cast(cli_overrides[cli_key])
            if env_var in os.environ:
                return cast(os.environ[env_var])
            return default

        return cls(
            node_bin=pick("node_bin", "LAZGRAM_SYNC_NODE_BIN", defaults.node_bin),
            mcp_script=pick("mcp_script", "LAZGRAM_SYNC_MCP_SCRIPT", defaults.mcp_script),
            account=pick("account", "LAZGRAM_SYNC_ACCOUNT", defaults.account),
            initiator=pick("initiator", "LAZGRAM_SYNC_INITIATOR", defaults.initiator),
            timeout_ms=pick("timeout_ms", "LAZGRAM_SYNC_TIMEOUT_MS", defaults.timeout_ms, int),
        )

    def validate(self) -> None:
        missing = []
        if not self.mcp_script:
            missing.append("LAZGRAM_SYNC_MCP_SCRIPT (путь до src/interface/mcp/lazgram-mcp.mjs)")
        if not self.account:
            missing.append("LAZGRAM_SYNC_ACCOUNT (id аккаунта LazGram, напр. 'prod')")
        if missing:
            raise ValueError("Не заданы обязательные настройки LazGram: " + ", ".join(missing))


@dataclass
class ChatTarget:
    chat_id: Optional[int] = None
    username: Optional[str] = None
    since: Optional[datetime.datetime] = None

    def label(self) -> str:
        return f"chat_id={self.chat_id}" if self.chat_id is not None else f"@{self.username}"


@dataclass
class SyncJobConfig:
    """Что синхронизировать — из JSON-файла конфига (см. chats.example.json)."""

    account_id: str
    since: Optional[datetime.datetime]
    chats: list[ChatTarget] = field(default_factory=list)
    backfill: bool = False
    max_pages: int = 200
    cache_enabled: bool = True  # Читается из LAZGRAM_CACHE_ENABLED
    account_key: str = "igor"  # Ключ аккаунта для tg_map (default: "igor")

    @classmethod
    def load_file(cls, path: str) -> "SyncJobConfig":
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        return cls.from_dict(raw)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "SyncJobConfig":
        if not isinstance(raw, dict):
            raise ValueError("Конфиг синка должен быть JSON-объектом")
        account_id = raw.get("account_id")
        if not account_id:
            raise ValueError(
                "В конфиге синка обязателен 'account_id' — тот же account_id, "
                "что уже используется в архиве Postgres для этого Telegram-аккаунта "
                "(см. list_accounts у mcp_archive_server или SELECT DISTINCT account_id FROM dialogs)."
            )

        max_pages = int(raw.get("max_pages", 200))
        if not 1 <= max_pages <= 10000:
            raise ValueError("max_pages должен быть от 1 до 10000")
        default_since = _parse_dt(raw.get("since"))
        chats = []
        for entry in raw.get("chats", []):
            if not isinstance(entry, dict):
                raise ValueError("Чат должен быть JSON-объектом")
            if (entry.get("chat_id") is None) == (not entry.get("username")):
                raise ValueError("Для чата нужен ровно один chat_id или username")
            if entry.get("chat_id") is not None and (isinstance(entry["chat_id"], bool) or not isinstance(entry["chat_id"], int)):
                raise ValueError("chat_id должен быть целым числом")
            chats.append(
                ChatTarget(
                    chat_id=entry.get("chat_id"),
                    username=entry.get("username"),
                    since=_parse_dt(entry.get("since")) or default_since,
                )
            )
        if not chats:
            raise ValueError("В конфиге синка список 'chats' пуст — синхронизировать нечего.")

        # Читаем флаг кэша из окружения
        cache_enabled = parse_lazgram_cache_enabled(os.environ.get("LAZGRAM_CACHE_ENABLED"))

        return cls(
            account_id=str(account_id),
            since=default_since,
            chats=chats,
            max_pages=max_pages,
            account_key=str(raw.get("account_key", "igor")),
            cache_enabled=cache_enabled,
        )


def _parse_dt(value: Any) -> Optional[datetime.datetime]:
    if not value:
        return None
    if isinstance(value, datetime.datetime):
        return value
    return datetime.datetime.fromisoformat(str(value))


def _allowlist():
    path = os.environ.get("TG_ARCHIVE_CHATS_FILE", str(Path(__file__).with_name("chats.json")))
    try:
        return SyncJobConfig.load_file(path)
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError("allowlist_unavailable: chats.json недоступен или некорректен") from exc


def require_allowed_chat(chat_id, account_id=None, account_key=None):
    allowed = _allowlist()
    if isinstance(chat_id, bool) or not isinstance(chat_id, int) or chat_id not in {c.chat_id for c in allowed.chats}:
        raise ValueError("chat_not_allowed: chat_id отсутствует в chats.json")
    if (account_id is not None and account_id != allowed.account_id) or (account_key is not None and account_key != allowed.account_key):
        raise ValueError("account_not_allowed: аккаунт не соответствует chats.json")


def require_allowed_job(job):
    allowed = _allowlist()
    targets = {(c.chat_id, c.username) for c in allowed.chats}
    if job.account_id != allowed.account_id or job.account_key != allowed.account_key:
        raise ValueError("account_not_allowed: аккаунт не соответствует chats.json")
    if not job.chats or any((c.chat_id, c.username) not in targets for c in job.chats):
        raise ValueError("chat_not_allowed: чат отсутствует в chats.json")
