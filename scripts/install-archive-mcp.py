#!/usr/bin/env python3
"""Регистрирует MCP-сервер tg-archive в клиентах на этой машине.

  scripts/install-archive-mcp.py
  scripts/install-archive-mcp.py --targets claude-desktop,claude-code --dry-run
  scripts/install-archive-mcp.py --uninstall

Идемпотентно: правит только ключ "tg-archive" в mcpServers, всё остальное
в файле сохраняется как есть. Перед изменением существующий файл
копируется в <файл>.bak-<timestamp>. --uninstall удаляет только ключ
"tg-archive", не трогая lazgram и прочее (образец: lazgram/scripts/install-mcp.mjs).

Пароль read-only роли в конфиги НЕ пишется — берётся из ~/.pgpass через
PGPASSFILE (asyncpg это поддерживает).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

SERVER_KEY = "tg-archive"

REPO_ROOT = Path(__file__).resolve().parent.parent

TARGETS: dict[str, list[Path]] = {
    "claude-desktop": [Path.home() / ".config" / "Claude" / "claude_desktop_config.json"],
    "claude-code": [Path.home() / ".claude.json"],
    "roo": [
        Path.home() / ".config" / app / "User" / "globalStorage"
        / "rooveterinaryinc.roo-cline" / "settings" / "mcp_settings.json"
        for app in ("Code", "Code - OSS", "VSCodium", "Cursor")
    ],
    "cursor": [Path.home() / ".cursor" / "mcp.json"],
    "codex": [Path.home() / ".codex" / "config.toml"],
}


def build_server_entry(*, repo_root: Path, python_bin: Path, accounts: str, profile: str = "prod", cache_key: str = "igor",
                       lazgram_script: str = "", pgpassfile: str = "", ttl: int = 3600) -> dict[str, Any]:
    return {
        "command": str(python_bin),
        "args": ["-m", "mcp_archive_server.server"],
        "env": {
            "PYTHONPATH": str(repo_root),
            "TG_ARCHIVE_CHATS_FILE": str(repo_root / "lazgram_sync/chats.json"),
            "TG_ARCHIVE_DB_HOST": "localhost",
            "TG_ARCHIVE_DB_PORT": "5432",
            "TG_ARCHIVE_DB_NAME": "telegram_summarizer",
            "TG_ARCHIVE_DB_USER": "tg_archive_ro",
            "TG_ARCHIVE_ACCOUNTS": accounts,
            "PGPASSFILE": pgpassfile or str(Path.home() / ".pgpass"),
            "LAZGRAM_CACHE_ENABLED": "true",
            "LAZGRAM_PROFILE": profile,
            "LAZGRAM_SYNC_ACCOUNT": profile,
            "TG_ARCHIVE_CACHE_ACCOUNT_KEY": cache_key,
            "TG_ARCHIVE_CACHE_TTL_SECONDS": str(ttl),
            "LAZGRAM_SYNC_NODE_BIN": shutil.which("node") or "/usr/bin/node",
            "LAZGRAM_SYNC_MCP_SCRIPT": lazgram_script or str(Path.home() / "dev/lazgram/src/interface/mcp/lazgram-mcp.mjs"),
            "LAZGRAM_SYNC_TIMEOUT_MS": "30000",
            "XDG_RUNTIME_DIR": os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"),
        },
    }


def merge_config(existing: Optional[dict[str, Any]], entry: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """Заменяет только запись SERVER_KEY; всё остальное в файле сохраняется."""
    config = dict(existing) if isinstance(existing, dict) else {}
    servers = dict(config.get("mcpServers")) if isinstance(config.get("mcpServers"), dict) else {}
    changed = servers.get(SERVER_KEY) != entry
    servers[SERVER_KEY] = entry
    config["mcpServers"] = servers
    return config, changed


def remove_from_config(existing: Optional[dict[str, Any]]) -> tuple[dict[str, Any], bool]:
    config = dict(existing) if isinstance(existing, dict) else {}
    servers = dict(config.get("mcpServers")) if isinstance(config.get("mcpServers"), dict) else {}
    if SERVER_KEY not in servers:
        return config, False
    del servers[SERVER_KEY]
    config["mcpServers"] = servers
    return config, True


def first_existing(candidates: list[Path]) -> Optional[Path]:
    for path in candidates:
        if path.exists():
            return path
    return None


def backup(path: Path) -> Path:
    ts = datetime.now().strftime("%Y-%m-%dT%H-%M-%S-%f")
    backup_path = path.with_name(f"{path.name}.bak-{ts}")
    shutil.copy2(path, backup_path)
    os.chmod(backup_path, 0o600)
    return backup_path


def write_target(
    name: str,
    candidates: list[Path],
    entry: dict[str, Any],
    *,
    dry_run: bool,
    create: bool,
    uninstall: bool,
) -> None:
    path = first_existing(candidates) or (candidates[0] if create else None)
    if path is None:
        print(f"  {name}: конфиг не найден (искал в {len(candidates)} местах); используйте --create")
        return

    toml = None
    if path.suffix == ".toml":
        import tomlkit as toml  # уже установлен на x200; сохраняет чужие секции/комментарии
    existing: Optional[dict[str, Any]] = None
    if path.exists():
        text = path.read_text(encoding="utf-8")
        existing = toml.parse(text) if toml else json.loads(text)
        if not isinstance(existing, dict):
            raise ValueError(f"{path}: конфиг должен быть объектом")
        container = "mcp_servers" if toml else "mcpServers"
        if container in existing and not isinstance(existing[container], dict):
            raise ValueError(f"{path}: {container} должен быть объектом")

    if toml:
        config = existing if existing is not None else toml.document()
        servers = config.get("mcp_servers", {})
        changed = SERVER_KEY in servers if uninstall else servers.get(SERVER_KEY) != entry
        if changed:
            if uninstall:
                del servers[SERVER_KEY]
            else:
                if "mcp_servers" not in config:
                    config["mcp_servers"] = toml.table()
                config["mcp_servers"][SERVER_KEY] = entry
    elif uninstall:
        config, changed = remove_from_config(existing)
    else:
        config, changed = merge_config(existing, entry)

    if not changed:
        print(f"  {name}: уже в нужном состоянии ({path})")
        return
    if dry_run:
        action = "удалил бы запись tg-archive из" if uninstall else "обновил бы"
        print(f"  {name}: {action} {path}")
        return

    path.parent.mkdir(parents=True, exist_ok=True)
    if existing is not None:
        backup_path = backup(path)
        print(f"  {name}: бэкап -> {backup_path}")

    content = toml.dumps(config) if toml else json.dumps(config, indent=2, ensure_ascii=False) + "\n"
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    action = "удалена запись tg-archive из" if uninstall else "обновлён"
    print(f"  {name}: {action} {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--targets", help="через запятую: " + ",".join(TARGETS))
    parser.add_argument("--accounts", default="prod:79253010707", help="TG_ARCHIVE_ACCOUNTS, по умолчанию prod:79253010707")
    parser.add_argument("--python-bin", default=str(REPO_ROOT / ".venv-archive-mcp" / "bin" / "python"))
    parser.add_argument("--lazgram-profile", default="prod")
    parser.add_argument("--cache-account-key", default="igor")
    parser.add_argument("--lazgram-script", default="")
    parser.add_argument("--pgpassfile", default="")
    parser.add_argument("--cache-ttl", type=int, default=3600)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--create", action="store_true", help="создавать конфиг, если файла нет")
    parser.add_argument("--uninstall", action="store_true", help="удалить только запись tg-archive")
    args = parser.parse_args()

    if args.cache_ttl <= 0:
        parser.error("--cache-ttl должен быть положительным")
    names = args.targets.split(",") if args.targets else list(TARGETS)
    for name in names:
        if name not in TARGETS:
            print(f"неизвестная цель: {name!r}; доступны: {', '.join(TARGETS)}", file=sys.stderr)
            sys.exit(1)

    entry = build_server_entry(
        repo_root=REPO_ROOT,
        python_bin=Path(args.python_bin),
        accounts=args.accounts,
        profile=args.lazgram_profile, cache_key=args.cache_account_key,
        lazgram_script=args.lazgram_script, pgpassfile=args.pgpassfile, ttl=args.cache_ttl,
    )

    action = "удаление" if args.uninstall else "регистрация"
    print(f"tg-archive MCP: {action}, targets={names}")
    for name in names:
        write_target(
            name,
            TARGETS[name],
            entry,
            dry_run=args.dry_run,
            create=args.create,
            uninstall=args.uninstall,
        )
    print("Конфиг прочтёт новый процесс клиента; перезапуск не выполнялся.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, ImportError) as error:
        print(f"Ошибка установки: {error}", file=sys.stderr)
        raise SystemExit(1)
