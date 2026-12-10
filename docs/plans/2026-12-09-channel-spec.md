# Постановка: channel-parse — парсер публичных страниц каналов и извлечение лидов

**Версия 2 — переписана после spec-review 10.12 (BLOCK): закрыты контракты run/extract, идемпотентность через lead_hits, сетевой путь, детерминизм эвристик, post dict, forwarded, предел попыток.**
**Уровень:** L2. **Блокировка:** продукт.
**Исполнитель:** Devin `swe-2-1-max`, ветка `feat/channel-devin`, worktree `channel-devin`. Один writer.
**Читать до начала:** `AGENTS.md`, `.claude/skills/orch-executor/SKILL.md`, `docs/plans/2026-12-09-architecture.md`, **`docs/plans/2026-12-09-core-spec.md` v2.1 — обязателен (lead_hits, upsert-контракты, Fetcher)**, **`docs/plans/2026-12-09-recon-tme-format.md` — факты разметки** (отсутствует/не принят в main — стоп, `ask` оркестратору).

## Цельный результат

Модули `agents_parser/channel.py` и `agents_parser/extract.py` с точными контрактами ниже. Приёмка на уровне функций и интеграционных тестов pytest (НЕ через `python -m agents_parser parse` — команды подключает integrate; это сознательное решение после дефекта P1-3 первого ревью): интеграционный тест `test_integration_parse_extract` на замоканном fetcher прогоняет путь «источники в БД → страницы распарсены → посты записаны → лиды и хиты извлечены» и повторный прогон доказывает идемпотентность. pytest зелёный целиком.

## Точные файлы (только эти)

- `agents_parser/channel.py` — загрузка и разбор страниц канала + DB-runner `run_parse(conn, fetcher, source_limit=None) -> dict`
- `agents_parser/extract.py` — чистое извлечение + DB-runner `run_extract(conn) -> dict`
- `tests/test_channel.py`, `tests/test_extract.py`, `tests/test_integration_parse_extract.py` (+ фикстуры HTML с префиксом channel_ в `tests/fixtures/`)
- оба модуля экспонируют `register(subparsers)` для integrate (в этой задаче вызывается только тестом существования)

**`agents_parser/cli.py` и core-модули НЕ трогать.** Пагинация `?before=` подтверждена разведкой и разрешена в рамках `max_pages`; видимое без пагинации — ~20 последних постов; что недоступно без аккаунта — история чатов, это ограничение в docstring и отчёте.

## Контракт channel.py

- `parse_channel_page(html: str) -> ChannelPage` — чистая функция разметки (факты классов/тегов — из recon-документа). `ChannelPage` — dataclass: `title, description, subscribers: int|None, posts: list[PostDict], not_found: bool`.
- `PostDict` — точный контракт для upsert_posts: `{'post_id': int (обязателен), 'date': str|None ISO, 'text': str (может быть ''), 'views': int|None}`. Пост без post_id (битая разметка) НЕ попадает в список — пропускается со счётчиком `skipped_no_id` (иначе один битый пост откатит всю пачку — известное свойство core). Тест: фикстура с битым постом — пачка записана без него.
- **Контракт `text` (v2.1, решение оркестратора X-3):** `text` = видимый текст поста: теги stripped, сущности unescaped (`html.unescape`), `<br/>` → перевод строки. Дополнительно все href из `<a>` внутри HTML поста, ведущие на t.me/tg:// (кроме href = ссылка на сам пост — callback-заглушка по recon), дописываются в конец text, каждый с новой строки. Обоснование: схема posts фиксирована core (нет колонки ссылок); extract.py тогда НЕ разбирает HTML вообще — все t.me-ссылки гарантированно присутствуют в text как токены, включая спрятанные в anchor. Разделение ответственности: channel.py — эксперт разметки, extract.py — чистый текстовый анализ. Собственный текст bubble поста выбирается точным селектором из `docs/plans/2026-12-10-recon-ext-selectors.md` (ответы/embedded-разметка НЕ должна попадать в text — negative-фикстура с quoted-ссылкой/keyword обязательна); если файл отсутствует или не принят в main — стоп, `ask` оркестратору.
- `run_parse(conn, fetcher, source_limit=None) -> dict`: выбирает источники `status IN ('candidate','verified')` в порядке `score DESC, username ASC` (стабильно), лимит — первые N. Для каждого: GET `https://t.me/s/<username>` ЧЕРЕЗ переданный fetcher (инъекция обязательна — тесты без сети), обработка исходов:
  - outcome ok + not_found в разметке (или 404) → `set_source_status dead`, посты не пишутся, счётчик dead;
  - outcome redirect → redirect НЕ фолловится fetcher'ом по контракту core; для t.me/s редирект по факту recon означает «не broadcast-канал» (несуществующий username или чат): источник пропускается со счётчиком `skipped_redirect`, НЕ dead. **Известная цена v1 (решение оркестратора X-1):** такие источники перезапрашиваются каждый прогон — по 1 запросу на источник, в пределах бюджета. Ветка `not_found → dead` выше — защитная для гипотетического 200-без-разметки, на практике почти недостижима. Статус not_channel/dead-по-redirect НЕ вводить в v1: чаты ценны для этапа B; решение о терминальном статусе — по данным живого прогона (счётчик skipped_redirect в отчёте integrate);
  - outcome network_error/refused_blocked/refused_budget/captcha → пропуск со счётчиком по типу, статус источника НЕ меняется (transient ≠ dead — тест: 429 не делает источник dead);
  - ok → upsert_source (title/subscribers/description), upsert_posts пачкой, счётчики.
  - Возврат dict: `{'sources_ok': int, 'dead': int, 'skipped': dict, 'posts_new': int, 'requests': int}` (состав счётчиков зафиксировать в тесте).
- Пагинация: только если recon подтвердил механизм `?before=`; лимит страниц на источник — параметр `max_pages=1` по умолчанию (v1 собирает видимое). Превышение — не ошибка.

## Контракт extract.py — детерминированный

- `extract_leads(text: str) -> list[LeadCand]` — чистая функция. `LeadCand` dataclass: `type, handle, url, key, keywords, geo_tags, strength, context`.
- **Конструкция key (v2.1, по core v2.3):** для syntax username_link/post_link — `u:<username lowercase>`; для invite — `i:<hash как есть, case-sensitive>`. Тип в key НЕ входит: один контакт = один лид независимо от контекстной классификации в разных постах (upgrade type монотонный — контракт core). post_link-ссылка на канал и username_link того же канала — один и тот же key (лид один, хитов несколько).
- **Извлечение контактов:** все `extract_tme_links` из текста. Вход — всегда plain text поста по контракту `text` выше (v2.1: hrefs уже дописаны channel.py в текст поста токенами, HTML в extract не приходит вообще — ни regex по href, ни strip тегов в extract не нужны).
- **Классификация типа (детерминированная, в порядке применения):** syntax=invite → `invite`; username оканчивается на `bot` → `bot`; рядом (в пределах окна 120 символов в любую сторону от конца контакта) есть слово `канал`/`channel`/`subscribe`/`подпис` → `channel`; ключевых слов рядом нет вообще → контакт НЕ становится лидом (отсев шума: лид = контакт + хотя бы одно ключевое слово CASH_KEYWORDS в окне); иначе → `link`. user — только для явного контекста «писать/контакт/pm/лс» в окне.
- **strength** = число РАЗНЫХ сработавших CASH_KEYWORDS в окне (int 0..len), плюс 1 если есть geo-тег в тексте поста; диапазон и формула — в тестах.
- **CASH_KEYWORDS с продуктивными формами** (word-boundary, casefold; фиксированный список): mobcash, cash agent, cash agents, payment agent, payment agents, cashier, cashiers, кассир, кассиры, касса, депозит, депозиты, вывод, выводы, пополнение, пополнения, выплата, выплаты, deposit, deposits, withdrawal, withdrawals, p2p, agent program.
- **GEO_TAGS — канонический mapping** (lowercase ключи → тег): `gcash`→gcash, `bkash`→bkash, `nagad`→nagad, `upi`→upi, `pix`→pix, `usdt`→usdt, `bank transfer`/`банковский перевод`/`wire`→bank_transfer. В geo_tags пишутся только канонические формы.
- **context** — фрагмент текста вокруг первого ключевого слова, ≤200 символов, обрезка по границе слова.
- Несколько контактов в одном тексте — каждый свой LeadCand с собственным окном.
- Эмодзи/RTL/HTML-сущности — не падают; сущности декодируются (`html.unescape`) перед матчингом (тест с `&amp;` и RTL-меткой).

- `run_extract(conn) -> dict`: читает ВСЕ посты из БД и описания источников; для каждого текста — extract_leads; для кандидата: upsert_lead (core v2.3, с context и type-upgrade), затем insert_lead_hit с `post_key=str(post_id)` (для описаний — `post_key='desc'`). **Идемпотентность — инвариант стыка:** повторный run_extract на той же БД не меняет НИЧЕГО (mentions не растут, хитов не прибавляется, keywords не дублируются) — контрпример в интеграционном тесте. Возврат `{'leads_new': int, 'hits_new': int, 'texts_processed': int}`.
- **first_source_id** — source_id поста, где лид встретился впервые (upsert сам сохраняет первый по контракту core).
- **Forwarded-контент:** если recon показал, что forwarded-посты размечены отдельно — источник пересылки (канал-оригинал) извлекается как кандидат syntax username_link и записывается В LEADS как остальные контакты (НЕ в sources — sources наполняет только collect; задокументированная граница сущностей). Если разметки нет — не реализовывать, записать в отчёт.

## Предел попыток

2 итерации на класс дефекта; неизвестный исход эвристики после 2 подходов — стоп и отчёт, не подбирать бесконечно.

## Проверки и отчёт

pytest зелёный целиком, сети в тестах нет, живой прогон запрещён. worker_done: outcome, SHA, числа pytest, что осталось.
