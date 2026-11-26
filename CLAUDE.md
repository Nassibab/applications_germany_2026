# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A job-application generator: LinkedIn job post → grounded **Anschreiben** (cover letter) + **Lebenslauf** (CV) as Word `.docx`, then PDF. Employer text is German by default; switch a job to English when the ad is in English. Every claim is grounded in an English experience bank — agents never invent facts. Fit is a **manual pre-filter** (no fit agent); you only run the pipeline on jobs you've already decided to apply to.

Deep workflow/menu docs already exist — read them rather than re-deriving:
- `README.md` / `CURSOR.md` — full run modes, per-job folder layout, after-CV/after-letter menus.
- `AGENTS.md` — the short operating rules (storage, language, facts, review policy).

## Running

Not a git repo. Python 3.13; run everything from the `own_project/` root so the `sys.path` bootstrap resolves:

```bash
pip install -r requirements.txt        # or pipeline/requirements.txt / scraper/requirements.txt
python3 pipeline/run_agents.py                                   # interactive, prompts for URL/folder
python3 pipeline/run_agents.py --url 'https://www.linkedin.com/jobs/view/…'
python3 pipeline/run_agents.py Applications/<Company>/<Job> --from 05   # resume at a step
```

Individual agents/steps are runnable standalone with a job folder as `argv[1]` (e.g. `python3 pipeline/agents/04_cv_draft/run.py <job>`). See README for the full list.

There is **no test suite, linter, or build**. "Regression testing" means re-running the pipeline against two fixture folders: `Applications/Brainlab-Product_Owner_Integrated_OR` (easy) and `Applications/SIXT_Product_Owner ` (hard fit — **note the trailing space** in the folder name).

## Architecture

**Import bootstrap (important):** each `run.py`/step inserts `pipeline/` onto `sys.path` and imports `config` as a *top-level* module (`from config import …`), not `pipeline.config`. Standalone scripts therefore only work when launched from `own_project/`. `pipeline/config.py` in turn adds `PROJECT_ROOT` to the path to import `apps_storage`. Follow this pattern in new agents; don't convert to package-relative imports.

**Three LLM providers, by role** (`pipeline/llm/clients/`, keys in `.env`):
- **Gemini** — `01_extract` (letter header → `meta.json`) and `02_research` (`company_research.json`). Has key + model fallback on 401/403/429/503.
- **Claude** — the *sole writer*: `04_cv_draft` → `cv_bullets.json`, `05_letter` → `letter.json`, and `08_refine` continues those same chats. `ANTHROPIC_DRAFT_MODEL`.
- **OpenAI** — the *reviewer only* (`07_review`), always a fresh conversation, never Claude grading its own draft. Three prompts: `prompt_cv.txt`, `prompt_letter.txt`, `prompt.txt` (package).

  The writer never auto-consumes a full review: you skim a digest and **paste** only what should change, which `08_refine` feeds back into the existing writer chat.

**Pipeline stages** (`pipeline/agents/NN_*/`, prompts live next to each `run.py`): `01_extract → 02_research → 03_select_experience → 04_cv_draft → 05_letter → (07_review / 08_refine) → 06 finalize`. Word rendering is automatic after 04 and 05 via `pipeline/steps/g_render_docx.py` (Jinja over `.docx` masters with `docxtpl`). Terminal menus between stages live in `pipeline/steps/after_cv_choice.py` and `after_letter_choice.py`.

**Step 06 is PDF-only:** `finalize_package.py` / `h_export_pdf.py` export PDF from the *existing* `.docx` via Microsoft Word (AppleScript on macOS) — it does **not** re-fill Word. Always edit the `.docx` before running 06.

**Facts / experience bank:** the English master `Applications/template_application/Career_Experience_Portfolio_edited(1).md` is copied per job to `all_experiences_1.md`. `03_select_experience` writes a **new numbered** file (`_2.md`, `_3.md`, …) and never overwrites earlier ones; the CV/letter writers use the *latest* numbered file. Output is written in the job’s language (`de` default, `en` via `--language` / UI) — no translation stage.

**Storage (`apps_storage.py`):** new job folders and the search `_inbox` use the first usable root (≥500 MB free): `/Volumes/S7/application` (Plan A) → `/Volumes/HD/application` (Plan B) → local `Applications/`. Override with `APPLICATIONS_EXTERNAL_DIRS` (colon list) or legacy `APPLICATIONS_EXTERNAL_DIR` / `APPLICATIONS_MIN_FREE_MB`. Templates always stay local. New jobs are nested `<Company>/<Job>/`; legacy flat `Applications/<Company>-<Job>/` folders still resolve — don't migrate them. CLI paths: `S7/…`, `HD/…`, or `Applications/…`.

**Scraper (`scraper/`, Selenium):** Mode B `scrape_linkedin.py` (`links.txt` → folders), Mode C `scrape_linkedin_search.py` (one search URL → `_inbox` text) + `promote_inbox.py`, Mode D `new_application.py` (manual paste starter). Gold login snapshot at `scraper/.linkedin_profile/` (gitignored — never commit it); each run clones it so several scrapers can run in parallel.

## Conventions & gotchas

- Per-job run state: `session.json` (per-agent conversations, keys in `config.CONVERSATION_KEYS`) and `export_for_chat.json` (full record to continue a run in ChatGPT/Claude).
- LLM JSON is validated against `pipeline/schemas/*.schema.json`; `config.py` centralizes all artifact filenames and env accessors — reuse those constants/functions instead of hardcoding.
- `pipeline/llm/client.py` (`ask_json`, NHR gateway) is a **legacy** path and currently contains leftover `# #region agent log` debug blocks that write to `.cursor/debug-*.log`. Don't replicate that logging in new code; it's fine to strip it if you touch the file.
- `.env` (and `.linkedin_profile/`, `*.docx` masters, `pipeline/schemas/` contents) are local-only / gitignored; copy `.env.example` → `.env` to set up. Never commit keys.
