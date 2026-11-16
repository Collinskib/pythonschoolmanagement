/**
 * Mwalimu Ease shared rich-text editor (TinyMCE, self-hosted).
 *
 * Usage:
 *   <textarea id="body">…</textarea>
 *   <script src="/static/vendor/tinymce/tinymce.min.js"></script>
 *   <script src="/static/js/rich_editor.js"></script>
 *   <script>initRichEditor('#body', {baseUrl: '/static/vendor/tinymce'});</script>
 *
 * Options:
 *   baseUrl   (required) static path to the tinymce directory
 *   height    editor height, default 360
 *   draw      show the drawing/shapes insert tool (default true)
 *   chart     show the graph/chart insert tool (default true)
 *   imageMax  max bytes for embedded images after compression (default 5MB)
 *
 * Toolbar gives formatting, lists, links, symbols (charmap), images, tables,
 * emoticons plus two custom tools: drawing/shapes and bar/line/pie charts —
 * both render to PNG and embed as images.
 */
(function () {
    'use strict';
    let activeEditor = null;

    /* ---------------- image compression ---------------- */
    const MAX_DIM = 1920;

    function compressImage(file, maxBytes) {
        return new Promise(resolve => {
            if (!/^image\/(jpeg|png|webp)$/i.test(file.type)) {
                const r = new FileReader();
                r.onload = () => resolve(r.result);
                r.readAsDataURL(file);
                return;
            }
            const r = new FileReader();
            r.onload = e => {
                const img = new Image();
                img.onload = () => {
                    let w = img.width, h = img.height;
                    if (Math.max(w, h) > MAX_DIM) {
                        const s = MAX_DIM / Math.max(w, h);
                        w = Math.floor(w * s); h = Math.floor(h * s);
                    }
                    const cv = document.createElement('canvas');
                    const ctx = cv.getContext('2d');
                    let out = '', q = 0.9;
                    const render = () => {
                        cv.width = w; cv.height = h;
                        ctx.clearRect(0, 0, w, h);
                        ctx.drawImage(img, 0, 0, w, h);
                        out = cv.toDataURL('image/jpeg', q);
                    };
                    render();
                    while (out.length > maxBytes && q > 0.2) { q -= 0.1; render(); }
                    while (out.length > maxBytes && Math.max(w, h) > 400) {
                        w = Math.floor(w * 0.8); h = Math.floor(h * 0.8); render();
                    }
                    resolve(out);
                };
                img.src = e.target.result;
            };
            r.readAsDataURL(file);
        });
    }

    function uploadHandler(maxBytes) {
        return blobInfo => compressImage(blobInfo.blob(), maxBytes);
    }

    /* ---------------- modal scaffolding ---------------- */
    const MODAL_CSS = 'display:none;position:fixed;inset:0;z-index:10000;' +
        'background:rgba(15,23,42,.55);align-items:center;justify-content:center;padding:1rem;';
    const BOX_CSS = 'background:#fff;border-radius:1rem;padding:1.25rem;max-height:92vh;overflow:auto;';
    const BTN_CSS = 'cursor:pointer;border:1.5px solid #e2e8f0;background:#fff;color:#475569;' +
        'border-radius:0.6rem;padding:0.35rem 0.7rem;font-weight:800;font-size:0.68rem;' +
        'text-transform:uppercase;letter-spacing:.05em;';
    const BTN_ON = 'border-color:#0066CB;background:#EAF2FD;color:#0066CB;';
    const INP_CSS = 'width:100%;border:1px solid #e2e8f0;border-radius:0.75rem;' +
        'padding:0.5rem 0.75rem;font-size:0.875rem;margin-top:0.25rem;background:#f8fafc;';
    const LBL_CSS = 'display:block;font-size:0.68rem;font-weight:800;text-transform:uppercase;' +
        'letter-spacing:.06em;color:#64748b;';
    const PRIMARY = 'cursor:pointer;border:none;background:#0066CB;color:#fff;border-radius:0.75rem;' +
        'padding:0.6rem 1.2rem;font-weight:800;font-size:0.72rem;text-transform:uppercase;letter-spacing:.06em;';
    const GHOST = 'cursor:pointer;border:1.5px solid #e2e8f0;background:#fff;color:#64748b;border-radius:0.75rem;' +
        'padding:0.6rem 1.2rem;font-weight:800;font-size:0.72rem;text-transform:uppercase;letter-spacing:.06em;';

    function modal(id, width, inner) {
        let m = document.getElementById(id);
        if (m) return m;
        m = document.createElement('div');
        m.id = id;
        m.style.cssText = MODAL_CSS;
        m.innerHTML = `<div style="${BOX_CSS}width:min(${width},100%)">${inner}</div>`;
        document.body.appendChild(m);
        return m;
    }
    const open = id => { document.getElementById(id).style.display = 'flex'; };
    const close = id => { document.getElementById(id).style.display = 'none'; };

    /* ---------------- drawing / shapes ---------------- */
    const DC = { shapes: [], tool: 'pen', drawing: false, start: null, cur: null, pen: null };
    let dc = null, dCanvas = null;

    const DRAW_HTML = `
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:0.75rem">
            <h3 style="font-weight:900;color:#1e293b">Insert drawing / shapes</h3>
            <button type="button" data-rte-close style="${GHOST}padding:0.3rem 0.7rem">×</button>
        </div>
        <div style="display:flex;flex-wrap:wrap;align-items:center;gap:0.5rem;margin-bottom:0.75rem">
            <div id="rte-draw-tools" style="display:flex;flex-wrap:wrap;gap:0.35rem">
                <button type="button" data-tool="pen" style="${BTN_CSS}">✏️ Pen</button>
                <button type="button" data-tool="line" style="${BTN_CSS}">─ Line</button>
                <button type="button" data-tool="arrow" style="${BTN_CSS}">→ Arrow</button>
                <button type="button" data-tool="rect" style="${BTN_CSS}">▭ Rect</button>
                <button type="button" data-tool="ellipse" style="${BTN_CSS}">◯ Ellipse</button>
                <button type="button" data-tool="triangle" style="${BTN_CSS}">△ Triangle</button>
                <button type="button" data-tool="text" style="${BTN_CSS}">T Text</button>
                <button type="button" data-tool="eraser" style="${BTN_CSS}">⌫ Erase</button>
            </div>
            <label style="${LBL_CSS}display:flex;align-items:center;gap:0.3rem">Colour
                <input type="color" id="rte-draw-color" value="#0B2E63" style="width:2rem;height:2rem;padding:0;border:1px solid #e2e8f0;border-radius:0.4rem"></label>
            <label style="${LBL_CSS}display:flex;align-items:center;gap:0.3rem">Size
                <input type="range" id="rte-draw-width" min="1" max="12" value="3"></label>
            <label style="${LBL_CSS}display:flex;align-items:center;gap:0.3rem;text-transform:none">
                <input type="checkbox" id="rte-draw-fill"> Fill</label>
        </div>
        <canvas id="rte-draw-canvas" width="880" height="440"
            style="width:100%;border:1.5px solid #cbd5e1;border-radius:0.75rem;cursor:crosshair;touch-action:none;background:#fff"></canvas>
        <div style="display:flex;flex-wrap:wrap;gap:0.5rem;margin-top:0.75rem">
            <button type="button" id="rte-draw-insert" style="${PRIMARY}">Insert</button>
            <button type="button" id="rte-draw-clear" style="${GHOST}">Clear</button>
            <button type="button" id="rte-draw-undo" style="${GHOST}">Undo shape</button>
        </div>`;

    function openDraw(editor) {
        activeEditor = editor;
        modal('rte-draw-modal', '58rem', DRAW_HTML);
        open('rte-draw-modal');
        if (!dCanvas) initDraw();
    }

    function dPos(e) {
        const r = dCanvas.getBoundingClientRect();
        const t = (e.touches && e.touches[0]) || e;
        return [(t.clientX - r.left) * dCanvas.width / r.width,
                (t.clientY - r.top) * dCanvas.height / r.height];
    }
    const dColor = () => document.getElementById('rte-draw-color').value;
    const dWidth = () => +document.getElementById('rte-draw-width').value;
    const dFill = () => document.getElementById('rte-draw-fill').checked;

    function initDraw() {
        dCanvas = document.getElementById('rte-draw-canvas');
        dc = dCanvas.getContext('2d');
        document.querySelectorAll('#rte-draw-tools [data-tool]').forEach(b => {
            b.addEventListener('click', () => {
                document.querySelectorAll('#rte-draw-tools [data-tool]').forEach(x => { x.style.cssText = BTN_CSS; });
                b.style.cssText = BTN_CSS + BTN_ON;
                DC.tool = b.dataset.tool;
            });
        });
        document.querySelector('#rte-draw-tools [data-tool]').style.cssText = BTN_CSS + BTN_ON;
        document.querySelector('#rte-draw-modal [data-rte-close]').onclick = () => close('rte-draw-modal');
        document.getElementById('rte-draw-clear').onclick = () => { DC.shapes = []; redrawDraw(); };
        document.getElementById('rte-draw-undo').onclick = () => { DC.shapes.pop(); redrawDraw(); };
        document.getElementById('rte-draw-insert').onclick = insertDrawing;

        const down = e => {
            e.preventDefault();
            const p = dPos(e);
            if (DC.tool === 'text') {
                const txt = prompt('Text to place:');
                if (txt) { DC.shapes.push({ tool: 'text', p1: p, text: txt, color: dColor(), width: dWidth() }); redrawDraw(); }
                return;
            }
            if (DC.tool === 'eraser') {
                for (let i = DC.shapes.length - 1; i >= 0; i--) {
                    if (hitShape(DC.shapes[i], p)) { DC.shapes.splice(i, 1); redrawDraw(); return; }
                }
                return;
            }
            DC.drawing = true; DC.start = p; DC.cur = p; DC.pen = [p];
        };
        const move = e => {
            if (!DC.drawing) return;
            e.preventDefault();
            DC.cur = dPos(e);
            if (DC.tool === 'pen') DC.pen.push(DC.cur);
            redrawDraw();
        };
        const up = () => {
            if (!DC.drawing) return;
            DC.drawing = false;
            DC.shapes.push({ tool: DC.tool, p1: DC.start, p2: DC.cur, points: DC.pen,
                             color: dColor(), width: dWidth(), fill: dFill() });
            DC.pen = null; DC.cur = null;
            redrawDraw();
        };
        dCanvas.addEventListener('mousedown', down);
        dCanvas.addEventListener('mousemove', move);
        window.addEventListener('mouseup', up);
        dCanvas.addEventListener('touchstart', down, { passive: false });
        dCanvas.addEventListener('touchmove', move, { passive: false });
        dCanvas.addEventListener('touchend', up);
        redrawDraw();
    }

    function hitShape(s, p) {
        const near = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]) < 14;
        if (s.tool === 'pen' && s.points) return s.points.some(q => near(q, p));
        const [x1, y1] = s.p1, [x2, y2] = (s.p2 || s.p1);
        return p[0] > Math.min(x1, x2) - 10 && p[0] < Math.max(x1, x2) + 10 &&
               p[1] > Math.min(y1, y2) - 10 && p[1] < Math.max(y1, y2) + 10;
    }

    function drawShape(ctx, s) {
        ctx.strokeStyle = ctx.fillStyle = s.color;
        ctx.lineWidth = s.width;
        ctx.lineCap = ctx.lineJoin = 'round';
        const [x1, y1] = s.p1, [x2, y2] = (s.p2 || s.p1);
        const w = x2 - x1, h = y2 - y1;
        ctx.beginPath();
        switch (s.tool) {
            case 'pen':
                (s.points || [s.p1, s.p2]).forEach((p, i) => i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]));
                ctx.stroke(); break;
            case 'line':
                ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke(); break;
            case 'arrow': {
                ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
                const a = Math.atan2(h, w), L = 12 + s.width * 2;
                ctx.beginPath();
                ctx.moveTo(x2, y2);
                ctx.lineTo(x2 - L * Math.cos(a - 0.45), y2 - L * Math.sin(a - 0.45));
                ctx.moveTo(x2, y2);
                ctx.lineTo(x2 - L * Math.cos(a + 0.45), y2 - L * Math.sin(a + 0.45));
                ctx.stroke(); break;
            }
            case 'rect':
                s.fill ? ctx.fillRect(x1, y1, w, h) : ctx.strokeRect(x1, y1, w, h); break;
            case 'ellipse':
                ctx.ellipse(x1 + w / 2, y1 + h / 2, Math.abs(w / 2), Math.abs(h / 2), 0, 0, Math.PI * 2);
                s.fill ? ctx.fill() : ctx.stroke(); break;
            case 'triangle':
                ctx.moveTo(x1 + w / 2, y1); ctx.lineTo(x2, y2); ctx.lineTo(x1, y2); ctx.closePath();
                s.fill ? ctx.fill() : ctx.stroke(); break;
            case 'text':
                ctx.font = `bold ${14 + s.width * 4}px system-ui, sans-serif`;
                ctx.fillText(s.text, x1, y1); break;
        }
    }

    function redrawDraw() {
        if (!dc) return;
        dc.clearRect(0, 0, dCanvas.width, dCanvas.height);
        dc.fillStyle = '#fff'; dc.fillRect(0, 0, dCanvas.width, dCanvas.height);
        DC.shapes.forEach(s => drawShape(dc, s));
        if (DC.drawing && DC.start) {
            drawShape(dc, { tool: DC.tool, p1: DC.start, p2: DC.cur, points: DC.pen,
                            color: dColor(), width: dWidth(), fill: dFill() });
        }
    }

    function insertDrawing() {
        if (!DC.shapes.length) { alert('Draw something first.'); return; }
        const url = dCanvas.toDataURL('image/png');
        if (activeEditor) activeEditor.insertContent(`<img src="${url}" alt="Drawing" style="max-width:100%">`);
        close('rte-draw-modal');
    }

    /* ---------------- charts ---------------- */
    let cCanvas = null, cc = null;
    const CHART_COLORS = ['#2563eb', '#16a34a', '#dc2626', '#d97706', '#7c3aed',
                          '#0891b2', '#be185d', '#65a30d', '#ea580c', '#4f46e5'];

    const CHART_HTML = `
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:0.75rem">
            <h3 style="font-weight:900;color:#1e293b">Insert graph / chart</h3>
            <button type="button" data-rte-close style="${GHOST}padding:0.3rem 0.7rem">×</button>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:0.75rem;margin-bottom:0.75rem">
            <label style="${LBL_CSS}">Type
                <select id="rte-chart-type" style="${INP_CSS}">
                    <option value="bar">Bar chart</option><option value="line">Line graph</option><option value="pie">Pie chart</option>
                </select></label>
            <label style="${LBL_CSS}">Title
                <input id="rte-chart-title" style="${INP_CSS}" placeholder="e.g. Rainfall per month"></label>
            <label style="${LBL_CSS}">X-axis label
                <input id="rte-chart-xlabel" style="${INP_CSS}" placeholder="e.g. Month"></label>
            <label style="${LBL_CSS}">Y-axis label
                <input id="rte-chart-ylabel" style="${INP_CSS}" placeholder="e.g. Rainfall (mm)"></label>
            <label style="${LBL_CSS}grid-column:span 2">Categories — one per line
                <textarea id="rte-chart-labels" rows="3" style="${INP_CSS}">A\nB\nC</textarea></label>
            <label style="${LBL_CSS}grid-column:span 2">Values — one per line, matching categories
                <textarea id="rte-chart-values" rows="3" style="${INP_CSS}">10\n24\n17</textarea></label>
        </div>
        <canvas id="rte-chart-canvas" width="760" height="460"
            style="width:100%;border:1.5px solid #cbd5e1;border-radius:0.75rem;background:#fff"></canvas>
        <div style="display:flex;gap:0.5rem;margin-top:0.75rem">
            <button type="button" id="rte-chart-insert" style="${PRIMARY}">Insert</button>
        </div>`;

    function openChart(editor) {
        activeEditor = editor;
        modal('rte-chart-modal', '40rem', CHART_HTML);
        open('rte-chart-modal');
        if (!cCanvas) {
            cCanvas = document.getElementById('rte-chart-canvas');
            cc = cCanvas.getContext('2d');
            document.querySelector('#rte-chart-modal [data-rte-close]').onclick = () => close('rte-chart-modal');
            document.getElementById('rte-chart-insert').onclick = insertChart;
            ['rte-chart-type', 'rte-chart-title', 'rte-chart-xlabel', 'rte-chart-ylabel',
             'rte-chart-labels', 'rte-chart-values'].forEach(id => {
                const el = document.getElementById(id);
                el.addEventListener('input', previewChart);
                el.addEventListener('change', previewChart);
            });
        }
        previewChart();
    }

    const cVal = id => document.getElementById(id).value;
    function chartData() {
        const labels = cVal('rte-chart-labels').split('\n').map(s => s.trim()).filter(Boolean);
        const values = cVal('rte-chart-values').split('\n').map(s => parseFloat(s)).filter(v => !isNaN(v));
        return { labels: labels.slice(0, values.length || labels.length),
                 values: values.slice(0, labels.length || values.length),
                 type: cVal('rte-chart-type'), title: cVal('rte-chart-title'),
                 xlabel: cVal('rte-chart-xlabel'), ylabel: cVal('rte-chart-ylabel') };
    }

    function previewChart() {
        if (!cc) return;
        const d = chartData(), W = cCanvas.width, H = cCanvas.height;
        cc.clearRect(0, 0, W, H);
        cc.fillStyle = '#fff'; cc.fillRect(0, 0, W, H);
        if (!d.labels.length || !d.values.length) {
            cc.fillStyle = '#94a3b8'; cc.font = '16px system-ui';
            cc.fillText('Enter categories and values to preview', 40, H / 2); return;
        }
        const padL = 70, padR = 30, padT = d.title ? 60 : 35, padB = 70;
        const cw = W - padL - padR, ch = H - padT - padB;
        if (d.title) {
            cc.fillStyle = '#0f172a'; cc.font = 'bold 20px system-ui';
            cc.textAlign = 'center'; cc.fillText(d.title, W / 2, 30); cc.textAlign = 'left';
        }
        if (d.type === 'pie') {
            const total = d.values.reduce((a, b) => a + b, 0) || 1;
            const cx = W / 2 - 60, cy = padT + ch / 2, r = Math.min(cw, ch) / 2 - 10;
            let a0 = -Math.PI / 2;
            d.values.forEach((v, i) => {
                const a1 = a0 + v / total * Math.PI * 2;
                cc.beginPath(); cc.moveTo(cx, cy);
                cc.arc(cx, cy, r, a0, a1); cc.closePath();
                cc.fillStyle = CHART_COLORS[i % CHART_COLORS.length]; cc.fill();
                a0 = a1;
            });
            d.labels.forEach((l, i) => {
                cc.fillStyle = CHART_COLORS[i % CHART_COLORS.length];
                cc.fillRect(W - 170, padT + 8 + i * 24, 14, 14);
                cc.fillStyle = '#1e293b'; cc.font = '13px system-ui';
                cc.fillText(`${l} (${d.values[i]})`, W - 150, padT + 20 + i * 24);
            });
            return;
        }
        const max = Math.max(...d.values, 0) * 1.15 || 1;
        cc.strokeStyle = '#94a3b8'; cc.lineWidth = 1.5;
        cc.beginPath(); cc.moveTo(padL, padT); cc.lineTo(padL, padT + ch); cc.lineTo(padL + cw, padT + ch); cc.stroke();
        cc.fillStyle = '#64748b'; cc.font = '12px system-ui';
        for (let i = 0; i <= 4; i++) {
            const v = max * i / 4, y = padT + ch - ch * i / 4;
            cc.fillText(v.toFixed(max < 10 ? 1 : 0), 10, y + 4);
            cc.strokeStyle = '#e2e8f0'; cc.lineWidth = 1;
            cc.beginPath(); cc.moveTo(padL, y); cc.lineTo(padL + cw, y); cc.stroke();
        }
        const n = d.values.length, slot = cw / n;
        if (d.type === 'bar') {
            d.values.forEach((v, i) => {
                const bw = Math.min(slot * 0.6, 70), x = padL + slot * i + (slot - bw) / 2;
                cc.fillStyle = CHART_COLORS[i % CHART_COLORS.length];
                cc.fillRect(x, padT + ch - v / max * ch, bw, v / max * ch);
            });
        } else {
            cc.strokeStyle = '#2563eb'; cc.lineWidth = 2.5; cc.beginPath();
            d.values.forEach((v, i) => {
                const x = padL + slot * (i + 0.5), y = padT + ch - v / max * ch;
                i ? cc.lineTo(x, y) : cc.moveTo(x, y);
            });
            cc.stroke();
            d.values.forEach((v, i) => {
                const x = padL + slot * (i + 0.5), y = padT + ch - v / max * ch;
                cc.beginPath(); cc.arc(x, y, 4, 0, Math.PI * 2);
                cc.fillStyle = '#2563eb'; cc.fill();
            });
        }
        cc.fillStyle = '#1e293b'; cc.font = '12px system-ui'; cc.textAlign = 'center';
        d.labels.forEach((l, i) => cc.fillText(l, padL + slot * (i + 0.5), padT + ch + 20));
        if (d.xlabel) cc.fillText(d.xlabel, padL + cw / 2, H - 14);
        if (d.ylabel) {
            cc.save(); cc.translate(16, padT + ch / 2); cc.rotate(-Math.PI / 2);
            cc.fillText(d.ylabel, 0, 0); cc.restore();
        }
        cc.textAlign = 'left';
    }

    function insertChart() {
        const d = chartData();
        if (!d.labels.length || !d.values.length) { alert('Enter categories and values first.'); return; }
        const url = cCanvas.toDataURL('image/png');
        if (activeEditor) activeEditor.insertContent(`<img src="${url}" alt="${(d.title || 'Chart').replace(/"/g, '')}" style="max-width:100%">`);
        close('rte-chart-modal');
    }

    /* ---------------- TinyMCE bootstrap ---------------- */
    const EXTRA_CHARMAP = [
        [0x00b1, 'plus-minus'], [0x00d7, 'times'], [0x00f7, 'divide'],
        [0x221a, 'square root'], [0x221e, 'infinity'], [0x2248, 'almost equal'],
        [0x2260, 'not equal'], [0x2264, 'less or equal'], [0x2265, 'greater or equal'],
        [0x03c0, 'pi'], [0x03b8, 'theta'], [0x03b1, 'alpha'], [0x03b2, 'beta'],
        [0x0394, 'delta'], [0x03a3, 'sigma'], [0x03bc, 'mu'], [0x03c9, 'omega'],
        [0x00b0, 'degree'], [0x00b2, 'squared'], [0x00b3, 'cubed'],
        [0x00bd, 'half'], [0x00bc, 'quarter'], [0x00be, 'three quarters'],
        [0x2192, 'right arrow'], [0x2190, 'left arrow'], [0x2194, 'both arrow'],
        [0x2234, 'therefore'], [0x2205, 'empty set'], [0x2208, 'element of'],
        [0x222a, 'union'], [0x2229, 'intersection'], [0x2220, 'angle'],
        [0x22a5, 'perpendicular'], [0x2225, 'parallel'], [0x2032, 'prime'],
    ];

    window.initRichEditor = function (selector, opts) {
        opts = opts || {};
        const withDraw = opts.draw !== false, withChart = opts.chart !== false;
        const tools = [withDraw && 'insertdraw', withChart && 'insertchart'].filter(Boolean).join(' ');
        tinymce.init({
            selector,
            base_url: opts.baseUrl,
            suffix: '.min',
            license_key: 'gpl',
            promotion: false,
            branding: false,
            menubar: 'edit insert format table tools',
            plugins: 'advlist autolink lists link image charmap preview anchor searchreplace ' +
                     'visualblocks code insertdatetime table emoticons wordcount autoresize directionality',
            toolbar: 'undo redo | blocks | bold italic underline strikethrough subscript superscript | ' +
                     'forecolor backcolor | alignleft aligncenter alignright | bullist numlist outdent indent | ' +
                     'link image table charmap emoticons | ' + tools + ' | removeformat code preview fullscreen',
            min_height: opts.height || 180,
            autoresize_bottom_margin: 24,
            paste_data_images: true,
            images_upload_handler: uploadHandler(opts.imageMax || 5 * 1024 * 1024),
            content_style: opts.contentStyle ||
                'body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;font-size:15px;color:#1e293b}' +
                ' img{max-width:100%;height:auto} table{border-collapse:collapse}' +
                ' td,th{border:1px solid #94a3b8;padding:4px 10px}' +
                ' blockquote{border-left:4px solid #cbd5e1;margin-left:0;padding-left:1rem;color:#475569}',
            charmap_append: EXTRA_CHARMAP,
            setup(editor) {
                if (withDraw) {
                    editor.ui.registry.addButton('insertdraw', {
                        text: '✏ Draw', tooltip: 'Insert drawing / shapes',
                        onAction: () => openDraw(editor),
                    });
                    editor.ui.registry.addMenuItem('insertdraw', {
                        text: 'Drawing / shapes…', icon: 'edit-image',
                        onAction: () => openDraw(editor),
                    });
                }
                if (withChart) {
                    editor.ui.registry.addButton('insertchart', {
                        text: '📊 Graph', tooltip: 'Insert graph / chart',
                        onAction: () => openChart(editor),
                    });
                    editor.ui.registry.addMenuItem('insertchart', {
                        text: 'Graph / chart…', icon: 'image',
                        onAction: () => openChart(editor),
                    });
                }
            },
            menu: {
                insert: {
                    title: 'Insert',
                    items: 'image link inserttable charmap emoticons hr anchor insertdatetime | ' + tools,
                },
            },
        });
        if (opts.onInit) {
            tinymce.on('AddEditor', e => { if (e.editor && e.editor.getElement() && e.editor.getElement().matches(selector)) opts.onInit(e.editor); });
        }
        return tinymce.get(selector.replace(/^#/, ''));
    };

    /* ---------------- compact inline editor ----------------
     * For short rich-text fields (MCQ options, matching pairs): a floating
     * toolbar on focus with word-style formatting only — bold, italic,
     * underline, sub/superscript, special characters. No block layout:
     * content stays an inline fragment, so no <p> wrappers.
     *
     * Usage:
     *   <div class="opt-ed">…html…</div>
     *   <script>initInlineRichEditor('.opt-ed', {baseUrl});</script>
     *   // or per element: initInlineRichEditor(el, {baseUrl})
     * Read the HTML back with el.innerHTML (e.g. into a hidden input).
     */
    window.initInlineRichEditor = function (target, opts) {
        opts = opts || {};
        tinymce.init({
            selector: typeof target === 'string' ? target : undefined,
            target: typeof target === 'string' ? undefined : target,
            base_url: opts.baseUrl,
            suffix: '.min',
            license_key: 'gpl',
            promotion: false,
            branding: false,
            menubar: false,
            inline: true,
            plugins: 'autolink lists charmap',
            toolbar: 'bold italic underline | subscript superscript | charmap removeformat',
            valid_elements: 'b,strong,i,em,u,sub,sup,span[style],br,a[href|target|title]',
            forced_root_block: false,
            paste_remove_spans: false,
            paste_strip_class_attributes: 'all',
            content_style: 'body{font-family:inherit;font-size:inherit;color:inherit}',
            charmap_append: EXTRA_CHARMAP,
        });
    };
})();
