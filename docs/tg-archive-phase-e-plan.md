# Фаза E: план для отдельного «да» Игоря — НЕ ПРИМЕНЁН

Задача: https://app.clickup.com/t/86cbhkuvz. Среда x200, PostgreSQL 18.6, listen_addresses=localhost, port=5432, password_encryption=scram-sha-256.
Инвентаризация каталога БД: 2026-12-11T18:18:44.547518+01:00. Файлы/профили прочитаны без исполнения Python-конфигов; пароли, хеши и содержимое ai_* не выгружались.

Этот документ разрешает обзор, но не применение. HBA, пароли, гранты, конфиги приложений и их права этим исследованием не менялись. Конкретный GO должен включать этапы и границы ниже. Регулярный timer и список чатов управляются отдельными решениями владельца; фазу E нельзя подменять включением timer.

## 1. Роли, приложения и источники секрета

| Роль | Текущий пароль | Подтверждённый потребитель/кандидат | Источник пароля / состояние |
|---|---|---|---|
| tg_archive_ro | SCRAM | MCP tg-archive, Desktop/Codex записи | /home/voyager/.pgpass: localhost:5432:telegram_summarizer, scoped entry; db.env содержит TG_ARCHIVE_DB_PASSWORD; оба файла0600. Клиенты настроены на PGPASSFILE. |
| tg_map_rw | SCRAM | cache writer и lazgram_sync | /home/voyager/.pgpass scoped entry; прежняя подготовка проверила совпадение существующего секрета с SCRAM verifier. Источник TG_MAP_RW_PASSWORD в /home/voyager/.config/tg-archive/db.env проверяется только на наличие, без вывода значения. |
| telegram_user | SCRAM | Sammaryhelper: сохранённый профиль JSON | /home/voyager/dev/github/Sammaryhelper/Sammaryhelper/configs/config_0707.json, db_settings.password присутствует. Но host там буквально ~localhost. Python-профиль и db_config.json сейчас используют postgres. Пароль роли НЕ МЕНЯТЬ. |
| infosoft | SCRAM | MaymunAI default settings + отдельный MCP-проект; активность сейчас не подтверждена | MaymunAI/settings.py: infosoft_mai/infosoft/localhost; settings-infosoft.py: infosoft/infosoft/localhost; MaymunAI/.env: infosoft/infosoft. MCP/config/settings.py: infosoft_mai/infosoft. Во всех сохранённый пароль присутствует; совпадение/реальное использование ещё не доказаны. Пароль роли НЕ МЕНЯТЬ. |
| maymun | SCRAM | альтернативные MaymunAI/openclow профили; активность не подтверждена | MaymunAI/settings-maymunai.py и openclow-maymunai/maymunai-core/settings-maymunai.py: maymunai/maymun/localhost; settings-db.py: postgesunai/maymun/localhost (имя именно так записано, валидность профиля не доказана). Пароль присутствует; роль НЕ РОТИРОВАТЬ. |
| postgres | НЕТ, superuser | действующий default Sammaryhelper DB handler; аварийный sudo-путь | db_config.json и config_0707.py содержат password field, но у роли пароль NULL: это не подтверждённые credentials. DB handler загружает config_0707.py по умолчанию и имеет fallback postgres. Нужны устранение зависимости приложения и решение E3 ниже. |
| voyager | НЕТ | потребитель TCP не найден | Аварийный путь не использует эту роль: sudo -u postgres работает отдельно. Не считать отсутствие сессий доказательством отсутствия потребителя. |
| replicator | SCRAM, REPLICATION | текущего потребителя не найдено | replication_slots=0, standbys=0 в снимке. Источник клиентского секрета не установлен. NOLOGIN/удаление роли или replication-правил не включены. |

У всех8 ролей LOGIN. Только postgres — superuser/CREATEDB/CREATEROLE/BYPASSRLS; replicator имеет REPLICATION. Членств этих ролей в других ролях не обнаружено. В снимке нет client backend, кроме самого инвентаризатора: прежние6idle infosoft не являются текущим фактом. Найденные конфиги — источники/кандидаты, не доказательство активного процесса.

MaymunAI/config.py импортирует DB_CONFIG из settings.py, а db.py — из config; наличие .env само по себе не доказывает, что default приложение берёт пароль из .env. Разные профили должны проверяться отдельно. Сканирование файлов было ограничено /home/voyager/dev, /home/voyager/app, ~/.config и выбранными типами конфигов, с исключением venv/node_modules/git/logs/backup. Отказ чтения отдельных файлов не означает отсутствия иных приложений.

**Обязательный гейт до ЛЮБОЙ новой проверки приложения/клиента с credentials.** Файлы Sammaryhelper/configs и найденные settings/.env имеют mode0644. До fresh app/client probes установить фактических OS-user читателей каждого credential-bearing файла (service User/Group либо владелец процесса), записать owner/group/mode и необходимые права каталогов. После отдельного GO устранить лишнее чтение: для voyager-процессов —0600; для подтверждённого общего service-reader — согласованная группа/0640 без доступа посторонним. Затем повторно проверить owner/group/mode и доступ именно от каждого подтверждённого читателя; passfile должен оставаться0600. Без этой таблицы и успешной проверки прав — СТОП, app/client probes и пилоты не запускать. Массовый chmod без проверки читателей запрещён. Копии содержимого остаются только в закрытом RB, не в git/отчёте.

Права telegram_user УЖЕ достаточны по каталогу: SELECT/INSERT/UPDATE/DELETE на dialogs/messages/topics/ai_requests/ai_responses; USAGE/SELECT/UPDATE на ai_requests_id_seq и ai_responses_id_seq. Никаких новых GRANT на ai_* или public не требуется; старые команды GRANT из E4 в этот план НЕ входят. Данные ai_* не читались.

## 2. Текущий HBA и минимальные предлагаемые diff

Файл /var/lib/postgres/data/pg_hba.conf, owner/group=postgres:postgres, mode=0o600. SHA256 до любых изменений: `e6305f548fd8096217d02a8f93b5c50716d58df1d2441b12346dfe57db7027fd`. Ошибок pg_hba_file_rules нет. Шесть правил:

```text
117 local all all trust
119 host all all 127.0.0.1/32 trust
121 host all all ::1/128 trust
124 local replication all trust
125 host replication all 127.0.0.1/32 trust
126 host replication all ::1/128 trust
```

Первый пилот — только наши2 роли, четыре строки ДО общей TCP trust-строки. Остальные роли в этом пилоте не затрагиваются; глобальная дыра при этом ещё не закрыта.

```diff
--- /var/lib/postgres/data/pg_hba.conf
+++ /var/lib/postgres/data/pg_hba.conf.pilot-proposed
@@ -118,0 +119,4 @@
+host    all    tg_archive_ro    127.0.0.1/32    scram-sha-256
+host    all    tg_archive_ro    ::1/128    scram-sha-256
+host    all    tg_map_rw    127.0.0.1/32    scram-sha-256
+host    all    tg_map_rw    ::1/128    scram-sha-256
```

Целевое минимальное конечное состояние — заменить методы в существующих6строках, без изменения адресов/ролей/баз:

```diff
--- /var/lib/postgres/data/pg_hba.conf
+++ /var/lib/postgres/data/pg_hba.conf.final-proposed
@@ -117 +117 @@
-local   all             all                                     trust
+local   all             all                                     peer
@@ -119 +119 @@
-host    all             all             127.0.0.1/32            trust
+host    all             all             127.0.0.1/32            scram-sha-256
@@ -121 +121 @@
-host    all             all             ::1/128                 trust
+host    all             all             ::1/128                 scram-sha-256
@@ -124,3 +124,3 @@
-local   replication     all                                     trust
-host    replication     all             127.0.0.1/32            trust
-host    replication     all             ::1/128                 trust
+local   replication     all                                     peer
+host    replication     all             127.0.0.1/32            scram-sha-256
+host    replication     all             ::1/128                 scram-sha-256
```

Эти diff построены против одного исходного SHA. Они НЕ являются двумя патчами для слепого последовательного применения. После пилотов конечное изменение строится против текущего файла; временные per-role строки удаляются только после проверки общих SCRAM/peer правил. Чужие правки HBA не затираются.

local peer сохраняет `sudo -u postgres psql` и привязывает локальный Unix-socket вход к OS-user. Клиенты с пустым host/Unix socket и отличающимся DB-user сломаются: их нужно выявить и перевести на согласованный TCP localhost либо отдельно согласовать peer map ДО финального шага. Перенос всех local-клиентов на peer без этой проверки не разрешён.

## 3. Последовательность после отдельного GO

1. **Зафиксировать исходное состояние и аварийный вход.** Обновить inventory/pg_hba_file_rules/активные клиентские подключения; проверить SHA HBA против рассмотренного. Сохранить отдельный новый закрытый PHASE_E_RB (0700), HBA с owner/mode/checksum, globals-only0600, свежий pg_dump telegram_summarizer и только меняемые конфиги/pgpass/db.env с metadata. Проверить TOC dump; не подменять существующий RB и не восстанавливать рабочие данные. Открыть независимую root/sudo-сессию, проверить НОВЫЙ `sudo -u postgres psql -X -d postgres -c 'SELECT current_user'`.
2. **E3 — отдельный явно включённый в GO пункт.** По старому контракту предлагается задать сильные разные пароли ТОЛЬКО postgres и voyager (сейчас NULL); TG-роли уже имеют SCRAM и не ротируются. Native `psql` `\password postgres` / `\password voyager` через доверенный локальный TTY либо утверждённый секретный процесс: не вводить значение в чат, argv, SQL-файл, историю или stdout. Секреты сохраняются в утверждённом хранилище; при необходимости — scoped pgpass0600, без wildcard-применения ко всем базам. После записи проверяются только boolean/type, не хеш. Если владелец предпочитает peer-only admin и запрет TCP этим двум ролям, это допустимая отдельно одобряемая альтернатива E3: конечный SCRAM отклонит NULL-password TCP, а peer-admin останется. Молча выбирать альтернативу нельзя.
3. **Перевести Sammaryhelper с postgres на существующий telegram_user ДО SCRAM для postgres.** Сначала закрытые копии db_config.json/config_0707.py/config_0707.json. Свести существующие параметры к host=localhost,port5432,telegram_summarizer,telegram_user; перенести существующий пароль без вывода/ротации. Исправить ~localhost в JSON и проверить, что GUI не перезаписывает Python-профиль обратно. Fallback DB handler на postgres остаётся известной причиной явного сбоя при потерянном конфиге: приложение должно стартовать именно с проверенным профилем, а не за счёт fallback. При необходимости отдельная минимальная правка fail-closed загрузки согласуется до исполнения. Никаких новых ai_*/public grants. Оператор проверяет свежий GUI-процесс и чтение диалогов; при невозможности проверки — СТОП перед общим закрытием trust.
4. **Пилот по одной роли, только после гейта прав из раздела1.** Для каждой роли добавить две TCP строки выше общих trust, сначала tg_archive_ro, затем tg_map_rw, telegram_user, maymun, infosoft; затем postgres/voyager с выбранным в E3 режимом. Наш пример показывает итог первых двух, но reload выполняется после КАЖДОЙ роли. Для MaymunAI проверить отдельно infosoft и infosoft_mai профили, MCP-потребителя; для maymun — выбранный владельцем рабочий профиль. Существующие парольные источники могут различаться; старый idle-pool не является проверкой. Если источник не подтверждён/пароль не подходит — удалить только pilot строки этой роли, reload, СТОП. Не ротировать запрещённые роли.
5. **Перед КАЖДЫМ reload** убедиться, что error из pg_hba_file_rules пуст, порядок first-match правил ожидаемый, diff затрагивает только согласованную роль/методы. После этого выполнить только `SELECT pg_reload_conf()` либо `sudo systemctl reload postgresql`, НЕ restart. true означает отправку reload, а не гарантию успешной загрузки: проверить журнал PostgreSQL с момента операции, повторный parse и новые соединения. Открытые сессии reload не разрывает.
6. **После КАЖДОГО пилота** выполнить положительные и отрицательные проверки из раздела4 по IPv4 И IPv6, затем реальное новое подключение соответствующего приложения. Любая неожиданная ошибка останавливает расширение пилота. Регулярный sync не является способом вслепую проверить чужой пароль; его состояние/окно работы согласуется с владельцем timer, checkpoint сохраняется.
7. **Общие правила** менять только когда все нужные роли/приложения и Unix-socket потребители проверены. До изменения replication-строк снять свежие pg_stat_replication, pg_stat_wal_receiver, pg_replication_slots и pg_is_in_recovery(); подтвердить с владельцем отсутствие ожидаемой standby. После reload повторить ВСЕ эти проверки на primary и каждой известной standby (включая fresh reconnect/состояние WAL receiver). Сравнить с состоянием непосредственно до изменения, записать время и результат. Старый inventory snapshot этого гейта не заменяет. Неизвестная/недоступная standby или неожиданный replication status — СТОП и откат только собственных replication-строк; replicator не отключать. Применить согласованное конечное состояние6строк, убрать только собственные redundant pilot строки, validate/reload, повторить всю матрицу. Дырка trust считается закрытой лишь после исчезновения ВСЕХ6 trust-правил и отрицательной проверки новых TCP-подключений.

## 4. Конкретные проверки, только после GO и соответствующего reload

Правильный passfile для TG-ролей содержит `localhost`, поэтому при явной проверке IPv4/IPv6 используется host=localhost плюс hostaddr. Один и тот же passfile не обязан совпасть с host=127.0.0.1 или ::1; не создавать ложный FAIL из-за несовпадения host поля.

Положительная read-only проверка (повторить для tg_archive_ro и tg_map_rw, hostaddr=127.0.0.1 и ::1):

```bash
env -u PGPASSWORD -u PGSERVICE -u PGOPTIONS \
PGCONNECT_TIMEOUT=5 PGPASSFILE=/home/voyager/.pgpass \
psql -X -w 'host=localhost hostaddr=127.0.0.1 port=5432 dbname=telegram_summarizer user=tg_archive_ro' \
-c 'SELECT current_user,current_database(),inet_client_addr()'
```

Отрицательная проверка без источников пароля, на тех же адресах/базе/ролях:

```bash
env -u PGPASSWORD -u PGSERVICE -u PGOPTIONS \
PGCONNECT_TIMEOUT=5 PGPASSFILE=/dev/null \
psql -X -w 'host=localhost hostaddr=127.0.0.1 port=5432 dbname=telegram_summarizer user=tg_archive_ro' \
-c 'SELECT 1'
```

Нужны nonzero и ожидаемая причина password authentication / no password supplied (либо SQLSTATE28P01); DNS/timeout/CONNECT denied не доказывают закрытие trust. Нельзя оставлять наследованный PGPASSWORD, service или passfile и объявлять такую проверку «без пароля». Неправильный пароль можно проверить отдельным закрытым временным passfile с заведомо неверным несекретным маркером; чужие существующие строки не портить.

Матрица обязательна после КАЖДОГО пилота соответствующей роли и повторно после конечных правил. Каждая TCP-ячейка выполняется отдельно для IPv4 `127.0.0.1` и IPv6 `::1`; результат одного адреса не переносится на другой. «Без пароля» исключает все источники, «неверный» использует отдельный закрытый временный passfile; действующие credentials не меняются. Для каждого подтверждённого потребителя отдельная строка результатов с database/role/address/time/exit/reason. Недоступный профиль — BLOCKED, не PASS.

| Роль / база | Правильный источник, IPv4 + IPv6 | Без пароля и неверный пароль, IPv4 + IPv6 | Проверка потребителя |
|---|---|---|---|
| tg_archive_ro / telegram_summarizer | Успех | Оба отказа по auth | Новый MCP initialize/list/resolve/read |
| tg_map_rw / telegram_summarizer | Успех | Оба отказа по auth | Новый writer; безопасный write-probe в ROLLBACK |
| telegram_user / telegram_summarizer | Успех | Оба отказа по auth | Новый Sammaryhelper с проверенным профилем |
| maymun / каждая подтверждённая база профиля | Успех | Оба отказа по auth | Новый процесс/соединение каждого рабочего профиля |
| infosoft / infosoft и infosoft_mai по подтверждённым профилям | Успех | Оба отказа по auth | Новое соединение MaymunAI и MCP отдельно |
| postgres / postgres, E3 с паролем | Успех | Оба отказа по auth | Дополнительно новый Unix-socket вход OS postgres → DB postgres |
| voyager / согласованная существующая база, E3 с паролем | Успех | Оба отказа по auth | Дополнительно новый Unix-socket вход OS voyager → DB voyager при наличии CONNECT |
| postgres и voyager, отдельно выбранный E3 peer-only | TCP ожидаемо отклонён с любым паролем; это PASS данного варианта | Оба отказа по auth | Положительная новая Unix-socket проверка точного OS-user → одноимённый DB-user; база/CONNECT проверены заранее |

E3 peer-only здесь означает сохранение NULL-password и local peer, не новый pg_ident map. При иной OS/DB идентичности положительный тест невозможен без отдельного согласования map/потребителя; чужую identity не подменять. Для replicator при подтверждённом потребителе отдельно требуется положительный replication reconnect с его существующим источником и отрицательные auth-пробы IPv4/IPv6; если источник неизвестен или свежий reconnect недоступен, закрытие его trust остаётся BLOCKED.

Также проверить:

- Новый `sudo -u postgres psql -X -d postgres -c 'SELECT current_user'` успешен после local peer, отдельная root recovery-сессия доступна.
- Новый TCP postgres без пароля отклонён по IPv4/IPv6. Если E3 задаёт пароль — с правильным secret-source подключение успешно; если согласован peer-only — успех TCP не ожидается.
- telegram_user: новая GUI-сессия, чтение диалогов; при необходимости безопасная write-проверка без создания данных в транзакции с ROLLBACK. Никакого чтения ai_* содержимого ради проверки.
- infosoft/maymun: реальный новый read-only запрос из каждого подтверждённого профиля к его базе. Не импортировать settings для печати словаря; пароль передаёт сам потребитель/утверждённый секретный адаптер.
- tg_archive_ro: настоящий MCP initialize/list/resolve/read; RO INSERT отвергнут с нужным SQLSTATE, ai_* недоступны. tg_map_rw: проверка права записи без данных (`INSERT ... SELECT ... WHERE false` в ROLLBACK) либо один согласованный sync только текущего allowlist.
- Baseline public counts/PK и check-archive-mcp.sh зелёные. Записать роль/DB/address/время/положительный и отрицательный результат, состояние приложения, HBA SHA до/после. Не сохранять секреты в выводе.

## 5. Откат

**Триггеры:** ошибка parse/order/SHA drift перед изменением — СТОП без reload; после применения — любой неожиданный auth/application/replication отказ, потеря recovery-пути, ошибка reload/журнала, неожиданный успех negative probe либо отсутствие доказательств свежего подключения. Не расширять пилот. Если после записи файла parse не прошёл, вернуть только собственный diff до попытки reload. Если reload мог уже состояться, выполнить проверенный обратный diff и повторный reload.

**Доказательства отката:** сохранить SHA и parse текущего HBA перед откатом, точный own-lines reverse diff и SHA после него, результат reload, журнал PostgreSQL с отметкой времени, повторный pg_hba_file_rules без error, fresh reconnect затронутого приложения и независимый sudo/peer recovery-вход; для replication-шага — свежие replication/WAL receiver/slots/standby результаты. Сравнить восстановленные строки с pre-step backup; при отсутствии чужих правок должен совпасть SHA всего файла, при их наличии — доказать точное восстановление только собственных строк и сохранность чужого diff. Без этих проверок rollback не объявлять успешным.

Для пилота вернуть только две добавленные строки соответствующей роли, сохраняя чужие правки. Перед reload снова parse; после него проверить НОВЫЕ подключения приложения и аварийный sudo-путь.

Для общего закрытия: из отдельной root-сессии восстановить HBA из НОВОГО PHASE_E_RB с исходными postgres:postgres/0600, затем только reload. Полное восстановление файла допустимо, если после backup не было чужих изменений; иначе сначала точечный обратный diff. Если SQL-аварийный путь потерян, root может восстановить файл и выполнить `sudo systemctl reload postgresql`, без рестарта и без чтения чужих секретов.

Конфиги/pgpass/db.env откатывать только в изменённых ключах по закрытым копиям, не перетирать новые чужие записи. Записи кэша и public-данные не откатываются и не удаляются ради HBA. globals.sql целиком НЕ импортировать: это затронет чужие роли.

Если E3 задавал пароли postgres/voyager, возврат PASSWORD NULL допустим только этим двум ролям по зафиксированному исходному состоянию и вместе с возвратом HBA в trust; иначе TCP-вход останется невозможным. Пароли infosoft/maymun/telegram_user не менялись — откатывать их нечего. TG-роли не ротировались.

## 6. Что нельзя обещать/делать в разрешённых границах

- Нельзя восстановить неизвестный старый пароль из SCRAM-hash. Если сохранённые infosoft/maymun/telegram_user credentials не подходят или не хватает права/доступа к источнику, нужно остановиться и получить действующий источник от владельца, не менять эти пароли.
- Нельзя гарантировать работоспособность неидентифицированных/выключенных потребителей только по отсутствию pg_stat_activity. До общих строк нужны подтверждённые читатели конфигов и fresh reconnect.
- Нельзя исправлять совместимость выдачей новых ai_*/public grants: они запрещены, а требуемые права telegram_user уже есть. Не менять пароли чужих ролей, не делать restart PostgreSQL/LazGram, не делать NOLOGIN replicator без отдельного GO.
- Нельзя считать passfile presence/verifier match/успех при trust доказательством обязательного пароля. Это доказывается только после соответствующего HBA reload отрицательной и положительной проверками.

## 7. Предлагаемая формулировка GO

«Разрешаю фазу E по этому плану: закрытые свежие backup; E3 только postgres/voyager (либо явно выбранный peer-only вариант); перевод проверенных Sammaryhelper-конфигов на существующий telegram_user без новых grants; per-role SCRAM с reload и fresh positive/negative probes; общие6строк только после успешных per-role/application/Unix/replication gates; rollback при любом сбое. infosoft/maymun/telegram_user passwords не менять, replicator не отключать, restart не делать». До такого решения применяется только read-only инвентаризация; ни один HBA diff этим документом не применён.

Доказательства: phase-e-db-inventory.json, phase-e-config-audit.json, phase-e-privileges.json, phase-e-sequence-privileges.json, phase-e-services-paths.txt, phase-e-hba-proposal.json и оба proposed.patch в `/tmp/tg-archive-stage2-evidence`; копии сохраняются в RB вне repo. Пароли/хеши/переписка в этих артефактах отсутствуют.
