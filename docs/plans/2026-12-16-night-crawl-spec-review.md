# Spec review: ночной управляемый Telegram-crawler

Дата: 2026-12-16. Тип: независимое адверсариальное ревью постановки, до запуска исполнителя. Уровень проверяемой задачи: **L3, продукт**.

Первым прочитай `.agents/skills/orch-review/SKILL.md`. Работай только чтением в основном checkout `C:\Users\fl3xx\Desktop\Agents Parser`. Ничего не изменяй, не коммить, не запускай сеть, продукт, Telegram, live actions или внешние сервисы.

## Закреплённый commit

Объект ревью закреплён как содержимое `docs/plans/2026-12-16-night-crawl-spec.md` в commit `e036c49`. Этот review brief сам является более поздним документным commit'ом, поэтому HEAD не обязан равняться `e036c49`. В начале и конце сверить и указать фактические `git rev-parse HEAD`, `git status --porcelain`, а также вывод `git diff e036c49 -- docs/plans/2026-12-16-night-crawl-spec.md`: последний diff должен быть пустым. Если spec изменился относительно `e036c49` или рабочее дерево грязное, ревью остановить и спросить через `ask`.

## Объект ревью

`docs/plans/2026-12-16-night-crawl-spec.md` целиком.

Контекст, который можно читать, но не атаковать как объект исправления в этой проверке:

- `AGENTS.md`
- `docs/process/orca-team.md` §2.1–§2.4
- `agent_finder/sources.py`, `agent_finder/classifier.py`, `agent_finder/cli.py`, `agent_finder/storage.py`
- `tests/test_agent_finder.py`
- `README_v2.md`

## Что атаковать

1. Достаточно ли постановки для безопасной реализации без догадывания: файлы, контракт CLI, архитектура, хранение, инварианты, stop conditions, пограничные случаи.
2. Реальные риски аккаунта: join/mute/write actions, FloodWait, anti-spam, боты, users, private invites, повторы, crash/restart, двойной процесс.
3. Техническая корректность относительно Telethon 1.42.0: разрешённые requests, auth/session handling, mute semantics, USER_ALREADY_PARTICIPANT, entity types, message/forward/text-url extraction. Не требуй живого запуска — это ревью постановки.
4. Непротиворечивость бюджетов: 300 entities / 1500 requests / 120 history / 25 joins / 6h / 3s pacing. Есть ли путь, где счётчики undercount или обходятся при crash/restart.
5. Инварианты SQLite: граница commit, in_progress recovery, join_intents, duplicate prevention, атомарность summary, lock. Есть ли гонки или неопределённости, которые reviewer не сможет проверить.
6. Scoring/relevance: достаточно ли формализовано, чтобы исполнитель не угадал произвольно; покрывает ли Burmese/Arabic и шумовые контрпримеры; нет ли противоречий с текущим classifier.
7. Live plan: negative checks до positive, gate, первые 15 минут, запреты, evidence, отсутствие секретов/username в git. Достаточно ли безопасно unattended поведение при владельце, который явно ушёл спать.
8. Соразмерность: что избыточно для одной ночи и что наоборот критически пропущено. Предлагай упрощение, если оно закрывает тот же риск.

## Отчёт

`PASS` или `BLOCK`, замечания P1/P2/P3. Для каждого: место в постановке, последствие, способ проверки/контрпример, общий класс дефекта. Отдельно перечисли что не проверял. Отправь результат через `worker_done` с `--task-id` и `--dispatch-id`.
