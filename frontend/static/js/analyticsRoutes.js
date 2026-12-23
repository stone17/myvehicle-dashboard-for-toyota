(function () {
    const FEET_PER_METER = 3.28084;
    const RADIUS_OPTIONS_M = [50, 100, 200, 300, 500, 1000];
    const ANY_PLACE = '';
    // Metrics summarized for the selected route, in display order.
    const STAT_METRICS = [
        'fuel_consumption_l_100km', 'fuel_liters', 'duration_min', 'distance_km', 'average_speed_kmh',
        'ev_ratio_pct', 'score_global', 'outside_temp_c',
    ];
    const TRIP_METRICS = [
        'duration_min', 'distance_km', 'average_speed_kmh', 'ev_ratio_pct', 'outside_temp_c',
    ];
    const DATE_FORMAT = { day: 'numeric', month: 'short', year: 'numeric' };
    const DATE_TIME_FORMAT = { ...DATE_FORMAT, hour: '2-digit', minute: '2-digit' };

    const t = (key, fallback, placeholders) => window.translateText(`analytics.${key}`, fallback, placeholders);
    const formatDate = (iso, options) => (iso
        ? window.safeLocaleString(iso, undefined, { ...options, timeZone: window.appConfig?.timezone || 'UTC' })
        : '—');
    const formatMetric = (value, spec, withUnit = true) => {
        if (value === null || value === undefined) return '—';
        return withUnit ? `${value.toFixed(spec.decimals)} ${spec.unit}` : value.toFixed(spec.decimals);
    };

    /**
     * Table sorted by clicking its headers; missing values always sort last. Column spec:
     * { key, label, value(row) -> sort value, text(row) -> shown text, title(row)?, numeric? }
     */
    class SortableTable {
        constructor(container, { sortKey, sortDir = 'desc', onRowClick = null, isSelected = null }) {
            this.container = container;
            this.sort = { key: sortKey, dir: sortDir };
            this.onRowClick = onRowClick;
            this.isSelected = isSelected;
            this.columns = [];
            this.rows = [];
        }

        static sortRows(rows, column, dir) {
            const factor = dir === 'asc' ? 1 : -1;
            const isMissing = (v) => v === null || v === undefined;
            return [...rows].sort((a, b) => {
                const [va, vb] = [column.value(a), column.value(b)];
                if (isMissing(va) || isMissing(vb)) return Number(isMissing(va)) - Number(isMissing(vb));
                return (typeof va === 'string' ? va.localeCompare(vb) : va - vb) * factor;
            });
        }

        onHeaderClick(column) {
            const flipped = this.sort.dir === 'asc' ? 'desc' : 'asc';
            this.sort = { key: column.key, dir: this.sort.key === column.key ? flipped : (column.numeric ? 'desc' : 'asc') };
            this.render(this.columns, this.rows);
        }

        buildHeader() {
            const row = document.createElement('tr');
            this.columns.forEach((column) => {
                const th = document.createElement('th');
                th.scope = 'col';
                th.textContent = column.label;
                if (this.sort.key === column.key) th.classList.add(`sorted-${this.sort.dir}`);
                th.addEventListener('click', () => this.onHeaderClick(column));
                row.appendChild(th);
            });
            const thead = document.createElement('thead');
            thead.appendChild(row);
            return thead;
        }

        buildRow(row) {
            const tr = document.createElement('tr');
            this.columns.forEach((column) => {
                const td = document.createElement('td');
                td.textContent = column.text(row);
                if (column.numeric) td.classList.add('num');
                if (column.className) td.classList.add(column.className);
                if (column.title) td.title = column.title(row);
                tr.appendChild(td);
            });
            if (this.onRowClick) {
                tr.classList.add('clickable');
                tr.classList.toggle('selected', Boolean(this.isSelected?.(row)));
                tr.tabIndex = 0;
                tr.addEventListener('click', () => this.onRowClick(row));
                tr.addEventListener('keydown', (event) => {
                    if (event.key === 'Enter') this.onRowClick(row);
                });
            }
            return tr;
        }

        render(columns, rows) {
            this.columns = columns;
            this.rows = rows;
            const sortColumn = columns.find((c) => c.key === this.sort.key);
            const sorted = sortColumn ? SortableTable.sortRows(rows, sortColumn, this.sort.dir) : rows;
            const body = document.createElement('tbody');
            sorted.forEach((row) => body.appendChild(this.buildRow(row)));
            const table = document.createElement('table');
            table.className = 'correlations-table';
            table.append(this.buildHeader(), body);
            const { scrollTop } = this.container;
            this.container.replaceChildren(table);
            this.container.scrollTop = scrollTop;
        }
    }

    /** Pure helpers on the /api/analytics/routes payload. */
    class RouteFilter {
        /** Routes between the chosen places ('' = any); either orientation matches when directions are merged. */
        static visibleRoutes(routes, startId, stopId, bothDirections) {
            const matches = (placeId, wanted) => wanted === ANY_PLACE || String(placeId) === String(wanted);
            return routes.filter((r) => (matches(r.start_place, startId) && matches(r.end_place, stopId))
                || (bothDirections && matches(r.end_place, startId) && matches(r.start_place, stopId)));
        }

        /** Places with the number of listed trips that start or stop there, busiest first. */
        static placesByUse(places, routes) {
            const visits = new Map();
            routes.forEach((r) => new Set([r.start_place, r.end_place]).forEach((id) => {
                visits.set(id, (visits.get(id) || 0) + r.trip_count);
            }));
            return places
                .map((place) => ({ ...place, visits: visits.get(place.id) || 0 }))
                .sort((a, b) => b.visits - a.visits);
        }
    }

    /** "Same trip comparison": lists repeated routes and compares the trips of the selected one. */
    class RoutePanel {
        constructor({ engine, controls, getQueryParams, onStateChange }) {
            const byId = (id) => document.getElementById(`routes-${id}`);
            const { FactorBreakdownChart, FactorScatterChart } = window.AnalyticsChartClasses;
            this.engine = engine;
            this.controls = controls;
            this.getQueryParams = getQueryParams;
            this.onStateChange = onStateChange;
            this.el = {
                start: byId('start'),
                stop: byId('stop'),
                swap: byId('swap-btn'),
                scope: byId('scope'),
                message: byId('message'),
                content: byId('content'),
                title: byId('detail-title'),
                sub: byId('detail-sub'),
                stats: byId('stats'),
                compareSummary: byId('compare-summary'),
            };
            this.distributionChart = new FactorBreakdownChart(byId('distribution-chart'));
            this.compareChart = new FactorScatterChart(byId('compare-chart'));
            this.routeTable = new SortableTable(byId('list'), {
                sortKey: 'trips',
                onRowClick: (route) => this.select(route),
                isSelected: (route) => route.trip_id === this.selectedTripId,
            });
            this.tripTable = new SortableTable(byId('trips'), { sortKey: 'date' });
            this.selectedTripId = null;
            this.list = null; // GET /api/analytics/routes payload
            this.details = null; // GET /api/analytics/routes/{trip_id} payload
            this.loadedQuery = null;
            this.listRequestId = 0;
            this.detailRequestId = 0;
        }

        bind() {
            ['radius', 'bothDirections', 'useFilters'].forEach((key) => {
                this.controls[key].addEventListener('change', () => {
                    this.onStateChange();
                    this.refresh();
                });
            });
            ['metric', 'view', 'compare'].forEach((key) => {
                this.controls[key].addEventListener('change', () => {
                    this.onStateChange();
                    this.renderCharts();
                    this.renderTrips();
                });
            });
            [this.el.start, this.el.stop].forEach((select) => {
                select.addEventListener('change', () => this.onPlaceChange());
            });
            this.el.swap.addEventListener('click', () => {
                [this.el.start.value, this.el.stop.value] = [this.el.stop.value, this.el.start.value];
                this.onPlaceChange();
            });
        }

        populateRadiusOptions() {
            const { radius } = this.controls;
            const previous = radius.value || '100';
            const { isImperial } = this.engine.getUnitFlags();
            radius.replaceChildren(...RADIUS_OPTIONS_M.map((meters) => new Option(
                isImperial ? `${Math.round((meters * FEET_PER_METER) / 10) * 10} ft` : `${meters} m`,
                String(meters)
            )));
            radius.value = previous;
        }

        // --- Data ----------------------------------------------------------------

        buildQuery() {
            const params = this.getQueryParams(this.controls.useFilters.checked);
            params.set('radius_m', this.controls.radius.value);
            params.set('both_directions', String(this.controls.bothDirections.checked));
            return params;
        }

        /** Reloads the route list when the vehicle, the grouping or (if used) the page filters changed. */
        async refresh() {
            const params = this.buildQuery();
            const query = params.toString();
            if (!params.get('vin') || query === this.loadedQuery) return;
            this.loadedQuery = query;
            const requestId = ++this.listRequestId;
            this.detailRequestId++; // Drop details still loading for the previous list.
            if (this.selectedTripId !== null) params.set('selected_trip_id', this.selectedTripId);
            try {
                const list = await window.apiClient.getJson(`/api/analytics/routes?${params.toString()}`);
                if (requestId !== this.listRequestId) return;
                this.list = list;
                this.details = null;
                this.populatePlaces();
                await this.showSelection(list.selected_route);
            } catch (err) {
                if (requestId !== this.listRequestId) return;
                this.loadedQuery = null;
                console.error('Failed to load trip routes:', err);
                window.showErrorToast?.(`Failed to load routes: ${err.message}`);
            }
        }

        async loadDetails() {
            const requestId = ++this.detailRequestId;
            try {
                const details = await window.apiClient.getJson(
                    `/api/analytics/routes/${this.selectedTripId}?${this.buildQuery().toString()}`
                );
                if (requestId !== this.detailRequestId) return;
                this.details = details;
                this.render();
            } catch (err) {
                if (requestId !== this.detailRequestId) return;
                console.error('Failed to load the trips of the route:', err);
                window.showErrorToast?.(`Failed to load the trips of this route: ${err.message}`);
            }
        }

        // --- Selection -------------------------------------------------------------

        visibleRoutes() {
            return RouteFilter.visibleRoutes(
                this.list?.routes || [], this.el.start.value, this.el.stop.value, this.controls.bothDirections.checked
            );
        }

        /** Selects the preferred route if it is listed, otherwise the most driven one. */
        async showSelection(preferredTripId) {
            const visible = this.visibleRoutes();
            const route = visible.find((r) => r.trip_id === preferredTripId) || visible[0];
            if (!route) {
                this.details = null;
                this.render();
                return;
            }
            await this.select(route);
        }

        async select(route) {
            this.selectedTripId = route.trip_id;
            this.onStateChange();
            this.render();
            if (this.details?.route.trip_id !== route.trip_id) await this.loadDetails();
        }

        onPlaceChange() {
            this.showSelection(this.selectedTripId);
        }

        /** Rebuilds the start/stop selects; place numbers change with the radius, so choices are kept by name. */
        populatePlaces() {
            const places = RouteFilter.placesByUse(this.list.places, this.list.routes);
            [this.el.start, this.el.stop].forEach((select) => {
                const previousLabel = select.selectedOptions[0]?.dataset.place;
                select.replaceChildren(new Option(t('routes_any_place', '[Any]'), ANY_PLACE));
                places.forEach((place) => {
                    const option = new Option(`${place.label} (${place.visits})`, String(place.id));
                    option.dataset.place = place.label;
                    select.appendChild(option);
                });
                select.value = String(places.find((p) => p.label === previousLabel)?.id ?? ANY_PLACE);
            });
        }

        // --- Rendering -------------------------------------------------------------

        render() {
            if (!this.list) return;
            const visible = this.visibleRoutes();
            // Either orientation already matches when directions are merged.
            this.el.swap.disabled = this.controls.bothDirections.checked;
            this.el.start.options[0].textContent = t('routes_any_place', '[Any]');
            this.el.stop.options[0].textContent = t('routes_any_place', '[Any]');
            this.el.content.classList.toggle('hidden', visible.length === 0);
            this.el.message.classList.toggle('hidden', visible.length > 0);
            this.el.message.textContent = t('routes_empty', 'No trip was driven at least twice with these settings. Try a larger radius.');
            this.el.scope.textContent = [
                t('routes_scope', '{routes} repeated routes', { routes: visible.length }),
                t('routes_scope_single', '{count} driven only once', { count: this.list.single_trip_count }),
                this.list.unlocated_count > 0
                    ? t('routes_scope_unlocated', '{count} trips without position', { count: this.list.unlocated_count })
                    : null,
            ].filter(Boolean).join(' · ');
            if (visible.length === 0) return;

            this.renderRouteList(visible);
            this.renderDetails();
        }

        renderRouteList(routes) {
            const flags = this.engine.getUnitFlags();
            const defs = this.engine.getDefinitions(flags);
            const labels = new Map(this.list.places.map((p) => [p.id, p.label]));
            const metricColumn = (key, field, label) => ({
                key,
                label,
                numeric: true,
                value: (r) => this.engine.convertCanonicalValue(r[field], defs[key], flags),
                text: (r) => formatMetric(this.engine.convertCanonicalValue(r[field], defs[key], flags), defs[key]),
            });
            const placeColumn = (key, field, label) => ({
                key,
                label,
                className: 'place-cell',
                value: (r) => labels.get(r[field]),
                text: (r) => labels.get(r[field]),
                title: (r) => labels.get(r[field]),
            });
            this.routeTable.render([
                placeColumn('start', 'start_place', t('routes_col_start', 'Start')),
                placeColumn('stop', 'end_place', t('routes_col_stop', 'Stop')),
                {
                    key: 'trips',
                    label: t('trips_label', 'Trips'),
                    numeric: true,
                    value: (r) => r.trip_count,
                    text: (r) => (r.trip_count === r.total_count ? String(r.trip_count) : `${r.trip_count} / ${r.total_count}`),
                },
                metricColumn('distance_km', 'average_distance_km', defs.distance_km.label),
                metricColumn('fuel_consumption_l_100km', 'fuel_consumption_l_100km', defs.fuel_consumption_l_100km.label),
            ], routes);
        }

        renderDetails() {
            const isCurrent = this.details?.route.trip_id === this.selectedTripId;
            this.el.content.classList.toggle('is-loading', !isCurrent);
            if (!isCurrent) return;
            const { route, start, end } = this.details;
            const arrow = route.reverse_count > 0 ? '⇄' : '→';
            this.el.title.textContent = `${start.label} ${arrow} ${end.label}`;
            this.el.sub.textContent = [
                `${route.trip_count} ${t('trips_word', 'trips')}`,
                route.reverse_count > 0
                    ? t('routes_direction_counts', '{there} there, {back} back', {
                        there: route.trip_count - route.reverse_count, back: route.reverse_count,
                    })
                    : null,
                `${formatDate(route.first_trip, DATE_FORMAT)} – ${formatDate(route.last_trip, DATE_FORMAT)}`,
            ].filter(Boolean).join(' · ');
            this.renderStats();
            this.renderCharts();
            this.renderTrips();
        }

        renderStats() {
            const flags = this.engine.getUnitFlags();
            const defs = this.engine.getDefinitions(flags);
            const row = (tag, texts) => {
                const tr = document.createElement('tr');
                texts.forEach((text, index) => {
                    const cell = document.createElement(tag);
                    cell.textContent = text;
                    if (index > 0) cell.className = 'num';
                    tr.appendChild(cell);
                });
                return tr;
            };
            const thead = document.createElement('thead');
            thead.appendChild(row('th', [
                t('routes_col_metric', 'Metric'), t('routes_col_average', 'Average'), t('median', 'Median'),
                t('typical_range', 'Typical (25–75%)'), t('routes_col_range', 'Min – Max'),
            ]));
            const tbody = document.createElement('tbody');
            STAT_METRICS.forEach((key) => {
                const spec = defs[key];
                const spread = this.engine.computeSpread(this.details.trips, key, defs, flags);
                if (!spread) return;
                const range = (lo, hi) => `${formatMetric(lo, spec, false)} – ${formatMetric(hi, spec, false)}`;
                tbody.appendChild(row('td', [
                    `${spec.label} (${spec.unit})`,
                    formatMetric(spread.mean, spec, false),
                    formatMetric(spread.median, spec, false),
                    range(spread.p25, spread.p75),
                    range(spread.min, spread.max),
                ]));
            });
            const table = document.createElement('table');
            table.className = 'correlations-table routes-stats-table';
            table.append(thead, tbody);
            this.el.stats.replaceChildren(table);
        }

        renderCharts() {
            if (!this.details) return;
            const flags = this.engine.getUnitFlags();
            const defs = this.engine.getDefinitions(flags);
            const metric = defs[this.controls.metric.value];
            const emptyText = t('no_data', 'No trip data matches the current filters.');
            this.renderDistribution(metric, defs, flags, emptyText);
            this.renderComparison(metric, defs[this.controls.compare.value], defs, flags, emptyText);
        }

        renderDistribution(metric, defs, flags, emptyText) {
            const { trips } = this.details;
            const view = this.controls.view;
            if (view.value === 'histogram') {
                const { bins, total } = this.engine.computeHistogram(trips, metric.key, defs, flags);
                this.distributionChart.render({ mode: 'histogram', bins, total, targetSpec: metric, emptyText });
                return;
            }
            this.distributionChart.render({
                mode: 'calendar',
                buckets: this.engine.computeFactorBreakdown(trips, view.value, metric.key, defs, flags),
                groupLabel: view.selectedOptions[0]?.textContent || '',
                targetSpec: metric,
                emptyText,
            });
        }

        /** Selected metric of every trip on the route against another parameter (e.g. temperature). */
        renderComparison(metric, factor, defs, flags, emptyText) {
            const points = this.details.trips.map((trip) => ({
                x: this.engine.extractDisplayValue(trip, factor.key, defs, flags),
                y: this.engine.extractDisplayValue(trip, metric.key, defs, flags),
                label: formatDate(trip.start_timestamp, DATE_TIME_FORMAT),
            })).filter((p) => p.x !== null && p.y !== null);
            const analysis = this.engine.analyzeScatter(points, { xSpec: factor, ySpec: metric });
            this.compareChart.render({
                analysis, xSpec: factor, ySpec: metric, showTrendline: true, showBinnedCurve: true, emptyText,
            });

            const strength = this.engine.describeStrength(analysis.pearsonR);
            const result = strength
                ? `r = ${analysis.pearsonR >= 0 ? '+' : ''}${analysis.pearsonR.toFixed(2)} (${t(`strength_${strength.key}`, strength.fallback)})`
                : t('not_enough_data', 'not enough data');
            this.el.compareSummary.textContent = `${t('correlation', 'Correlation')}: ${result}  ·  ${analysis.n} ${t('trips_word', 'trips')}`;
        }

        /** Individual trips with the selected metric and its deviation from the route's median. */
        renderTrips() {
            if (!this.details) return;
            const flags = this.engine.getUnitFlags();
            const defs = this.engine.getDefinitions(flags);
            const metric = defs[this.controls.metric.value];
            const display = (trip, key) => this.engine.extractDisplayValue(trip, key, defs, flags);
            const median = this.engine.computeSpread(this.details.trips, metric.key, defs, flags)?.median ?? null;
            const deviation = (trip) => {
                const value = display(trip, metric.key);
                return value === null || median === null ? null : value - median;
            };
            const metricColumn = (key) => ({
                key,
                label: defs[key].label,
                numeric: true,
                value: (trip) => display(trip, key),
                text: (trip) => formatMetric(display(trip, key), defs[key]),
            });
            const columns = [{
                key: 'date',
                label: t('routes_col_date', 'Date'),
                value: (trip) => new Date(trip.start_timestamp).getTime(),
                text: (trip) => formatDate(trip.start_timestamp, DATE_TIME_FORMAT),
            }];
            if (this.details.route.reverse_count > 0) {
                columns.push({
                    key: 'direction',
                    label: t('routes_col_direction', 'Direction'),
                    value: (trip) => Number(trip.reversed),
                    text: (trip) => (trip.reversed ? `← ${t('routes_back', 'Back')}` : `→ ${t('routes_there', 'There')}`),
                });
            }
            columns.push(metricColumn(metric.key), {
                key: 'deviation',
                label: t('routes_col_deviation', 'vs. median'),
                numeric: true,
                value: deviation,
                text: (trip) => {
                    const diff = deviation(trip);
                    return diff === null ? '—' : `${diff > 0 ? '+' : ''}${formatMetric(diff, metric)}`;
                },
            });
            TRIP_METRICS.filter((key) => key !== metric.key).forEach((key) => columns.push(metricColumn(key)));
            this.tripTable.render(columns, this.details.trips);
        }
    }

    window.RouteFilter = RouteFilter;
    window.SortableTable = SortableTable;
    window.RoutePanel = RoutePanel;
})();
