/**
 * Client-side bulk marks uploader for Mwalimu Ease.
 *
 * This module parses CSV/JSON in the browser, matches students and subjects
 * using the same rules as the old server-side view, and posts a small JSON
 * payload of matched records back to the server for confirmation/saving.
 */
(function () {
    'use strict';

    const form = document.getElementById('bulkUploadForm');
    if (!form) return;

    const lookupUrl = form.dataset.lookupUrl;
    const streamSelect = document.getElementById('streamSelect');
    const assessmentSelect = form.querySelector('select[name="assessment_id"]');
    const subjectModeInputs = form.querySelectorAll('input[name="subject_mode"]');
    const singleSubjectSelect = form.querySelector('select[name="single_subject_id"]');
    const fileInput = document.getElementById('fileInput');
    const pasteData = document.getElementById('pasteData');
    const submitBtn = form.querySelector('button[type="submit"]');
    const progressEl = document.getElementById('bulkUploadProgress');
    const progressBar = document.getElementById('bulkUploadProgressBar');
    const progressText = document.getElementById('bulkUploadProgressText');

    const BATCH_SIZE = 25;
    const lookupCache = {};

    function getSelectedSubjectMode() {
        let mode = 'single';
        subjectModeInputs.forEach(input => {
            if (input.checked) mode = input.value;
        });
        return mode;
    }

    function cacheKey(streamId, assessmentId) {
        return `${streamId}-${assessmentId}`;
    }

    async function fetchLookupData(streamId, assessmentId) {
        const key = cacheKey(streamId, assessmentId);
        if (lookupCache[key]) return lookupCache[key];

        if (!lookupUrl) throw new Error('Lookup URL is not configured.');
        const params = new URLSearchParams({ assessment_id: assessmentId });
        // 'grade:<id>' is the pseudo-option for grades that have no streams.
        if (String(streamId).startsWith('grade:')) {
            params.set('grade_id', streamId.slice(6));
        } else {
            params.set('stream_id', streamId);
        }
        const url = `${lookupUrl}?${params.toString()}`;
        const response = await fetch(url, { credentials: 'same-origin' });
        if (!response.ok) {
            const text = await response.text();
            throw new Error(`Lookup failed (${response.status}): ${text}`);
        }
        const data = await response.json();
        if (data.students) {
            data.students.forEach(s => {
                s.fullName = `${s.first_name} ${s.last_name}`;
                s.normalizedFullName = normalizeName(s.fullName);
                s.normalizedAdm = String(s.admission_number || '').trim().toLowerCase();
            });
        }
        lookupCache[key] = data;
        return data;
    }

    function maybePrefetchLookup() {
        const streamId = streamSelect ? streamSelect.value : '';
        const assessmentId = assessmentSelect ? assessmentSelect.value : '';
        if (streamId && assessmentId) {
            fetchLookupData(streamId, assessmentId).catch(() => {});
        }
    }

    function setProgressVisible(visible) {
        if (progressEl) {
            progressEl.classList.toggle('hidden', !visible);
        }
    }

    function updateProgress(processed, total, label) {
        const pct = total > 0 ? Math.round((processed / total) * 100) : 0;
        if (progressBar) progressBar.style.width = pct + '%';
        if (progressText) {
            progressText.textContent = `${label}: ${processed.toLocaleString()} / ${total.toLocaleString()} (${pct}%)`;
        }
    }

    function yieldToMain() {
        return new Promise(resolve => setTimeout(resolve, 0));
    }

    // Extract a JSON array/object from text that has surrounding prose.
    function extractJsonFromText(text) {
        if (!text) return '';
        text = text.trim();
        try {
            JSON.parse(text);
            return text;
        } catch (e) {
            // ignore
        }
        const start = text.search(/[\[{]/);
        if (start === -1) return '';
        const openCh = text[start];
        const closeCh = openCh === '[' ? ']' : '}';
        let depth = 0;
        let inString = false;
        let escape = false;
        for (let i = start; i < text.length; i++) {
            const ch = text[i];
            if (escape) {
                escape = false;
                continue;
            }
            if (ch === '\\' && inString) {
                escape = true;
                continue;
            }
            if (ch === '"') {
                inString = !inString;
                continue;
            }
            if (inString) continue;
            if (ch === openCh) {
                depth++;
            } else if (ch === closeCh) {
                depth--;
                if (depth === 0) return text.slice(start, i + 1);
            }
        }
        return '';
    }

    // --- String similarity (LCS ratio, same shape as difflib.SequenceMatcher.ratio) ---
    function lcsLength(a, b) {
        const m = a.length;
        const n = b.length;
        if (m === 0 || n === 0) return 0;

        let prev = new Array(n + 1).fill(0);
        let curr = new Array(n + 1).fill(0);
        for (let i = 1; i <= m; i++) {
            for (let j = 1; j <= n; j++) {
                if (a[i - 1] === b[j - 1]) {
                    curr[j] = prev[j - 1] + 1;
                } else {
                    curr[j] = Math.max(prev[j], curr[j - 1]);
                }
            }
            const tmp = prev;
            prev = curr;
            curr = tmp;
            curr.fill(0);
        }
        return prev[n];
    }

    function similarityRatio(a, b) {
        const m = lcsLength(a, b);
        if (m === 0) return 0;
        return (2 * m) / (a.length + b.length);
    }

    function normalizeName(name) {
        return String(name).toLowerCase().replace(/_/g, ' ').replace(/\s+/g, ' ').trim();
    }

    function namesMatch(nameA, nameB, threshold) {
        threshold = threshold === undefined ? 0.85 : threshold;
        const a = normalizeName(nameA);
        const b = normalizeName(nameB);

        if (a === b) return { isMatch: true, score: 1.0 };

        const aTokens = a.split(' ').sort();
        const bTokens = b.split(' ').sort();
        if (aTokens.join(' ') === bTokens.join(' ')) return { isMatch: true, score: 1.0 };

        const tokenRatio = similarityRatio(aTokens.join(' '), bTokens.join(' '));
        const rawRatio = similarityRatio(a, b);
        const score = Math.max(tokenRatio, rawRatio);
        return { isMatch: score >= threshold, score };
    }

    // --- Student matching ---
    function findAdmMatch(admNo, students) {
        const clean = String(admNo).trim().toLowerCase();
        if (!clean) return null;
        const direct = students.find(s => s.normalizedAdm === clean);
        if (direct) return direct;
        // AIs sometimes copy the whole register line ("101 — Ann Chebet") into adm
        const firstPart = clean.split(/[—–]/)[0].trim();
        if (firstPart && firstPart !== clean) {
            return students.find(s => s.normalizedAdm === firstPart) || null;
        }
        return null;
    }

    function getBestNameMatch(query, students) {
        const normalizedQuery = normalizeName(query);
        if (!normalizedQuery) return { student: null, score: 0, collision: false };

        const exactMatches = [];
        let bestStudent = null;
        let bestScore = 0;

        for (const student of students) {
            const result = namesMatch(normalizedQuery, student.normalizedFullName, 0.85);
            if (result.score === 1.0) {
                exactMatches.push(student);
            } else if (result.isMatch && result.score > bestScore) {
                bestScore = result.score;
                bestStudent = student;
            }
        }

        if (exactMatches.length > 1) {
            return { student: exactMatches, score: 1.0, collision: true };
        }
        if (exactMatches.length === 1) {
            return { student: exactMatches[0], score: 1.0, collision: false };
        }
        if (bestStudent) {
            return { student: bestStudent, score: bestScore, collision: false };
        }
        return { student: null, score: 0, collision: false };
    }

    function matchStudent(studentId, admNo, nameVal, students) {
        const candidates = [];
        const seen = new Set();
        function addCandidate(student, source, nameScore) {
            if (!student || seen.has(student.id)) return;
            seen.add(student.id);
            candidates.push({ student, source, nameScore: nameScore || 0 });
        }

        if (studentId !== null && studentId !== undefined) {
            const sid = String(studentId).trim();
            if (sid) {
                const byId = students.find(s => String(s.id) === sid);
                if (byId) addCandidate(byId, 'id');
            }
        }

        if (admNo !== null && admNo !== undefined) {
            const byAdm = findAdmMatch(admNo, students);
            if (byAdm) addCandidate(byAdm, 'adm');
        }

        if (nameVal !== null && nameVal !== undefined && String(nameVal).trim()) {
            const result = getBestNameMatch(nameVal, students);
            if (result.collision) {
                return { student: null, error: 'Multiple students with this name. Match manually.' };
            }
            if (result.student) addCandidate(result.student, 'name', result.score);
        }

        if (candidates.length === 0) {
            return { student: null, error: 'No student identifier' };
        }

        // Tally which student each identifier points to. An exact name match gets a
        // strong bonus, so a correct name can override a stray id/admission number.
        const tally = {};
        for (const c of candidates) {
            const key = c.student.id;
            if (!tally[key]) tally[key] = { student: c.student, count: 0, nameExact: false };
            tally[key].count++;
            if (c.source === 'name' && c.nameScore === 1.0) tally[key].nameExact = true;
        }
        const ranked = Object.values(tally).map(t => ({
            ...t,
            weightedScore: t.count + (t.nameExact ? 2 : 0)
        })).sort((a, b) => b.weightedScore - a.weightedScore);

        if (ranked.length === 1) {
            return { student: ranked[0].student, error: null };
        }

        // If the top candidates are tied, prefer source order: adm, name, id.
        const topScore = ranked[0].weightedScore;
        const topIds = new Set(ranked.filter(t => t.weightedScore === topScore).map(t => t.student.id));
        for (const source of ['adm', 'name', 'id']) {
            const found = candidates.find(c => c.source === source && topIds.has(c.student.id));
            if (found) return { student: found.student, error: null };
        }

        return { student: ranked[0].student, error: null };
    }

    // --- Intelligent header normalization & matching ---
    function normalizeHeader(header) {
        return String(header)
            .replace(/([a-z0-9])([A-Z])/g, '$1 $2')  // camelCase -> spaced
            .replace(/[^a-zA-Z0-9\s]+/g, ' ')        // punctuation (.,;:/()&_- etc) -> spaces
            .replace(/\s+/g, ' ')
            .trim()
            .toLowerCase();
    }

    function escapeRegExp(str) {
        return str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    }

    function wordBoundaryIncludes(haystack, needle) {
        if (!needle || needle.includes(' ')) return false;
        return new RegExp('(?:^|\\s)' + escapeRegExp(needle) + '(?:$|\\s)').test(haystack);
    }

    function scoreHeaderAgainstPhrase(normalizedHeader, phrase) {
        const p = normalizeHeader(phrase);
        if (normalizedHeader === p) return 100;

        const hTokens = normalizedHeader.split(' ');
        const pTokens = p.split(' ');
        const overlap = pTokens.filter(t => hTokens.includes(t)).length;
        let score = overlap * 25;

        if (p.length >= 3 && !p.includes(' ') && wordBoundaryIncludes(normalizedHeader, p)) {
            score = Math.max(score, 70);
        }

        if (p.length >= 3) {
            const r = similarityRatio(normalizedHeader, p);
            if (r >= 0.8) score = Math.max(score, r * 60);
        }

        return score;
    }

    function findBestHeaderIndex(headers, keywordPhrases) {
        let bestIdx = -1;
        let bestScore = 0;
        const normalizedHeaders = headers.map(normalizeHeader);
        normalizedHeaders.forEach((h, i) => {
            let score = 0;
            for (const phrase of keywordPhrases) {
                score = Math.max(score, scoreHeaderAgainstPhrase(h, phrase));
            }
            if (score > bestScore) {
                bestScore = score;
                bestIdx = i;
            }
        });
        return bestScore >= 30 ? bestIdx : -1;
    }

    const HEADER_NOISE = ['scores','score','marks','mark','results','result','points','grades','grade','values','value','percent','percentage'];

    function stripHeaderNoise(header) {
        let h = normalizeHeader(header);
        for (const word of HEADER_NOISE) {
            h = h.replace(new RegExp('\\b' + escapeRegExp(word) + '\\b', 'g'), ' ')
                 .replace(/\s+/g, ' ')
                 .trim();
        }
        return h;
    }

    const ADM_KEYWORD_PHRASES = [
        'adm','admission','admission number','admission no','adm no','adm number',
        'admissionnumber','admissionnum','admission_number','adm_no','admno'
    ];
    const NAME_KEYWORD_PHRASES = [
        'name','student name','student names','full name','names of student',
        'student','pupil name','learner name','studentname','student_name',
        'pupil','learner'
    ];

    const STUDENT_ID_KEYWORDS = [
        'student id','student_id','studentid','learner id','learner_id','learnerid',
        'pupil id','pupil_id','pupilid','uid','user id','user_id','userid'
    ];

    const METADATA_KEYWORDS = [
        'grade','stream','class','class name','class_name','gender','sex','dob',
        'date of birth','date_of_birth','birthdate','birth date','birth_date',
        'phone','telephone','mobile','email','e mail','e_mail','parent','parent name',
        'parent_name','father','mother','guardian','address','home address','home_address',
        'admission date','admission_date','date of admission','date_of_admission',
        'year','academic year','academic_year','status','remarks','comment','teacher',
        'school','county','sub county','sub_county','subcounty','district','location',
        'sub location','sub_location','sublocation','village','nationality','religion',
        'upi','birth certificate','birth_certificate','kcpe','kcpe marks','kcpe_marks',
        'kcpe score','kcpe_score','previous school','previous_school','former school',
        'former_school','country','zone','ward','total','average','mean','aggregate',
        'rank','position',
        's_no','s no','sno','serial','serial number','serial_no','serialno','serial num',
        'index','index number','index_no','indexno','row','row number','row_no','rowno','line','line number'
    ];

    // --- Subject header matching (ported from server-side map_header_to_subject) ---
    const SUBJECT_ALIASES = {
        'mathematics': ['mat','math','maths','mathematics','mathamatics','mathametic','mathametics'],
        'mathematical activities': ['mat','math','maths','mathematical','math activity','math activities'],
        'english': ['eng','english','engish','englis','englih','lng','language','english language','eng language'],
        'kiswahili': ['kis','kisw','kiswahili','swahili','kswahili','kiswahili lugha','lugha'],
        'integrated science': ['sci','science','integrated science','integrated sci','integrated','integratedscience','scienc','science and technology','science & technology','science technology','sci tech','sci & tech','sci-tech','s&t','int sci','int science'],
        'social studies': ['ss','soc','social','social studies','socialstudies','socialst','socl','sst','soc st','soc studies','social std'],
        'religious education activities': ['cre','religious','ire','hre','religious education','religion','re','religious education activities','christian religious education','islamic religious education','hindu religious education','religious ed','rel edu'],
        'cre': ['cre','christian religious education','c.r.e'],
        'ire': ['ire','islamic religious education','i.r.e'],
        'hre': ['hre','hindu religious education','h.r.e'],
        'physical education': ['pe','p.e','phys ed','physical education','physicaleducation','physical','phy ed','physed','phe','p.h.e','physical and health education','physical health education','health and physical education','hpe','sports','sports and recreation'],
        'psychomotor activities': ['pe','phys ed','psych','psychomotor','psychomotor activities','psychomotoractivities'],
        'creative arts': ['art','arts','creative arts','creativearts','creativ','crative','creative arts and sports','creative arts & sports','creative arts sports','arts and sports','creative arts and sport'],
        'agriculture': ['agri','agric','agriculture','agr','agriculture and nutrition','agriculture & nutrition','agri nutrition','agriculture and nutrition activities'],
        'business studies': ['business','bst','business studies','businessstudies','biz','bussiness','bs'],
        'pre technical studies': ['pre technical studies','pre technical','pretechnical','pretech','pre tech','pts','technical studies','pre tech studies'],
        'geography': ['geo','geography','geografy','geograpy'],
        'history': ['hist','history','histry','histor','history and citizenship','history & citizenship','history citizenship'],
        'biology': ['bio','biology','biolog','biolgy'],
        'chemistry': ['chem','chemistry','chemstry'],
        'physics': ['phys','physics','phyics','physic'],
        'computer studies': ['comp','computer','computer studies','computerstudies','ict','it','computer science','computing','comp sci','computer sci','information technology','cs'],
        'home science': ['home','home science','homescience','home sci','homesci'],
        'music': ['mus','music','muisc','music and dance','music & dance'],
        'french': ['fre','french','frenh'],
        'german': ['ger','german','germn'],
        'arabic': ['ara','arabic'],
        'indigenous languages': ['ind','indigenous','indigenous languages','indigenouslanguages','mother tongue'],
        'sign language': ['sign','sign language','signlanguage','sl','ksl','kenyan sign language'],
        'life skills': ['life','life skills','lifeskills','life skill','life skills education','lifeskills education','lse','life skills edu'],
        'health education': ['health','health education','healtheducation','he'],
        'literacy': ['literacy','lit'],
        'hygiene and nutrition': ['hygiene','hygiene and nutrition','hygiene nutrition','hne'],
        'environmental activities': ['environmental','environmental activities','environment'],
    };

    function acronymOf(phrase) {
        const stop = new Set(['and', 'of', 'the', 'in', 'ya', 'or', 'for', '&']);
        const tokens = normalizeHeader(phrase).split(/[^a-z0-9]+/).filter(Boolean);
        const all = tokens.map(t => t[0]).join('');
        const noStop = tokens.filter(t => !stop.has(t)).map(t => t[0]).join('');
        return [all, noStop];
    }

    // True when `needle` appears in `haystack` delimited by non-alphanumerics,
    // so short inputs like "cre" can't match inside "creative".
    function containsPhrase(haystack, needle) {
        if (!haystack || !needle) return false;
        return new RegExp('(?:^|[^a-z0-9])' + escapeRegExp(needle) + '(?:$|[^a-z0-9])').test(haystack);
    }

    // Alias groups normalized once — headers and subjects are compared in
    // normalized form, so aliases with punctuation ("c.r.e", "s&t") still work.
    const SUBJECT_ALIAS_GROUPS = Object.entries(SUBJECT_ALIASES).map(([official, aliases]) => ({
        official: normalizeHeader(official),
        phrases: Array.from(new Set([official, ...aliases].map(normalizeHeader).filter(Boolean)))
    }));

    const subjectCache = new WeakMap();

    function matchSubjectPool(hClean, subjects) {
        let cache = subjectCache.get(subjects);
        if (!cache) {
            cache = new Map();
            subjectCache.set(subjects, cache);
        }
        if (cache.has(hClean)) return cache.get(hClean);

        let result = null;

        for (const subject of subjects) {
            const name = normalizeHeader(subject.name || '');
            const code = normalizeHeader(subject.code || '');
            if (name === hClean || (code && code === hClean)) {
                result = subject;
                break;
            }
        }

        if (!result) {
            for (const { official, phrases } of SUBJECT_ALIAS_GROUPS) {
                const hit = phrases.some(p => hClean === p || containsPhrase(hClean, p));
                if (!hit) continue;
                // A subject belongs to this alias group when its own name or
                // code is the group key OR is itself one of the aliases —
                // schools name the same subject differently ("Religious
                // Education" vs "CRE", "Computer Science" vs "ICT").
                const matched = subjects.filter(s => {
                    const nm = normalizeHeader(s.name || '');
                    const cd = normalizeHeader(s.code || '');
                    return nm === official || phrases.includes(nm)
                        || phrases.some(p => containsPhrase(nm, p))
                        || (cd && (cd === official || phrases.includes(cd)));
                });
                if (!matched.length) continue;
                // Prefer an acronym hit ("cre" -> Christian Religious Education)
                // or an explicit code match over arbitrary list order.
                result = matched.find(s => acronymOf(s.name || '').includes(hClean))
                    || matched.find(s => s.code && normalizeHeader(s.code) === hClean)
                    || matched[0];
                break;
            }
        }

        // Acronym of the subject's full name ("IRE" -> Islamic Religious
        // Education) — catches subjects missing from the alias table.
        if (!result && hClean.length >= 2) {
            for (const subject of subjects) {
                const acr = acronymOf(subject.name || '');
                if (acr.includes(hClean)) {
                    result = subject;
                    break;
                }
            }
        }

        if (!result && hClean.length >= 3) {
            for (const subject of subjects) {
                const name = normalizeHeader(subject.name || '');
                if (containsPhrase(hClean, name) || containsPhrase(name, hClean)) {
                    result = subject;
                    break;
                }
            }
        }

        if (!result && hClean.length >= 3) {
            let best = null;
            let bestRatio = 0.6;
            for (const subject of subjects) {
                const name = normalizeHeader(subject.name || '');
                const code = normalizeHeader(subject.code || '');
                const nameRatio = similarityRatio(hClean, name);
                const codeRatio = similarityRatio(hClean, code);
                const ratio = Math.max(nameRatio, codeRatio);
                if (ratio > bestRatio) {
                    bestRatio = ratio;
                    best = subject;
                }
            }
            if (best && bestRatio >= 0.7) result = best;
        }

        cache.set(hClean, result);
        return result;
    }

    function mapHeaderToSubject(header, subjects, fallbackSubjects) {
        const hClean = stripHeaderNoise(header);
        if (!hClean) return null; // noise-only headers like "Score"/"Marks" must not match
        const direct = matchSubjectPool(hClean, subjects);
        if (direct) return direct;
        // Subjects not configured for the grade still get a shot — a column
        // header that clearly names a school subject should match it.
        if (fallbackSubjects && fallbackSubjects.length) {
            return matchSubjectPool(hClean, fallbackSubjects);
        }
        return null;
    }

    function isIdentifierKey(key) {
        const h = normalizeHeader(key);
        let score = 0;
        for (const phrase of ADM_KEYWORD_PHRASES) {
            score = Math.max(score, scoreHeaderAgainstPhrase(h, phrase));
        }
        for (const phrase of NAME_KEYWORD_PHRASES) {
            score = Math.max(score, scoreHeaderAgainstPhrase(h, phrase));
        }
        return score >= 30;
    }

    function isMetadataKey(key) {
        const h = normalizeHeader(key);
        let score = 0;
        for (const phrase of METADATA_KEYWORDS) {
            score = Math.max(score, scoreHeaderAgainstPhrase(h, phrase));
        }
        return score >= 80;
    }

    function findScoreKey(entry) {
        const scorePhrases = ['score','mark','result','point','grade','value','scores','marks','results','points','grades','values'];
        for (const [k, v] of Object.entries(entry)) {
            if (isIdentifierKey(k) || isMetadataKey(k)) continue;
            const h = normalizeHeader(k);
            for (const p of scorePhrases) {
                if (h === p || wordBoundaryIncludes(h, p)) return k;
            }
        }
        return null;
    }

    // Keys whose VALUE holds the subject name — the "long" row format some AIs
    // produce instead of one key per subject: {"adm": "101", "subject": "Mathematics", "score": 85}
    const SUBJECT_COLUMN_PHRASES = [
        'subject','subjects','subject name','unit','units','learning area',
        'learning_area','learningarea','course','course name'
    ];

    function findSubjectNameKey(entry) {
        for (const [k, v] of Object.entries(entry)) {
            // Only scalar values can hold a subject name — an object value like
            // "subjects": {...} is a marks container, not the long-format column.
            if (v !== null && typeof v === 'object') continue;
            const h = normalizeHeader(k);
            for (const p of SUBJECT_COLUMN_PHRASES) {
                const pn = normalizeHeader(p);
                if (h === pn || wordBoundaryIncludes(h, pn)) return k;
            }
        }
        return null;
    }

    function getScoreSource(entry, subjects) {
        const containerPhrases = [
            'marks','scores','subject scores','subject_scores','marksheet','subject marks',
            'results','subject results','subject_results','subject marks',
            'subjects','subject','grades','grade scores','performance','per subject'
        ];
        for (const [k, v] of Object.entries(entry)) {
            if (v !== null && typeof v === 'object' && !Array.isArray(v)) {
                const h = normalizeHeader(k);
                for (const phrase of containerPhrases) {
                    if (scoreHeaderAgainstPhrase(h, phrase) >= 80) return v;
                }
            }
        }
        // Fallback: whatever the container is called, a nested object whose
        // keys are recognizable subjects is the marks payload.
        if (subjects) {
            let bestObj = null;
            let bestHits = 0;
            for (const [k, v] of Object.entries(entry)) {
                if (!v || typeof v !== 'object' || Array.isArray(v)) continue;
                let hits = 0;
                for (const innerKey of Object.keys(v)) {
                    if (mapHeaderToSubject(innerKey, subjects)) hits++;
                }
                if (hits > bestHits) {
                    bestHits = hits;
                    bestObj = v;
                }
            }
            if (bestObj) return bestObj;
        }
        return entry;
    }

    // --- Score parsing ---
    function parseScore(raw) {
        if (raw === null || raw === undefined) return { skip: true };
        const str = String(raw).trim();
        if (!str) return { skip: true };
        const upper = str.toUpperCase();
        if (upper === 'X') return { skip: true };
        if (upper === 'Y') return { score: -1 };
        const val = parseFloat(str);
        if (Number.isNaN(val)) return { invalid: true, raw: str };
        return { score: val };
    }

    // --- Record builders ---
    function successRecord(student, subject, score, paper_scores) {
        const hasPapers = paper_scores && Object.keys(paper_scores).length > 0;
        return {
            student_id: student.id,
            adm: student.admission_number,
            name: `${student.first_name} ${student.last_name}`,
            subject_id: subject ? subject.id : null,
            subject_name: subject ? subject.name : null,
            score: hasPapers ? null : score,
            paper_scores: hasPapers ? paper_scores : null,
            max_score: null,
            status: 'success'
        };
    }

    function failedRecord(adm, name, error) {
        return {
            student_id: null,
            adm: adm || '---',
            name: name || 'Unknown',
            subject_id: null,
            subject_name: null,
            score: null,
            max_score: 100,
            status: 'failed',
            error: error
        };
    }

    // --- Multi-paper helpers ---
    function getSubjectConfig(subject, subjectConfigs) {
        if (!subjectConfigs || !subject) return null;
        return subjectConfigs[String(subject.id)] || null;
    }

    function buildMultiPaperHeaderVariants(subject, paper, subjectMode) {
        const variants = new Set();
        const sName = normalizeHeader(subject.name || '');
        const pCode = normalizeHeader(paper.paper_code || '');
        const pName = normalizeHeader(paper.paper_name || '');

        const numMatch = (paper.paper_code || '').match(/(\d+)/);
        const num = numMatch ? numMatch[1] : '';

        const bareForms = [];
        if (pCode) bareForms.push(paper.paper_code);
        if (num) {
            bareForms.push('p' + num);
            bareForms.push('pp' + num);
            bareForms.push('paper' + num);
            bareForms.push('paper ' + num);
            bareForms.push('p ' + num);
        }
        if (pName) bareForms.push(paper.paper_name);

        for (const form of bareForms) {
            variants.add(normalizeHeader(form));
            if (sName) {
                variants.add(normalizeHeader(subject.name + ' ' + form));
                variants.add(normalizeHeader(subject.name + '-' + form));
                variants.add(normalizeHeader(subject.name + '_' + form));
            }
        }

        if (sName && pCode) {
            variants.add(normalizeHeader(subject.name + ' ' + paper.paper_code));
            variants.add(normalizeHeader(subject.name + '-' + paper.paper_code));
            variants.add(normalizeHeader(subject.name + '_' + paper.paper_code));
        }
        if (pName) variants.add(pName);

        if (subjectMode === 'single' && pCode) {
            variants.add(pCode);
        }

        return Array.from(variants).filter(Boolean);
    }

    function findMultiPaperColumnIndices(headers, subject, cfg) {
        const indices = {};
        if (!cfg || !cfg.papers_config) return indices;
        for (const paper of cfg.papers_config) {
            const variants = buildMultiPaperHeaderVariants(subject, paper);
            const idx = findBestHeaderIndex(headers, variants);
            if (idx !== -1) indices[paper.paper_code] = idx;
        }
        return indices;
    }

    function mapMultiPaperKey(key, subject, cfg, subjectMode) {
        const h = normalizeHeader(key);
        if (!cfg || !cfg.papers_config) return null;
        for (const paper of cfg.papers_config) {
            const variants = buildMultiPaperHeaderVariants(subject, paper, subjectMode);
            if (variants.includes(h)) return paper.paper_code;
            const codeNorm = normalizeHeader(paper.paper_code || '');
            if (h === codeNorm) return paper.paper_code;
            const nameNorm = normalizeHeader(paper.paper_name || '');
            if (nameNorm && h === nameNorm) return paper.paper_code;
        }
        return null;
    }

    function parseMultiPaperScores(rowOrObj, subject, cfg, headers, subjectMode) {
        if (!cfg || !cfg.papers_config) return { missing: true };
        const paperScores = {};
        let invalid = null;
        if (Array.isArray(rowOrObj) && headers) {
            const paperIndices = findMultiPaperColumnIndices(headers, subject, cfg);
            const codes = Object.keys(paperIndices);
            if (codes.length === 0) return { missing: true };
            for (const code of codes) {
                const idx = paperIndices[code];
                if (idx < 0 || idx >= rowOrObj.length) continue;
                const raw = rowOrObj[idx];
                const parsed = parseScore(raw);
                if (parsed.skip) continue;
                if (parsed.invalid) {
                    invalid = `Invalid score for ${subject.name} ${code}: ${parsed.raw}`;
                    break;
                }
                paperScores[code] = parsed.score;
            }
        } else if (rowOrObj && typeof rowOrObj === 'object' && !Array.isArray(rowOrObj)) {
            let anyCode = false;
            for (const [k, v] of Object.entries(rowOrObj)) {
                const code = mapMultiPaperKey(k, subject, cfg, subjectMode);
                if (!code) continue;
                anyCode = true;
                const parsed = parseScore(v);
                if (parsed.skip) continue;
                if (parsed.invalid) {
                    invalid = `Invalid score for ${subject.name} ${code}: ${parsed.raw}`;
                    break;
                }
                paperScores[code] = parsed.score;
            }
            if (!anyCode) return { missing: true };
        } else {
            return { missing: true };
        }
        if (invalid) return { invalid: invalid };
        if (Object.keys(paperScores).length === 0) return { missing: true };
        return { paper_scores: paperScores };
    }

    // --- CSV / JSON parsing ---
    function findHeaderIndex(headers, keywordPhrases) {
        return findBestHeaderIndex(headers, keywordPhrases);
    }

    function parseCSV(text) {
        const cleaned = String(text).replace(/^\uFEFF/, '').trim();
        const parsed = Papa.parse(cleaned, { skipEmptyLines: true });
        if (!parsed.data || parsed.data.length === 0) return { headers: [], rows: [] };
        const headers = parsed.data[0].map(h => String(h).trim());
        const rows = parsed.data.slice(1);
        return { headers, rows };
    }

    function readFileText(file) {
        return new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = e => resolve(e.target.result);
            reader.onerror = () => reject(new Error('Unable to read file'));
            reader.readAsText(file);
        });
    }

    async function processCSV(headers, rows, lookup, singleSubject, subjectMode, onProgress) {
        const records = [];
        const { students, subjects, subject_configs } = lookup;
        const extraSubjects = lookup.all_subjects || [];
        const allSubjects = subjects.concat(extraSubjects);
        const reportProgress = onProgress || function () {};
        const totalRows = rows.length;

        const idxAdm = findHeaderIndex(headers, ADM_KEYWORD_PHRASES);
        const idxName = findHeaderIndex(headers, NAME_KEYWORD_PHRASES);
        const idxStudentId = findHeaderIndex(headers, STUDENT_ID_KEYWORDS);

        const subjectMap = {};
        const subjectPaperMap = {};
        if (subjectMode === 'all') {
            headers.forEach((h, i) => {
                if (i === idxAdm || i === idxName || i === idxStudentId) return;
                if (isMetadataKey(h)) return;
                const subj = mapHeaderToSubject(h, subjects, extraSubjects);
                if (subj) subjectMap[i] = subj;
            });
            for (const subject of allSubjects) {
                const cfg = getSubjectConfig(subject, subject_configs);
                if (cfg && cfg.is_multi_paper) {
                    subjectPaperMap[String(subject.id)] = findMultiPaperColumnIndices(headers, subject, cfg);
                }
            }
        } else if (subjectMode === 'single' && singleSubject) {
            const cfg = getSubjectConfig(singleSubject, subject_configs);
            if (cfg && cfg.is_multi_paper) {
                subjectPaperMap[String(singleSubject.id)] = findMultiPaperColumnIndices(headers, singleSubject, cfg);
            }
        }

        const allPaperIndices = new Set();
        for (const pmap of Object.values(subjectPaperMap)) {
            for (const idx of Object.values(pmap)) allPaperIndices.add(idx);
        }

        for (let rowIdx = 0; rowIdx < rows.length; rowIdx++) {
            const row = rows[rowIdx];
            const studentId = (idxStudentId !== -1 && idxStudentId < row.length) ? row[idxStudentId] : null;
            const admNo = (idxAdm !== -1 && idxAdm < row.length) ? row[idxAdm] : null;
            const nameVal = (idxName !== -1 && idxName < row.length) ? row[idxName] : null;
            const match = matchStudent(studentId, admNo, nameVal, students);
            if (!match.student) {
                records.push(failedRecord(admNo, nameVal, match.error));
            } else {
                const student = match.student;

                if (subjectMode === 'single') {
                    const cfg = getSubjectConfig(singleSubject, subject_configs);
                    if (cfg && cfg.is_multi_paper) {
                        const res = parseMultiPaperScores(row, singleSubject, cfg, headers, subjectMode);
                        if (res.paper_scores) {
                            const rec = successRecord(student, singleSubject, null, res.paper_scores);
                            rec.max_score = cfg.max_score;
                            records.push(rec);
                        } else if (res.invalid) {
                            records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, res.invalid));
                        } else {
                            records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, `No paper columns found for ${singleSubject.name}`));
                        }
                    } else {
                        let scoreRaw = null;
                        for (let i = 0; i < row.length; i++) {
                            if (i === idxAdm || i === idxName || i === idxStudentId) continue;
                            if (i < headers.length && isMetadataKey(headers[i])) continue;
                            if (allPaperIndices.has(i)) continue;
                            scoreRaw = row[i];
                            break;
                        }
                        const parsed = parseScore(scoreRaw);
                        if (!parsed.skip && !parsed.invalid) {
                            records.push(successRecord(student, singleSubject, parsed.score));
                        } else if (parsed.invalid) {
                            records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, `Invalid score: ${parsed.raw}`));
                        }
                    }
                } else {
                    for (const [sid, paperIdxMap] of Object.entries(subjectPaperMap)) {
                        const subject = allSubjects.find(s => String(s.id) === sid);
                        if (!subject) continue;
                        const cfg = getSubjectConfig(subject, subject_configs);
                        const res = parseMultiPaperScores(row, subject, cfg, headers, subjectMode);
                        if (res.paper_scores) {
                            const rec = successRecord(student, subject, null, res.paper_scores);
                            if (cfg) rec.max_score = cfg.max_score;
                            records.push(rec);
                        } else if (res.invalid) {
                            records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, res.invalid));
                        }
                    }

                    for (let i = 0; i < headers.length; i++) {
                        if (i === idxAdm || i === idxName || i === idxStudentId) continue;
                        if (allPaperIndices.has(i)) continue;
                        if (i >= row.length) continue;
                        const subj = subjectMap[i];
                        if (subj) {
                            const cfg = getSubjectConfig(subj, subject_configs);
                            if (cfg && cfg.is_multi_paper) {
                                const raw = row[i];
                                if (raw !== null && raw !== undefined && String(raw).trim()) {
                                    records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, `This subject is configured for multi-paper mode; upload per-paper columns instead of a single score.`));
                                }
                                continue;
                            }
                            const scoreRaw = row[i];
                            const parsed = parseScore(scoreRaw);
                            if (parsed.skip) continue;
                            if (parsed.invalid) {
                                records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, `Invalid score: ${parsed.raw}`));
                                continue;
                            }
                            records.push(successRecord(student, subj, parsed.score));
                        } else {
                            const val = row[i];
                            if (val !== null && val !== undefined && String(val).trim()) {
                                records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, `Subject not recognized: ${headers[i]}`));
                            }
                        }
                    }
                }
            }

            if ((rowIdx + 1) % BATCH_SIZE === 0 || rowIdx === rows.length - 1) {
                reportProgress(rowIdx + 1, totalRows, 'Matching rows');
                await yieldToMain();
            }
        }

        return records;
    }

    async function processJSON(entries, lookup, singleSubject, subjectMode, onProgress) {
        const records = [];
        const { students, subjects, subject_configs } = lookup;
        const extraSubjects = lookup.all_subjects || [];
        const allSubjects = subjects.concat(extraSubjects);
        const reportProgress = onProgress || function () {};
        const totalEntries = entries.length;

        const multiKeyMap = new Map();
        for (const subject of allSubjects) {
            const cfg = getSubjectConfig(subject, subject_configs);
            if (!cfg || !cfg.is_multi_paper) continue;
            for (const paper of cfg.papers_config) {
                for (const variant of buildMultiPaperHeaderVariants(subject, paper, 'all')) {
                    if (!multiKeyMap.has(variant)) {
                        multiKeyMap.set(variant, { subject, paper });
                    }
                }
            }
        }

        for (let entryIdx = 0; entryIdx < entries.length; entryIdx++) {
            const entry = entries[entryIdx];
            if (typeof entry !== 'object' || entry === null || Array.isArray(entry)) {
                records.push(failedRecord(null, 'Invalid record', 'JSON list must contain objects with student fields.'));
            } else {
                let studentId = null;
                let admNo = null;
                let nameVal = null;
                let bestStudentIdScore = 0;
                let bestAdmScore = 0;
                let bestNameScore = 0;
                for (const [k, v] of Object.entries(entry)) {
                    const h = normalizeHeader(k);
                    if (isMetadataKey(k)) continue;

                    let studentIdScore = 0;
                    let admScore = 0;
                    let nameScore = 0;
                    for (const phrase of STUDENT_ID_KEYWORDS) {
                        studentIdScore = Math.max(studentIdScore, scoreHeaderAgainstPhrase(h, phrase));
                    }
                    for (const phrase of ADM_KEYWORD_PHRASES) {
                        admScore = Math.max(admScore, scoreHeaderAgainstPhrase(h, phrase));
                    }
                    for (const phrase of NAME_KEYWORD_PHRASES) {
                        nameScore = Math.max(nameScore, scoreHeaderAgainstPhrase(h, phrase));
                    }

                    const bestOther = Math.max(admScore, nameScore);
                    if (studentIdScore >= 30 && studentIdScore > bestStudentIdScore && studentIdScore > bestOther) {
                        bestStudentIdScore = studentIdScore;
                        studentId = v;
                    } else if (admScore >= 30 && admScore > bestAdmScore && admScore > nameScore) {
                        bestAdmScore = admScore;
                        admNo = v;
                    } else if (nameScore >= 30 && nameScore > bestNameScore) {
                        bestNameScore = nameScore;
                        nameVal = v;
                    }
                }

                const match = matchStudent(studentId, admNo, nameVal, students);
                if (!match.student) {
                    records.push(failedRecord(admNo, nameVal, match.error));
                } else {
                    const student = match.student;

                    // Nested marks/scores object is common; fall back to flat record if not present.
                    const scoreSource = getScoreSource(entry, subjects);

                    if (subjectMode === 'single') {
                        const cfg = getSubjectConfig(singleSubject, subject_configs);
                        if (cfg && cfg.is_multi_paper) {
                            let res = parseMultiPaperScores(scoreSource, singleSubject, cfg, null, subjectMode);
                            if (!res.paper_scores && !res.invalid) {
                                const nameKey = Object.keys(entry).find(k => normalizeHeader(k) === normalizeHeader(singleSubject.name));
                                const codeKey = singleSubject.code ? Object.keys(entry).find(k => normalizeHeader(k) === normalizeHeader(singleSubject.code)) : null;
                                const containerKey = nameKey || codeKey;
                                if (containerKey && entry[containerKey] && typeof entry[containerKey] === 'object' && !Array.isArray(entry[containerKey])) {
                                    res = parseMultiPaperScores(entry[containerKey], singleSubject, cfg, null, subjectMode);
                                }
                            }
                            if (res.paper_scores) {
                                const rec = successRecord(student, singleSubject, null, res.paper_scores);
                                rec.max_score = cfg.max_score;
                                records.push(rec);
                            } else if (res.invalid) {
                                records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, res.invalid));
                            } else {
                                records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, `No paper columns found for ${singleSubject.name}`));
                            }
                        } else {
                            let scoreRaw = null;
                            const scoreKey = findScoreKey(scoreSource);
                            if (scoreKey) {
                                scoreRaw = scoreSource[scoreKey];
                            } else if (singleSubject) {
                                const nameKey = Object.keys(scoreSource).find(k => normalizeHeader(k) === normalizeHeader(singleSubject.name));
                                const codeKey = singleSubject.code ? Object.keys(scoreSource).find(k => normalizeHeader(k) === normalizeHeader(singleSubject.code)) : null;
                                if (nameKey) scoreRaw = scoreSource[nameKey];
                                else if (codeKey) scoreRaw = scoreSource[codeKey];
                            }
                            if (scoreRaw === null || scoreRaw === undefined) {
                                // Single-subject mode: any scalar that maps to the chosen
                                // subject — or just the first scalar that isn't an
                                // identifier/metadata field — is the score.
                                const mappedKey = Object.keys(scoreSource).find(k => {
                                    const s = mapHeaderToSubject(k, subjects, extraSubjects);
                                    return s && String(s.id) === String(singleSubject.id);
                                });
                                const scalarKey = Object.keys(scoreSource).find(k => {
                                    if (isIdentifierKey(k) || isMetadataKey(k)) return false;
                                    const v = scoreSource[k];
                                    return v !== null && v !== undefined && typeof v !== 'object';
                                });
                                // Last resort: "total"/"average"-style keys are metadata
                                // but in single-subject mode they're probably the score.
                                const anyScalarKey = Object.keys(scoreSource).find(k => {
                                    if (isIdentifierKey(k)) return false;
                                    const v = scoreSource[k];
                                    return v !== null && v !== undefined && typeof v !== 'object';
                                });
                                const fallbackKey = mappedKey || scalarKey || anyScalarKey;
                                if (fallbackKey) scoreRaw = scoreSource[fallbackKey];
                            }
                            const parsed = parseScore(scoreRaw);
                            if (!parsed.skip && !parsed.invalid) {
                                records.push(successRecord(student, singleSubject, parsed.score));
                            } else if (parsed.invalid) {
                                records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, `Invalid score: ${parsed.raw}`));
                            } else if (scoreRaw === null || scoreRaw === undefined) {
                                records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, `No score value found for ${singleSubject.name}`));
                            }
                        }
                    } else {
                        // "Long" format produced by some AIs: one row per subject with the
                        // subject name in a "subject" column and the score in a score column.
                        const subjectNameKey = findSubjectNameKey(scoreSource);
                        if (subjectNameKey) {
                            const rawName = scoreSource[subjectNameKey];
                            const namedSubj = mapHeaderToSubject(rawName, subjects, extraSubjects);
                            if (!namedSubj) {
                                records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, `Subject not recognized: ${rawName}`));
                            } else {
                                const namedCfg = getSubjectConfig(namedSubj, subject_configs);
                                const restObj = {};
                                const extraSubjectCols = [];
                                for (const [k2, v2] of Object.entries(scoreSource)) {
                                    if (k2 === subjectNameKey || isIdentifierKey(k2) || isMetadataKey(k2)) continue;
                                    const otherSubj = mapHeaderToSubject(k2, subjects, extraSubjects);
                                    if (otherSubj && String(otherSubj.id) !== String(namedSubj.id)) {
                                        extraSubjectCols.push([k2, otherSubj, v2]);
                                    } else {
                                        restObj[k2] = v2;
                                    }
                                }
                                if (namedCfg && namedCfg.is_multi_paper) {
                                    const res = parseMultiPaperScores(restObj, namedSubj, namedCfg, null, subjectMode);
                                    if (res.paper_scores) {
                                        const rec = successRecord(student, namedSubj, null, res.paper_scores);
                                        rec.max_score = namedCfg.max_score;
                                        records.push(rec);
                                    } else if (res.invalid) {
                                        records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, res.invalid));
                                    }
                                } else {
                                    const scoreKey = findScoreKey(restObj) || Object.keys(restObj)[0];
                                    const parsed = parseScore(scoreKey ? restObj[scoreKey] : null);
                                    if (!parsed.skip && !parsed.invalid) {
                                        records.push(successRecord(student, namedSubj, parsed.score));
                                    } else if (parsed.invalid) {
                                        records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, `Invalid score: ${parsed.raw}`));
                                    }
                                }
                                // Any extra keys that are themselves subject columns still get recorded.
                                for (const [k2, otherSubj, v2] of extraSubjectCols) {
                                    const cfg2 = getSubjectConfig(otherSubj, subject_configs);
                                    if (cfg2 && cfg2.is_multi_paper) {
                                        if (v2 && typeof v2 === 'object' && !Array.isArray(v2)) {
                                            const res2 = parseMultiPaperScores(v2, otherSubj, cfg2, null, subjectMode);
                                            if (res2.paper_scores) {
                                                const rec2 = successRecord(student, otherSubj, null, res2.paper_scores);
                                                rec2.max_score = cfg2.max_score;
                                                records.push(rec2);
                                            } else if (res2.invalid) {
                                                records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, res2.invalid));
                                            }
                                        }
                                        continue;
                                    }
                                    const parsed2 = parseScore(v2);
                                    if (!parsed2.skip && !parsed2.invalid) {
                                        records.push(successRecord(student, otherSubj, parsed2.score));
                                    } else if (parsed2.invalid) {
                                        records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, `Invalid score: ${parsed2.raw}`));
                                    }
                                }
                            }
                            continue;
                        }

                        const subjectPaperGroups = {};
                        for (const [k, v] of Object.entries(scoreSource)) {
                            if (isIdentifierKey(k) || isMetadataKey(k)) continue;
                            const h = normalizeHeader(k);
                            const multiMatch = multiKeyMap.get(h);
                            if (multiMatch) {
                                const { subject, paper } = multiMatch;
                                if (v !== null && v !== undefined && String(v).trim() !== '') {
                                    if (!subjectPaperGroups[subject.id]) {
                                        const gcfg = getSubjectConfig(subject, subject_configs);
                                        subjectPaperGroups[subject.id] = { subject, cfg: gcfg, paper_scores: {} };
                                    }
                                    const parsed = parseScore(v);
                                    if (parsed.skip) continue;
                                    if (parsed.invalid) {
                                        records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, `Invalid score for ${subject.name} ${paper.paper_code}: ${parsed.raw}`));
                                        subjectPaperGroups[subject.id] = null;
                                        continue;
                                    }
                                    subjectPaperGroups[subject.id].paper_scores[paper.paper_code] = parsed.score;
                                }
                                continue;
                            }

                            const subject = mapHeaderToSubject(k, subjects, extraSubjects);
                            if (subject) {
                                const cfg = getSubjectConfig(subject, subject_configs);
                                if (cfg && cfg.is_multi_paper) {
                                    if (typeof v === 'number' || (typeof v === 'string' && String(v).trim() && !isNaN(parseFloat(v)))) {
                                        records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, `This subject is configured for multi-paper mode; upload per-paper columns instead of a single score.`));
                                    } else if (v && typeof v === 'object' && !Array.isArray(v)) {
                                        const res = parseMultiPaperScores(v, subject, cfg, null, subjectMode);
                                        if (res.paper_scores) {
                                            const rec = successRecord(student, subject, null, res.paper_scores);
                                            if (cfg) rec.max_score = cfg.max_score;
                                            records.push(rec);
                                        } else if (res.invalid) {
                                            records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, res.invalid));
                                        }
                                    }
                                    continue;
                                }
                                const parsed = parseScore(v);
                                if (parsed.skip) continue;
                                if (parsed.invalid) {
                                    records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, `Invalid score: ${parsed.raw}`));
                                    continue;
                                }
                                records.push(successRecord(student, subject, parsed.score));
                            } else {
                                if (v !== null && v !== undefined && String(v).trim()) {
                                    records.push(failedRecord(student.admission_number, `${student.first_name} ${student.last_name}`, `Subject not recognized: ${k}`));
                                }
                            }
                        }

                        for (const [sid, group] of Object.entries(subjectPaperGroups)) {
                            if (!group) continue;
                            if (Object.keys(group.paper_scores).length === 0) continue;
                            const rec = successRecord(student, group.subject, null, group.paper_scores);
                            if (group.cfg) rec.max_score = group.cfg.max_score;
                            records.push(rec);
                        }
                    }
                }
            }

            if ((entryIdx + 1) % BATCH_SIZE === 0 || entryIdx === entries.length - 1) {
                reportProgress(entryIdx + 1, totalEntries, 'Matching students');
                await yieldToMain();
            }
        }

        return records;
    }

    function setSubmitLoading(loading) {
        if (!submitBtn) return;
        submitBtn.disabled = loading;
        submitBtn.textContent = loading ? 'Matching...' : 'Process Upload';
    }

    async function handleSubmit(e) {
        e.preventDefault();

        const streamId = streamSelect ? streamSelect.value : '';
        const assessmentId = assessmentSelect ? assessmentSelect.value : '';
        const subjectMode = getSelectedSubjectMode();
        const singleSubjectId = singleSubjectSelect ? singleSubjectSelect.value : '';

        if (!streamId || !assessmentId) {
            alert('Please select a class (stream or whole grade) and an assessment.');
            return;
        }
        if (subjectMode === 'single' && !singleSubjectId) {
            alert('Please select a target subject for single-subject mode.');
            return;
        }

        const file = fileInput ? fileInput.files[0] : null;
        const paste = pasteData ? pasteData.value.trim() : '';
        if (!file && !paste) {
            alert('Please upload a file or paste CSV/JSON data.');
            return;
        }
        if (file && file.size > 5 * 1024 * 1024) {
            alert('File is too large. Maximum size is 5MB.');
            return;
        }

        let content;
        try {
            content = file ? await readFileText(file) : paste;
        } catch (err) {
            alert(err.message);
            return;
        }

        // Parse content as JSON. It may be a flat list or a wrapper
        // object with a "students"/"records"/"data" array.
        let entries = null;
        let csv = null;

        function extractJsonEntries(text) {
            const jsonText = extractJsonFromText(text);
            if (!jsonText) return null;
            try {
                const parsed = JSON.parse(jsonText);
                if (Array.isArray(parsed)) return parsed;
                if (parsed && typeof parsed === 'object') {
                    const list = parsed.students || parsed.records || parsed.data || parsed.marks || parsed.items;
                    if (Array.isArray(list)) return list;
                }
                return null;
            } catch (err) {
                return null;
            }
        }

        entries = extractJsonEntries(content);
        if (!entries) {
            alert('Please provide JSON: a list of student records or an object with a "students" array. CSV is no longer supported.');
            return;
        }

        setSubmitLoading(true);
        const totalItems = entries ? entries.length : (csv ? csv.rows.length : 0);
        const progressLabel = entries ? 'Matching students' : 'Matching rows';
        setProgressVisible(true);
        updateProgress(0, totalItems, progressLabel);

        let lookup;
        try {
            lookup = await fetchLookupData(streamId, assessmentId);
        } catch (err) {
            alert(err.message);
            setSubmitLoading(false);
            setProgressVisible(false);
            return;
        }

        const singleSubject = subjectMode === 'single'
            ? lookup.subjects.find(s => String(s.id) === singleSubjectId)
            : null;
        if (subjectMode === 'single' && !singleSubject) {
            alert('Selected subject could not be found. Please refresh and try again.');
            setSubmitLoading(false);
            return;
        }

        const onProgress = (processed, total, label) => {
            updateProgress(processed, total, label);
        };

        let records;
        try {
            if (entries !== null) {
                records = await processJSON(entries, lookup, singleSubject, subjectMode, onProgress);
            } else {
                records = await processCSV(csv.headers, csv.rows, lookup, singleSubject, subjectMode, onProgress);
            }
        } catch (err) {
            alert('Processing failed: ' + err.message);
            setSubmitLoading(false);
            setProgressVisible(false);
            return;
        }

        if (!records.length) {
            alert('No records could be matched. Please check the upload format and the selected stream/assessment.');
            setSubmitLoading(false);
            setProgressVisible(false);
            return;
        }

        // Build the payload the server will render into bulk_upload_confirm.html
        const isGradePick = String(streamId).startsWith('grade:');
        const payload = {
            records: records,
            assessment_id: assessmentId,
            stream_id: isGradePick ? '' : streamId,
            grade_id: isGradePick ? streamId.slice(6) : '',
            subject_mode: subjectMode,
            single_subject_id: singleSubjectId || null
        };

        // Ensure file/paste fields are not submitted; add records payload
        if (fileInput) fileInput.disabled = true;
        if (pasteData) pasteData.disabled = true;

        let recordsInput = form.querySelector('textarea[name="records"]');
        if (!recordsInput) {
            recordsInput = document.createElement('textarea');
            recordsInput.name = 'records';
            recordsInput.classList.add('hidden');
            recordsInput.style.display = 'none';
            form.appendChild(recordsInput);
        }
        recordsInput.value = JSON.stringify(payload);

        updateProgress(totalItems, totalItems, 'Matching complete');
        const successCount = records.filter(r => r.status === 'success').length;
        const failedCount = records.length - successCount;
        const matchedStudents = new Set(records.map(r => r.student_id).filter(Boolean)).size;
        if (progressText) {
            progressText.textContent = `Matched ${matchedStudents} students (${successCount} marks, ${failedCount} issues). Submitting for review…`;
        }
        await yieldToMain();
        form.submit();
    }

    // Existing UI helper hooks
    if (streamSelect) streamSelect.addEventListener('change', maybePrefetchLookup);
    if (assessmentSelect) assessmentSelect.addEventListener('change', maybePrefetchLookup);
    if (form) form.addEventListener('submit', handleSubmit);

    // Prefetch if the form was pre-filled via query params
    maybePrefetchLookup();

    // Expose helpers so the scan-marks flow can reuse the same fuzzy matching logic
    window.MarksMatcher = {
        normalizeName,
        namesMatch,
        matchStudent,
        parseScore,
        similarityRatio,
        lcsLength,
        fetchLookupData
    };
})();
