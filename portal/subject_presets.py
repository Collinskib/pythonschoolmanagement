PREDEFINED_SUBJECTS = {
    'KINDERGARTEN': [
        "Language Activities", "Mathematical Activities", "Environmental Activities",
        "Psychomotor Activities", "Religious Education Activities",
        "Christian Religious Education", "Hindu Religious Education",
        "Islamic Religious Education"
    ],
    'LOWER_PRIMARY': [
        "Mathematics", "Religious Education", "Kiswahili", "English",
        "Environmental Activities", "Creative Activities"
    ],
    'UPPER_PRIMARY': [
        "Mathematics", "English", "Kiswahili", "Agriculture",
        "Science & Technology", "Religious Education", "Social Studies",
        "Creative Arts & Sports"
    ],
    'JSS': [
        "English", "Kiswahili", "Integrated Science", "Agriculture & Nutrition",
        "Social Studies", "Creative Arts & Sports", "Religious Education",
        "Pre-Technical Studies", "Mathematics"
    ],
    'SS_CBC': [
        "English",
        "Kiswahili (or Kenyan Sign Language)",
        "Mathematics",
        "Physical Education (PE)",
        "Community Service Learning (CSL) - structured as a project-based portfolio assessment",
        "Physics",
        "Chemistry",
        "Biology",
        "Agriculture",
        "Home Science",
        "Computer Science",
        "Aviation Technology",
        "Building & Construction",
        "Electrical Technology",
        "Metalwork",
        "Power Mechanics",
        "Woodwork",
        "Advanced Computing",
        "Mathematical Frameworks",
        "History & Citizenship",
        "Geography",
        "Religious Education (CRE / IRE / HRE)",
        "Accounting",
        "Entrepreneurship",
        "Commerce-related areas",
        "Literature in English",
        "Fasihi ya Kiswahili",
        "Foreign Languages (French, German, Arabic, Mandarin)",
        "Indigenous Languages",
        "Fine Art & Design",
        "Music & Dance",
        "Theatre & Film",
        "Sports and Recreation",
        "Physical Education & Sports Training"
    ],
    'SS_844': [
        "Mathematics", "English", "Kiswahili", "Biology", "Physics", "Chemistry",
        "History", "Geography", "CRE", "IRE", "HRE", "Agriculture", "Business Studies",
        "Computer Studies", "Home Science", "Art and Design", "Music"
    ]
}

# KNEC learning-area codes (CBA/KJSEA 9xx series) for CBE subjects —
# powers the optional "Code" column on report cards.
_CBC_SUBJECT_CODES = {
    'english': '901',
    'english language': '901',
    'kiswahili': '902',
    'kiswahili (or kenyan sign language)': '902',
    'kenyan sign language': '902',
    'mathematics': '903',
    'maths': '903',
    'integrated science': '904',
    'int science': '904',
    'science & technology': '904',
    'science and technology': '904',
    'environmental activities': '904',
    'health education': '905',
    'pre-technical studies': '906',
    'social studies': '907',
    'religious education': '908',
    're': '908',
    'cre': '908',
    'ire': '908',
    'hre': '908',
    'religious education (cre / ire / hre)': '908',
    'christian religious education': '908',
    'islamic religious education': '908',
    'hindu religious education': '908',
    'religious education activities': '908',
    'business studies': '909',
    'agriculture': '910',
    'agriculture & nutrition': '910',
    'life skills education': '911',
    'life skills': '911',
    'creative arts & sports': '912',
    'creative arts and sports': '912',
    'creative arts': '912',
    'creative activities': '912',
    'physical education (pe)': '912',
    'physical education': '912',
    'pe': '912',
    'physical education & sports training': '912',
    'sports and recreation': '912',
    'psychomotor activities': '912',
    'language activities': '901',
    'language and literacy': '901',
    'mathematical activities': '903',
    'numeracy': '903',
    'core mathematics': '903',
    'essential mathematics': '903',
    'science': '904',
    'environmental awareness': '904',
    'pre technical studies': '906',
    'kiswahili / kenyan sign language (ksl)': '902',
    'kenyan sign language (ksl)': '902',
    'agriculture and nutrition': '910',
    'french': '913',
    'german': '914',
    'arabic': '915',
    'mandarin': '916',
    'foreign languages (french, german, arabic, mandarin)': '913',
    'indigenous languages': '918',
}

# KNEC KCSE subject codes for 8-4-4.
_844_SUBJECT_CODES = {
    'english': '101',
    'kiswahili': '102',
    'mathematics': '121',
    'biology': '231',
    'physics': '232',
    'chemistry': '233',
    'history': '311',
    'history & government': '311',
    'history and government': '311',
    'geography': '312',
    'cre': '313',
    'christian religious education': '313',
    'ire': '314',
    'islamic religious education': '314',
    'hre': '315',
    'hindu religious education': '315',
    'home science': '441',
    'art and design': '442',
    'agriculture': '443',
    'woodwork': '444',
    'metalwork': '445',
    'building construction': '446',
    'building & construction': '446',
    'power mechanics': '447',
    'electricity': '448',
    'electrical technology': '448',
    'drawing and design': '449',
    'aviation technology': '450',
    'computer studies': '451',
    'computer science': '451',
    'french': '501',
    'german': '502',
    'arabic': '503',
    'kenyan sign language': '504',
    'music': '511',
    'music & dance': '511',
    'business studies': '565',
}


def subject_code_for(name, system='CBC'):
    """Best-effort KNEC code for a subject name; '' when unknown.
    Falls back to the part before any parenthesis so variants like
    'Agriculture & Nutrition (upper)' still match."""
    key = ' '.join(str(name or '').split()).strip().lower()
    if not key:
        return ''
    table = _844_SUBJECT_CODES if system == '844' else _CBC_SUBJECT_CODES
    if key in table:
        return table[key]
    return table.get(key.split('(')[0].strip(), '')
