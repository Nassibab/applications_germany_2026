# Cover letter project

LinkedIn/StepStone job → grounded **Anschreiben** + **Lebenslauf** (Word, then PDF). Facts only from your experience bank — agents never invent. German by default; `--language en` / UI when the ad is English. Fit is a **manual pre-filter** (no fit agent).

Setup / prompts for a new applicant: [`README.md`](README.md).

## Operating rules

1. **Home:** This folder — `scraper/`, `pipeline/`, `ui/`, local `Applications/` templates.
2. **Deliverables:** `<root>/<Company>/<Job>/` with `job_description.txt`, `{APPLICANT_NAME} - Anschreiben 2026.docx`, `{APPLICANT_NAME} - Lebenslauf 2026.docx`, matching PDFs after step 06. Legacy flat `Applications/<Company>-<Job>/` still works.
3. **Modes:** **A** `pipeline/run_agents.py --url …` · **B** `scraper/scrape_linkedin.py` · **C** `scrape_linkedin_search.py` → promote · **StepStone** `scrape_stepstone.py` · **D** `new_application.py "Company" "Job"`. Paths: `S7/…`, `HD/…`, or `Applications/…`.
4. **Storage:** Plan A `/Volumes/S7/application` → Plan B `/Volumes/HD/application` → local `Applications/`. Templates stay local. Do not migrate old folders.
5. **Language:** German default; set `en` per job. No translation stage. Master portfolio stays English under `Applications/template_application/`.
6. **Fit:** If not a personal fit, stop — no letter/CV for that job.
7. **CV:** Static header/skills (`static_cv_part.JSON`); bullets via Claude (`04_cv_draft`) → `cv_bullets.json` → auto Lebenslauf → `after_cv_choice` menu (OpenAI CV review / letter / re-render / own feedback / regen / jump / quit). No PDF here.
8. **Letter:** Claude (`05_letter`) → opener A/B/Both → `letter.json` → auto Anschreiben → `after_letter_choice` (re-render / reviews / regen / feedback / jump / quit). Then **edit Word** → step **06 PDF only** (does not re-fill Word).
9. **Review:** Always OpenAI (`07_review`), never Claude grading itself. Fresh chat each time. You paste curated feedback into `08_refine` (same Claude writer chats).
10. **Facts:** Only from the experience bank. Per job: `all_experiences_1.md` then selector writes `_2.md`, `_3.md`, … Writers use the **latest** numbered file.
11. **Secrets:** `.env` only; never commit keys, `.linkedin_profile/`, or personal `Applications/` content.

## Structure

```text
.env                      # secrets (gitignored)
apps_storage.py           # S7 / HD / local write root + nested Company/Job
scraper/                  # LinkedIn / StepStone → folders or _inbox
pipeline/
  run_agents.py           # Mode A interactive pipeline
  agents/                 # 01–05, 07–08 (prompts next to each run.py)
  steps/                  # after_cv_choice, after_letter_choice, g_render_docx, h_export_pdf
  llm/                    # provider clients + session.json / export_for_chat.json
  schemas/                # JSON schemas (local / gitignored; copies also under agents/)
Applications/             # templates + legacy jobs (local; gitignored)
  template_application/   # .docx masters, portfolio MD, static_cv_part.JSON
ui/                       # optional browser UI → http://127.0.0.1:8765
```

## Architecture

**Import bootstrap:** each `run.py`/step puts `pipeline/` on `sys.path` and does `from config import …` (not `pipeline.config`). Run from project root. `config.py` adds `PROJECT_ROOT` for `apps_storage`.

**LLMs by role** (keys in `.env`):

| Provider | Role |
|----------|------|
| Gemini | `01_extract` → `meta.json`, `02_research` → `company_research.json` (key/model fallback on 401/403/429/503) |
| Claude | Sole writer: `04_cv_draft`, `05_letter`, `08_refine` (`ANTHROPIC_DRAFT_MODEL`) |
| OpenAI | Reviewer only: `07_review` (`prompt_cv.txt` / `prompt_letter.txt` / `prompt.txt`) |

**Flow:** `01 → 02 → 03 → 04` (auto Lebenslauf) → after-CV menu → `05` (auto Anschreiben) → after-letter menu → edit Word → `06` PDF. Word via `g_render_docx.py` (`docxtpl`). PDF via Microsoft Word / AppleScript (`h_export_pdf.py`) — PDF-only, no re-fill.

**Gotchas:** reuse `config.py` artifact names; validate LLM JSON against schemas; `pipeline/llm/client.py` is legacy NHR — don’t copy its debug logging; no test suite — smoke-test with local fixtures if you have them.

## Storage

First usable root (≥500 MB free):

1. `/Volumes/S7/application`
2. `/Volumes/HD/application`
3. local `Applications/`

Override: `APPLICATIONS_EXTERNAL_DIRS`, `APPLICATIONS_EXTERNAL_DIR`, `APPLICATIONS_MIN_FREE_MB`.

## Scraper modes

| Mode | Input | Output | Entry |
|------|-------|--------|-------|
| **A** | One `/jobs/view/…` | Scrape → interactive agents | `pipeline/run_agents.py --url '…'` |
| **B** | `links.txt` URLs | `<root>/<Company>/<Job>/` only | `scraper/scrape_linkedin.py` |
| **C** | Search URL | `<root>/_inbox/<run>/` text | `scrape_linkedin_search.py` + `promote_inbox.py` |
| **StepStone** | Search/list URL | `_inbox/stepstone_<run>/` | `scrape_stepstone.py` |
| **D** | Pasted JD | New folder → pipeline | `new_application.py` |

```bash
python3 pipeline/run_agents.py
python3 pipeline/run_agents.py --url 'https://www.linkedin.com/jobs/view/…'
python3 pipeline/run_agents.py Applications/<Company>/<Job> --from 05
python3 pipeline/run_agents.py Applications/<Company>/<Job> --language en --until 04

python3 scraper/scrape_linkedin.py
python3 scraper/scrape_linkedin_search.py --url '…'
python3 scraper/promote_inbox.py Applications/_inbox/<run_id> --numbers 1,3,5
python3 scraper/scrape_stepstone.py
python3 scraper/new_application.py "Company" "Job Title"
```

At each step: Enter = run, `s` = skip, `j` = jump (01–06), `q` = quit.

## Agents & menus

```text
01_extract          Gemini → meta.json
02_research         Gemini → company_research.json
03_select_experience → next all_experiences_N.md
04_cv_draft         Claude → cv_bullets.json → auto Lebenslauf → after_cv_choice
05_letter           Claude → letter.json → auto Anschreiben → after_letter_choice
07_review           OpenAI (cv | letter | package) → review.json
08_refine           pasted feedback → same Claude chats → re-render Word
06                  PDF only from existing .docx
```

**After CV:** (1) OpenAI CV review → optional refine (2) letter (3) re-render Word (4) own feedback (5) regen (j) jump (q) quit.

**After letter:** re-render / letter review / regen / own feedback / package review / CV review / jump / quit — then edit Word → step 06.

```bash
python3 pipeline/agents/07_review/run.py Applications/<Company>/<Job> --mode cv
python3 pipeline/agents/08_refine/run.py Applications/<Company>/<Job> --target letter
python3 pipeline/run_agents.py Applications/<Company>/<Job> --from 06
```

## Per-job folder

```text
<root>/<Company>/<Job>/
  job_description.txt
  all_experiences_1.md … N.md
  company_research.json / meta.json / cv_bullets.json / letter.json / review.json
  session.json / export_for_chat.json
  {APPLICANT_NAME} - Anschreiben 2026.docx|.pdf
  {APPLICANT_NAME} - Lebenslauf 2026.docx|.pdf
```

Master portfolio + static CV + Word masters live under `Applications/template_application/` (local).

## Language & CV

- Employer text: German default; `session.json` → `output_language` (`de`|`en`)
- English jobs use English `.docx` masters; output filenames stay Anschreiben / Lebenslauf
- Changing language does not rewrite JSON — regenerate 04/05
- Static: header/skills/education in `static_cv_part.JSON` · Dynamic: `bullets_*` per job

## Models / secrets

Copy `.env.example` → `.env`. Set `APPLICANT_NAME` for output filenames.

| Vars | Use |
|------|-----|
| `APPLICANT_NAME` | Word/PDF stem |
| `LINKEDIN_EMAIL` / `LINKEDIN_PASSWORD` | Scraper (optional) |
| `GOOGLE_API_KEY` (+ fallback) | Gemini 01/02 |
| `ANTHROPIC_API_KEY` / `ANTHROPIC_DRAFT_MODEL` | Writer 04/05/08 |
| `OPENAI_API_KEY` / `OPENAI_REASONING_MODEL` | Reviewer 07 |
| `GEMINI_*` / `FALLBACK_GEMINI_MODEL` | Gemini model IDs |
| `NHR_*` / `CHEAP_MODEL` / `STRONG_MODEL` | Legacy gateway |

## Browser UI (optional)

```bash
python3 ui/server.py              # http://127.0.0.1:8765
python3 ui/server.py --port 9000
```

Same pipeline and files as the terminal; jobs list, parallel runs, scraper buttons.

## Non-goals (v1)

- Auto-fit / auto-promote from inbox
- Rewriting skills per job
- Dual GPT+Claude letter drafts or a combine step
