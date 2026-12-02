"""Synthea FHIR R4 → Chartwell records, plus planted medication problems.

    java -jar synthea.jar -p 25 -s 4242 -cs 4242 -a 55-85 Massachusetts   # writes output/fhir/*.json
    python -m chartwell.fhir output/fhir                              # writes synthea_patients.json

synthea_patients.json is a straight extraction from the Synthea bundles (active
conditions, active medications, allergies, latest dosing labs, recent
encounters). The planted problems are added at load time by `load()` and are
listed in INJECT, so it is always clear what is Synthea and what was planted.
Synthetic data only; not for clinical use.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).parent
OUT = HERE / "synthea_patients.json"
LABS = {"6301-6": "INR", "33914-3": "eGFR", "6298-4": "potassium", "2823-3": "potassium", "4548-4": "HbA1c"}
CLASSES = [  # (pattern in RxNorm display, drug, class)
    (r"warfarin", "warfarin", "anticoagulant"), (r"ibuprofen", "ibuprofen", "nsaid"), (r"naproxen", "naproxen", "nsaid"),
    (r"lisinopril", "lisinopril", "ace_inhibitor"), (r"enalapril", "enalapril", "ace_inhibitor"),
    (r"losartan", "losartan", "arb"), (r"simvastatin", "simvastatin", "statin"), (r"atorvastatin", "atorvastatin", "statin"),
    (r"pravastatin", "pravastatin", "statin"), (r"clarithromycin", "clarithromycin", "macrolide"),
    (r"azithromycin", "azithromycin", "macrolide"), (r"amoxicillin", "amoxicillin", "penicillin"),
    (r"penicillin", "penicillin", "penicillin"), (r"metformin", "metformin", "biguanide"),
    (r"clopidogrel", "clopidogrel", "antiplatelet"), (r"prasugrel", "prasugrel", "antiplatelet"), (r"aspirin", "aspirin", "antiplatelet"),
]


def classify(text: str) -> tuple[str, str]:
    t = text.lower()
    for pat, drug, cls in CLASSES:
        if re.search(pat, t):
            return drug, cls
    word = re.sub(r"^\d+ (HR|ACTUAT) ", "", text).split()[0].lower()
    return word, "other"


def _d(s: str | None) -> str:
    return (s or "")[:10]


def extract(bundle: dict) -> dict:
    res = [e["resource"] for e in bundle.get("entry", [])]
    pat = next(r for r in res if r["resourceType"] == "Patient")
    nm = pat["name"][0]
    name = re.sub(r"\d+", "", " ".join(nm.get("given", [])[:1] + [nm.get("family", "")])).strip()
    enc = sorted((r for r in res if r["resourceType"] == "Encounter"), key=lambda r: r["period"]["start"])
    last = _d(enc[-1]["period"]["start"]) if enc else ""
    age = int(last[:4]) - int(pat["birthDate"][:4]) if last else 0
    conds = []
    for r in res:
        if r["resourceType"] == "Condition" and r.get("clinicalStatus", {}).get("coding", [{}])[0].get("code") == "active":
            t = r["code"].get("text") or r["code"]["coding"][0]["display"]
            if "(disorder)" in t and t not in conds:
                conds.append(t.replace(" (disorder)", ""))
    meds, seen = [], set()
    for r in sorted((r for r in res if r["resourceType"] == "MedicationRequest"), key=lambda r: r.get("authoredOn", ""), reverse=True):
        if r.get("status") == "active":
            t = r.get("medicationCodeableConcept", {}).get("text") or "unknown"
            drug, cls = classify(t)
            if drug in seen:
                continue
            seen.add(drug)
            dose = t.split(" ", 1)[1] if t.lower().startswith(drug) else t
            meds.append((drug, dose, cls, _d(r.get("authoredOn")), (r.get("requester") or {}).get("display", "Synthea provider")))
    allergies = [((r["code"].get("text") or "").lower(), ", ".join(m.get("text", "") for x in r.get("reaction", []) for m in x.get("manifestation", [])) or "recorded")
                 for r in res if r["resourceType"] == "AllergyIntolerance"]
    labs = {}
    for r in res:
        if r["resourceType"] == "Observation":
            code = r["code"]["coding"][0]["code"]
            if code in LABS and "valueQuantity" in r:
                d = _d(r.get("effectiveDateTime"))
                if LABS[code] not in labs or d > labs[LABS[code]][2]:
                    labs[LABS[code]] = (LABS[code], f"{r['valueQuantity']['value']:.1f}".rstrip("0").rstrip("."), d)
    notes, billing = [], []
    for r in enc[-4:]:
        d = _d(r["period"]["start"])
        typ = r["type"][0].get("text", "encounter")
        reason = (r.get("reasonCode") or [{}])[0]
        rtext = reason.get("text") or (reason.get("coding") or [{}])[0].get("display", "")
        notes.append((d, f"{typ}" + (f" for {rtext}" if rtext else "") + "."))
        dx = (reason.get("coding") or [{}])[0].get("code")
        billing.append((d, f"SNOMED:{r['type'][0]['coding'][0]['code']}", f"SNOMED:{dx}" if dx else "none", typ))
    return {"synthea_id": pat["id"], "deceased": bool(pat.get("deceasedDateTime")), "name": name, "age": age, "conditions": conds[:8], "meds": meds, "allergies": allergies,
            "labs": list(labs.values()), "notes": notes[::-1], "billing": billing[::-1], "last_seen": last}


VALIDATION = HERE / "synthea_validation.json"


def validate(bundle: dict) -> tuple[int, list[str]]:
    """Validate a bundle against FHIR R4 with fhir.resources (R4B models, which accept R4 content).
    Returns (resources, errors); never raises, so one bad file doesn't stop the import."""
    try:
        from fhir.resources.R4B.bundle import Bundle
    except ImportError:
        return len(bundle.get("entry", [])), ["fhir.resources not installed: not validated"]
    try:
        Bundle.model_validate(bundle)
        return len(bundle.get("entry", [])), []
    except Exception as e:  # pydantic ValidationError: keep the first lines
        return len(bundle.get("entry", [])), [str(e).splitlines()[0][:200]]


def import_dir(src: str) -> list[dict]:
    files = sorted(p for p in Path(src).glob("*.json") if not p.name.startswith(("hospitalInformation", "practitionerInformation")))
    pts, report = [], {"bundles": 0, "resources": 0, "invalid_bundles": 0, "errors": []}
    for p in files:
        b = json.loads(p.read_text())
        n, errs = validate(b)
        report["bundles"] += 1
        report["resources"] += n
        if errs:
            report["invalid_bundles"] += 1
            report["errors"].append({"file": p.name, "error": errs[0]})
        x = extract(b)
        if not x["deceased"]:
            pts.append(x)
    OUT.write_text(json.dumps(pts, indent=1))
    report["validator"] = "fhir.resources R4B"
    VALIDATION.write_text(json.dumps(report, indent=1))
    return pts


def _ago(today: str, days: int) -> str:
    return (date.fromisoformat(today) - timedelta(days=days)).isoformat()


# Planted problems: added to the 4 oldest Synthea patients at load time (ground truth for scoring).
INJECT = [
    {"code": ["interaction:warfarin+nsaid", "monitoring:inr"],
     "meds": [("warfarin", "5 mg daily", "anticoagulant", 730, "Dr Lee (cardiology)"), ("ibuprofen", "400 mg three times daily", "nsaid", 12, "urgent care")],
     "labs": [("INR", "2.6", 140)], "note": (12, "Urgent care: knee pain; started ibuprofen 400 mg TDS. Medication list not checked.")},
    {"code": ["kidney:metformin", "duplicate:ace+arb"],
     "meds": [("metformin", "1000 mg twice daily", "biguanide", 1500, "primary care"), ("lisinopril", "20 mg daily", "ace_inhibitor", 900, "primary care"),
              ("losartan", "50 mg daily", "arb", 20, "cardiology")], "labs": [("eGFR", "27", 10), ("potassium", "5.6", 10)],
     "note": (20, "Cardiology: BP above target, added losartan 50 mg.")},
    {"code": ["allergy:penicillin"], "meds": [("amoxicillin", "500 mg three times daily", "penicillin", 4, "walk-in clinic")],
     "allergies": [("penicillin", "anaphylaxis (2019)")], "note": (4, "Walk-in: sinusitis; amoxicillin prescribed. Allergy history not reviewed.")},
    {"code": ["interaction:statin+macrolide"], "meds": [("simvastatin", "40 mg nightly", "statin", 2000, "primary care"),
                                                        ("clarithromycin", "500 mg twice daily", "macrolide", 2, "emergency department")],
     "note": (2, "ED: pneumonia; started clarithromycin 7 days.")},
]


def load(path: Path = OUT) -> tuple[dict, dict, str, dict]:
    """(patients, truth, today, provenance) with the planted problems applied."""
    raw = json.loads(path.read_text())
    today = max(p["last_seen"] for p in raw)
    raw.sort(key=lambda p: (-p["age"], p["synthea_id"]))
    patients, truth, prov = {}, {}, {}
    for i, p in enumerate(raw):
        pid = f"PT-S{i + 1:02d}"
        q = {k: (list(v) if isinstance(v, list) else v) for k, v in p.items()}
        q["meds"], q["labs"], q["allergies"], q["notes"] = [tuple(m) for m in q["meds"]], [tuple(x) for x in q["labs"]], \
            [tuple(a) for a in q["allergies"]], [tuple(n) for n in q["notes"]]
        q["billing"] = [tuple(b) for b in q["billing"]]
        truth[pid] = set()
        prov[pid] = {"synthea_id": p["synthea_id"], "planted": []}
        if i < len(INJECT):
            inj = INJECT[i]
            have = {m[0] for m in q["meds"]}
            for drug, dose, cls, days, by in inj["meds"]:
                if drug not in have:
                    q["meds"].append((drug, dose, cls, _ago(today, days), by))
                    prov[pid]["planted"].append(f"medication {drug}")
            for lab, val, days in inj.get("labs", []):
                q["labs"] = [x for x in q["labs"] if x[0] != lab] + [(lab, val, _ago(today, days))]
                prov[pid]["planted"].append(f"lab {lab} {val}")
            for a in inj.get("allergies", []):
                q["allergies"].append(a)
                prov[pid]["planted"].append(f"allergy {a[0]}")
            q["notes"].insert(0, (_ago(today, inj["note"][0]), inj["note"][1]))
            truth[pid] = set(inj["code"])
        patients[pid] = q
    return patients, truth, today, prov


if __name__ == "__main__":
    pts = import_dir(sys.argv[1] if len(sys.argv) > 1 else "output/fhir")
    print(f"wrote {OUT} ({len(pts)} living patients, {sum(len(p['meds']) for p in pts)} active medications)")
