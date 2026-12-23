"""Exam / class / subject taxonomy and generation/short parameter options.

Drives the UI dropdowns and the prompts. Researched from the official exam
structures (JEE Main, NEET-UG, CUET-UG, UPSC CSE).
"""

# Exam -> classes -> subjects.
# "classes": list of class options (empty list => no class selector, e.g. UPSC).
EXAMS = {
    "JEE": {
        "label": "JEE (Main)",
        "classes": ["Class 11", "Class 12"],
        "subjects": ["Physics", "Chemistry", "Mathematics"],
    },
    "NEET": {
        "label": "NEET",
        "classes": ["Class 11", "Class 12"],
        "subjects": ["Physics", "Chemistry", "Biology (Botany)", "Biology (Zoology)"],
    },
    "CUET": {
        "label": "CUET (UG)",
        "classes": ["Class 12"],
        "subjects": ["Physics", "Chemistry", "Mathematics", "Biology",
                     "Economics", "Business Studies", "Accountancy",
                     "History", "Geography", "Political Science", "English"],
    },
    "UPSC": {
        "label": "UPSC (Civil Services)",
        "classes": [],  # no class level for UPSC
        "subjects": ["History", "Geography", "Polity & Governance", "Economy",
                     "Environment & Ecology", "Science & Technology",
                     "International Relations", "Art & Culture", "Current Affairs"],
    },
}

# Duration bands (seconds) the user can pick for a short.
DURATION_BANDS = {
    "25-35s":  (25, 35),
    "30-45s":  (30, 45),
    "45-60s":  (45, 60),
    "60-75s":  (60, 75),
    "75-90s":  (75, 90),
}
# Analytics: our 500+ view winners were 31s & 39s, and the 31s one held ~49%
# retention. The report says aim 25-35s - brisk, no setup fat. Default there.
DEFAULT_DURATION = "25-35s"

# Voice options -> (gemini prebuilt voice, edge fallback voice).
VOICES = {
    "female": {"label": "Female", "gemini": "Kore",  "edge": "en-IN-NeerjaNeural"},
    "male":   {"label": "Male",   "gemini": "Puck",  "edge": "en-IN-PrabhatNeural"},
}
DEFAULT_VOICE = "male"

# Opener / tone samples for the hook. "auto" lets the writer pick, but it is
# steered toward PAIN-POINT hooks (our 500+ view winners opened by naming a
# student frustration, e.g. "Aufbau chart ratna band karo...").
TONE_OPENERS = {
    "auto":        "Let the writer pick the strongest PAIN-POINT hook.",
    # Pain-point / frustration openers (these drove our top performers):
    "dimaag_kharab": "Ye yaad karke dimaag kharab hota hai kya?",
    "ratna_band":  "Isko ratna band karo, ek trick se ho jayega...",
    "struggle":    "Is topic mein hamesha confuse ho jaate ho?",
    "mushkil_kyu": "Ye itna mushkil kyu lagta hai? Actually simple hai...",
    "exam_galti":  "Exam mein yahin galti ho jaati hai - bacho isse...",
    # Curiosity / other openers:
    "pata_hai":    "Pata hai...?",
    "kya_jaante":  "Kya tum jaante ho...?",
    "daro_nahi":   "Are daro nahi, ye to aasan hai...",
    "ek_second":   "Ek second... ye kaise hota hai?",
    "exam_trick":  "Exam mein ye trick kaam aayegi...",
    "imagine":     "Imagine karo...",
}
DEFAULT_TONE = "auto"


def exam_options():
    """Compact structure for the UI dropdowns."""
    return {k: {"label": v["label"], "classes": v["classes"], "subjects": v["subjects"]}
            for k, v in EXAMS.items()}


def param_options():
    return {
        "durations": list(DURATION_BANDS.keys()),
        "default_duration": DEFAULT_DURATION,
        "voices": {k: v["label"] for k, v in VOICES.items()},
        "default_voice": DEFAULT_VOICE,
        "tones": {k: (v if k == "auto" else v) for k, v in TONE_OPENERS.items()},
        "default_tone": DEFAULT_TONE,
    }
