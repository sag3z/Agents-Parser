Ты — исполнитель квалификационной задачи в проекте Agents-Parser (L1, документная). Твоя преамбула содержит Task ID и Dispatch ID — используй их точно. Уровень задачи — обвязка: проверяется сама связка Orca+Devin, а не продукт.

Сначала прочти `AGENTS.md` и `.claude/skills/orch-executor/SKILL.md` (разделы «Дисциплина» и «Работа в Orca и Git»).

Затем по шагам:

1. Создай в текущем checkout (твой worktree, ветка `qual/devin-dispatch`) файл `docs/qualification/executor-roundtrip.md` с тремя строками: дата и время; «квалификационный прогон»; твои Task ID и Dispatch ID из преамбулы.
2. Закоммить файл в ветку `qual/devin-dispatch` и запушь в origin; сверь `git ls-remote origin refs/heads/qual/devin-dispatch` — remote SHA обязан совпасть с локальным HEAD. Если git спрашивает автора — используй для этого commit только: `git -c user.name="sag3z" -c user.email="79350399+sag3z@users.noreply.github.com" commit ...`.
3. Отправь оркестратору вопрос и дождись ответа: `orca orchestration ask --question "Квалификация: дошёл ли вопрос — ответьте одним словом" --wait --timeout-ms 600000 --json`. Полученный ответ запиши вторым абзацем в тот же файл, сделай второй commit и push, снова сверь remote SHA. Если ответ не пришёл за 10 минут — запиши в файл «ответ на ask не получен» и иди дальше.
4. Отчитайся ровно один раз командой (подставь свои ID из преамбулы; если преамбула содержит значение `--from` — добавь его):

```
orca orchestration send --type worker_done --outcome succeeded --task-id <Task ID> --dispatch-id <Dispatch ID> --subject "qual-devin-dispatch done" --body "<что сделано, результаты проверок, SHA ветки, какой ответ пришёл на ask>" --files-modified docs/qualification/executor-roundtrip.md --json
```

Без `--to`. Если команда отклонена — прочти текст ошибки, исправь форму (не содержание), не более двух попыток; если и тогда не принимается — опиши сбой в файле `docs/qualification/executor-roundtrip.md`, закоммить, запушь и закончи ход.

Границы: только твой worktree и ветка `qual/devin-dispatch`, единственный файл — `docs/qualification/executor-roundtrip.md`. `main` не трогать, PR не открывать, ничего за пределами проекта. `.env`, значения окружения и credentials не читать. Предел — 2 попытки на шаг.
