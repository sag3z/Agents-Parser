# Постановка: квалификация запуска Devin-исполнителя через Orca (задача qual-devin-dispatch)

Дата: 09.12.2026. Уровень: **L1** (документная). Уровень блокировки: **обвязка** — в конечный продукт не попадает, на проверку функций продукта не влияет. Run: `run_1d978c0547b2`.

## Цель

Проверить на практике связку «сессия Devin в терминале Orca + `worker-start --terminal`» до первой кодовой задачи (gate — handoff §6): dispatch с преамбулой доходит до исполнителя, `ask`/`reply` работают в обе стороны, отчёт `worker_done` принимается и закрывает задачу, push ветки из worktree работает, модель исполнителя сверяется.

## Что делает исполнитель (тестовый, одна сессия Devin `swe-2-1-max`, режим dangerous)

1. Прочитать `AGENTS.md` и `.claude/skills/orch-executor/SKILL.md` — только разделы «Дисциплина» и «Работа в Orca и Git».
2. Создать в своём worktree единственный файл `docs/qualification/executor-roundtrip.md` с содержимым: дата и время, строка «квалификационный прогон», Task ID и Dispatch ID из преамбулы.
3. Commit в свою ветку `qual/devin-dispatch`, push в origin, сверить remote SHA (`git ls-remote origin refs/heads/qual/devin-dispatch`).
4. Отправить оркестратору один вопрос через `orca orchestration ask --question "Квалификация: дошёл ли вопрос — ответьте одним словом" --wait --timeout-ms 600000 --json`; ответ записать в файл `docs/qualification/executor-roundtrip.md` второй строкой и дополнить commit ( amend не нужен, второй commit).
5. Отчитаться ровно один раз: `orca orchestration send --type worker_done --outcome succeeded --task-id <Task ID из преамбулы> --dispatch-id <Dispatch ID из преамбулы> --subject "qual-devin-dispatch done" --body "<что сделано, проверки, SHA ветки, ответ на ask>" --files-modified docs/qualification/executor-roundtrip.md --json`. Если преамбула содержит значение `--from` — добавить его в команду. Без `--to`.

## Границы

- Только свой worktree и ветка `qual/devin-dispatch`; единственный файл — `docs/qualification/executor-roundtrip.md`. `main` не трогать, PR не открывать.
- Ничего за пределами проекта (AGENTS §1, граница работы).
- `.env`, значения окружения, credentials не читать.

## Проверки оркестратора

- Статусная строка терминала исполнителя: `SWE-2.1 Max` (`orca terminal read`).
- Преамбула с Task/Dispatch ID дошла (видна в выводе терминала или по действиям исполнителя).
- Вопрос `ask` приходит координатору; ответ `reply` доходит исполнителю и попадает в файл.
- `worker_done` принят: задача settled, dispatch завершён (`worker-show`, `task-list`).
- Ветка `qual/devin-dispatch` в origin, файл с двумя строками, remote SHA совпадает.

## Stop-условия и предел попыток

- Предел: 2 попытки каждого шага у исполнителя; невозможность — исполнитель описывает сбой в теле `worker_done` (outcome succeeded с перечнем проблем, если сам отчёт отправить удалось) либо заканчивает ход, оркестратор читает терминал.
- Если dispatch не инжектится в терминал Devin вовсе — стоп, оркестратор разбирает вручную и переходит к порядку без Dispatch (`orch-task`).
