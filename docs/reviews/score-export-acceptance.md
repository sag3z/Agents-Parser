# Приёмка: score-export — 10.12.2026

**Result SHA:** `c921a557c2f7235d1d7fba466600208d04f111d0` (feat/score-devin), diff против merge-base f684d88, 4 файла, +1131 строка.

## Ревью и вердикты

- Result-review: task_096a2214f97c, dispatch ctx_638be90debd7 — **PASS с одним P3, P1/P2 не найдены**. Reviewer сверил: точные формулы скоринга (subscribers/freshness/keyword_hits/leads_part, lead strength/mentions/geo_bonus), caps, будущие/битые даты, NULL description, точные заголовки CSV, first_source через LEFT JOIN, BOM/CRLF/QUOTE_MINIMAL/точка с запятой, round(score,2), сортировка и tie-breakers, crash-safe export через tmp+os.replace, CSV injection по усиленной матрице (whitespace/full-width), register без побочных эффектов, использование core без обхода, отсутствие сети в тестах полностью. Тесты признаны нетривиальными и содержательными.

## Собственные проверки оркестратора (свежие)

- HEAD в worktree = c921a55… совпадает; свежий прогон: **166 passed in 3.35s**.
- Границы: ровно четыре разрешённых файла (score.py, export.py, test_score.py, test_export.py); core-файлы и cli.py не тронуты — подтверждено и мной, и reviewer.

## Принято без владельца (§1.3)

1. **P3, export.py:67-69:** первый читающий блок ловит любой sqlite3.Error и заворачивает в ExportError — закрытое соединение (ProgrammingError, программная ошибка вызывающего) будет представлено как ошибка читабельности БД. Редкий случай неправильного использования API, данные не теряются, пользователь получает понятное (хоть и неточное по типу) сообщение; сам ревьюер оценил как кандидата в исключение по величине и частоте. Принято как известное ограничение; если integrate-тесты когда-либо упрётся в эту неточность — исправление тривиально (исключить ProgrammingError из перехвата).

## Непроверенные ограничения

- Merge-test в актуальный main после параллельного принятия channel+extract reviewer не выполнялся — закрывается оркестратором прогоном pytest в main после вливания (ниже).
- Временный дубль CASH_KEYWORDS в score.py — согласованный стык: устраняет integrate (единый источник extract.py, списки уже сверены байт-в-байт).

## Итог

Принято, влито в main; pytest в main после merge — см. handoff запись о вливании.
