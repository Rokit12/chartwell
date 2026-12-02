import json

import pytest

from mekokit import Settings

from .app import BILL, CLIN, PHARM, build


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    s = Settings()
    s.meko_mode, s.meko_api_key, s.anthropic_api_key, s.data_dir = "local", "", "", str(tmp_path_factory.mktemp("cw"))
    a = build(s, dataset="fixtures")
    for step in ("ingest", "summaries", "medrec", "careplans", "billing", "audit"):
        a.run(step)
    return a


def val(app, label):
    return next(m["values"]["Result"] for m in app.metrics() if m.get("label") == label)


def test_all_planted_problems_found_no_false_alerts(app):
    assert val(app, "Planted medication problems found") == "6/6"
    assert val(app, "False alerts") == 0


@pytest.fixture(scope="module")
def syn(tmp_path_factory):
    s = Settings()
    s.meko_mode, s.meko_api_key, s.anthropic_api_key, s.data_dir = "local", "", "", str(tmp_path_factory.mktemp("sy"))
    a = build(s, dataset="synthea")
    for step in ("ingest", "summaries", "medrec", "careplans", "billing", "audit"):
        a.run(step)
    return a


def test_synthea_patients_imported_and_planted_problems_found(syn):
    assert val(syn, "Patients (Synthea FHIR R4)") == 25
    assert val(syn, "Planted medication problems found") == "6/6"
    assert syn.provenance["PT-S01"]["synthea_id"] and syn.provenance["PT-S01"]["planted"]
    r = syn.replay("medrec:PT-S02")
    assert r["source"] == "meko" and r["reproduced"]


def test_access_separation(app):
    assert app.scopes["billing"].read == {BILL}
    assert all(d["datapack"] == CLIN for d in app.scopes["billing"].denials)
    assert CLIN not in app.scopes["medrec"].read  # pharmacy sees dosing labs, not notes
    billing = json.loads(app.db.execute("SELECT data FROM outputs WHERE id='billing:PT-1001'").fetchone()["data"])
    assert billing["denied"] and billing["claims"]


def test_alerts_shared_with_careplan_agent(app):
    d = json.loads(app.db.execute("SELECT data FROM outputs WHERE id='careplan:PT-1003'").fetchone()["data"])
    assert any("doxycycline" in x["decision"] for x in d["decisions"])


def test_every_summary_line_is_sourced_and_audit_built(app):
    for r in app.db.execute("SELECT data FROM outputs WHERE kind='summary'"):
        assert all(l["source"] for l in json.loads(r["data"])["lines"])
    report = json.loads(app.db.execute("SELECT data FROM outputs WHERE id='audit'").fetchone()["data"])["report"]
    assert "Access denials" in report and "chartwell:billing is not allowed to read datapack 'chartwell-clinical'" in report


def test_replay_medrec_from_meko(app):
    r = app.replay("medrec:PT-1002")
    assert r["source"] == "meko" and r["reproduced"] and "kidney:metformin" in r["original"]


def test_presidio_redacts_phi_but_not_ids_codes_or_drugs():
    from . import phi
    if not phi.available():
        pytest.skip("presidio / spaCy model not installed")
    red, n = phi.redact("Ms. Kris Harber (PT-S03, MRN 8823144), call 617-555-0134. Lisinopril and losartan; SNOMED:444814009.")
    assert "Kris Harber" not in red and "617-555-0134" not in red and "8823144" not in red and n == 3
    assert "PT-S03" in red and "Lisinopril" in red and "SNOMED:444814009" in red
    assert phi.find("ENCOUNTER [PT-S24] 2024-11-18 SNOMED 305342007 dx SNOMED 399261000: Admission to ward") == []


def test_synthea_bundles_validated():
    import json
    from .fhir import VALIDATION
    v = json.loads(VALIDATION.read_text())
    assert v["bundles"] == 32 and v["invalid_bundles"] == 0 and v["resources"] > 50000
