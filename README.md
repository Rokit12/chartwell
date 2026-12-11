# Chartwell: patient context, governed

**Theme 6 · Medical record management.** 25 synthetic patients generated with [Synthea](https://github.com/synthetichealth/synthea) (FHIR R4; no real data; not for clinical use) are organised into three governed datapacks. Care agents each see only what they should, and Meko itself enforces it.

**Key tools:** **fhir.resources** (validates records against the FHIR R4B standard) · **Microsoft Presidio** + **spaCy** (detect personal health information).

**Live demo:** [rokit12.github.io/chartwell/](https://rokit12.github.io/chartwell/). It's a recorded run on hosted Meko with Claude: click the numbered steps to replay what the agents did, and open any item to see its Meko decision trace. To run it live, follow [Setup](#setup).

## Contents

1. [Overview](#overview)
2. [Architecture](#architecture)
3. [Results](#results-offline-local-meko-stand-in)
4. [Retrieval quality and Meko self-learning](#retrieval-quality-and-meko-self-learning)
5. [Live with Claude on hosted Meko](#live-with-claude-on-hosted-meko)
6. [Demo video](#demo-video)
7. [Run](#run)
8. [Setup](#setup)
9. [FHIR validation and PHI protection](#fhir-validation-and-phi-protection)
10. [How it's built](#how-its-built)
11. [Models](#models)
12. [What running on hosted Meko taught us](#what-running-on-hosted-meko-taught-us)
13. [Meko plan limits](#meko-plan-limits)
14. [Notes](#notes)

## Overview

**Data.** `java -jar synthea.jar -p 25 -s 4242 -cs 4242 -a 55-85 Massachusetts`, then `python -m chartwell.fhir output/fhir` extracts each living patient's active conditions, active medications (RxNorm), allergies, latest dosing labs (LOINC: INR, eGFR, potassium, HbA1c) and recent encounters into `synthea_patients.json`. At load time `fhir.INJECT` plants six known medication problems in the four oldest patients; `app.provenance` records which items are Synthea and which were planted. The five hand-written cases are kept as test fixtures (`CHARTWELL_DATASET=fixtures`).

![Chartwell](docs/screenshots/chartwell.png)

| Agent | Reads | Writes |
|---|---|---|
| clerk | — | clinical, pharmacy, billing |
| summariser | clinical, pharmacy | — |
| med-rec | pharmacy (meds, allergies, dosing labs only) | pharmacy (`MED ALERT`) |
| care-plan | clinical, pharmacy | clinical (`CARE DECISION`) |
| billing | billing | — |

Each agent calls Meko as its own user, with Viewer or Contributor roles on just its datapacks (role plan and hosted setup: [docs/ACCESS.md](docs/ACCESS.md)). `python -m mekokit.verify_access chartwell` skips the app's own check and confirms Meko refuses everything else (15/15 on the local stand-in; not yet on hosted Meko).

Med-rec reads the patient's **complete** medication list (paged `memory_get_all`), not a ranked search, because a safety check must not miss a drug. It checks interactions, allergy conflicts, kidney dosing and missing monitoring against the medication-safety guide in the pharmacy KB, and shares alerts the care-plan agent acts on.

## Architecture

```mermaid
flowchart LR
  FH[Synthea FHIR bundles] --> V[fhir.resources<br/>R4B validation]
  V --> CL[(chartwell-clinical)]
  V --> PH[(chartwell-pharmacy<br/>meds + safety guide KB)]
  V --> BI[(chartwell-billing)]
  SUMM[Summariser] -->|cited summaries| CL
  MR[Medication reconciliation] -->|context_search| PH
  MR -->|alerts| CP[Care-plan agent]
  BA[Billing agent] -->|billing only| BI
  BA -.->|denied| CL
  BA --> PR[Presidio + spaCy<br/>PHI scan]
  SUMM & MR & CP & BA -.->|traces| AU[Audit report, redacted]
  SL[Meko self-learning] -.->|weak searches → context notes| PH
```

Solid arrows are what agents read and write in Meko; dotted ones are traces and the self-learning loop.

## Results (offline, local Meko stand-in)

| | Synthea (25 patients) | Hand-written fixtures (5) |
|---|---:|---:|
| Planted medication problems found | **6 / 6** | **6 / 6** |
| Other alerts | 1 on unmodified Synthea data, for clinical review: lisinopril + losartan that Synthea itself prescribed to PT-S01 | 0 false alerts (incl. a clean control patient) |
| Summary statements with a source | 403 / 403 | 35 / 35 |
| Billing → clinical access attempts denied | 25 / 25 | 5 / 5 |
| Traces in the audit report | 101 | 21 |

The six planted problems: warfarin + ibuprofen, missing INR, metformin at eGFR 27, lisinopril + losartan, amoxicillin with penicillin anaphylaxis, simvastatin + clarithromycin. An earlier live run of the fixture version on hosted Meko matched these numbers, and its replays reproduced from the live traces. **Live on hosted Meko, Synthea version** (Standard tier, Nov 28, 2026, [log](docs/live/chartwell-live-2026-11-28.log)): 25 patients, 382 memories across the clinical / pharmacy / billing datapacks, **6/6 planted problems found**, the same 1 finding on unmodified Synthea data, billing → clinical denied 25/25, 101 traces audited. Summaries had 234 statements live against 403 offline, all with a source: hosted search returns fewer record chunks per query.

The audit report (artifact) is built from the Meko traces: per case, which agent read which datapacks, memory writes, and every access denial.

## Retrieval quality and Meko self-learning

Every repo ships `mekokit/learning.py`, which uses Meko's self-learning tools on the hosted service. It runs in five steps:

1. `selflearning_query_log` lists the agents' searches that Meko rated low or mid.
2. For each one, Claude checks whether any stored memory or knowledge document answers it.
3. If one does, the loop adds a `CONTEXT NOTE` memory that pairs the question with that answer word for word.
4. `selflearning_verify` asks Meko to replay the original search and say whether its score went up.
5. Eight held-out probes (`chartwell/probes.py`) score retrieval before and after, with hit@1, hit@3 and MRR. If those probes get worse, the loop deletes its own notes.

Run on hosted Meko, 2026-12-04 ([json](docs/live/selflearning-cloud-2026-12-04.json)):

| Probes (held out) | hit@1 | hit@3 | MRR |
|---|---:|---:|---:|
| Before · as agents ask today | 100% | 100% | 1.00 |
| Before · as a plain question | 100% | 100% | 1.00 |
| After loop · as agents ask today | 100% | 100% | 1.00 |
| After loop · as a plain question | 100% | 100% | 1.00 |

| Datapack (Meko's replay of real agent searches) | Weak searches | Note added | Score up | Mean score gain | Band up | Reached high |
|---|---:|---:|---:|---:|---:|---:|
| chartwell-pharmacy | 0 | 0 | 0 | – | 0 | 0 |

The app now searches through `context_search`, so Meko's self-learning can see its searches. No weak searches had been logged when this ran, and the held-out probes were already 100%.

Run it yourself: `MEKO_MODE=cloud python -m mekokit.learning chartwell`. Use `--seed` for the local stand-in.

## Live with Claude on hosted Meko

Nov 29, 2026: hosted Meko (Standard tier) plus `claude-sonnet-5-5`, every model call real (0 fallbacks), [log](docs/live/chartwell-live-claude-2026-11-29.log).

6/6 planted problems found, the same 1 finding on unmodified Synthea data, billing → clinical denied 25/25, 101 traces audited. The model wrote 25 overviews and 25 care-plan notes: **110 of 115 overview sentences cite the numbered record facts**. The other 5 are the model's own observations, such as "the record lists conflicting CKD stages" (Synthea had recorded both stage 3 and 4) or "no medications are listed". It also flagged an eGFR of 6.7 that doesn't fit the recorded stage 4.

**Dec 1 rerun with FHIR validation and Presidio** ([log](docs/live/chartwell-live-claude-2026-12-01.log)): 32/32 bundles valid FHIR R4, 6/6 planted problems found, billing datapack PHI scan **0 findings**, and 6 PHI spans redacted from the audit excerpts (more than offline because the model's overviews name the patient); 109/114 overview sentences cite the record.

## Demo video
[docs/demo/chartwell.mp4](docs/demo/chartwell.mp4): narrated, captioned walk-through of every step (captions also in [chartwell.srt](docs/demo/chartwell.srt)). It is recorded from the dashboard on the local Meko stand-in, so anyone can regenerate it, and ends on the numbers from the live run on hosted Meko with Claude.
```bash
python scripts/demo_video.py          # add --live to record against hosted Meko and the model
```
Narration is in `docs/demo/narration.json`. The voice is Piper (`pip install piper-tts`, set `PIPER_VOICE` to an .onnx voice), or espeak-ng if Piper is not installed. Needs ffmpeg and playwright's Chromium.

Shot list for a longer hand-recorded version:
Organise → summaries (every line cited) → med-rec (open PT-S01: three alerts, one of them from Synthea's own prescriptions with guideline sections) → care plans (alert → decision) → billing (denial in trace) → audit report → replay med-rec from Meko.

## Run
```bash
uvicorn chartwell.server:app --port 8006     # or: python -m chartwell.headless
```

To record a run as a static demo page (this is how the live demo was made):

```bash
MEKO_MODE=cloud python -m mekokit.snapshot chartwell ingest summaries medrec careplans billing audit --out demo-site
```

## Setup

```bash
pip install -r requirements.txt
python -m pytest -q                              # no keys needed
uvicorn chartwell.server:app --port 8006         # dashboard at http://localhost:8006
python -m chartwell.headless                        # or headless, printing the metrics
```

Open the dashboard, press the numbered steps left to right, then click any item. The timeline shows every agent step (retrievals, memory writes, access denials, tool calls) with timing and tokens. **Replay from Meko trace** re-runs the decision from the trace stored in Meko, and **Raw Meko trace** shows `conversation_get`.

**Connect real Meko.** `cp .env.example .env` and set `MEKO_API_KEY` (from your Meko account → API keys). The app then uses hosted Meko and creates its datapacks on first use. `ANTHROPIC_API_KEY` is optional: with it, agents that write text use Claude and real token usage is recorded. `DATABASE_URL` (YugabyteDB/Postgres, see `docker-compose.yml`) is optional for the app's own tables; SQLite otherwise. On a Free-tier account that can't create more datapacks, map them onto an existing one: `MEKO_DATAPACK_MAP="*=meko_default_datapack"`.

## FHIR validation and PHI protection

**Every Synthea bundle is validated against FHIR R4** with [fhir.resources](https://github.com/nazrulworld/fhir.resources) (its R4B models, which accept R4 content) as `python -m chartwell.fhir` imports it: 32 bundles, 53,902 resources, 0 invalid ([synthea_validation.json](chartwell/synthea_validation.json)). A bundle that fails is still imported, and its error is recorded.

**Patient data that leaves the care team is checked with [Microsoft Presidio](https://microsoft.github.io/presidio/)** ([chartwell/phi.py](chartwell/phi.py)):

- *Audit excerpts are redacted.* The audit report goes to compliance reviewers, and it now includes excerpts showing why med-rec flagged a patient. Names, phone numbers, emails and record numbers (a custom `MRN` recognizer) are replaced with `<PERSON>`, `<PHONE_NUMBER>`, and so on. Pseudonymous patient ids (`PT-S03`) stay, so a reviewer can still follow the case in the traces. This run: 3 redactions in 3 excerpts.
- *The billing datapack is scanned.* The auditor runs Presidio over every memory the billing agent can read and reports names, contact details or record numbers: **0 findings in 382 memories**. That confirms the clinical → billing separation from the data side, not just the access side. Service dates are allowed (billing needs them).

Tuning that mattered: spaCy's small English model tagged the drug "Lisinopril" as a person and two SNOMED codes as a person and a place. Drug names are on an allow-list, and name/place matches containing digits are rejected, so the scan reports only real PHI (tested). Without Presidio installed the app still runs, and the report says the scan was skipped.

## How it's built

```
chartwell/        the agents, data, app, dashboard server, headless runner, tests
mekokit/       the Meko layer: MCP client, typed Meko client, local stand-in with Meko's tool surface (tests and keyless
               runs), per-agent datapack scopes and roles, decision traces (one Meko conversation per decision),
               knowledge seeding, plain-English explanations, Postgres in the datapack (AMP), token accounting, dashboard
tests/         tests for mekokit
scripts/       screenshots.py: runs the dashboard and captures docs/screenshots/chartwell.png
```

Offline runs use `mekokit`'s local stand-in, which implements Meko's tool names and the response shapes verified on hosted Meko. Live runs use the same code against `https://mcp.mekodata.ai/mcp` (logs in [docs/live](docs/live)).

## Models

With `ANTHROPIC_API_KEY` set, agents call Claude (`claude-sonnet-5-5` by default; set `LLM_MODEL` to change it). Here the model writes each pre-visit overview, citing the numbered record facts sentence by sentence, and each care-plan note. What stays deterministic, so results are auditable and replayable: medication reconciliation (interaction, kidney, allergy and monitoring rules), access control and the audit; the app counts overview sentences without a valid citation.

Without a key, each model call is replaced by deterministic text built from the same retrieved context, and tokens are estimated from the exact prompt. Every run with a key ends with a line like `llm: claude-sonnet-5-5 · 96 model calls · 0 fallbacks`. Any call that failed is counted as a fallback and its error is shown, never hidden. Extended thinking is off for these short, structured turns (`LLM_THINKING=1` turns it on).

## What running on hosted Meko taught us

All of these are handled in `mekokit` and pinned by tests against the local stand-in:

1. **Stored turns become memories.** Meko auto-extracts memories from conversation turns, and memory search spans every agent in a datapack. Traces therefore live in a separate `chartwell-traces` datapack, and evidence only counts if it carries our metadata `kind`, or comes from one of our agents and *starts with* our header (extracted text can quote headers).
2. **`context_search`'s knowledge bucket came back empty for promoted knowledge**, while `knowledgebase_search` found it; the client falls back automatically and labels it. Hosted KB search also trims results relative to the best match, so agents query per concern.
3. **Document upload never indexed** (S3 upload accepted, document stayed `awaiting_upload`), while `memory_promote` makes content searchable immediately, so knowledge is seeded via promote.
4. **Response shapes differ by tool**: `memory_add` takes metadata as a JSON string; `memory_get_all` returns `memories` / `promoted_memories` with `data` and no metadata; tool results can be JSON text inside `structuredContent`; `conversation_get` returns JSON already parsed.
5. **Eventual consistency**: new conversations can 404 for seconds; new memories take seconds to become searchable. Writes retry with backoff; agents keep a write-through view of their own recent writes.
6. **`memory_delete_all` removes ~1 row per call**, so reset deletes by id in parallel.
7. **`conversation_add_message` is accepted asynchronously**: a trace read right after writing can miss the last messages (an audit read 7 s after billing found 0 of 5 denials; re-read later, 5 of 5). `from_meko` now waits until Meko holds every step that was written.
8. **Each API key is rate-limited.** Eight apps running at once got `PAT_RATE_LIMITED` ("retry after 60s"). The client now waits the time Meko asks for and retries.
9. **`context_search` only searches the current conversation.** Its conversation bucket came back empty for earlier sessions that were stored in the same datapack. Recalling past conversations now lists the datapack's conversations and reads them (`recall_conversations`). Meko does extract memories from those turns automatically, and memory search finds them.
10. **Long write runs meet gateway errors.** Writing about 3,600 customer-memory updates hit a `502 Bad Gateway` once and a dropped connection once. The client now retries those for calls that are safe to repeat (searches, reads, updates), but not for adds, where a retry could create a duplicate.

## Meko plan limits

The live runs of Nov 28, 2026 used the **Standard** tier (50 datapacks, 10,000 conversations, 30,000 memory adds; mekodata.ai/pricing). The notes below are from the Free tier, where development started.


Free accounts can create 10 datapacks **over the account's lifetime** (deleting datapacks does not free slots: measured) and get 1,000 lifetime calls each for `conversation_add_message`, `context_search`, `memory_search` and `knowledgebase_search` (Meko docs). Traces are therefore written as **one Meko message per decision** containing every step (set `MEKO_TRACE_MODE=step` for one message per step). One full live pass of all eight apps needs about 18 datapacks and ~460 trace messages, ~345 `context_search`, ~250 `memory_search` calls. Before recording all eight live, upgrade to Standard or ask Yugabyte (Discord) for hackathon credits; or use `MEKO_DATAPACK_MAP="*=<existing datapack>"` to run apps inside one existing datapack (at the cost of server-side separation and some retrieval quality).

## Notes

- All data is synthetic. Any ground-truth labels are used only for scoring; agents never see them.
- Without an LLM key, agents are deterministic: they build the real prompts, retrieve from Meko and follow its context, but generation is rule- or template-based, and tokens are estimated from the exact prompts. The effect of shared context is measured the same way with or without a model.
- Access separation is enforced twice: by the app's scopes, and by Meko roles once each agent has its own Meko user and key ([docs/ACCESS.md](docs/ACCESS.md)). Meko-side enforcement is verified on the local stand-in's role model; on hosted Meko it needs one invited user per agent.
- A demonstration only: not clinical advice.
