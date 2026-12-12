# tg-archive: точка отката второй части

Исходный HEAD: d47e16f1fb21f3796496a7070d79aa6ab42ba928 (master не меняется).
Рабочая ветка: feature/tg-archive-stage2.
Тег: tg-archive-stage2-before-20261211T082132799506Z.
Закрытая точка отката: /home/voyager/backup/tg-archive-stage2-20261211T082132799506Z (0700).
Состав и точечный откат этапов 0–6: ROLLBACK.md, manifest/SHA256SUMS.json вне репозитория.
Сохранены tg_map/full dump, globals, pg_hba, MCP-конфиги включая Codex, units, chats.json, pgpass/db.env.
Пароли и содержимое пользовательских конфигов в репозиторий не включены.

Восстановление tg_map schema/data проверено на отдельной scratch БД, с public.dialogs schema only.
ai_* не импортировались; scratch БД удалена. Лог: restore-test.txt в точке отката.
Исходный venv не изменён: pip недоступен, 29 пакетов инвентаризированы по dist-info/METADATA.

Первый гейт: exit1, public 2018|88034|221 против устаревших 2010|49607|221; initial-gate-output.txt.
По решению лида гейт обновлён отдельно: явный public-baseline.json с объектом кластера/БД и PK.
Новый гейт exit0, counts 2018|88034|221, исходные PK сохранены; new-gate-output.txt.
Запуск: TG_ARCHIVE_BASELINE=<rollback>/public-baseline.json bash scripts/check-archive-mcp.sh.
Baseline сам по себе не меняет данные и не разрешает удаление исходных строк.

Открыто: chats.json содержит 9 chat_id, актуальное задание упоминает 15. Не добавлять IDs наугад.
Закрытие trust, смена паролей чужих ролей, restart, push/PR запрещены без отдельного разрешения.
