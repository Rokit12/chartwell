"""Held-out relevance probes: each asked as the agents ask today (keywords) and as a plain question.
They are never used to choose fixes in the self-learning loop (mekokit/learning.py)."""
from mekokit.learning import Probe

DP = "chartwell-pharmacy"
# datapacks whose real agent searches the self-learning loop works through
LEARN_DPS = ['chartwell-pharmacy']
PROBES = [
    Probe('Can a patient on warfarin take ibuprofen?', 'warfarin NSAID interaction', DP, 'Warfarin|NSAID'),
    Probe('Is it safe to give clarithromycin to someone on simvastatin?', 'simvastatin clarithromycin interaction', DP, 'simvastatin|clarithromycin'),
    Probe('Can lisinopril and losartan be combined?', 'ACE inhibitor ARB lisinopril losartan', DP, 'lisinopril|ARB'),
    Probe('What antibiotic can a penicillin-allergic patient take for sinusitis?', 'penicillin allergy alternative', DP, 'penicillin|doxycycline'),
    Probe('When should metformin be stopped for kidney function?', 'metformin eGFR kidney', DP, 'eGFR|metformin'),
    Probe('How often does a stable warfarin patient need an INR check?', 'warfarin INR monitoring', DP, 'INR'),
    Probe('What potassium level needs action on an ACE inhibitor?', 'potassium ACE inhibitor monitoring', DP, 'potassium|5\\.5'),
    Probe('What should we prefer for pain in a patient on warfarin?', 'warfarin pain paracetamol', DP, 'paracetamol'),
]
