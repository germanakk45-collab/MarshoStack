# MarshoStack Adaptive MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver adaptive, durable learning from free-form goal to checked understanding and independent practice in the existing MarshoStack chat.

**Architecture:** Add versioned behavior to saved live lessons. FastAPI owns legal state transitions and SQLite commits; the existing Tutor generates validated probes, plans, and teaching steps from evidence. The vanilla browser client renders the same API with small changes for clarifications and retries.

**Tech Stack:** Python 3.11+, FastAPI, Pydantic v2, SQLite/SQLAlchemy, httpx, vanilla JavaScript, Chrome/Puppeteer.

**Spec:** [Approved MVP design](../specs/2026-12-01-marshostack-mvp-design.md)

## Global Constraints

- `feature/chat-workspace` only: no rewriting Git history, changing `main`, or deleting existing saved work.
- Retain the single chat, local SQLite, commands, themes, and marked offline example; no new dependencies or external execution tools.
- New behavior is live only. Never copy or expose credentials or represent scripted responses as OpenRouter responses.
- Use an isolated SQLite path for verification. A green local fixture does not establish real model access or quality.
- Preserve the existing attribution and AGPL-3.0-only licensing.

## Review Focus

- Initial provider failure leaves the goal in history and a working retry after reload (Task 2).
- An invalid route cannot erase the preceding clarification or close a diagnostic card (Task 2).
- Changing mode during a practice card cannot skip practice or grant mastery (Task 3).
- Interrupted model turns release the revision lock on restart without modifying the saved lesson (Task 4).
- Truncated or wrongly shaped OpenRouter responses produce explicit recoverable errors rather than content substitutions (Task 1).

Baseline: `.\.venv\Scripts\python.exe -m unittest discover -s tests -v` passed 15 tests, and `node tests/chrome-smoke.cjs` passed against an isolated baseline server. For focused unittest runs use `-p '<file>'` and `-k <test_name>` after `discover -s tests`.

### Task 1: Validated model contract and OpenRouter transport

**Files:** `schemas.py` (existing validated response types), `services/llm.py` (transport), `tests/test_provider.py` (HTTP contract with mocked responses).

**Interfaces:** Keep `Tutor.generate(role: str, instruction: str, schema: type[T], context: dict) -> T`. Add `QuestionDraft(kind, prompt, reference, options)` with an open/choice enum, zero options for open or three distinct labels (first is key) for choice; `ProbeTurn(kind, text, question, topics)` with kinds `clarify`, `probe`, `plan`; `LessonDraft(theory, context, question, ready_for_practice)` for teaching. In `ProbeTurn`, only `probe` has a question and only `plan` has topics; text is always present. Share the dependency validation from `Plan`; allow 1–8 topics, no future/self/duplicate edges.

- [ ] Add failing contract tests: `test_probe_and_plan_shapes` accepts one and four topics, rejects duplicate names, future dependencies and `clarify` with a question; `test_adaptive_question_shape` rejects choices attached to open questions and duplicate labels.
- [ ] Add `test_openrouter_requires_schema_and_handles_bad_results`: check schema payload and OpenRouter `provider.require_parameters`, successful validation, `finish_reason="length"`, bad provider envelope and invalid JSON all as `ProviderError`.
- [ ] Run focused tests; expect failures for missing contracts.
- [ ] Implement the validated drafts and provider handling. Default endpoint `https://openrouter.ai/api/v1`; preserve explicit URLs/settings. Apply `require_parameters` only for `openrouter.ai`. Increase output budget for longer adaptive responses and keep bounded network timeout. For empty, truncated, timed out or malformed results return a friendly retryable error with no provider bodies or keys. No offline fallback.
- [ ] Run provider tests and regression suite; commit `Validate adaptive responses and OpenRouter requests`.

### Task 2: Goal, variable-length probe and personalized route

**Files:** `services/learning.py` (`start`, `apply`, `answer`, `public_lesson`), `services/adaptive.py` (model context and prompts glue), `services/transcript.py`, `prompts/probe.md`, `static/app.js`, `static/chat-view.js`, `tests/test_workspace.py`, new `tests/test_adaptive.py`.

**Interfaces:** `services.adaptive.probe(tutor: Tutor, state: dict) -> ProbeTurn` (async); `adaptive.question(draft: QuestionDraft) -> Question` (correct option not exposed). New live lessons use `state["engine_version"] = 2`, `phase="intro"` with no card, guided unless explicitly discovery. `next` runs the first probe turn; `phase="clarify"` accepts `Action(kind="clarify", answer=...)`. Keep diagnostic `answer`/`unknown`; state goes to `clarify`, `diagnosis`, or `plan` based on ProbeTurn. Existing JSON without `engine_version` follows legacy behavior. Public `diagnostic_step` may count completed probes but never implies a fixed total for v2.

- [ ] Add scripted-model cases: `test_broad_goal_clarifies_before_any_card` sees `intro -> clarify -> diagnosis` with exact first user prompt and typed reply in model context; `test_probe_uses_evidence_without_fixed_count` sees a route after different numbers of probes including three, with a plan larger than two and «Не знаю» stored as uncertainty, not wrong; `test_intro_and_probe_failures_are_retryable` keeps original goal after restart, and preserves card/revision/log on invalid response.
- [ ] Update the existing live workspace fixture to use the new start/probe contract while retaining its assertions on feedback, hint context and errors. Run new tests and confirm red.
- [ ] Implement versioned start, probe context, and state application in Python. Use actual diagnostic evidence and clarification text separately. Persist a transcript in chronological learner → tutor → plan/card order. Reuse the store's existing validated action transaction; do not make a network request inside SQLite writes. Add probe doctrine for precise goal, consequential uncertainty, and adaptive stopping, with concrete cues for broad goals and already-provided prerequisites.
- [ ] In browser, save the live chat and automatically send `next`; render a retry for an unfinished `intro` and normal text control during `clarify`. Keep the old 1-of-2 display only for the explicit offline example/legacy and error feedback without clearing input or fabricated replies.
- [ ] Run all unit tests and the existing Chrome smoke; commit `Replace fixed live diagnosis with adaptive goal and probe`.

### Task 3: Guided learning, independent practice and shared modes

**Files:** `services/adaptive.py`, `services/learning.py` (`exercise`, `evaluate`, `answer`, `set_mode`, `add_hint`), `services/transcript.py`, `prompts/{teacher,practice,battle}.md`, `static/{app,chat-view}.js`, `tests/test_adaptive.py`.

**Interfaces:** `adaptive.lesson(tutor: Tutor, state: dict, topic: dict, *, stage: Literal["check", "practice"], mode: Mode) -> LessonDraft` (async). New state records the current topic stage and evidence in `topic["learning"]`: bounded teaching material and recent attempts, checking and independent practice. Main practice uses `kind="practice"` plus an internal flag distinguishing it from optional post-mastery `practice`. Reuse `topic["material"]`/review scheduling only when mastery is verified, and preserve the existing public card shape and mode commands.

- [ ] Add failing tests: `test_check_then_independent_practice_controls_mastery` asserts wrong open check records failure and keeps the topic, a correct check still gives `active`, practice is open and unexposed, bad/uncertain practice does not advance, independent correct does; `test_discovery_progress_survives_mode_changes` switches modes, checks hints and evidence stay, returns from battle to the same task and cannot use mode switching to bypass practice; `test_open_question_and_choice_outputs` exercises both guided forms and checks answers are never in public card/transcript.
- [ ] Run focused cases; confirm red.
- [ ] Generate guided theory and a concrete example before its check; use open or choice form as appropriate, validating practice is always open. Prompt checks to use only disclosed or established facts, and practice to transfer without solution leakage. Pass real prior attempts, public content and focused context. Guided errors remain on the same topic and trigger a new explained check; open grading accepts equivalents and uses model uncertainty. Ready correct checks enable practice; optional multi-step checks stay on the same topic. Commit mastery only after independent correct practice, then update existing review/notes inputs. A coached solution is followed by a fresh practice item rather than direct advancement.
- [ ] Preserve alternate-mode work and main practice; contexts must not expose the active key or reference when answering side questions. Keep discovery hints and explanation, and restrict battle to learned material. Use map labels `Освоено`, `В процессе`, `Не изучено`; leave layout, themes, and export format unchanged.
- [ ] Run all unit tests and the existing Chrome smoke. Commit `Teach and check understanding before recording mastery`.

### Task 4: Browser acceptance, persistence, attribution and launch

**Files:** `tests/test_adaptive.py`, `tests/chrome-adaptive.cjs` (new), `README.md`, `NOTICE.md`.

**Interfaces:** Existing `create_app(db_path: Path | None, tutor: Tutor | None)` permits an isolated browser-test app; fixture and live mode are separate runs and outputs. The browser test uses `MARSHO_TEST_URL`/`PUPPETEER_CORE` as in the existing smoke.

- [ ] Add `test_restart_releases_pending_turn` using a temporary SQLite row marked running; after a new app instance initializes, history, phase and revision match the previously committed state and a retry is permitted.
- [ ] Add Chrome acceptance for actual forms/buttons: A asks a natural clarification, B demonstrates adaptive FastAPI checks, plan, theory and open practice, C receives level A2 content. Verify `/learn`, `/discovery`, `/battle`, SkillMap, switching chats/refresh, dark/light, errors with retained draft, notes and Markdown. Use a known fixture to exercise format and branches; record fixtures as scripted. Restart the isolated server on the same DB and confirm saved progress in browser.
- [ ] Run `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`, baseline Chrome and adaptive Chrome. Try actual OpenRouter through the UI if a connection is configured for the new process; check first replies for all three cases and carry at least one through practice. Note exactly why any real checks were not run and do not claim inaccessible quality.
- [ ] Document OpenRouter setup, Windows launch, differentiated checks and the adaptation sources. Save review/verification and targeted fixes before pushing the branch. Leave a local demo server running at the advertised address; don't stop another user's process to reclaim a port.
