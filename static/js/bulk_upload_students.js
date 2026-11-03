(function() {
    const FNAME_KWS = ['first name', 'fname', 'first_name', 'given name', 'forename'];
    const LNAME_KWS = ['last name', 'lname', 'surname', 'last_name', 'second name', 'family name'];
    const FULL_KWS = ['full name', 'name', 'student name', 'names', 'student_name'];
    const GENDER_KWS = ['gender', 'sex', 'gender_'];
    const ADM_KWS = ['admission no', 'adm no', 'admission number', 'admission', 'adm', 'adm_no'];
    const ASM_KWS = ['ass no', 'assessment number', 'assessment no', 'assessment', 'asm', 'asm_no'];
    const PATHWAY_KWS = ['pathway', 'path', 'specialization', 'stream_pathway', 'track'];

    const form = document.getElementById('bulk-upload-form');
    if (!form) return;

    const lookupUrl = form.dataset.lookupUrl;
    const fileInput = document.getElementById('student-file-input');
    const pasteInput = document.getElementById('student-paste-input');
    const streamSelect = document.getElementById('student-stream-select');
    const gradeSelect = document.getElementById('student-grade-select');
    const submitBtn = form.querySelector('button[type="submit"]');
    const recordsField = document.getElementById('student-records-field');

    const lookupCache = new Map();

    function normalizeHeader(header) {
        return String(header ?? '').trim().toLowerCase().replace(/_/g, ' ');
    }

    function findIdx(headers, keywords) {
        for (let i = 0; i < headers.length; i++) {
            const h = headers[i];
            for (const kw of keywords) {
                if (h.includes(kw)) return i;
            }
        }
        return -1;
    }

    function getRowVal(row, idx) {
        if (idx !== -1 && idx < row.length && row[idx] != null) {
            return String(row[idx]).trim();
        }
        return '';
    }

    function normalizeKey(key) {
        return String(key).toLowerCase().replace(/[\s_\-.]/g, '');
    }

    function getJsonVal(entry, keywords) {
        for (const [key, val] of Object.entries(entry)) {
            const kl = normalizeKey(key);
            for (const kw of keywords) {
                if (kl.includes(normalizeKey(kw))) {
                    return String(val === null || val === undefined ? '' : val).trim();
                }
            }
        }
        return '';
    }

    function normalizeGender(raw) {
        const v = String(raw).trim().toUpperCase();
        if (['MALE', 'M', 'BOY'].includes(v)) return 'M';
        if (['FEMALE', 'F', 'GIRL'].includes(v)) return 'F';
        return '';
    }

    function parseNameParts(full) {
        const parts = String(full).trim().split(/\s+/).filter(Boolean);
        return {
            first: parts[0] || '',
            last: parts[1] || ''
        };
    }

    function resolvePathway(raw, pathways) {
        const name = String(raw).trim().toLowerCase();
        if (!name) return null;

        let p = pathways.find(p => p.name.toLowerCase() === name || String(p.code).toLowerCase() === name);
        if (p) return p;

        p = pathways.find(p => p.name.toLowerCase().includes(name) || String(p.code).toLowerCase().includes(name));
        if (p) return p;

        p = pathways.find(p => name.includes(p.name.toLowerCase()) || name.includes(String(p.code).toLowerCase()));
        return p || null;
    }

    function parseRows(rows, lookup) {
        const cleanRows = rows.filter(r => Array.isArray(r) && r.some(c => c != null && String(c).trim() !== ''));
        if (cleanRows.length < 2) {
            throw new Error('File appears empty or has no data rows.');
        }

        const headers = cleanRows[0].map(h => normalizeHeader(h));
        const dataRows = cleanRows.slice(1);

        const idxFName = findIdx(headers, FNAME_KWS);
        const idxLName = findIdx(headers, LNAME_KWS);
        const idxFullName = findIdx(headers, FULL_KWS);
        const idxGender = findIdx(headers, GENDER_KWS);
        const idxAdm = findIdx(headers, ADM_KWS);
        const idxAsm = findIdx(headers, ASM_KWS);
        const idxPathway = findIdx(headers, PATHWAY_KWS);

        const getVal = (row, kws) => {
            if (kws === FNAME_KWS) return getRowVal(row, idxFName);
            if (kws === LNAME_KWS) return getRowVal(row, idxLName);
            if (kws === FULL_KWS) return getRowVal(row, idxFullName);
            if (kws === GENDER_KWS) return getRowVal(row, idxGender);
            if (kws === ADM_KWS) return getRowVal(row, idxAdm);
            if (kws === ASM_KWS) return getRowVal(row, idxAsm);
            if (kws === PATHWAY_KWS) return getRowVal(row, idxPathway);
            return '';
        };

        return buildRecords(dataRows, getVal, lookup, 2);
    }

    function parseJsonEntries(entries, lookup) {
        if (!Array.isArray(entries)) {
            throw new Error('JSON must be a list of student records.');
        }

        const getVal = (entry, kws) => getJsonVal(entry, kws);
        return buildRecords(entries, getVal, lookup, 2);
    }

    function buildRecords(items, getVal, lookup, startRow) {
        const existingAdms = new Set((lookup.existing_admission_numbers || []).map(a => String(a).trim()));
        const seenAdms = new Set(existingAdms);

        let maxManual = 0;
        for (const item of items) {
            const admRaw = getVal(item, ADM_KWS);
            if (admRaw) {
                try {
                    const n = parseInt(admRaw, 10);
                    if (!isNaN(n) && n > maxManual) maxManual = n;
                } catch (e) {
                    // non-numeric manual ADMs are ignored for auto-number seeding
                }
            }
        }

        let nextAdm = Math.max(lookup.max_admission_number || 0, maxManual) + 1;
        const students = [];
        const pathways = lookup.pathways || [];
        const gradeName = lookup.grade.name;
        const gradeId = lookup.grade.id;
        const streamName = lookup.stream ? lookup.stream.name : '';
        const streamId = lookup.stream ? lookup.stream.id : '';
        const gradeRequiresPathway = lookup.grade.requires_pathway;

        for (let i = 0; i < items.length; i++) {
            const item = items[i];
            let fName = getVal(item, FNAME_KWS);
            let lName = getVal(item, LNAME_KWS);

            if (!fName || !lName) {
                const full = getVal(item, FULL_KWS);
                if (full) {
                    const parts = parseNameParts(full);
                    fName = parts.first;
                    lName = parts.last;
                }
            }

            const gender = normalizeGender(getVal(item, GENDER_KWS));
            let adm = getVal(item, ADM_KWS);
            const asm = getVal(item, ASM_KWS);
            const pathwayNameRaw = getVal(item, PATHWAY_KWS);

            let isAuto = false;
            if (!adm) {
                adm = String(nextAdm);
                nextAdm++;
                isAuto = true;
            }

            let error = null;
            let pathway = null;
            let resolvedPathwayName = '';
            let pathwayId = '';

            if (!fName || !lName) {
                error = 'Missing Name.';
            } else if (!isAuto && seenAdms.has(adm)) {
                error = `ADM ${adm} exists.`;
            } else {
                if (pathwayNameRaw) {
                    pathway = resolvePathway(pathwayNameRaw, pathways);
                    if (pathway) {
                        resolvedPathwayName = pathway.name;
                        pathwayId = pathway.id;
                    }
                }

                if (gradeRequiresPathway) {
                    if (!pathway) {
                        if (pathwayNameRaw) {
                            const validOptions = pathways.map(p => p.name).join(', ');
                            error = `Pathway '${pathwayNameRaw}' not found. Use: ${validOptions}.`;
                        } else {
                            error = `Pathway is required for ${gradeName}.`;
                        }
                    }
                }
            }

            if (!error) {
                seenAdms.add(adm);
            }

            students.push({
                row_idx: i + startRow,
                first_name: fName,
                last_name: lName,
                gender: gender,
                admission_number: adm,
                assessment_number: asm,
                grade_name: gradeName,
                stream_name: streamName,
                stream_id: streamId,
                grade_id: gradeId,
                pathway_name: resolvedPathwayName,
                pathway_id: pathwayId,
                error: error,
                is_auto_adm: isAuto,
                grade_requires_pathway: gradeRequiresPathway
            });
        }

        return students;
    }

    async function parseFileOrPaste(lookup) {
        const file = fileInput && fileInput.files[0];
        const paste = pasteInput ? pasteInput.value.trim() : '';

        if (!file && !paste) {
            throw new Error('Please upload a file or paste CSV/JSON text.');
        }

        if (paste) {
            const p = paste;
            if (p.startsWith('[') || p.startsWith('{')) {
                const entries = JSON.parse(p);
                return parseJsonEntries(entries, lookup);
            }

            const wb = XLSX.read(p, { type: 'string' });
            const ws = wb.Sheets[wb.SheetNames[0]];
            const rows = XLSX.utils.sheet_to_json(ws, { header: 1, defval: '' });
            return parseRows(rows, lookup);
        }

        if (file.name.toLowerCase().endsWith('.json')) {
            const text = await file.text();
            const entries = JSON.parse(text);
            return parseJsonEntries(entries, lookup);
        }

        const buf = await file.arrayBuffer();
        const wb = XLSX.read(new Uint8Array(buf), { type: 'array' });
        const ws = wb.Sheets[wb.SheetNames[0]];
        const rows = XLSX.utils.sheet_to_json(ws, { header: 1, defval: '' });
        return parseRows(rows, lookup);
    }

    async function fetchLookup(streamId, gradeId) {
        const key = `${streamId || ''}-${gradeId || ''}`;
        if (lookupCache.has(key)) {
            return lookupCache.get(key);
        }

        const params = new URLSearchParams();
        if (streamId) params.append('stream_id', streamId);
        if (gradeId) params.append('grade_id', gradeId);

        const response = await fetch(`${lookupUrl}?${params.toString()}`);
        if (!response.ok) {
            const data = await response.json().catch(() => ({}));
            throw new Error(data.error || 'Could not load lookup data.');
        }
        const data = await response.json();
        lookupCache.set(key, data);
        return data;
    }

    function setLoading(isLoading) {
        if (submitBtn) {
            submitBtn.disabled = isLoading;
            submitBtn.textContent = isLoading ? 'Processing...' : 'Upload & Review';
        }
    }

    async function handleSubmit(e) {
        e.preventDefault();

        const streamId = streamSelect ? streamSelect.value : '';
        const gradeId = gradeSelect ? gradeSelect.value : '';

        if (!streamId && !gradeId) {
            alert('Please select a Stream or a Grade (if the grade has no streams).');
            return;
        }

        setLoading(true);

        try {
            const lookup = await fetchLookup(streamId, gradeId);
            const students = await parseFileOrPaste(lookup);

            if (students.length === 0) {
                throw new Error('No valid student records found.');
            }

            if (recordsField) {
                recordsField.value = JSON.stringify(students);
            }

            if (fileInput) fileInput.disabled = true;
            if (pasteInput) pasteInput.disabled = true;

            form.submit();
        } catch (err) {
            alert('Upload error: ' + err.message);
            setLoading(false);
        }
    }

    form.addEventListener('submit', handleSubmit);
})();
