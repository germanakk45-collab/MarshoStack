# Авторство и лицензия

MarshoStack — самостоятельный демонстрационный веб-проект под **AGPL-3.0-only**.
Учебная методика и инструкции адаптированы из [LearnHarness](https://github.com/amosblomqvist/learnharness/tree/95bb9171e68cb77dddf34f764cc10c7de0d01853), автор оригинального проекта — Amos Blomqvist и участники LearnHarness.

Адаптации от 1 декабря 2026 г.:

| MarshoStack | Источник LearnHarness |
|---|---|
| `prompts/probe.md` | `src/agent/system-prompt.md`, `src/agent/prompts/prober/10-probe-doctrine.md` |
| `prompts/teacher.md` | `src/agent/prompts/teacher/{05-method,10-planning,20-teaching,28-predictions,30-question-principles}.md`, `src/agent/prompts/shared/{15-accuracy,20-question-tools}.md` |
| `prompts/practice.md` | `src/agent/prompts/practice/{00-base,10-doctrine}.md` |
| `services/learning.py` | Новая Python-реализация правил `docs/teaching-methodology.md`, `src/core/question-core.ts` и `src/agent/tools/{plan,probe,practice}.ts` |
| `services/adaptive.py`, обновлённые `prompts/` | Адаптивная проба, подтверждение понимания и самостоятельный перенос по `docs/teaching-methodology.md`, `src/agent/prompts/{prober/10-probe-doctrine,teacher/10-planning,teacher/20-teaching,practice/10-doctrine}.md`; различение истории, свидетельств и выводов по `skills/learnharness/SKILL.md` |
| `static/`, ветка `feature/chat-workspace` | Самостоятельная реализация чата; `components/chat.tsx`, `components/sidebar.tsx` и `components/plan-block.tsx` LearnHarness использованы как ориентир для структуры |

Локальные ресурсы интерфейса: [Phosphor Icons](https://github.com/phosphor-icons/core) ([MIT](static/icons/LICENSE))
и [Manrope](https://github.com/google/fonts/tree/main/ofl/manrope) ([SIL Open Font License 1.1](static/fonts/LICENSE)).

Текст лицензии сохранён в [`LICENSE`](LICENSE). Исходный LearnHarness со своей историей
сохранён в ветке `feature/marshostack`; исходный код Python-версии — в `feature/python-mvp`.
Приложение предоставляется без гарантий согласно лицензии.
