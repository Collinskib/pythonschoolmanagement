/* MwalimuEase Visual Feedback widget.
 *
 * Floating "Give Feedback" button → mini menu → optional element-picker
 * (hover highlight + click select) → submission modal. Posts multipart to
 * /feedback/submit/. Only rendered for accounts with FeedbackAccess.enabled.
 */
(function () {
    'use strict';

    var root = document.getElementById('mef-root');
    if (!root) return;

    var cfg = {
        submitUrl: root.getAttribute('data-submit-url'),
        myUrl: root.getAttribute('data-my-url'),
        csrf: (root.querySelector('input[name=csrfmiddlewaretoken]') || {}).value || '',
        h2cUrl: root.getAttribute('data-h2c-url') || '',
    };

    var SENSITIVE = 'input[type=password], input[type=hidden], [data-feedback-sensitive], [data-mef-private]';
    var MAX_TEXT = 280;

    // .slice() can split an emoji/astral char, leaving a lone surrogate that
    // JSON.stringify escapes — the server can't store it in a JSON column.
    function safeSlice(s, n) {
        s = (s || '').slice(0, n);
        var last = s.charCodeAt(s.length - 1);
        if (last >= 0xD800 && last <= 0xDBFF) s = s.slice(0, -1);
        return s;
    }

    var state = {
        picking: false,
        element: null,      // captured element payload
        presetCategory: null,
        h2cLoading: null,   // promise cache
    };

    /* ── helpers ─────────────────────────────────────────────────── */
    function el(tag, cls, html) {
        var n = document.createElement(tag);
        if (cls) n.className = cls;
        if (html != null) n.innerHTML = html;
        return n;
    }
    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function isSensitive(node) {
        return !!(node && node.nodeType === 1 &&
            (node.matches(SENSITIVE) || node.closest(SENSITIVE)));
    }
    function ownWidget(node) {
        return !!(node && node.closest && node.closest('#mef-root, .mef-pick-banner, .mef-hl, .mef-hl-tag'));
    }

    function cssPath(node) {
        var parts = [];
        var cur = node;
        while (cur && cur.nodeType === 1 && parts.length < 6) {
            var part = cur.tagName.toLowerCase();
            if (cur.id) { part += '#' + CSS.escape(cur.id); parts.unshift(part); break; }
            var cls = (cur.getAttribute('class') || '').trim().split(/\s+/)
                .filter(function (c) { return c && c.length < 40; }).slice(0, 2);
            if (cls.length) part += '.' + cls.map(CSS.escape).join('.');
            var parent = cur.parentElement;
            if (parent) {
                var same = Array.prototype.filter.call(
                    parent.children, function (c) { return c.tagName === cur.tagName; });
                if (same.length > 1) part += ':nth-of-type(' + (same.indexOf(cur) + 1) + ')';
            }
            parts.unshift(part);
            cur = parent;
        }
        return parts.join(' > ');
    }

    function stableIdentifier(node) {
        var cur = node;
        while (cur && cur.nodeType === 1) {
            if (cur.getAttribute && cur.getAttribute('data-feedback-id'))
                return 'data-feedback-id=' + cur.getAttribute('data-feedback-id');
            cur = cur.parentElement;
        }
        return '';
    }

    function elementPayload(node) {
        var rect = node.getBoundingClientRect();
        var text = '';
        if (!isSensitive(node)) {
            var tag = node.tagName.toLowerCase();
            if (tag === 'input' || tag === 'textarea' || tag === 'select') {
                text = '[form field — value not captured]';
            } else {
                text = safeSlice(
                    (node.innerText || node.textContent || '')
                        .replace(/\s+/g, ' ').trim(), MAX_TEXT);
            }
        }
        return {
            tag: node.tagName.toLowerCase(),
            text: text,
            type: node.getAttribute && node.getAttribute('type') || '',
            id: node.id || '',
            classes: safeSlice(node.getAttribute('class') || '', 200),
            role: node.getAttribute && node.getAttribute('role') || '',
            ariaLabel: node.getAttribute && node.getAttribute('aria-label') || '',
            rect: { x: Math.round(rect.x), y: Math.round(rect.y),
                    w: Math.round(rect.width), h: Math.round(rect.height) },
            component: stableIdentifier(node),
        };
    }

    function clientPayload() {
        return {
            userAgent: navigator.userAgent,
            screen: { w: window.screen.width, h: window.screen.height },
            viewport: { w: window.innerWidth, h: window.innerHeight },
            devicePixelRatio: window.devicePixelRatio || 1,
            language: navigator.language,
            capturedAt: new Date().toISOString(),
        };
    }

    /* ── screenshot (optional, lazy html2canvas) ───────────────────── */
    function loadHtml2Canvas() {
        if (window.html2canvas) return Promise.resolve(window.html2canvas);
        if (!cfg.h2cUrl) return Promise.reject(new Error('no html2canvas url'));
        if (!state.h2cLoading) {
            state.h2cLoading = new Promise(function (resolve, reject) {
                var s = document.createElement('script');
                s.src = cfg.h2cUrl;
                s.onload = function () { resolve(window.html2canvas); };
                s.onerror = reject;
                document.head.appendChild(s);
            });
        }
        return state.h2cLoading;
    }

    function redactClone(doc) {
        Array.prototype.forEach.call(
            doc.querySelectorAll('input, textarea, select'),
            function (n) {
                if (n.type === 'password') n.value = '••••••••';
                if (n.tagName === 'TEXTAREA' &&
                    n.closest('[data-feedback-sensitive]')) n.value = '[redacted]';
            });
        Array.prototype.forEach.call(
            doc.querySelectorAll('[data-feedback-sensitive], [data-mef-private]'),
            function (n) {
                n.textContent = '[redacted]';
                n.style.background = '#0f172a'; n.style.color = '#0f172a';
            });
    }

    function captureScreenshot(node) {
        return loadHtml2Canvas().then(function (h2c) {
            return h2c(node || document.body, {
                logging: false, useCORS: true, scale: 1,
                ignoreElements: function (n) { return ownWidget(n); },
                onclone: function (doc) { redactClone(doc); },
            });
        }).then(function (canvas) {
            return new Promise(function (resolve) {
                canvas.toBlob(resolve, 'image/png');
            });
        }).catch(function () { return null; });
    }

    /* ── launcher + menu ─────────────────────────────────────────── */
    var launch = document.getElementById('mef-launch');
    var menu = null;

    function toggleMenu(open) {
        if (open === false || (menu && menu.parentNode)) {
            if (menu) menu.remove();
            menu = null;
            return;
        }
        menu = el('div', 'mef-menu');
        menu.setAttribute('role', 'menu');
        menu.innerHTML =
            '<div class="mef-menu-title">Feedback &amp; testing</div>' +
            '<button type="button" class="mef-opt" data-mef="bug">' +
              '<span class="mef-ic mef-ic-bug"><svg fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z"/></svg></span>' +
              '<span>Report a problem<small>Point at what is broken</small></span></button>' +
            '<button type="button" class="mef-opt" data-mef="idea">' +
              '<span class="mef-ic mef-ic-idea"><svg fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9.66 18h4.68M12 3a6 6 0 00-3.5 10.9c.67.52 1.07 1.32 1.14 2.18l.02.32h4.68l.02-.32c.07-.86.47-1.66 1.14-2.18A6 6 0 0012 3z"/></svg></span>' +
              '<span>Suggest an improvement<small>Point at what could be better</small></span></button>' +
            '<button type="button" class="mef-opt" data-mef="general">' +
              '<span class="mef-ic mef-ic-gen"><svg fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 10h8M8 14h5M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/></svg></span>' +
              '<span>Submit general feedback<small>Not tied to one element</small></span></button>' +
            '<div class="mef-menu-foot">' +
              '<a href="' + cfg.myUrl + '">My submissions</a>' +
              '<a href="#" data-mef="close">Close</a></div>';
        document.body.appendChild(menu);
        menu.addEventListener('click', function (e) {
            var btn = e.target.closest('[data-mef]');
            if (!btn) return;
            e.preventDefault();
            var kind = btn.getAttribute('data-mef');
            toggleMenu(false);
            if (kind === 'close') return;
            if (kind === 'general') { openForm(null, null); return; }
            startPicking(kind === 'bug' ? 'BUG' : 'FEATURE');
        });
    }

    launch.addEventListener('click', function (e) {
        e.stopPropagation();
        toggleMenu(menu == null);
    });
    document.addEventListener('click', function (e) {
        if (menu && !menu.contains(e.target) && e.target !== launch) toggleMenu(false);
    });

    /* ── element picker ──────────────────────────────────────────── */
    var hl = null, hlTag = null, banner = null, lastNode = null;

    function startPicking(category) {
        state.picking = true;
        state.presetCategory = category;
        document.body.classList.add('mef-picking');
        hl = el('div', 'mef-hl mef-hidden');
        hlTag = el('div', 'mef-hl-tag mef-hidden');
        banner = el('div', 'mef-pick-banner');
        banner.innerHTML =
            '<span>Click any element to attach it — Esc to cancel</span>' +
            '<button type="button">Cancel</button>';
        banner.querySelector('button').addEventListener('click', stopPicking);
        document.body.append(hl, hlTag, banner);
        document.addEventListener('mousemove', onMove, true);
        document.addEventListener('click', onPick, true);
        document.addEventListener('keydown', onKey, true);
    }

    function stopPicking() {
        state.picking = false;
        document.body.classList.remove('mef-picking');
        [hl, hlTag, banner].forEach(function (n) { if (n) n.remove(); });
        hl = hlTag = banner = lastNode = null;
        document.removeEventListener('mousemove', onMove, true);
        document.removeEventListener('click', onPick, true);
        document.removeEventListener('keydown', onKey, true);
    }

    function onKey(e) {
        if (e.key === 'Escape') { e.stopPropagation(); stopPicking(); }
    }

    function onMove(e) {
        var node = e.target;
        if (!node || ownWidget(node)) return;
        lastNode = node;
        var r = node.getBoundingClientRect();
        hl.classList.remove('mef-hidden');
        hlTag.classList.remove('mef-hidden');
        hl.style.top = r.top + 'px';
        hl.style.left = r.left + 'px';
        hl.style.width = r.width + 'px';
        hl.style.height = r.height + 'px';
        var label = node.tagName.toLowerCase() +
            (node.id ? '#' + node.id : '') +
            (stableIdentifier(node) ? ' · ' + stableIdentifier(node) : '');
        hlTag.textContent = label;
        var tagTop = r.top - 26;
        hlTag.style.top = Math.max(4, tagTop) + 'px';
        hlTag.style.left = Math.min(
            window.innerWidth - 80, Math.max(4, r.left)) + 'px';
    }

    function onPick(e) {
        if (!state.picking || ownWidget(e.target)) return;
        e.preventDefault();
        e.stopPropagation();
        var node = lastNode || e.target;
        var payload = elementPayload(node);
        var preset = state.presetCategory;
        stopPicking();
        state.element = payload;
        openForm(payload, preset, node);
    }

    /* ── submission form ─────────────────────────────────────────── */
    function openForm(elementPayload_, presetCategory, liveNode) {
        state.element = elementPayload_ || null;
        var categories = [
            ['BUG', 'Bug / something is not working'],
            ['DESIGN', 'Design improvement'],
            ['FEATURE', 'Feature request'],
            ['USABILITY', 'Usability improvement'],
            ['PERFORMANCE', 'Performance issue'],
            ['OTHER', 'Other'],
        ];
        var catOpts = categories.map(function (c) {
            var sel = (presetCategory === c[0]) ? ' selected' : '';
            return '<option value="' + c[0] + '"' + sel + '>' + esc(c[1]) + '</option>';
        }).join('');
        var priOpts = ['LOW', 'NORMAL', 'HIGH', 'CRITICAL'].map(function (p) {
            return '<option value="' + p + '"' + (p === 'NORMAL' ? ' selected' : '') + '>' +
                p.charAt(0) + p.slice(1).toLowerCase() + '</option>';
        }).join('');

        var overlay = el('div', 'mef-overlay');
        var dialog = el('div', 'mef-dialog');
        dialog.setAttribute('role', 'dialog');
        dialog.setAttribute('aria-modal', 'true');
        dialog.innerHTML =
            '<h2>Send feedback</h2>' +
            '<p class="mef-sub">Goes straight to the MwalimuEase team.</p>' +
            '<div class="mef-el-chip mef-hidden" data-role="chip">' +
              '<div><div style="font-weight:700" data-role="chip-label"></div>' +
              '<code data-role="chip-path"></code></div>' +
              '<button type="button" title="Remove element" data-role="chip-x">&times;</button>' +
            '</div>' +
            '<div class="mef-err mef-hidden" data-role="err"></div>' +
            '<form data-role="form">' +
              '<div class="mef-row">' +
                '<div class="mef-field"><label>Category</label>' +
                  '<select name="category" required>' + catOpts + '</select></div>' +
                '<div class="mef-field"><label>Priority (your sense)</label>' +
                  '<select name="suggested_priority">' + priOpts + '</select></div>' +
              '</div>' +
              '<div class="mef-field"><label>Title</label>' +
                '<input type="text" name="title" maxlength="200" required ' +
                  'placeholder="Short summary"></div>' +
              '<div class="mef-field"><label>Description</label>' +
                '<textarea name="description" required ' +
                  'placeholder="What is happening? What did you expect? What should change?"></textarea></div>' +
              '<div class="mef-field"><label>Attachments (optional)</label>' +
                '<input type="file" name="attachments" multiple ' +
                  'accept=".png,.jpg,.jpeg,.webp,.gif,.pdf,.txt,.csv,.md,.log,.mp4,.webm,.mov">' +
                '<div class="hint">Screenshots, images, PDFs or short recordings. ' +
                  'Up to 5 files, 15 MB each.</div></div>' +
              '<div class="mef-actions">' +
                '<button type="button" class="mef-btn mef-btn-ghost" data-role="cancel">Cancel</button>' +
                '<button type="submit" class="mef-btn mef-btn-primary" data-role="send">Submit feedback</button>' +
              '</div></form>';
        overlay.appendChild(dialog);
        document.body.appendChild(overlay);

        var chip = dialog.querySelector('[data-role=chip]');
        if (elementPayload_) {
            chip.classList.remove('mef-hidden');
            chip.querySelector('[data-role=chip-label]').textContent =
                'Element: ' + elementPayload_.tag +
                (elementPayload_.id ? '#' + elementPayload_.id : '');
            chip.querySelector('[data-role=chip-path]').textContent =
                elementPayload_.component || cssPath(liveNode) || '';
        }
        chip.querySelector('[data-role=chip-x]').addEventListener('click', function () {
            state.element = null;
            chip.classList.add('mef-hidden');
        });

        function close() { overlay.remove(); }
        overlay.addEventListener('click', function (e) {
            if (e.target === overlay) close();
        });
        dialog.querySelector('[data-role=cancel]').addEventListener('click', close);
        dialog.querySelector('[data-role=form]').addEventListener('submit', function (e) {
            e.preventDefault();
            sendFeedback(dialog, close, liveNode);
        });
        var titleInput = dialog.querySelector('input[name=title]');
        if (titleInput) titleInput.focus();
    }

    function sendFeedback(dialog, close, liveNode) {
        var form = dialog.querySelector('[data-role=form]');
        var errBox = dialog.querySelector('[data-role=err]');
        var sendBtn = dialog.querySelector('[data-role=send]');
        errBox.classList.add('mef-hidden');
        sendBtn.disabled = true;
        sendBtn.textContent = 'Sending…';

        var fd = new FormData(form);
        fd.set('page_url', location.pathname + location.search);
        fd.set('page_title', document.title.slice(0, 250));
        fd.set('client_metadata', JSON.stringify(clientPayload()));
        var el = state.element;
        if (el) {
            fd.set('element_type', el.tag);
            fd.set('element_text', el.text || '');
            fd.set('element_identifier', el.component || '');
            fd.set('element_selector', liveNode ? cssPath(liveNode) : '');
            fd.set('element_metadata', JSON.stringify(el));
        }

        var done = function (blob) {
            if (blob) fd.set('screenshot', blob, 'element.png');
            fetch(cfg.submitUrl, {
                method: 'POST',
                headers: { 'X-CSRFToken': cfg.csrf, 'X-Requested-With': 'XMLHttpRequest' },
                body: fd,
                credentials: 'same-origin',
            }).then(function (r) {
                return r.json().then(function (j) { return { s: r.status, j: j }; })
                    .catch(function () { return { s: r.status, j: null }; });
            })
              .then(function (res) {
                if (res.s === 200 && res.j && res.j.ok) { showDone(dialog, res.j); }
                else {
                    sendBtn.disabled = false;
                    sendBtn.textContent = 'Submit feedback';
                    errBox.textContent = (res.j && res.j.error) ||
                        'Server error (HTTP ' + res.s + ') — please try again.';
                    errBox.classList.remove('mef-hidden');
                }
            }).catch(function () {
                sendBtn.disabled = false;
                sendBtn.textContent = 'Submit feedback';
                errBox.textContent = 'Network error — please try again.';
                errBox.classList.remove('mef-hidden');
            });
        };

        if (el && liveNode) {
            captureScreenshot(liveNode).then(done);
        } else {
            done(null);
        }
    }

    function showDone(dialog, payload) {
        dialog.innerHTML =
            '<div class="mef-done">' +
              '<div class="mef-check"><svg fill="none" stroke="currentColor" viewBox="0 0 24 24">' +
                '<path stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5" d="M5 13l4 4L19 7"/></svg></div>' +
              '<h2>Feedback sent — thank you!</h2>' +
              '<div class="mef-ref">' + esc(payload.reference_id) + '</div>' +
              '<p>Track it any time under “My submissions”.</p>' +
              '<div class="mef-actions" style="justify-content:center;margin-top:1.2rem">' +
                '<a class="mef-btn mef-btn-ghost" href="' + esc(payload.url) + '" ' +
                  'style="text-decoration:none;display:inline-block">View submission</a>' +
                '<button type="button" class="mef-btn mef-btn-primary" data-role="again">Send another</button>' +
              '</div></div>';
        dialog.querySelector('[data-role=again]').addEventListener('click', function () {
            dialog.closest('.mef-overlay').remove();
            toggleMenu(true);
        });
    }
})();
