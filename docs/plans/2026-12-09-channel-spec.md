# Постановка: channel-parse — парсер публичных страниц каналов и извлечение лидов

**Версия 2.2 — переписана после spec-review r2 10.12 (BLOCK): закрыты позиции матчей для окна (core v2.5), inline-подстановка href вместо дописывания в конец (близость к keywords сохраняется), счётчик битых постов в ChannelPage, точная матрица http_error, детерминированный порядок обхода, лестница классификации с точными маркерами, max_pages в сигнатуре и алгоритм пагинации, fail-closed при непредвиденной разметке, K/M-конверсия, состав возвратов, seams/register для integrate.**
**Уровень:** L2. **Блокировка:** продукт.
**Исполнитель:** Devin `swe-2-1-max`, ветка `feat/channel-devin`, worktree `channel-devin`. Один writer.
**Читать до начала:** `AGENTS.md`, `.claude/skills/orch-executor/SKILL.md`, `docs/plans/2026-12-09-architecture.md`, **`docs/plans/2026-12-09-core-spec.md` v2.5 — обязателен (lead_hits, upsert-контракты, Fetcher, позиции матчей TmeLink, транзакционная дисциплина)**, **`docs/plans/2026-12-09-recon-tme-format.md` и `docs/plans/2026-12-10-recon-ext-selectors.md` — факты разметки** (отсутствуют в main — стоп, `ask`).

## Цельный результат

Модули `agents_parser/channel.py` и `agents_parser/extract.py` с точными контрактами ниже. Приёмка на уровне функций и интеграционных тестов pytest (НЕ через CLI — команды подключает integrate): интеграционный тест `test_integration_parse_extract` на замоканном fetcher прогоняет путь «источники в БД → страницы распарсены → посты записаны → лиды и хиты извлечены» и повторный прогон доказывает идемпотентность. pytest зелёный целиком.

## Точные файлы (только эти)

- `agents_parser/channel.py` — загрузка и разбор страниц канала + DB-runner `run_parse`
- `agents_parser/extract.py` — чистое извлечение + DB-runner `run_extract`; здесь живёт `CASH_KEYWORDS` (single source, score импортирует отсюда)
- `tests/test_channel.py`, `tests/test_extract.py`, `tests/test_integration_parse_extract.py` (+ фикстуры HTML с префиксом channel_ в `tests/fixtures/`)

**`agents_parser/cli.py` и core-модули НЕ трогать.** Пагинация `?before=` подтверждена разведкой и разрешена в рамках `max_pages`; видимое без пагинации — ~20 последних постов; история чатов без аккаунта недоступна — ограничение в docstring и отчёте.

**Seams и register (стык с integrate):** channel.py экспонирует module-level `transport_factory = None` и `sleeper_factory = None` — CLI-обработчик создаёт Fetcher через них (`transport = transport_factory() if transport_factory is not None else None`, фабрика без аргументов возвращает callable-transport по core v2.3+); extract.py сети не имеет — seams не нужны. `channel.register(subparsers)` добавляет ровно подкоманду `parse` с аргументами `--limit` (int, default None), `--max-pages` (int, default 1), `--db-path` (default `data/leads.db`) и связывает через `set_defaults` обработчик (открывает conn, собирает Fetcher через seams, зовёт run_parse, печатает JSON возврата); `extract.register(subparsers)` — подкоманду `extract` с `--db-path` аналогично. register без побочных эффектов: не открывает БД, не создаёт Fetcher.

## Контракт channel.py

- `parse_channel_page(html: str) -> ChannelPage` — чистая функция разметки (факты классов/тегов — из recon и recon-ext-selectors). `ChannelPage` — dataclass: `title: str|None, description: str|None, subscribers: int|None, posts: list[PostDict], not_found: bool, skipped_no_id: int = 0, skipped_bad_markup: int = 0` — оба счётчика пропусков возвращаются здесь (P1-2 r2: у чистой функции нет другого законного канала).
- `PostDict` — точный контракт для upsert_posts: `{'post_id': int (обязателен), 'date': str|None ISO, 'text': str (может быть ''), 'views': int|None}`. Пост без post_id НЕ попадает в список — `skipped_no_id += 1` (иначе один битый пост откатит всю пачку — свойство core).
- **Выбор собственного текстового узла** — точный candidate-XPath из recon-ext-selectors (прямой потомок bubble с class-token `js-message_text`, НЕ внутри `a.tgme_widget_message_reply`; reply-цитата — отдельный класс `js-message_reply_text` и потому не матчится). **Fail-closed уточнённый (delta):** канонизированных узлов ровно один — норма; **ноль узлов — валидный media-only пост** (фото/медиа без подписи, recon-ext подтвердил: валидный 0) — пост остаётся с `text=''`; **≥2 узла** после разрешения grouped-media дублей — непредвиденная разметка: пост пропускается, `skipped_bad_markup += 1`, разбор продолжается, падения нет. Тесты: media-only fixture даёт пост с пустым text (не счётчик); тройная множественность → счётчик. Negative-фикстуры: quoted-ссылка/keyword в reply не попадают в text; тройная множественность → счётчик.
- **Контракт `text` (v2.2 — заменяет X-3):** строится ТОЛЬКО из собственного текстового узла поста:
  1. `<br/>` → перевод строки; остальные теги stripped; сущности декодируются `html.unescape` РОВНО один раз здесь (extract больше не unescape'ит — double-unescape исключён, тест с `&amp;amp;` даёт literal `&amp;`).
  2. **Inline-подстановка href (P2-9 r2 — близость к keywords сохраняется):** для каждого `<a>` внутри собственного узла, чей href — t.me/tg:// ссылка (кроме href = ссылка на сам пост — callback-заглушка по recon): сразу после видимого текста anchor в поток вставляется ` <href> ` (пробелы с ОБЕИХ сторон — склейка с latin-продолжением исключена, двойные пробелы допустимы: извлечение regex'ом whitespace-толерантно), ЕСЛИ href не входит уже в видимый текст anchor как строка. Не-tg href — тег просто strip, текст остаётся. Итог: скрытые anchor-контакты стоят в тексте рядом со своим контекстом, окно ключевых слов работает.
  3. **Inline-кнопки и link preview (delta — восстановлено из X-3):** anchor-элементы inline-keyboard поста (разметка кнопок по recon) обрабатываются как продолжение потока: каждая кнопка — своя строка в конце text вида `<видимый текст кнопки> <href> ` (та же inline-подстановка с пробелами сразу после текста кнопки; кнопки с href на сам пост — callback-заглушки — пропускаются; не-tg href кнопок — только видимый текст). tg:////t.me-hrefs link-preview узла (если есть) — дописываются строками в конец. Итог: контакт в кнопке стоит рядом с текстом кнопки («Написать кассиру») — keyword-окно работает и здесь. Тест: keyword в тексте поста + t.me только в кнопке → лид извлечён.
  4. **Forwarded-атрибуция:** если у поста разметка forwarded в формате visible_link по recon-ext (ссылка на канал-оригинал в attribution-узле, вне собственного текстового узла) — её href дописывается в конец text с новой строки (одна строка на ссылку). Reply/quote-узлы в text не попадают никогда. Формат unavailable_or_hidden — ничего не дописывается, это не дефект.
- `description` канала — те же правила текстификации, что п.1–2 (br/теги/unescape один раз/inline href t.me); отсутствует — None.
- **subscribers/views (P3-2):** compact-формы конвертируются точно: regex `^(\d+(?:[.,]\d+)?)\s*([KkMm])?$`; суффикс K/k → ×1000, M/m → ×1_000_000, запятая как разделитель заменяется на точку; результат — int(float×mult) с усечением; без суффикса — int как есть; не матчится — None. Табличные тесты: `12.3K`→12300, `1,5M`→1500000, `821`→821, `N/A`→None.
- `run_parse(conn, fetcher, source_limit=None, max_pages=1) -> dict` — **fetcher инъецирован**. Выбирает источники `status IN ('candidate','verified')` в порядке `score DESC, username ASC`, лимит — первые N (None — все). Для каждого: GET `https://t.me/s/<username>` через fetcher; обработка исходов — **полная матрица (P2-1 r2)**:
  - outcome `ok` + тело размечено как канал → upsert_source (title/subscribers/description — None для отсутствующих, семантика core v2.2), upsert_posts пачкой; счётчик sources_ok.
  - outcome `ok` + not_found в разметке → `set_source_status dead`, счётчик dead (защитная ветка, на практике почти недостижима — recon).
  - outcome `redirect` → НЕ фолловится (политика X-1): для t.me/s redirect = «не broadcast-канал»; пропуск со счётчиком `skipped['redirect']`, статус НЕ меняется (не dead); цена — перезапрос каждый прогон, зафиксирована в docstring.
  - outcome `http_error` → status 404: `set_source_status dead` (defensive), счётчик dead; любой другой код (включая 429/403/500): пропуск со счётчиком `skipped['http_error_transient']`, статус НЕ меняется (тест: 429 не делает dead).
  - outcome `network_error`/`captcha`/`refused_blocked`/`refused_budget` → пропуск со счётчиком по одноимённому ключу skipped, статус НЕ меняется.
  - **Пагинация (точный алгоритм, P2-6 r2):** страница 1 — `https://t.me/s/<username>`. Страницы 2..max_pages: `https://t.me/s/<username>?before=<min_post_id предыдущей страницы>`; каждая страница — отдельный fetcher.get (своя строка журнала и проверки). Стоп-условия раньше max_pages: страница дала 0 постов с post_id; или min_post_id новой страницы >= min_post_id предыдущей (нет прогресса); или outcome не ok. Посты всех страниц мерджатся в одну upsert_posts пачку источника (дубли post_id схлопываются контрактом core). Превышение max_pages — не ошибка.
  - Возврат dict ровно: `{'sources_ok': int, 'dead': int, 'posts_new': int, 'requests': int, 'skipped': {'redirect': int, 'http_error_transient': int, 'network_error': int, 'captcha': int, 'refused_blocked': int, 'refused_budget': int, 'bad_markup_posts': int, 'no_id_posts': int}}` — `requests` = число не-refused строк fetch_log прогона (как в collect); ключи skipped присутствуют всегда. Транзакции — по core v2.4: upsert коммитят сами, своих сырых записей нет.

## Контракт extract.py — детерминированный

- `extract_leads(text: str) -> list[LeadCand]` — чистая функция, вход — plain text по контракту выше (HTML сюда не приходит; никакого strip/unescape здесь). `LeadCand` dataclass: `type, handle, url, key, keywords, geo_tags, strength, context`.
- **Извлечение и позиции (P1-1 r2, core v2.5):** `norm.extract_tme_links` возвращает TmeLink с полями `start,end,raw` — окно контакта определяется ТОЧНО: `window = text[max(0, start-120) : min(len(text), end+120)]` по позициям raw-матча в исходном тексте (не canonical!). Табличный тест: `tg://resolve?domain=name` — окно вокруг raw-формы.
- **Кандидаты (P2-3 r2):** лиды строятся только из syntax `username_link`/`post_link` (key `u:<username lowercase>`; post_link — по username канала, один key с username_link) и `invite` (key `i:<hash as-is>`). syntax `service`/`private_c` — пропуск по определению (не лиды v1, задокументировано; счётчиков в чистой функции нет). `handle` — `@<username>` для username/post, None для invite; `url` — canonical.
- **Гейт ключевых слов:** контакт становится лидом ТОЛЬКО если в его window есть хотя бы один CASH_KEYWORDS (casefold, word-boundary — через norm.match_keywords). Иначе отсев.
- **Лестница классификации type (P2-5 r2 — применяется строго в этом порядке, первое срабатывание побеждает):**
  1. syntax=invite → `invite`;
  2. username lowercase оканчивается на `bot` → `bot`;
  3. в window есть любой CHANNEL_MARKER → `channel`;
  4. в window есть любой USER_MARKER → `user`;
  5. иначе → `link`.
  **CHANNEL_MARKERS (фиксированный список, match через norm.match_keywords — casefold+\b):** `канал, канала, канале, channel, channels, subscribe, subscription, подписка, подпишись, подписаться`. **USER_MARKERS:** `писать, напиши, написать, contact, контакт, pm, dm, лс, личка`. Табличные тесты: PIX/pixel/wireless/odnouменно channel+pm в одном окне — channel побеждает как более ранний шаг.
- **GEO_TAGS — канонический mapping** (ключи матчатся через norm.match_keywords, casefold+\b — `pix` в `pixel` НЕ срабатывает): `gcash`→gcash, `bkash`→bkash, `nagad`→nagad, `upi`→upi, `pix`→pix, `usdt`→usdt, `bank transfer`/`банковский перевод`/`wire`→bank_transfer. Матчинг — по window контакта. В geo_tags пишутся только канонические формы, без дублей.
- **strength** = число РАЗНЫХ сработавших CASH_KEYWORDS в window + 1 если в window есть geo-тег.
- **CASH_KEYWORDS** (фиксированный список, single source модуля): mobcash, cash agent, cash agents, payment agent, payment agents, cashier, cashiers, кассир, кассиры, касса, депозит, депозиты, вывод, выводы, пополнение, пополнения, выплата, выплаты, deposit, deposits, withdrawal, withdrawals, p2p, agent program.
- **context** — window первого срабатывания, обрезанный до 200 символов по границе слова (не середина слова).
- Несколько контактов в одном тексте — каждый свой LeadCand с собственным окном. Эмодзи/RTL — не падают (тест).

- `run_extract(conn) -> dict`: обрабатывает источники **в порядке `id ASC`** (детерминизм first_source, P2-2 r2); внутри источника: **сначала description** (если не NULL — как текст с `post_key='desc'`, source_id источника), **затем посты `ORDER BY post_id ASC`**. Для каждого текста — extract_leads; для кандидата: upsert_lead (с context и type-upgrade по core), затем insert_lead_hit с `post_key=str(post_id)`/`'desc'`. Идемпотентность — инвариант стыка: повторный прогон не меняет ничего (контрпример в интеграционном тесте). Возврат ровно `{'leads_new': int, 'hits_new': int, 'texts_processed': int}`.
- **first_source_id** — source_id первой обработанной находки по порядку выше (upsert сохраняет первый сам).
- **Forwarded-лиды:** href forwarded-атрибуции уже в тексте (дописан channel.py) — извлекается как обычный контакт и становится лидом ТОЛЬКО при прохождении keyword-гейта в его window, как все (единообразие, без спецправил). В sources forwarded-каналы НЕ пишутся — sources наполняет только collect (задокументированная граница сущностей).

## Предел попыток

2 итерации на класс дефекта; неизвестный исход эвристики после 2 подходов — стоп и отчёт.

## Проверки и отчёт

pytest зелёный целиком, сети в тестах нет, живой прогон запрещён. worker_done: outcome, SHA, числа pytest, что осталось.
