"""PHI detection and redaction with Microsoft Presidio (synthetic data only).

Used where patient context leaves the care team: excerpts in the audit report are
redacted before it is shared, and the billing datapack is scanned to confirm it holds
no names or contact details. Patient ids (PT-…) are pseudonymous and kept, so an
auditor can still follow a case.

Needs presidio-analyzer, presidio-anonymizer and a spaCy English model
(pip install https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl).
Without them, available() is False and callers say the scan was skipped.
"""
from __future__ import annotations

from functools import lru_cache

# what may never appear outside the care team; DATE_TIME is excluded because billing needs service dates
SENSITIVE = ["PERSON", "PHONE_NUMBER", "EMAIL_ADDRESS", "US_SSN", "LOCATION", "MRN"]
# spaCy-based names and places need more confidence; pattern recognizers (phone, email, SSN) score lower by design
MIN_SCORE = {"PERSON": 0.6, "LOCATION": 0.6}


def _keep(r, text: str) -> bool:
    span = text[r.start:r.end]
    if r.entity_type in ("PERSON", "LOCATION") and any(c.isdigit() for c in span):
        return False  # spaCy sometimes tags codes ("SNOMED:444814009") as names or places; real ones have no digits
    return r.score >= MIN_SCORE.get(r.entity_type, 0.35) and not span.startswith("PT-")


def _drug_names() -> list[str]:
    """Medication names spaCy might mistake for people or places (never PHI)."""
    from .fhir import CLASSES
    names = {d for _, d, _ in CLASSES}
    try:
        from .records import PATIENTS
        names |= {m[0] for p in PATIENTS.values() for m in p["meds"]}
    except Exception:
        pass
    return sorted(n for n in names for n in (n, n.capitalize(), n.upper()))


@lru_cache(maxsize=1)
def _engines():
    import logging
    logging.getLogger("tldextract").setLevel(logging.CRITICAL)  # email check falls back to its built-in suffix list offline
    try:
        from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
        from presidio_analyzer.nlp_engine import NlpEngineProvider
        from presidio_anonymizer import AnonymizerEngine
        nlp = NlpEngineProvider(nlp_configuration={"nlp_engine_name": "spacy",
                                                   "models": [{"lang_code": "en", "model_name": "en_core_web_sm"}]}).create_engine()
        analyzer = AnalyzerEngine(nlp_engine=nlp, supported_languages=["en"])
        analyzer.registry.add_recognizer(PatternRecognizer(
            supported_entity="MRN", patterns=[Pattern("mrn", r"\bMRN[:#\s]*\d{5,10}\b", 0.9)]))
        return analyzer, AnonymizerEngine()
    except Exception:  # not installed, or the spaCy model is missing
        return None


def available() -> bool:
    return _engines() is not None


def find(text: str, entities: list[str] = SENSITIVE) -> list[dict]:
    eng = _engines()
    if not eng or not text:
        return []
    res = eng[0].analyze(text=text, language="en", entities=entities, allow_list=_drug_names())
    # spaCy sometimes tags pseudonymous ids or drug names as people/places: keep confident hits only,
    # and never treat a PT-… patient id as PHI
    return [{"type": r.entity_type, "text": text[r.start:r.end], "score": round(r.score, 2)} for r in res if _keep(r, text)]


def redact(text: str, entities: list[str] = SENSITIVE) -> tuple[str, int]:
    """(text with PHI replaced by <TYPE>, number of redactions)."""
    eng = _engines()
    if not eng or not text:
        return text, 0
    res = [r for r in eng[0].analyze(text=text, language="en", entities=entities, allow_list=_drug_names()) if _keep(r, text)]
    if not res:
        return text, 0
    return eng[1].anonymize(text=text, analyzer_results=res).text, len(res)
