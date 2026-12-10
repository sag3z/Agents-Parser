# Runbook: запуск исполнителей после PASS спецификаций

Механическая последовательность для оркестратора. Каждый исполнитель — свежая сессия Devin `devin --model swe-2-1-max --permission-mode dangerous` в своём worktree.

## Шаг 0. Предусловия

- Вердикты PASS по core v2.3 (обязательно), collect v2, channel v2.1, score v3, integrate v2 — или точечные правки влиты и перепроверены.
- `docs/plans/2026-12-10-recon-ext-selectors.md` в main — да (f98cc4d).
- pytest доступен в системном Python — да (8.4.2).

## Шаг 1. Исполнитель core (первым, блокирует остальных)

```
orca worktree add --repo "C:/Users/fl3xx/Desktop/Agents Parser" --name core-devin --branch feat/core-devin
orca terminal create --worktree core-devin   # записать handle term_CORE
# в терминале: devin --model swe-2-1-max --permission-mode dangerous
orca orchestration task-create --run run_392bb38df42a --title "impl core" --spec-file docs/plans/2026-12-09-core-spec.md  # task_CORE
orca orchestration send --to terminal:term_CORE --task task_CORE --subject "Постановка: core" --body-file <dispatch>
```

Dispatch-тело: путь к `.claude/skills/orch-executor/SKILL.md` (прочитать первым), постановка `docs/plans/2026-12-09-core-spec.md`, работать строго в ветке feat/core-devin, вопросы — оркестратору, отчёт worker_done с SHA и выводом pytest.

**Приёмка core:** diff — только разрешённые файлы (`agents_parser/db.py, links.py, fetch.py, quality.py, cli.py, __init__.py`, `tests/test_*.py`, fixtures); pytest зелёный локально оркестратором на закреплённом SHA; независимое адверсариальное ревью результата свежим reviewer до вливания (правило §1.2 — результат обязателен). Merge в main.

## Шаг 2. Параллельно после merge core: collect, channel, score-export

Аналогично: worktree `collect-devin`/`channel-devin`/`score-devin`, ветки `feat/collect-devin` и т.д. Каждый исполнитель сначала делает `git merge origin/main` в своей ветке (получает принятый core) — указать в dispatch. Приёмка каждого: границы файлов, pytest, адверсариальное ревью результата, merge.

## Шаг 3. integrate

Worktree `integrate-devin`, ветка `feat/integrate-devin`. Фаза 1 (L2, без сети) — приёмка с ревью; фаза 2 (L3 живой мини-прогон) — по записанному решению оркестратора из integrate-spec: scope ограничен seeds MobCash/1xBet, счётчики фиксируются, данные копируются вне worktree ДО удаления: `data/leads.db`, CSV, выжимка fetch_log → `C:/Users/fl3xx/Desktop/Agents Parser/runtime/` (gitignored).

## Шаг 4. Финал ночи

- Утренняя сводка владельцу: что работает, команды запуска, непроверенное, счётчики live-запросов, список «Принято без владельца».
- Обновить handoff, закрыть все терминалы и worktree исполнителей.
