# Постановка: ночной управляемый Telegram-crawler (реализация + живой прогон)

Дата: 2026-12-16. Уровень: **L3, продукт** — используется реальный расходный Telegram-аккаунт владельца и есть write-действия в Telegram (`join`, `mute`). Предел попыток реализации: **2 раунда исправлений после code review**; повторение того же класса дефекта — стоп и развилка владельцу.

## Согласие владельца и сужение scope

Владелец письменно разрешил ночной сбор: подписываться на каналы, вступать в чаты, везде выключать звук/уведомления, рекурсивно идти по найденным ссылкам и утром прислать отчёт; аккаунт заранее объявлен расходным. Номер, код и пароль 2FA в работе не используются: есть локальная авторизованная Telethon-сессия вне checkout.

Оркестратор сужает это разрешение до более безопасного бюджета:

- один живой прогон, максимум **6 часов**;
- максимум **300 уникальных публичных username** на resolve;
- максимум **1500 Telegram API requests** суммарно;
- максимум **120 history-read вызовов**;
- максимум **25 join attempts** суммарно, включая `USER_ALREADY_PARTICIPANT` как израсходованную попытку;
- не более **30 постов** на источник;
- глубина рекурсии от seed — не более **2**;
- обычные API-запросы — не чаще одного в **3 секунды**;
- после каждого join attempt — дополнительная пауза **60 секунд** до следующего join attempt;
- не более **5 подряд локальных ошибок обработки** — дальше остановка;
- **private invite links (`t.me/+…`, `t.me/joinchat/…`) не использовать и не join'ить** — только сохранять факт ссылки как отдельную находку;
- ботов не запускать, личным пользователям и ботам ничего не отправлять;
- никаких сообщений, комментариев, реакций, пересылок, приглашений людей, выхода из чатов, изменения профиля и участников;
- global keyword search Telegram в этом первом ночном контуре **не использовать**: scope — рекурсия от уже найденных источников и их ссылок.

Это сужение не требует нового согласия, потому что оно строго уже данного владельцем разрешения.

## Цель результата

1. В `agent_finder` появляется ночной crawler, который:
   - стартует от seed-файла публичных username/URL;
   - resolve'ит entity, отличает broadcast channel / megagroup / user / bot / unknown;
   - читает публичную историю релевантных каналов и групп;
   - извлекает из постов, forwarded origin, bio/about и text-url entities новые публичные username и private invite links;
   - рекурсивно ставит только релевантные публичные username в очередь;
   - по строгому порогу релевантности join'ит публичные каналы/группы в пределах бюджета и сразу mute'ит их навсегда;
   - сохраняет состояние, посты, связи, действия, счётчики и stop reason в SQLite в `data/`;
   - останавливается по stop-file, лимитам, FloodWait, отзыву сессии или неустранимой RPC-ошибке;
   - пишет финальный `night-summary.json` даже при ранней остановке.
2. Классификатор и/или контекстная оценка ночного контура распознаёт хотя бы бирманскую и арабскую кассовую лексику, потому что уже найденный сильный источник использует бирманскую пару «withdraw/deposit», а найденный cashier-bot — арабскую пару «recharge/withdraw balance».
3. После реализации выполняется один живой прогон по §«Живой прогон» ниже.

## Разрешённые файлы и границы реализации

Можно создавать/изменять только:

- `agent_finder/night.py` — чистая логика runner, queue, storage, scoring, summary;
- `agent_finder/night_telegram.py` — Telethon adapter и подключение существующей сессии;
- `agent_finder/cli.py` — добавление команды `night-run`;
- `agent_finder/classifier.py` — точечное расширение языков/лексики, если это нужно для контекстной классификации;
- `tests/test_night.py` — новые тесты;
- `tests/test_agent_finder.py` — только точечные тесты расширенной классификации;
- `tests/fixtures/labeled_posts.jsonl` — только если добавление синтетических примеров действительно нужно; тогда обновить зависимые счётчики;
- `README_v2.md` — документация новой команды, бюджетов и запретов.

Нельзя менять `agents_parser/`, `agent_finder/sources.py`, `agent_finder/storage.py`, `scripts/tg_login.py`, CI/git hooks и любые файлы вне перечня. Новых зависимостей нет: Telethon уже используется проектом и закреплён в документации как `1.42.0`. Runtime-файлы только в `data/` и в git не попадают.

## Архитектура и контракт

### CLI

Новая команда:

```text
python -m agent_finder night-run --seed-file <path> [--db data/agent_finder/night.sqlite3] \
  [--max-runtime-minutes 360] [--max-entities 300] [--max-requests 1500] \
  [--max-joins 25] [--max-history-reads 120] [--posts-per-source 30] [--max-depth 2] \
  [--min-delay-seconds 3] [--join-cooldown-seconds 60] \
  [--stop-file data/agent_finder/night.STOP]
```

Все лимиты имеют безопасные default exactly как выше; увеличение возможно только параметрами командной строки и только в пределах нового отдельного решения владельца. CLI валидирует пути и численные диапазоны до подключения. Коды выхода: `0` — graceful finish/stop с summary; `2` — локальная ошибка конфигурации/БД/двойного запуска/сессии до начала сбора; `3` — сбор остановлен защитой после частичной работы, summary всё равно записан.

### Авторизация

- Используется только существующий файл Telethon `.session`, путь из `TG_SESSION_PATH`; `TG_API_ID` — из env.
- `api_hash` не запрашивается, не читается, не сохраняется. В Telethon 1.42.0 конструктор требует непустую строку, поэтому допускается явный inert placeholder, который никогда не используется для auth-операций; любой вход/SignIn/SendCode/QR запрещён. Если сессия не авторизована — ошибка до сбора.
- Содержимое `.session` не читать кодом проекта вручную. Предпочтительно передать путь в Telethon SQLiteSession/строкой и позволить Telethon открыть файл. Не копировать auth key в MemorySession.
- `receive_updates=False`, `auto_reconnect=False`, `request_retries=0`, `connection_retries=0`, `flood_sleep_threshold=0`, `raise_last_call_error=True` — повторы Telethon запрещены.

### Разрешённые Telegram API methods

Только:

- `contacts.ResolveUsernameRequest` — resolve public username;
- `channels.GetFullChannelRequest` — about/participants metadata;
- `messages.GetHistoryRequest` — история публичного канала/группы;
- `channels.JoinChannelRequest` — join публичного канала/группы;
- `account.UpdateNotifySettingsRequest` — mute joined entity.

Плюс неявный auth check Telethon при подключении. Всё остальное запрещено, включая `messages.ImportChatInviteRequest`, `messages.SendMessageRequest`, `messages.StartBotRequest` или высокоуровневые аналоги.

### Scheduler, scoring и join policy

1. Seed file: один публичный username или t.me URL на строку; пустые строки и `# comments` игнорируются. Невалидные строки и private invite links считаются skipped, не resolve'ятся.
2. Очередь persistent в SQLite: username, depth, priority, status, discovered_from, first/updated timestamps, error. Дубликаты не создаются; первый путь discovery wins. При старте `in_progress` от прошлого процесса возвращаются в `pending`, кроме join-intent, который не повторяется никогда автоматически.
3. Выбор — priority DESC, затем depth ASC, затем first_seen ASC. Можно простым детерминированным scoring; никакого random.
4. Для каждого entity сначала один resolve. User/bot — сохранить metadata и завершить без дальнейших действий. Broadcast/megagroup — получить full metadata.
5. Relevance scoring должен быть объяснимым и тестируемым. Минимальные сигналы: betting brand/agent/cashier context; deposit/withdraw lexicon включая английскую, бирманскую (`အသွင်း`, `အထုတ်`) и арабскую (`شحن`, `سحب`, `رصيد`) лексику; contact/CTA включая `💬` рядом с контактом; availability/24 hour; payment methods; credit jargon `unit`/balance только вместе с deposit/withdraw. Нельзя делать `unit` достаточным сигналом сам по себе.
6. Кандидат из текста ставится в очередь, только если контекст вокруг ссылки или сам forwarded/пост имеет relevance не ниже порога enqueue. Иначе шум каталогов быстро заполнит бюджет. Точную формулу выбирает исполнитель, но она должна быть в коде отдельной pure function и покрыта контрпримерами.
7. История читается только если metadata/discovery context проходит read threshold. Join — только если entity joinable, relevance проходит более строгий join threshold и есть бюджет. Для broadcast предпочтительно сначала прочитать публичную историю и решить join по metadata+content; для megagroup, если history недоступна без членства, join допускается по сильной metadata relevance.
8. После успешного join или `USER_ALREADY_PARTICIPANT` немедленно вызывается mute: `InputNotifyPeer` + `InputPeerNotifySettings(show_previews=False, silent=True, mute_until=<maximal представимый Telegram timestamp>)`. Если mute невозможен — это live-аномалия; новых joins больше нет, а при RPC/Flood — полный стоп.
9. Все private invite links только сохраняются в отдельную таблицу/поле как `invite_link` с source evidence; никогда не resolve/join.

### Persistence, идемпотентность и crash recovery

SQLite в `data/agent_finder/night.sqlite3` или путь `--db`. Минимальные таблицы/эквивалент: `meta`, `queue`, `entities`, `posts`, `edges`, `actions`, `join_intents`, `counters`. Точные названия может уточнить исполнитель, если инварианты сохранены.

Обязательные инварианты:

- Одна граница commit — сохранение результата обработки одного entity: metadata/posts/edges/status/counters либо появляются вместе, либо entity остаётся `pending`/`failed` без половинчатого состояния. Контрпример: падение между записью постов и статусом не должно оставлять entity вечно `done` без постов или вечно `in_progress`.
- Каждый API request учитывается **до** отправки: действие вставляется как `in_progress`, счётчик расхода увеличивается в той же транзакции. После ответа action обновляется. Если процесс умер между попыткой и ответом, запасной вариант — overcount на один запрос, но никогда undercount.
- `join_intents` keyed by username: перед join вставляется `in_progress`; crash после реального join, но до записи результата не должен привести к повторному join при перезапуске. Такой intent при restart становится `interrupted`, join для этого username больше не выполняется автоматически; mute/read разрешены только если безопасны без повторного join.
- Posts upsert по `(username, post_id)` без дублей; обновление текста допустимо, first_seen сохраняется.
- Edges upsert без дублей. forwarded origin — отдельный edge kind. text-url — тоже edge.
- Invite links не попадают в queue username.
- Summary пишется атомарно через temp file + replace.
- Второй процесс с тем же DB должен быть невозможен: lock держится всё время работы, при crash OS выпускает его. Нельзя полагаться только на наличие stale pid file.

### Stop conditions

Любое из этого — graceful stop без retry и с summary:

- существует `--stop-file` перед очередным item/API action;
- истёк runtime;
- достигнут любой max budget;
- любой `FloodWait`/429;
- `AUTH_KEY_UNREGISTERED`, `SESSION_REVOKED`, `USER_DEACTIVATED`, ban/deactivation или потеря авторизации;
- unexpected RPC на join/mute;
- 5 подряд локальных необработанных ошибок entity processing;
- ошибка записи SQLite/диска.

`UsernameInvalidError`, `UsernameNotOccupiedError`, `ChannelPrivateError` на resolve/history — локальные статусы entity, а не глобальный стоп, если они не маскируют flood/ban.

## Пограничные случаи, обязательные к тестам или явному допуску

1. Нет `TG_API_ID`, нет session file, сессия не авторизована — ни одного Telegram mutation/read request, exit 2.
2. Пустой seed file / только comments / только private invite links — graceful finish, ноль API requests, summary с skipped counts.
3. Дубли seed в разном написании (`@name`, `t.me/name`, `https://t.me/name/123`) — один queue item.
4. Private invite link в seed/post — сохраняется как invite evidence, но никогда не приводит к `ImportChatInviteRequest`.
5. User, bot, broadcast channel, megagroup — четыре разных decision path; user/bot не join'ятся и не читаются.
6. Public channel уже читается без join: history first, join только при высоком relevance.
7. Megagroup не читается без membership: допускается один join по сильной metadata, затем mute и повторный history. Повторный history — не blind retry того же сбоя, а новый этап после изменившегося состояния membership.
8. `USER_ALREADY_PARTICIPANT` — считается израсходованной join attempt, затем mute/read; не считается ошибкой.
9. Join success, mute failure — join не повторять; новые joins запрещены; RPC/Flood — полный stop. Допускается завершение read-only обработки текущего entity, если это не требует mutation.
10. Crash между join request и записью результата — restart не повторяет join.
11. Crash между history request и записью постов — request был учтён, entity может быть повторно обработан после restart, потому что read-only повтор безопасен.
12. FloodWait на любом вызове — после этого ни одного нового API вызова, даже mute или «одного последнего» запроса.
13. Stop-file создан во время sleep — следующий API вызов не выполняется.
14. Stop-file создан во время обработки текущего entity — завершить только уже выполняющийся network call, новых вызовов не делать; это нужно описать в коде/тесте настолько, насколько практично без гонки.
15. Два процесса с одним DB — второй выходит до подключения к Telegram.
16. Post содержит ссылку только в `MessageEntityTextUrl`, а не в visible text — ссылка всё равно извлекается.
17. Forwarded post: контент атрибутируется origin channel, origin ставится в очередь только если evidence релевантен; нельзя приписывать чужое предложение forwarder'у без пометки.
18. Media-only post без текста — не ломает обработку; хранится/считается как empty text или пропускается задокументированно.
19. Очень длинные посты и unicode/emoji — не ломают scoring и SQLite; summary не падает на cp1252.
20. Тёзки/смена username: если resolve возвращает entity с другим username или `min=true`/нет access_hash — skip, не использовать старый access hash.
21. Restricted/scam/deactivated entity — не join; сохранить признак, если доступен.
22. Тихий ноутбук/OS sleep — runner не обязан сам будить ПК; после перезапуска команда resume использует сохранённые queue/counters и не теряет данные.
23. Negative контрпримеры relevance: банковское/капчное слово «deposit» без agent/cashier context, обычное слово `unit`, предупреждение о фейковом контакте — не должны давать join-level relevance.
24. Синтетический бирманский пост с `Unit`, `အထုတ်/အသွင်း`, `24 Hour Service`, `💬` и контактом в контексте 1xBet-канала должен достигать cashier/read relevance.
25. Синтетический арабский текст с `شحن`, `سحب`, `رصيد` и 24h service должен достигать cashier/read relevance.

## Проверки реализации

- Новые unit/integration tests without network: fake Telegram client и fake store clock/sleep.
- Точечные tests classifier/relevance для Burmese и Arabic.
- Не ослаблять и не удалять существующие тесты. Если изменились ожидания labeled count — это должно быть явно оправдано.
- Полный прогон в worktree: `python -m pytest -q --basetemp .tmp-basetemp-night` на свежем пути. Перед запуском Python на Windows учитывать cp1252: не выводить unicode в консоль без `PYTHONIOENCODING=utf-8`.
- В отчёте исполнителя: изменённые файлы, commit SHA, число тестов, какие пограничные случаи покрыты, что не проверялось.

## Живой прогон после PASS code review

Отдельный live executor, новая сессия Devin, код не меняет. Точный pinned commit и seed list готовит оркестратор после merge. Gate обязателен до запуска live executor.

### Negative checks перед положительным запуском

1. Запуск с несуществующим `TG_SESSION_PATH` и tiny temp DB — exit 2, ноль API actions/events, нет process.
2. Запуск с пустым seed file — graceful finish, ноль API requests.
3. Проверка двойного запуска на одном DB в локальной конфигурации без Telegram client, если это можно сделать без сети; иначе unit-test evidence и прямой просмотр lock кода reviewer'ом.

### Positive launch

1. Seed file формируется из уже найденных публичных кассовых/agent/mobcash/brand источников в `data/leads.db` + вручную подтверждённых оркестратором находок; private invite links исключаются. Seed file лежит в `data/` и не коммитится.
2. Запуск одного detached/process-resident runner с лимитами выше. PID записывается в `data/`; stdout/stderr в `data/`; env не печатается.
3. Первые 15 минут live executor наблюдает event log: auth success, первые resolves, отсутствие flood/fatal, первый join либо объяснимое отсутствие join из-за threshold. Это не постоянный polling в tight loop — проверки раз в несколько минут.
4. Если за 15 минут ни одного API action — стоп и доклад. Если FloodWait/ban — стоп и доклад. Если join happened — проверить, что следующий action mute был выполнен и зафиксирован; содержимое постов в отчёт не нужно.
5. После стабильного старта live executor завершает worker_done; crawler продолжает идти unattended в рамках gate. Утром оркестратор останавливает через stop-file, если процесс ещё жив, и готовит владельцу отчёт по SQLite/summary.

### Live evidence

Без токенов, ключей, телефонов, числовых user IDs и личной переписки. Можно: счётчики действий, число resolved/read/joined/muted/skipped, stop reason, duration, имена публичных каналов в локальных data-файлах. В git — только документы без списка реальных username.

## Критерии приёмки

- PASS spec-review этой постановки до реализации.
- PASS code review свежего reviewer на pinned commit реализации; P1/P2 отсутствуют.
- Полный test suite зелёный на pinned commit.
- Negative checks выполнены до positive launch.
- Live runner стартовал без flood/fatal в первые 15 минут либо честно остановлен по stop condition; mute после join подтверждён, если join был.
- Нет файлов runtime/secrets в git; `.session` не читался и не копировался вручную; нет сообщений/бот-запусков/private joins.
- Утренний отчёт владельцу основан на фактических SQLite/summary counters, а не на предположениях.
