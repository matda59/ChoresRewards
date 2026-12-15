/**
 * Screensaver / Photo Slideshow — idle detection + fullscreen overlay slideshow.
 * Self-contained: injects its own stylesheet + DOM, reads config from the
 * backend, and can be dropped into any page via a single <script> tag.
 *
 * One media element is on screen at a time. The previous video is paused,
 * unloaded (removeAttribute src + load()) and removed before the next starts,
 * so a weak tablet is not decoding two clips plus a crossfade.
 *
 * A clip shorter than the slide interval loops until the slideshow moves on.
 * A longer clip plays through once. Ken Burns, when selected, is one CSS
 * scale on a single image — including on a slow tablet and in lite mode.
 *
 * Gestures while showing:
 *   swipe left  → next photo/video
 *   swipe right → previous photo/video
 *   tap, vertical swipe, pinch, mouse move, wheel, other keys → exit
 */
(function (root, factory) {
    const api = factory();
    if (typeof module === 'object' && module.exports) {
        module.exports = api;
    }
    if (root) root.ScreensaverLogic = api;
})(typeof window !== 'undefined' ? window : this, function () {
    function resolveMotion(transition, options) {
        const chosen = transition || 'kenburns';
        const opts = options || {};
        // One transform. Honour it on a slow display and in lite mode so
        // picking Zoom (Ken Burns) actually moves the photo.
        if (chosen === 'kenburns') return 'kenburns';
        if (opts.lite) return 'none';
        if (opts.simple) return chosen === 'none' ? 'none' : 'fade';
        return chosen;
    }

    function videoPlaybackPlan(clipSeconds, slideSeconds) {
        const slideMs = Math.max(Number(slideSeconds) || 8, 3) * 1000;
        const known = typeof clipSeconds === 'number' && isFinite(clipSeconds) && clipSeconds > 0;
        if (!known) {
            // Duration not ready yet. Loop so the clip cannot freeze, and
            // keep the old safety cap if the length never arrives.
            return { loop: true, holdMs: 5 * 60 * 1000, waitForEnd: false, known: false };
        }
        const clipMs = clipSeconds * 1000;
        if (clipMs + 400 < slideMs) {
            return { loop: true, holdMs: slideMs, waitForEnd: false, known: true };
        }
        return { loop: false, holdMs: clipMs + 1500, waitForEnd: true, known: true };
    }

    // Same check the screensaver uses before it spends frames on a slow tablet.
    // deviceMemory is rounded to a power of two (2 or 4). Two cores or 3 GB
    // and under counts as the Blaupunkt class of board.
    function isLowPowerDevice(nav) {
        const src = nav || {};
        const mem = src.deviceMemory;
        if (typeof mem === 'number' && mem > 0 && mem <= 3) return true;
        const cores = src.hardwareConcurrency;
        if (typeof cores === 'number' && cores > 0 && cores <= 2) return true;
        return false;
    }

    return {
        resolveMotion: resolveMotion,
        videoPlaybackPlan: videoPlaybackPlan,
        isLowPowerDevice: isLowPowerDevice
    };
});

(function () {
    'use strict';

    if (typeof document === 'undefined' || typeof window === 'undefined') return;
    if (window.ChoresScreensaver) return;

    if (window.ScreensaverLogic && window.ScreensaverLogic.isLowPowerDevice(navigator)) {
        document.documentElement.classList.add('cr-lite');
    }

    const CONFIG_URL = '/api/screensaver/config';
    const CHORE_SUMMARY_URL = '/api/screensaver/chore_summary';
    const CONFIG_REFRESH_MS = 5 * 60 * 1000;
    const MOUSE_MOVE_THRESHOLD = 8;
    const SWIPE_MIN_PX = 50;
    const TAP_MAX_PX = 14;
    const ACTIVITY_EVENTS = ['mousedown', 'touchstart', 'wheel', 'scroll'];
    const CHORE_SUMMARY_REFRESH_MS = 2 * 60 * 1000;
    const SHOW_INPUT_GRACE_MS = 450;
    const VIDEO_EXT_RE = /\.(mp4|webm|mov|m4v|ogv)$/i;

    let config = null;
    let overlayEl = null;
    let stageEl = null;
    let order = [];
    let currentOrderIdx = -1;
    let slideTimer = null;
    let clockTimer = null;
    let idleTimer = null;
    let configTimer = null;
    let choreSummaryTimer = null;
    let showing = false;
    let videoPlaying = false;
    let configStale = false;
    let summaryStale = false;
    let lastMouseX = null;
    let lastMouseY = null;
    let forcedPreview = false;
    let slideGen = 0;
    let gesture = null;
    let ignoreInputUntil = 0;
    let skipFails = 0;
    let preloadToken = 0;

    function injectStylesheet() {
        if (document.getElementById('cr-screensaver-css')) return;
        const link = document.createElement('link');
        link.id = 'cr-screensaver-css';
        link.rel = 'stylesheet';
        link.href = '/static/css/screensaver.css?v=20261215a';
        document.head.appendChild(link);
    }

    function lowPowerDevice() {
        return window.ScreensaverLogic.isLowPowerDevice(navigator);
    }

    function liteMode() {
        return !!(config && config.lite);
    }

    function simpleMotion() {
        return liteMode() || lowPowerDevice();
    }

    function motionName() {
        return window.ScreensaverLogic.resolveMotion((config && config.transition) || 'kenburns', {
            lite: liteMode(),
            simple: simpleMotion()
        });
    }

    function applyOverlayMode() {
        // Lite is the screensaver setting or the same low-power check.
        // The class turns off infinite motion on the kitchen screen.
        document.documentElement.classList.toggle('cr-lite', liteMode() || lowPowerDevice());
        if (!overlayEl) return;
        overlayEl.classList.toggle('cr-ss-lite', liteMode());
        overlayEl.classList.toggle('cr-ss-simple', simpleMotion());
    }

    function buildOverlay() {
        if (overlayEl) return overlayEl;
        overlayEl = document.createElement('div');
        overlayEl.id = 'cr-screensaver-overlay';
        overlayEl.innerHTML = `
            <div class="cr-ss-fallback" id="cr-ss-fallback"></div>
            <div class="cr-ss-stage" id="cr-ss-stage"></div>
            <div class="cr-ss-vignette"></div>
            <div class="cr-ss-overlay-info">
                <div class="cr-ss-clock" id="cr-ss-clock"></div>
                <div class="cr-ss-date" id="cr-ss-date"></div>
                <div class="cr-ss-info-panel" id="cr-ss-info-panel" style="display:none;">
                    <div class="cr-ss-people" id="cr-ss-people"></div>
                    <div class="cr-ss-events" id="cr-ss-events"></div>
                </div>
            </div>
            <div class="cr-ss-hint">Swipe for next · Tap to exit</div>
        `;
        document.body.appendChild(overlayEl);
        stageEl = document.getElementById('cr-ss-stage');
        bindOverlayGestures(overlayEl);
        return overlayEl;
    }

    function bindOverlayGestures(el) {
        el.addEventListener('pointerdown', onOverlayPointerDown, { passive: false });
        el.addEventListener('pointermove', onOverlayPointerMove);
        el.addEventListener('pointerup', onOverlayPointerUp);
        el.addEventListener('pointercancel', clearGesture);
    }

    function clearGesture() {
        gesture = null;
    }

    function onOverlayPointerDown(e) {
        if (!showing) return;
        if (Date.now() < ignoreInputUntil) return;
        if (gesture && e.pointerId !== gesture.id) {
            hideScreensaver();
            resetIdleTimer();
            return;
        }
        gesture = { x: e.clientX, y: e.clientY, id: e.pointerId, type: null };
        try { overlayEl.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
        e.preventDefault();
    }

    function onOverlayPointerMove(e) {
        if (!showing || !gesture || e.pointerId !== gesture.id) return;
        if (gesture.type) return;
        const dx = e.clientX - gesture.x;
        const dy = e.clientY - gesture.y;
        const absX = Math.abs(dx);
        const absY = Math.abs(dy);
        if (absX > SWIPE_MIN_PX && absX > absY * 1.15) {
            gesture.type = 'swipe';
            showSlide(dx < 0 ? 1 : -1);
        } else if (absY > SWIPE_MIN_PX && absY > absX * 1.15) {
            gesture.type = 'exit';
            hideScreensaver();
            resetIdleTimer();
        }
    }

    function onOverlayPointerUp(e) {
        if (!gesture || e.pointerId !== gesture.id) return;
        const dx = e.clientX - gesture.x;
        const dy = e.clientY - gesture.y;
        const wasTap = !gesture.type && Math.hypot(dx, dy) <= TAP_MAX_PX;
        const unfinished = !gesture.type;
        gesture = null;
        if (wasTap || unfinished) {
            hideScreensaver();
            resetIdleTimer();
        }
    }

    function fetchConfig() {
        return fetch(CONFIG_URL, { credentials: 'same-origin', cache: 'no-store' })
            .then(res => res.ok ? res.json() : null)
            .then(data => (data && data.success) ? data : null)
            .catch(() => null);
    }

    function shuffle(arr) {
        const a = arr.slice();
        for (let i = a.length - 1; i > 0; i--) {
            const j = Math.floor(Math.random() * (i + 1));
            [a[i], a[j]] = [a[j], a[i]];
        }
        return a;
    }

    function buildOrder() {
        const n = (config && config.photos) ? config.photos.length : 0;
        const indices = Array.from({ length: n }, (_, i) => i);
        order = (config && config.order === 'shuffle') ? shuffle(indices) : indices;
        currentOrderIdx = -1;
    }

    function shouldHoldForTimer() {
        const vt = window.ChoresVisualTimer;
        if (vt && typeof vt.shouldHoldScreensaver === 'function') {
            try { return !!vt.shouldHoldScreensaver(); } catch (err) { /* ignore */ }
        }
        if (!document.getElementById('dashboard-timer-panel') && !document.getElementById('visual-timer')) {
            return false;
        }
        if (document.body.classList.contains('visual-timer-open')) return true;
        if (document.body.classList.contains('play-widget-open')) return true;
        const overlay = document.getElementById('visual-timer-overlay');
        if (overlay && !overlay.hidden) return true;
        const playOverlay = document.getElementById('play-overlay');
        if (playOverlay && !playOverlay.hidden) return true;
        try {
            const saved = JSON.parse(localStorage.getItem('visualTimerState') || '{}');
            return !!(saved && saved.running);
        } catch (err) {
            return false;
        }
    }

    function resetIdleTimer() {
        clearTimeout(idleTimer);
        if (!config || !config.enabled) return;
        if (shouldHoldForTimer()) return;
        idleTimer = setTimeout(showScreensaver, config.idle_timeout * 1000);
    }

    function syncIdle() {
        if (showing && shouldHoldForTimer()) hideScreensaver();
        if (!showing) resetIdleTimer();
    }

    function onActivity(e) {
        if (showing && Date.now() < ignoreInputUntil) return;
        if (showing) {
            if (gesture) return;
            if (overlayEl && overlayEl.contains(e.target) &&
                (e.type === 'mousedown' || e.type === 'touchstart')) {
                return;
            }
            if (e.type === 'mousemove') {
                if (lastMouseX === null) {
                    lastMouseX = e.clientX;
                    lastMouseY = e.clientY;
                    return;
                }
                const dx = Math.abs(e.clientX - lastMouseX);
                const dy = Math.abs(e.clientY - lastMouseY);
                lastMouseX = e.clientX;
                lastMouseY = e.clientY;
                if (dx < MOUSE_MOVE_THRESHOLD && dy < MOUSE_MOVE_THRESHOLD) return;
            }
            hideScreensaver();
        }
        resetIdleTimer();
    }

    function onKeyDown(e) {
        if (showing && Date.now() < ignoreInputUntil) return;
        if (!showing) {
            resetIdleTimer();
            return;
        }
        if (e.key === 'ArrowRight') {
            showSlide(1);
            e.preventDefault();
            return;
        }
        if (e.key === 'ArrowLeft') {
            showSlide(-1);
            e.preventDefault();
            return;
        }
        hideScreensaver();
        resetIdleTimer();
    }

    function updateClock() {
        const clockEl = document.getElementById('cr-ss-clock');
        const dateEl = document.getElementById('cr-ss-date');
        if (!clockEl || !dateEl) return;
        const now = new Date();
        clockEl.textContent = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
        dateEl.textContent = now.toLocaleDateString([], { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' });
    }

    function escapeHtml(str) {
        return String(str).replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
    }

    function renderPeople(people, rewardMode) {
        const el = document.getElementById('cr-ss-people');
        if (!el) return;
        if (!people || !people.length) { el.innerHTML = ''; return; }
        el.innerHTML = people.map(p => {
            const chores = (p.chores || []).map(c => `<li>${escapeHtml(c)}</li>`).join('');
            const status = p.remaining > 0
                ? `<ul class="cr-ss-person-chores">${chores}</ul>`
                : `<div class="cr-ss-person-done"><i class="fas fa-circle-check"></i> All done</div>`;
            const techLine = rewardMode === 'tech_time'
                ? `<div class="cr-ss-person-tech">${escapeHtml(p.name)}: ${escapeHtml(p.tech_time_display || '0m')}</div>`
                : '';
            return `
                <div class="cr-ss-person-card">
                    <img class="cr-ss-person-avatar" src="${escapeHtml(p.avatar || '')}" alt="" style="border-color:${escapeHtml(p.color || '#fff')};">
                    <div class="cr-ss-person-info">
                        <div class="cr-ss-person-name">${escapeHtml(p.name)}</div>
                        ${techLine}
                        ${status}
                    </div>
                </div>`;
        }).join('');
    }

    function renderEvents(events) {
        const el = document.getElementById('cr-ss-events');
        if (!el) return;
        if (!events || !events.length) { el.innerHTML = ''; return; }
        const items = events.map(ev => `
            <li>
                <span class="cr-ss-event-when">${escapeHtml(ev.all_day ? ev.weekday_short : `${ev.weekday_short} ${ev.start_time_display}`)}</span>
                <span class="cr-ss-event-title">${escapeHtml(ev.title)}</span>
            </li>`).join('');
        el.innerHTML = `<div class="cr-ss-events-title"><i class="fas fa-calendar-days"></i> Upcoming</div><ul>${items}</ul>`;
    }

    function updateChoreSummary() {
        const panel = document.getElementById('cr-ss-info-panel');
        if (!panel) return;
        if (!config || !config.overlay_chores) {
            panel.style.display = 'none';
            return;
        }
        if (videoPlaying) {
            summaryStale = true;
            return;
        }
        fetch(CHORE_SUMMARY_URL, { credentials: 'same-origin' })
            .then(res => res.ok ? res.json() : null)
            .then(data => {
                if (!data || !data.success || !showing) return;
                panel.style.display = '';
                renderPeople(data.people, data.reward_mode);
                renderEvents(data.events);
            })
            .catch(() => {});
    }

    function armClock() {
        clearTimeout(clockTimer);
        clockTimer = null;
        if (!showing) return;
        updateClock();
        // The clock has no seconds. One wake-up per minute is enough, and a
        // playing video gets no timer at all.
        if (videoPlaying) return;
        const delay = Math.max(1000, 60000 - (Date.now() % 60000) + 250);
        clockTimer = setTimeout(armClock, delay);
    }

    function armSummary() {
        clearTimeout(choreSummaryTimer);
        choreSummaryTimer = null;
        if (!showing || !config || !config.overlay_chores || videoPlaying) return;
        choreSummaryTimer = setTimeout(() => {
            updateChoreSummary();
            armSummary();
        }, CHORE_SUMMARY_REFRESH_MS);
    }

    function mediaKind(url) {
        const path = String(url || '').split('?')[0].split('#')[0];
        return VIDEO_EXT_RE.test(path) ? 'video' : 'image';
    }

    function releaseElement(el) {
        if (!el) return;
        if (el.tagName === 'VIDEO') {
            try { el.pause(); } catch (err) { /* ignore */ }
            const src = el.getAttribute('src') || '';
            el.removeAttribute('src');
            try { el.load(); } catch (err) { /* ignore */ }
            if (src.indexOf('blob:') === 0) {
                try { URL.revokeObjectURL(src); } catch (err) { /* ignore */ }
            }
        }
        if (el.parentNode) el.parentNode.removeChild(el);
    }

    function clearStage() {
        if (!stageEl) return;
        stageEl.className = 'cr-ss-stage';
        Array.from(stageEl.children).forEach(releaseElement);
        videoPlaying = false;
    }

    function releasePageMedia() {
        document.querySelectorAll('#site-content video').forEach(video => {
            try { video.pause(); } catch (err) { /* ignore */ }
            const src = video.getAttribute('src') || '';
            video.removeAttribute('src');
            try { video.load(); } catch (err) { /* ignore */ }
            if (src.indexOf('blob:') === 0) {
                try { URL.revokeObjectURL(src); } catch (err) { /* ignore */ }
            }
        });
    }

    function setScreensaverActive(active) {
        document.body.classList.toggle('cr-screensaver-active', active);
        document.dispatchEvent(new CustomEvent('cr:screensaver-change', { detail: { active: active } }));
    }

    function peekUrl(step) {
        const photos = (config && config.photos) || [];
        if (!order.length || !photos.length) return '';
        let idx = currentOrderIdx;
        if (idx < 0) idx = 0;
        else idx = (idx + step + order.length) % order.length;
        return photos[order[idx]] || '';
    }

    function preloadAhead(step) {
        if (liteMode() || lowPowerDevice() || videoPlaying) return;
        const url = peekUrl(step);
        if (!url || mediaKind(url) === 'video') return;
        const token = ++preloadToken;
        const img = new Image();
        img.decoding = 'async';
        img.onload = img.onerror = () => {
            if (token !== preloadToken) return;
        };
        img.src = url;
    }

    function applyVideoLoop(videoEl, plan, gen, advance) {
        videoEl.loop = !!plan.loop;
        if (plan.loop) videoEl.setAttribute('loop', '');
        else videoEl.removeAttribute('loop');
        if (plan.loop) {
            // Some tablet browsers ignore the loop attribute and freeze on
            // the last frame. Restart until the slide timer moves on.
            videoEl.addEventListener('ended', function restartClip() {
                if (gen !== slideGen || !showing) return;
                try {
                    videoEl.currentTime = 0;
                    const pending = videoEl.play();
                    if (pending && typeof pending.catch === 'function') pending.catch(function () {});
                } catch (err) { /* ignore */ }
            });
            return;
        }
        if (plan.waitForEnd) {
            videoEl.addEventListener('ended', advance, { once: true });
        }
    }

    function armSlideAdvance(kind, videoEl) {
        clearTimeout(slideTimer);
        slideTimer = null;
        if (!showing) return;
        const slideSeconds = (config && config.slide_duration) || 8;
        const duration = Math.max(slideSeconds, 3) * 1000;
        const gen = slideGen;

        const advance = () => {
            if (gen !== slideGen || !showing) return;
            if (document.hidden) {
                slideTimer = setTimeout(advance, 1000);
                return;
            }
            if (kind === 'video') {
                videoPlaying = false;
                armClock();
                if (summaryStale) {
                    summaryStale = false;
                    updateChoreSummary();
                }
                armSummary();
                if (configStale) {
                    configStale = false;
                    pullConfig();
                }
            }
            showSlide(1);
        };

        if (kind === 'video' && videoEl) {
            const plan = window.ScreensaverLogic.videoPlaybackPlan(videoEl.duration, slideSeconds);
            applyVideoLoop(videoEl, plan, gen, advance);
            slideTimer = setTimeout(advance, plan.holdMs);
            return;
        }

        slideTimer = setTimeout(advance, duration);
    }

    function showFallback() {
        const fallback = document.getElementById('cr-ss-fallback');
        if (fallback) fallback.style.display = '';
        clearStage();
        videoPlaying = false;
    }

    function showSlide(step) {
        const photos = (config && config.photos) || [];
        const fallback = document.getElementById('cr-ss-fallback');
        clearTimeout(slideTimer);
        slideTimer = null;
        if (!photos.length) {
            showFallback();
            return;
        }
        if (!order.length) buildOrder();
        const n = order.length;
        if (!n) return;

        if (currentOrderIdx < 0) {
            currentOrderIdx = step < 0 ? n - 1 : 0;
        } else {
            let next = currentOrderIdx + step;
            if (next >= n) {
                if (config && config.order === 'shuffle') buildOrder();
                next = 0;
            } else if (next < 0) {
                next = n - 1;
            }
            currentOrderIdx = next;
        }

        const url = photos[order[currentOrderIdx]];
        if (!url) return;

        const kind = mediaKind(url);
        if (liteMode() && kind === 'video') {
            skipFails += 1;
            if (skipFails >= photos.length) {
                showFallback();
                return;
            }
            showSlide(step < 0 ? -1 : 1);
            return;
        }

        const gen = ++slideGen;
        const motion = motionName();

        // Drop a playing video before the next file starts decoding. Two
        // decoders plus a full-screen fade is what makes the clip stutter
        // after a few seconds on a weak tablet.
        if (kind === 'video' || videoPlaying) {
            clearStage();
            armClock();
        }

        const skipBroken = () => {
            if (gen !== slideGen) return;
            skipFails += 1;
            if (skipFails >= photos.length) return;
            showSlide(step < 0 ? -1 : 1);
        };

        const reveal = (el, revealedKind) => {
            if (gen !== slideGen || !stageEl) return;
            skipFails = 0;
            if (fallback) fallback.style.display = 'none';
            clearStage();
            stageEl.className = 'cr-ss-stage';
            let shown = el;
            if (revealedKind === 'image' && motion === 'kenburns') {
                // Scale a wrapper, not the replaced <img>. A slow WebView
                // often ignores a transform on the image itself.
                const frame = document.createElement('div');
                frame.className = 'cr-ss-kb';
                frame.appendChild(el);
                const variant = ((currentOrderIdx % 4) + 4) % 4;
                stageEl.classList.add('is-kenburns', 'kb-' + variant);
                const seconds = Math.max((config && config.slide_duration) || 8, 4);
                frame.style.animationDuration = seconds + 's';
                shown = frame;
            } else if (revealedKind === 'image' && motion === 'slide') {
                stageEl.classList.add('is-slide');
            } else if (revealedKind === 'image' && (motion === 'fade' || motion === 'crossfade')) {
                stageEl.classList.add('is-fade');
            }
            stageEl.appendChild(shown);
            videoPlaying = revealedKind === 'video';
            // Set loop before play(), so a short clip cannot end on a frozen frame.
            armSlideAdvance(revealedKind, revealedKind === 'video' ? el : null);
            if (videoPlaying) {
                clearTimeout(clockTimer);
                clockTimer = null;
                clearTimeout(choreSummaryTimer);
                choreSummaryTimer = null;
                try { el.play().catch(() => {}); } catch (err) { /* ignore */ }
            } else {
                armClock();
                armSummary();
                preloadAhead(step < 0 ? -1 : 1);
            }
        };

        if (kind === 'video') {
            const video = document.createElement('video');
            video.className = 'cr-ss-video';
            video.muted = true;
            video.defaultMuted = true;
            video.autoplay = true;
            video.playsInline = true;
            video.setAttribute('playsinline', '');
            video.setAttribute('webkit-playsinline', '');
            video.setAttribute('muted', '');
            video.preload = 'auto';
            video.disablePictureInPicture = true;
            video.controls = false;
            video.src = url;
            const onReady = () => {
                if (gen !== slideGen) {
                    releaseElement(video);
                    return;
                }
                reveal(video, 'video');
            };
            video.addEventListener('loadeddata', onReady, { once: true });
            video.addEventListener('error', () => {
                releaseElement(video);
                skipBroken();
            }, { once: true });
            return;
        }

        const img = new Image();
        img.className = 'cr-ss-photo';
        img.alt = '';
        img.decoding = 'async';
        img.onload = () => reveal(img, 'image');
        img.onerror = skipBroken;
        img.src = url;
    }

    function startSlideshow() {
        buildOrder();
        skipFails = 0;
        showSlide(1);
    }

    function stopSlideshow() {
        clearTimeout(slideTimer);
        slideTimer = null;
        slideGen += 1;
        clearStage();
    }

    function showScreensaver() {
        if (showing) return;
        if (!forcedPreview && (!config || !config.enabled)) return;
        if (!forcedPreview && shouldHoldForTimer()) return;
        buildOverlay();
        applyOverlayMode();
        showing = true;
        gesture = null;
        ignoreInputUntil = Date.now() + SHOW_INPUT_GRACE_MS;
        lastMouseX = null;
        lastMouseY = null;
        releasePageMedia();
        setScreensaverActive(true);
        overlayEl.classList.add('cr-ss-visible');
        const panel = document.getElementById('cr-ss-info-panel');
        if (panel) panel.style.display = 'none';
        armClock();
        updateChoreSummary();
        armSummary();
        startSlideshow();
    }

    function hideScreensaver() {
        if (!showing && !(overlayEl && overlayEl.classList.contains('cr-ss-visible'))) return;
        showing = false;
        forcedPreview = false;
        gesture = null;
        videoPlaying = false;
        if (overlayEl) overlayEl.classList.remove('cr-ss-visible');
        stopSlideshow();
        clearTimeout(clockTimer);
        clockTimer = null;
        clearTimeout(choreSummaryTimer);
        choreSummaryTimer = null;
        setScreensaverActive(false);
        if (configStale) {
            configStale = false;
            pullConfig();
        }
    }

    function pullConfig() {
        if (videoPlaying) {
            configStale = true;
            return;
        }
        fetchConfig().then(cfg => {
            if (!cfg) return;
            const prevPhotos = ((config && config.photos) || []).join('\n');
            const nextPhotos = (cfg.photos || []).join('\n');
            config = cfg;
            applyOverlayMode();
            if (prevPhotos !== nextPhotos) {
                buildOrder();
                if (showing && !videoPlaying) showSlide(1);
            }
            if (!showing) resetIdleTimer();
        });
    }

    function init() {
        injectStylesheet();
        fetchConfig().then(cfg => {
            config = cfg || { enabled: false, photos: [], lite: false };
            resetIdleTimer();
        });
        configTimer = setInterval(pullConfig, CONFIG_REFRESH_MS);

        ACTIVITY_EVENTS.forEach(evt => document.addEventListener(evt, onActivity, { passive: true }));
        document.addEventListener('mousemove', onActivity, { passive: true });
        document.addEventListener('keydown', onKeyDown);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }

    window.ChoresScreensaver = {
        show: showScreensaver,
        hide: hideScreensaver,
        isActive: function () { return showing; },
        syncIdle: syncIdle,
        next: function () { if (showing) showSlide(1); },
        prev: function () { if (showing) showSlide(-1); },
        reload: function () { return pullConfig(); },
        preview: function () {
            forcedPreview = true;
            fetchConfig().then(cfg => {
                config = cfg || {
                    enabled: false,
                    photos: [],
                    idle_timeout: 180,
                    slide_duration: 8,
                    transition: 'kenburns',
                    order: 'shuffle',
                    overlay_clock: true,
                    overlay_chores: false,
                    lite: false
                };
                showScreensaver();
            });
        }
    };
})();
