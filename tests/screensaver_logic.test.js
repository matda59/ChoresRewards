const assert = require('assert');
const fs = require('fs');
const path = require('path');
const logic = require('../static/js/screensaver.js');

assert.strictEqual(
    logic.resolveMotion('kenburns', { lite: true, simple: true }),
    'kenburns'
);
assert.strictEqual(
    logic.resolveMotion('kenburns', { simple: true }),
    'kenburns'
);
assert.strictEqual(logic.resolveMotion(undefined, { lite: true }), 'kenburns');
assert.strictEqual(logic.resolveMotion('slide', { simple: true }), 'fade');
assert.strictEqual(logic.resolveMotion('crossfade', { simple: true }), 'fade');
assert.strictEqual(logic.resolveMotion('none', { simple: true }), 'none');
assert.strictEqual(logic.resolveMotion('fade', { lite: true }), 'none');
assert.strictEqual(logic.resolveMotion('slide', { lite: true, simple: true }), 'none');
assert.strictEqual(logic.resolveMotion('fade', {}), 'fade');
assert.strictEqual(logic.resolveMotion('slide', {}), 'slide');

const shortClip = logic.videoPlaybackPlan(3, 8);
assert.strictEqual(shortClip.loop, true);
assert.strictEqual(shortClip.waitForEnd, false);
assert.strictEqual(shortClip.holdMs, 8000);

const longerClip = logic.videoPlaybackPlan(20, 8);
assert.strictEqual(longerClip.loop, false);
assert.strictEqual(longerClip.waitForEnd, true);
assert.strictEqual(longerClip.holdMs, 21500);

const matchingClip = logic.videoPlaybackPlan(8, 8);
assert.strictEqual(matchingClip.loop, false);

const unknownClip = logic.videoPlaybackPlan(NaN, 8);
assert.strictEqual(unknownClip.loop, true);
assert.strictEqual(unknownClip.known, false);
assert.strictEqual(unknownClip.holdMs, 5 * 60 * 1000);

const floored = logic.videoPlaybackPlan(1, 1);
assert.strictEqual(floored.holdMs, 3000);
assert.strictEqual(floored.loop, true);

const css = fs.readFileSync(path.join(__dirname, '../static/css/screensaver.css'), 'utf8');
assert.ok(css.includes('scale(1.2)'), 'Ken Burns zoom should be visible');
assert.ok(css.includes('.cr-ss-kb'), 'Ken Burns should animate a wrapper');
assert.ok(
    !css.includes('.cr-ss-simple .cr-ss-stage.is-kenburns'),
    'Low-power mode must not cancel Ken Burns'
);
assert.ok(
    !css.includes('#cr-screensaver-overlay.cr-ss-lite .cr-ss-stage img'),
    'Lite mode must not cancel the Ken Burns image animation'
);

const js = fs.readFileSync(path.join(__dirname, '../static/js/screensaver.js'), 'utf8');
assert.ok(js.includes('videoEl.loop = !!plan.loop'));
assert.ok(js.includes("videoEl.setAttribute('loop', '')"));

const page = fs.readFileSync(path.join(__dirname, '../templates/index.html'), 'utf8');
assert.ok(page.includes('const openMealIngredients = new Set()'));
assert.ok(page.includes('>Plan meal</span>'));
assert.ok(page.includes('>Add to shopping</span>'));
assert.ok(page.includes('aria-expanded'));
assert.ok(page.includes('meal-ingredients-toggle'));
assert.ok(!page.includes('fa-calendar-plus"></i>\';'));
