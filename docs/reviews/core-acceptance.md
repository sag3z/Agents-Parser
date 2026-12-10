# Приёмка: core (db/norm/fetch/cli) — 10.12.2026

**Result SHA:** `ade324229e90b9643b2bfe5e792d2fc4d8736e78` (ветка feat/core-devin), diff 8696f57..ade3242, 12 файлов, +2369 строк.

## Ревью и вердикты

- Spec-review цепочка до реализации: финальный PASS всех пяти постановок на 8696f57 (консолидированное дельта-ревью, task_832cf9570903).
- Result-review: task_caf1e503e680, dispatch ctx_ad8b82d069e6 — **PASS, без P1/P2/P3**. Reviewer статически сверил все ключевые контракты: схема БД (таблицы/UNIQUE/CHECK), None-семантика upsert_source, атомарность upsert_posts, монотонность типа лида, occurrence-идемпотентность insert_lead_hit с пересчётом mentions внутри, ключи лидов без типа, invite-приоритет над service words в norm, точный SERVICE_WORDS, tg://resolve матрица, позиции матчей, callable-контракт транспорта, enforce таймаутов/размера/manual-redirect в urllib, synthetic-строки refused_*, module seams. Checkout reviewer не менял — сверено оркестратором: HEAD ec8c8d0 и git status пуст до и после.

## Собственные проверки оркестратора (свежие, не переданные)

- `git rev-parse HEAD` в worktree = ade324229e…, git status чист.
- Свежий прогон оркестратором: **119 passed in 2.52s** (TMP/--basetemp внутри worktree — особенность Windows-среды).
- Границы файлов — точное совпадение с перечнем постановки: agents_parser/{__init__,__main__,cli,db,fetch,norm}.py, tests/test_{db,norm,fetch,cli}.py, .gitignore, pyproject.toml. Посторонних файлов нет.
- Секретов/данных в diff нет.

## Непроверенные ограничения (фиксируются владельцу)

- Runtime-качество реального urllib enforce вне loopback-среды — будет косвенно подтверждено интеграционными и живым прогоном.
- Интеграция seams transport_factory/sleeper_factory с collect/channel — предмет их задач.
- Известное ограничение среды (не продукта): pytest temp-пути вне worktree нестабильны на этой Windows-машине — обход задокументирован в dispatch-текстах.

## Принято без владельца

- Исполнителю было разрешено (инженерное, в границах §1.3): loopback-тесты enforce допустимо упростить, если виснут в этой среде — исполнитель отчитался, что они проходят стабильно, упрощение не потребовалось. Записано для прозрачности.

## Итог

Принято, влито в main. Зависимые задачи (collect/channel/score-export) разблокированы.
