# Evaluation

Measured numbers for the requirements that carry numbers, re-runnable by anyone on the team.
All scripts run from the repo root with the index built (`python vector_search.py index chunks.json`).

| Requirement | Metric | Result (2026-10-14) | Target | Script |
|---|---|---|---|---|
| R4 retrieval relevance | hit@3 over 35 labeled in-scope queries | **94.3%** (33/35), MRR 0.800 | ≥ 85% | `run_eval.py` |
| R14 supported claims | sentences judged supported by their cited passages | **97.9%** (137/140) | ≥ 95% | `claims.py` |
| Unsupported questions | refusal rate on 5 out-of-scope queries | **100%** (5/5); 1 in-scope query also refused (#15) | 100% | `claims.py` |
| R11 resource metadata | records with title, category, unit, URL, retrieval date | **30/30**; contact found on 10/30 (never guessed) | 30/30 | `../enrich.py --check` |
| Response time | p50 / p95 seconds | sequential **5.3 / 35.2**; 10 concurrent users **23.0 / 29.0, 0 errors** (second run same day, endpoint degraded: **48.4 / 60.0, 2 client timeouts**; a bare one-word request took 26 s) | p95 ≤ 5 s at 10 users | `run_answers.py`, `load_test.py` |
| Response time, local model | p50 / p95 seconds, gemma3:12b via Ollama on an RTX 5080 laptop (16 GB) | sequential **4.1 / 5.8**; 10 concurrent users **22.9 / 32.9, 0 errors** | p95 ≤ 5 s at 10 users | same, with the three `NAVIGATOR_LLM_*` variables set |
| R14 + refusals, local model | same judge procedure, judged by qwen2.5:7b-instruct | **91.9%** supported (124/135); OOS refusal **80%** (4/5); 0 in-scope refusals | ≥ 95% / 100% | `claims_local.csv`, `answers_local.jsonl` |
| Corpus freshness | every indexed URL re-fetched, text hashed with the scraper's element rules | 2026-10-22: **96 checked, 0 removed, 2 redirected** (`employers/cpt.aspx` moved under `employers/recruiting/`, accessibility page is now https); baseline recorded, content diffs start on the next run | ≤ 1 month old (R9) | `../refresh.py`, `freshness.json`, monthly CI job `freshness.yml` |

**Response time is the one open requirement, and the local-model row shows why it is a hardware question.** On a 16 GB laptop GPU a 12B model answers one question in ~4 s but serves one request at a time, so ten users queue (p95 32.9 s, zero errors). Raising Ollama's parallel slots to 4 spilled a third of the model to CPU and one request took 119 s, so that knob is useless at this memory size. The same client against a larger local model with batching (vLLM on the sponsor's GB10, 128 GB) is the path to 5 s at 10 users. Local grounding is also lower (91.9% vs 97.9% remote) because the 12B model is weaker and the local judge is stricter; those two numbers are not directly comparable and the manual 30-answer audit remains the ground truth.

**Response time against the free remote endpoint.** Retrieval takes ~0.3 s; the rest is the model endpoint. Single requests to the free NVIDIA endpoint ranged from 3 s to 37 s during testing, and it rate-limits at ~10 simultaneous long prompts, so `answer.py` caps in-flight model calls (`NAVIGATOR_LLM_CONCURRENCY`, default 4) and queues the rest: zero errors, longer waits. Meeting 5 s at 10 users needs a model the team controls: the sponsor's GB10 running a local model through the same `llm.py` with two environment variables changed. That is the planned Nov 9 work, and the load test re-runs there unchanged.

## Files

| File | What it does |
|---|---|
| `queries.jsonl` | 40 questions: 35 in-scope across the seven README categories with hand-labeled expected pages, 5 out-of-scope that should be refused. Edit and re-run; labels are the team's to review. |
| `run_eval.py` | hit@3 and MRR through `hybrid_search.retrieve`. `--min-hit3 0.85` makes it a CI gate. Writes `results.csv`. |
| `run_answers.py` | Runs every query through `answer.py`, records the answer, cited passages, refusal flag, seconds. Writes `answers.jsonl`. |
| `claims.py` | Splits each answer into sentences and asks a judge model whether each is supported by only the passages it cited. Writes `claims.csv`. |
| `load_test.py` | N concurrent users against a running `serve.py`; p50/p95/max. |
| `answers_local.jsonl`, `claims_local.csv` | The same two outputs produced with the local gemma3:12b model, kept separately so both rows above are reproducible. |

## On the sponsor's GB10 (DGX Spark): the four commands that close the latency row

The box has 128 GB of unified memory, so it can hold a model 3-6x larger than the laptop's and answer several users at once. Same code, different `.env`.

```
git clone https://github.com/arianasookoo/aipsuchatbot && cd aipsuchatbot
git checkout advait/eval-answer-service
bash setup.sh gemma3:27b                     # or qwen3:32b, llama3.3:70b; needs Ollama installed on the box
OLLAMA_NUM_PARALLEL=8 ollama serve &         # lets Ollama batch requests; the laptop could not afford this at 16 GB
.venv/bin/python serve.py --host 0.0.0.0 &   # --host so other machines on the network can reach it
.venv/bin/python eval/load_test.py --users 10      # p50 / p95 at 10 users: the number the requirement asks for
.venv/bin/python eval/run_answers.py && .venv/bin/python eval/claims.py   # R14 + refusals for that model
```

Record the result as a new row in the table above with the model name and date. Try models in this order and stop at the first that passes p95 ≤ 5 s with R14 ≥ 95%: `gemma3:27b` (17 GB), `qwen3:32b` (20 GB), `llama3.3:70b` (43 GB). If none passes on latency alone, `OLLAMA_NUM_PARALLEL` is the knob; if none passes on grounding, the prompt is the knob, not the model.

## How to read the numbers honestly

- Retrieval labels were written by one person (Advait Sadineni) against the 96 scraped pages. The two misses (#18, #26) returned pages a reader might call relevant; the labels were kept strict rather than adjusted to pass.
- Per category: recruiting 7/7, research 5/5, capstone 5/5, student orgs 4/5, events 4/5, giving 5/5, employee education 3/3. Employee education has only two pages in the corpus, which is a coverage problem for the scraper, not a ranking problem.
- The three unsupported sentences: one is a sentence-splitting artifact ("Monday through Friday)." split off its parent), one adds an approval window the page does not state, one names a calendar page not among the cited passages. The one in-scope refusal (#15, capstone submission deadline) is a retrieval miss: the deadline sentence sits in a chunk that was not in the top five.
- The claim judge is a second model checking the first. The test plan's 30-answer manual audit remains the ground truth; `claims.csv` lists every sentence so that audit is a read-through, not a rebuild.
- Latency here is this laptop plus a remote model endpoint, or this laptop's GPU for the local row. On the sponsor's hardware the number changes; re-run there.
- Local model setup (any OpenAI-compatible server works; this is what the local row used):

  ```
  ollama pull gemma3:12b
  set NAVIGATOR_LLM_BASE=http://127.0.0.1:11434/v1
  set NAVIGATOR_LLM_KEY=ollama
  set NAVIGATOR_LLM_MODEL=gemma3:12b
  ```

## Pipeline these scripts measure

```
question -> hybrid_search.retrieve (keyword + MiniLM/Chroma, rank fusion)  <- run_eval.py measures this
         -> answer.py: 5 passages -> model -> sentences, each must cite [n]
            uncited sentences dropped; NO_VERIFIED_ANSWER -> closest-page handoff
         -> claims.py: judge model checks each sentence against its cited passages
```

## Stakeholder retest, 2026-12-04

Two testers used the deployed build on 2026-12-02/03 (team file `Feedback from users.docx`): an associate dean asked four questions, an employer-relations staff member asked three. Their questions are now rows 41-47 of `queries.jsonl` (category `stakeholder`) and they re-run with everything else.

| Finding (tester) | Change | Measured |
|---|---|---|
| Student-facing pages outrank the employer page ("how do I attend a career fair" returned the students' events page first, the employer page fourth) | `answer.retrieve_for_partners`: fetch 2k candidates, one block per page, pages under `/students/` or `/facultystaff/` ranked behind the rest. `run_eval.py` now scores this function (`NAVIGATOR_EVAL_RAW=1` scores bare `hybrid_search.retrieve`). Prompt rule 3 adds "write for the organization asking". | hit@3 over 42 in-scope queries: **92.9% raw -> 97.6%**, MRR 0.794 -> 0.821; stakeholder 6/7 -> 7/7; the original 35: 33 -> 34 (query 26 now rank 3). Two queries lost a rank but stay in the top 3 (#4: 1->2, #22: 1->3). |
| Ten source links, two unique destinations | `answer.one_per_page` merges passages that share a URL before numbering, so a page is cited and listed once | `tests/test_answer.py` (29 tests pass); `fig6_career_fair.png` shows one link per page |
| 29-54 s per answer | `answer()` returns `timing: {retrieval_s, model_s}`; `app.html` shows "x s (model y s)" so the slow part is named, not guessed | Local gemma3:12b, this laptop: retrieval 0.09-0.16 s; model 2.5-3.8 s warm, **50.9 s on the first call while Ollama loads the model**. The 29-54 s the testers saw matches a cold model or the shared hosted endpoint (3-70 s), not retrieval. (`stakeholder_answers_2026-12-04.json`) |
| No way back to the main page | `app.html`: "Start over" button in the header once a question is asked; restores the landing screen and starter questions | `fig7_start_over.png`; `figs/shoot_feedback.py` asserts the button is hidden on landing and visible after a question |
| Answer said SEDTAPP; the live page says SEDI | Not a code change: the 96-page index here carries the current name (SEDI appears on the Learning Factory sponsor page). The deployed build indexes `sedtapp.psu.edu` pages that still carry the old name; `refresh.py --rebuild` on that build re-fetches them | `python refresh.py --dry-run` on this corpus; the deployed corpus is not in this repository |
| "what capstone projects were done in the past?" | Refused here with a handoff to the Learning Factory sponsor page: the showcase page (`lf.psu.edu/past-showcases/`) is not among the 96 seeds. Add it to the crawl seeds on the next rebuild | `stakeholder_answers_2026-12-04.json` |
