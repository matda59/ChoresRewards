const assert = require('assert');
const fs = require('fs');
const path = require('path');
const logic = require('../static/js/meal_plan_logic.js');

function porridgeRule() {
    return {
        monday: {
            breakfast: { enabled: true, value: 'Porridge' }
        }
    };
}

function monday(value, weeklyChecked, stopWeekly) {
    return {
        weekday: 'monday',
        meal: 'breakfast',
        value: value,
        weeklyChecked: !!weeklyChecked,
        stopWeekly: !!stopWeekly
    };
}

const kept = logic.collectRecurringFromSlots(porridgeRule(), [monday('Toast', false)]);
assert.strictEqual(kept.monday.breakfast.enabled, true);
assert.strictEqual(kept.monday.breakfast.value, 'Porridge');

const renamed = logic.collectRecurringFromSlots(porridgeRule(), [monday('Oats', true)]);
assert.strictEqual(renamed.monday.breakfast.enabled, true);
assert.strictEqual(renamed.monday.breakfast.value, 'Oats');

const stopped = logic.collectRecurringFromSlots(porridgeRule(), [monday('Porridge', false)]);
assert.strictEqual(stopped.monday.breakfast.enabled, false);
assert.strictEqual(stopped.monday.breakfast.value, '');

const clearedOneOff = logic.collectRecurringFromSlots(porridgeRule(), [monday('', false)]);
assert.strictEqual(clearedOneOff.monday.breakfast.enabled, true);
assert.strictEqual(clearedOneOff.monday.breakfast.value, 'Porridge');

const clearedStaple = logic.collectRecurringFromSlots(porridgeRule(), [monday('', false, true)]);
assert.strictEqual(clearedStaple.monday.breakfast.enabled, false);

const swapped = logic.collectRecurringFromSlots(porridgeRule(), [
    monday('Toast', false),
    { weekday: 'tuesday', meal: 'dinner', value: 'Porridge', weeklyChecked: false }
]);
assert.strictEqual(swapped.monday.breakfast.value, 'Porridge');
assert.strictEqual(swapped.monday.breakfast.enabled, true);
assert.strictEqual(swapped.tuesday.dinner.enabled, false);

assert.strictEqual(logic.slotIsWeeklyMeal('Toast', porridgeRule().monday.breakfast), false);
assert.strictEqual(logic.slotIsWeeklyMeal('porridge', porridgeRule().monday.breakfast), true);
assert.strictEqual(logic.slotIsWeeklyMeal('', porridgeRule().monday.breakfast), false);
assert.strictEqual(logic.slotIsWeeklyMeal('Porridge', { enabled: false, value: 'Porridge' }), false);

// 2026-12-05 is a Saturday. This week starts Monday 30 Nov.
const sat = logic.planPickerWeeks('2026-12-05');
assert.strictEqual(sat.thisWeek.start, '2026-11-30');
assert.strictEqual(sat.thisWeek.days.length, 7);
assert.strictEqual(sat.thisWeek.days[0].dayName, 'Monday');
assert.strictEqual(sat.thisWeek.days[0].dateLabel, '30 Nov');
assert.strictEqual(sat.thisWeek.days[0].isPast, true);
assert.strictEqual(sat.thisWeek.days[5].date, '2026-12-05');
assert.strictEqual(sat.thisWeek.days[5].dayName, 'Saturday');
assert.strictEqual(sat.thisWeek.days[5].isToday, true);
assert.strictEqual(sat.thisWeek.days[5].isPast, false);
assert.strictEqual(sat.thisWeek.days[6].isPast, false);
assert.strictEqual(sat.nextWeek.start, '2026-12-07');
assert.strictEqual(sat.nextWeek.days[0].dayName, 'Monday');
assert.strictEqual(sat.nextWeek.days[6].date, '2026-12-13');
assert.strictEqual(sat.nextWeek.days.every(day => !day.isPast && !day.isToday), true);

const mondayWeek = logic.planPickerWeeks('2026-12-07');
assert.strictEqual(mondayWeek.thisWeek.days[0].isToday, true);
assert.strictEqual(mondayWeek.thisWeek.days.some(day => day.isPast), false);

const sunday = logic.planPickerWeeks('2026-12-06');
assert.strictEqual(sunday.thisWeek.days.filter(day => day.isPast).length, 6);
assert.strictEqual(sunday.thisWeek.days[6].isToday, true);

assert.strictEqual(logic.planPickerWeeks('').thisWeek, null);
assert.strictEqual(logic.planPickerWeeks('2026-02-31').thisWeek, null);
assert.strictEqual(logic.mondayOnOrBefore('2026-12-07'), '2026-12-07');
assert.strictEqual(logic.addIsoDays('2026-12-31', 1), '2027-01-01');

const page = fs.readFileSync(path.join(__dirname, '../templates/index.html'), 'utf8');
assert.ok(page.includes("fetch('/api/meal_planner/slot'"));
assert.ok(page.includes('function openPlanMealPicker'));
assert.ok(page.includes('window.addMealToPlanner = openPlanMealPicker'));
assert.ok(!page.includes('No empty slots this week'));

console.log('meal_plan_logic.test.js ok');
