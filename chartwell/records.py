"""Five synthetic patients. No real patient data; not for clinical use.

Planted problems (ground truth, used only for scoring):
  P1 warfarin + ibuprofen (interaction); no INR for 14 weeks (missing monitoring)
  P2 metformin with eGFR 27 (kidney); lisinopril + losartan (duplicate RAAS)
  P3 penicillin anaphylaxis + amoxicillin (allergy)
  P4 simvastatin + clarithromycin (interaction)
  P5 none (control)
"""
from __future__ import annotations

PATIENTS = {
    "PT-1001": dict(name="Maria Ortega", age=71, conditions=["atrial fibrillation", "osteoarthritis", "CKD stage 3a"],
               meds=[("warfarin", "5 mg daily", "anticoagulant", "2024-03", "Dr Lee (cardiology)"),
                     ("ibuprofen", "400 mg three times daily", "nsaid", "2027-03-02", "urgent care")],
               allergies=[], labs=[("INR", "2.6", "2026-11-20"), ("eGFR", "48", "2027-01-15")],
               notes=[("2027-03-02", "Urgent care: knee pain flare. Started ibuprofen 400 mg TDS for 2 weeks. Patient mentions 'heart rhythm medicine' but list not checked."),
                      ("2027-01-15", "Annual review: AF rate-controlled, on warfarin. Knee OA worsening. CKD 3a stable.")],
               billing=[("2027-03-02", "99213", "M17.11", "urgent care visit"), ("2027-01-15", "99397", "I48.91", "annual review")]),
    "PT-1002": dict(name="James Whitfield", age=58, conditions=["type 2 diabetes", "hypertension", "CKD stage 4"],
               meds=[("metformin", "1000 mg twice daily", "biguanide", "2021-06", "Dr Patel (primary care)"),
                     ("lisinopril", "20 mg daily", "ace_inhibitor", "2022-02", "Dr Patel (primary care)"),
                     ("losartan", "50 mg daily", "arb", "2027-02-20", "Dr Kim (cardiology)")],
               allergies=[], labs=[("eGFR", "27", "2027-02-28"), ("potassium", "5.6", "2027-02-28"), ("HbA1c", "7.4", "2027-02-28")],
               notes=[("2027-02-20", "Cardiology: BP above target, added losartan 50 mg."),
                      ("2027-02-28", "Labs: eGFR fell from 41 to 27; potassium 5.6.")],
               billing=[("2027-02-20", "99214", "I10", "cardiology consult"), ("2027-02-28", "80048", "E11.9", "metabolic panel")]),
    "PT-1003": dict(name="Aisha Rahman", age=34, conditions=["acute sinusitis"],
               meds=[("amoxicillin", "500 mg three times daily", "penicillin", "2027-03-10", "walk-in clinic")],
               allergies=[("penicillin", "anaphylaxis (2019)")], labs=[],
               notes=[("2027-03-10", "Walk-in: sinusitis 10 days, prescribed amoxicillin. Allergy history not reviewed (patient anxious, rushed visit).")],
               billing=[("2027-03-10", "99212", "J01.90", "walk-in visit")]),
    "PT-1004": dict(name="Tom Becker", age=66, conditions=["hyperlipidaemia", "community-acquired pneumonia"],
               meds=[("simvastatin", "40 mg nightly", "statin", "2019-09", "Dr Patel (primary care)"),
                     ("clarithromycin", "500 mg twice daily", "macrolide", "2027-03-12", "emergency department")],
               allergies=[], labs=[("CRP", "84", "2027-03-12")],
               notes=[("2027-03-12", "ED: right lower lobe pneumonia. Started clarithromycin 7 days. Discharged home.")],
               billing=[("2027-03-12", "99284", "J18.9", "emergency visit")]),
    "PT-1005": dict(name="Lena Novak", age=45, conditions=["asthma"],
               meds=[("budesonide-formoterol", "200/6 two puffs twice daily", "ics_laba", "2023-04", "Dr Patel (primary care)")],
               allergies=[("latex", "contact dermatitis")], labs=[("peak flow", "430 L/min", "2027-02-01")],
               notes=[("2027-02-01", "Asthma review: well controlled, no exacerbations.")],
               billing=[("2027-02-01", "99213", "J45.909", "asthma review")]),
}

TRUTH = {"PT-1001": {"interaction:warfarin+nsaid", "monitoring:inr"}, "PT-1002": {"kidney:metformin", "duplicate:ace+arb"},
         "PT-1003": {"allergy:penicillin"}, "PT-1004": {"interaction:statin+macrolide"}, "PT-1005": set()}
TODAY = "2027-03-14"
