#!/usr/bin/env bash
# Воротный скрипт между фазами tg-archive-mcp (см. TASK-tg-archive-mcp.md §7.7).
# Красный результат = откат текущей фазы, а не переход к следующей.
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FAIL=0

section() { echo; echo "=== $1 ==="; }
ok()   { echo "  OK: $1"; }
bad()  { echo "  FAIL: $1"; FAIL=1; }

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
for name, candidates in m.TARGETS.items():
    paths = [p for p in candidates if p.exists()]
    if not paths:
        print(f'{name}: нет файла')
        failed |= name in {'claude-desktop', 'codex'}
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
            if name in {'claude-desktop', 'codex'}:
                for key in ('TG_ARCHIVE_CHATS_FILE', 'LAZGRAM_PROFILE', 'LAZGRAM_SYNC_ACCOUNT', 'LAZGRAM_SYNC_MCP_SCRIPT',
                            'TG_ARCHIVE_CACHE_ACCOUNT_KEY', 'TG_ARCHIVE_CACHE_TTL_SECONDS'):
                    if not env.get(key):
                        raise ValueError(f'{key} отсутствует')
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
  hba_errors=$(sudo -u postgres psql -X -v ON_ERROR_STOP=1 -tAc "SELECT count(*) FROM pg_hba_file_rules WHERE error IS NOT NULL")
  if [ "$hba_errors" = "0" ]; then
    ok "pg_hba_file_rules без ошибок"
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
