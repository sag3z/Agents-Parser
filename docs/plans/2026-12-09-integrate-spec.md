# Постановка: integrate — сборка end-to-end и проверки без сети

**Версия 3 — переписана после spec-review 10.12 (BLOCK v2): фаза живого прогона выведена из объёма задачи — письменные правила владельца (orch-live-test, orca-team §2.4, owner-decisions) требуют записанного согласия владельца и gate-create, само-ответ оркестратора запрещён; живой прогон — утренняя процедура с владельцем, описана в § «После задачи». Закрыты: границы fixtures, контракт register/seam, проброс max_pages, непустые оракулы, точные живые критерии для утренней процедуры.**
**Уровень:** L2 (сборка и тесты без сети). Сеть в этой задаче **запрещена полностью** — даже один живой GET выходит за уровень.
**Исполнитель:** Devin `swe-2-1-max`, ветка `feat/integrate-devin`, worktree `integrate-devin`. Один writer.
**Читать до начала:** `AGENTS.md`, `.claude/skills/orch-executor/SKILL.md`, `docs/plans/2026-12-09-architecture.md`, `docs/plans/2026-12-09-recon-tme-format.md`, и авторитетные постановки модулей: core-spec (v2.3+), collect-spec (v2+), channel-spec (v2.1+), score-export-spec (v3+) — контракты точно как в них, включая согласованные поправки стыков (ниже § «Стыки версий»).

## Предусловие (проверить до начала — стоп и `ask` при нарушении)

В main приняты core, collect, channel-parse, score-export; `pytest` в main зелёный; `docs/plans/2026-12-10-recon-ext-selectors.md` в main.

## Стыки версий (согласованные контракты — проверить по main, при расхождении `ask`, не компенсировать молча)

1. `channel.run_parse(conn, fetcher, source_limit=None, max_pages=1)` — параметр max_pages существует в сигнатуре.
2. collect и channel экспонируют module-level seams `transport_factory` и `sleeper_factory` (по умолчанию `None`): их CLI-обработчики создают Fetcher с `transport = transport_factory() if transport_factory else <штатный>` и аналогично sleeper. Контракт фабрики: вызывается без аргументов, возвращает callable-transport по контракту core v2.3 (`callable(url, *, connect_timeout, read_timeout, max_bytes, user_agent) -> (status, headers, body_bytes)`), либо None-путь штатный.
3. Каждый модуль с командой экспонирует `register(subparsers)`, который: добавляет ровно одну подкоманду с именем и аргументами из настоящей постановки, связывает её обработчиком модуля через `set_defaults`. Вызов `register` не имеет побочных эффектов (не открывает БД, не создаёт Fetcher, не читает seed-файлы).
4. `CASH_KEYWORDS` — единственный источник в `extract.py`; `score.py` импортирует оттуда.

## Точные файлы (только эти)

- `agents_parser/cli.py` — полная пересборка: integrate — единственный writer; убирает заглушки core, компонует команды через `register(subparsers)` модулей
- `tests/test_integration.py` — сквозной тест
- `tests/fixtures/int_*.html` — фикстурная сеть (любое число файлов этого семейства)
- `docs/runbooks/quickstart.md` — runbook владельца
- разрешённые точечные правки модулей — **исчерпывающий список**: (а) устранение дубля `CASH_KEYWORDS`, если вдруг остался (единый источник `extract.py`); (б) согласование сигнатуры `register` с § «Стыки версий» п.3, если модульная реализация отклонилась. Любая другая правка чужого модуля — `ask` до правки. Каждая точечная правка — с причиной в отчёте
- живых данных в этой задаче нет — `data/` не создавать и не коммитить

## Исполняемый CLI-контракт (точный, проверяется тестами)

`python -m agents_parser <cmd>`; все команды принимают `--db-path` (default `data/leads.db` от текущего cwd, задокументирован в help каждой):

- `init-db` — как в core.
- `collect [--seed-file PATH] [--limit N]` — обработчик collect: открывает conn, создаёт Fetcher через свои seams, вызывает `collect.run(conn, fetcher, seed_file, limit)`; `--seed-file` default — пакетный `seeds_default.txt`; stdout — одна строка JSON возврата run; exit 0 при успехе, 2 при программной ошибке. Отсутствующий seed-file: stderr с причиной, exit 2 (не traceback).
- `parse [--limit N] [--max-pages M]` — `channel.run_parse(conn, fetcher, source_limit=N, max_pages=M)`; stdout — JSON возврата; exit как выше.
- `extract` — `extract.run_extract(conn)`; stdout — JSON возврата.
- `score` — `score.run_score(conn, reference_time=datetime.now(timezone.utc))`; stdout — JSON.
- `export [--out-dir PATH]` — `export.run_export(conn, out_dir)`; default `data/export`; stdout — JSON; понятное исключение БД (по контракту export) — stderr с причиной, exit 3.
- `--limit`/`--max-pages` — положительные int: 0 и отрицательные — ошибка argparse exit 2 (реализовать типом/проверкой).
- Битая/несуществующая БД на командах кроме init-db/export: понятное stderr-сообщение, exit 2 — не голый traceback.
- stderr — только ошибки, не прогресс.

## Сквозной тест `tests/test_integration.py` — точные требования

- **Через реальный argparse:** вызов `cli.main(argv)` in-process (НЕ subprocess — monkeypatch seams в дочерний процесс не проникает; способ зафиксирован: in-process `cli.main`, парсинг аргументов настоящий). Прямой вызов runner-функций в обход CLI — дефект теста. Первый шаг каждого сценария — `init-db`.
- **Seam:** перед вызовами тест подставляет fake в `collect.transport_factory` и `channel.transport_factory` (и sleeper-фабрики для скорости), после — восстанавливает (monkeypatch/finally). Fake transport обслуживает `t.me/s/<seed>` и `tlgrm.ru` из `tests/fixtures/int_*.html`; неизвестный URL — осмысленный отказ по контракту transport core.
- **Содержание фикстур (обязательное — обеспечивает непустые оракулы):** минимум один seed-канал с ≥3 постами, из которых ≥2 содержат контакты (username/ссылки) рядом с CASH_KEYWORDS в окне контекста — так, чтобы extract детерминированно давал ≥2 лида; ≥1 пост со ссылкой на другой канал (outbound-кандидат); ≥1 пост со ссылкой вида service/private_c/invite (negative — не должен стать source); одна TLGRM-фикстура-карточка с ≥2 ссылками-кандидатами. Кириллица и entities в текстах — включить.
- **Oracle-проверки (все обязательны, пустой результат не проходит):**
  1. после полной цепочки init-db→collect→parse→extract→score→export: `count(*) posts > 0`, `count(*) leads > 0`, `count(*) lead_hits > 0` — точные пороги из содержания фикстур (posts ≥ 3, leads ≥ 2);
  2. sources содержат seed-строки и outbound-кандидатов из фикстур; service/private_c/invite не попали в sources;
  3. verified-источник (подсаджен вручную до повторной цепочки) сохранил verified, first_seen, found_via;
  4. `leads.mentions == (SELECT COUNT(*) FROM lead_hits WHERE lead_id=leads.id)` для каждого лида;
  5. повторная цепочка: count(*) posts/leads/lead_hits/sources не изменились, count(*) fetch_log вырос; CSV повторного прогона сравниваются с первыми по всем колонкам КРОМЕ `last_seen` (last_seen семантически обновляется повторным прогоном — это не дефект; сравнение парсингом csv-модуля по колонкам, остальные поля равны точно, число строк и порядок совпадают);
  6. first_source в leads.csv — username существующего источника из sources.csv (join сходится); число строк данных leads.csv == count(*) leads и > 0; число строк sources.csv == count(*) sources и > 0;
  7. CSV заголовки — байт-в-байт по score-export-spec; stdout каждой команды парсится как JSON и содержит счётчики своей операции; exit-коды успешной цепочки == 0.
- Тест перебирает все 6 подкоманд — ни одна не пропущена в композиции.

## Runbook quickstart.md — минимум

Точные команды цепочки; масштабирование объёма (--limit, --max-pages, свой seed-file); как читать CSV; как пометить источник verified (точная sqlite3-команда UPDATE по username — зафиксировать в runbook); fetch_log как доказательная база; известные ограничения v1 (чаты не парсятся, invite не раскрываются, redirect-источники перезапрашиваются); раздел «первый живой прогон» — ссылка на утреннюю процедуру ниже.

## После задачи (НЕ входит в объём исполнителя — для оркестратора и владельца)

**Живой мини-прогон — утренняя процедура с владельцем, по orch-live-test полностью:** владелец доступен, gate-create оформлен, scope записан владельцем. Исполнителю этой задачи запрещено выполнять или инициировать её любым способом, включая ask «go?» с заранее предписанным ответом.

Параметры процедуры (готовы к утру, чтобы решение владельца было единственным шагом):

- только GET публичных страниц t.me и tlgrm.ru; темп ≥3 с на запрос к хосту; потолок 250 запросов суммарно;
- цепочка: init-db → collect (полная затравка) → parse --limit 15 → extract → score → export;
- капча/429/403 — стоп, не обходить; не более 3 повторов, каждый с новой гипотезой;
- критерии (точные; имена — по возврату collect.run): `seed_pages_ok` — одноимённый счётчик collect, число seed-строк, чей первый GET вернул 200 и распарсенную broadcast-страницу (из возврата collect/fetch_log), порог ≥ 10 из parseable-подмножества затравки (боты и группы в затравке штатно дают redirect — они не считаются ни в числитель, ни в знаменатель; классификация по redirect-матрице channel-spec); `candidates_total` — count(*) sources сверх seed-строк (seed-строки — точное множество username из seeds_default.txt после нормализации core), порог ≥ 10 или объяснение с классификацией внешний-сбой/дефект; постов ≥ 50 суммарно или объяснение; лидов ≥ 5 или объяснение; CSV не пусты, join first_source сходится; повторный прогон — count(*) posts/leads/lead_hits не падают и не плодят дублей (новые посты между прогонами допустимы: критерий — отсутствие дублей по post_key и согласованность mentions/lead_hits);
- сохранение: `data/leads.db` и `data/export/*.csv` копируются в основной checkout `data/` до удаления worktree;
- evidence без личных @username в git и отчётах.

## Предел попыток

2 итерации на класс дефекта в тестах; неизвестный исход — стоп и отчёт.

## Отчёт

worker_done: outcome, SHA, числа pytest, перечень точечных правок модулей с причинами, что не проверено, что осталось (в т.ч. явно: живой прогон не выполнялся — утренняя процедура).
