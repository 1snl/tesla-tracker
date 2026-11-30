function groupRows(rows, key) {
    const groups = new Map();
    for (const row of rows) {
        const value = key(row);
        if (!groups.has(value)) groups.set(value, []);
        groups.get(value).push(row);
    }
    return groups;
}

function average(values) {
    const known = values.filter(Number.isFinite);
    return known.length ? known.reduce((sum, value) => sum + value, 0) / known.length : null;
}

function roundedAverage(values) {
    const value = average(values);
    return value === null ? null : Math.round(value);
}

function dateMillis(date) {
    return Date.parse(date + 'T00:00:00Z');
}

function numericKeys(rows, field) {
    return [...new Set(rows.map(row => row[field]).filter(Number.isFinite))].sort((a, b) => a - b);
}

function readFilterRows(data) {
    return (data.filter_rows || []).map(([model, year, color, mileage, price, source,
        active, added, removed, created, url, version, towbar, winterWheels, range]) => ({
        model, year, color: color?.trim() || 'Okänd', mileage, price, source, active,
        added, removed, created, url, version, towbar, winterWheels, range,
    }));
}

function matchesFilters(row, filters) {
    return (!filters.model || row.model === filters.model)
        && (!filters.yearMin || (Number.isFinite(row.year) && row.year >= Number(filters.yearMin)))
        && (!filters.yearMax || (Number.isFinite(row.year) && row.year <= Number(filters.yearMax)))
        && (!filters.color || row.color === filters.color)
        && (!filters.mileage || (Number.isFinite(row.mileage) && row.mileage <= Number(filters.mileage)))
        && (!filters.priceMin || (Number.isFinite(row.price) && row.price >= Number(filters.priceMin)))
        && (!filters.priceMax || (Number.isFinite(row.price) && row.price <= Number(filters.priceMax)));
}

function usesDetailedHistory(filters) {
    return Boolean(filters.yearMin || filters.yearMax || filters.color || filters.mileage
        || filters.priceMin || filters.priceMax);
}

function timelinePrediction(dates, prices) {
    if (dates.length < 2) return null;
    const xs = dates.map(date => (dateMillis(date) - dateMillis(dates[0])) / 86400000);
    const meanX = average(xs);
    const meanPrice = average(prices);
    const variance = xs.reduce((sum, x) => sum + (x - meanX) ** 2, 0);
    if (!variance) return null;
    const slope = xs.reduce((sum, x, i) => sum + (x - meanX) * (prices[i] - meanPrice), 0) / variance;
    const current = prices.at(-1);
    const prediction = Math.round(meanPrice + slope * (xs.at(-1) + 90 - meanX));
    return {
        current_avg: current, predicted_90d: prediction, direction: slope > 0 ? 'up' : 'down',
        change_pct: current ? (prediction - current) / current * 100 : 0, data_points: dates.length,
    };
}

function filteredTimeline(data, history, filters) {
    const keys = ['price_trends', 'price_prediction', 'supply_trend'];
    if (!usesDetailedHistory(filters)) {
        const model = 'Tesla ' + filters.model;
        return Object.fromEntries(keys.map(key => [key, data[key]?.[model] ? {[model]: data[key][model]} : {}]));
    }
    const [trends, predictions, supply] = keys.map(() => ({}));
    const allDates = Object.keys(history).sort();
    const byModel = new Map();
    for (const date of allDates) {
        for (const [model, price, year, color, mileage] of history[date]) {
            if (!matchesFilters({model, year, price, color: color?.trim() || 'Okänd',
                mileage: mileage === null ? null : mileage / 10}, filters)) continue;
            if (!byModel.has(model)) byModel.set(model, new Map());
            const days = byModel.get(model);
            if (!days.has(date)) days.set(date, []);
            days.get(date).push(price);
        }
    }
    for (const [model, days] of byModel) {
        const label = 'Tesla ' + model;
        const trend = {dates: allDates, avg: [], median: [], count: []};
        for (const date of allDates) {
            const prices = (days.get(date) || []).sort((a, b) => a - b);
            const count = prices.length;
            trend.avg.push(roundedAverage(prices));
            trend.median.push(count ? Math.round((prices[count >> 1] + prices[(count - 1) >> 1]) / 2) : null);
            trend.count.push(count);
        }
        trends[label] = trend;
        supply[label] = {dates: allDates, counts: trend.count};
        const prediction = timelinePrediction(
            allDates.filter((_, i) => trend.count[i]),
            trend.avg.filter(Number.isFinite),
        );
        if (prediction) predictions[label] = prediction;
    }
    return {price_trends: trends, price_prediction: predictions, supply_trend: supply};
}

function buildFilteredData(data, rows, history, filters) {
    const matched = rows.filter(row => matchesFilters(row, filters));
    const active = matched.filter(row => row.active);
    const priced = active.filter(row => Number.isFinite(row.price));
    const prices = priced.map(row => row.price).sort((a, b) => a - b);
    const years = numericKeys(priced, 'year');
    const count = prices.length;
    const countBy = field => Object.fromEntries([...groupRows(active, row => row[field])]
        .map(([key, values]) => [key, values.length]).sort((a, b) => b[1] - a[1]));
    const summary = {
        total: active.length, by_model: countBy('model'), by_source: countBy('source'),
        quick_stats: {
            avg_price: roundedAverage(prices),
            median_price: count ? Math.floor((prices[count >> 1] + prices[(count - 1) >> 1]) / 2) : null,
            min_price: prices[0], max_price: prices.at(-1),
            avg_mileage: roundedAverage(priced.map(row => row.mileage)),
            min_year: years[0], max_year: years.at(-1),
        },
    };
    const scatter_all = data.scatter_all.filter(point => matchesFilters({
        model: point.model.replace(/^Tesla /, ''), year: point.year,
        color: point.color?.trim() || 'Okänd', mileage: point.x, price: point.y,
    }, filters));
    const scatter = Object.fromEntries(groupRows(scatter_all, row => row.model));
    const averages = {}, depreciation = {}, battery_range = {}, market_stats = {};
    const currentYear = Number(data.filter_date.slice(0, 4));
    for (const [model, cars] of groupRows(priced, row => row.model)) {
        const label = 'Tesla ' + model;
        const groups = groupRows(cars.filter(row => Number.isFinite(row.year)), row => row.year);
        const modelYears = [...groups.keys()].sort((a, b) => a - b);
        if (!modelYears.length) continue;
        const modelPrices = modelYears.map(year => roundedAverage(groups.get(year).map(row => row.price)));
        const counts = modelYears.map(year => groups.get(year).length);
        averages[label] = {years: modelYears, prices: modelPrices, counts,
            mileages: modelYears.map(year => average(groups.get(year).map(row => row.mileage)))};
        depreciation[label] = {years: modelYears, prices: modelPrices, counts,
            ages: modelYears.map(year => currentYear - year)};
    }
    for (const [model, cars] of groupRows(active.filter(row => row.range > 0), row => row.model)) {
        const modelYears = numericKeys(cars, 'year');
        const groups = groupRows(cars, row => row.year);
        if (!modelYears.length) continue;
        battery_range['Tesla ' + model] = {years: modelYears,
            ranges: modelYears.map(year => roundedAverage(groups.get(year).map(row => row.range))),
            counts: modelYears.map(year => groups.get(year).length)};
    }
    for (const [model, cars] of groupRows(matched.filter(row => row.removed && row.created), row => row.model)) {
        market_stats['Tesla ' + model] = {sold_count: cars.length, avg_days_on_market: roundedAverage(
            cars.map(row => (dateMillis(row.removed) - dateMillis(row.created)) / 86400000))};
    }
    const equipment = key => [...groupRows(priced, key)].filter(([, values]) => values.length >= 2)
        .map(([label, values]) => ({label, count: values.length, avg_price: roundedAverage(values.map(row => row.price))}));
    const equipment_value = {
        towbar: equipment(row => ['INCLUDED', 'ADDON', 'AVAILABLE'].includes(row.towbar) ? 'Med dragkrok' : 'Utan dragkrok'),
        winter_wheels: equipment(row => ['FRICTION', 'STUDDED'].includes(row.winterWheels) ? 'Med vinterhjul' : 'Utan vinterhjul'),
    };
    const color_stats = equipment(row => row.color).filter(row => row.label !== 'Okänd')
        .map(({label: color, ...row}) => ({color, ...row})).sort((a, b) => b.avg_price - a.avg_price);
    const validDates = matched.filter(row => Number.isFinite(dateMillis(row.created)) && Number.isFinite(row.price));
    function timing(labels, dateIndex) {
        const groups = groupRows(validDates, row => dateIndex(new Date(dateMillis(row.created))));
        return labels.map((label, index) => {
            const cars = groups.get(index) || [];
            return {label, count: cars.length, avg_price: roundedAverage(cars.map(row => row.price))};
        });
    }
    const listing_timing = {
        by_weekday: timing(['Mån', 'Tis', 'Ons', 'Tor', 'Fre', 'Lör', 'Sön'], date => (date.getUTCDay() + 6) % 7),
        by_month: timing(['Jan', 'Feb', 'Mar', 'Apr', 'Maj', 'Jun', 'Jul', 'Aug', 'Sep', 'Okt', 'Nov', 'Dec'], date => date.getUTCMonth()),
    };
    const added = groupRows(matched.filter(row => row.added), row => row.added);
    // Include zero-count days where the tracker ran so its period buttons keep
    // using the same date range when the matching cars are sparse.
    const dates = data.daily_additions.dates;
    const daily_additions = {dates, counts: dates.map(date => added.get(date)?.length || 0)};
    const firstFlowDay = new Date(dateMillis(data.filter_date) - 7 * 86400000).toISOString().slice(0, 10);
    function flow(field) {
        return matched.filter(row => row[field] && row[field] >= firstFlowDay)
            .sort((a, b) => b[field].localeCompare(a[field])).slice(0, 50)
            .map(row => ({...row, date: row[field], mileage_mil: row.mileage}));
    }
    return {summary, scatter_all, scatter, averages, depreciation, battery_range, market_stats,
        equipment_value, color_stats, listing_timing, daily_additions,
        car_flow: {added: flow('added'), removed: flow('removed')},
        ...filteredTimeline(data, history, filters)};
}

async function readFilterHistory(encoded) {
    if (!encoded || typeof DecompressionStream === 'undefined') return {};
    const bytes = Uint8Array.from(atob(encoded), char => char.charCodeAt(0));
    const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
    return new Response(stream).json();
}

function renderFilteredSummary(results, summary, number) {
    const chips = results.querySelector('.hero-counts');
    if (!chips) return;
    chips.replaceChildren();
    function chip(count, label, isTotal = false) {
        const span = document.createElement('span');
        span.className = 'hero-count-chip' + (isTotal ? ' total' : '');
        const strong = document.createElement('strong');
        strong.textContent = number.format(count);
        span.append(strong, ' ' + label);
        chips.append(span);
    }
    chip(summary.total, 'aktiva bilar', true);
    for (const [label, count] of [...Object.entries(summary.by_model), ...Object.entries(summary.by_source)]) {
        chip(count, label);
    }
    const stats = summary.quick_stats;
    const unit = (value, suffix) => value == null ? '–' : number.format(value) + ' ' + suffix;
    const years = !stats.min_year ? '–' : stats.min_year === stats.max_year
        ? stats.min_year : stats.min_year + '–' + stats.max_year;
    const values = [unit(stats.avg_price, 'kr'), unit(stats.median_price, 'kr'),
        unit(stats.min_price, 'kr'), unit(stats.max_price, 'kr'), unit(stats.avg_mileage, 'mil'),
        years, Object.keys(summary.by_source).length];
    results.querySelectorAll('.hero-stat-value').forEach((element, i) => {
        element.textContent = values[i];
    });
}

function showEmptyFilteredResults(results, data) {
    for (const canvas of results.querySelectorAll('canvas')) {
        const chart = Chart.getChart(canvas);
        const hasData = chart?.data.datasets.some(set => set.data.some(value => value != null));
        if (hasData) continue;
        const notice = document.createElement('p');
        notice.className = 'dashboard-chart-empty';
        notice.textContent = 'Ingen data för urvalet.';
        canvas.parentElement.append(notice);
    }
    const predictions = document.getElementById('prediction-cards');
    if (!predictions.childElementCount) {
        predictions.textContent = 'För lite historik för en prognos för urvalet.';
    }
    if (!data.scatter_all.length) {
        document.getElementById('listing-count').textContent = '0 bilar';
        const cell = document.getElementById('listing-body').insertRow().insertCell();
        cell.colSpan = 8;
        cell.textContent = 'Inga annonser matchar urvalet.';
    }
}

function setupDashboardFilters(baseData, renderDashboard) {
    const rows = readFilterRows(baseData);
    const results = document.getElementById('dashboard-results');
    const originalResults = results.cloneNode(true);
    const filterStatus = document.getElementById('dashboard-filter-status');
    const number = new Intl.NumberFormat('sv-SE');
    const selectors = {
        model: document.getElementById('filter-model'),
        yearMin: document.getElementById('filter-year-min'),
        yearMax: document.getElementById('filter-year-max'),
        color: document.getElementById('filter-color'),
        mileage: document.getElementById('filter-mileage'),
        priceMin: document.getElementById('filter-price-min'),
        priceMax: document.getElementById('filter-price-max'),
    };
    const names = field => [...new Set(rows.map(row => row[field]).filter(Boolean))]
        .sort((a, b) => a.localeCompare(b, 'sv'));
    const years = numericKeys(rows, 'year').reverse();
    const options = {
        model: ['Model 3', 'Model Y', 'Model S', 'Model X'],
        yearMin: years,
        yearMax: years,
        color: names('color'),
        mileage: Array.from({length: 40}, (_, i) => (i + 1) * 1000),
    };
    for (const [key, values] of Object.entries(options)) {
        for (const value of values) {
            selectors[key].add(new Option(key === 'mileage' ? number.format(value) + ' mil' : value, value));
        }
    }

    function constrainYears() {
        for (const option of selectors.yearMin.options) {
            option.disabled = Boolean(option.value && selectors.yearMax.value
                && Number(option.value) > Number(selectors.yearMax.value));
        }
        for (const option of selectors.yearMax.options) {
            option.disabled = Boolean(option.value && selectors.yearMin.value
                && Number(option.value) < Number(selectors.yearMin.value));
        }
    }

    let history;
    let renderEvents = new AbortController();
    let selection = 0;
    let priceTimer;
    const openRadars = new Set();
    async function applyFilters() {
        clearTimeout(priceTimer);
        const request = ++selection;
        constrainYears();
        const filters = Object.fromEntries(Object.entries(selectors).map(([key, select]) => [key, select.value]));
        const invalidPrice = !selectors.priceMin.validity.valid || !selectors.priceMax.validity.valid;
        const reversedPrice = filters.priceMin && filters.priceMax && Number(filters.priceMin) > Number(filters.priceMax);
        if (invalidPrice || reversedPrice) {
            filterStatus.hidden = false;
            filterStatus.textContent = invalidPrice ? 'Ange pris i hela kronor, minst 0.'
                : 'Pris från får inte vara högre än pris till.';
            return;
        }
        const filtered = Object.values(filters).some(Boolean);
        const limitedHistory = usesDetailedHistory(filters);
        if (limitedHistory) history ||= readFilterHistory(baseData.filter_history).catch(() => ({}));
        const snapshots = limitedHistory ? await history : {};
        if (request !== selection) return;

        for (const radar of results.querySelectorAll('.model-radar-filters')) {
            if (radar.open) openRadars.add(radar.dataset.model);
            else openRadars.delete(radar.dataset.model);
        }
        results.querySelectorAll('canvas').forEach(canvas => Chart.getChart(canvas)?.destroy());
        renderEvents.abort();
        renderEvents = new AbortController();
        results.replaceChildren(...originalResults.cloneNode(true).childNodes);
        document.getElementById('sidebar-models')?.replaceChildren();

        const data = filtered ? buildFilteredData(baseData, rows, snapshots, filters) : baseData;
        if (filtered) renderFilteredSummary(results, data.summary, number);
        if (filters.model) {
            results.querySelector('#section-scatter .chart-title').textContent = 'Fynd-radar – ' + filters.model;
        }
        filterStatus.hidden = !filtered;
        const firstSnapshot = Object.keys(snapshots).sort()[0];
        const historyNote = limitedHistory
            ? firstSnapshot ? ' Detaljerad trendhistorik finns från ' + firstSnapshot + '.'
                : ' Det finns ingen sådan trendhistorik ännu.'
            : '';
        filterStatus.textContent = filtered
            ? number.format(data.summary.total) + ' aktiva bilar matchar urvalet.' + historyNote
            : '';
        renderDashboard(data, renderEvents.signal, openRadars);
        if (filtered) showEmptyFilteredResults(results, data);
    }

    for (const control of Object.values(selectors)) control.addEventListener('change', applyFilters);
    for (const input of [selectors.priceMin, selectors.priceMax]) {
        input.addEventListener('input', () => {
            clearTimeout(priceTimer);
            priceTimer = setTimeout(applyFilters, 220);
        });
    }
    renderDashboard(baseData, renderEvents.signal, openRadars);
}
