# Cover Letter Project

Turn job posts into Word + PDF applications: Anschreiben + Lebenslauf, grounded in the experience bank. Employer text is German by default; switch a job to English when the ad is in English.

## Structure

```text
.env                      # secrets (gitignored)
apps_storage.py           # HD vs local write root + nested Company/Job helpers
scraper/                  # LinkedIn → application folders (three clear modes)
    scrape_linkedin.py           # Mode B: links.txt → <root>/<Company>/<Job>/
    scrape_linkedin_search.py    # Mode C: one search URL → <root>/_inbox/
    scrape_stepstone.py          # StepStone search URL → <root>/_inbox/stepstone_…/
    promote_inbox.py             # Mode C follow-up: inbox → <root>/<Company>/<Job>/
    new_application.py           # Mode D: starter → <root>/<Company>/<Job>/
    links.txt                    # Mode B job URLs
    search_url.txt               # Mode C search URL
    stepstone_url.txt            # StepStone search URL
pipeline/                 # single interactive pipeline + agents
  run_agents.py           # Mode A: scrape → 01 → 02 → 03 → 04 (+ letter via menu / --from 05)
  ui_io.py                # terminal + browser prompt/log routing
  steps/                  # after_cv_choice, after_letter_choice, g_render_docx, finalize_package, h_export_pdf
  agents/                 # 01–05, 07–08 (prompts live next to each agent)
  llm/conversations.py    # session.json + export_for_chat.json
  schemas/                # JSON schemas for LLM output (local)
Applications/             # local templates + legacy jobs (always on MacBook)
  template_application/   # masters: .docx, portfolio MD, static_cv_part.JSON
  folder_to_duplicate/    # Mode D starter (use new_application.py)
  <Company>-<Job>/        # legacy flat jobs (unchanged; still open in pipeline)
/Volumes/S7/application/  # Plan A write root when S7 is connected
/Volumes/HD/application/  # Plan B when S7 offline / low space
  <Company>/<Job>/        # new jobs: company folder → job folder
  _inbox/<run_id>/        # Mode C staging when writing to HD
ui/                       # browser UI (optional; terminal still works)
  server.py               # local HTTP UI → http://127.0.0.1:8765
  static/                 # index.html, app.css, app.js
```

## Browser UI (optional)

Local dashboard so you do not need to remember step numbers or menu keys. Same pipeline, same file output as the terminal.

```bash
cd own_project
python3 ui/server.py              # opens http://127.0.0.1:8765
python3 ui/server.py --no-browser # skip auto-open
python3 ui/server.py --port 9000
```

- **Jobs** — list from HD + local `Applications/` with step badges (01–06)
- **Pipeline** — pick job → language (German/English) → **Run to CV (01→04)** (one click, no confirms) or **Run interactive**; several jobs can run in parallel
- **Log** — live stdout stream (SSE), lines tagged per run
- **Scraper** — Mode A (URL + pipeline; optional auto through CV), B (batch URLs), C (LinkedIn search → inbox), **StepStone** (search → inbox), D (new folder), promote inbox → job folders
- **Parallel agents** — multiple pipeline jobs and Chrome scrapers at once (each LinkedIn scrape clones the gold login profile; LinkedIn may still rate-limit one account)

Terminal commands (`run_agents.py`, scrapers, etc.) still work unchanged.

## Storage (S7 → HD → MacBook)

New job folders / inbox use the first usable root (≥500 MB free, mounted, writable):

1. **`/Volumes/S7/application`** — Plan A
2. **`/Volumes/HD/application`** — Plan B
3. **`own_project/Applications/`** — laptop (worst case)

Templates always stay local. Existing flat `Applications/<Company>-<Job>/` folders are not moved.

Optional `.env`:

- `APPLICATIONS_EXTERNAL_DIRS` — colon-separated priority list (default `S7` then `HD`)
- `APPLICATIONS_EXTERNAL_DIR` — single-path override (legacy)
- `APPLICATIONS_MIN_FREE_MB` — free-space threshold (default `500`)

CLI paths: `S7/<Company>/<Job>`, `HD/<Company>/<Job>`, or `Applications/<Company>/<Job>` (local).

## Scraper modes (pick one)

| Mode | What you give | What happens | Entry |
|------|---------------|--------------|-------|
| **A** | One `/jobs/view/…` URL | Scrape → interactive agents (01→04…) | `pipeline/run_agents.py --url '…'` |
| **B** | Many job URLs in `links.txt` | Scrape only → `<root>/<Company>/<Job>/` | `scraper/scrape_linkedin.py` |
| **C** | One `/jobs/search/?…` URL (filters applied) | Scroll all results/pages → `<root>/_inbox/<run>/` text | `scraper/scrape_linkedin_search.py` |
| **StepStone** | One StepStone search/list URL | Paginate results → `<root>/_inbox/stepstone_<run>/` | `scraper/scrape_stepstone.py` |
| **D** | Pasted job text (no scrape) | `new_application.py` → fill `job_description.txt` → pipeline | `scraper/new_application.py` + `pipeline/run_agents.py` |

**Mode A — one job URL + interactive pipeline:**

```bash
python3 pipeline/run_agents.py
python3 pipeline/run_agents.py --url 'https://www.linkedin.com/jobs/view/…'
python3 pipeline/run_agents.py Applications/<Company>/<Job>
python3 pipeline/run_agents.py Applications/<Company>/<Job> --from 03
python3 pipeline/run_agents.py Applications/<Company>/<Job> --from 05
python3 pipeline/run_agents.py Applications/<Company>/<Job> --from 06
python3 pipeline/run_agents.py Applications/<Company>/<Job> --language en --until 04
```

**Mode B — batch scrape only** (many URLs in `scraper/links.txt`; stops after folders — no agents):

```bash
# edit scraper/links.txt (one LinkedIn job URL per line)
python3 scraper/scrape_linkedin.py              # default: headed off-screen/minimized
python3 scraper/scrape_linkedin.py --visible    # on-screen for login / 2FA
python3 scraper/scrape_linkedin.py --check-only
# later, per folder:
python3 pipeline/run_agents.py Applications/<Company>/<Job>
```

**Mode C — search scrape** (one search URL with your LinkedIn filters; downloads every result as text into `_inbox`, not full application folders):

```bash
# edit scraper/search_url.txt OR pass --url
python3 scraper/scrape_linkedin_search.py
python3 scraper/scrape_linkedin_search.py --visible
python3 scraper/scrape_linkedin_search.py --url 'https://www.linkedin.com/jobs/search/?…'
python3 scraper/scrape_linkedin_search.py --max-jobs 40 --max-pages 3

# review, then promote chosen numbers into Applications/<Company>/<Job>/:
python3 scraper/promote_inbox.py Applications/_inbox/<run_id> --list
python3 scraper/promote_inbox.py Applications/_inbox/<run_id> --numbers 1,3,5
python3 pipeline/run_agents.py Applications/<Company>/<Job>
```

**StepStone — search scrape** (StepStone search/list URL → dated `_inbox/stepstone_…/` folder; promote like Mode C):

```bash
# edit scraper/stepstone_url.txt OR pass --url
python3 scraper/scrape_stepstone.py
python3 scraper/scrape_stepstone.py --url 'https://www.stepstone.de/jobs/vollzeit'
python3 scraper/scrape_stepstone.py --max-jobs 20 --max-pages 3
python3 scraper/scrape_stepstone.py --visible

python3 scraper/promote_inbox.py Applications/_inbox/stepstone_<run_id> --numbers 1,3,5
python3 pipeline/run_agents.py Applications/<Company>/<Job>
```

**Mode D — manual paste** (no LinkedIn scrape; same pipeline from step 01):

```bash
python3 scraper/new_application.py "Company Name" "Job Title"
# fill Position / Company / JOB DESCRIPTION in the new folder's job_description.txt
python3 pipeline/run_agents.py S7/<Company>/<Job>   # or HD/… / Applications/… if offline
```

At each pipeline step: Enter = run, `s` = skip, `j` = jump to step (then type 01–06), `q` = quit. After-CV / after-letter menus also offer `j`.

```text
pipeline/agents/
  01_extract/             # Gemini → meta.json
  02_research/            # Gemini → company_research.json
  03_select_experience/   # → next all_experiences_N.md
  04_cv_draft/            # Claude sole CV writer → cv_bullets.json
                          # → auto Lebenslauf.docx; then after_cv_choice
                          # (1 OpenAI CV review / 2 letter / 3 re-render Word / 4 own input / 5 regen)
  05_letter/              # Claude → letter_draft.json → opener A/B/Both → letter.json
                          # → auto Anschreiben (+ Lebenslauf); then after_letter_choice
                          # (re-render / letter|package|CV review → paste refine)
                          # then pipeline step 06: PDF only from existing Word
  07_review/              # OpenAI reviewer (never Claude): prompt_cv / prompt_letter / prompt
                          # package → review.json; each review = fresh ChatGPT conversation
  08_refine/              # paste curated feedback → same Claude 04_cv / 05_letter chats
```

No dual letter drafts and no combine step. Claude writes the **final** `letter.json` once (after opener choice). **OpenAI** reviews in a new conversation (different model than the writer). You skim an important-only digest, **paste** only what you want changed, then `08_refine` continues the existing Claude writer chat(s).

After `04_cv_draft`, **Lebenslauf.docx** is written automatically, then a terminal menu (`steps/after_cv_choice.py`) loops until letter or quit:

1. OpenAI feedback on CV bullets (`prompt_cv.txt`) — optional send to Claude to revise → re-render Word → menu again
2. Write cover letter — runs `05_letter` (draft → choose opener → auto Word → `after_letter_choice`)
3. Re-render `Lebenslauf.docx` from JSON (no PDF) → menu again
4. Own feedback — multiline terminal input → Claude revises bullets → re-render Word → menu again
5. Regenerate CV bullets from scratch → re-render Word → menu again
q. Quit

After letter: **Anschreiben.docx** (+ Lebenslauf when bullets exist) is written automatically, then (`steps/after_letter_choice.py`):

1. Re-render Word from JSON (`Anschreiben` + `Lebenslauf` when bullets exist)
2. OpenAI **letter** feedback → important digest → **paste** refine (CV / letter / both) → re-render Word
3. Regenerate letter from scratch → re-render Word
4. Own feedback → Claude revise (letter chat only) → re-render Word
5. OpenAI **package** review (`prompt.txt` → `review.json`) → important digest → **paste** refine → re-render Word
6. OpenAI **CV** feedback → digest → **paste** refine → re-render Word
q. Quit

Edit the Word files, then pipeline **step 06** (Enter / s / q): export PDFs only from existing `.docx` (`finalize_package` → `h_export_pdf`; does not re-fill Word).

PDF alone (needs Microsoft Word on this Mac; edit `.docx` first):

```bash
python3 pipeline/run_agents.py Applications/<Company>/<Job> --from 06
python3 pipeline/steps/finalize_package.py Applications/<Company>/<Job>
python3 pipeline/steps/h_export_pdf.py Applications/<Company>/<Job>
```

Package / refine alone:

```bash
python3 pipeline/agents/07_review/run.py Applications/<Company>/<Job>
python3 pipeline/agents/07_review/run.py Applications/<Company>/<Job> --mode cv
python3 pipeline/agents/07_review/run.py Applications/<Company>/<Job> --mode letter
python3 pipeline/agents/08_refine/run.py Applications/<Company>/<Job> --target letter
python3 pipeline/agents/08_refine/run.py Applications/<Company>/<Job> --target both --feedback-file note.txt
```

## Per-job folder

```text
<root>/<Company>/<Job>/          # new layout (HD or local Applications)
# legacy still works:
Applications/<Company>-<Job>/
  job_description.txt
  all_experiences_1.md          # full copy of master portfolio (never overwrite)
  all_experiences_2.md …        # selector outputs (new counter each run)
  company_research.json         # optional; from 02_research
  meta.json / cv_bullets.json / letter.json / review.json
  session.json / export_for_chat.json
  Nassib Aboud - Anschreiben 2026.docx
  Nassib Aboud - Lebenslauf 2026.docx
  Nassib Aboud - Anschreiben 2026.pdf   # after step 06 / finalize_package
  Nassib Aboud - Lebenslauf 2026.pdf
```

**Master portfolio:** `Applications/template_application/Career_Experience_Portfolio_edited(1).md`  
**Shared static CV (not copied per job):** `Applications/template_application/static_cv_part.JSON`

**Regression fixtures:**
- Easy: `Applications/Brainlab-Product_Owner_Integrated_OR`
- Hard-fit: `Applications/SIXT_Product_Owner ` (note trailing space in folder name)

Flow:

1. Scrape JD → `job_description.txt` + `all_experiences_1.md` via `scraper/` (or `pipeline/run_agents.py`)
2. Interactive: `01_extract` → `02_research` → `03_select_experience` → `04_cv_draft` (auto Lebenslauf) → (`after_cv_choice`: review / letter / re-render / own input / regen) → `05_letter` (menu option 2 or `--from 05`, auto Anschreiben) → `after_letter_choice` → **edit Word** → **06 PDF**
3. Letter alone: `python3 pipeline/agents/05_letter/run.py Applications/<Company>/<Job>` or `python3 pipeline/run_agents.py Applications/<Company>/<Job> --from 05`
4. PDF alone (after editing Word): `python3 pipeline/run_agents.py Applications/<Company>/<Job> --from 06`

Fit is **manual** — you pre-filter jobs yourself (no fit agent).

Selector alone:

```bash
python3 pipeline/agents/03_select_experience/run.py Applications/<Company>/<Job>
```

CV bullets (Claude sole writer):

```bash
python3 pipeline/agents/04_cv_draft/run.py Applications/<Company>/<Job>
```

After CV (menu alone — auto Lebenslauf, then review / letter / re-render / own input / regen):

```bash
python3 pipeline/steps/after_cv_choice.py Applications/<Company>/<Job>
```

Cover letter (Claude sole writer; opener A/B/Both then after-letter menu):

```bash
python3 pipeline/agents/05_letter/run.py Applications/<Company>/<Job>
```

## Language

- Employer-facing text (letter + CV bullets, greeting/title): **German by default**
- Per job: set `en` from the UI language dropdown or `python3 pipeline/run_agents.py … --language en`
- Stored on the job in `session.json` → `output_language` (`de` | `en`)
- English jobs fill `template_CV_add_bulletPoints_EN.docx` and `cover_letter_template_English_REDONE.docx`; output filenames stay Anschreiben / Lebenslauf
- Bank: English facts (master + per-job `all_experiences_*.md`)
- Changing language does not rewrite existing JSON — regenerate 04/05

## CV rules

| Static | Dynamic (per job) |
|--------|-------------------|
| Header, skills, education, volunteer (`static_cv_part.JSON`) | Bullet text (titles/dates stay in template for v1) |

## Models / secrets

`.env` from `.env.example`. Never commit `.env`, `.linkedin_profile/`, or keys.

| Vars | Use |
|------|-----|
| `LINKEDIN_EMAIL` / `LINKEDIN_PASSWORD` | Scraper (optional) |
| `NHR_LLM_BASE_URL` / `NHR_LLM_API_KEY` | Legacy NHR gateway path |
| `CHEAP_MODEL` / `STRONG_MODEL` | Legacy NHR models |
| `GOOGLE_API_KEY` / `FALLBACK_GOOGLE_API_KEY` | Gemini extract + research (key fallback on 401/403/429/503) |
| `ANTHROPIC_API_KEY` / `ANTHROPIC_DRAFT_MODEL` | CV draft (04) + **sole** letter writer (05) + refine (08) |
| `OPENAI_API_KEY` / `OPENAI_REASONING_MODEL` | Review (07): CV / letter / package — never the Claude writer |
| `GEMINI_EXTRACT_MODEL` / `GEMINI_RESEARCH_MODEL` | Multi-agent Gemini IDs |
| `FALLBACK_GEMINI_MODEL` | Optional second Gemini ID after key fallback fails |

## Agent rules

- Facts only from the experience portfolio / per-job `all_experiences_*.md` — no invented metrics/employers
- Letter (05) uses latest job-local `all_experiences_*.md`, not the master bank
- Selector deletes from `_1` and writes a **new** numbered file; never overwrites
- Keep structure flat and easy to review
- `export_for_chat.json` = full run record for continuing in ChatGPT/Claude

## Non-goals (v1)

- Auto-fit / auto-promote from Mode C inbox (you choose which jobs to promote)
- Rewriting skills per job
- Gradio as the batch entrypoint
- Dual GPT+Claude letter drafts or a combine/merge letter step
