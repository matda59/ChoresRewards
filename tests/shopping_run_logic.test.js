const assert = require('assert');
const fs = require('fs');
const path = require('path');
const logic = require('../static/js/shopping_run_logic.js');

const wraps = {
    wraps: [
        { name: 'Tortillas', store: 'aldi', qty: '6' },
        { name: 'tortillas', store: 'Aldi', qty: '1' },
        { name: 'Chicken', store: 'woolworths', qty: '500g' }
    ]
};

const added = logic.activateMeal([], 'Wraps', wraps);
assert.deepStrictEqual(added, ['wraps']);

const again = logic.activateMeal(['Wraps', 'wraps'], 'wraps', wraps);
assert.deepStrictEqual(again, ['wraps']);
assert.strictEqual(logic.mealIsOnRun('wraps', ['Wraps'], {}), true);

const aldi = logic.mealsForStore(wraps, ['Wraps'], {}, [], 'aldi');
assert.strictEqual(aldi.length, 1);
assert.strictEqual(aldi[0].mealKey, 'wraps');
assert.deepStrictEqual(aldi[0].items.map(item => item.name), ['Tortillas']);

const woolies = logic.mealsForStore(wraps, ['wraps'], {}, [], 'woolworths');
assert.deepStrictEqual(woolies[0].items.map(item => item.name), ['Chicken']);

assert.strictEqual(logic.mealsForStore(wraps, [], {}, [], 'aldi').length, 0);

const planned = logic.mealsForStore(wraps, [], { wraps: 'Wraps' }, [], 'aldi');
assert.strictEqual(planned.length, 1);
assert.strictEqual(logic.plannedLabel({ Wraps: 'Wraps' }, 'wraps'), 'Wraps');

const hidden = logic.mealsForStore(wraps, ['wraps'], {}, ['Wraps'], 'aldi');
assert.strictEqual(hidden.length, 0);
const shown = logic.unhideMeal({ aldi: ['Wraps', 'pasta'], woolworths: ['wraps'] }, 'wraps');
assert.deepStrictEqual(shown.aldi, ['pasta']);
assert.deepStrictEqual(shown.woolworths, []);
assert.strictEqual(
    logic.mealsForStore(wraps, ['wraps'], {}, shown.aldi, 'aldi').length,
    1
);

assert.strictEqual(logic.mealsForStore({ wraps: 'nope' }, ['wraps'], {}, [], 'aldi').length, 0);
assert.strictEqual(logic.mealsForStore({ empty: [] }, ['empty'], {}, [], 'aldi').length, 0);

const parked = {
    id: 'shopping-list-section',
    querySelector(selector) {
        assert.strictEqual(selector, '[id="shopping-aldi-items"]');
        return { id: 'shopping-aldi-items', parked: true };
    }
};
const found = logic.findSectionNode(parked, 'shopping-aldi-items');
assert.strictEqual(found.parked, true);
assert.strictEqual(logic.findSectionNode(parked, 'shopping-list-section'), parked);
assert.strictEqual(logic.findSectionNode(null, 'shopping-stores-row'), null);

const page = fs.readFileSync(path.join(__dirname, '../templates/index.html'), 'utf8');
assert.ok(page.includes("js/shopping_run_logic.js"));
assert.ok(page.includes('const shoppingListSection = document.getElementById(\'shopping-list-section\')'));
assert.ok(page.includes('function shoppingNode(id)'));
assert.ok(page.includes('findSectionNode(shoppingListSection, id)'));
assert.ok(page.includes('logic.activateMeal(shoppingActive, mealKey, mealIngredients)'));
assert.ok(page.includes("event.detail.id !== 'shopping-list-section'"));

const storesRow = page.slice(page.indexOf('function renderStoresRow'), page.indexOf('function renderStoresRow') + 500);
assert.ok(storesRow.includes('shoppingNode(\'shopping-stores-row\')'));
assert.ok(!storesRow.includes('document.getElementById'));

const renderList = page.slice(page.indexOf('function renderShoppingList'), page.indexOf('function renderShoppingList') + 700);
assert.ok(renderList.includes('shoppingNode(`shopping-${store.id}-items`)'));
assert.ok(!renderList.includes('document.getElementById'));

console.log('shopping_run_logic.test.js ok');
