#!/usr/bin/env bash
# Воротный скрипт между фазами tg-archive-mcp (см. TASK-tg-archive-mcp.md §7.7).
# Красный результат = откат текущей фазы, а не переход к следующей.
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FAIL=0

section() { echo; echo "=== $1 ==="; }
ok()   { echo "  OK: $1"; }
bad()  { echo "  FAIL: $1"; FAIL=1; }
warn() { echo "  WARN: $1"; }

section "Роли"
for role in tg_archive_ro tg_map_rw; do
  exists=$(sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='$role'" 2>/dev/null)
  if [ "$exists" = "1" ]; then ok "роль $role существует"; else bad "роль $role отсутствует"; fi
done

section "Гранты read-only роли"
ro_flag=$(sudo -u postgres psql -tAc "SELECT rolconfig::text FROM pg_db_role_setting s JOIN pg_roles r ON r.oid=s.setrole WHERE r.rolname='tg_archive_ro'" 2>/dev/null)
if echo "$ro_flag" | grep -q "default_transaction_read_only=on"; then
  ok "tg_archive_ro: default_transaction_read_only=on"
else
  bad "tg_archive_ro: default_transaction_read_only не найден/не on ($ro_flag)"
fi

section "tg_map.v_chat отвечает"
if PGPASSFILE=~/.pgpass psql "host=localhost user=tg_archive_ro dbname=telegram_summarizer" -tAc "SELECT count(*) FROM tg_map.v_chat" >/tmp/check-vchat.out 2>&1; then
  ok "tg_map.v_chat: $(cat /tmp/check-vchat.out) строк"
else
  bad "tg_map.v_chat недоступна: $(cat /tmp/check-vchat.out)"
fi

section "Запись отклоняется"
if PGPASSFILE=~/.pgpass psql -X -v ON_ERROR_STOP=1 -v VERBOSITY=verbose "host=localhost user=tg_archive_ro dbname=telegram_summarizer" -c "INSERT INTO tg_map.sync_run(source) SELECT 'check' WHERE false" >/tmp/check-write.out 2>&1; then
  bad "INSERT разрешён (строк не создано, но права неверны)"
elif grep -Eq 'ERROR:  (25006|42501):' /tmp/check-write.out; then
  ok "INSERT отклонён с SQLSTATE 25006/42501"
else
  bad "неожиданная ошибка проверки записи: $(cat /tmp/check-write.out)"
fi

section "ai_requests/ai_responses недоступны"
for table in ai_requests ai_responses; do
  if PGPASSFILE=~/.pgpass psql -X -v ON_ERROR_STOP=1 -v VERBOSITY=verbose "host=localhost user=tg_archive_ro dbname=telegram_summarizer" -c "SELECT 1 FROM public.$table LIMIT 0" >/tmp/check-ai.out 2>&1; then
    bad "$table доступен (не должен быть!)"
  elif grep -Eq 'ERROR:  42501:' /tmp/check-ai.out; then
    ok "$table недоступен (SQLSTATE 42501)"
  else
    bad "неожиданная ошибка проверки $table: $(cat /tmp/check-ai.out)"
  fi
done

section "Счётчики архива"
if python3 "$REPO_ROOT/scripts/check-archive-counts.py"; then
  ok "сохранность public относительно явного baseline подтверждена"
else
  bad "проверка public/baseline не пройдена"
fi

section "MCP-сервер поднимается (.venv-archive-mcp)"
VENV="$REPO_ROOT/.venv-archive-mcp/bin/python"
if [ -x "$VENV" ]; then
  if TG_ARCHIVE_DB_HOST=localhost TG_ARCHIVE_DB_PORT=5432 TG_ARCHIVE_DB_NAME=telegram_summarizer \
     TG_ARCHIVE_DB_USER=tg_archive_ro TG_ARCHIVE_ACCOUNTS="prod:79253010707" PGPASSFILE=~/.pgpass \
     LAZGRAM_CACHE_ENABLED=false \
     PYTHONPATH="$REPO_ROOT" timeout 30 "$VENV" -c "
import asyncio, os, sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
async def main():
    params = StdioServerParameters(command=sys.executable,
        args=['-m', 'mcp_archive_server.server'], env=dict(os.environ))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            names = {tool.name for tool in (await session.list_tools()).tools}
            if not {'resolve_chat', 'get_recent_messages'} <= names:
                raise RuntimeError('tools/list неполон')
            result = await session.call_tool('resolve_chat', {'query': 'стоицизм', 'account': 'prod'})
            text = ''.join(getattr(block, 'text', '') for block in result.content)
            if result.isError or '-1001372152834' not in text:
                raise RuntimeError('resolve_chat не вернул ожидаемый chat_id')
            print('MCP stdio initialize/tools/list/resolve_chat: PASS')
asyncio.run(main())
" >/tmp/check-mcp.out 2>&1; then
    ok "MCP stdio: initialize, tools/list, resolve_chat и ожидаемый chat_id"
  else
    bad "MCP/resolve_chat упал: $(tail -5 /tmp/check-mcp.out)"
  fi
else
  bad ".venv-archive-mcp не найден (фаза C не выполнена)"
fi

section "Установленные units и конфиг таймера"
if python3 - "$REPO_ROOT" <<'PYTIMER'
import json
from pathlib import Path
import re
import subprocess
import sys

repo = Path(sys.argv[1])
user_units = Path.home() / '.config/systemd/user'
failed = False
for unit in ('tg-archive-sync.service', 'tg-archive-sync.timer'):
    installed = user_units / unit
    try:
        if installed.read_bytes() != (repo / 'systemd' / unit).read_bytes():
            raise ValueError('установленный файл отличается от репозиторного')
        props = subprocess.run(
            ['systemctl', '--user', 'show', '-p', 'FragmentPath', '-p', 'DropInPaths', unit],
            check=True, capture_output=True, text=True,
        )
        metadata = dict(line.split('=', 1) for line in props.stdout.splitlines() if '=' in line)
        if metadata.get('FragmentPath') != str(installed):
            raise ValueError('systemd использует другой основной файл')
        drop_dir = user_units / f'{unit}.d'
        drop_ins = set(drop_dir.glob('*.conf'))
        drop_ins.update(Path(path) for path in metadata.get('DropInPaths', '').split())
        for path in sorted(drop_ins):
            if unit != 'tg-archive-sync.timer' or path != drop_dir / 'interval.conf':
                raise ValueError(f'незадокументированный drop-in {path}')
            lines = [line.strip() for line in path.read_text().splitlines()
                     if line.strip() and not line.lstrip().startswith(('#', ';'))]
            interval = re.fullmatch(
                r'\[Timer\]\nOnActiveSec=\nOnUnitActiveSec=\nOnActiveSec=([1-9][0-9]*min)\nOnUnitActiveSec=\1',
                '\n'.join(lines),
            )
            if interval is None:
                raise ValueError('interval.conf должен сбрасывать и задавать оба одинаковых интервала')
        print(f'{unit}: PASS')
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f'{unit}: FAIL ({error})')
        failed = True

try:
    allowlist = json.loads((repo / 'lazgram_sync/chats.json').read_text())
    job = json.loads((Path.home() / '.config/tg-archive/timer-chats.json').read_text())
    if not isinstance(allowlist, dict) or not isinstance(job, dict):
        raise ValueError('ожидались JSON-объекты')
    ids = [chat['chat_id'] for chat in allowlist['chats']]
    if len(ids) != 10 or any(type(chat_id) is not int for chat_id in ids) or len(set(ids)) != 10:
        raise ValueError('в allowlist ожидаются 10 уникальных целочисленных ID')
    if type(job.get('max_pages')) is not int or job != {**allowlist, 'max_pages': 1}:
        raise ValueError('ожидается точная копия allowlist с max_pages=1')
    print('timer-chats.json: PASS (10 ID, max_pages=1)')
except (OSError, ValueError, KeyError, TypeError) as error:
    print(f'timer-chats.json: FAIL ({error})')
    failed = True
raise SystemExit(int(failed))
PYTIMER
then
  ok "установленные units и ограниченный allowlist совпадают"
else
  bad "установленные units или ограниченный allowlist расходятся"
fi

section "Записи в конфигах MCP-клиентов"
if python3 - "$REPO_ROOT" <<'PYCLIENTS'
import importlib.util
import json
from pathlib import Path
import sys
import tomllib
spec = importlib.util.spec_from_file_location('installer', Path(sys.argv[1]) / 'scripts/install-archive-mcp.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
failed = False
required_keys = (
    'TG_ARCHIVE_CHATS_FILE', 'LAZGRAM_PROFILE', 'LAZGRAM_SYNC_ACCOUNT',
    'LAZGRAM_SYNC_MCP_SCRIPT', 'TG_ARCHIVE_CACHE_ACCOUNT_KEY',
    'TG_ARCHIVE_CACHE_TTL_SECONDS', 'LAZGRAM_SYNC_NODE_BIN', 'LAZGRAM_SYNC_TIMEOUT_MS',
)
required_clients = {'claude-desktop', 'claude-code', 'codex'}
for name, candidates in m.TARGETS.items():
    paths = [p for p in candidates if p.exists()]
    if not paths:
        print(f'{name}: нет файла')
        failed |= name in required_clients
    for path in paths:
        try:
            config = tomllib.loads(path.read_text()) if path.suffix == '.toml' else json.loads(path.read_text())
            servers = config['mcp_servers' if path.suffix == '.toml' else 'mcpServers']
            entry = servers['tg-archive']
            env = entry['env']
            if any('PASSWORD' in key for key in env):
                raise ValueError('пароль в env клиента запрещён')
            if not env.get('PGPASSFILE'):
                raise ValueError('PGPASSFILE отсутствует')
            if name in required_clients:
                missing = [key for key in required_keys
                           if not isinstance(env.get(key), str) or not env[key].strip()]
                if missing:
                    print(f'{path}: FAIL (нет обязательных ключей: {", ".join(missing)})')
                    failed = True
                    continue
            print(f'{path}: parse PASS, tg-archive=True, lazgram={"lazgram" in servers}')
        except (ValueError, KeyError, TypeError, OSError) as error:
            print(f'{path}: FAIL ({type(error).__name__})')
            failed = True
raise SystemExit(int(failed))
PYCLIENTS
then
  ok "конфиги клиентов проверены (отсутствующие необязательные клиенты пропущены)"
else
  bad "конфиги клиентов не прошли проверку"
fi

section "pg_hba_file_rules"
if sudo -u postgres psql -X -v ON_ERROR_STOP=1 -c "SELECT line_number, type, database, user_name, auth_method, error FROM pg_hba_file_rules ORDER BY line_number"; then
  if hba_counts=$(sudo -u postgres psql -X -v ON_ERROR_STOP=1 -tAc \
      "SELECT count(*) FILTER (WHERE error IS NOT NULL), count(*) FILTER (WHERE auth_method = 'trust') FROM pg_hba_file_rules") \
      && [[ "$hba_counts" =~ ^0\|[0-9]+$ ]]; then
    ok "pg_hba_file_rules без ошибок"
    if [ "${hba_counts#*|}" != "0" ]; then
      warn "pg_hba_file_rules: правил trust — ${hba_counts#*|}"
    fi
  else
    bad "pg_hba_file_rules: ошибка запроса или разбора"
  fi
else
  bad "pg_hba_file_rules недоступны"
fi

echo
if [ "$FAIL" = "0" ]; then
  echo "=== ИТОГ: ЗЕЛЁНЫЙ ==="
else
  echo "=== ИТОГ: КРАСНЫЙ — откат текущей фазы, не переход к следующей ==="
fi
exit "$FAIL"
