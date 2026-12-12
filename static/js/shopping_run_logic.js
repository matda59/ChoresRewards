/* Meals on a shopping run, and lookups that still work when a section is parked. */
(function (root, factory) {
    const api = factory();
    if (typeof module === 'object' && module.exports) {
        module.exports = api;
    }
    if (root) root.ShoppingRunLogic = api;
})(typeof window !== 'undefined' ? window : this, function () {
    function normName(value) {
        return String(value || '').trim().toLowerCase();
    }

    function normStore(value) {
        return String(value || '').trim().toLowerCase();
    }

    function canonicalMealKey(mealKey, ingredients) {
        const wanted = normName(mealKey);
        if (!wanted) return '';
        const keys = ingredients && typeof ingredients === 'object' ? Object.keys(ingredients) : [];
        const match = keys.find(function (key) { return normName(key) === wanted; });
        return match || wanted;
    }

    // One entry per meal. "Wraps" and "wraps" are the same meal.
    function activateMeal(active, mealKey, ingredients) {
        const key = canonicalMealKey(mealKey, ingredients);
        const source = Array.isArray(active) ? active : [];
        const next = [];
        const seen = new Set();
        source.forEach(function (item) {
            const same = key && normName(item) === normName(key);
            const id = same ? key : item;
            const marker = normName(id);
            if (!marker || seen.has(marker)) return;
            seen.add(marker);
            next.push(id);
        });
        if (key && !seen.has(normName(key))) next.push(key);
        return next;
    }

    function unhideMeal(hidden, mealKey) {
        const wanted = normName(mealKey);
        const source = hidden && typeof hidden === 'object' ? hidden : {};
        const out = {};
        Object.keys(source).forEach(function (storeId) {
            const rows = source[storeId];
            out[storeId] = Array.isArray(rows)
                ? rows.filter(function (key) { return normName(key) !== wanted; })
                : [];
        });
        return out;
    }

    function plannedLabel(planned, mealKey) {
        const plan = planned && typeof planned === 'object' ? planned : {};
        if (plan[mealKey]) return String(plan[mealKey]);
        const wanted = normName(mealKey);
        if (!wanted) return '';
        if (plan[wanted]) return String(plan[wanted]);
        const hit = Object.keys(plan).find(function (key) {
            return normName(key) === wanted && plan[key];
        });
        return hit ? String(plan[hit]) : '';
    }

    function mealIsOnRun(mealKey, active, planned) {
        const wanted = normName(mealKey);
        if (!wanted) return false;
        const list = Array.isArray(active) ? active : [];
        if (list.some(function (key) { return normName(key) === wanted; })) return true;
        return !!plannedLabel(planned, mealKey);
    }

    // One line per ingredient name at this store. A repeat is not a second item.
    function ingredientLinesForStore(items, storeId) {
        if (!Array.isArray(items)) return [];
        const store = normStore(storeId);
        const seen = new Set();
        const lines = [];
        items.forEach(function (item) {
            if (!item || normStore(item.store) !== store) return;
            const name = String(item.name || '').trim();
            const nameKey = normName(name);
            if (!nameKey || seen.has(nameKey)) return;
            seen.add(nameKey);
            lines.push(item);
        });
        return lines;
    }

    function mealsForStore(ingredients, active, planned, hidden, storeId) {
        const hiddenKeys = new Set((hidden || []).map(normName));
        const source = ingredients && typeof ingredients === 'object' ? ingredients : {};
        return Object.keys(source).filter(function (mealKey) {
            const key = normName(mealKey);
            if (!key || hiddenKeys.has(key)) return false;
            if (!mealIsOnRun(mealKey, active, planned)) return false;
            return ingredientLinesForStore(source[mealKey], storeId).length > 0;
        }).map(function (mealKey) {
            return {
                mealKey: mealKey,
                items: ingredientLinesForStore(source[mealKey], storeId)
            };
        });
    }

    // document.getElementById cannot see a section parked in a DocumentFragment.
    function findSectionNode(section, id) {
        const wanted = String(id || '');
        if (!wanted || !section || typeof section.querySelector !== 'function') return null;
        if (section.id === wanted) return section;
        const escaped = wanted.replace(/\\/g, '\\\\').replace(/"/g, '\\"');
        try {
            return section.querySelector('[id="' + escaped + '"]');
        } catch (err) {
            return null;
        }
    }

    return {
        normName: normName,
        normStore: normStore,
        canonicalMealKey: canonicalMealKey,
        activateMeal: activateMeal,
        unhideMeal: unhideMeal,
        plannedLabel: plannedLabel,
        mealIsOnRun: mealIsOnRun,
        ingredientLinesForStore: ingredientLinesForStore,
        mealsForStore: mealsForStore,
        findSectionNode: findSectionNode
    };
});
