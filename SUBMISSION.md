# Chartwell · ContextCon submission

**Theme:** Theme 6 · Medical record management
**One line:** The right context, for the right clinician, with a full audit trail.
**Repository:** https://github.com/<your-account>/chartwell
**Demo video:** [docs/demo/chartwell.mp4](docs/demo/chartwell.mp4)

## Problem
Clinical, pharmacy and billing work all need patient context, but each role should see only its part, and every access must be auditable.

## Solution
Synthea FHIR bundles are validated and split into clinical, pharmacy and billing datapacks. Agents write cited pre-visit summaries, reconcile medications and share alerts with care planning. Billing sees only its datapack; Presidio scans its output for PHI. The audit report is built from traces, with excerpts redacted.

## How it uses Meko
3 datapacks for role separation, shared alert memories, conversations per patient action, access denials recorded.

## Third-party tools
fhir.resources (FHIR R4B validation), Microsoft Presidio + spaCy (PHI detection), Claude for summaries and care-plan notes; Anthropic Claude (`claude-sonnet-5-5`), FastAPI dashboard, Playwright, Piper TTS + ffmpeg (demo video).

## Results
- Live with Claude: 32/32 bundles valid FHIR (53,902 resources); 6/6 planted problems found
- 0 PHI in billing output; billing → clinical denied 25/25
- 109/114 overview sentences cite the record

Logs for every live run are in `docs/live/`. The dashboard and tests also run fully offline on a local Meko stand-in.

## Run it
```bash
pip install -r requirements.txt && cp .env.example .env   # add MEKO_API_KEY, ANTHROPIC_API_KEY
uvicorn chartwell.server:app --port 8000                      # or: python -m chartwell.headless
```

## Known limits
Synthetic patients only; not for clinical use. Meko-side RBAC needs the Pro tier.
