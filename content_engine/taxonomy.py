"""Content taxonomy: pillars, audiences, intents and seed phrases.

These are *starting points* for discovery, not the topic list itself —
the engine expands them through live data channels (GSC, autocomplete,
competitor pages, performance feedback) and deduplicates on intent.
"""

SITE = "https://mwalimuease.com"
NEWS_PREFIX = f"{SITE}/news/"

# Pillar -> site category name used by the blog API.
PILLARS = {
    "admin": {
        "category": "School Management",
        "audience": "principals, administrators",
        "seeds": [
            "student admission records", "class register", "school timetable",
            "student records management", "school registers kenya",
            "school policies", "parent communication", "school operations",
            "nemis registration", "school clearance", "staff records",
            "school inventory management", "student promotion",
        ],
    },
    "fees": {
        "category": "School Fees",
        "audience": "bursars, school owners",
        "seeds": [
            "school fees management", "fee structure kenya", "fee statement",
            "payment reconciliation", "outstanding balances", "school receipts",
            "financial reporting school", "school budgeting", "bursar duties",
            "mpesa paybill school fees", "fees arrears", "fee reminder letter",
        ],
    },
    "cbe": {
        "category": "CBE Assessment",
        "audience": "teachers, principals (DOS)",
        "seeds": [
            "cbe assessment", "cbe report card", "kjsea", "kpsea",
            "cbe grading", "learner progress", "knec cba portal",
            "kssea", "kcbe", "school based assessment kenya",
            "cbe learner records", "cbc assessment",
        ],
    },
    "leadership": {
        "category": "School Management",
        "audience": "school owners, directors",
        "seeds": [
            "starting a private school kenya", "school growth",
            "parent retention school", "marketing a school kenya",
            "school improvement plan", "running a school business kenya",
            "school operational efficiency",
        ],
    },
    "edtech": {
        "category": "School Software",
        "audience": "school owners, principals",
        "seeds": [
            "school management software kenya", "school management system",
            "digital school records", "school automation",
            "school software comparison", "zeraki alternative",
            "cbe analyzer alternative", "school management app kenya",
        ],
    },
    "teachers": {
        "category": "Teacher Resources",
        "audience": "teachers",
        "seeds": [
            "tpad appraisal", "tsc portal", "teacher professional records",
            "lesson observation kenya", "scheme of work kenya",
            "lesson plan format cbc", "markbook template",
        ],
    },
    "templates": {
        "category": "School Management",
        "audience": "administrators, bursars",
        "seeds": [
            "admission form template kenya", "fee statement template",
            "attendance register template", "school budget template",
            "timetable template kenya", "report card template kenya",
            "inventory register template", "school checklist template",
        ],
    },
    "tools": {
        "category": "School Software",
        "audience": "bursars, teachers, administrators",
        "seeds": [
            "school fees calculator", "cbe points calculator",
            "school budget calculator", "timetable generator",
            "merit list generator", "attendance percentage calculator",
            "exam timetable generator", "report card comments generator",
        ],
    },
}

INTENTS = {
    "transactional": {"do", "generate", "download", "use", "create"},
    "commercial": {"compare", "choose", "buy", "evaluate", "alternative"},
    "informational": {"understand", "learn", "prepare", "fix", "record", "manage"},
    "navigational": {"reach", "log in", "download official"},
}

WORK_TYPES = {"article", "tool", "resource", "refresh", "commercial"}

# Kenya term markers used for relevance scoring.
KENYA_MARKERS = {
    "kenya", "kenyan", "knec", "nemis", "tsc", "tpad", "cbe", "cbc",
    "kjsea", "kpsea", "kssea", "kcbe", "kcse", "kcpe", "mpesa", "m-pesa",
    "paybill", "ksh", "nairobi", "ministry of education", "bursar",
    "sha", "nssf", "kra", "upi", "bea", "kicd",
}

# Kenyan school-year seasonality. Each window boosts matching keywords.
# Months are inclusive (start_month, end_month).
SEASONS = [
    {
        "name": "closing-and-exams",
        "months": (10, 12),
        "keywords": {"kcse", "kpsea", "kjsea", "exam", "report card",
                     "end of term", "clearance", "assessment", "marking",
                     "result", "closing"},
        "note": "National exams, end-of-term reports, year-end clearance.",
    },
    {
        "name": "admissions-and-opening",
        "months": (12, 2),
        "keywords": {"admission", "admissions", "form 1", "grade 10",
                     "senior school", "school fees", "fee structure",
                     "opening", "term dates", "new students", "register",
                     "placement", "reporting"},
        "note": "School opening, admissions, fee payment peak, new-year setup.",
    },
    {
        "name": "mid-year-operations",
        "months": (3, 6),
        "keywords": {"timetable", "attendance", "fees", "arrears",
                     "mid term", "parents meeting", "budget"},
        "note": "Term 1-2 operations: fees chasing, attendance, mid-term.",
    },
    {
        "name": "term-three-cbe",
        "months": (7, 10),
        "keywords": {"cbe", "assessment", "learner progress", "tpad",
                     "appraisal", "promotion", "report", "knec", "cba"},
        "note": "Term 3: assessments, TPAD appraisals, exam prep begins.",
    },
]

# Competitor surfaces mined for content gaps (verified reachable 2026-11-26;
# .go.ke official domains are unreachable from CI runners — policy watch
# degrades to cached snapshots + agent-side verification at write time).
COMPETITORS = [
    {
        "name": "cbeanalyzer.com",
        "kind": "competitor-tool",
        "urls": ["https://cbeanalyzer.com/", "https://cbeanalyzer.com/blog/",
                 "https://cbeanalyzer.com/sitemap.xml"],
    },
    {
        "name": "zeraki.app",
        "kind": "competitor-product",
        "urls": ["https://zeraki.app/", "https://zeraki.app/sitemap.xml",
                 "https://zeraki.app/blog/"],
    },
]

POLICY_SOURCES = [
    {"name": "knec", "urls": ["https://www.knec.ac.ke/",
                              "https://www.knec.ac.ke/news/"]},
    {"name": "moe", "urls": ["https://www.education.go.ke/",
                             "https://www.education.go.ke/index.php/news"]},
    {"name": "tsc", "urls": ["https://www.tsc.go.ke/",
                             "https://www.tsc.go.ke/index.php/online-services"]},
    {"name": "kicd", "urls": ["https://kicd.ac.ke/"]},
]
