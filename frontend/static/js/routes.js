document.addEventListener('DOMContentLoaded', () => {
    const STORAGE_KEY = 'vehicle_routes_state_v1';
    const FEET_PER_METER = 3.28084;
    const RADIUS_OPTIONS_M = [50, 100, 200, 300, 500, 1000];
    const { ANY_PLACE } = window.RouteFilter;
    const FUEL_METRICS = ['fuel_consumption_l_100km', 'fuel_liters'];
    // Metrics summarized for the selected route, in display order; those without data are left out.
    const STAT_METRICS = [
        ...FUEL_METRICS, 'battery_consumption_kwh_100km', 'battery_kwh', 'battery_consumption_pct_100km',
        'battery_used_pct', 'duration_min', 'distance_km', 'average_speed_kmh',
        'ev_ratio_pct', 'score_global', 'outside_temp_c',
    ];
    const BATTERY_TRIP_METRICS = ['battery_consumption_kwh_100km', 'battery_consumption_pct_100km'];
    const TRIP_METRICS = [
        'duration_min', 'distance_km', 'average_speed_kmh', 'ev_ratio_pct', 'outside_temp_c',
    ];
    const DEFAULT_STATE = {
        timeRange: { preset: 'all' },
        tripId: null,
        radius: '100',
        bothDirections: true,
        driveMode: 'all',
        keptFuelMetrics: [],
        metric: 'fuel_consumption_l_100km',
        view: 'histogram',
        compare: 'outside_temp_c',
    };
    const DATE_FORMAT = { day: 'numeric', month: 'short', year: 'numeric' };
    const DATE_TIME_FORMAT = { ...DATE_FORMAT, hour: '2-digit', minute: '2-digit' };

    const t = (key, fallback, placeholders) => window.translateText(`routes.${key}`, fallback, placeholders);
    // Labels shared with the Statistics page.
    const ta = (key, fallback) => window.translateText(`analytics.${key}`, fallback);
    const formatDate = (iso, options) => (iso
        ? window.safeLocaleString(iso, undefined, { ...options, timeZone: window.appConfig?.timezone || 'UTC' })
        : '—');
    const formatMetric = (value, spec, withUnit = true) => {
        if (value === null || value === undefined) return '—';
        return withUnit ? `${value.toFixed(spec.decimals)} ${spec.unit}` : value.toFixed(spec.decimals);
    };

    /** Compare Trips page: lists repeated routes and compares the trips of the selected one. */
    class RoutesPage {
        constructor() {
            const byId = (id) => document.getElementById(`routes-${id}`);
            const { FactorBreakdownChart, FactorScatterChart } = window.AnalyticsChartClasses;
            this.engine = window.analyticsMetrics;
            this.el = {
                vehicleGroup: byId('vehicle-group'),
                vehicleSelect: byId('vehicle-select'),
                start: byId('start'),
                stop: byId('stop'),
                swap: byId('swap-btn'),
                scope: byId('scope'),
                message: byId('message'),
                list: byId('list'),
                details: document.querySelectorAll('.routes-detail'),
                title: byId('detail-title'),
                sub: byId('detail-sub'),
                stats: byId('stats'),
                compareSummary: byId('compare-summary'),
                mapNote: byId('map-note'),
                legendBack: byId('legend-back'),
            };
            // Persisted controls: state key -> [element, property]
            this.controls = {
                radius: [byId('radius'), 'value'],
                bothDirections: [byId('both-directions'), 'checked'],
                driveMode: [byId('drive-mode'), 'value'],
                metric: [byId('metric'), 'value'],
                view: [byId('view'), 'value'],
                compare: [byId('compare'), 'value'],
            };
            this.metricDefaults = this.createMetricDefaults();
            this.distributionChart = new FactorBreakdownChart(byId('distribution-chart'));
            this.compareChart = new FactorScatterChart(byId('compare-chart'));
            this.routeMap = new window.RouteMap(byId('map'), {
                onTrackClick: (tripId) => this.highlightTrip(tripId),
                describeTrip: (tripId) => this.describeTrip(tripId),
            });
            this.routeTable = new window.SortableTable(this.el.list, {
                sortKey: 'trips',
                onRowClick: (route) => this.select(route),
                isSelected: (route) => route.trip_id === this.selectedTripId,
            });
            this.tripTable = new window.SortableTable(byId('trips'), {
                sortKey: 'date',
                onRowClick: (trip) => this.highlightTrip(trip.id),
                isSelected: (trip) => trip.id === this.highlightedTripId,
            });
            this.timeRange = new window.TimeRangePicker(byId('time-range'), {
                defaultPreset: DEFAULT_STATE.timeRange.preset,
                onChange: () => this.onScopeChange(),
            });
            this.selectedTripId = null; // Identifies the selected route.
            this.highlightedTripId = null; // Single trip highlighted on the map.
            this.list = null; // GET /api/analytics/routes payload
            this.details = null; // GET /api/analytics/routes/{trip_id} payload
            this.tracks = null; // GET /api/analytics/routes/{trip_id}/tracks payload (null while loading)
            this.listRequestId = 0;
            this.detailRequestId = 0;
        }

        createMetricDefaults(kept = []) {
            return new window.ElectricMetricDefaults({ metric: this.control('metric') }, kept);
        }

        control(key) {
            return this.controls[key][0];
        }

        // --- State persistence -----------------------------------------------------

        loadState() {
            let state = DEFAULT_STATE;
            try {
                state = { ...DEFAULT_STATE, ...JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}') };
            } catch (err) {
                console.error('Failed to restore the trip comparison state:', err);
                localStorage.removeItem(STORAGE_KEY);
            }
            this.timeRange.setState(state.timeRange);
            this.selectedTripId = state.tripId;
            Object.entries(this.controls).forEach(([key, [el, prop]]) => {
                el[prop] = state[key];
                // An option that no longer exists leaves a select empty.
                if (prop === 'value' && !el.value) el.value = DEFAULT_STATE[key];
            });
            this.metricDefaults = this.createMetricDefaults(state.keptFuelMetrics);
        }

        saveState() {
            const state = {
                timeRange: this.timeRange.getState(),
                tripId: this.selectedTripId,
                keptFuelMetrics: [...this.metricDefaults.kept],
            };
            Object.entries(this.controls).forEach(([key, [el, prop]]) => {
                state[key] = this.metricDefaults.selects[key] ? this.metricDefaults.chosenValue(key) : el[prop];
            });
            localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
        }

        // --- Controls ----------------------------------------------------------------

        bind() {
            ['radius', 'bothDirections', 'driveMode'].forEach((key) => {
                this.control(key).addEventListener('change', () => this.onScopeChange());
            });
            ['metric', 'view', 'compare'].forEach((key) => {
                this.control(key).addEventListener('change', () => this.onMetricChange(key));
            });
            [this.el.start, this.el.stop].forEach((select) => {
                select.addEventListener('change', () => this.onPlaceChange());
            });
            this.el.swap.addEventListener('click', () => {
                [this.el.start.value, this.el.stop.value] = [this.el.stop.value, this.el.start.value];
                this.onPlaceChange();
            });
            window.addEventListener('i18nUpdated', () => {
                this.populateControls();
                this.render();
            });
        }

        populateControls() {
            const flags = this.engine.getUnitFlags();
            const defs = this.engine.getDefinitions(flags);
            this.engine.populateMetricSelect(this.control('metric'), defs);
            this.engine.populateMetricSelect(this.control('compare'), defs);
            const radius = this.control('radius');
            const previous = radius.value || DEFAULT_STATE.radius;
            radius.replaceChildren(...RADIUS_OPTIONS_M.map((meters) => new Option(
                flags.isImperial ? `${Math.round((meters * FEET_PER_METER) / 10) * 10} ft` : `${meters} m`,
                String(meters)
            )));
            radius.value = previous;
        }

        onScopeChange() {
            this.saveState();
            this.loadList();
        }

        onMetricChange(key) {
            this.metricDefaults.onUserChoice(key);
            this.saveState();
            if (this.details) this.renderMetric();
        }

        // --- Data ----------------------------------------------------------------

        buildQuery() {
            const params = new URLSearchParams({
                vin: this.el.vehicleSelect.value,
                radius_m: this.control('radius').value,
                both_directions: String(this.control('bothDirections').checked),
            });
            const driveMode = this.control('driveMode').value;
            if (driveMode !== 'all') params.set('drive_mode', driveMode);
            const { startDate, endDate } = this.timeRange.getRange();
            if (startDate) params.set('start_date', startDate);
            if (endDate) params.set('end_date', endDate);
            return params;
        }

        async loadList() {
            const params = this.buildQuery();
            if (!params.get('vin')) return;
            const requestId = ++this.listRequestId;
            this.detailRequestId++; // Drop details still loading for the previous list.
            if (this.selectedTripId !== null) params.set('selected_trip_id', this.selectedTripId);
            try {
                const list = await window.apiClient.getJson(`api/analytics/routes?${params.toString()}`);
                if (requestId !== this.listRequestId) return;
                this.list = list;
                this.details = null;
                if (list.routes.length > 0) {
                    this.metricDefaults.apply(this.isElectricList(), this.hasRouteValue('battery_consumption_kwh_100km'));
                }
                const dates = list.routes.flatMap((r) => [r.first_trip, r.last_trip]).filter(Boolean).sort();
                if (dates.length > 0) this.timeRange.setDataBounds(dates[0].slice(0, 10), dates[dates.length - 1].slice(0, 10));
                this.populatePlaces();
                await this.showSelection(list.selected_route);
            } catch (err) {
                if (requestId !== this.listRequestId) return;
                console.error('Failed to load trip routes:', err);
                window.showErrorToast?.(`Failed to load repeated trips: ${err.message}`);
            }
        }

        /** Loads the trips of the selected route first; the larger GPS tracks follow. */
        async loadDetails() {
            const requestId = ++this.detailRequestId;
            const url = `api/analytics/routes/${this.selectedTripId}`;
            const query = this.buildQuery().toString();
            try {
                const details = await window.apiClient.getJson(`${url}?${query}`);
                if (requestId !== this.detailRequestId) return;
                this.details = details;
                this.tracks = null;
                this.highlightedTripId = null;
                this.render();
                this.routeMap.showPlaces(details.start, details.end, Number(this.control('radius').value));

                const tracks = await window.apiClient.getJson(`${url}/tracks?${query}`);
                if (requestId !== this.detailRequestId) return;
                this.tracks = tracks;
                const reversedIds = new Set(details.trips.filter((trip) => trip.reversed).map((trip) => trip.id));
                this.routeMap.showTracks(tracks, details.start, details.end, reversedIds);
                this.renderMapNote();
            } catch (err) {
                if (requestId !== this.detailRequestId) return;
                console.error('Failed to load the trips of the route:', err);
                window.showErrorToast?.(`Failed to load the trips of this route: ${err.message}`);
            }
        }

        /** Toggles the highlight of a trip on the map and in the trip table. */
        async highlightTrip(tripId) {
            this.highlightedTripId = this.highlightedTripId === tripId ? null : tripId;
            this.renderTrips();
            this.renderMapNote();
            this.routeMap.highlight([]);
            if (this.highlightedTripId === null) return;
            try {
                const points = this.tracks?.find((track) => track.trip_id === tripId)?.points
                    ?? await this.loadTrack(tripId);
                if (this.highlightedTripId !== tripId) return;
                this.routeMap.highlight(points);
                if (points.length === 0) {
                    this.el.mapNote.textContent = t('trip_no_track', 'No GPS track is stored for the selected trip.');
                }
            } catch (err) {
                console.error(`Failed to load the track of trip ${tripId}:`, err);
                window.showErrorToast?.(`Failed to load the track of this trip: ${err.message}`);
            }
        }

        /** Older trips are not part of the drawn tracks and are fetched on demand. */
        async loadTrack(tripId) {
            const { route } = await window.apiClient.getJson(`api/trips/${tripId}/route`);
            return (route || []).filter((p) => p && window.hasCoordinates(p.lat, p.lon)).map((p) => [p.lat, p.lon]);
        }

        // --- Selection -------------------------------------------------------------

        visibleRoutes() {
            return window.RouteFilter.visibleRoutes(
                this.list?.routes || [], this.el.start.value, this.el.stop.value, this.control('bothDirections').checked
            );
        }

        hasRouteValue(field) {
            return this.list.routes.some((r) => r[field] > 0);
        }

        /** True when the listed trips burned no fuel but used the battery. */
        isElectricList() {
            return !this.hasRouteValue('fuel_consumption_l_100km')
                && BATTERY_TRIP_METRICS.some((field) => this.hasRouteValue(field));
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
            this.saveState();
            this.render();
            if (this.details?.route.trip_id !== route.trip_id) await this.loadDetails();
        }

        onPlaceChange() {
            this.showSelection(this.selectedTripId);
        }

        /** Rebuilds the start/stop selects; place numbers change with the radius, so choices are kept by name. */
        populatePlaces() {
            const places = window.RouteFilter.placesByUse(this.list.places, this.list.routes);
            [this.el.start, this.el.stop].forEach((select) => {
                const previousLabel = select.selectedOptions[0]?.dataset.place;
                select.replaceChildren(new Option(t('any_place', '[Any]'), ANY_PLACE));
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
            this.el.swap.disabled = this.control('bothDirections').checked;
            this.el.start.options[0].textContent = t('any_place', '[Any]');
            this.el.stop.options[0].textContent = t('any_place', '[Any]');
            this.el.list.classList.toggle('hidden', visible.length === 0);
            this.el.details.forEach((el) => el.classList.toggle('hidden', visible.length === 0));
            this.el.message.classList.toggle('hidden', visible.length > 0);
            this.el.message.textContent = t('empty', 'No trip was driven at least twice with these settings. Try a larger radius.');
            this.el.scope.textContent = [
                t('scope', '{routes} repeated routes', { routes: visible.length }),
                t('scope_single', '{count} driven only once', { count: this.list.single_trip_count }),
                this.list.unlocated_count > 0
                    ? t('scope_unlocated', '{count} trips without position', { count: this.list.unlocated_count })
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
            const electricKey = this.hasRouteValue('battery_consumption_kwh_100km')
                ? 'battery_consumption_kwh_100km' : 'battery_consumption_pct_100km';
            const consumptionKey = this.isElectricList() || this.control('driveMode').value === 'ev_only'
                ? electricKey : 'fuel_consumption_l_100km';
            this.routeTable.render([
                placeColumn('start', 'start_place', t('col_start', 'Start')),
                placeColumn('stop', 'end_place', t('col_stop', 'Stop')),
                {
                    key: 'trips',
                    label: ta('trips_label', 'Trips'),
                    numeric: true,
                    value: (r) => r.trip_count,
                    text: (r) => (r.trip_count === r.total_count ? String(r.trip_count) : `${r.trip_count} / ${r.total_count}`),
                },
                metricColumn('distance_km', 'average_distance_km', defs.distance_km.label),
                metricColumn(consumptionKey, consumptionKey, defs[consumptionKey].label),
            ], routes);
        }

        renderDetails() {
            const isCurrent = this.details?.route.trip_id === this.selectedTripId;
            this.el.details.forEach((el) => el.classList.toggle('is-loading', !isCurrent));
            if (!isCurrent) return;
            const { route, start, end } = this.details;
            const arrow = route.reverse_count > 0 ? '⇄' : '→';
            this.el.title.textContent = `${start.label} ${arrow} ${end.label}`;
            this.el.sub.textContent = [
                `${route.trip_count} ${ta('trips_word', 'trips')}`,
                route.reverse_count > 0
                    ? t('direction_counts', '{there} there, {back} back', {
                        there: route.trip_count - route.reverse_count, back: route.reverse_count,
                    })
                    : null,
                `${formatDate(route.first_trip, DATE_FORMAT)} – ${formatDate(route.last_trip, DATE_FORMAT)}`,
            ].filter(Boolean).join(' · ');
            this.el.legendBack.classList.toggle('hidden', route.reverse_count === 0);
            this.renderMapNote();
            this.renderMetric();
        }

        /** The metrics worth showing for the selected route: no fuel for electric cars, no battery without readings. */
        relevantMetrics(keys) {
            const batteryKeys = STAT_METRICS.filter((key) => key.startsWith('battery_'));
            return keys.filter((key) => {
                if (FUEL_METRICS.includes(key)) return !this.isElectricList();
                return !batteryKeys.includes(key) || this.details.trips.some((trip) => (trip[key] ?? null) !== null);
            });
        }

        /** Everything that depends on the selected metric. */
        renderMetric() {
            this.renderStats();
            this.renderCharts();
            this.renderTrips();
        }

        renderMapNote() {
            if (!this.tracks) {
                this.el.mapNote.textContent = '';
                return;
            }
            this.el.mapNote.textContent = this.tracks.length > 0
                ? t('map_tracks', '{count} of {total} trips drawn', {
                    count: this.tracks.length, total: this.details.route.trip_count,
                })
                : t('map_no_tracks', 'No GPS tracks are stored for these trips; the dashed line only joins start and stop.');
        }

        /** Tooltip of a track: date and selected metric. */
        describeTrip(tripId) {
            const trip = this.details?.trips.find((item) => item.id === tripId);
            if (!trip) return '';
            const flags = this.engine.getUnitFlags();
            const defs = this.engine.getDefinitions(flags);
            const metric = defs[this.control('metric').value];
            const value = this.engine.extractDisplayValue(trip, metric.key, defs, flags);
            return `${formatDate(trip.start_timestamp, DATE_TIME_FORMAT)} · ${formatMetric(value, metric)}`;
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
                t('col_metric', 'Metric'), t('col_average', 'Average'), ta('median', 'Median'),
                ta('typical_range', 'Typical (25–75%)'), t('col_range', 'Min – Max'),
            ]));
            const tbody = document.createElement('tbody');
            this.relevantMetrics(STAT_METRICS).forEach((key) => {
                const spec = defs[key];
                const spread = this.engine.computeSpread(this.details.trips, key, defs, flags);
                if (!spread) return;
                const range = (lo, hi) => `${formatMetric(lo, spec, false)} – ${formatMetric(hi, spec, false)}`;
                const tr = row('td', [
                    `${spec.label} (${spec.unit})`,
                    formatMetric(spread.mean, spec, false),
                    formatMetric(spread.median, spec, false),
                    range(spread.p25, spread.p75),
                    range(spread.min, spread.max),
                ]);
                tr.classList.add('clickable');
                tr.classList.toggle('selected', key === this.control('metric').value);
                tr.addEventListener('click', () => {
                    this.control('metric').value = key;
                    this.onMetricChange('metric');
                });
                tbody.appendChild(tr);
            });
            const table = document.createElement('table');
            table.className = 'correlations-table routes-stats-table';
            table.append(thead, tbody);
            this.el.stats.replaceChildren(table);
        }

        renderCharts() {
            const flags = this.engine.getUnitFlags();
            const defs = this.engine.getDefinitions(flags);
            const metric = defs[this.control('metric').value];
            const emptyText = ta('no_data', 'No trip data matches the current filters.');
            this.renderDistribution(metric, defs, flags, emptyText);
            this.renderComparison(metric, defs[this.control('compare').value], defs, flags, emptyText);
        }

        renderDistribution(metric, defs, flags, emptyText) {
            const { trips } = this.details;
            const view = this.control('view');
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
                ? `r = ${analysis.pearsonR >= 0 ? '+' : ''}${analysis.pearsonR.toFixed(2)} (${ta(`strength_${strength.key}`, strength.fallback)})`
                : ta('not_enough_data', 'not enough data');
            this.el.compareSummary.textContent = `${ta('correlation', 'Correlation')}: ${result}  ·  ${analysis.n} ${ta('trips_word', 'trips')}`;
        }

        /** Individual trips with the selected metric and its deviation from the route's median. */
        renderTrips() {
            const flags = this.engine.getUnitFlags();
            const defs = this.engine.getDefinitions(flags);
            const metric = defs[this.control('metric').value];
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
                label: t('col_date', 'Date'),
                value: (trip) => new Date(trip.start_timestamp).getTime(),
                text: (trip) => formatDate(trip.start_timestamp, DATE_TIME_FORMAT),
            }];
            if (this.details.route.reverse_count > 0) {
                columns.push({
                    key: 'direction',
                    label: t('col_direction', 'Direction'),
                    value: (trip) => Number(trip.reversed),
                    text: (trip) => (trip.reversed ? `← ${t('back', 'Back')}` : `→ ${t('there', 'There')}`),
                });
            }
            columns.push(metricColumn(metric.key), {
                key: 'deviation',
                label: t('col_deviation', 'vs. median'),
                numeric: true,
                value: deviation,
                text: (trip) => {
                    const diff = deviation(trip);
                    return diff === null ? '—' : `${diff > 0 ? '+' : ''}${formatMetric(diff, metric)}`;
                },
            });
            // Percent is only of interest while the battery capacity, and so the energy, is unknown.
            const battery = this.relevantMetrics(BATTERY_TRIP_METRICS).slice(0, 1);
            [...battery, ...TRIP_METRICS].filter((key) => key !== metric.key).forEach((key) => columns.push(metricColumn(key)));
            this.tripTable.render(columns, this.details.trips);
        }

        async init() {
            await window.apiClient.loadAppConfig();
            this.populateControls();
            this.loadState();
            this.bind();
            try {
                const vehicles = await window.apiClient.getJson('api/vehicles');
                if (!vehicles || vehicles.length === 0) {
                    this.el.message.textContent = window.translateText('dashboard.no_vehicles', 'No vehicles found');
                    this.el.message.classList.remove('hidden');
                    return;
                }
                window.vehicleSelector.populateSelect(this.el.vehicleSelect, vehicles, {
                    containerEl: this.el.vehicleGroup,
                    allCarsFirst: true,
                    onChange: () => this.onScopeChange(),
                });
                await this.loadList();
            } catch (err) {
                console.error('Failed to initialize the trip comparison page:', err);
                window.showErrorToast?.(`Failed to initialize the page: ${err.message}`);
            }
        }
    }

    new RoutesPage().init();
});
