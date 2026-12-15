const assert = require('assert');
const fs = require('fs');
const path = require('path');

const root = path.join(__dirname, '..');
const logic = require('../static/js/screensaver.js');
const css = fs.readFileSync(path.join(root, 'static/css/kiosk.css'), 'utf8');
const screensaverCss = fs.readFileSync(path.join(root, 'static/css/screensaver.css'), 'utf8');
const index = fs.readFileSync(path.join(root, 'templates/index.html'), 'utf8');
const screensaverJs = fs.readFileSync(path.join(root, 'static/js/screensaver.js'), 'utf8');

assert.strictEqual(logic.isLowPowerDevice({ deviceMemory: 2, hardwareConcurrency: 4 }), true);
assert.strictEqual(logic.isLowPowerDevice({ deviceMemory: 1, hardwareConcurrency: 8 }), true);
assert.strictEqual(logic.isLowPowerDevice({ deviceMemory: 3, hardwareConcurrency: 8 }), true);
assert.strictEqual(logic.isLowPowerDevice({ deviceMemory: 4, hardwareConcurrency: 4 }), false);
assert.strictEqual(logic.isLowPowerDevice({ deviceMemory: 8, hardwareConcurrency: 2 }), true);
assert.strictEqual(logic.isLowPowerDevice({ deviceMemory: 4, hardwareConcurrency: 1 }), true);
assert.strictEqual(logic.isLowPowerDevice({}), false);
assert.strictEqual(logic.isLowPowerDevice({ deviceMemory: 0, hardwareConcurrency: 0 }), false);
assert.strictEqual(logic.isLowPowerDevice({ deviceMemory: 4 }), false);

assert.ok(css.includes('BPSMTFDCAL'), 'kiosk stylesheet should name the Blaupunkt');
assert.ok(css.includes('min-width: 1800px') && css.includes('max-width: 2000px'), 'landscape 1920 band');
assert.ok(css.includes('min-height: 1700px') && css.includes('max-height: 2100px'), 'portrait 1920 band');
assert.ok(css.includes('min-width: 1220px') && css.includes('max-width: 1320px'), '240 dpi landscape band');
assert.ok(!/backdrop-filter/.test(css), 'no backdrop-filter on the kiosk');
assert.ok(!/blur\(/.test(css), 'no blur on the kiosk');
assert.ok(css.includes('min-height: 48px'), 'header and list controls need a large tap target');
assert.ok(css.includes('min-height: 52px'), 'redeem stays a large tap target');
assert.ok(css.includes('opacity: 0.72'), 'press feedback is opacity, not a hover lift');
assert.ok(css.includes('html.cr-lite'), 'lite mode is honoured');
assert.ok(css.includes('animation: none !important'), 'looping motion stops in lite mode');
assert.ok(css.includes('.dash-note-del'), 'note delete cannot stay hover-only');
assert.ok(css.includes('grid-template-columns: repeat(auto-fit, minmax(320px, 1fr))'), 'chore columns fill the landscape panel');
assert.ok(css.includes('overflow-x: hidden !important'), 'kanban must not open a sideways scrollbar');

assert.ok(index.includes("filename='css/kiosk.css'"), 'home page loads the kiosk sheet');
assert.ok(index.includes("classList.add('cr-lite')"), 'lite class is set before paint');
assert.ok(index.includes('mem <= 3') && index.includes('cores <= 2'), 'inline check matches the screensaver');
assert.ok(!index.includes('will-change: transform'), 'dashboard cards should not promote a layer each');

assert.ok(screensaverJs.includes('isLowPowerDevice'), 'screensaver uses the shared low-power check');
assert.ok(screensaverJs.includes("classList.toggle('cr-lite'"), 'screensaver lite setting reaches the page');
assert.ok(screensaverCss.includes('scale(1.2)'), 'Ken Burns stays');
assert.ok(screensaverCss.includes('#cr-screensaver-overlay.cr-ss-lite .cr-ss-overlay-info'), 'lite slideshow keeps the clock readable');
assert.ok(!screensaverCss.includes('backdrop-filter'), 'screensaver stays free of backdrop-filter');

console.log('kiosk viewport checks passed');
