# Agents-Parser: быстрый запуск конвейера

Этот runbook описывает локальную цепочку `источники → посты → лиды → скоринг → CSV`. Команды выполняются из корня проекта. Если `--db-path` не указан, БД создаётся и ищется как `data/leads.db` **относительно текущего рабочего каталога**; если `--out-dir` не указан, CSV пишутся в `data/export` относительно текущего рабочего каталога.

`collect` и `parse` обращаются к внешним публичным страницам. Не запускайте живую цепочку как проверку «попробовать»: первый живой запуск выполняется только по разделу «Первый живой прогон» ниже.

## 1. Полная цепочка команд

```bat
python -m agents_parser init-db
python -m agents_parser collect
python -m agents_parser parse --limit 15 --max-pages 1
python -m agents_parser extract
python -m agents_parser score
python -m agents_parser export
```

Те же команды с явными путями:

```bat
python -m agents_parser init-db --db-path data\leads.db
python -m agents_parser collect --db-path data\leads.db
python -m agents_parser parse --db-path data\leads.db --limit 15 --max-pages 1
python -m agents_parser extract --db-path data\leads.db
python -m agents_parser score --db-path data\leads.db
python -m agents_parser export --db-path data\leads.db --out-dir data\export
```

Каждая команда при успехе печатает в stdout ровно одну строку JSON и завершается кодом 0. `init-db` печатает путь в JSON-форме, например `{"db_path": "C:\\...\\data\\leads.db", "initialized": true}`; `initialized: true` означает, что схема проверена/создана и команда завершилась успешно, а не обязательно первое создание файла. Ошибки идут только в stderr: код 2 — ошибка команды или входных данных, код 3 — понятная ошибка экспорта/чтения БД для `export`.

Повторный запуск цепочки безопасен: посты, лиды, хиты и источники не дублируются, ручные статусы источников сохраняются. Поля `last_seen` обновляются, а `fetch_log` законно растёт, потому что повторный прогон снова выполняет внешние запросы.

## 2. Масштабирование объёма

- `collect --seed-file PATH` — использовать свой файл затравки вместо пакетного `agents_parser/seeds_default.txt`.
- `collect --limit N` — обработать не более N принятых строк затравки. Это ограничение входных строк, а не сетевого бюджета.
- `parse --limit N` — обработать не более N источников, выбранных по `score DESC, username ASC`.
- `parse --max-pages M` — для каждого источника запросить не более M страниц истории `t.me/s`; страницы 2+ используют параметр `?before=<post_id>`.
- `--limit` и `--max-pages` принимают только положительные целые числа.

Формат seed-file: одна строка — один username или одна t.me-ссылка на username/пост; пустые строки и строки, начинающиеся с `#`, пропускаются. Пример своего файла:

```text
# строки-комментарии начинаются с #
examplechannel
https://t.me/anotherchannel
```

Пример увеличенного, но всё ещё ограниченного прогона:

```bat
python -m agents_parser collect --seed-file my-seeds.txt --limit 20
python -m agents_parser parse --limit 50 --max-pages 3
python -m agents_parser extract
python -m agents_parser score
python -m agents_parser export --out-dir data\export-large
```

Сетевой темп и суточный/разовый бюджет контролирует `Fetcher`; команда не должна обходить 429, 403 или капчу.

## 3. Как читать CSV

`export` создаёт два файла:

- `sources.csv` — источники: username, title, subscribers, status, score, found_via, first_seen, last_seen;
- `leads.csv` — лиды: key, type, handle, url, score, status, keywords, geo_tags, strength, mentions, first_seen, last_seen, context, first_source.

Формат: UTF-8 с BOM, разделитель `;`, переводы строк CRLF. Такой файл обычно открывается в Excel с русской локалью без ручного импорта. Программно читайте его модулем `csv` с `encoding="utf-8-sig"` и `delimiter=";"`, а не разбиением строки вручную: значения могут содержать `;`, кавычки и переводы строки.

`first_source` в `leads.csv` — username источника из `sources.csv`, где лид был найден первым. `score` округлен до двух знаков. Пустое поле означает отсутствие данных, а не ошибку чтения.

## 4. Ручная пометка источника verified

Username в `sources` хранится в lowercase. Пометка выполняется точным SQL по username:

```bat
sqlite3 data\leads.db "UPDATE sources SET status='verified' WHERE username='examplechannel';"
```

Замените `examplechannel` на username из `sources.csv` без `@`. Повторные `collect`/`parse` не должны сбрасывать этот статус. Вернуть обычный статус можно тем же путём со значением `candidate`.

## 5. fetch_log как доказательная база

Каждый реальный внешний запрос и каждый синтетический отказ записывается в таблицу `fetch_log`: время, URL, HTTP-статус, число прочитанных байт и исход (`ok`, `redirect`, `http_error`, `network_error`, `captcha`, `refused_budget`, `refused_blocked`).

Последние записи:

```bat
sqlite3 data\leads.db "SELECT id, ts, url, status, bytes, outcome FROM fetch_log ORDER BY id DESC LIMIT 20;"
```

Сводка по исходам:

```bat
sqlite3 data\leads.db "SELECT outcome, COUNT(*) FROM fetch_log GROUP BY outcome ORDER BY outcome;"
```

`refused_budget` и `refused_blocked` означают, что запрос не выполнялся: это защитный отказ, а не внешний сбой. Заблокированный хост записан в `blocked_hosts`; снятие блокировки в v1 — только осознанная ручная правка БД после разбора причины.

## 6. Известные ограничения v1

- Публичные чаты не парсятся как история: без аккаунта доступна только preview-карточка чата, а не лента сообщений.
- Invite-ссылки (`t.me/+...`, `joinchat`, `tg://join`) не раскрываются и не становятся источниками: без аккаунта из них нельзя надёжно получить username.
- Источники, для которых `t.me/s/<username>` отвечает redirect, не считаются мёртвыми и не фолловятся; они будут перезапрашиваться при каждом прогоне в пределах бюджета.
- Кандидаты собираются depth-0: найденный username записывается без дополнительного обогащающего запроса, а его страница читается уже стадией `parse`.
- Счётчики подписчиков/просмотров на публичных страницах могут быть компактными округлениями (`12.3K`), а не точными числами.

## 7. Первый живой прогон

Первый живой прогон — отдельная процедура с владельцем по `orch-live-test`; он не является частью автономной интеграционной сборки и не должен начинаться без записанного согласия владельца и оформленного gate. Согласие и scope уже записаны в [owner-decisions](../plans/2026-12-09-owner-decisions.md), а точный порядок — в [плане живого мини-прогона](../plans/2026-12-10-live-run-plan.md); критерии дополнительно зафиксированы в [integrate-spec, раздел «После задачи»](../plans/2026-12-09-integrate-spec.md). Эти документы не разрешают запуск в обход оркестратора: старт возможен только после приёмки integrate, свежего зелёного полного pytest на закреплённом commit и gate-create при доступном владельце.

Параметры процедуры:

- только GET публичных страниц `t.me` и `tlgrm.ru`;
- темп не чаще одного запроса к хосту за 3 секунды, суммарный потолок 250 запросов;
- цепочка: `init-db → collect` с полной пакетной затравкой `→ parse --limit 15 → extract → score → export`;
- капча, 429 или 403 — стоп без обхода; не более трёх повторов, каждый только с новой гипотезой;
- результат сохраняется как `data/leads.db` и `data/export/*.csv`; в отчёты и Git не попадают личные username и пользовательские данные.
