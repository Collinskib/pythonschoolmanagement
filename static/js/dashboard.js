/* Mwalimu Ease — operations dashboard interactions.
   Everything here is progressive enhancement: the page is fully readable
   without JS. Motion is skipped entirely under prefers-reduced-motion. */
(function () {
  'use strict';

  var reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ---------- count-up tween for KPI hero numbers ---------- */
  function countUp(el) {
    var raw = el.getAttribute('data-countup');
    if (raw === null) return;
    var target = parseFloat(raw);
    if (isNaN(target)) return;
    if (reduced) return; // final value is already rendered server-side
    var isFloat = raw.indexOf('.') !== -1;
    var dur = 800;
    var start = null;
    var suffix = el.getAttribute('data-countup-suffix') || '';
    var moneyFmt = el.getAttribute('data-countup-fmt') === 'money';
    function money(v) {
      if (Math.abs(v) >= 1000000) {
        var m = (v / 1000000).toFixed(2).replace(/\.?0+$/, '');
        return m + 'M';
      }
      if (Math.abs(v) >= 10000) return Math.round(v / 1000) + 'k';
      return Math.round(v).toLocaleString('en-US');
    }
    function fmt(v) {
      if (moneyFmt) return money(v);
      var out = isFloat ? v.toFixed(1) : Math.round(v).toLocaleString('en-US');
      return out + suffix;
    }
    el.firstChild.nodeValue = fmt(0);
    function step(ts) {
      if (!start) start = ts;
      var t = Math.min((ts - start) / dur, 1);
      var eased = 1 - Math.pow(1 - t, 3);
      el.firstChild.nodeValue = fmt(target * eased);
      if (t < 1) requestAnimationFrame(step);
    }
    requestAnimationFrame(step);
  }

  /* ---------- intersection reveals: panels, bars, counters ---------- */
  function armFill(el) {
    var w = el.getAttribute('data-width');
    if (!w) return;
    // Defer one frame so the width transition actually runs.
    requestAnimationFrame(function () {
      requestAnimationFrame(function () { el.style.width = w + '%'; });
    });
  }

  function initReveals() {
    var panels = document.querySelectorAll('.dsh-panel');
    if (!('IntersectionObserver' in window) || reduced) {
      panels.forEach(function (p) {
        p.style.opacity = 1;
        p.style.transform = 'none';
        p.querySelectorAll('[data-width]').forEach(function (el) {
          el.style.width = el.getAttribute('data-width') + '%';
        });
      });
      document.querySelectorAll('[data-countup]').forEach(function (el) {
        // leave server-rendered final values in place
      });
      return;
    }
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        var p = entry.target;
        p.classList.add('in-view');
        p.querySelectorAll('[data-width]').forEach(armFill);
        io.unobserve(p);
      });
    }, { threshold: 0.12 });
    panels.forEach(function (p) { io.observe(p); });

    // KPI counters run on load — they are the hero surface.
    document.querySelectorAll('[data-countup]').forEach(countUp);

    // Ring progress.
    document.querySelectorAll('.dsh-ring-val[data-ring]').forEach(function (el) {
      var target = parseFloat(el.getAttribute('data-ring')) || 0;
      requestAnimationFrame(function () {
        requestAnimationFrame(function () {
          el.style.strokeDashoffset = String(176 - target);
        });
      });
    });
  }

  /* ---------- sticky header shrink ---------- */
  function initHeader() {
    var header = document.querySelector('.dsh-header');
    if (!header) return;
    var onScroll = function () {
      header.classList.toggle('is-scrolled', window.scrollY > 24);
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
  }

  /* ---------- finance area chart hover tooltip ---------- */
  function initFinChart() {
    var chart = document.querySelector('[data-fin-chart]');
    if (!chart) return;
    var svg = chart.querySelector('svg');
    var tip = chart.querySelector('.dsh-chart-tip');
    var dot = chart.querySelector('.dsh-chart-dot');
    if (!svg || !tip) return;
    var raw = chart.getAttribute('data-fin-chart');
    var data;
    try { data = JSON.parse(raw); } catch (e) { return; }
    if (!data || !data.dots || !data.dots.length) return;

    function show(i) {
      var d = data.dots[i];
      if (!d) return;
      if (dot) {
        dot.setAttribute('cx', d.x);
        dot.setAttribute('cy', d.y);
        dot.style.opacity = 1;
      }
      var label = (data.labels[i] || '') + ' — KES ' + Math.round(d.v).toLocaleString('en-US');
      tip.textContent = label;
      var rect = svg.getBoundingClientRect();
      var scaleX = rect.width / data.width;
      tip.style.left = (d.x * scaleX) + 'px';
      tip.style.top = (d.y * (rect.height / data.height)) + 'px';
      tip.style.opacity = 1;
    }
    function hide() {
      tip.style.opacity = 0;
      if (dot) dot.style.opacity = 0;
    }
    svg.addEventListener('mousemove', function (e) {
      var rect = svg.getBoundingClientRect();
      var x = (e.clientX - rect.left) / rect.width * data.width;
      var best = 0, bestDist = Infinity;
      data.dots.forEach(function (d, i) {
        var dist = Math.abs(d.x - x);
        if (dist < bestDist) { bestDist = dist; best = i; }
      });
      show(best);
    });
    svg.addEventListener('mouseleave', hide);
  }

  /* ---------- command palette (Alpine) ---------- */
  var PALETTE_ICONS = {
    'cash': '<rect x="2" y="6" width="20" height="12" rx="2"/><circle cx="12" cy="12" r="2.5"/>',
    'pencil': '<path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5z"/>',
    'user-plus': '<path d="M16 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="8.5" cy="7" r="4"/><line x1="20" y1="8" x2="20" y2="14"/><line x1="23" y1="11" x2="17" y2="11"/>',
    'users': '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>',
    'students': '<path d="M22 10v6M2 10l10-5 10 5-10 5z"/><path d="M6 12v5c3 3 9 3 12 0v-5"/>',
    'calendar': '<rect x="3" y="4" width="18" height="18" rx="2"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/>',
    'chart': '<line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/>',
    'book': '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>',
    'video': '<polygon points="23 7 16 12 23 17 23 7"/><rect x="1" y="5" width="15" height="14" rx="2"/>',
    'bell': '<path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/>',
    'key': '<circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6"/><path d="m15.5 7.5 3 3L22 7l-3-3"/>',
    'settings': '<circle cx="12" cy="12" r="3"/><path d="M12 2v3m0 14v3M2 12h3m14 0h3"/>'
  };

  window.dshCommandPalette = function (actionsJson) {
    return {
      open: false,
      query: '',
      activeIndex: 0,
      actions: actionsJson || [],
      iconSvg(name) {
        var body = PALETTE_ICONS[name] || '<circle cx="12" cy="12" r="9"/>';
        return '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' + body + '</svg>';
      },
      get filtered() {
        var q = this.query.trim().toLowerCase();
        if (!q) return this.actions;
        return this.actions.filter(function (a) {
          var hay = (a.label + ' ' + (a.sub || '') + ' ' + (a.keywords || '')).toLowerCase();
          // simple subsequence-ish match: all tokens must appear
          return q.split(/\s+/).every(function (tok) { return hay.indexOf(tok) !== -1; });
        });
      },
      get grouped() {
        var groups = {};
        var order = [];
        this.filtered.forEach(function (a) {
          var g = a.group || 'Actions';
          if (!groups[g]) { groups[g] = []; order.push(g); }
          groups[g].push(a);
        });
        return order.map(function (g) { return { name: g, items: groups[g] }; });
      },
      openPalette() {
        this.open = true;
        this.query = '';
        this.activeIndex = 0;
        var self = this;
        this.$nextTick(function () {
          var input = document.getElementById('dsh-palette-input');
          if (input) input.focus();
        });
      },
      close() { this.open = false; },
      move(dir) {
        var n = this.filtered.length;
        if (!n) return;
        this.activeIndex = (this.activeIndex + dir + n) % n;
        var self = this;
        this.$nextTick(function () {
          var el = document.querySelector('.dsh-palette-item.active');
          if (el) el.scrollIntoView({ block: 'nearest' });
        });
      },
      go(action) {
        if (action && action.url) window.location.href = action.url;
      },
      goActive() {
        var a = this.filtered[this.activeIndex];
        this.go(a);
      },
      flatIndex(groupIdx, itemIdx) {
        var idx = 0;
        for (var g = 0; g < groupIdx; g++) idx += this.grouped[g].items.length;
        return idx + itemIdx;
      },
      isActive(groupIdx, itemIdx) {
        return this.flatIndex(groupIdx, itemIdx) === this.activeIndex;
      },
      onKey(e) {
        if (!this.open) return;
        if (e.key === 'Escape') { e.preventDefault(); this.close(); }
        else if (e.key === 'ArrowDown') { e.preventDefault(); this.move(1); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); this.move(-1); }
        else if (e.key === 'Enter') { e.preventDefault(); this.goActive(); }
      },
      resetActive() { this.activeIndex = 0; },
    };
  };

  /* ⌘K / Ctrl+K global binding + search pill click */
  function initPaletteKeys() {
    document.querySelectorAll('.dsh-search-btn').forEach(function (btn) {
      btn.addEventListener('click', function () {
        window.dispatchEvent(new CustomEvent('dsh-open-palette'));
      });
    });
    document.addEventListener('keydown', function (e) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        window.dispatchEvent(new CustomEvent('dsh-open-palette'));
      }
      if (e.key === '/' && !/^(input|textarea|select)$/i.test((e.target.tagName || ''))) {
        var paletteOpen = document.querySelector('.dsh-palette-backdrop');
        if (!paletteOpen) {
          e.preventDefault();
          window.dispatchEvent(new CustomEvent('dsh-open-palette'));
        }
      }
    });
  }

  /* ---------- boot ---------- */
  /* greeting letter pop-in — the report card's school-name signature */
  function initGreetingPop() {
    if (reduced) return;
    var el = document.querySelector('.dsh-greet-title');
    if (!el || el.dataset.popped) return;
    el.dataset.popped = '1';
    var text = el.textContent;
    el.textContent = '';
    el.setAttribute('aria-label', text);
    var frag = document.createDocumentFragment();
    Array.prototype.forEach.call(text, function (ch, i) {
      var sp = document.createElement('span');
      sp.className = 'dsh-letter';
      sp.textContent = ch === ' ' ? '\u00a0' : ch;
      sp.style.animationDelay = (i * 28) + 'ms';
      sp.setAttribute('aria-hidden', 'true');
      frag.appendChild(sp);
    });
    el.appendChild(frag);
  }

  document.addEventListener('DOMContentLoaded', function () {
    initReveals();
    initHeader();
    initFinChart();
    initPaletteKeys();
    initGreetingPop();
  });
})();
