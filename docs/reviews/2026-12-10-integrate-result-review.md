# Независимое ревью результата integrate — 10.12.2026

## Вердикт

**PASS.** Дефектов P1, P2 и P3 не найдено.

## Объект и граница проверки

- Ветка: `origin/feat/integrate-devin`.
- Закреплённый SHA: `19e88e7f9d29242e89a7d8c7e5724bb8851737c5`; `git ls-remote` подтвердил, что ветка указывает именно на него.
- Merge-base с `main`: `4667558f72f58ca21df1932739aef2a5abe0d6c5`.
- Проверялся только diff против merge-base, через read-only команды Git. Код, тесты, продукт и сеть не запускались.
- Контракт: `docs/plans/2026-12-09-integrate-spec.md` v3 plus стыки core/collect/channel/score-export и документированные в задании решения оркестратора о переписывании `tests/test_cli.py` под реальный контракт и о JSON-выводе `init-db`.

Состояние основного checkout в начале: `HEAD=4667558f72f58ca21df1932739aef2a5abe0d6c5`, ветка `main`; `git status --porcelain` уже показывал ` M docs/plans/2026-12-10-review-integrate-result.txt` до начала ревью. Проверяемые файлы reviewer не изменял; по прямому указанию координатора создан только этот отчёт `docs/reviews/2026-12-10-integrate-result-review.md`.

Состояние основного checkout в конце: `HEAD=4667558f72f58ca21df1932739aef2a5abe0d6c5`, ветка `main`; `git status --porcelain`: ` M docs/plans/2026-12-10-review-integrate-result.txt` (pre-existing, reviewer не трогал) и `?? docs/reviews/2026-12-10-integrate-result-review.md` (этот отчёт, создан по прямому указанию координатора).

## Проверенное соответствие

### 1. CLI-контракт

Нарушений не найдено.

- Все шесть подкоманд присутствуют и компонуются через модульные `register(subparsers)`: `init-db` в `agents_parser/cli.py:51-53`, затем `collect`, `parse`, `extract`, `score`, `export` в `agents_parser/cli.py:55-59`.
- `--db-path` есть у всех команд; help централизованно документирует default `data/leads.db` относительно текущего cwd: `agents_parser/cli.py:16-21,40-44,60`.
- Аргументы и defaults соответствуют постановке: `collect --seed-file/--limit` (`agents_parser/collect.py:491-495`), `parse --limit/--max-pages` с default 1 (`agents_parser/channel.py:618-621`), `extract` (`agents_parser/extract.py:234-238`), `score` (`agents_parser/score.py:134-138`), `export --out-dir` с default `data/export` (`agents_parser/export.py:209-214`).
- `--limit` и `--max-pages` проходят проверку на положительное целое; 0 и отрицательные значения завершаются ошибкой argparse с кодом 2: `agents_parser/cli.py:71-75`, покрытие `tests/test_cli.py:187-197`.
- Успешные обработчики печатают одну строку JSON в stdout: `agents_parser/collect.py:482`, `agents_parser/channel.py:608`, `agents_parser/extract.py:228`, `agents_parser/score.py:130`, `agents_parser/export.py:205`; `init-db` печатает согласованную JSON-форму в `agents_parser/cli.py:36`.
- stderr на успешной цепочке проверяется пустым в `tests/test_integration.py:63-70`.
- Несуществующая, битая, не-sqlite и лишённая проектной схемы БД даёт понятное stderr-сообщение без traceback; exit 2 для collect/parse/extract/score и exit 3 для export: `agents_parser/cli.py:78-97,115-123`, покрытие `tests/test_cli.py:56-126,149-170`.
- Явный `ExportError` перехватывается отдельно и отображается в exit 3: `agents_parser/cli.py:125-132`.
- Отсутствующий seed-file даёт понятную ошибку exit 2 без traceback: `agents_parser/cli.py:100-106,120-123`, покрытие `tests/test_cli.py:128-146`.

### 2. Сквозной тест и фикстуры

Нарушений не найдено.

- Сквозная цепочка вызывается in-process через `cli.main(argv)` и настоящий argparse: `tests/test_integration.py:63-70`. Прямых runner-вызовов в обход CLI в сквозном тесте нет. Subprocess встречается только в отдельных тестах entrypoint/консоли `tests/test_cli.py`, не как механизм сквозного integration-теста.
- Первый шаг сценария — `init-db`: `tests/test_integration.py:165-167`; повторная полная цепочка также начинается с `init-db`: `tests/test_integration.py:112-115,275-276`.
- Seams collect/channel подменяются через `monkeypatch` и потому восстанавливаются после теста: `tests/test_integration.py:52-60`.
- Fake transport обслуживает все URL сценария: первая и вторая страницы seed-канала, три категории TLGRM и все auxiliary-каналы; неизвестный URL даёт осмысленную ошибку `unknown fixture URL`, которую Fetcher по контракту превращает в network_error: `tests/test_integration.py:24-49`.
- Oracle 1 реализован непусто: posts/leads/lead_hits проверяются точными и пороговыми условиями, posts=6>=3, leads=2>=2, lead_hits=2>0: `tests/test_integration.py:204-213`.
- Oracle 2 реализован: множество sources сравнивается точно с ожидаемым, seed/outbound/TLGRM found_via проверяются; service/private_c/invite исключены самим точным множеством и счётчиками skipped: `tests/test_integration.py:193-195,215-230`.
- Oracle 3 реализован: manually verified источник сохраняет status, first_seen и found_via после повторной цепочки: `tests/test_integration.py:169-184,293-296`.
- Oracle 4 реализован: `leads.mentions` сверяется с count lead_hits для каждого лида: `tests/test_integration.py:148-155,231,292`.
- Oracle 5 реализован: повторная цепочка не меняет counts sources/posts/leads/lead_hits, увеличивает fetch_log и сравнивает CSV по всем колонкам кроме last_seen через csv-модуль, включая число строк и порядок: `tests/test_integration.py:275-309`.
- Oracle 6 реализован: размеры CSV равны count таблиц и >0, first_source лидов — существующий username источника: `tests/test_integration.py:267-273`.
- Oracle 7 реализован: байтовые CSV-заголовки с BOM сверяются с точными списками score-export-spec, stdout каждой команды парсится как JSON, счётчики операций и exit 0 проверяются: `tests/test_integration.py:63-70,134-139,188-202,242-266`.
- Обязательный минимум фикстур соблюдён: seed-канал содержит 4 поста на первой странице и 2 на второй; контакты рядом с cash keywords в постах 101-102; outbound в посте 103; service/private_c/invite negative в посте 104; кириллица и HTML entities присутствуют: `tests/fixtures/int_seed_channel.html:13-36`, `tests/fixtures/int_seed_channel_page2.html:12-23`.
- TLGRM-фикстура содержит карточки/ссылки минимум для двух кандидатов, включая внутреннюю форму `/channels/@...`, прямую `t.me` и `tg://resolve`: `tests/fixtures/int_tlgrm_crypto.html:6-15`.

### 3. Границы файлов

Нарушений не найдено. Diff содержит ровно:

- `agents_parser/cli.py` — разрешённая полная пересборка CLI;
- `agents_parser/score.py` — только разрешённое устранение временного дубля CASH_KEYWORDS импортом из extract;
- `tests/test_integration.py` — разрешённый сквозной тест;
- `tests/fixtures/int_*.html` — разрешённое семейство фикстур;
- `docs/runbooks/quickstart.md` — разрешённый runbook;
- `tests/test_cli.py` — документированно разрешённое обновление под реальный контракт.

Посторонних модулей, `data/`, новых зависимостей, мусорных файлов или секретов в diff нет. Изменение `tests/test_cli.py` не ослабляет покрытие: старые ожидания заглушек заменены более строгими проверками композиции, exit-кодов, отсутствия traceback, положительных integer-флагов, help и entrypoint (`tests/test_cli.py:41-258`).

### 4. Стыки версий

Нарушений не найдено.

- `run_parse(conn, fetcher, source_limit=None, max_pages=1)` содержит `max_pages` в сигнатуре: `agents_parser/channel.py:500`.
- collect и channel создают Fetcher через module-level `transport_factory`/`sleeper_factory` с вызовом фабрики без аргументов и None-путём по умолчанию: `agents_parser/collect.py:474-476`, `agents_parser/channel.py:599-601`.
- Все register-функции только добавляют argparse-подкоманду и `set_defaults`; открытия БД, чтения seed-файлов, создания Fetcher или каталогов при регистрации нет: `agents_parser/collect.py:486-496`, `agents_parser/channel.py:616-622`, `agents_parser/extract.py:234-238`, `agents_parser/score.py:134-138`, `agents_parser/export.py:209-214`.
- Временный дубль `CASH_KEYWORDS` устранён: `agents_parser/score.py:18` импортирует список из `agents_parser/extract.py`; отдельного списка в score.py нет.

### 5. Запрет сети

Нарушений не найдено. В добавленном integration-тесте collect/parse работают только через подменённые seams и fixture transport. Добавленные subprocess-проверки `tests/test_cli.py` запускают только `init-db`, `--help` и ошибку несуществующей БД — сетевых шагов они не вызывают. Живого GET, обращения к внешнему сокету или кода обхода сетевого запрета в diff не обнаружено.

### 6. quickstart.md

Нарушений не найдено.

- Точные команды полной цепочки и вариант с явными путями: `docs/runbooks/quickstart.md:7-31`.
- Масштабирование через `--limit`, `--max-pages`, свой seed-file: `docs/runbooks/quickstart.md:33-60`.
- Чтение CSV, формат BOM/UTF-8/разделитель/CRLF и first_source: `docs/runbooks/quickstart.md:61-70`.
- Точная sqlite3-команда пометки verified по username: `docs/runbooks/quickstart.md:72-80`.
- fetch_log как доказательная база и команды чтения/сводки: `docs/runbooks/quickstart.md:82-99`.
- Ограничения v1, включая чаты, invite и redirect-источники: `docs/runbooks/quickstart.md:100-107`.
- Раздел первого живого прогона с gate, владельцем, параметрами и ссылками на процедуру: `docs/runbooks/quickstart.md:108-118`.

### 7. Качество тестов и содержимое diff

Тесты не тривиальны и не выглядят фальшиво зелёными: они проверяют точные множества источников, точные счётчики возвратов, сохранение verified, идемпотентность, байтовые заголовки CSV, порядок и равенство CSV-строк, пустой stderr и отсутствие network_error. Ослабления `tests/test_cli.py` нет; наоборот, устаревшие ожидания заглушек заменены проверками реального поведения. Секретов, токенов, пользовательских данных, новых зависимостей и мусора в diff не обнаружено.

## Что запускалось

- Только read-only команды Git: `git ls-remote`, `git rev-parse`, `git merge-base`, `git cat-file`, `git diff`, `git log`, `git show`, `git grep`.
- Файлы постановок и проектные документы читались напрямую.

## Что не проверялось

- pytest и любой код не запускались reviewer: задание прямо запрещает всё, кроме чтения; зелёный pytest на этом SHA уже перепроверен оркестратором.
- Живой прогон не выполнялся и не оценивался; он вне объёма integrate и принадлежит отдельной утренней процедуре с владельцем.
- Реальная разметка живых t.me/TLGRM не проверялась этим ревью.

## Дефекты

- P1: нет.
- P2: нет.
- P3: нет.
