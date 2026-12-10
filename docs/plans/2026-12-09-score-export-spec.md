# Постановка: score-export — скоринг лидов/источников и CSV-экспорт

**Версия 2 — переписана после первого spec-review (BLOCK); версия 3 (10.12) — после второго: усилен CSV injection (whitespace/full-width), первоисточник в leads.csv, унифицирован CASH_KEYWORDS, точные контракты run/экспорта, P3-края.**
**Уровень:** L2 (новая локальная логика, пользовательский формат; сети, ключей и опасных вызовов ОС нет). **Блокировка:** продукт.
**Исполнитель:** Devin `swe-2-1-max`, ветка `feat/score-devin`, worktree `score-devin`. Один writer.
**Читать до начала:** `AGENTS.md`, `.claude/skills/orch-executor/SKILL.md`, `docs/plans/2026-12-09-architecture.md`, **`docs/plans/2026-12-09-core-spec.md` (v2.1 — контракты БД и lead_hits, обязателен)**, `docs/plans/2026-12-09-first-source-research.md`.

## Цельный результат

Модуль `agents_parser/score.py` с функцией `run_score(conn, reference_time) -> dict` и модуль `agents_parser/export.py` с функцией `run_export(conn, out_dir) -> dict` по точным контрактам ниже. pytest зелёный. CLI-подключение — НЕ в этой задаче: требования stderr/exit-code/stdout для команд сняты с этой постановки и перенесены в integrate (где живёт cli.py); здесь приёмка на уровне функций и тестов.

## Точные файлы (только эти)

- `agents_parser/score.py`, `agents_parser/export.py`
- `tests/test_score.py`, `tests/test_export.py`

**Register (контракт стыков с integrate):** score.py экспонирует register(subparsers) с подкомандой `score` (аргумент `--db-path`, default `data/leads.db`); export.py — подкоманду `export` (аргументы `--out-dir` default `data/export`, `--db-path`); каждая связывается через `set_defaults` обработчиком модуля (открывает conn, зовёт run_*, печатает JSON возврата). register без побочных эффектов: не открывает БД, не создаёт каталогов. Сетевых seams у score/export нет — сети в них нет вовсе.

**`agents_parser/cli.py` НЕ трогать** — общий файл параллельных задач исключён из всех постановок; команды подключает integrate. Вместо этого каждый модуль экспонирует `register(subparsers)` — функцию, которая добавляет свою подкоманду в argparse (integrate вызовет её; в этой задаче она не вызывается ничем, кроме теста, проверяющего, что она существует и не падает на пустых аргументах-пустышках).

## Контракт score.py — точные формулы

Все пересчёты — чистые UPDATE поля score; **запрещено менять** status, first_seen, first_source_id, found_via, mentions, keywords, geo_tags, strength — тест: заполнить verified/contacted/rejected и first_*, прогнать score, проверить, что изменились только поля score. `run_score` завершается `conn.commit()` сам (владелец транзакции — runner) и возвращает dict ровно с ключами `{'sources_scored': int, 'leads_scored': int}` — зафиксировано тестом. «Последний пост» источника — max(posts.date) по его постам **среди валидных не-будущих дат**: битая (не парсится) или будущая (post.date > reference_time) дата ИСКЛЮЧАЕТСЯ из max, а не обнуляет его — смешанный случай «валидный свежий пост + битая строка» даёт freshness по валидному посту (точный табличный тест смешанного случая); если валидных дат нет вовсе — freshness-вклад 0, падения нет (тесты обоих случаев).

`reference_time` — обязательный параметр (datetime, UTC); CLI передаёт текущее время, тесты — фиксированное. Контракт детерминизма: одинаковая БД + одинаковый reference_time → одинаковые score (тест с fixed reference_time; поведение при разном reference_time задокументировано в docstring).

**score источника** = `log10(subscribers + 1) * 2.0` (subscribers NULL/0 → вклад 0) `+ freshness` `+ keyword_hits * 1.5` `+ leads_part`, где:
- `freshness` = 5.0 при последнем посте ≤7 суток от reference_time; 3.0 при ≤30 суток; 1.0 при ≤90 суток; иначе 0. Дата поста NULL или постов нет → 0.
- `keyword_hits` = число слов из фиксированного списка CASH_KEYWORDS (ниже), найденных в description канала (word-boundary, как в norm.match_keywords), максимум 5. description NULL трактуется как пустая строка — не падение, вклад 0 (обязательный тест: outbound-кандидат с NULL description проходит score без исключения).
- `leads_part` = `min(distinct_leads, 20) * 0.5 + min(hits_count, 50) * 0.1`, где distinct_leads — число РАЗНЫХ лидов, у которых есть hit в lead_hits с source_id этого источника, hits_count — число этих хитов (core-spec v2.1, таблица lead_hits — метрика ТОЧНАЯ, повторная находка лида в другом канале засчитывается каждому каналу по его хитам).

**score лида** = `min(strength, 10) * 1.0 + min(mentions, 20) * 0.3 + geo_bonus`, где:
- `geo_bonus` = 3.0 если в geo_tags есть любой из `gcash,bkash,nagad,upi` (Азия); 2.0 при `pix` (Латам); 0 иначе. Теги сравниваются lowercase-строками из канонического списка ниже; несколько тегов не суммируются — берётся максимум.
- Канонический список geo_tags (фиксирован, extract пишет только его): `gcash, bkash, nagad, upi, pix, usdt, bank_transfer`. **USDT и bank_transfer — глобальные признаки, geo_bonus НЕ дают** (записано, потому что ранняя редакция ошибочно считала их признаком США); язык в v1 не определяется и в скоринге не участвует.
- Анти-накрутка: все вклады с ограничением сверху, как записано (min-капы), дополнительных механизмов нет — документировать в docstring.

CASH_KEYWORDS — список БАЙТ-В-БАЙТ идентичен channel-spec v2 (single source в коде — extract.py, score импортирует его оттуда; если extract ещё не принят, score определяет список у себя и integrate устраняет дубль): mobcash, cash agent, cash agents, payment agent, payment agents, cashier, cashiers, кассир, кассиры, касса, депозит, депозиты, вывод, выводы, пополнение, пополнения, выплата, выплаты, deposit, deposits, withdrawal, withdrawals, p2p, agent program.

## Контракт export.py — точный

- Точные колонки `sources.csv`: `username, title, subscribers, status, score, found_via, first_seen, last_seen`. Точные колонки `leads.csv`: `key, type, handle, url, score, status, keywords, geo_tags, strength, mentions, first_seen, last_seen, context, first_source`. `first_source` — username источника по first_source_id (join-ключ к sources.csv по колонке username); NULL/висячая ссылка — пустая строка (тест fixture source+lead связывает оба файла). Заголовки сверяются тестом строка в строку. Сериализация: NULL → пустая строка; score — округление до 2 знаков (`round(x, 2)`); int как есть. Счётчик строк в stdout-заменителе возврата — только data-строки без заголовка.
- Разделитель `;` (русская локаль Excel), UTF-8 с BOM, CRLF-переводы строк csv-модуля Python, экранирование стандартное (QUOTE_MINIMAL). Порядок: score убывание, **tie-breaker — key/username по алфавиту** (стабильный порядок, тест).
- **CSV injection (усилено после ревью):** значение очищается так — из начала удаляются все whitespace/control-символы (пробел, tab, CR, LF, коды  -); если ПОСЛЕ этого первый символ ∈ `=`, `+`, `-`, `@` или их full-width варианты (`＝＋－＠`) — значение экспортируется с префиксом апострофа `'` (апостроф — митигирующая мера, ограничение документируется в docstring: Excel после save/reopen может трактовать иначе, поэтому дополнительно опасные префиксные whitespace/control удаляются из значения целиком — исходное удаление и есть вторая линия защиты). Табличные тесты сырой ячейки: `=HYPERLINK(..)`, `+cmd`, `-2+3`, `@sum`, `	=cmd`, `
+1`, `  =2`, `＝1+1` — все в файле не как формула.
- Колонка `context` берётся из поля `leads.context` БД (добавлено в core-spec v2.1); если поле пусто — пустая строка, не падение. Тест: лид с заполненным context экспортируется с ним.
- Пустая БД (нет строк) — файлы создаются с заголовками. **Контракт исключений — точный:** export.py определяет `class ExportError(RuntimeError)`; run_export бросает ExportError с текстом причины в точно двух классах случаев: (а) БД не существует, не открывается или не sqlite-файл (включая sqlite3.Error на первом читающем запросе); (б) out_dir недоступен для записи (os.makedirs/запись tmp дают OSError). Никакие другие исключения run_export не проглатывает и не маскирует под ExportError — программные дефекты всплывают как есть (тест: отсутствующая БД → ExportError; битый файл → ExportError; read-only out_dir → ExportError; текст сообщения содержит путь/причину). integrate перехватывает именно ExportError → exit 3. `out_dir` не существует — создаётся (`os.makedirs(exist_ok=True)`).
- Запись crash-safe: пишется `<name>.csv.tmp` и атомарно переименовывается поверх (`os.replace`); существующие файлы перезаписываются. Обрыв посередине — старый CSV остаётся целым (тест или обоснование в docstring).
- `run_export` завершается `conn`-транзакций НЕ управляет (только чтение), возвращает dict `{'sources_rows': int, 'leads_rows': int, 'out_dir': str}` — зафиксировано тестом. Никаких данных лидов/каналов в лог — только счётчики.

## Пограничные случаи (явные тесты)

- subscribers NULL, постов нет, дата битая — score считается без падения по правилам выше.
- keyword stuffing в description (одно слово 50 раз) — keyword_hits всё равно ≤5 (считаются разные слова, повторы одного слова не суммируются: каждое слово списка — максимум один hit).
- geo_tags с пробелами/верхним регистром в БД — сравнение lowercase после strip каждого тега.
- Поля с `;`, кавычками, переводом строки — корректный CSV round-trip (тест читает файл csv-модулем и сверяет значения).

## Предел попыток и стоп

- 2 итерации на класс дефекта при зелёном pytest; несогласие эвристики с фикстурой после 2 попыток — стоп, отчёт с фактами, подбор формул не продолжать.
- Неясное — `ask` до реализации.

## Проверки и отчёт

pytest зелёный целиком; сеть в тестах запрещена (не нужна вообще). Живой прогон не выполнять. worker_done: outcome, SHA, числа pytest, что осталось.
