# tg-archive: итог авторизованной части этапа 2

Дата: 2026-12-11. Среда: x200, `/home/voyager/dev/github/Sammaryhelper`.
Задача: https://app.clickup.com/t/86cbhkuvz

## Результат и открытая приёмка

Выполнены TTL/read-through сообщений, строгий allowlist/account/profile, состояние полноты, возобновляемая пагинация, запись старта/прерывания sync и два ограниченных timer-прогона для прежних9 configured чатов. Исторический потолок9951 преодолён для Board и РП. После решения владельца целевой allowlist содержит ровно10 ID; спор15/16 закрыт выбором состава. Три новых чата проверены по100 сообщений с live/cache write, QA170: bounded PASS, полная история PARTIAL. Refresh метаданных resolve_chat недоступен. Регулярный timer disabled по последнему поручению; trust не изменён. Клиенты не перезапускались.

## Актуализация после решения владельца: allowlist10 и план E

Фактический allowlist `/home/voyager/dev/github/Sammaryhelper/lazgram_sync/chats.json`, SHA256 `fa78c6162be940ded6b4884369a92031c40f2dcf0d97ae8fb8a5fa8845f42bdc`:

| chat_id | Кэш после проверки, строк | Статус проверки |
|---|---:|---|
| -1003839707989 | 10500 | Сохранён, live повторно не вызывался |
| -1001798357244 | 12715 | Сохранён, live повторно не вызывался |
| -1001784614029 | 1316 | Сохранён, live повторно не вызывался |
| -1001732719258 | 347 | Сохранён, live повторно не вызывался |
| -1001546125362 | 1028 | Сохранён, live повторно не вызывался |
| -1001520327772 | 1547 | Сохранён, live повторно не вызывался |
| -1001239694752 | 15258 | Сохранён, live повторно не вызывался |
| -1001941169217 | 100 (до:1) | Третий фонд: live100/100, cache_written=true |
| 191153115 | 100 (до:1) | Антон Ехин: live100/100, cache_written=true |
| 1093013851 | 100 (до:1) | Юрий Макаров: live100/100, cache_written=true |

Время runtime3: 2026-12-11 17:28:24–17:28:25UTC. Для всех3 `stale=false`, `confidence=high`, без cache_write_error; `complete=false`, `limit_reason=requested_limit`. Это ограниченная проверка чтения100, не полная выгрузка истории. Последующий полный backfill не выполнялся.

Удалены из allowlist -1003859095512 и -1003701077081; кэш2277/3305 не удалялся и не менялся. Все остальные9 cache summaries (7 сохранённых+2 исключённых) совпали до/после по counts/min/max/cached_at/PK digest. Live history вызывался только для3 новых. Чужой account/profile и excluded2 отклонены до history, wrong sync profile — до создания LazGram client. Остальные4 исходных thin (-1002765462288, -1001687384901, -1001372152834, -4025464274) не разрешены и live не читались.

QA170: PASS bounded allowlist10/10 + runtime3 evidence; history completeness PARTIAL. `owner10-gate.txt`: exit0, `git diff --check`: PASS. Evidence в RB и `/tmp/tg-archive-stage2-evidence`: `owner10-before.json`, `owner10-check.py`, `owner10-runtime.json`, `owner10-evidence-check.txt`, `owner10-gate.txt`. QA проверил developer-runtime evidence, собственного x200 runtime не выполнял. Timer disabled/inactive; прежние timer5/6 остаются доказательством только старого состава9.

План `docs/tg-archive-phase-e-plan.md` подготовлен с inventory ролей/потребителей/источников пароля, текущими6HBA trust-строками и двумя proposed diff, per-role reload/positive-negative probes/rollback. QA принял4 уточнения: обязательный owner/mode/readers gate до fresh app/client probes, матрицаIPv4/IPv6 всех pilot ролей и peer-only E3, свежие replication/WAL receiver/slots/standby проверки, точные rollback triggers/proofs. План достаточен для отдельного GO, но НЕ ПРИМЕНЁН. HBA SHA остался `e6305f548fd8096217d02a8f93b5c50716d58df1d2441b12346dfe57db7027fd`; HBA, пароли и reload не менялись.

Ранее опубликованный отчёт: commit `8c27d967ae1c672f91650e995b629ebbd3e17d28`, ClickUp comment `1201280000209170`, attachment `9b5535c0-be1d-42ee-994c-d2bf5e882111.md`; оба receipt verified=true (write200/reread200). Настоящая актуализация сохраняет исторические свидетельства ниже; они не описывают текущий состав allowlist.

## Код и откат

Ветка: `feature/tg-archive-stage2`. Исходный и текущий master: `d47e16f1fb21f3796496a7070d79aa6ab42ba928`.
Тег: `tg-archive-stage2-before-20261211T082132799506Z` указывает на тот же исходный SHA.
RB: `/home/voyager/backup/tg-archive-stage2-20261211T082132799506Z` (каталог 0700).
Дампы, globals/HBA, исходные MCP/unit/chats.json/pgpass/db.env, manifest/checksums и ROLLBACK.md находятся в RB; секретные копии 0600. Содержимое секретов в отчёт не включено.
`restore-test.txt`: успешное восстановление tg_map schema/data и только структуры public.dialogs в отдельной scratch БД, без ai_*; scratch удалена. Миграция004 проверена up/down с сохранением строк и возвратом новых грантов при down. Восстановление рабочей БД не выполнялось.

Коммиты кода и документации до фиксации самого файла отчёта:

- `361c2e6` — точка отката этапа0.
- `9b9a86d` — сохранность public по явному baseline.
- `9c5e810` — TTL и причина сбоя чтения.
- `4da163f` — fail-closed allowlist, честные stale-метаданные.
- `996dc5a` — привязка default account к DB mapping/profile.
- `a1bcc4c` — полнота и resume без пропуска incremental-границы.
- `13b9ca7` — остановка всего sync после ошибки чата.
- `39c5efb` — running/interrupted и regression cancellation.
- `5ab1aa0` — актуальные FastMCP.instructions; QA139 закрыл дефект.
- `0f424a21ba6dd058f85b74622983c99cfdc77568` (`0f424a2`) — installer/check/self-check/README/docs/units, 8 файлов.

Frontend зафиксирован после итогового QA139. SHA коммита самого отчёта публикуется в итоговом комментарии ClickUp; включение собственного SHA в содержимое файла создало бы циклическую зависимость. `lazgram_sync/chats.json` остаётся untracked runtime-конфигом (состав10 выбран владельцем), в commit не добавлялся. Push/PR не выполнялись.

## Проверки этапов

Явный вердикт QA по текущей границе приёмки:

| Этап | Вердикт | Что остаётся |
|---|---|---|
| 0 | PASS по evidence отката/restore | Независимый QA runtime x200 не выполнялся. |
| 1 | PARTIAL | resolve_chat metadata refresh недоступен; ограничение требует решения владельца. |
| 2 | PARTIAL; bounded10/10+runtime3 PASS | Владелец выбрал10 ID; новые3 по100, complete=false/requested_limit; полной истории нет. |
| 3 | PASS двух bounded runs; PARTIAL регулярного режима | Timer disabled, включение регулярных15min отдельно. |
| 4 | PASS статической установки / PARTIAL применения | Файлы/self-check проверены; новые процессы клиентов не запускались. |
| 5 | PARTIAL/BLOCKED | План E принят QA только для review; HBA не применён, handshake/отказ без пароля ждут отдельного GO. |
| 6 | PASS docs/instructions/gate; публикация отдельным receipt | QA139 закрыл дефект FastMCP.instructions; tests31/gate0. Frontend0f424a2 зафиксирован. Отчёт публикуется после своего commit, receipt дополняет этот файл. |

Общего PASS этапов0–6 нет; успешные ограниченные проверки не закрывают перечисленные критерии.

| Этап | Проверено | Доказательства и предел |
|---|---|---|
| 0 | Тег/закрытый RB/manifest/restore | Исходный gate красный только из-за старых ожидаемых счётчиков; исходный вывод сохранён. После согласованного baseline2018/88034/221 gate0. Данные не откатывались к49607. |
| 1 | TTL/cache/live/outage, allowlist, isolation | Exact snapshot996dc5a:56 tests PASS, gate0. QA нашёл и затем подтвердил исправления allowlist/default-profile. resolve_chat stale сообщает metadata_refresh_unavailable, без live-проверки названия. |
| 2 | 004state, pagination/resume, глубина | a1bcc4c:97tests PASS, migrationv3/gate0. Последний suite98 PASS/14.03s, cancellation2 PASS/4.56s. Первая bounded попытка прервана600s; один resume exit0, gate0. На первоначальном этапе7thin не проверялись live; позже3 выбранных владельцем проверены по100, остальные4 исключены. |
| 3 | Два timer-run по9, max_pages1 | sync_run5/6 success,18chat_sync, два JOB_RESULT=done, cached_at вырос у9 после КАЖДОГО запуска. final gate0. Timer disabled; рабочего регулярного запуска нет. |
| 4 | Desktop/Codex configs с .bak | JSON/TOML parse, installer self-check, запись lazgram сохранена. Процессы клиентов не перезапускались, применение ими новых env не утверждается. |
| 5 | pgpass найден/использован, writer tg_map_rw | Строка pgpass соответствует существующему SCRAM-verifier, чужие записи сохранены, роль не ротировалась. Реальный обязательный password handshake и отказ без пароля НЕ проверены из-за trust. |
| 6 | Baseline-гейт, docs, этот отчёт | FastMCP.instructions обновлены под resolve_chat/get_recent_messages, cache/live/TTL/allowlist/metadata limitation, без статических счётчиков; 31test PASS и final-instructions-gate0. Итог QA139 получен, frontend0f424a2 зафиксирован; публикация отчёта подтверждается отдельным verified receipt после commit файла. |

Файлы RB: `initial-gate-output.txt`, `new-gate-output.txt`, `stage1-{gate,fix-gate,mapping-gate}.txt`, `stage2-gate.txt`, `stage2-migration-v3-test.txt`, `stage2-cancellation-tests.txt`, `bounded-{backfill,resume}-gate.txt`, `timer-final-gate.txt`, `final-instructions-gate.txt`, `frontend-final-gate.txt`, `final-report-gate.txt`. Последний полный набор тестов: `.venv-archive-mcp/bin/python -m pytest tests/test_archive_mcp.py mcp_archive_server/tests lazgram_sync/tests -q`.
Baseline проверяет исходные PK и отсутствие падения counts, допускает новые PK; не доказывает неизменность содержимого каждой строки public. Gate проверяет реальный MCP stdio/resolve_chat, RO запрет INSERT, SQLSTATE, недоступность ai_requests/ai_responses без чтения их текстов, конфиги и HBA parse.

## Fresh/stale: сокращённые примеры

Источник: `stage1-runtime.json`, chat_id=-1001239694752. Реальный live read-through вернул3 сообщения и `cache_written=true`; следующий запрос отдал cache с cached_at=2026-12-11 08:34:04.895282UTC.

```json
{"source":"cache","_freshness":{"source":"cache","cached_at":"2026-12-11T08:34:04.895282+00:00","age_seconds":0.007696,"ttl_seconds":3600,"stale":false,"confidence":"high"}}
```

Ошибка ниже имитирована в тесте; это не заявление об отключении рабочего LazGram:

```json
{"source":"cache","_freshness":{"stale":true,"reason":"LazGram timeout (simulated)"}}
```

Для stale resolve_chat: возраст/TTL/уверенность и `reason=metadata_refresh_unavailable`; source не становится live, last_seen не освежается без проверки. Для get_recent_messages ошибка записи отмечается cache_write_error; живой ответ сам по себе не доказывает сохранение. `stage2-point-reads100.json`: каждый из9 configured запросов вернул100 с live/write; это не тест 7 thin outside.

## Исторический снимок прежних9 configured до выбора10

Read-only REPEATABLE READ snapshot `2026-12-11 13:36:51.992556+00:00`, данные БД, без вызова LazGram. Названия могут быть историческими; пустое название не додумывалось.

| chat_id | Название из БД | Строк | min message_id | max message_id | Старейшая дата UTC | complete | limit/reason |
|---|---|---:|---:|---:|---|---|---|
| -1003859095512 | Сообщество Познания группа | 2277 | 1048576 | 2410676224 | 2026-03-01 23:01:49+00:00 | true | false / incremental_boundary |
| -1003839707989 | MTLA: AI integration \| ИИ-зация | 10500 | 1048576 | 11960057856 | 2026-04-06 17:22:01+00:00 | true | false / incremental_boundary |
| -1003701077081 | MABIZ / МАБИЗ tip | 3305 | 1048576 | 3555721216 | 2026-02-18 14:50:27+00:00 | true | false / incremental_boundary |
| -1001798357244 | MTL Distributed Management \| Распределённое Правление – РП | 12715 | 138935271424 | 152510136320 | 2025-11-01 04:28:01+00:00 | false | true / incremental_boundary |
| -1001784614029 | неизвестно | 1316 | 9524215808 | 10971250688 | 2025-11-01 13:39:29+00:00 | false | true / incremental_boundary |
| -1001732719258 | Montespirits чат | 347 | 492830720 | 920649728 | 2025-11-03 10:55:44+00:00 | false | true / incremental_boundary |
| -1001546125362 | неизвестно | 1028 | 9552527360 | 10701766656 | 2025-11-01 00:00:29+00:00 | false | true / incremental_boundary |
| -1001520327772 | неизвестно | 1547 | 6513754112 | 8191475712 | 2025-11-01 05:23:54+00:00 | false | true / incremental_boundary |
| -1001239694752 | MTLF Board Topics \| Форум СП МТЛ-фонда | 15258 | 119975968768 | 136175419392 | 2025-11-01 07:10:00+00:00 | false | true / incremental_boundary |

После timer последняя причина `incremental_boundary` означает достижение прежнего обработанного head, а не начало истории. Три чата имеют history_complete=true; остальные шесть ограничены since2025-11-01 и не объявлены полными. Таблица state заполнена для2019/2019 строк tg_map.chat; это не утверждение о наличии metadata для каждого отдельного cached ID.

Глубина в bounded-backfill-before/after: Board10051→15256, min124946219008→119975968768, oldest2025-12-18→2025-11-01; РП10051→12715, min141232701440→138935271424, oldest2025-12-04→2025-11-01. Это реальная историческая дозагрузка. Последующие timer-run добавили Board ещё2 строки.

## Исторический снимок прежних9 outside до выбора10

На момент этого снимка это были кандидаты для решения владельца, без автоматического разрешения live. Текущее решение10 и последующие live3 приведены выше. Ровно7 строк с cached_count=1 соответствуют исходным тонким кэшам. Вместе с9configured это минимум16 разныхID.

| chat_id | Название из БД | Строк | Исходный thin |
|---|---|---:|---|
| -1002765462288 | неизвестно; метаданных нет | 1 | да |
| -1001941169217 | Третий фонд | 1 | да |
| -1001687384901 | Семья | 1 | да |
| -1001372152834 | 🔥StoicStrategy: стоицизм в XXI веке \| Канал Сергея Сухова | 1 | да |
| -4025464274 | Семья | 1 | да |
| 183524334 | Иван Ниненко | 100 | нет |
| 191153115 | Антон Ехин | 1 | да |
| 1093013851 | Юрий Макаров | 1 | да |
| 5220997942 | Ирина Павловна Шульц | 50 | нет |

Для -1002765462288 метаданных tg_map.chat нет; строка кэша сохранена в отчёте через LEFT JOIN. Лид через connected ClickUp get_task_comments прочитал все11 комментариев (02.11/сентябрь), replies0; точного актуального списка15 в них нет. Возвращённый другим транспортом commentCount=0 не отражает историю карточки. Семь исходных thin и9configured дают минимум16 различныхID, поэтому критерии15/7thin требуют выбора состава владельцем. Нельзя выбрать6 вне allowlist по одному числу15.

## Прогоны и timer

Первый backfill: max_pages200 на чат, since2025-11-01, общий timeout600s, FloodWait<=300s/2retries. Прерван на6-м чате; checkpoint сохранён, старый код не создал sync_run при cancellation. Это зафиксировано в bounded-backfill.log, не скрыто последующим успехом.
После исправления наблюдаемости один разрешённый resume: run4, 13:18:04.744→13:22:26.978UTC, success/error=null,14998seen/written, process0/gate0. Первые5 вернули0строк/since_boundary; это нормальный resume, не доказательство свежего head. Отдельные incremental timer-run:

| run | Начало UTC | Конец UTC | rows_seen/written | Статус |
|---|---|---|---|---|
| 5 | 13:26:54.423048 | 13:26:54.729689 | 10/10 | success |
| 6 | 13:27:26.914383 | 13:27:27.343041 | 9/9 | success |

Job: `/home/voyager/.config/tg-archive/timer-chats.json`, все9/max_pages1. Allowlist всегда `/home/voyager/dev/github/Sammaryhelper/lazgram_sync/chats.json`, SHA256 `b0c5734c09fe7b534de8b1b46345abf6c7b7f45aa1f801a5b746959cd8429c00`. Account/profile: `igor` / archive79253010707 / LazGram prod; writer tg_map_rw+PGPASSFILE. Units Type=oneshot, два InvocationID и18 chat_sync; cached_at9 продвинулся после каждого. После второго timer disabled, интервал15min восстановлен; третьего приёмочного запуска не было.

Исходный observer FAIL/KeyboardInterrupt сохранён в timer-result.json: systemd GC выгрузил unit и потерял его InvocationID для наблюдателя. Подтверждение2success независимо по DB/journal; повторных синков ради наблюдателя не было. Неудачная первичная установка monotonic drop-in исправлена ДО любого sync. Доказательства: timer-runtime-verification.json, timer-before/after-run1/after.json, timer-journal.txt, timer-list-active/final.txt, timer-effective-service.txt, timer-final-gate.txt.

Коды CLI0/1/2 относятся к обычному завершению; внешний timeout может вернуть124, SIGINT распространяется. sync_run теперь пишется running до сети и завершается success/partial/failed/interrupted с counts/error/time; active-chat last_error при cancellation. Checkpoint не перезаписывается. SIGKILL/потеря БД могут оставить running — это явно известный предел наблюдаемости.

## Клиенты и .bak

- `/home/voyager/.config/Claude/claude_desktop_config.json`
  - `/home/voyager/.config/Claude/claude_desktop_config.json.bak-2026-12-11T09-32-14-957076`
  - `/home/voyager/.config/Claude/claude_desktop_config.json.bak-2026-12-11T09-41-57-742251`
- `/home/voyager/.codex/config.toml`
  - `/home/voyager/.codex/config.toml.bak-2026-12-11T09-32-15-432616`
  - `/home/voyager/.codex/config.toml.bak-2026-12-11T09-41-57-788427`

Пароль не добавлялся в MCP-конфиги/units/git. Только запись tg-archive менялась установщиком; исходная lazgram сохранена. Новые env прочтут новые процессы клиентов, текущие не перезапускались.

Units: `/home/voyager/.config/systemd/user/tg-archive-sync.{service,timer}`. Envfile: `/home/voyager/.config/tg-archive/sync.env` (0600), несекретные настройки. Сам PGPASSFILE=/home/voyager/.pgpass (0600).

## Auth: что доказано

`pgpass-preflight-fixed.json`: native_asyncpg_entry_found=true, credential_matches_scram_verifier=true, foreign_entries_preserved=true, role_password_changed=false, source=existing TG_MAP_RW_PASSWORD in db.env. Добавлена только scoped entry из существующего секрета, исходный pgpass закрыто сохранён. Backend run4 и timer5/6 реально работали под tg_map_rw с passfile; В командах приёмочных запусков TG_MAP_RW_PASSWORD явно не задавался; передавался PGPASSFILE. Из-за trust это не доказывает использование пароля сервером.

HBA trust остался. `server_scram_handshake_tested=false`: использование passfile и соответствие verifier НЕ доказывают, что сервер потребовал пароль. Вход без пароля не проверялся/не объявляется отклонённым; HBA/пароли чужих ролей не менялись, PostgreSQL не перезапускался. Закрытие trust и проверка обязательной аутентификации — отдельный гейт «да» Игоря.

## Оставшиеся решения (актуально после выбора10)

1. Состав выбран владельцем: ровно10. Новые3 успешно проверены по100; полная история остаётся PARTIAL. Остальные4 thin исключены из целевого состава.
2. Принять или изменить ограничение resolve_chat metadata_refresh_unavailable.
3. Отдельно решить включение регулярного15min timer; сейчас disabled.
4. Отдельное «да» на конкретный план E, включая выбранный вариант E3; только после этого HBA/reload/auth probes. План QA-reviewed, не применён.
5. QA139 допустил первую публикацию частичного результата (receipt verified выше); QA170 подтвердил последующий bounded10/3 PASS при history PARTIAL. Дополнение публикуется после commit через approved clickup-access-layer с policy/rate/idempotency/write→reread→verified receipt; статус задачи не закрывается.

Секреты/тексты переписки/дампы не включены. Доказательства доступны также в `/tmp/tg-archive-stage2-evidence` у QA. Runtime x200 исполняли backend/frontend; QA независимо проверял код/stub/evidence, собственного x200 runtime не выполнял.
