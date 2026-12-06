# Jev

[![CI](https://github.com/Raviteja-1851/jev-job-router/actions/workflows/ci.yml/badge.svg)](https://github.com/Raviteja-1851/jev-job-router/actions/workflows/ci.yml)

Jev is an LLM-powered gate and ranker for job postings. It decides **APPLY**, **SKIP**, or **UNSURE** before anyone spends time on a listing.

Designed and built by [Raviteja Bejawada](https://github.com/Raviteja-1851).

Most "apply to everything" loops waste the expensive step. A posting in another country, a 8-year minimum, a staffing repost, or a salary under the floor can be rejected with ordinary Python. Jev runs those checks first, then spends one cheap model call on whatever is still open. APPLY and SKIP are decisive. UNSURE is the only verdict a stronger model or a person should look at.

## Problem

A job search that is filtered only by a board's own fields still lets bad postings through:

- The location string says `Berlin, DE`. A search set to "United States" does not notice, and `DE` is also Delaware.
- Structured "minimum years" says 2. The posting text says `8+ years, or 4+ with a PhD`.
- The same role shows up again from a staffing firm, on a C2C contract, or under a pay band the candidate will not take.
- The description is a stub, so a confident APPLY would be a guess.

Jev is the gate in front of an apply queue. Fetch stays outside this repo (see `FETCH.txt`). Ranking and the decision log stay here.

## Architecture

```mermaid
flowchart LR
  fetch[Fetch] --> gates[Pre-gates]
  gates --> llm[LLM gate]
  llm --> rank[Rank]
  rank --> queue[Apply queue]
  queue --> review[AI / human review]
```

Fetch writes postings to disk. Pre-gates score the obvious rejects with no model call. What remains goes to one [TypeSafe](https://typesafe.ai) `system_one` call on `jev-latest`. Rank orders APPLY by fit, with a sponsorship boost and a penalty for defense, utility, and government employers. The apply queue takes APPLY ids. Review is for UNSURE only.

A posting that fails a pre-gate never reaches the model. It is still ranked: SKIP when a rule fired, UNSURE when the text is too thin or the years language is cut off. Those UNSURE rows are the escalation path.

```text
src/jev_router/
  gate.py            location, years, pay, staffing, sponsorship
  h1b.py             local USCIS employer lookup
  h1b_download.py    downloads the public CSVs into data/h1b/
  prompts.py         question schema, filled from config
  scoring.py         model call, merge, optional UNSURE escalation
  cli.py             jev / python -m jev_router
```

## Design decisions

**Deterministic gates run before the LLM.** Location, required years, staffing and duplicate reposts, pay, sponsorship or clearance, seniority, internships, and closed postings are pure functions. They are testable without a network, and they are the same rules the model is asked to apply. The model is for fit and for cases the parser cannot see.

**A scored posting costs about $0.0002.** `jev-latest` is priced at $0.042 per million input tokens and the output is free. A typical call is about 5,000 input tokens: `5000 × 0.042 / 1e6 ≈ $0.00021`. The table prints the measured token count and the per-call cost. Pre-gate skips cost nothing.

**UNSURE escalates. APPLY and SKIP do not.** UNSURE means the evidence is missing or conflicting: a Senior title with no years, a location that could be two countries, a description under 200 characters, or a years sentence cut off mid-phrase. Set `model.unsure_escalation` to a stronger model id and Jev asks that model once. Leave it null and those rows wait for a person. Either way the cheap model is not asked to guess.

**Freshness is 6 hours, then 24, then a 48-hour cutoff.** `FETCH.txt` starts at `datePosted: 6h`. If that returns fewer than 20 jobs it retries at 24h, then at 7 days sorted newest, and drops anything older than 48 hours. Nothing older than 48 hours is ranked.

**`DE` is Delaware unless the rest of the string is Germany.** `Wilmington, DE` is a US state code. `Berlin, DE` and `Munich, DE` are Germany, because the city is a foreign place and the code is not allowed to win. The same rule keeps `San Francisco, CA` in California rather than Canada. H-1B names get the same kind of care: `Amazon` sums the `amazon …` employer family, and a 4-letter `Meta` is not allowed to fuzzy-match MetLife.

## Example output

Fictional employers only. This is the table `jev` prints after a model pass. Fit scores below are a sample of that formatter, not a live API response. `Berlin, DE` is a skip. `Wilmington, DE` is not.

```text
jev  APPLY 2 (showing top 2)  UNSURE 1  SKIP 4  (considered 7; Jev scored 3)
Vd      Fit   Yrs   Location           Company              Role                         Sponsor     Reason
APPLY   3.40  3-4   Austin, TX         Northwind Labs       AI Engineer                  uscis:128   fit 3.40; no hard blockers
        nw-1042  https://jobs.example.com/northwind/ai-engineer
APPLY   2.80  n/s   Wilmington, DE     Dover Sample Co      Applied AI Engineer          tsenta:yes  fit 2.80; no hard blockers; years not stated; judged by level=mid
        dv-17  https://jobs.example.com/dover/ai-engineer
UNSURE  —     n/s   Remote - USA       Litware Sample       Senior LLM Engineer          unknown     Senior title but minimum years are not stated
        lw-2  https://jobs.example.com/litware/senior-llm
Skipped: location=1, low_pay=1, staffing=1, years_5+=1
Jev: 3 scored, 14700 input tokens, $0.000617 total ($0.042/M input, output free); ~4900 tokens/call, $0.000206/call
```

| Verdict | Company | Role | Why |
| --- | --- | --- | --- |
| APPLY | Northwind Labs | AI Engineer | Austin, fit 3.40, USCIS sponsorship history |
| APPLY | Dover Sample Co | Applied AI Engineer | Wilmington, DE is Delaware, not Germany |
| UNSURE | Litware Sample | Senior LLM Engineer | Senior title, years not stated |
| SKIP | Spree Fictional GmbH | AI Engineer | `Berlin, DE` is outside the US |
| SKIP | Fabrikam Widgets | AI Engineer | Listed maximum is $55,000 |
| SKIP | Contoso Recruiting | AI Engineer | Staffing / C2C repost |
| SKIP | Adventure Works Sample | AI Engineer | Text requires 8+ years, or 4+ with a PhD |

The same file with no API key, gates only:

```bash
python -m jev_router examples/postings.json --precheck-only
```

```text
jev  APPLY 0 (showing top 0)  UNSURE 3  SKIP 4  (considered 7; Jev scored 0)
Vd      Fit   Yrs   Location           Company              Role                         Sponsor     Reason
UNSURE  —     n/s   Austin, TX         Northwind Labs       AI Engineer                  unknown     no Jev answers and no decisive structured skip
UNSURE  —     n/s   Wilmington, DE     Dover Sample Co      AI Engineer                  unknown     no Jev answers and no decisive structured skip
UNSURE  —     n/s   Remote - USA       Litware Sample       AI Engineer                  unknown     posting text is too short or a placeholder; cannot judge fit
Skipped: location=1, low_pay=1, staffing=1, years_5+=1
```

Wilmington survives the location gate. The two open roles are UNSURE here only because `--precheck-only` did not call the model. The thin Litware stub is UNSURE even in a full run.

## Quickstart

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

cp config.example.yaml config.yaml
cp .env.example .env
# Jev does not load .env. It reads TYPESAFE_API_KEY from the environment only.
export TYPESAFE_API_KEY="replace-with-your-typesafe-key"

python -m jev_router.h1b_download          # public USCIS CSVs -> data/h1b/ (gitignored)
python -m jev_router examples/postings.json --precheck-only
```

A scored run also needs a local résumé file. Jev drops lines that look like a phone, email, street address, or national id before the text is sent. Do not commit that file.

```bash
python -m jev_router postings.json \
  --resume resume.txt \
  --exclude applications.json \
  --top 10
```

`python -m jev_router --print-ids recommendations.json` lists ids and does not call the model. The fetch steps that produce those files are in `FETCH.txt`.

## Config

`config.example.yaml` is the default search. Copy it to `config.yaml` (gitignored) for a real one. The loader uses `./config.yaml` when it exists, otherwise the example.

| Setting | Example | What it changes |
| --- | --- | --- |
| `candidate.years_of_experience` | `4` | Years stated in the prompt |
| `candidate.max_acceptable_minimum` | `4` | `4+` is allowed, `5+` skips |
| `candidate.degree` | `masters` | Which "or N years with a degree" path counts. A master's path is used. A PhD-only path is not. |
| `candidate.needs_sponsorship` | `true` | Skip no-sponsorship, citizen-only, and clearance postings |
| `candidate.summary` | see the file | Fit prompt. No phone, email, address, or visa dates. |
| `pay.minimum_usd` | `70000` | Skip when the listed annual maximum is below this |
| `companies.exclude` | `[]` | Whole-word employer names to skip |
| `roles.targets` | AI Engineer, … | Title search documented in `FETCH.txt`. Not a hard gate. |
| `model.unsure_escalation` | `null` | Stronger model id for UNSURE rows only |
| `h1b.data_dir` / `h1b.years` | `data/h1b`, 2023–2021 | Local USCIS files |

The API key is not a config field. `read_api_key()` returns `TYPESAFE_API_KEY` and nothing else. The client is constructed with that value. It is never printed or written to the decision log.

## Testing

```bash
pip install -e ".[dev]"
ruff check .
ruff format --check .
pytest
```

The tests cover location parsing (including Delaware vs Germany), years extraction (including the PhD alternative), staffing and repost detection, the pay floor, sponsorship, and a mocked model call. They do not download USCIS data and they do not call TypeSafe. H-1B tests use a three-employer CSV in a temp directory.

GitHub Actions runs ruff and pytest on Python 3.11 and 3.12, and fails if a CSV, a résumé, a decision log, or a `.env` file is tracked.

## Roadmap

- Default the UNSURE escalation model once a second model id is the standard choice.
- More inputs than the Tsenta recipe in `FETCH.txt`. [x-job-radar](https://github.com/Raviteja-1851/x-job-radar) already finds hiring posts on X and sends them here.
- A public confusion set for H-1B family matching, so prefix rules can be tuned in the open.
- Hand APPLY ids to [agentic-apply-orchestrator](https://github.com/Raviteja-1851/agentic-apply-orchestrator).
- Named config profiles for different searches.

## Companion repos

- [agentic-apply-orchestrator](https://github.com/Raviteja-1851/agentic-apply-orchestrator) — multi-agent pipeline that takes a ranked apply queue and runs the application flow.
- [x-job-radar](https://github.com/Raviteja-1851/x-job-radar) — finds hiring posts on X, extracts structured roles, and routes them through this gate.

## License

MIT. Copyright (c) 2026 Raviteja Bejawada. See [LICENSE](LICENSE).
