# Постановка: финальное консолидированное дельта-ревью постановок реализации

Ты — независимый reviewer в проекте Agents-Parser. Прочти обязательно: `AGENTS.md`, `.agents/skills/orch-review/SKILL.md` (или `.claude/skills/`). Метод — по скиллу. Только чтение: ничего не изменяй, сеть не трогай, файлов не создавай. Работай в основном checkout (main). Зафиксируй HEAD в начале и конце.

## Контекст

Пять постановок реализации прошли полные ревью-волны r1–r4 (все BLOCK без P1-архитектурных, замечания закрыты правками). Полные ревью уже проделаны другими reviewers — твоя задача НЕ перепроверять всё заново, а адверсариально проверить **дельту последних правок**: что исправления корректны, не противоречат друг другу на стыках и не внесли новых дефектов. Рецензировать можно и нужно жёстко, но объект — дельта и стыки, а не весь объём заново.

## Объекты и дельты (все в main, docs/plans/)

1. **core-spec v2.4+v2.5** (`2026-12-09-core-spec.md`): (а) SERVICE_WORDS теперь disallowed subdomains + oauth/newbot; (б) tg://resolve с доп.параметрами → username_link по domain; (в) «Транзакционная дисциплина» — write-функции db.py коммитят внутри себя (upsert_posts атомарно одной пачкой), Fetcher коммитит строки немедленно своим соединением, busy_timeout>=5000 на всех соединениях; (г) loopback-исключение для тестов enforce urllib (127.0.0.1 in-process server, внешняя сеть запрещена); (д) TmeLink расширен start/end/raw — заполняет только extract_tme_links.
2. **collect-spec** (`2026-12-09-collect-spec.md`): двухпутевой разбор затравки (голый username regex vs norm), tlgrm tuple-счётчики, точные ключи skipped/возврата, инвариант fetch_log без refused, транзакции через core, seams transport_factory/sleeper_factory, register-контракт.
3. **channel-spec v2.2** (`2026-12-09-channel-spec.md`): позиции окна через start/end/raw из core v2.5; inline-подстановка href в текст вместо дописывания в конец; forwarded-href в конец построчно; счётчики в ChannelPage; полная матрица исходов включая http_error-ветки; порядок обхода id ASC/description-first/post_id ASC; лестница классификации с точными CHANNEL/USER_MARKERS; max_pages в сигнатуре + алгоритм пагинации; fail-closed bad_markup; K/M-конверсия; seams/register.
4. **score-export-spec** (`2026-12-09-score-export-spec.md`): ExportError точный класс; freshness valid-dates-only; NULL description → ''; register-контракт.
5. **integrate-spec v3** (`2026-12-09-integrate-spec.md`): живой прогон ВЫВЕДЕН из задачи (утренняя процедура с владельцем — проверь только что нигде не осталось требования к исполнителю делать сеть); точный CLI-контракт; сквозной тест in-process cli.main + seams; непустые оракулы; fixtures в границах.

## Ключевые стыки для проверки (обязательно)

- Сигнатуры: `run_parse(conn, fetcher, source_limit=None, max_pages=1)` — channel vs integrate CLI `--max-pages M`; `run(conn, fetcher, seed_file, limit)` collect; `run_score/run_export`; register-контракты всех модулей против § «Стыки версий» integrate.
- Транзакционная дисциплина core v2.4 против всех runner'ов: нет ли места, где записи теряются/блокируются (Fetcher своё соединение, runner своё).
- extract: контракт text (inline href) + позиции raw — может ли extract_leads по plain text с вставленными href выполнить окно точно по спецификации, нет ли разрыва «href вставлен, но extract_tme_links его не найдёт» (подумай о форме вставленной строки ` <href>` — матчится ли regex t.me в любом окружении).
- Совместимость skipped/возвратов collect+channel с оракулами integrate (счётчики сходятся по именам).
- Выполнимость одним исполнителем на модуль без угадывания; нет ли новых противоречий внутри каждой дельты.

## Отчёт

`worker_done`: вердикт РАЗДЕЛЬНО по каждой постановке: core PASS/BLOCK, collect PASS/BLOCK, channel PASS/BLOCK, score-export PASS/BLOCK, integrate PASS/BLOCK — с остаточными дефектами (место, последствие, способ проверки). PASS означает: дельта корректна и постановка исполнима. Мелочи — P3, не блокируй по вкусовым.
