"""Documentation / tutorial content for the public docs section.

Articles are data, not templates. Each entry:

    {
        'slug': 'finance',
        'title': '...',
        'description': '...',          # index card + meta description
        'category': 'Operations',      # grouping on /docs/
        'minutes': 6,
        'updated': 'Nov 2026',         # optional, defaults in template
        'body': [ ...blocks... ],
    }

Body blocks (one key per dict):

    {'h2': 'Section heading'}          {'h3': 'Sub heading'}
    {'p': 'Paragraph — HTML allowed'}
    {'ul': ['item', ...]}              {'ol': ['step', ...]}
    {'img': 'finance/dashboard',       # -> static 'docs/finance/dashboard.webp'
     'caption': '…', 'alt': '…'}
    {'callout': 'Note text'} or {'callout': ('Title', 'text')}
    {'video': 'recording.mp4', 'caption': '…'}   # -> static 'docs/recording.mp4'

An article may instead set 'template': 'portal/docs/xxx.html' to keep a
fully custom page (the three original articles do).

Screenshots come from scripts/capture_docs_screenshots.py driven by
scripts/docs_manifest.py — keep shot names in sync with 'img' blocks.
"""

GETTING_STARTED = {
    'slug': 'getting-started',
    'title': 'Getting started with Mwalimu Ease',
    'description': 'Register your school, complete the setup wizard, and add your first classes, students and teachers — the 15-minute path.',
    'category': 'Getting started',
    'minutes': 8,
    'template': 'portal/docs/getting_started.html',
}

ASSESSMENTS_REPORTS = {
    'slug': 'assessments-and-report-cards',
    'title': 'Assessments & report cards',
    'description': 'Set up term assessments, enter marks (or bulk-upload them), track completion and generate CBC-aligned report cards.',
    'category': 'Academics',
    'minutes': 7,
    'template': 'portal/docs/assessments.html',
}

REPORTS_ANALYTICS = {
    'slug': 'reports-and-analytics',
    'title': 'Reports & analytics',
    'description': 'The full Reports hub — branded report cards, broadsheets, rankings, progress reports, transcripts and newsletters.',
    'category': 'Academics',
    'minutes': 10,
    'template': 'portal/docs/reports.html',
}

DOCS_ARTICLES = [
    GETTING_STARTED,
    ASSESSMENTS_REPORTS,
    REPORTS_ANALYTICS,

    # ------------------------------------------------------------------
    {
        'slug': 'academics-setup',
        'title': 'Subjects, pathways & academic calendar',
        'description': 'Configure subjects, CBC pathways and elective groups, set assessment windows, academic terms and the school calendar.',
        'category': 'Academics',
        'minutes': 7,
        'body': [
            {'p': 'Everything academic hangs off this configuration: the subjects you offer, the pathways senior-school students follow, the terms the year is split into, and the assessment windows teachers enter marks against. Set it up once — review it at the start of each year.'},
            {'h2': '1. Subjects'},
            {'p': 'Open <strong>Academics → Subjects</strong>. Subjects autosave as you type and can be tagged to grades — only tagged subjects appear in marks entry, timetabling and report cards for that grade.'},
            {'img': 'academics/subjects', 'alt': 'The subjects configuration page', 'caption': 'Subjects — add, grade-tag and autosave from one screen.'},
            {'h2': '2. Pathways and elective groups (senior school)'},
            {'p': 'Senior school students choose a CBC pathway (e.g. STEM, Social Sciences, Arts & Sports). Define the pathways your school offers under <strong>Academics → Pathway Selector</strong>, then map each pathway to its subjects.'},
            {'img': 'academics/pathways', 'alt': 'The senior school pathway selector', 'caption': 'Pick the pathways your school offers — each maps to a subject set.'},
            {'p': '<strong>Elective groups</strong> handle subjects students pick between (e.g. Computer Studies vs Agriculture). The suggest tool groups electives automatically so the timetable generator can run them in parallel.'},
            {'img': 'academics/electives', 'alt': 'Elective groups configuration', 'caption': 'Elective groups let parallel subjects share one timetable slot.'},
            {'h2': '3. Terms, assessments and the calendar'},
            {'p': '<strong>Academics → Terms</strong> holds the year\u2019s term dates; <strong>Assessments</strong> defines the exam windows (Opener, Mid-term, End-term…) with their marks-entry deadlines — deadlines drive the automated teacher reminders.'},
            {'img': 'academics/assessments', 'alt': 'Assessment settings showing term assessment windows', 'caption': 'Assessment windows per term, each with a marks deadline.'},
            {'p': 'The <strong>school calendar</strong> records events, holidays and exam weeks. It feeds the dashboard widgets and can be exported for printing.'},
            {'img': 'academics/calendar', 'alt': 'The academic calendar', 'caption': 'Calendar — holidays, events and exam weeks in one view.'},
            {'h2': '4. Exam scheduling and final analysis'},
            {'p': '<strong>Assessments → Schedule</strong> builds the exam timetable (papers against days and rooms, with duty rosters). After marking, <strong>Final Analysis</strong> aggregates results per batch — upload scanned mark sheets for slip generation.'},
            {'img': 'academics/schedule', 'alt': 'The assessment schedule list', 'caption': 'Exam schedules per assessment — generate, publish and print duty rosters.'},
            {'callout': ('Tip', 'Keep grade names canonical — <code>Grade 7</code>, <code>Form 3</code>. Learning-stage detection (Primary / JS / Senior) depends on the name and drives pathways, assessments and report cards.')},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'exam-portal',
        'title': 'Assessment portal — papers, e-exams & marking',
        'description': 'Build question banks, compose branded papers, run secure learner e-exams, mark and release results with analytics.',
        'category': 'Assessment portal',
        'minutes': 9,
        'body': [
            {'p': 'The assessment portal covers the full exam lifecycle: a reusable question bank, a paper composer with branded PDF/Word output, a secure learner exam engine, marking queues and class analytics.'},
            {'h2': '1. The question bank'},
            {'p': 'Under <strong>Assessments → Library → Questions</strong>, bank items by subject, grade, strand, topic and difficulty. Types: MCQ, true/false, matching, short answer, structured and essay. Questions with no school are the centrally curated library — usable everywhere, read-only.'},
            {'img': 'exam/questions', 'alt': 'The question bank listing', 'caption': 'The question bank — filter by subject, grade, strand or difficulty.'},
            {'img': 'exam/question_new', 'alt': 'Creating a new question', 'caption': 'Add a question — type selector, options and mark allocation.'},
            {'h2': '2. Compose a paper'},
            {'p': '<strong>Papers → New</strong> creates a DRAFT. Add sections, place questions, set marks. The paper code generates automatically (<code>ME-ENG-G7-T1-V1</code>). Draft → In review → Published → Closed is the lifecycle; only drafts and in-review papers are editable.'},
            {'img': 'exam/papers', 'alt': 'The papers list in the assessment library', 'caption': 'Papers move through draft, review, publish and close states.'},
            {'p': 'Download the paper and marking scheme (<code>-MS</code> code) as PDF or Word, colour or grayscale. Scheme downloads carry a licence watermark traceable under <strong>Downloads</strong>; every file carries a QR code linking to the public verification page.'},
            {'img': 'exam/downloads', 'alt': 'The downloads log with watermark IDs', 'caption': 'Every branded download is logged with a traceable watermark ID.'},
            {'h2': '3. Assign and run the e-exam'},
            {'p': 'Publishing a paper to a stream creates an <strong>assignment</strong> with an open/close window, attempt limit and shuffle flags. Learners sign in at <code>/assessments/exam/</code> with school code + admission number + PIN — generate and print PINs under <strong>PINs</strong>.'},
            {'img': 'exam/pins', 'alt': 'The learner PIN management page', 'caption': 'Generate learner PINs once — print slips for distribution.'},
            {'p': 'Attempts have a server-fixed deadline; answers autosave about every 30 seconds, and shuffled option order is mapped back server-side so marking is always against the original options.'},
            {'h2': '4. Marking, analytics and release'},
            {'p': 'Objective items (MCQ, true/false, matching, short answer) mark automatically on submit. Structured and essay items land in the <strong>marking queue</strong>. Releasing an attempt makes scores and feedback visible to the learner.'},
            {'img': 'exam/marking', 'alt': 'The marking queue', 'caption': 'The marking queue — assignments awaiting human marking.'},
            {'p': 'Each assignment has an <strong>analytics</strong> page: mean/median, CBC performance levels (EE/ME/AE/BE), ranking and per-item analysis with MCQ distractor counts. Export pushes scores into the report-card marks register.'},
            {'callout': ('Moderation', 'Teachers submit papers for review; only moderators and admins can publish. Grant publish rights under <strong>Assessments → Moderators</strong>.')},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'exam-links',
        'title': 'Exam links — run an exam without a paper',
        'description': 'Create a secret link + PINs for any published paper or an uploaded file. Learners sit the exam from any device.',
        'category': 'Assessment portal',
        'minutes': 6,
        'body': [
            {'p': 'Exam links are the fastest way to run a test: pick a published paper — or upload a PDF/Word/image — choose streams and a window, and Mwalimu Ease generates a secret link plus printable learner PINs.'},
            {'h2': '1. Create the link'},
            {'p': 'Open <strong>Assessments → Links → New</strong>. Choose a published paper or upload a file. For uploads, pick the answer mode: <strong>answer sheet</strong> (numbered boxes) or <strong>photo upload</strong> (learners photograph their work).'},
            {'img': 'links/new', 'alt': 'Creating a new exam link', 'caption': 'One form: paper or file, streams, window, duration and flags.'},
            {'p': 'Flags worth knowing: <em>shuffle questions</em>, <em>allow late join</em>, and <em>hide results</em>. With hide-results off and a fully objective paper, results release automatically when the attempt is marked.'},
            {'h2': '2. Distribute PINs'},
            {'p': 'Each link gets a batch of 6-digit learner PINs, shown once and printable as slips. Learners open <code>/exam/&lt;token&gt;/</code>, enter their PIN, read the briefing and sit the exam in the same engine as portal exams.'},
            {'img': 'links/detail', 'alt': 'Exam link detail with PIN slips', 'caption': 'The link detail page — PIN slips, pause/resume and close controls.'},
            {'h2': '3. Monitor and close'},
            {'p': 'The detail page shows sittings in progress. <strong>Pause</strong> suspends new joins, <strong>close</strong> auto-submits open sittings. Reusing a PIN on a second device flags the attempt for review.'},
            {'callout': ('Tip', 'Exam links are ideal for contests and one-off quizzes — no need to compose a paper first.')},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'students-and-admissions',
        'title': 'Students, admissions & clearance',
        'description': 'Enrol learners one-by-one or in bulk, print ID cards, run promotions, manage admissions and leaving clearance.',
        'category': 'People',
        'minutes': 8,
        'body': [
            {'h2': '1. The student register'},
            {'p': '<strong>Students</strong> is the master register — filter by grade and stream, search by name or admission number, and open any learner for their full profile (academics, fees, health, pathway).'},
            {'img': 'students/list', 'alt': 'The student register', 'caption': 'The register — filter, search and open any student profile.'},
            {'p': 'Add learners individually via <strong>Add Student</strong>, upload an Excel register via <strong>Bulk Upload</strong> (download the template first), or scan a paper register with the AI <strong>scan-register</strong> tool.'},
            {'img': 'students/bulk', 'alt': 'The bulk upload screen', 'caption': 'Bulk upload — template in, flagged review, learners enrolled.'},
            {'h2': '2. ID cards and the printable register'},
            {'p': '<strong>ID Cards</strong> generates printable student cards with photos and QR verification; <strong>registry print/Excel</strong> exports the class register for files and meetings.'},
            {'img': 'students/idcards', 'alt': 'Student ID card generation', 'caption': 'Print-ready ID cards per class with verification QRs.'},
            {'h2': '3. Promotions and alumni'},
            {'p': 'At year end, <strong>Promotions</strong> runs a two-step wizard: each class gets a destination (next stream, keep here, or graduate to alumni). Conflicts with unmoved students offer merge/cancel options, and the whole run is reversible.'},
            {'img': 'students/promote', 'alt': 'The promotion wizard', 'caption': 'Promotion wizard — per-class destinations, fully reversible.'},
            {'h2': '4. Admissions'},
            {'p': 'The <strong>Admissions</strong> pipeline tracks applicants from application to admission letter. Bulk-upload applicant lists, then admit — which converts them into enrolled students in a stream. Full walkthrough: <a href="/docs/admissions/">Admissions tutorial</a>.'},
            {'img': 'students/admissions', 'alt': 'The admissions dashboard', 'caption': 'Admissions — applicants through to admission letters and enrolment.'},
            {'h2': '5. Clearance'},
            {'p': 'When a learner leaves, <strong>Clearance</strong> runs the multi-department checklist (library books, fees, games kit…). The worklist shows who is clear; print the clearance list or export it.'},
            {'img': 'students/clearance', 'alt': 'The clearance dashboard', 'caption': 'Clearance — departmental sign-off before a student exits.'},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'admissions',
        'title': 'Admissions — enquiries, applications & admit-to-register',
        'description': 'Log enquiries and form fees, capture applications singly or by bulk JSON upload, move applicants from approval to offer, print admission letters and admit them into the student register.',
        'category': 'People',
        'minutes': 7,
        'body': [
            {'p': 'The admission portal tracks every prospective learner from the first phone call to a real student record: enquiries, applications, decisions, documents, the admission letter and finally the one-way <strong>Admit &amp; transfer</strong> into the register. Open it from <strong>People → Students → Admissions</strong> (<code>/admissions/</code>) — the menu link is shown to admins.'},
            {'img': 'students/admissions', 'alt': 'The admissions dashboard', 'caption': 'The dashboard — enquiries, applications, offers, admissions and form fees at a glance.'},
            {'h2': '1. Record enquiries and form fees'},
            {'p': 'Walk-in and phone enquiries go in the <strong>New enquiry</strong> card on the dashboard: learner name, Parent/Guardian, phone, <em>Grade sought</em> and the <em>Form fee (KES)</em> collected. The KPI strip totals <strong>Enquiries</strong>, <strong>Applications</strong>, <strong>Offered</strong>, <strong>Admitted</strong> and <strong>Form fees (KES)</strong>.'},
            {'p': 'When the family returns with the filled form, click <strong>Take admission</strong> on the enquiry row — the application form opens pre-filled with the learner’s first name and guardian details, and saving it marks the enquiry <em>Applied</em>.'},
            {'h2': '2. Capture an application'},
            {'p': '<strong>New application</strong> (<code>/admissions/new/</code>) is a single form. Required: first and last name, gender, Parent/Guardian name and phone, and <em>Grade sought</em>. Optional: date of birth, guardian email, <em>Sibling admission no.</em>, stream, photo and notes.'},
            {'p': 'The <strong>Stream</strong> list only shows streams of the grade you picked, and the server rejects a stream that does not belong to the chosen grade — so applicants can never be filed into the wrong class.'},
            {'callout': ('Duplicates', 'Two applications with the same name, date of birth and guardian phone are tagged <em>possible duplicate</em> in the Applications list — check before approving either.')},
            {'h2': '3. Bulk upload applications (JSON)'},
            {'p': 'For a full intake list, use <strong>Bulk JSON upload</strong> on the dashboard (<code>/admissions/bulk-upload/</code>, ADMIN only). It is a three-step flow — nothing is saved until you confirm:'},
            {'ol': [
                '<strong>Paste JSON</strong> — copy the JSON template shown on the page (it uses your real grade and stream names) or have your notes/AI app produce the same shape: a list of applicants, or an object with an <code>"applications"</code> list.',
                '<strong>Verify rows</strong> — every row is checked against your grades, streams and existing applications. The summary shows <em>Valid rows</em>, <em>Already exist</em> and <em>Errors — skipped</em>, with the reason on each failing row.',
                '<strong>Confirm import</strong> — valid rows are created; rows with errors or that already exist are skipped automatically.',
            ]},
            {'p': 'Required fields per applicant: <code>first_name</code>, <code>last_name</code>, <code>guardian_name</code>, <code>guardian_phone</code>, <code>grade_sought</code> (exact grade name from class setup) and <code>gender</code> (M/F). Optional: <code>stream_sought</code>, <code>date_of_birth</code> (YYYY-MM-DD), <code>guardian_email</code>, <code>sibling_admission_no</code>, <code>notes</code> and <code>status</code> (defaults to New).'},
            {'h2': '4. Decide: approve, offer, accept'},
            {'p': 'Open any application to see its details, documents and decision log. The <strong>Status</strong> buttons follow the pipeline:'},
            {'ul': [
                '<strong>New / Applied</strong> → <em>Approve</em> or <em>Decline</em>.',
                '<strong>Approved</strong> → <em>Offer place</em>, <em>Waiting list</em> or <em>Decline</em>.',
                '<strong>Offered</strong> → <em>Mark accepted</em> once the family confirms, or <em>Decline</em>.',
                '<em>Withdraw</em> is available at any stage before admission.',
            ]},
            {'p': 'Every click is written to the <strong>Decision log</strong> with who decided and when. Under <strong>Documents</strong>, upload the birth certificate, previous report or transfer letter and tick each one as verified.'},
            {'h2': '5. Admission letter and admit to register'},
            {'p': '<strong>Admission letter PDF</strong> prints a one-page branded letter on your school letterhead with a reference number (<code>ADM/2026/0042</code>), the grade and stream offered, the reporting date (the start date of the active term), and the head\u2019s signature and school stamp from Report Branding, with your school logo printed as a faint watermark behind the text. If fee structures are set up for the grade sought under <strong>Finance</strong>, a <em>Fee schedule</em> table with each fee item and the total in KES is printed on the letter too.'},
            {'p': '<strong>Blank letter</strong>, next to it, prints the same letterhead with blank lines for the parent, learner, class, year and reporting date. Use it for walk-in families you want to fill in by hand.'},
            {'callout': ('Pro download', 'The admission letter is a school-wide PDF, so it needs the school on Pro. On a free account the button opens <em>This download needs Pro</em> — use <strong>Upgrade whole school</strong>; paying KES 110 per learner does not unlock it, because applicants are not yet in the register. Everything else on this page stays free.')},
            {'p': 'When an applicant is <strong>Accepted</strong>, the <strong>Admit &amp; transfer</strong> button appears. It creates the student in the register with a new admission number (<code>ADM/&lt;year&gt;/&lt;serial&gt;</code>) in the grade and stream sought (or the grade\u2019s first stream), and marks the application <em>Admitted</em>. The transfer is one-way and can only happen once per application.'},
            {'callout': ('After admitting', 'The new student record carries name, gender, grade and stream. The guardian phone from the application is not copied, so open the student from <strong>Students</strong> and fill <em>Parent/Guardian Phone (Optional)</em> (used for SMS/WhatsApp results alerts), plus date of birth, photo and guardian links, then bill the term fees from <strong>Finance</strong>.')},
            {'h2': '6. Class capacity'},
            {'p': 'The <strong>Capacity (seats per class)</strong> table lists every grade and stream with the number of learners currently enrolled. Where a seat limit is configured it also shows free seats, editable in place — click <strong>Save seats</strong> to update.'},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'teachers-and-staff',
        'title': 'Teachers & support staff',
        'description': 'Add teachers (singly or AI bulk upload), assign classes and subjects, manage signatures, and run the support-staff directory.',
        'category': 'People',
        'minutes': 7,
        'body': [
            {'h2': '1. Teachers'},
            {'p': '<strong>Teachers → Add</strong> creates a login for the teacher portal. <strong>Bulk Upload (AI)</strong> reads a spreadsheet or document and maps columns automatically — review flagged rows before confirming.'},
            {'img': 'teachers/list', 'alt': 'The teachers list', 'caption': 'Teachers — logins, subjects and class allocations in one list.'},
            {'p': '<strong>Class teachers</strong> own a stream (attendance, class finance view); <strong>subject teachers</strong> feed marks entry and the timetable. Both are assigned under the Reports area — subject teachers can be bulk-uploaded too.'},
            {'img': 'teachers/subject_teachers', 'alt': 'Subject teacher assignments', 'caption': 'Subject-teacher assignments drive marks entry and timetabling.'},
            {'h2': '2. Signatures and password resets'},
            {'p': '<strong>Teacher Signatures</strong> stores scanned signatures used on report cards and official printouts. <strong>Password Resets</strong> is an approval queue — teachers request a reset, an admin approves, and the new credential is issued.'},
            {'img': 'teachers/signatures', 'alt': 'Teacher signature management', 'caption': 'Signatures land on report cards and certificates automatically.'},
            {'h2': '3. Support staff'},
            {'p': 'Non-teaching staff (bursar, cook, driver, security…) live under <strong>Support Staff</strong> — a directory with bulk upload, plus <strong>Announcements</strong> and <strong>Messages</strong> for reaching the whole team.'},
            {'img': 'staff/list', 'alt': 'The support staff directory', 'caption': 'The staff directory — roles, contacts and bulk tools.'},
            {'img': 'staff/messages', 'alt': 'Staff messaging', 'caption': 'Broadcast announcements or message staff directly.'},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'parents',
        'title': 'Parents & guardians',
        'description': 'Link guardians to learners, issue access codes, and what parents see in their portal — fees, results and notices.',
        'category': 'People',
        'minutes': 5,
        'body': [
            {'h2': '1. Linking parents'},
            {'p': 'The <strong>Parents</strong> register lists guardians and the learners linked to them. A guardian can be linked to several children — one login follows them all.'},
            {'img': 'parents/list', 'alt': 'The parents register', 'caption': 'Guardians and their linked learners.'},
            {'h2': '2. Activation'},
            {'p': 'Parents activate at <code>/parent/activate/</code> with the access details you share. Once activated they sign in via the parent login on the main sign-in page.'},
            {'img': 'parents/activate', 'alt': 'The parent activation page', 'caption': 'Parent activation — access code in, portal unlocked.'},
            {'h2': '3. What parents see'},
            {'p': 'The parent dashboard shows each child\u2019s fee balance and payments, assessment results and report cards, and school notices. Parents get notified automatically when exam papers are assigned and when results are released.'},
            {'img': 'parents/dashboard', 'alt': 'The parent dashboard', 'caption': 'The parent portal — balances, results and notices per child.'},
            {'callout': ('Tip', 'Guardian phone numbers double as a finance search key — recording a payment by phone number finds the right family instantly.')},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'finance',
        'title': 'Finance — fees, payments & the ledger',
        'description': 'Fee structures, bulk billing, search-first payment recording, receipts, expenses, transport routes and the student ledger.',
        'category': 'Operations',
        'minutes': 9,
        'body': [
            {'p': 'Every student has a single running <strong>ledger</strong> — charges, payments, waivers, credits and fines all post to it, so the balance you see anywhere is always the same number.'},
            {'h2': '1. Fee categories and structures'},
            {'p': 'Define fee items under <strong>Finance → Categories</strong> (tuition, transport, lunch…), then build a <strong>fee structure</strong> per grade per term. <strong>Assign in bulk</strong> bills a whole class in one action — each learner gets a CHARGE entry on their ledger.'},
            {'img': 'finance/structure', 'alt': 'Fee structure setup', 'caption': 'Fee structures per grade and term; assign in bulk to bill a class.'},
            {'h2': '2. Recording payments'},
            {'p': '<strong>Record Payment</strong> is search-first: type an admission number, student name or guardian phone and pick the family. Split the amount across invoices — the applied amount caps at each invoice total and any excess posts automatically as a CREDIT on the ledger.'},
            {'img': 'finance/record', 'alt': 'Recording a payment', 'caption': 'Search the student, split across invoices, print the receipt.'},
            {'p': 'Each payment lands on a printable <strong>receipt</strong> grouped by payment group. Unverified deposits (e.g. bank slips awaiting confirmation) stay out of income until verified under Transactions.'},
            {'h2': '3. The dashboard'},
            {'p': 'The finance dashboard shows billed vs collected, outstanding (sum of positive balances), credits and unverified deposits on separate lines, plus a monthly collection trend.'},
            {'img': 'finance/dashboard', 'alt': 'The finance dashboard', 'caption': 'Billed, collected, outstanding and credits at a glance.'},
            {'h2': '4. Stream view and the student ledger'},
            {'p': '<strong>Stream View</strong> lists a whole class with balances — exportable per stream. Opening any student shows their full ledger: every charge, payment, waiver, credit and fine with a running balance.'},
            {'img': 'finance/stream', 'alt': 'The stream finance view', 'caption': 'Per-stream balances, downloadable as a statement.'},
            {'h2': '5. Expenses, routes and reminders'},
            {'p': '<strong>Expenses</strong> tracks school spending; <strong>Routes</strong> manages transport pricing per route (with a test-route flag and archiving). <strong>Send reminders</strong> pushes balance reminders to parents.'},
            {'img': 'finance/expenses', 'alt': 'The expenses page', 'caption': 'Expenses and transport routes round out the finance module.'},
            {'callout': ('Note', 'Library overdue fines and other incidental charges post straight to the ledger — parents see one consolidated balance.')},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'timetable',
        'title': 'Timetable — structure, generate & publish',
        'description': 'Day structure, rooms, subject allocations, availability painting, one-click generation, review and the printable outputs.',
        'category': 'Operations',
        'minutes': 9,
        'body': [
            {'h2': '1. Day structure and rooms'},
            {'p': '<strong>Timetable → Settings</strong> defines the day: periods in order, each marked lesson/break/assembly/activity, with support for double slots and locked cells. <strong>Rooms</strong> registers classrooms, labs and halls — rooms can be generated in bulk.'},
            {'img': 'timetable/settings', 'alt': 'Timetable settings with the period grid', 'caption': 'The period grid — lessons, breaks and assemblies per level.'},
            {'h2': '2. Allocations'},
            {'p': '<strong>Time Allocations</strong> sets lessons-per-week for every subject/class combination, with options for max-per-day, double-period mode and spread-across-week — the generator honours all of them.'},
            {'img': 'timetable/allocations', 'alt': 'Subject time allocations', 'caption': 'Lessons per week per subject, with spread and double rules.'},
            {'h2': '3. Availability'},
            {'p': 'The <strong>availability grid</strong> is a paint canvas: Available / Conditional / Not-available per teacher, stream or subject cell. Drag to paint; grey cells show already-placed lessons. "Not available" is a hard constraint, "conditional" is a soft penalty.'},
            {'img': 'timetable/availability', 'alt': 'The availability selection grid', 'caption': 'Paint teacher and stream availability — the generator respects it.'},
            {'h2': '4. Generate, review, publish'},
            {'p': '<strong>Generate</strong> builds a clash-free draft in seconds. The review screen shows the grid per class; regenerate or hand-tweak, then <strong>publish</strong> — publishing locks the grid, records who published, and makes it visible to teachers.'},
            {'img': 'timetable/generate', 'alt': 'The timetable generation screen', 'caption': 'One click generates; the review grid is editable before publish.'},
            {'img': 'timetable/teachers', 'alt': 'Per-teacher timetable view', 'caption': 'Per-teacher, per-class and master views once published.'},
            {'h2': '5. Printable outputs'},
            {'p': 'Every view exports to PDF: the lesson grid, per-subject timetables, the matrix & constraints sheet, per-teacher and per-class sheets, and the master timetable.'},
            {'callout': ('Tip', 'Run <strong>Elective Groups → Suggest</strong> before generating senior-school timetables — parallel electives then share a single slot.')},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'library',
        'title': 'Library — catalogue, circulation & fines',
        'description': 'Books and categories, issue and return, borrowing policies, holds and fines that post straight to the fee ledger.',
        'category': 'Operations',
        'minutes': 7,
        'body': [
            {'h2': '1. Catalogue'},
            {'p': 'Add categories and books under <strong>Library → Books</strong>. Each copy tracks availability; the dashboard shows stock, active loans and overdue counts.'},
            {'img': 'library/dashboard', 'alt': 'The library dashboard', 'caption': 'Stock, loans and overdue counts on the library dashboard.'},
            {'h2': '2. Issue and return'},
            {'p': '<strong>Issue</strong> checks a book out to a student (search by admission no.). <strong>Borrowings</strong> lists every loan — return, renew, or print a due-date letter from the row actions.'},
            {'img': 'library/borrowings', 'alt': 'Active borrowings list', 'caption': 'Borrowings — return, renew or send a due letter per loan.'},
            {'h2': '3. Borrowing policies'},
            {'p': '<strong>Policies</strong> control who borrows what: max books, loan days and renewals per borrower type and grade category. The most specific rule wins — a Grade-8 rule beats the all-students default.'},
            {'img': 'library/policies', 'alt': 'Borrowing policies list', 'caption': 'Layered policies — borrower type + grade, most specific wins.'},
            {'h2': '4. Holds and fines'},
            {'p': 'Students place <strong>holds</strong> on checked-out books; the queue is first-come. Overdue returns compute a <strong>fine</strong> automatically — posting it writes a FINE entry onto the student\u2019s fee ledger, and waiving (reason required) posts a reversal.'},
            {'img': 'library/fines', 'alt': 'The fines list', 'caption': 'Fines — post to the fee ledger or waive with a reason.'},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'meals',
        'title': 'Meals — plans, register & kitchen',
        'description': 'Meal plans and billing, daily serving register, kitchen counts and the allergy watch list.',
        'category': 'Operations',
        'minutes': 5,
        'body': [
            {'h2': '1. Meal plans'},
            {'p': '<strong>Meals → Plans</strong> defines what the school serves — breakfast-only, lunch-only, full board or a custom combination — each with a term fee and daily rate. Plans with learners attached deactivate rather than delete.'},
            {'img': 'meals/plans', 'alt': 'Meal plans list', 'caption': 'Plans — type, term fee and daily rate.'},
            {'h2': '2. Assignments'},
            {'p': 'Assign students to a plan per term. Allergy flags on the assignment feed the kitchen watch list; duplicate active assignments are blocked automatically.'},
            {'img': 'meals/assignments', 'alt': 'Meal plan assignments', 'caption': 'Assignments — plan, term and allergy details per learner.'},
            {'h2': '3. The daily register'},
            {'p': '<strong>Daily</strong> is a checkbox grid: assignments down the side, that plan\u2019s meals across the top. Tick who ate what — saving replaces the day\u2019s register, so corrections are just re-ticks.'},
            {'img': 'meals/daily', 'alt': 'The daily meal register', 'caption': 'One grid per day — students by meal type.'},
            {'h2': '4. The kitchen view'},
            {'p': '<strong>Kitchen</strong> shows expected-vs-served per meal plus the allergy watch list — what the cooks need, nothing else. Assignments export to CSV/Excel for catering or audit.'},
            {'img': 'meals/kitchen', 'alt': 'The kitchen view', 'caption': 'Expected vs served, with allergy warnings up front.'},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'health',
        'title': 'Health — clinic records & medical profiles',
        'description': 'Clinic visits, vitals, medical profiles, medication logs, supplies and immunization tracking.',
        'category': 'Operations',
        'minutes': 6,
        'body': [
            {'p': 'The health module is the school clinic\u2019s station: every visit, vital, dose and vaccine in one place, with severe cases flagged to admins automatically.'},
            {'h2': '1. Records'},
            {'p': '<strong>Health → Records → New</strong> logs a visit or incident: type (illness, injury, checkup, medication, emergency…), severity, complaint, symptoms, diagnosis, treatment and outcome — plus parent-notification details. Severe and critical records alert all school admins.'},
            {'img': 'health/records', 'alt': 'Clinic records list', 'caption': 'Records — visits and incidents with severity and outcome.'},
            {'h2': '2. Vitals and profiles'},
            {'p': '<strong>Vitals</strong> captures temperature, pulse, BP, weight, height and SpO2 — linkable to a record. Each student\u2019s <strong>medical profile</strong> holds blood group, allergies, chronic conditions and emergency notes.'},
            {'img': 'health/profiles', 'alt': 'Student medical profiles', 'caption': 'Medical profiles — allergies and conditions edited inline.'},
            {'h2': '3. Medication, supplies, immunizations'},
            {'p': '<strong>Medication logs</strong> record every dose given. <strong>Supplies</strong> is the clinic inventory with reorder levels — low stock flags automatically. <strong>Immunizations</strong> tracks vaccines with next-due dates so due and overdue students surface on the dashboard.'},
            {'img': 'health/dashboard', 'alt': 'The health dashboard', 'caption': 'Today\u2019s visits, active cases, follow-ups and low-stock alerts.'},
            {'callout': ('Privacy', 'Health data is staff-only — it never appears on parent or learner portals.')},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'elections',
        'title': 'Elections — run a school vote',
        'description': 'Positions and candidates, voter codes and booth links, campaign walls, live voting and certified results.',
        'category': 'Operations',
        'minutes': 6,
        'body': [
            {'h2': '1. Set up the election'},
            {'p': '<strong>Elections → New</strong> creates the election; add positions (Head Boy, prefects…) then candidates per position. Candidate applications can be approved or declined before the ballot goes live.'},
            {'img': 'elections/list', 'alt': 'The elections list', 'caption': 'Elections — draft, live and closed states.'},
            {'h2': '2. Voter access'},
            {'p': 'Two ways in: <strong>voter codes</strong> (generate and print slips — each code votes once) and <strong>booth links</strong>, a shareable <code>/v/&lt;token&gt;/</code> URL needing no login. A teacher-PIN <strong>voting station</strong> mode turns any device into a kiosk.'},
            {'img': 'elections/codes', 'alt': 'Generated voter codes', 'caption': 'Print voter-code slips, or share a booth link.'},
            {'h2': '3. Campaigns and voting'},
            {'p': 'Each election has a <strong>campaign wall</strong> where candidates post — moderated via comment toggles. The ballot itself is one clean screen per position.'},
            {'h2': '4. Results'},
            {'p': 'Closing the election unlocks <strong>results</strong>: tallies per position, exportable to PDF. Winner certificates per position generate directly from the results screen.'},
            {'img': 'elections/results', 'alt': 'Election results', 'caption': 'Results per position — PDF export and winner certificates.'},
            {'callout': ('Integrity', 'Voter codes are single-use and hashed; booth links can be paused or closed at any time.')},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'payroll',
        'title': 'Payroll — staff, attendance & payslips',
        'description': 'Staff records and departments, clock-in attendance with face verify, leave management, payroll runs and payslips.',
        'category': 'Operations',
        'minutes': 7,
        'body': [
            {'h2': '1. Staff and departments'},
            {'p': '<strong>Payroll → Staff</strong> holds employment records — contract type, salary, bank details. Group staff into <strong>departments</strong> for reporting and payroll batching.'},
            {'img': 'payroll/staff', 'alt': 'Payroll staff records', 'caption': 'Employment records — contract, salary and bank details.'},
            {'h2': '2. Attendance and the clock'},
            {'p': 'Staff clock in/out at <code>/payroll/clock/</code> — a kiosk page with optional face verification. The <strong>attendance</strong> register shows the month per employee and can be marked manually where needed.'},
            {'img': 'payroll/attendance', 'alt': 'Staff attendance register', 'caption': 'Attendance — clock data plus manual marking.'},
            {'h2': '3. Leave'},
            {'p': 'Staff apply for leave through their portal; admins approve or decline from <strong>Leaves</strong>. Approved leave shows on the attendance register automatically.'},
            {'img': 'payroll/leaves', 'alt': 'Leave requests', 'caption': 'Leave — apply, approve, track balances.'},
            {'h2': '4. Payroll runs and payslips'},
            {'p': '<strong>Records → Generate</strong> runs payroll for a month — per person or bulk. Each record is editable, then approved and paid; <strong>payslips</strong> are printable per employee and visible to them under My Payslips.'},
            {'img': 'payroll/records', 'alt': 'Payroll records', 'caption': 'Generate, approve and pay — payslips follow automatically.'},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'certificates',
        'title': 'Certificates — official, leaving & registers',
        'description': 'Branded certificate templates and signatories, approval workflow, bulk issuing, public verification, and the KPSEA/KJSEA/KSSEA registers.',
        'category': 'Certificates',
        'minutes': 9,
        'body': [
            {'p': 'The certificate manager covers every official document: merit and completion certificates with locked Kenya-standard layouts, leaving certificates, and the national assessment document registers (KPSEA/KJSEA/KSSEA).'},
            {'h2': '1. Templates and signatories'},
            {'p': '<strong>Certificates → Templates</strong> defines each document type — category, wording with <code>{{award}}</code>/<code>{{date}}</code>/<code>{{name}}</code> placeholders, palette, orientation and fonts. <strong>Signatories</strong> stores names, titles and signatures; up to three print per certificate.'},
            {'img': 'certs/templates', 'alt': 'Certificate templates', 'caption': 'Templates — palette, fonts and wording with a live preview.'},
            {'h2': '2. Issue certificates'},
            {'p': '<strong>Issue Certificate</strong> creates a draft: pick template, recipient, award and date. Draft → Pending → Approved → Issued — approving assigns the permanent number (<code>SCH-2026-MER-000042</code>) and QR code.'},
            {'img': 'certs/generate', 'alt': 'Issuing a certificate', 'caption': 'Issue — template, recipient and wording in one form.'},
            {'p': '<strong>Bulk</strong> issues a whole class or list at once: pick a stream, tick names, or upload CSV/Excel. Errors flag in red on the review screen before the batch is submitted for approval.'},
            {'img': 'certs/bulk', 'alt': 'Bulk certificate issuing', 'caption': 'Bulk — stream, ticks or CSV, reviewed before approval.'},
            {'h2': '3. Verification'},
            {'p': 'Every issued certificate verifies publicly at <code>/certificates/verify/</code> — the QR resolves to a page showing name, type, date, school and status only. Revoking needs a reason and immediately fails verification.'},
            {'h2': '4. National assessment registers'},
            {'p': 'The <strong>KPSEA</strong>, <strong>KJSEA</strong> and <strong>KSSEA</strong> tabs track national exam documents per cohort: register import (CSV/Excel), bulk receive with delivery notes, verification against the student register (mismatches auto-open discrepancies), issuing with collector details, and replacement requests.'},
            {'img': 'certs/modules', 'alt': 'A national assessment register dashboard', 'caption': 'Per-cohort tracking — received, verified, issued, discrepancies.'},
            {'h2': '5. Leaving certificates'},
            {'p': '<strong>Leaving</strong> generates KPSEA/KJSEA transition certificates directly from the student register — single or bulk — with the same approve→issue→verify lifecycle and a printable register.'},
            {'callout': ('Tip', 'The audit log tab records every action on every certificate — useful at inspection time.')},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'communication',
        'title': 'Communication — notices, newsletters & messages',
        'description': 'The notification centre, parent newsletters, staff announcements and messaging, plus the public news blog.',
        'category': 'Administration',
        'minutes': 5,
        'body': [
            {'h2': '1. Notifications'},
            {'p': 'The bell icon is the notification centre — assessment deadlines, clearance requests, severe health incidents and result releases land there. Notifications older than 14 days purge automatically; everything is school-scoped.'},
            {'img': 'comms/notifications', 'alt': 'The notification centre', 'caption': 'Notifications — deadlines, alerts and releases in one feed.'},
            {'h2': '2. Newsletters'},
            {'p': '<strong>Reports → Newsletters</strong> drafts, previews and publishes term newsletters to parents — create, edit, publish and archive from the list.'},
            {'img': 'comms/newsletters', 'alt': 'The newsletters list', 'caption': 'Newsletters — draft, preview, publish.'},
            {'h2': '3. Staff announcements and messages'},
            {'p': '<strong>Support Staff → Announcements</strong> broadcasts to the whole team; <strong>Messages</strong> handles direct staff-to-staff (or admin-to-staff) threads.'},
            {'img': 'comms/announcements', 'alt': 'Staff announcements', 'caption': 'Announcements reach every staff login at once.'},
            {'h2': '4. The public news blog'},
            {'p': 'The <strong>News</strong> section publishes public articles on your site — categories, images and SEO — useful for admissions season and school updates.'},
            {'callout': ('Quiet hours', 'Notifications deduplicate by key — a deadline reminder sent twice won\u2019t double-post.')},
        ],
    },

    # ------------------------------------------------------------------
    {
        'slug': 'administration',
        'title': 'Administration — profile, branding & audit',
        'description': 'School profile and motto, report branding, the grade/stream structure, activity logs, account security and your subscription.',
        'category': 'Administration',
        'minutes': 6,
        'body': [
            {'h2': '1. School profile and branding'},
            {'p': '<strong>Profile</strong> holds the school name, contacts and logo; <strong>Motto</strong> and <strong>Report Branding</strong> control how report cards and PDFs look — colours, crest and footer. Branding applies site-wide to every printable.'},
            {'img': 'admin/branding', 'alt': 'Report branding settings', 'caption': 'Branding — logo, colours and motto on every printout.'},
            {'h2': '2. Structure'},
            {'p': '<strong>Structure</strong> is the grade/stream tree. Add streams in bulk, rename grades, delete empty ones — everything downstream (students, marks, timetable) follows the tree.'},
            {'img': 'admin/structure', 'alt': 'The school structure page', 'caption': 'Grades and streams — the skeleton every module hangs on.'},
            {'h2': '3. Activity logs'},
            {'p': '<strong>Activity Logs</strong> is the audit trail: who changed what, when — finance postings, certificate actions, downloads and policy edits all appear here.'},
            {'img': 'admin/activity', 'alt': 'The activity log', 'caption': 'Every sensitive action, attributed and timestamped.'},
            {'h2': '4. Security and subscription'},
            {'p': '<strong>Account → Security</strong> manages your password and passkeys (biometric sign-in). <strong>Upgrade</strong> shows the current plan — Pro unlocks branded downloads, AI uploads and more.'},
            {'img': 'admin/security', 'alt': 'Account security settings', 'caption': 'Passwords and passkeys under Account Security.'},
            {'callout': ('Audit', 'Certificate downloads, licence watermarks and finance postings are all traceable in the activity log.')},
        ],
    },
]
