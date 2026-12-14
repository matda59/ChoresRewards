/**
 * One section on screen at a time.
 *
 * The home page used to be one long document. On a slow calendar tablet that
 * meant laying out chores, meals, the shopping list and the calendar even
 * while the family was looking at the dashboard. The side-nav buttons now
 * show a single section. The others are taken out of the document, so the
 * browser does not style or paint them and their videos are unloaded.
 *
 * Deep links stay on the hash (#kanban, #shopping-list-section, …).
 * The browser Back button returns to the previous section.
 */
(function () {
    'use strict';

    const DEFAULT_VIEW = 'dashboard-section';
    const parked = document.createDocumentFragment();
    const views = new Map();
    let activeId = null;
    let ready = false;

    function navButtons() {
        return Array.from(document.querySelectorAll('#side-nav .side-nav-btn[data-target]'));
    }

    function rootFor(node) {
        const marked = node.closest('[data-app-view]');
        if (marked) return marked;
        const section = node.closest('section');
        if (section && section !== node && !section.id) return section;
        return node;
    }

    function hoistFixedOverlays(root) {
        // Timer, play and profile dialogs are position:fixed. If they stay
        // inside a section, parking that section hides a running timer.
        root.querySelectorAll('[id]').forEach(el => {
            if (el === root) return;
            const fixed = (el.style.position || '').toLowerCase() === 'fixed'
                || el.classList.contains('visual-timer-overlay')
                || el.classList.contains('play-overlay');
            if (fixed && el.parentNode !== document.body) document.body.appendChild(el);
        });
    }

    function releaseViewMedia(root) {
        root.querySelectorAll('video').forEach(video => {
            try { video.pause(); } catch (e) { /* ignore */ }
            const src = video.getAttribute('src') || '';
            video.removeAttribute('src');
            try { video.load(); } catch (e) { /* ignore */ }
            if (src.indexOf('blob:') === 0) {
                try { URL.revokeObjectURL(src); } catch (e) { /* ignore */ }
            }
        });
    }

    function rememberOpen(id, root) {
        const key = root.id || id;
        if (!key) return;
        try {
            const states = JSON.parse(localStorage.getItem('collapsible_states') || '{}');
            states[key] = 'open';
            localStorage.setItem('collapsible_states', JSON.stringify(states));
        } catch (e) { /* ignore */ }
    }

    function reveal(root) {
        if (!root) return;
        root.classList.add('is-active-view');
        // Sections are parked off-document, and Organise is also display:none
        // until adult mode. content-visibility:auto then skips the first paint,
        // so the section looks blank until a full reload. Force a real layout.
        root.style.contentVisibility = 'visible';
        void root.offsetHeight;
    }

    function place(record) {
        const parent = record.parent;
        if (!parent) return;
        if (!(record.root.isConnected && record.root.parentNode === parent)) {
            const next = record.next;
            if (next && next.parentNode === parent) parent.insertBefore(record.root, next);
            else parent.appendChild(record.root);
        }
        reveal(record.root);
    }

    function park(record) {
        if (!record || !record.root) return;
        record.root.style.contentVisibility = '';
        if (!record.root.isConnected) return;
        releaseViewMedia(record.root);
        record.root.classList.remove('is-active-view');
        parked.appendChild(record.root);
    }

    function hashId() {
        let raw = '';
        try {
            raw = decodeURIComponent((location.hash || '').replace(/^#/, ''));
        } catch (e) {
            raw = '';
        }
        if (!raw) return '';
        if (views.has(raw)) return raw;
        const el = document.getElementById(raw);
        if (!el) return '';
        for (const [id, record] of views) {
            if (record.root === el || record.node === el || record.root.contains(el)) return id;
        }
        return '';
    }

    function markNav(id) {
        document.querySelectorAll('#side-nav .side-nav-btn[data-target]').forEach(btn => {
            btn.classList.toggle('side-nav-active', btn.dataset.target === id);
        });
    }

    function registerNode(id) {
        if (!id || views.has(id)) return views.has(id);
        const node = document.getElementById(id);
        if (!node) return false;
        const root = rootFor(node);
        if (!root || !root.parentNode) return false;
        views.set(id, {
            id: id,
            node: node,
            root: root,
            parent: root.parentNode,
            next: root.nextSibling
        });
        return true;
    }

    function registerFromNav() {
        navButtons().forEach(btn => registerNode(btn.dataset.target));
        document.querySelectorAll('[data-app-view][id]').forEach(el => registerNode(el.id));
    }

    function show(id, opts) {
        opts = opts || {};
        if (!views.has(id) && !registerNode(id)) return false;
        const next = views.get(id);
        if (activeId === id && next.root.isConnected) {
            reveal(next.root);
            markNav(id);
            return true;
        }
        if (activeId && views.has(activeId) && activeId !== id) park(views.get(activeId));
        place(next);
        if (next.root.classList && next.root.classList.contains('collapsed')) {
            next.root.classList.remove('collapsed');
            rememberOpen(id, next.root);
        }
        activeId = id;
        markNav(id);
        if (!opts.keepScroll) window.scrollTo(0, 0);
        if (opts.history !== false) {
            const url = location.pathname + location.search + '#' + id;
            if (opts.replace) history.replaceState({ crView: id }, '', url);
            else history.pushState({ crView: id }, '', url);
        }
        document.dispatchEvent(new CustomEvent('cr:viewchange', { detail: { id: id } }));
        return true;
    }

    function init() {
        if (ready) return;
        if (!document.getElementById('side-nav') || !document.getElementById(DEFAULT_VIEW)) {
            init.tries = (init.tries || 0) + 1;
            if (init.tries < 20) setTimeout(init, 50);
            return;
        }
        registerFromNav();
        views.forEach(record => hoistFixedOverlays(record.root));
        if (!views.size) return;
        document.body.classList.add('cr-section-views');
        const boot = document.getElementById('cr-boot-views');
        if (boot) boot.remove();
        document.documentElement.removeAttribute('data-boot-view');

        let initial = hashId() || DEFAULT_VIEW;
        if (!views.has(initial)) initial = DEFAULT_VIEW;
        views.forEach((record, id) => {
            if (id !== initial) park(record);
        });
        ready = true;
        show(initial, { replace: true, history: true });

        window.addEventListener('popstate', () => {
            const fromState = history.state && history.state.crView;
            const id = (fromState && views.has(fromState)) ? fromState : (hashId() || DEFAULT_VIEW);
            show(views.has(id) ? id : DEFAULT_VIEW, { history: false });
        });
        // A click that lands before this script can cancel it still changes
        // the hash. Honour that on the first navigation, not only after reload.
        window.addEventListener('hashchange', () => {
            const id = hashId();
            if (id) show(id, { history: false });
        });
    }

    window.ChoresViews = {
        show: function (id) {
            if (!ready) return false;
            return show(id, {});
        },
        activeId: function () { return activeId; },
        isActive: function (id) {
            if (activeId !== id) return false;
            const record = views.get(id);
            return !!(record && record.root.isConnected);
        },
        ready: function () { return ready; }
    };

    // Run after every other DOMContentLoaded handler. Those handlers bind
    // buttons inside sections that this script then parks.
    function start() {
        setTimeout(init, 0);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
})();
