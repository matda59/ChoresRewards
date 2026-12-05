/* Weekly meals stay on their weekday. A different meal on one date is a one-off. */
(function (root, factory) {
    const api = factory();
    if (typeof module === 'object' && module.exports) {
        module.exports = api;
    }
    if (root) root.MealPlanLogic = api;
})(typeof window !== 'undefined' ? window : this, function () {
    const DAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'];
    const MEALS = ['breakfast', 'lunch', 'dinner'];

    function normalizeMealText(value) {
        return String(value || '').trim();
    }

    function mealTextsMatch(a, b) {
        return normalizeMealText(a).toLowerCase() === normalizeMealText(b).toLowerCase();
    }

    function emptyRecurring() {
        const out = {};
        DAYS.forEach(function (day) {
            out[day] = {};
            MEALS.forEach(function (meal) {
                out[day][meal] = { enabled: false, value: '' };
            });
        });
        return out;
    }

    function cloneRecurring(rules) {
        const out = emptyRecurring();
        DAYS.forEach(function (day) {
            const source = rules && rules[day];
            if (!source || typeof source !== 'object') return;
            MEALS.forEach(function (meal) {
                const prev = source[meal];
                if (!prev || typeof prev !== 'object') return;
                const value = normalizeMealText(prev.value);
                out[day][meal] = { enabled: !!(prev.enabled && value), value: value };
            });
        });
        return out;
    }

    function slotIsWeeklyMeal(value, rule) {
        const text = normalizeMealText(value);
        if (!rule || !rule.enabled || !text) return false;
        return mealTextsMatch(text, rule.value);
    }

    // slots: { weekday, meal, value, weeklyChecked, stopWeekly }
    // weeklyChecked is the Weekly box for this date.
    // stopWeekly is set only when that date's meal is the repeating one and it is cleared.
    function collectRecurringFromSlots(existingRules, slots) {
        const out = cloneRecurring(existingRules);
        (slots || []).forEach(function (slot) {
            if (!slot) return;
            const day = slot.weekday;
            const meal = slot.meal;
            if (!out[day] || !out[day][meal]) return;
            const value = normalizeMealText(slot.value);
            const prev = out[day][meal];
            if (slot.stopWeekly) {
                out[day][meal] = { enabled: false, value: '' };
                return;
            }
            if (slot.weeklyChecked && value) {
                out[day][meal] = { enabled: true, value: value };
                return;
            }
            const same = !!(prev.enabled && prev.value && mealTextsMatch(value, prev.value));
            if (!slot.weeklyChecked && prev.enabled && prev.value && !same) {
                out[day][meal] = { enabled: true, value: prev.value };
                return;
            }
            if (!slot.weeklyChecked && same) {
                out[day][meal] = { enabled: false, value: '' };
                return;
            }
            out[day][meal] = { enabled: false, value: value };
        });
        return out;
    }

    const DAY_NAMES = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
    const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

    function parseIsoDate(iso) {
        const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ''));
        if (!match) return null;
        const year = Number(match[1]);
        const month = Number(match[2]);
        const day = Number(match[3]);
        const date = new Date(year, month - 1, day);
        if (date.getFullYear() !== year || date.getMonth() !== month - 1 || date.getDate() !== day) return null;
        return date;
    }

    function formatIsoDate(date) {
        const month = String(date.getMonth() + 1).padStart(2, '0');
        const day = String(date.getDate()).padStart(2, '0');
        return date.getFullYear() + '-' + month + '-' + day;
    }

    function addIsoDays(iso, days) {
        const date = parseIsoDate(iso);
        if (!date) return '';
        date.setDate(date.getDate() + days);
        return formatIsoDate(date);
    }

    function mondayOnOrBefore(iso) {
        const date = parseIsoDate(iso);
        if (!date) return '';
        const back = (date.getDay() + 6) % 7;
        date.setDate(date.getDate() - back);
        return formatIsoDate(date);
    }

    function weekOfDays(startIso, todayIso) {
        const days = [];
        for (let i = 0; i < 7; i++) {
            const date = addIsoDays(startIso, i);
            const parsed = parseIsoDate(date);
            days.push({
                date: date,
                weekday: DAY_NAMES[i].toLowerCase(),
                dayName: DAY_NAMES[i],
                dateLabel: String(parsed.getDate()).padStart(2, '0') + ' ' + MONTHS[parsed.getMonth()],
                isToday: date === todayIso,
                isPast: date < todayIso
            });
        }
        return days;
    }

    // Fourteen tappable days: Monday-start this week, then the next week.
    // Past days stay in the list so the week still reads as a week.
    function planPickerWeeks(todayIso) {
        const today = String(todayIso || '');
        if (!parseIsoDate(today)) return { today: '', thisWeek: null, nextWeek: null };
        const monday = mondayOnOrBefore(today);
        const nextMonday = addIsoDays(monday, 7);
        return {
            today: today,
            thisWeek: { label: 'This week', start: monday, days: weekOfDays(monday, today) },
            nextWeek: { label: 'Next week', start: nextMonday, days: weekOfDays(nextMonday, today) }
        };
    }

    return {
        normalizeMealText: normalizeMealText,
        mealTextsMatch: mealTextsMatch,
        slotIsWeeklyMeal: slotIsWeeklyMeal,
        collectRecurringFromSlots: collectRecurringFromSlots,
        addIsoDays: addIsoDays,
        mondayOnOrBefore: mondayOnOrBefore,
        planPickerWeeks: planPickerWeeks
    };
});
