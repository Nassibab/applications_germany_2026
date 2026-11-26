# Cover letter pipeline

LinkedIn/StepStone job → grounded German (or English) **Anschreiben** + **Lebenslauf** as Word, then PDF. Facts come only from your local experience bank.

## Your to-do (before first run)

1. `pip install -r requirements.txt` then `cp .env.example .env` — fill API keys + set `APPLICANT_NAME`.
2. Add locally under `Applications/template_application/` (gitignored):
   - experience portfolio `.md`
   - `static_cv_part.JSON` (header/skills + your `bullets_*` keys)
   - Jinja `.docx` masters for letter + CV
3. Copy JSON schemas into `pipeline/schemas/` (or keep the copies next to each agent).
4. **Edit prompts for you** (short notes below) — they drive tone and which facts get used.
5. Optional: LinkedIn snapshot at `scraper/.linkedin_profile/` if you scrape.

## Prompts to adjust

| File | What to change |
|------|----------------|
| `pipeline/agents/04_cv_draft/prompt.txt` | CV bullets. Keys must match your `static_cv_part.JSON` / Word template. Add your own example bullets only if useful. |
| `pipeline/agents/05_letter/prompt.txt` | Cover-letter structure, length, learning/courses tone. Drop rules that don’t fit your story. |
| `pipeline/agents/03_select_experience/prompt.txt` | What to keep/drop from the experience bank per job. |
| `pipeline/agents/07_review/prompt_*.txt` | How tough the OpenAI reviewer is (CV / letter / package). |
| `pipeline/agents/08_refine/prompt_revise_*.txt` | How Claude applies your pasted feedback. |

`01_extract` / `02_research` are usually fine as-is.

## Run

```bash
python3 pipeline/run_agents.py
python3 pipeline/run_agents.py --url 'https://www.linkedin.com/jobs/view/…'
python3 pipeline/run_agents.py Applications/<Company>/<Job> --from 05
python3 pipeline/run_agents.py Applications/<Company>/<Job> --language en

python3 scraper/scrape_linkedin.py
python3 scraper/scrape_linkedin_search.py
python3 scraper/new_application.py "Company" "Job Title"
```

Optional UI: `python3 -m ui.server` → http://127.0.0.1:8765

Full map (modes, menus, architecture, storage): [`PROJECT.md`](PROJECT.md).
