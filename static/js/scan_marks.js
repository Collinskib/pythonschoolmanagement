(function () {
    'use strict';

    const ocrUrl = (window.SCAN_MARKS_CONFIG || {}).ocrUrl || '';
    const bulkUrl = (window.SCAN_MARKS_CONFIG || {}).bulkUrl || '';

    const images = [];
    let cameraStream = null;

    const thumbnails = document.getElementById('smThumbnails');
    const photoInput = document.getElementById('smPhotoInput');
    const uploadBtn = document.getElementById('smUploadBtn');
    const cameraBtn = document.getElementById('smCameraBtn');
    const stopCameraBtn = document.getElementById('smStopCameraBtn');
    const cameraPreview = document.getElementById('smCameraPreview');
    const cameraVideo = document.getElementById('smCameraVideo');
    const captureBtn = document.getElementById('smCaptureBtn');
    const scanBtn = document.getElementById('smScanBtn');
    const progressOverlay = document.getElementById('smProgressOverlay');
    const progressBar = document.getElementById('smProgressBar');
    const progressTitle = document.getElementById('smProgressTitle');
    const progressText = document.getElementById('smProgressText');
    const rawPreview = document.getElementById('smRawPreview');
    const recordsForm = document.getElementById('smRecordsForm');
    const recordsPayload = document.getElementById('smRecordsPayload');

    const gradeSelect = document.getElementById('smGradeSelect');
    const streamSelect = document.getElementById('streamSelect');
    const assessmentSelect = document.getElementById('assessmentSelect');
    const subjectSelect = document.getElementById('smSubjectSelect');
    const outOfInput = document.getElementById('smOutOf');
    const outOfGroup = document.getElementById('smOutOfGroup');
    const paperConfig = document.getElementById('smPaperConfig');
    const paperSummary = document.getElementById('smPaperSummary');

    function populateStreams() {
        if (!gradeSelect || !streamSelect || !window.gradeStreams) return;
        const gradeId = gradeSelect.value;
        const streams = window.gradeStreams[gradeId] || [];
        streamSelect.innerHTML = '<option value="">-- Select Stream --</option>';
        streams.forEach(s => {
            const opt = document.createElement('option');
            opt.value = s.id;
            opt.textContent = s.name;
            streamSelect.appendChild(opt);
        });
        streamSelect.disabled = !gradeId;
    }

    function populateSubjects() {
        if (!gradeSelect || !subjectSelect || !window.gradeSubjects) return;
        const gradeId = gradeSelect.value;
        const relevant = new Set(window.gradeSubjects[gradeId] || []);
        subjectSelect.value = '';
        Array.from(subjectSelect.options).forEach(opt => {
            if (!opt.value) {
                opt.hidden = false;
                opt.disabled = false;
                return;
            }
            const visible = relevant.has(opt.value);
            opt.hidden = !visible;
            opt.disabled = !visible;
        });
        subjectSelect.disabled = !gradeId;
    }

    function onGradeChange() {
        populateStreams();
        populateSubjects();
    }

    function renderPaperSummary(cfg) {
        if (!paperSummary || !cfg.papers_config || !cfg.papers_config.length) return;
        paperSummary.textContent = cfg.papers_config.map(p => `${p.paper_name} - ${p.max_marks}`).join(' / ');
    }

    function updateSubjectConfigUI(cfg) {
        if (!cfg) return;
        const isMulti = !!cfg.is_multi_paper;
        window.SCAN_MARKS_CONFIG.papersConfig = cfg.papers_config || [];
        window.SCAN_MARKS_CONFIG.isMultiPaper = isMulti;
        window.SCAN_MARKS_CONFIG.maxScore = cfg.max_score;
        if (isMulti) {
            if (outOfGroup) outOfGroup.classList.add('hidden');
            if (paperConfig) {
                paperConfig.classList.remove('hidden');
                renderPaperSummary(cfg);
            }
        } else {
            if (paperConfig) paperConfig.classList.add('hidden');
            if (outOfGroup) outOfGroup.classList.remove('hidden');
            if (outOfInput && cfg.max_score) outOfInput.value = cfg.max_score;
        }
    }

    async function loadSubjectConfig() {
        const assessmentId = assessmentSelect ? assessmentSelect.value : '';
        const subjectId = subjectSelect ? subjectSelect.value : '';
        if (!assessmentId || !subjectId || !window.SCAN_MARKS_CONFIG.getSubjectMaxScoreUrl) return;
        try {
            const resp = await fetch(`${window.SCAN_MARKS_CONFIG.getSubjectMaxScoreUrl}?assessment_id=${encodeURIComponent(assessmentId)}&subject_id=${encodeURIComponent(subjectId)}`, {
                headers: { 'X-Requested-With': 'XMLHttpRequest' }
            });
            const cfg = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(cfg.error || `Request failed (${resp.status})`);
            updateSubjectConfigUI(cfg);
        } catch (err) {
            updateSubjectConfigUI({ is_multi_paper: false, papers_config: [], max_score: 100 });
        }
    }

    if (assessmentSelect) assessmentSelect.addEventListener('change', loadSubjectConfig);
    if (subjectSelect) subjectSelect.addEventListener('change', loadSubjectConfig);

    if (gradeSelect) gradeSelect.addEventListener('change', onGradeChange);

    function renderThumbnails() {
        if (!thumbnails) return;
        if (images.length === 0) {
            thumbnails.innerHTML = `
                <div class="image-slot aspect-square rounded-2xl bg-slate-100 border-2 border-dashed border-slate-300 flex flex-col items-center justify-center text-slate-400 text-xs">
                    <span class="text-2xl mb-1">📋</span>
                    <span>Empty slot</span>
                </div>`;
            return;
        }
        thumbnails.innerHTML = images.map((file, idx) => `
            <div class="image-slot aspect-square rounded-2xl overflow-hidden border border-slate-200 relative group">
                <img src="${file.previewUrl}" class="w-full h-full object-cover" alt="marks photo">
                <button type="button" data-idx="${idx}" class="remove-image absolute top-2 right-2 w-7 h-7 bg-rose-500 text-white rounded-full shadow-md flex items-center justify-center hover:bg-rose-600 transition-all">
                    <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="3" d="M6 18L18 6M6 6l12 12"></path></svg>
                </button>
                <div class="absolute bottom-0 left-0 right-0 bg-slate-900/60 text-white text-[9px] p-1 truncate">${file.name}</div>
            </div>
        `).join('');

        thumbnails.querySelectorAll('.remove-image').forEach(btn => {
            btn.addEventListener('click', function() {
                const idx = parseInt(this.dataset.idx, 10);
                URL.revokeObjectURL(images[idx].previewUrl);
                images.splice(idx, 1);
                renderThumbnails();
            });
        });
    }

    function addFiles(fileList) {
        for (const file of fileList) {
            if (images.length >= 4) break;
            const name = file.name || 'capture.jpg';
            images.push({ file, name, previewUrl: URL.createObjectURL(file) });
        }
        if (fileList.length + images.length > 4) {
            alert('You can only upload up to 4 images.');
        }
        renderThumbnails();
    }

    if (uploadBtn) uploadBtn.addEventListener('click', () => photoInput && photoInput.click());

    if (photoInput) photoInput.addEventListener('change', function() {
        if (this.files) addFiles(this.files);
        this.value = '';
    });

    if (cameraBtn) cameraBtn.addEventListener('click', function() {
        if (images.length >= 4) {
            alert('You can only add up to 4 images.');
            return;
        }
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            alert('Camera not supported in this browser.');
            return;
        }
        navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } })
            .then(s => {
                cameraStream = s;
                if (cameraVideo) cameraVideo.srcObject = s;
                if (cameraVideo) cameraVideo.play();
                if (cameraPreview) cameraPreview.classList.remove('hidden');
                if (stopCameraBtn) stopCameraBtn.classList.remove('hidden');
                cameraBtn.classList.add('hidden');
                if (thumbnails) thumbnails.classList.add('hidden');
            })
            .catch(() => alert('Unable to access the camera.'));
    });

    if (stopCameraBtn) stopCameraBtn.addEventListener('click', stopCamera);

    if (captureBtn) captureBtn.addEventListener('click', function() {
        if (images.length >= 4) {
            alert('You can only add up to 4 images.');
            return;
        }
        if (!cameraVideo || !cameraVideo.videoWidth) return;
        const canvas = document.createElement('canvas');
        canvas.width = cameraVideo.videoWidth;
        canvas.height = cameraVideo.videoHeight;
        canvas.getContext('2d').drawImage(cameraVideo, 0, 0);
        stopCamera();
        canvas.toBlob(function(blob) {
            const file = new File([blob], 'capture_' + (images.length + 1) + '.jpg', { type: 'image/jpeg', lastModified: Date.now() });
            images.push({ file, name: file.name, previewUrl: URL.createObjectURL(file) });
            renderThumbnails();
        }, 'image/jpeg', 0.92);
    });

    function stopCamera() {
        if (cameraStream) {
            cameraStream.getTracks().forEach(track => track.stop());
            cameraStream = null;
        }
        if (cameraVideo) cameraVideo.srcObject = null;
        if (cameraPreview) cameraPreview.classList.add('hidden');
        if (stopCameraBtn) stopCameraBtn.classList.add('hidden');
        if (cameraBtn) cameraBtn.classList.remove('hidden');
        if (thumbnails) thumbnails.classList.remove('hidden');
    }

    function showProgress(title, text, percent) {
        if (!progressOverlay) return;
        progressTitle.textContent = title;
        progressText.textContent = text;
        progressBar.style.width = (percent || 0) + '%';
        progressOverlay.style.display = 'flex';
        progressOverlay.classList.remove('hidden');
    }

    function hideProgress() {
        if (!progressOverlay) return;
        progressOverlay.style.display = 'none';
        progressOverlay.classList.add('hidden');
    }

    function getCsrfToken() {
        const input = document.querySelector('input[name="csrfmiddlewaretoken"]');
        return input ? input.value : '';
    }

    function normalizeToken(t) {
        return String(t).toLowerCase()
            .replace(/[_\-]+/g, ' ')
            .replace(/[^a-z0-9\s]/g, ' ')
            .replace(/\s+/g, ' ')
            .trim();
    }

    function isNumeric(t) {
        return /^\d+(?:\/\d+)?$/.test(t);
    }

    function parseMarkLine(line, papersConfig) {
        // strip leading numbering like 1. 1) 1 -
        const cleaned = line.replace(/^\s*\d+[\.\)\-]\s*/, '').trim().replace(/,/g, ' ');
        if (!cleaned) return null;
        const tokens = cleaned.split(/\s+/);
        const count = (papersConfig || []).length;
        const isMulti = count > 1;

        const labelToCode = {};
        if (count > 0) {
            for (const p of papersConfig) {
                const code = p.paper_code;
                const numMatch = (code || '').match(/(\d+)/);
                const n = numMatch ? numMatch[1] : '';
                const pName = normalizeToken(p.paper_name || '');
                const forms = [code];
                if (n) {
                    forms.push('p' + n);
                    forms.push('pp' + n);
                    forms.push('paper' + n);
                    forms.push('paper ' + n);
                    forms.push('p ' + n);
                    forms.push(n);
                }
                if (pName) forms.push(pName);
                for (const f of forms) {
                    if (!f) continue;
                    labelToCode[normalizeToken(f)] = code;
                }
            }
        }

        const normTokens = tokens.map(t => normalizeToken(t));
        const numericTokens = tokens.map((t, i) => isNumeric(t) ? { idx: i, val: parseInt(t.match(/^(\d+)/)[1], 10) } : null).filter(Boolean);

        const isLabel = i => labelToCode.hasOwnProperty(normTokens[i]);

        let firstUsedIdx = -1;
        for (let i = 0; i < tokens.length; i++) {
            if (isNumeric(tokens[i]) || isLabel(i)) {
                firstUsedIdx = i;
                break;
            }
        }

        if (firstUsedIdx <= 0) return null;

        const nameTokens = tokens.slice(0, firstUsedIdx);

        if (count > 0) {
            const paper_scores = {};
            for (let i = firstUsedIdx; i < tokens.length; i++) {
                const code = labelToCode[normTokens[i]];
                if (code && i + 1 < tokens.length && isNumeric(tokens[i + 1])) {
                    paper_scores[code] = parseInt(tokens[i + 1].match(/^(\d+)/)[1], 10);
                    i++; // skip the number
                }
            }

            if (Object.keys(paper_scores).length === count) {
                return { name: nameTokens.join(' '), paper_scores };
            }

            if (numericTokens.length >= count) {
                const lastN = numericTokens.slice(-count);
                const fallbackScores = {};
                lastN.forEach((nt, i) => {
                    fallbackScores[papersConfig[i].paper_code] = nt.val;
                });
                return { name: nameTokens.join(' '), paper_scores: fallbackScores };
            }
        }

        if (numericTokens.length === 0) return null;
        const lastNum = numericTokens[numericTokens.length - 1];
        const nameTokensSingle = tokens.slice(0, lastNum.idx);
        if (nameTokensSingle.length === 0) return null;
        return { name: nameTokensSingle.join(' '), score: lastNum.val };
    }

    function validateForm() {
        if (!streamSelect || !streamSelect.value) {
            alert('Please select a stream.');
            return false;
        }
        if (!assessmentSelect || !assessmentSelect.value) {
            alert('Please select an assessment.');
            return false;
        }
        if (!subjectSelect || !subjectSelect.value) {
            alert('Please select a subject.');
            return false;
        }
        const isMulti = !!(window.SCAN_MARKS_CONFIG && window.SCAN_MARKS_CONFIG.isMultiPaper);
        if (isMulti) {
            const papersConfig = (window.SCAN_MARKS_CONFIG || {}).papersConfig || [];
            if (!papersConfig.length) {
                alert('Paper configuration for the selected subject is not loaded.');
                return false;
            }
        } else {
            const outOf = parseInt(outOfInput ? outOfInput.value : '', 10);
            if (Number.isNaN(outOf) || outOf <= 0) {
                alert('Please enter a valid "Out Of" value.');
                return false;
            }
        }
        return true;
    }

    async function ocrImages() {
        if (images.length === 0) {
            alert('Please add at least one image.');
            return null;
        }
        if (!validateForm()) return null;

        showProgress('Uploading images...', 'Converting and running OCR on the server', 30);
        const formData = new FormData();
        formData.append('csrfmiddlewaretoken', getCsrfToken());
        images.forEach(img => formData.append('marks_photos', img.file, img.name));

        try {
            const response = await fetch(ocrUrl, {
                method: 'POST',
                headers: { 'X-Requested-With': 'XMLHttpRequest' },
                body: formData
            });
            const data = await response.json().catch(() => ({}));
            if (!response.ok) {
                throw new Error(data.error || `OCR request failed (${response.status})`);
            }
            return data.raw_text;
        } catch (err) {
            hideProgress();
            alert('OCR error: ' + err.message);
            return null;
        }
    }

    async function submitRecords() {
        const rawText = await ocrImages();
        if (!rawText) return;

        showProgress('Matching names...', 'Fuzzy-matching extracted names to the class list', 70);
        const outOf = parseInt(outOfInput ? outOfInput.value : '', 10);
        const subjectId = subjectSelect.value;
        const subjectName = subjectSelect.options[subjectSelect.selectedIndex].text;

        let lookup;
        try {
            if (!window.MarksMatcher || !window.MarksMatcher.fetchLookupData) {
                throw new Error('Marks matcher is not loaded. Please refresh the page.');
            }
            lookup = await window.MarksMatcher.fetchLookupData(streamSelect.value, assessmentSelect.value);
        } catch (err) {
            hideProgress();
            alert('Could not load student list: ' + err.message);
            return;
        }

        const subjectConfigs = (lookup && lookup.subject_configs) || {};
        let cfg = subjectConfigs[subjectId] || {};
        if (!cfg.papers_config) {
            cfg = {
                is_multi_paper: !!(window.SCAN_MARKS_CONFIG && window.SCAN_MARKS_CONFIG.isMultiPaper),
                max_score: (window.SCAN_MARKS_CONFIG || {}).maxScore,
                papers_config: (window.SCAN_MARKS_CONFIG || {}).papersConfig || []
            };
        }
        const isMulti = !!cfg.is_multi_paper;
        const papersConfig = cfg.papers_config || [];
        const maxScore = isMulti ? (cfg.max_score || 0) : outOf;

        const records = [];
        const seen = new Set();
        const lines = rawText.split(/\r?\n/).map(l => l.trim()).filter(Boolean);

        if (rawPreview) rawPreview.textContent = rawText;

        for (const line of lines) {
            const parsed = parseMarkLine(line, papersConfig);
            if (!parsed) continue;
            const match = window.MarksMatcher.matchStudent(null, null, parsed.name, lookup.students);
            if (match.student && match.student.id) {
                if (seen.has(match.student.id)) continue;
                seen.add(match.student.id);
                if (isMulti) {
                    records.push({
                        student_id: match.student.id,
                        adm: match.student.admission_number,
                        name: `${match.student.first_name} ${match.student.last_name}`,
                        subject_id: subjectId,
                        subject_name: subjectName,
                        paper_scores: parsed.paper_scores,
                        max_score: maxScore,
                        status: 'success'
                    });
                } else {
                    records.push({
                        student_id: match.student.id,
                        adm: match.student.admission_number,
                        name: `${match.student.first_name} ${match.student.last_name}`,
                        subject_id: subjectId,
                        subject_name: subjectName,
                        score: parsed.score,
                        max_score: maxScore,
                        status: 'success'
                    });
                }
            } else {
                if (isMulti) {
                    records.push({
                        student_id: null,
                        adm: '---',
                        name: parsed.name,
                        subject_id: null,
                        subject_name: null,
                        score: null,
                        paper_scores: parsed.paper_scores,
                        max_score: maxScore,
                        status: 'failed',
                        error: match.error || 'No matching student found'
                    });
                } else {
                    records.push({
                        student_id: null,
                        adm: '---',
                        name: parsed.name,
                        subject_id: null,
                        subject_name: null,
                        score: parsed.score,
                        max_score: maxScore,
                        status: 'failed',
                        error: match.error || 'No matching student found'
                    });
                }
            }
        }

        if (records.length === 0) {
            hideProgress();
            alert('No marks could be parsed from the images. Check the raw text and try again.');
            return;
        }

        const payload = {
            records: records,
            assessment_id: assessmentSelect.value,
            stream_id: streamSelect.value,
            subject_mode: 'single',
            single_subject_id: subjectId
        };

        if (!recordsForm || !recordsPayload) {
            hideProgress();
            alert('Submit form is missing.');
            return;
        }
        recordsPayload.value = JSON.stringify(payload);
        recordsForm.submit();
    }

    if (scanBtn) scanBtn.addEventListener('click', submitRecords);
})();
