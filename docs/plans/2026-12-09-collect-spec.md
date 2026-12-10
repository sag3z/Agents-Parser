# Постановка: collect — сборщик кандидатов-источников Telegram

**Версия 2 — переписана после spec-review 10.12 (BLOCK): закрыты cli-противоречие (приёмка на уровне функций), контракт seed-file, стык norm/схемы, lifecycle Fetcher, матрица сетевых исходов, бюджетная дисциплина, пути записи в БД, явные инварианты тестов.**
**Уровень:** L2 (сетевая логика не реализуется — только потребление инъецированного Fetcher). **Блокировка:** продукт.
**Исполнитель:** Devin `swe-2-1-max`, ветка `feat/collect-devin`, worktree `collect-devin`. Один writer.
**Читать до начала:** `AGENTS.md`, `.claude/skills/orch-executor/SKILL.md`, `docs/plans/2026-12-09-architecture.md`, **`docs/plans/2026-12-09-core-spec.md` v2.1 — контракты БД/norm/Fetcher, обязателен**, **`docs/plans/2026-12-09-recon-tme-format.md` — факты разведки §5–§6** (отсутствует/не принят в main — стоп, `ask`), `docs/plans/2026-12-09-first-source-research.md` — раздел «Seed-юзернеймы» (точные затравочные username уже там).

## Цельный результат

Модуль `agents_parser/collect.py` с точными контрактами ниже + пакетная затравка. Приёмка на уровне функций и тестов pytest (НЕ через `python -m agents_parser collect` — команды подключает integrate; сознательное решение, как в channel-spec v2): интеграционный тест на замоканном fetcher прогоняет «seed-file → fetch → кандидаты в sources» и повторный прогон доказывает идемпотентность. pytest зелёный целиком.

## Точные файлы (только эти)

- `agents_parser/collect.py` — экспонирует `run(conn, fetcher, seed_file, limit=None) -> dict` и `register(subparsers)` (в этой задаче register проверяется только тестом существования и не падения на пустых аргументах-пустышках)
- `agents_parser/seeds_default.txt` — затравка из раздела «Seed-юзернеймы» first-source-research: каналы/группы и конкуренты; боты включаются — они валидные кандидаты-источники среды; формат ниже
- `agents_parser/tlgrm.py` — разбор страниц каталога TLGRM (отдельный модуль, чтобы collect.py не распухал; тот же writer, те же границы)
- `tests/test_collect.py`, `tests/test_tlgrm.py` (+ фикстуры HTML с префиксом collect_/tlgrm_ в `tests/fixtures/`)

**`agents_parser/cli.py` и core-модули (`db.py`, `norm.py`, `fetch.py`) НЕ трогать.** Нужен другой интерфейс core — `ask` оркестратору, не обходить.

## Контракт seed-file — точный

- Одна строка = один кандидат: либо голый username (`mobcashchannel`), либо t.me-URL любой формы из accept-матрицы norm. Регистр сохраняется как написано, нормализация — в norm.
- Строки от `#` (после strip) — комментарии; пустые строки пропускаются. Инлайн-комментариев нет.
- Невалидная строка (не разбирается norm в username_link/post_link) — пропуск со счётчиком `seed_bad_lines`, НЕ падение. `post_link` в затравке — принимается по username (как в accept-правилах ниже).
- **Сами seed входят в sources**: upsert с `found_via='seed'`, status candidate (upsert сам сохраняет verified по контракту core).
- `limit` (параметр run, не CLI в этой задаче) — максимум строк seed-file, обрабатываемых за прогон (после отбрасывания комментариев/пустых), `None` = все. Нужен для малых тестовых прогонов. Не путать с бюджетом запросов Fetcher.

## Контракт collect.py — точный

`run(conn, fetcher, seed_file, limit=None) -> dict` — **fetcher инъецирован** (как в channel-spec: тесты без сети, владелец создания Fetcher — integrate/CLI). Последовательность строго:

1. **Seed-pass.** Для каждой обработанной строки: upsert_source (found_via='seed'). Затем GET `https://t.me/s/<username>` через fetcher — единственная цель fetch'а здесь: собрать outbound-ссылки и валидировать seed. Исходы — матрица ниже. Из тела (если ok и это разметка канала): извлечь ВСЕ t.me/tg:// ссылки из description, текстов постов, href `<a>` (включая link preview и inline buttons; href=сам пост — callback-заглушка, пропуск — факт recon) через `norm.extract_tme_links` после вытаскивания href regex'ом (правило как в channel-spec: href сначала, потом plain-проход; разделяемая приватная функция в collect.py допустима, channel.py ей не пользуется — дублирование осознанное, интеграция не обязана унифицировать).
2. **TLGRM-pass.** Если fetcher ещё не исчерпал бюджет: GET `https://tlgrm.ru/channels/<category>` для категорий `crypto, finance, gaming` в этом порядке, по ОДНОЙ первой странице на категорию (без пагинации в v1 — бюджетная дисциплина; `?page=2+` не запрашивать). Разбор — tlgrm.py. Исходы — та же матрица.
3. **Запись кандидатов.** Каждый найденный username_link/post_link кандидат: upsert_source с `url='https://t.me/<username lowercase>'`, `found_via` по формату ниже, title/subscribers/description — ТОЛЬКО если они извлечены из той же страницы бесплатно (seed-страница для самого seed; TLGRM-карточка для tlgrm-кандидатов); для outbound-кандидатов метрик нет — NULL, не выдумывать. **Обогащения кандидатов запросами НЕТ** — depth-0 дисциплина: кандидат записывается без единого дополнительного fetch; обогащение — работа parse-стадии позже (задокументировать в docstring).

**Возврат ровно:** `{'seeds_processed': int, 'seed_pages_ok': int, 'candidates_new': int, 'candidates_total': int, 'skipped': dict, 'requests': int}` — состав `skipped` (по типам исходов/классов) зафиксировать в тесте.

**found_via формат (строка; первый источник побеждает по контракту core — вручную не перезаписывать):** `seed` / `outbound:<username seed-источника>` / `tlgrm:<category>`. Кандидат, найденный в нескольких механизмах, — одна строка, первый found_via сохраняется (инвариант core, тест).

**Accept/reject кандидатов (табличные тесты):** принимаются syntax=username_link и post_link (по username); `bot`-суффикс — принимается без всякой пометки (found_via не для этого; финальный тип bot/user/chat/канал v1 сознательно не определяет — различение downstream по факту парсинга, задокументировать в docstring); invite (`t.me/+`, `joinchat`, `tg://join`) — пропуск со счётчиком `skipped_invite` (решение v1: без аккаунта invite не раскрывается и в `sources.username NOT NULL` не представим — известное ограничение, задокументировать); service/private_c/None — пропуск со счётчиком; external non-t.me ссылки — игнор молча.

## Контракт tlgrm.py — точный

`parse_tlgrm_category(html: str) -> list[dict]` — чистая функция. Из каждой `.channel-card`: username (из href карточки — формы: внутренняя `tlgrm.ru/channels/@<username>` — username после `@`; прямая `t.me/<username>`; `tg://resolve?domain=<username>`; invite-формы — пропуск со счётчиком), title, subscribers (развёрнутое число если есть в карточке, иначе None), description. Промо-дубликат внутри страницы — дедуп по lowercase-username, первая карточка побеждает. Пустое отдельное поле — не падение, поле None. Битая карточка без username — пропуск со счётчиком. Тесты на фикстурах tlgrm_*: обычная карточка, промо t.me-форма, tg://resolve-форма, invite-форма, дубль, пустые поля.

## Матрица сетевых исходов (общая для seed-pass и tlgrm-pass)

- `ok` (200) — обработка по назначению.
- `redirect` — цель НЕ фолловится (FetchResult не отдаёт Location — факт core, обход запрещён): источник/страница пропускается со счётчиком `skipped_redirect`. Для seed это значит «не /s/-канал» — статус seed НЕ меняется (не dead — v1-решение, согласовано с channel-spec: чат/переименованный ценен для этапа B).
- `network_error`, `captcha`, `refused_blocked` — пропуск со счётчиком по типу, статус источника не меняется, прогон продолжается со следующего.
- `refused_budget` — то же пропуск-счётчик плюс досрочное завершение циклов (нет смысла пробовать дальше); итоговый dict отражает частичную обработку — это НЕ ошибка run.
- `http_error` (не-captcha 4xx/5xx) — пропуск со счётчиком, статус не меняется.
- **Никаких прямых insert в fetch_log** — журнал ведёт только Fetcher (инвариант core). Никаких прямых UPDATE status — только `set_source_status` (в этой задаче не нужен вовсе).
- Завершение run — всегда возврат dict; исключения только за программные дефекты. «blocked/budget» — штатные исходы прогона, отражённые в счётчиках (снято старое противоречие «ненулевое завершение при blocked»: CLI-уровень решит сам в integrate по счётчикам).

## Инварианты-контрпримеры в тестах (обязательны явно)

1. Повторный полный run на той же БД с теми же моками — `candidates_new`=0 во второй прогон, count(*) sources не вырос, found_via первых источников не изменился.
2. verified-источник встречен как кандидат — status verified не тронут, first_seen не изменился.
3. Число строк fetch_log равно числу вызовов mock-transport — collect сам в журнал не пишет ничего.
4. Duplicate-кандидат: сначала богатый (tlgrm с метриками), потом бедный (outbound без метрик) — метрики не потерялись: опора на core-spec v2.2 (None при upsert_source не перезаписывает — collect просто передаёт None для отсутствующих данных).
5. Исходы fetcher redirect/network_error/http_error/captcha/refused_budget — матрица счётчиков корректна, ни один не роняет прогон, статусы источников не изменились.
6. Invite во всех формах (`t.me/+`, `joinchat`, `tg://join`) — посчитан и пропущен, в sources не попал.
7. TLGRM: promo-дубль схлопнут, invite-карточка пропущена, пустые поля не роняют разбор.
8. `limit=2` — обработано ровно 2 строки seed.
9. Сеть в тестах отсутствует полностью: любой реальный сокет — дефект класса «утечка сети».

## Предел попыток

2 итерации на класс дефекта; механизм разбора, не подтверждающийся фикстурой после 2 подходов, — стоп, отчёт с фактами. Неясное — `ask` до реализации.

## Проверки и отчёт

pytest зелёный целиком; живой прогон НЕ выполнять (это integrate). worker_done: outcome, SHA, числа pytest, счётчики по механизмам на моках, что осталось.
