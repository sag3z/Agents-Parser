# Отчёт исполнителя живого мини-прогона №1 — 10.12.2026

Исполнитель: ctx_bd67c16be434 (worker_done msg_f2ffddfca2e2), закреплённый commit `a7d6547b8fccc24183cdebac02c8e459a4e6ae66`. Правок кода, тестов, документов и конфигурации не было (git status worktree чист, HEAD неизменен — проверено оркестратором после прогона). Этот файл — дословная запись worker_done оркестратором, т.к. исполнитель отчитался в почту, а не в файл.

## Выполнение

HEAD совпал с закреплённым, pytest 272 passed за 14 с, отрицательные parse и collect завершились понятными ошибками exit 2 без traceback и без создания data или сетевых обращений. Затем init-db и две цепочки collect → parse → extract → score → export завершились с exit 0, контрольные SQL и CSV сверки выполнены. Длительности: init-db 1с, collect1 85с, parse1 43с, extract1 0с, score1 1с, export1 0с, collect2 85с, parse2 43с, extract2 1с, score2 0с, export2 1с.

## Итоговые счётчики

- Всего **90 реальных запросов из 250**; по хостам: t.me 84, tlgrm.ru 6 — вне разрешённых хостов 0.
- По outcome: ok 59, redirect 31 (302 не followились — по дизайну). По статусам: 200 / 302 соответственно.
- Первая цепочка: ok 28, redirect 17; вторая: ok 31, redirect 14.
- **captcha 0, 403 0, 429 0, blocked_hosts 0** — ни одного стоп-сигнала, обхода не было.
- extract/score/export не добавили ни одной строки в fetch_log — сети в офлайн-шагах нет (подтверждено).

## По шагам

- collect1: seeds_processed 27, seed_pages_ok 13, candidates_new 116, candidates_total 116, requests 30, redirect 14, invite 5, service_or_private 1.
- parse1: sources_ok 12, posts_new 168, requests 15, redirect 3.
- extract1: leads_new 4, hits_new 15, texts_processed 255.
- collect2: seeds_processed 27, seed_pages_ok 13, candidates_new 0, candidates_total 116, requests 30, redirect 14, invite 5, service_or_private 1.
- parse2: sources_ok 15, posts_new 90, requests 15, redirect 0.
- extract2: leads_new 2, hits_new 2, texts_processed 345.
- Финальные counts: sources 116, posts 258, leads 6, lead_hits 17, fetch_log 90.

## Критерии согласия владельца (факт против порога)

- seed_pages_ok **13** из 27 обработанных seed при пороге 10 — PASS.
- candidates_total **116** (89 сверх seed) при пороге 10 — PASS.
- posts **258** при пороге 50 — PASS.
- leads **6** при пороге 5 — PASS (первая цепочка дала 4 — ниже порога; повторная подняла до 6).
- sources.csv 116 строк данных / 12743 байта; leads.csv 6 строк данных / 2208 байт — не пусты.
- first_source join — ни одного несоответствия.

## Идемпотентность

До повторной цепочки: sources 116, posts 168, leads 4, lead_hits 15. После: sources 116, posts 258, leads 6, lead_hits 17 — counts не упали. candidates_new в collect2 = 0 (полная дедупликация). duplicates posts 0, duplicates lead_hits 0, mentions mismatch 0. Пересечение parse1/parse2 по источникам 10 из 15 — рост posts объясняется изменившейся после score выборкой top-15 и допустимыми новыми постами.

## Аномалии и ограничения (заявлены исполнителем)

1. Отрицательный collect с несуществующим seed-file остановился раньше на понятной ошибке отсутствующей data/leads.db — ветка missing seed-file в этом точном порядке не достигнута. (Оркестратор: ветка seed-file проверена отдельной репетицией в main до прогона — exit 2, понятная ошибка, сети нет.)
2. Redirect target не сохраняется в fetch_log — внешний target по сохранённому evidence не доказуем; redirect не followился, все фактические запросы остались на t.me/tlgrm.ru.
3. Первая цепочка дала 4 лида ниже порога 5 — после повторной 6.
