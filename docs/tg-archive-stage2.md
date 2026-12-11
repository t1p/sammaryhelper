# tg-archive: кэш, клиенты и периодический синк

Рабочая ветка: `feature/tg-archive-stage2`. Основной архив `public` не
перезаписывается синком этапа 2: новые данные идут в `tg_map` под `tg_map_rw`.
MCP читает архив под `tg_archive_ro`; запись живого ответа в кэш использует
отдельное соединение `tg_map_rw`. Ни одна роль не должна иметь доступ к `ai_*`.

## Контракт чтения

Сначала `resolve_chat(query, account="prod")`, затем `get_recent_messages`
для найденного `chat_id`. Неоднозначные кандидаты требуют выбора чата.
Числовой ID надёжен; историческое название может отличаться от живого.

`get_recent_messages` возвращает `source=live|cache|archive` и `_freshness`:
`cached_at`, `age_seconds`, `ttl_seconds`, `stale`, `confidence`, при ошибке
`reason`. Свежий кэш возвращается без сети. Протухший кэш вызывает точечный
Lazgram; успешный ответ записывается в кэш. При обрыве возвращается доступный
кэш с `stale=true` и причиной. Ошибка записи живого ответа отмечается отдельно
как `cache_write_error`; наличие живого ответа не доказывает успех записи.
Пустой результат и отсутствие покрытия не означают, что сообщений не было.

## Клиенты: Claude Desktop и Codex

Из корня репозитория:

```bash
python3 scripts/install-archive-mcp.py --targets claude-desktop,codex --dry-run
python3 scripts/install-archive-mcp.py --targets claude-desktop,codex
python3 scripts/check-install-archive-mcp.py
```

JSON Claude Desktop и TOML Codex меняются только в записи `tg-archive`.
Установленный на x200 `tomlkit` сохраняет чужие секции и комментарии TOML.
Перед правкой создаётся `.bak-<timestamp>`; запись атомарная, права `0600`.
Повторный запуск без изменения параметров ничего не пишет. Остальные цели:
`claude-code`, `roo`, `cursor`; новые файлы создаются только с `--create`.
Невалидный конфиг не перезаписывается, установка завершается с ошибкой.

| Переменная | Назначение / значение по умолчанию |
|---|---|
| `TG_ARCHIVE_CHATS_FILE` | абсолютный путь к `lazgram_sync/chats.json`, единый allowlist |
| `PGPASSFILE` | `/home/voyager/.pgpass`, права `0600` |
| `TG_ARCHIVE_DB_USER` | `tg_archive_ro` для MCP, `tg_map_rw` для синка |
| `TG_ARCHIVE_DB_HOST/PORT/NAME` | `localhost` / `5432` / `telegram_summarizer` |
| `TG_ARCHIVE_ACCOUNTS` | `prod:79253010707` |
| `LAZGRAM_PROFILE` | живой профиль `prod` |
| `LAZGRAM_SYNC_ACCOUNT` | профиль CLI `prod` |
| `TG_ARCHIVE_CACHE_ACCOUNT_KEY` | ключ строк кэша `igor` |
| `TG_ARCHIVE_CACHE_TTL_SECONDS` | `3600`, меняется через `--cache-ttl` установщика |
| `LAZGRAM_SYNC_MCP_SCRIPT` | `/home/voyager/dev/lazgram/src/interface/mcp/lazgram-mcp.mjs` |
| `LAZGRAM_SYNC_NODE_BIN` | `/usr/bin/node` |
| `LAZGRAM_SYNC_TIMEOUT_MS` | `30000` |
| `LAZGRAM_CACHE_ENABLED` | `true` |
| `XDG_RUNTIME_DIR` | `/run/user/<uid>`, для Unix-сокета Lazgram |

Пароли не помещаются в репозиторий, unit или MCP-конфиги. Менять `trust`,
пароли чужих ролей и перезапускать Postgres для этой настройки не требуется.
Клиенты в ходе установки не перезапускаются; новые процессы прочтут конфиг
при следующем запуске. Откат регистрации: `--uninstall --targets ...`
удаляет только `tg-archive`; восстановление прежней записи — из нужного `.bak`.

## Allowlist

MCP и CLI загружают единый `TG_ARCHIVE_CHATS_FILE` через общий валидатор.
Отсутствующий/невалидный файл, пустой список и неразрешённый ID запрещают
живой запрос ДО запуска subprocess/history. Ошибка чтения никогда не
разрешает все чаты. CLI `--config` задаёт задание, но не расширяет allowlist.
Конфиги клиентов и timer передают один и тот же абсолютный путь.
Приёмка должна отдельно доказать запрет чужого ID и ошибочного allowlist;
наличие переменной в конфиге само по себе не доказывает runtime-защиту.

## Timer

Units в `systemd/` рассчитаны на x200 и путь
`%h/dev/github/Sammaryhelper`. `Type=oneshot` исключает параллельный запуск
одного service; интервал отсчитывается после завершения синка.
`TimeoutStartSec=infinity` позволяет переждать FloodWait; восстановление
после обрыва обеспечивает checkpoint ядра, а не перезапуск Lazgram.

До включения должны быть готовы миграции, `chats.json`, роль `tg_map_rw` и
её строка в `.pgpass`. В `~/.config/tg-archive/sync.env` (`0600`) задаются
несекретные переменные из таблицы, но `TG_ARCHIVE_DB_USER=tg_map_rw`.
Для sync нельзя использовать read-only роль MCP.

```bash
mkdir -p ~/.config/systemd/user
cp systemd/tg-archive-sync.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now tg-archive-sync.timer
systemctl --user status tg-archive-sync.timer tg-archive-sync.service
journalctl --user -u tg-archive-sync.service --no-pager -n 60
```

По умолчанию интервал `15min`. Настройка штатным drop-in
`~/.config/systemd/user/tg-archive-sync.timer.d/interval.conf`:

```ini
[Timer]
OnUnitInactiveSec=
OnActiveSec=30min
OnUnitInactiveSec=30min
```

После изменения — `systemctl --user daemon-reload`. Для приёмки можно
временно поставить короткий интервал, дождаться двух завершённых запусков,
сверить журнал и свежий `cached_at`, затем вернуть рабочий интервал.
Обычный запуск синхронизирует новые сообщения. `--backfill` продолжает
старый курсор; checkpoint сохраняется после каждой страницы. FloodWait:
ожидание до `300s`, до двух повторов. Коды выхода: `0` — все чаты,
`2` — частичные ошибки, `1` — плохой конфиг/allowlist.
Ошибка отдельного чата должна быть видна в состоянии синка и коде выхода;
неуспешный прогон не доказывает покрытие всего списка.

Откат timer: `systemctl --user disable --now tg-archive-sync.timer`, затем
удалить только собственные unit/drop-in и выполнить `daemon-reload`.
Уже работающий service этим не останавливается; дождаться завершения перед
откатом схемы. Lazgram и Postgres не перезапускаются.

## Гейт и границы доказательства

Baseline задаётся явно и не обновляется гейтом:

```bash
python3 scripts/check-archive-counts.py --capture /закрытый/каталог/public-baseline.json
export TG_ARCHIVE_BASELINE=/закрытый/каталог/public-baseline.json
bash scripts/check-archive-mcp.sh
python3 scripts/check-archive-counts.py --self-test
```

Baseline снимается ДО правок одним `REPEATABLE READ READ ONLY` snapshot:
cluster ID, database/OID, схема, время, счётчики и полные PK каждой таблицы.
Новые PK допустимы; отсутствие любого исходного PK, падение счётчика,
неверный объект, недоступный/невалидный baseline и SQL error дают FAIL.
Это проверка сохранности идентичности строк, не неизменности их содержимого.
PK-baseline хранится вне git, права `0600`; существующий файл не перезаписывается.

Гейт также проверяет роли, запрет записи без создания строки, недоступность
обеих `ai_*` без чтения текстов, настоящий MCP stdio, конфиги клиентов и
ошибки `pg_hba_file_rules`. Зелёный гейт сам по себе не подтверждает два
запуска timer, полноту истории и покрытие 15 чатов плюс 3 отсутствующих:
это отдельные runtime-доказательства. На старте этапа 2 в `chats.json`
фактически было 9 чатов; список не расширяется выдуманными ID.

## Фактическая приёмка timer, 2026-12-11

Два ограниченных запуска по всем 9 настроенным чатам (`max_pages=1`):

| sync_run | Начало (CET) | Завершение (CET) | Строк записано | Статус |
|---|---|---|---|---|
| 5 | 14:26:54.423 | 14:26:54.729 | 10 | success |
| 6 | 14:27:26.914 | 14:27:27.343 | 9 | success |

Оба запуска подтверждены событиями systemd `JOB_RESULT=done`, двумя
InvocationID, 18 строками `chat_sync` и двумя `sync_run.status=success`.
`cached_at` продвинулся у всех 9 чатов; исходный allowlist не изменился.
Финальный гейт — exit 0. В журнале не найдены маркеры паролей/credentials;
это проверка известных маркеров, не доказательство отсутствия любого секрета.

При подготовке исправлен порядок monotonic-параметров drop-in: пустое
значение сбрасывает ВСЕ monotonic-настройки, поэтому OnActiveSec задаётся
после сброса. До исправления ни один синк не стартовал.
Наблюдатель после выключения timer потерял выгруженный systemd service
и был остановлен отдельно: его исходный FAIL/KeyboardInterrupt сохранён,
runtime двух синков независимо сверён по БД и структурированному журналу.
Повторных синков для исправления наблюдения не было.

Доказательства на x200 в
`/home/voyager/backup/tg-archive-stage2-20261211T082132799506Z/`:
`timer-runtime-verification.json`, `timer-before.json`, `timer-after.json`,
`timer-journal.txt`, `timer-list-active.txt`, `timer-list-final.txt`,
`timer-final-gate.txt`, исходный `timer-result.json` наблюдателя.

Рабочая конфигурация interval=15min восстановлена; timer disabled после
второго запуска. Включение регулярного расписания — отдельный следующий
шаг после приёмки, без третьего приёмочного запуска.
Покрытие только 9 configured, требование 15 + 3 отсутствующих не закрыто.

## Открытые ограничения при передаче

Проверены только 9 configured чатов. Покрытие 15 и проверка 7 thin-кэшей
заблокированы: согласованные списки для этих критериев не определены.
Результат двух timer runs не закрывает эти критерии.
Точечный refresh метаданных недоступен в текущем Lazgram MCP; обновление
истории не доказывает актуальность title_live. Массовый обход не подменяет
отсутствующий метод.
Claude Desktop и Codex не перезапускались; запись конфигов проверена,
но их загрузка уже работающими клиентами не заявляется.
PGPASSFILE подготовлен и использован в runtime под tg_map_rw, но при
остающемся trust это не доказывает отказ подключения без пароля.
Проверка обязательности пароля и смена trust не выполнялись.
