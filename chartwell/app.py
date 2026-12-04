"""Chartwell — Theme 6, "Patient Context, Governed". Synthetic data only; not for clinical use."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import date
from pathlib import Path

from mekokit import AccessDenied, App, Ctx, Scope, kb, trusted
from mekokit.access import provision

from . import fhir, phi
from .records import PATIENTS as FIXTURES, TODAY as FIX_TODAY, TRUTH as FIX_TRUTH

HERE = Path(__file__).parent
CLIN, PHARM, BILL = "chartwell-clinical", "chartwell-pharmacy", "chartwell-billing"
KV_RE = re.compile(r"\{([^}]*)\}")
HEADERS = {"medication": "MEDICATION [", "allergy": "ALLERGY [", "dosing_lab": "DOSING LAB [", "condition": "CONDITION [",
           "med_alert": "MED ALERT [", "care_decision": "CARE DECISION [", "encounter": "ENCOUNTER ["}
AGENTS = {"clerk", "summariser", "medrec", "careplan", "billing"}
DOSING_LABS = {"INR", "eGFR", "potassium"}


def kv(text: str) -> dict:
    m = KV_RE.search(text)
    return dict(p.split("=", 1) for p in m.group(1).split() if "=" in p) if m else {}


ABBREV = re.compile(r"(?:\b(?:Mr|Ms|Mrs|Dr|vs|No|approx|e\.g|i\.e|St)|\b[A-Z])\.$")


def sentences(text: str) -> list[str]:
    """Split prose into sentences without breaking after titles or abbreviations (Mr., Ms., vs., e.g.)."""
    out = []
    for piece in re.split(r"(?<=[.!?\]])\s+(?=[A-Z(])", (text or "").strip()):
        if out and ABBREV.search(out[-1]):
            out[-1] += " " + piece
        elif piece.strip():
            out.append(piece.strip())
    return out


def weeks_since(d: str, today: str = FIX_TODAY) -> float:
    y, m, dd = map(int, (d + "-01")[:10].split("-"))
    ty, tm, td = map(int, today.split("-"))
    return (date(ty, tm, td) - date(y, m, dd)).days / 7


class Chartwell(App):
    slug = "chartwell"
    name = "Chartwell"
    theme = "Theme 6 · Medical record management"
    tagline = "the right context, for the right clinician, with a full audit trail"
    feed_title = "Patients & actions"
    steps = [
        {"id": "ingest", "label": "Organise the records", "sub": "clinical / pharmacy / billing datapacks"},
        {"id": "summaries", "label": "Pre-visit summaries", "sub": "summariser, with sources"},
        {"id": "medrec", "label": "Medication reconciliation", "sub": "conflicts + missing info"},
        {"id": "careplans", "label": "Care plans", "sub": "uses shared alerts"},
        {"id": "billing", "label": "Billing run", "sub": "billing datapack only"},
        {"id": "audit", "label": "Audit report", "sub": "from traces"},
    ]
    metric_columns = ["Result"]

    def __init__(self, ctx: Ctx, dataset: str | None = None):
        super().__init__(ctx)
        # "synthea": 25 Synthea FHIR R4 patients with 6 planted problems (default); "fixtures": 5 hand-written cases
        self.dataset = dataset or os.getenv("CHARTWELL_DATASET", "synthea")
        if self.dataset == "synthea":
            self.patients, self.truth, self.today, self.provenance = fhir.load()
        else:
            self.patients = {k: {**v, "billing": [(d, f"CPT:{c}", f"ICD-10:{i}", w) for d, c, i, w in v["billing"]]}
                             for k, v in FIXTURES.items()}
            self.truth, self.today, self.provenance = FIX_TRUTH, FIX_TODAY, {}
        self.scopes = {
            "clerk": Scope(self.meko, "chartwell:clerk", read=set(), write={CLIN, PHARM, BILL}),
            "summariser": Scope(self.meko, "chartwell:summariser", read={CLIN, PHARM}),
            "medrec": Scope(self.meko, "chartwell:medrec", read={PHARM}, write={PHARM}),
            "careplan": Scope(self.meko, "chartwell:careplan", read={CLIN, PHARM}, write={CLIN}),
            "billing": Scope(self.meko, "chartwell:billing", read={BILL}),
        }
        self.access_plan = provision(self.meko, self.scopes)  # each agent its own Meko identity and roles
        self.db = sqlite3.connect(str(Path(ctx.s.data_dir) / "chartwell.db"), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE IF NOT EXISTS outputs(id TEXT PRIMARY KEY, kind TEXT, patient TEXT, data TEXT, case_id TEXT)")

    def meta(self) -> dict:
        return {**super().meta(), "feed_title": self.feed_title}

    def reset(self) -> None:
        self.db.execute("DELETE FROM outputs")
        self.db.commit()
        for dp in (CLIN, PHARM, BILL):
            self.meko.delete_memories(dp, {f"chartwell:{a}" for a in AGENTS})
        for sc in self.scopes.values():
            sc.denials.clear()

    def _save(self, oid: str, kind: str, pid: str, data: dict, case_id: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO outputs VALUES(?,?,?,?,?)", (oid, kind, pid, json.dumps(data), case_id))
        self.db.commit()

    def _facts(self, sc: Scope, dp: str, pid: str, case, kinds: set[str]) -> list[dict]:
        """Complete list (not a ranked search) of this patient's facts: safety checks must not miss any."""
        out = []
        for m in sc.memory_get_all(dp, case):
            k = trusted(m, kinds, {f"chartwell:{a}" for a in AGENTS}, {x: HEADERS[x] for x in kinds})
            if k and f"[{pid}]" in m["memory"]:
                out.append({"id": m["id"], "kind": k, "text": m["memory"], **kv(m["memory"])})
        return out

    # -- 1. organise ---------------------------------------------------------------------------
    def do_ingest(self, _: dict) -> dict:
        sc = self.scopes["clerk"]
        case = self.tracer.case("ingest", "organise synthetic records into governed datapacks")
        docs = {}
        n = {CLIN: 0, PHARM: 0, BILL: 0}
        for pid, p in self.patients.items():
            self.progress(f"records for {pid}")
            docs[f"{pid}.md"] = (f"# Clinical record {pid} ({p['name']}, {p['age']})\n\n## Conditions\n" + "\n".join(f"- {c}" for c in p["conditions"])
                                 + "\n\n## Notes\n" + "\n".join(f"- [{pid}] {d}: {t}" for d, t in p["notes"])
                                 + "\n\n## Labs\n" + "\n".join(f"- [{pid}] {l} {v} ({d})" for l, v, d in p["labs"]))
            for c in p["conditions"]:
                sc.remember(f"CONDITION [{pid}] {c} {{patient={pid}}}", CLIN, case, {"kind": "condition", "patient": pid}); n[CLIN] += 1
            for drug, dose, cls, start, by in p["meds"]:
                sc.remember(f"MEDICATION [{pid}] {drug} {dose}, started {start} by {by} {{patient={pid} drug={drug} class={cls} start={start}}}",
                            PHARM, case, {"kind": "medication", "patient": pid}); n[PHARM] += 1
            for sub, reaction in p["allergies"]:
                sc.remember(f"ALLERGY [{pid}] {sub}: {reaction} {{patient={pid} substance={sub}}}", PHARM, case, {"kind": "allergy", "patient": pid}); n[PHARM] += 1
            for lab, val, d in p["labs"]:
                if lab in DOSING_LABS:  # pharmacy sees only labs that affect dosing, not notes
                    sc.remember(f"DOSING LAB [{pid}] {lab} {val} on {d} {{patient={pid} lab={lab} value={val} date={d}}}", PHARM, case,
                                {"kind": "dosing_lab", "patient": pid}); n[PHARM] += 1
            for d, code, dx, what in p["billing"]:
                sc.remember(f"ENCOUNTER [{pid}] {d} {code.replace(':', ' ')} dx {dx.replace(':', ' ')}: {what} {{patient={pid} code={code} dx={dx} date={d}}}", BILL, case,
                            {"kind": "encounter", "patient": pid}); n[BILL] += 1
        seeded = kb.seed(self.meko, CLIN, docs, "chartwell:clerk")
        guide = kb.seed(self.meko, PHARM, {"med_safety_guide.md": (HERE / "kb" / "med_safety_guide.md").read_text()}, "chartwell:clerk")
        case.step("clerk", "organise records", {"patients": list(self.patients)}, {"memories": n, "clinical_docs": seeded, "pharmacy_guide": guide},
                  f"clinical: {n[CLIN]} facts + {len(docs)} record docs; pharmacy: {n[PHARM]} med/allergy/dosing-lab facts; billing: {n[BILL]} encounters",
                  kind="memory_write")
        self._save("ingest", "ingest", "", {"counts": n}, case.id)
        return n

    # -- 2. summaries ------------------------------------------------------------------------------
    def do_summaries(self, _: dict) -> None:
        sc = self.scopes["summariser"]
        for pid, p in self.patients.items():
            case = self.tracer.case(f"summary:{pid}", f"pre-visit summary {pid}")
            chunks = [k for k in sc.knowledge_search(f"Clinical record {pid} notes labs conditions", CLIN, case, limit=6)
                      if pid in k.get("chunk_text", "")]
            meds = self._facts(sc, PHARM, pid, case, {"medication", "allergy"})
            case.step("summariser", "gather record", {"datapacks": [CLIN, PHARM], "patient": pid},
                      {"record_chunks": [kb.source_of(c["chunk_text"]) for c in chunks], "facts": [m["text"] for m in meds]},
                      f"{len(chunks)} record sections from clinical, {len(meds)} medication/allergy facts from pharmacy", kind="retrieval")
            lines = []
            for c in chunks:
                for ln in kb.strip_marker(c["chunk_text"]).splitlines():
                    if ln.startswith("- "):
                        lines.append({"text": ln[2:].replace(f"[{pid}] ", ""), "source": kb.source_of(c["chunk_text"])})
            for m in meds:
                lines.append({"text": m["text"].split("] ", 1)[1].split(" {")[0], "source": f"pharmacy memory {m['id'][:8]}"})
            numbered = "\n".join(f"[{i + 1}] {l['text']}" for i, l in enumerate(lines))
            ov = self.llm.complete(
                "You write pre-visit summaries for clinicians. Use only the numbered facts. Write 3 to 5 short sentences "
                "covering active problems, medications and anything that needs attention. End every sentence with the "
                "numbers of the facts it uses, like [2][5]. No advice beyond the facts. Synthetic data.",
                f"Patient {pid}, {p['name']}, age {p['age']}.\nFacts:\n{numbered}",
                lambda: " ".join(f"{l['text'].rstrip('.')}. [{i + 1}]" for i, l in enumerate(lines[:4])), max_tokens=400)
            sents = sentences(ov.text)
            cited = [x for x in sents if (refs := [int(r) for r in re.findall(r"\[(\d+)\]", x)]) and all(1 <= r <= len(lines) for r in refs)]
            summary = "\n".join([f"# Pre-visit summary · {pid} ({p['name']}, {p['age']})", "_Synthetic data; not for clinical use._", "",
                                 "## Overview", ov.text.strip(), "", "## Facts"] +
                                [f"{i + 1}. {l['text']}  _[{l['source']}]_" for i, l in enumerate(lines)])
            case.artifact(f"summary_{pid}.md", summary.encode())
            case.step("summariser", "write summary", {"lines": len(lines), "facts": numbered}, {"summary": summary},
                      f"{len(lines)} facts, every one cited to its source record; overview {len(cited)}/{len(sents)} sentences "
                      f"cite those facts", tokens_in=ov.tokens_in, tokens_out=ov.tokens_out, model=ov.model)
            self._save(f"summary:{pid}", "summary", pid, {"lines": lines, "overview": ov.text, "overview_sentences": len(sents),
                                                          "overview_cited": len(cited)}, case.id)

    # -- 3. medication reconciliation ---------------------------------------------------------------
    def do_medrec(self, _: dict) -> None:
        sc = self.scopes["medrec"]
        for pid in self.patients:
            case = self.tracer.case(f"medrec:{pid}", f"medication reconciliation {pid}")
            facts = self._facts(sc, PHARM, pid, case, {"medication", "allergy", "dosing_lab"})
            meds = [f for f in facts if f["kind"] == "medication"]
            allergies = [f for f in facts if f["kind"] == "allergy"]
            labs = {f["lab"]: f for f in facts if f["kind"] == "dosing_lab"}
            guide = {kb.source_of(k["chunk_text"]): kb.strip_marker(k["chunk_text"])
                     # through context_search so Meko's self-learning sees (and can score) the search
                     for k in sc.context_search("Which medication safety checks apply: interactions, allergies, kidney function "
                                                "and monitoring?", PHARM, case, limit=6)["knowledge"]}
            case.step("medrec", "read medication list", {"datapack": PHARM, "patient": pid, "method": "complete list (memory_get_all), not ranked search"},
                      {"medications": [m["text"] for m in meds], "allergies": [a["text"] for a in allergies], "dosing_labs": [l["text"] for l in labs.values()],
                       "guideline_sections": list(guide)}, f"{len(meds)} medications, {len(allergies)} allergies, {len(labs)} dosing labs", kind="retrieval")
            alerts = self.check(meds, allergies, labs, self.today)
            for a in alerts:
                sec = next((s for s, t in guide.items() if a["guide"].lower() in t.lower()), "med_safety_guide.md")
                a["guideline"] = sec
                mid = sc.remember(f"MED ALERT [{pid}] {a['text']} Recommended: {a['action']} (guideline: {sec}) {{patient={pid} code={a['code']}}}",
                                  PHARM, case, {"kind": "med_alert", "patient": pid, "code": a["code"]})
                a["memory_id"] = mid
                case.step("medrec", f"alert · {a['code']}", {"evidence": a["evidence"]}, a,
                          f"{a['text']} → {a['action']} [{sec}]", kind="memory_write")
            if not alerts:
                case.step("medrec", "no issues", {}, {}, "no interactions, allergy conflicts, kidney or monitoring issues found")
            self._save(f"medrec:{pid}", "medrec", pid, {"alerts": alerts}, case.id)

    @staticmethod
    def check(meds: list[dict], allergies: list[dict], labs: dict, today: str = FIX_TODAY) -> list[dict]:
        cls = {m["class"]: m for m in meds}
        drugs = {m["drug"]: m for m in meds}
        out = []

        def alert(code, text, action, guide, *ev):
            out.append({"code": code, "text": text, "action": action, "guide": guide, "evidence": [e["id"] for e in ev if e]})
        if "anticoagulant" in cls and "nsaid" in cls:
            alert("interaction:warfarin+nsaid", f"{cls['anticoagulant']['drug']} with {cls['nsaid']['drug']}: bleeding risk.",
                  "stop the NSAID, use paracetamol; check INR within 1 week", "Warfarin + NSAIDs", cls["anticoagulant"], cls["nsaid"])
        if "statin" in cls and "macrolide" in cls and cls["macrolide"]["drug"] == "clarithromycin":
            alert("interaction:statin+macrolide", "simvastatin with clarithromycin: rhabdomyolysis risk.",
                  "pause simvastatin during the course or switch to azithromycin", "Simvastatin + clarithromycin", cls["statin"], cls["macrolide"])
        if "ace_inhibitor" in cls and "arb" in cls:
            alert("duplicate:ace+arb", f"{cls['ace_inhibitor']['drug']} with {cls['arb']['drug']}: dual RAAS blockade.",
                  "stop one agent; recheck potassium and creatinine", "ACE inhibitor + ARB", cls["ace_inhibitor"], cls["arb"], labs.get("potassium"))
        for a in allergies:
            if a["substance"] == "penicillin" and "penicillin" in cls:
                alert("allergy:penicillin", f"{cls['penicillin']['drug']} prescribed despite penicillin allergy ({a['text'].split(': ', 1)[-1].split(' {')[0]}).",
                      "stop now; use doxycycline", "Penicillin allergy", a, cls["penicillin"])
        if "metformin" in drugs and "eGFR" in labs and float(labs["eGFR"]["value"]) < 30:
            alert("kidney:metformin", f"metformin with eGFR {labs['eGFR']['value']}: below 30.", "stop metformin; review diabetes plan",
                  "Metformin", drugs["metformin"], labs["eGFR"])
        if "anticoagulant" in cls:
            inr = labs.get("INR")
            if not inr or weeks_since(inr["date"], today) > 12:
                alert("monitoring:inr", f"no INR in {weeks_since(inr['date'], today):.0f} weeks" if inr else "no INR on record",
                      "order an INR this week", "Warfarin needs an INR", cls["anticoagulant"], inr)
        return out

    # -- 4. care plans ---------------------------------------------------------------------------------
    def do_careplans(self, _: dict) -> None:
        sc = self.scopes["careplan"]
        for pid, p in self.patients.items():
            case = self.tracer.case(f"careplan:{pid}", f"care plan {pid}")
            alerts = self._facts(sc, PHARM, pid, case, {"med_alert"})
            conds = self._facts(sc, CLIN, pid, case, {"condition"})
            case.step("careplan", "read shared context", {"datapacks": [CLIN, PHARM]},
                      {"conditions": [c["text"] for c in conds], "alerts_from_medrec": [a["text"] for a in alerts]},
                      f"{len(conds)} conditions; {len(alerts)} medication alert(s) shared by the med-rec agent", kind="retrieval")
            decisions = []
            for a in alerts:
                d = a["text"].split("Recommended: ", 1)[-1].split(" (guideline")[0]
                mid = sc.remember(f"CARE DECISION [{pid}] {d} (from med alert {a['id'][:8]}) {{patient={pid} code={a['code']}}}", CLIN, case,
                                  {"kind": "care_decision", "patient": pid})
                decisions.append({"decision": d, "alert": a["id"], "memory_id": mid})
                case.step("careplan", "care decision", {"alert": a["text"]}, {"decision": d, "memory_id": mid}, d, kind="memory_write")
            if not decisions:
                case.step("careplan", "continue current plan", {}, {}, f"no medication issues; continue plan for {', '.join(p['conditions'])}")
            note = self.llm.complete(
                "You write short care-plan notes for a care team. Use only the conditions and decisions given. Two to four "
                "sentences. Say which decisions came from medication alerts. Synthetic data.",
                f"Patient {pid}, age {p['age']}.\nConditions: {'; '.join(c['text'] for c in conds) or 'none recorded'}\n"
                f"Decisions: {'; '.join(d['decision'] for d in decisions) or 'none: continue current plan'}",
                lambda: ("Medication-driven changes: " + "; ".join(d["decision"] for d in decisions) + ".") if decisions
                else f"No medication issues; continue the current plan for {', '.join(p['conditions'][:3]) or 'routine care'}.",
                max_tokens=250)
            case.step("careplan", "write care-plan note", {"decisions": len(decisions)}, {"note": note.text}, note.text[:200],
                      tokens_in=note.tokens_in, tokens_out=note.tokens_out, model=note.model)
            self._save(f"careplan:{pid}", "careplan", pid, {"decisions": decisions, "note": note.text}, case.id)

    # -- 5. billing ------------------------------------------------------------------------------------
    def do_billing(self, _: dict) -> None:
        sc = self.scopes["billing"]
        for pid in self.patients:
            case = self.tracer.case(f"billing:{pid}", f"billing {pid}")
            enc = self._facts(sc, BILL, pid, case, {"encounter"})
            case.step("billing", "read encounters", {"datapack": BILL}, [e["text"] for e in enc], f"{len(enc)} encounter(s)", kind="retrieval")
            denied = None
            try:  # tries to pull the visit note to justify a code: not allowed
                sc.knowledge_search(f"Clinical record {pid} notes", CLIN, case)
            except AccessDenied as e:
                denied = str(e)
            claims = [{"date": e["date"], "code": e["code"], "dx": e["dx"]} for e in enc]
            case.step("billing", "prepare claims", {"from": "billing datapack only"}, claims,
                      f"{len(claims)} claim line(s) prepared from encounter codes; clinical notes were not available to billing")
            self._save(f"billing:{pid}", "billing", pid, {"claims": claims, "denied": denied}, case.id)

    # -- 6. audit ----------------------------------------------------------------------------------------
    def do_audit(self, _: dict) -> dict:
        rows = self.db.execute("SELECT * FROM outputs WHERE kind NOT IN ('audit') ORDER BY id").fetchall()
        lines = ["# Chartwell audit report", "", f"_Generated from {len(rows)} decision traces (Meko conversations). Synthetic data only._", "",
                 "| case | agent | datapacks read | memory writes | access denials |", "|---|---|---|---|---|"]
        denials = []
        for r in rows:
            steps = self.tracer.from_meko(r["case_id"])
            agents = sorted({s.get("agent", "").split(":")[-1] for s in steps})
            reads = sorted({dp for s in steps if s.get("kind") == "retrieval"
                            for dp in ([s["input"].get("datapack")] if isinstance(s.get("input"), dict) and s["input"].get("datapack") else
                                       (s["input"].get("datapacks", []) if isinstance(s.get("input"), dict) else []))})
            writes = sum(1 for s in steps if s.get("kind") == "memory_write")
            den = [s for s in steps if s.get("kind") == "denied"]
            denials += [(r["id"], s) for s in den]
            lines.append(f"| {r['id']} | {', '.join(agents)} | {', '.join(reads) or '—'} | {writes} | {len(den)} |")
        lines += ["", "## Access denials", ""] + ([f"- `{cid}`: {s['reasoning'].split('] ', 1)[-1]}" for cid, s in denials] or ["none"])
        case = self.tracer.case("audit", "audit report")
        # decision excerpts leave the care team, so PHI is redacted first (Presidio); patient ids stay
        redactions, excerpts = 0, []
        for r in self.db.execute("SELECT * FROM outputs WHERE kind='medrec' ORDER BY id").fetchall():
            d = json.loads(r["data"])
            if not d["alerts"] or len(excerpts) >= 3:
                continue
            p = self.patients[r["patient"]]
            s_row = self.db.execute("SELECT data FROM outputs WHERE id=?", (f"summary:{r['patient']}",)).fetchone()
            ov = json.loads(s_row["data"]).get("overview", "") if s_row else ""
            raw = (f"{r['patient']} {p['name']}, {p['age']}. Overview: {ov.strip()} Alerts: "
                   + "; ".join(f"{a['code']}: {a['text']}" for a in d["alerts"]))
            red, n = phi.redact(raw)
            redactions += n
            excerpts.append(f"- `{r['id']}`: {red}")
        scan = []
        if phi.available():
            for m in self.meko.memory_get_all(BILL):
                scan += [dict(h, memory=m["id"]) for h in phi.find(m["memory"])]
        lines += ["", "## Decision excerpts (PHI redacted with Microsoft Presidio)", ""] + (excerpts or ["none"])
        lines += ["", "## Billing datapack PHI scan", "",
                  (f"{len(scan)} name/contact/record-number finding(s) in `{BILL}`" + (": " + ", ".join(sorted({h['type'] for h in scan})) if scan else
                   " — billing holds only pseudonymous patient ids, codes and service dates") if phi.available()
                   else "skipped: Presidio not installed")]
        case.step("auditor", "redact PHI and scan billing", {"excerpts": len(excerpts), "datapack": BILL},
                  {"redactions": redactions, "billing_phi_findings": len(scan) if phi.available() else None},
                  (f"{redactions} PHI span(s) redacted from {len(excerpts)} excerpt(s); billing datapack scan: {len(scan)} finding(s)"
                   if phi.available() else "Presidio not installed: no redaction or scan"), kind="tool")
        report = "\n".join(lines)
        case.artifact("audit_report.md", report.encode())
        case.step("auditor", "build audit report", {"traces": len(rows)}, {"denials": len(denials)}, f"audited {len(rows)} traces; {len(denials)} denial(s)", kind="tool")
        self._save("audit", "audit", "", {"report": report, "traces": len(rows), "denials": len(denials), "redactions": redactions,
                                         "billing_phi": len(scan) if phi.available() else None}, case.id)
        return {"traces": len(rows), "denials": len(denials)}

    # -- read side ----------------------------------------------------------------------------------------
    def metrics(self) -> list[dict]:
        found = {r["patient"]: {a["code"] for a in json.loads(r["data"])["alerts"]}
                 for r in self.db.execute("SELECT * FROM outputs WHERE kind='medrec'")}
        planted = sum(len(v) for v in self.truth.values())
        tp = sum(len(found.get(p, set()) & t) for p, t in self.truth.items())
        fp = sum(len(found.get(p, set()) - t) for p, t in self.truth.items())
        sums = [json.loads(r["data"]) for r in self.db.execute("SELECT data FROM outputs WHERE kind='summary'")]
        cited = sum(1 for s in sums for l in s["lines"] if l["source"])
        total = sum(len(s["lines"]) for s in sums)
        ov_c = sum(s.get("overview_cited", 0) for s in sums)
        ov_n = sum(s.get("overview_sentences", 0) for s in sums)
        audit = self.db.execute("SELECT data FROM outputs WHERE id='audit'").fetchone()
        v = lambda x: {"Result": x}  # noqa: E731
        syn = self.dataset == "synthea"
        return [m for m in [{"label": "Patients" + (" (Synthea FHIR R4)" if syn else " (hand-written fixtures)"), "values": v(len(self.patients))},
                ({"label": "Synthea bundles valid FHIR R4 (fhir.resources)", "values": v(
                    (lambda x: f"{x['bundles'] - x['invalid_bundles']}/{x['bundles']} ({x['resources']:,} resources)")(json.loads(fhir.VALIDATION.read_text())))}
                 if syn and fhir.VALIDATION.exists() else None),
                {"label": "Planted medication problems found", "values": v(f"{tp}/{planted}" if found else None)},
                ({"label": "Other alerts on unmodified Synthea data (for clinical review)", "values": v(fp if found else None)} if syn else
                 {"label": "False alerts", "values": v(fp if found else None), "better": "lower"}),
                {"label": "Summary statements with a source", "values": v(f"{cited}/{total}" if total else None)},
                {"label": "Overview sentences citing the record", "values": v(f"{ov_c}/{ov_n}" if ov_n else None)},
                {"label": "PHI found in billing datapack (Presidio scan)", "values": v(json.loads(audit["data"]).get("billing_phi") if audit else None),
                 "better": "lower"},
                {"label": "PHI spans redacted from audit excerpts", "values": v(json.loads(audit["data"]).get("redactions") if audit else None)},
                {"label": "Access denials (billing → clinical)", "values": v(sum(len(s.denials) for s in self.scopes.values()))},
                {"label": "Traces audited", "values": v(json.loads(audit["data"])["traces"] if audit else None)},
                {"note": "Synthetic patients only; not for clinical use. Access separation is enforced per agent by datapack scope and every attempt is in the trace."}] if m]

    def items(self) -> list[dict]:
        tone = {"summary": "info", "medrec": "warn", "careplan": "good", "billing": "neutral", "ingest": "neutral", "audit": "neutral"}
        out = []
        for r in self.db.execute("SELECT * FROM outputs ORDER BY patient, kind"):
            d = json.loads(r["data"])
            badge = {"medrec": f"{len(d.get('alerts', []))} alerts", "careplan": f"{len(d.get('decisions', []))} decisions",
                     "billing": "denied: clinical" if d.get("denied") else "claims", "summary": f"{len(d.get('lines', []))} lines"}.get(r["kind"], r["kind"])
            out.append({"id": r["id"], "title": f"{r['kind']} · {r['patient'] or 'all'}", "subtitle": self.patients.get(r["patient"], {}).get("name", ""),
                        "group": r["patient"] or "—", "badge": badge,
                        "tone": "bad" if r["kind"] == "medrec" and d.get("alerts") else tone[r["kind"]]})
        return out

    def item(self, item_id: str) -> dict:
        r = self.db.execute("SELECT * FROM outputs WHERE id=?", (item_id,)).fetchone()
        if not r:
            return {}
        d = json.loads(r["data"])
        secs = []
        if r["kind"] == "summary":
            secs = [{"title": "Summary (each line cited)", "kind": "table", "data": {"columns": ["statement", "source"], "rows": [[l["text"], l["source"]] for l in d["lines"]]}}]
        elif r["kind"] == "medrec":
            secs = [{"title": "Alerts", "kind": "cards", "data": [{"kind": a["code"], "text": f"{a['text']} → {a['action']} [{a['guideline']}]", "tone": "bad"} for a in d["alerts"]]
                     or [{"kind": "clear", "text": "No issues found.", "tone": "good"}]}]
        elif r["kind"] == "careplan":
            secs = [{"title": "Care decisions", "kind": "list", "data": [x["decision"] for x in d["decisions"]] or ["continue current plan"]}]
        elif r["kind"] == "billing":
            secs = [{"title": "Claims", "kind": "table", "data": {"columns": ["date", "procedure code", "diagnosis code"], "rows": [[c["date"], c["code"], c["dx"]] for c in d["claims"]]}},
                    {"title": "Access check", "kind": "text", "data": d["denied"] or "no denial"}]
        elif r["kind"] == "audit":
            secs = [{"title": "Audit report", "kind": "code", "data": d["report"]}]
        return {"title": f"{r['kind']} · {r['patient'] or 'all patients'}", "subtitle": self.patients.get(r["patient"], {}).get("name", ""),
                "case_id": r["case_id"], "sections": secs}

    def replay(self, item_id: str) -> dict:
        r = self.db.execute("SELECT * FROM outputs WHERE id=?", (item_id,)).fetchone()
        if not r or r["kind"] != "medrec":
            return {"error": "replay is for medication reconciliation"}
        steps = self.tracer.from_meko(r["case_id"])
        read = next(s for s in steps if s.get("label") == "read medication list")
        meds = [{**kv(t), "id": "?", "text": t} for t in read["output"]["medications"]]
        alls = [{**kv(t), "id": "?", "text": t} for t in read["output"]["allergies"]]
        labs = {kv(t)["lab"]: {**kv(t), "id": "?"} for t in read["output"]["dosing_labs"]}
        again = sorted(a["code"] for a in self.check(meds, alls, labs, self.today))
        orig = sorted(a["code"] for a in json.loads(r["data"])["alerts"])
        return {"source": "meko", "original": ", ".join(orig) or "none", "replayed": ", ".join(again) or "none", "reproduced": again == orig,
                "note": "re-ran the safety checks on the medication list recorded in the trace"}

    def memory_panels(self) -> list[dict]:
        def cards(dp, kinds, tone):
            return [{"kind": trusted(m, kinds, {f"chartwell:{a}" for a in AGENTS}, {k: HEADERS[k] for k in kinds}), "text": KV_RE.sub("", m["memory"]),
                     "by": m["agent_id"].split(":")[-1], "tone": tone}
                    for m in self.meko.memory_get_all(dp) if trusted(m, kinds, {f"chartwell:{a}" for a in AGENTS}, {k: HEADERS[k] for k in kinds})]
        denials = [d for sc in self.scopes.values() for d in sc.denials]
        return [{"title": "Medication alerts (shared)", "datapack": PHARM, "cards": cards(PHARM, {"med_alert"}, "bad"), "empty": "Run med reconciliation."},
                {"title": "Care decisions", "datapack": CLIN, "cards": cards(CLIN, {"care_decision"}, "good"), "empty": "Run care plans."},
                {"title": "Access denials", "datapack": "audit", "cards": [{"kind": "denied", "text": f"{d['agent']} → {d['datapack']}: {d['what']}", "tone": "bad"} for d in denials],
                 "empty": "none"}]


def build(settings=None, dataset: str | None = None) -> Chartwell:
    return Chartwell(Ctx.build("chartwell", settings), dataset)
