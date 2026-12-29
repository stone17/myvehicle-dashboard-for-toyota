document.addEventListener('DOMContentLoaded', () => {
    const STORAGE_KEY = 'vehicle_analytics_state_v2';
    const LEGACY_STORAGE_KEY = 'vehicle_analytics_state_v1';

    // C-struct-like specification of the two trend bases (calendar days vs individual trips).
    const TREND_BASIS_SPECS = {
        daily: {
            datasetKey: 'daily',
            windowUnit: 'days',
            shortWindow: 7,
            longWindow: 30,
            labels: {
                raw: ['analytics.series_daily', 'Daily'],
                short: ['analytics.series_7d', '7d Avg'],
                long: ['analytics.series_30d', '30d Avg'],
            },
        },
        trip: {
            datasetKey: 'trips',
            windowUnit: 'trips',
            shortWindow: 10,
            longWindow: 30,
            labels: {
                raw: ['analytics.series_trips', 'Trips'],
                short: ['analytics.series_10trip', '10-trip Avg'],
                long: ['analytics.series_30trip', '30-trip Avg'],
            },
        },
    };

    const DEFAULT_STATE = {
        timeRange: { preset: '90d' },
        country: 'all',
        timeOfDay: 'all',
        driveMode: 'all',
        minDist: '0',
        trendBasis: 'daily',
        trendMetric: 'fuel_consumption_l_100km',
        trendCompare: 'none',
        showRaw: true,
        showShort: true,
        showLong: false,
        showMean: true,
        breakdownGroup: 'histogram',
        breakdownMetric: 'fuel_consumption_l_100km',
        scatterX: 'average_speed_kmh',
        scatterY: 'fuel_consumption_l_100km',
        showTrendline: true,
        showBinned: true,
        excludeOutliers: true,
        corrTarget: 'fuel_consumption_l_100km',
        corrExcludeOutliers: true,
        mileageUnit: 'month',
        mileageShowBars: true,
        mileageShow7: false,
        mileageShow30: false,
        mileageShow90: true,
        mileageShow365: true,
        mileageAllowIncomplete: false,
        batteryShowRange: false,
        keptFuelMetrics: [],
    };

    const t = (key, fallback, placeholders = {}) => {
        const translated = window.i18n ? window.i18n.t(key) : key;
        const text = translated === key ? fallback : translated;
        return Object.entries(placeholders).reduce((acc, [name, value]) => acc.replace(`{${name}}`, value), text);
    };

    class AnalyticsPage {
        constructor() {
            this.engine = window.analyticsMetrics;
            const { TrendChart, FactorScatterChart, FactorBreakdownChart } = window.AnalyticsChartClasses;
            this.trendChart = new TrendChart(document.getElementById('trend-chart'));
            this.scatterChart = new FactorScatterChart(document.getElementById('factor-scatter-chart'));
            this.breakdownChart = new FactorBreakdownChart(document.getElementById('factor-breakdown-chart'));

            this.dataset = { trips: [], daily: [], summary: {} };
            this.fetchRequestId = 0;
            this.battery = null; // GET /api/analytics/battery payload
            this.batteryRequestId = 0;
            this.el = {
                subtitleBadge: document.getElementById('analytics-subtitle-badge'),
                vehicleGroup: document.getElementById('analytics-vehicle-group'),
                vehicleSelect: document.getElementById('analytics-vehicle-select'),
                filtersToggle: document.getElementById('analytics-filters-toggle'),
                filterCount: document.getElementById('analytics-filter-count'),
                filterStrip: document.getElementById('analytics-filter-strip'),
                countrySelect: document.getElementById('analytics-country-select'),
                timeOfDay: document.getElementById('analytics-time-of-day'),
                driveMode: document.getElementById('analytics-drive-mode'),
                minDistInput: document.getElementById('analytics-min-dist'),
                minDistUnit: document.getElementById('min-dist-unit-label'),
                resetBtn: document.getElementById('analytics-reset-btn'),
                kpi: {
                    tripsVal: document.getElementById('kpi-trips-val'),
                    tripsSub: document.getElementById('kpi-trips-sub'),
                    consVal: document.getElementById('kpi-consumption-val'),
                    consSub: document.getElementById('kpi-consumption-sub'),
                    distVal: document.getElementById('kpi-distance-val'),
                    distSub: document.getElementById('kpi-distance-sub'),
                    evVal: document.getElementById('kpi-ev-val'),
                    evSub: document.getElementById('kpi-ev-sub'),
                    speedVal: document.getElementById('kpi-speed-val'),
                    speedSub: document.getElementById('kpi-speed-sub'),
                    scoreVal: document.getElementById('kpi-score-val'),
                    scoreSub: document.getElementById('kpi-score-sub'),
                },
                basisToggle: document.getElementById('trend-basis-toggle'),
                trendMetric: document.getElementById('trend-metric'),
                trendCompare: document.getElementById('trend-compare'),
                showRaw: document.getElementById('trend-show-raw'),
                showShort: document.getElementById('trend-show-short'),
                showLong: document.getElementById('trend-show-long'),
                showMean: document.getElementById('trend-show-mean'),
                trendFooter: document.getElementById('trend-footer'),
                breakdownGroup: document.getElementById('breakdown-group-select'),
                breakdownMetric: document.getElementById('breakdown-metric-select'),
                breakdownSummary: document.getElementById('breakdown-summary'),
                scatterX: document.getElementById('scatter-x-metric'),
                scatterY: document.getElementById('scatter-y-metric'),
                swapBtn: document.getElementById('scatter-swap-btn'),
                showTrendline: document.getElementById('scatter-show-trendline'),
                showBinned: document.getElementById('scatter-show-binned'),
                scatterSummary: document.getElementById('scatter-summary'),
                excludeOutliers: document.getElementById('scatter-exclude-outliers'),
                corrTarget: document.getElementById('correlation-target-metric'),
                corrExcludeOutliers: document.getElementById('correlation-exclude-outliers'),
                mileageUnit: document.getElementById('mileage-unit'),
                mileageShowBars: document.getElementById('mileage-show-bars'),
                mileageShow7: document.getElementById('mileage-show-7'),
                mileageShow30: document.getElementById('mileage-show-30'),
                mileageShow90: document.getElementById('mileage-show-90'),
                mileageShow365: document.getElementById('mileage-show-365'),
                mileageAllowIncomplete: document.getElementById('mileage-allow-incomplete'),
            };
            // Persisted value controls: state key -> [element, property]
            this.boundControls = {
                country: [this.el.countrySelect, 'value'],
                timeOfDay: [this.el.timeOfDay, 'value'],
                driveMode: [this.el.driveMode, 'value'],
                minDist: [this.el.minDistInput, 'value'],
                trendMetric: [this.el.trendMetric, 'value'],
                trendCompare: [this.el.trendCompare, 'value'],
                showRaw: [this.el.showRaw, 'checked'],
                showShort: [this.el.showShort, 'checked'],
                showLong: [this.el.showLong, 'checked'],
                showMean: [this.el.showMean, 'checked'],
                breakdownGroup: [this.el.breakdownGroup, 'value'],
                breakdownMetric: [this.el.breakdownMetric, 'value'],
                scatterX: [this.el.scatterX, 'value'],
                scatterY: [this.el.scatterY, 'value'],
                showTrendline: [this.el.showTrendline, 'checked'],
                showBinned: [this.el.showBinned, 'checked'],
                excludeOutliers: [this.el.excludeOutliers, 'checked'],
                corrTarget: [this.el.corrTarget, 'value'],
                corrExcludeOutliers: [this.el.corrExcludeOutliers, 'checked'],
                mileageUnit: [this.el.mileageUnit, 'value'],
                mileageShowBars: [this.el.mileageShowBars, 'checked'],
                mileageShow7: [this.el.mileageShow7, 'checked'],
                mileageShow30: [this.el.mileageShow30, 'checked'],
                mileageShow90: [this.el.mileageShow90, 'checked'],
                mileageShow365: [this.el.mileageShow365, 'checked'],
                mileageAllowIncomplete: [this.el.mileageAllowIncomplete, 'checked'],
                batteryShowRange: [document.getElementById('battery-show-range'), 'checked'],
            };
            this.metricDefaults = this.createMetricDefaults();
            this.batteryPanel = new window.BatteryPanel(document.getElementById('battery-section'), {
                onSaved: () => Promise.all([this.fetchBattery(), this.fetchDataset()]),
            });
            this.mileagePanel = new window.MileagePanel({
                canvas: document.getElementById('mileage-chart'),
                unitSelect: this.el.mileageUnit,
                showBars: this.el.mileageShowBars,
                rollingToggles: {
                    7: this.el.mileageShow7, 30: this.el.mileageShow30, 90: this.el.mileageShow90, 365: this.el.mileageShow365,
                },
                allowIncomplete: this.el.mileageAllowIncomplete,
                footer: document.getElementById('mileage-footer'),
            });
            this.serviceCard = new window.ServiceForecastCard(document.getElementById('service-forecast-panel'), {
                onSaved: (data) => this.applyMileageData(data),
            });
            this.correlations = new window.CorrelationPanel({
                engine: this.engine,
                translate: t,
                targetSelect: this.el.corrTarget,
                excludeOutliersCheckbox: this.el.corrExcludeOutliers,
                computeBtn: document.getElementById('compute-correlations-btn'),
                resultsWrap: document.getElementById('correlations-results-wrap'),
                scopeEl: document.getElementById('correlations-scope'),
                getTrips: () => this.dataset.trips || [],
                onRowSelect: (row) => this.plotCorrelationPair(row),
            });
            this.trendBasis = DEFAULT_STATE.trendBasis;
            this.timeRange = new window.TimeRangePicker(document.getElementById('analytics-time-range'), {
                defaultPreset: DEFAULT_STATE.timeRange.preset,
                onChange: () => this.onScopeChange(),
            });
        }

        createMetricDefaults(kept = []) {
            const { trendMetric, breakdownMetric, scatterY, corrTarget } = this.el;
            return new window.ElectricMetricDefaults({ trendMetric, breakdownMetric, scatterY, corrTarget }, kept);
        }

        // --- State persistence -------------------------------------------------

        loadSavedState() {
            try {
                const raw = localStorage.getItem(STORAGE_KEY);
                if (raw) return { ...DEFAULT_STATE, ...JSON.parse(raw) };
                const legacyRaw = localStorage.getItem(LEGACY_STORAGE_KEY);
                if (!legacyRaw) return { ...DEFAULT_STATE };
                const legacy = JSON.parse(legacyRaw);
                localStorage.removeItem(LEGACY_STORAGE_KEY);
                return {
                    ...DEFAULT_STATE,
                    timeRange: window.TimeRangePicker.fromLegacy(legacy),
                    country: legacy.country || DEFAULT_STATE.country,
                    timeOfDay: legacy.timeOfDay || DEFAULT_STATE.timeOfDay,
                    minDist: legacy.minDist ?? DEFAULT_STATE.minDist,
                    trendBasis: legacy.rollingBasis === 'trip' ? 'trip' : 'daily',
                    trendMetric: legacy.rollingLeft || DEFAULT_STATE.trendMetric,
                    trendCompare: legacy.rollingRight || DEFAULT_STATE.trendCompare,
                    scatterX: legacy.corrX || DEFAULT_STATE.scatterX,
                    scatterY: legacy.corrY || DEFAULT_STATE.scatterY,
                    breakdownGroup: legacy.breakdownGroup || DEFAULT_STATE.breakdownGroup,
                    breakdownMetric: legacy.breakdownMetric || DEFAULT_STATE.breakdownMetric,
                };
            } catch (err) {
                console.error('Failed to restore statistics page state:', err);
                localStorage.removeItem(STORAGE_KEY);
                return { ...DEFAULT_STATE };
            }
        }

        applyState(state) {
            if (state.timeRange) {
                this.timeRange.setState(state.timeRange);
            } else {
                this.timeRange.applyPreset(DEFAULT_STATE.timeRange.preset, false);
            }
            this.trendBasis = TREND_BASIS_SPECS[state.trendBasis] ? state.trendBasis : DEFAULT_STATE.trendBasis;
            Object.entries(this.boundControls).forEach(([key, [el, prop]]) => {
                if (!el || state[key] === undefined) return;
                if (prop === 'value' && el.tagName === 'SELECT'
                    && !Array.from(el.options).some((o) => o.value === String(state[key]))) {
                    el.value = DEFAULT_STATE[key];
                    return;
                }
                el[prop] = state[key];
            });
            this.metricDefaults = this.createMetricDefaults(state.keptFuelMetrics);
            this.updateBasisToggle();
            this.updateFilterBadge();
        }

        saveState() {
            const state = {
                timeRange: this.timeRange.getState(),
                trendBasis: this.trendBasis,
                keptFuelMetrics: [...this.metricDefaults.kept],
            };
            Object.entries(this.boundControls).forEach(([key, [el, prop]]) => {
                if (el) state[key] = this.metricDefaults.selects[key] ? this.metricDefaults.chosenValue(key) : el[prop];
            });
            localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
        }

        // --- Controls ------------------------------------------------------------

        refreshMetricDropdowns() {
            const flags = this.engine.getUnitFlags();
            const defs = this.engine.getDefinitions(flags);
            this.el.minDistUnit.textContent = `(${flags.isImperial ? 'mi' : 'km'})`;
            this.engine.populateMetricSelect(this.el.trendMetric, defs);
            this.engine.populateMetricSelect(this.el.trendCompare, defs, true);
            this.engine.populateMetricSelect(this.el.breakdownMetric, defs);
            this.engine.populateMetricSelect(this.el.scatterX, defs);
            this.engine.populateMetricSelect(this.el.scatterY, defs);
            const prevTarget = this.el.corrTarget?.value || DEFAULT_STATE.corrTarget;
            this.engine.populateMetricSelect(this.el.corrTarget, defs);
            this.correlations.addAllPairsOption();
            if (this.el.corrTarget && Array.from(this.el.corrTarget.options).some((o) => o.value === prevTarget)) {
                this.el.corrTarget.value = prevTarget;
            }
        }

        updateBasisToggle() {
            this.el.basisToggle.querySelectorAll('.segment').forEach((btn) => {
                const active = btn.dataset.basis === this.trendBasis;
                btn.classList.toggle('active', active);
                btn.setAttribute('aria-pressed', String(active));
            });
            const { labels } = TREND_BASIS_SPECS[this.trendBasis];
            document.querySelectorAll('[data-series-label]').forEach((span) => {
                const [key, fallback] = labels[span.dataset.seriesLabel];
                span.textContent = t(key, fallback);
            });
        }

        countActiveFilters() {
            const minDist = parseFloat(this.el.minDistInput.value);
            return [
                this.el.countrySelect.value && this.el.countrySelect.value !== 'all',
                this.el.timeOfDay.value !== 'all',
                this.el.driveMode.value !== 'all',
                !Number.isNaN(minDist) && minDist > 0,
            ].filter(Boolean).length;
        }

        updateFilterBadge() {
            const count = this.countActiveFilters();
            this.el.filterCount.textContent = String(count);
            this.el.filterCount.classList.toggle('hidden', count === 0);
            this.el.filtersToggle.classList.toggle('has-active-filters', count > 0);
        }

        toggleFilterStrip(forceOpen = null) {
            const open = forceOpen ?? this.el.filterStrip.classList.contains('hidden');
            this.el.filterStrip.classList.toggle('hidden', !open);
            this.el.filtersToggle.setAttribute('aria-expanded', String(open));
        }

        // --- Data ----------------------------------------------------------------

        async loadCountries(vin, selectedCountry = 'all') {
            if (!vin) return;
            try {
                const countries = await window.apiClient.getJson(`api/vehicles/${encodeURIComponent(vin)}/countries`);
                this.el.countrySelect.replaceChildren(new Option(t('analytics.all_countries', '[All Countries]'), 'all'));
                if (Array.isArray(countries)) {
                    countries.forEach((c) => this.el.countrySelect.appendChild(new Option(c, c)));
                }
                const exists = Array.from(this.el.countrySelect.options).some((o) => o.value === selectedCountry);
                this.el.countrySelect.value = exists ? selectedCountry : 'all';
            } catch (err) {
                console.error('Failed to load country options for statistics:', err);
                window.showErrorToast?.(`Could not load country filter: ${err.message}`);
            }
        }

        buildDatasetQueryParams(vin) {
            const params = new URLSearchParams({ vin });
            const { startDate, endDate } = this.timeRange.getRange();
            if (startDate) params.set('start_date', startDate);
            if (endDate) params.set('end_date', endDate);
            if (this.el.countrySelect.value && this.el.countrySelect.value !== 'all') {
                params.set('countries', this.el.countrySelect.value);
            }
            const minDist = parseFloat(this.el.minDistInput.value);
            if (!Number.isNaN(minDist) && minDist > 0) {
                const { isImperial } = this.engine.getUnitFlags();
                const minDistKm = isImperial ? minDist / window.unitFormatter.KM_TO_MI : minDist;
                params.set('min_distance_km', minDistKm.toFixed(3));
            }
            if (this.el.timeOfDay.value !== 'all') params.set('time_of_day', this.el.timeOfDay.value);
            if (this.el.driveMode.value !== 'all') params.set('drive_mode', this.el.driveMode.value);
            return params;
        }

        async fetchDataset() {
            const vin = this.el.vehicleSelect?.value;
            if (!vin) return;
            const requestId = ++this.fetchRequestId;
            try {
                const params = this.buildDatasetQueryParams(vin);
                const dataset = await window.apiClient.getJson(`api/analytics/dataset?${params.toString()}`);
                if (requestId !== this.fetchRequestId) return;
                this.dataset = dataset;
                const trips = dataset.trips || [];
                if (trips.length > 0) {
                    this.metricDefaults.apply(
                        window.ElectricMetricDefaults.isElectricOnly(dataset.summary), dataset.summary.has_kwh_data
                    );
                }
                if (trips.length > 0) this.timeRange.setDataBounds(trips[0].date, trips[trips.length - 1].date);
                this.renderAll();
            } catch (err) {
                if (requestId !== this.fetchRequestId) return;
                console.error('Failed to fetch statistics dataset:', err);
                window.showErrorToast?.(`Failed to load statistics data: ${err.message}`);
            }
        }

        /** The battery history follows the vehicle and time range; trip filters do not apply to charging. */
        async fetchBattery() {
            const vin = this.el.vehicleSelect?.value;
            if (!vin) return;
            const requestId = ++this.batteryRequestId;
            const params = new URLSearchParams({ vin });
            const { startDate, endDate } = this.timeRange.getRange();
            if (startDate) params.set('start_date', startDate);
            if (endDate) params.set('end_date', endDate);
            try {
                const battery = await window.apiClient.getJson(`api/analytics/battery?${params.toString()}`);
                if (requestId !== this.batteryRequestId) return;
                this.battery = battery;
                const flags = this.engine.getUnitFlags();
                this.renderKPIs(this.engine.getDefinitions(flags), flags);
                this.renderBattery();
            } catch (err) {
                if (requestId !== this.batteryRequestId) return;
                console.error('Failed to fetch battery data:', err);
                window.showErrorToast?.(`Failed to load battery data: ${err.message}`);
            }
        }

        onScopeChange() {
            this.correlations.markStale();
            this.updateFilterBadge();
            this.saveState();
            this.fetchDataset();
            this.fetchBattery();
            this.fetchMileage();
        }

        /** The mileage series is all-time and unfiltered: it is only re-fetched when the vehicle changes. */
        async fetchMileage() {
            const vin = this.el.vehicleSelect?.value;
            if (!vin) return;
            if (vin === this.mileagePanel.vin) {
                this.mileagePanel.render(this.timeRange.getRange());
                return;
            }
            try {
                const data = await this.mileagePanel.load(vin);
                if (data) this.applyMileageData(data);
            } catch (err) {
                console.error('Failed to fetch mileage data:', err);
                window.showErrorToast?.(`Failed to load distance and service data: ${err.message}`);
            }
        }

        applyMileageData(data) {
            this.mileagePanel.data = data;
            this.mileagePanel.vin = data.vin;
            this.mileagePanel.render(this.timeRange.getRange());
            this.serviceCard.render(data);
        }

        // --- Rendering -----------------------------------------------------------

        emptyText() {
            return t('analytics.no_data', 'No trip data matches the current filters.');
        }

        /** "19.00 kWh/100km" only fits a card with a smaller unit. */
        shrinkUnit(el) {
            const sep = el.textContent.indexOf(' ');
            if (sep < 0) return;
            const span = document.createElement('span');
            span.className = 'kpi-unit';
            span.textContent = el.textContent.slice(sep + 1);
            el.replaceChildren(`${el.textContent.slice(0, sep)} `, span);
        }

        renderKPIs(defs, flags) {
            const s = this.dataset.summary || {};
            const trips = this.dataset.trips || [];
            const { kpi } = this.el;
            const fmt = (value, spec, decimals = spec.decimals) => (value !== null && value !== undefined
                ? `${value.toFixed(decimals)} ${spec.unit}`
                : 'N/A');
            const convert = (value, key) => this.engine.convertCanonicalValue(value, defs[key], flags);
            const tripCount = s.trip_count || 0;

            this.el.subtitleBadge.textContent = `(${tripCount} ${t('analytics.trips_word', 'trips')})`;
            kpi.tripsVal.textContent = String(tripCount);
            kpi.tripsSub.textContent = t('analytics.kpi_active_days', '{count} active days', { count: s.active_days || 0 });

            // Trips without any fuel show electric consumption; plug-in hybrids show both.
            const charging = this.battery && this.battery.vin === this.dataset.vin ? this.battery.charging_summary : null;
            const isElectric = tripCount > 0 && !s.has_fuel_data && (s.has_battery_data || charging?.session_count > 0);
            const elecSpec = s.has_kwh_data ? defs.battery_consumption_kwh_100km : defs.battery_consumption_pct_100km;
            const elecText = fmt(convert(
                s.has_kwh_data ? s.weighted_battery_consumption_kwh_100km : s.weighted_battery_consumption_pct_100km, elecSpec.key
            ), elecSpec);
            const usedText = s.has_kwh_data
                ? fmt(s.total_battery_kwh, defs.battery_kwh, 1)
                : fmt(s.total_battery_used_pct ?? null, defs.battery_used_pct, 0);

            const consSpec = isElectric ? elecSpec : defs.fuel_consumption_l_100km;
            const isPlugInHybrid = Boolean(s.has_fuel_data && s.has_battery_data);
            kpi.consVal.closest('.kpi-strip').classList.toggle('kpi-plug-in', isElectric || isPlugInHybrid);
            kpi.consVal.textContent = isElectric ? elecText : fmt(convert(s.weighted_consumption_l_100km, consSpec.key), consSpec);
            const medCons = this.engine.computeMedian(trips.map((tr) => this.engine.extractDisplayValue(tr, consSpec.key, defs, flags)));
            kpi.consSub.textContent = medCons !== null
                ? `${t('analytics.kpi_median_trip', 'Median trip')}: ${fmt(medCons, consSpec)}`
                : '';
            if (isElectric) this.shrinkUnit(kpi.consVal);
            if (isPlugInHybrid) kpi.consSub.textContent = `${t('analytics.kpi_electric', 'Electric')}: ${elecText}`;

            kpi.distVal.textContent = fmt(convert(s.total_distance_km || 0, 'distance_km'), defs.distance_km, 0);
            const fuelText = fmt(convert(s.total_fuel_liters || 0, 'fuel_liters'), defs.fuel_liters, 1);
            if (isElectric) {
                kpi.distSub.textContent = s.has_kwh_data
                    ? `${t('analytics.kpi_electricity_used', 'Electricity used')}: ${usedText}`
                    : `${t('analytics.kpi_battery_used', 'Battery used')}: ${usedText}`;
            } else if (isPlugInHybrid) {
                kpi.distSub.textContent = `${t('analytics.kpi_fuel_short', 'Fuel')}: ${fuelText} · ${t('analytics.kpi_electricity_short', 'Elec')}: ${usedText}`;
            } else {
                kpi.distSub.textContent = `${t('analytics.kpi_fuel_used', 'Fuel used')}: ${fuelText}`;
            }

            kpi.evVal.textContent = fmt(s.weighted_ev_ratio_pct ?? null, defs.ev_ratio_pct);
            const evTimeShare = this.engine.weightedMean(trips, 'ev_time_ratio_pct', defs, flags);
            const evDist = trips.reduce((sum, tr) => sum + (tr.ev_distance_km || 0), 0);
            const evSubParts = [];
            if (evTimeShare !== null) {
                evSubParts.push(`${t('analytics.kpi_ev_time', 'EV Time')}: ${fmt(evTimeShare, defs.ev_time_ratio_pct)}`);
            }
            if (evDist > 0) {
                evSubParts.push(fmt(convert(evDist, 'ev_distance_km'), defs.ev_distance_km, 0));
            }
            if (isPlugInHybrid) {
                evSubParts.push(t('analytics.kpi_ev_trips', '{count} all-electric trips', { count: s.pure_ev_trip_count }));
            }
            if (isElectric) {
                kpi.evVal.textContent = '100% EV';
                evSubParts.length = 0;
                if (charging?.session_count > 0) {
                    evSubParts.push(charging.total_added_kwh !== null
                        ? `+${fmt(charging.total_added_kwh, defs.battery_kwh, 0)}`
                        : `+${fmt(charging.total_added_soc_pct, defs.battery_used_pct, 0)}`);
                    evSubParts.push(t('analytics.kpi_charges', '{count} charges', { count: charging.session_count }));
                }
                if (s.implied_full_ev_range_km) {
                    evSubParts.push(t('analytics.kpi_full_range', '{distance} per full charge', {
                        distance: `~${fmt(convert(s.implied_full_ev_range_km, 'distance_km'), defs.distance_km, 0)}`,
                    }));
                }
            }
            kpi.evSub.textContent = evSubParts.join(' · ');
            [kpi.consSub, kpi.distSub, kpi.evSub].forEach((el) => { el.title = el.textContent; }); // Long lines are cut off.

            kpi.speedVal.textContent = fmt(convert(s.weighted_average_speed_kmh, 'average_speed_kmh'), defs.average_speed_kmh);
            kpi.speedSub.textContent = s.weighted_highway_ratio_pct !== null && s.weighted_highway_ratio_pct !== undefined
                ? `${t('analytics.kpi_highway', 'Highway')}: ${fmt(s.weighted_highway_ratio_pct, defs.highway_ratio_pct)}`
                : '';

            kpi.scoreVal.textContent = fmt(s.weighted_score_global ?? null, defs.score_global);
            const accel = this.engine.weightedMean(trips, 'score_acceleration', defs, flags);
            const brake = this.engine.weightedMean(trips, 'score_braking', defs, flags);
            kpi.scoreSub.textContent = accel !== null || brake !== null
                ? `${t('analytics.kpi_accel_short', 'Accel')} ${accel !== null ? accel.toFixed(0) : '–'} · ${t('analytics.kpi_brake_short', 'Brake')} ${brake !== null ? brake.toFixed(0) : '–'}`
                : '';
        }

        renderTrend(defs, flags) {
            const basisSpec = TREND_BASIS_SPECS[this.trendBasis];
            const records = this.dataset[basisSpec.datasetKey] || [];
            const spec = defs[this.el.trendMetric.value];
            const compareKey = this.el.trendCompare.value;
            const compareSpec = compareKey !== 'none' ? defs[compareKey] : null;
            const label = (seriesKey) => t(...basisSpec.labels[seriesKey]);
            const rolling = (key, size) => this.engine.computeRollingSeries(
                records, key, { windowSize: size, windowUnit: basisSpec.windowUnit }, defs, flags
            );
            const rawSeries = (key, s) => records.map((r) => (r.trip_count === 0 && !s.isAdditive
                ? null
                : this.engine.extractDisplayValue(r, key, defs, flags)));

            if (!spec || records.length === 0) {
                this.trendChart.render({ records: [], emptyText: this.emptyText() });
                this.el.trendFooter.textContent = '';
                return;
            }

            const series = [];
            if (this.el.showRaw.checked) series.push({ label: label('raw'), data: rawSeries(spec.key, spec), style: 'raw' });
            if (this.el.showShort.checked) series.push({ label: label('short'), data: rolling(spec.key, basisSpec.shortWindow), style: 'short' });
            if (this.el.showLong.checked) series.push({ label: label('long'), data: rolling(spec.key, basisSpec.longWindow), style: 'long' });

            const meanVal = this.engine.weightedMean(records, spec.key, defs, flags);
            const periodAvgLabel = t('analytics.period_avg', 'Period Avg');
            if (this.el.showMean.checked && meanVal !== null) {
                series.push({ label: periodAvgLabel, data: new Array(records.length).fill(meanVal), style: 'mean' });
            }

            let compareSeries = null;
            let compareLabel = null;
            if (compareSpec) {
                const smooth = this.el.showShort.checked || this.el.showLong.checked;
                compareSeries = smooth ? rolling(compareSpec.key, basisSpec.shortWindow) : rawSeries(compareSpec.key, compareSpec);
                compareLabel = `${compareSpec.label} (${smooth ? label('short') : label('raw')})`;
            }

            this.trendChart.render({
                records,
                basis: this.trendBasis,
                spec,
                series,
                compareSpec,
                compareSeries,
                compareLabel,
                emptyText: this.emptyText(),
            });

            const fmt = (v) => `${v.toFixed(spec.decimals)} ${spec.unit}`;
            const latestShort = rolling(spec.key, basisSpec.shortWindow).filter((v) => v !== null).pop();
            const parts = [];
            if (meanVal !== null) parts.push(`${spec.label} · ${periodAvgLabel}: ${fmt(meanVal)}`);
            if (latestShort !== undefined) parts.push(`${t('analytics.latest', 'Latest')} ${label('short')}: ${fmt(latestShort)}`);
            this.el.trendFooter.textContent = parts.join('  ·  ');
        }

        renderBreakdown(defs, flags) {
            const targetKey = this.el.breakdownMetric.value;
            const targetSpec = defs[targetKey];
            const viewMode = this.el.breakdownGroup.value;
            const trips = this.dataset.trips || [];

            if (viewMode === 'histogram') {
                const hist = this.engine.computeHistogram(trips, targetKey, defs, flags);
                this.breakdownChart.render({
                    mode: 'histogram',
                    bins: hist.bins,
                    total: hist.total,
                    targetSpec,
                    emptyText: this.emptyText(),
                });
                if (this.el.breakdownSummary) {
                    if (hist.total > 0 && targetSpec && hist.median !== null) {
                        const fmt = (v) => `${v.toFixed(targetSpec.decimals)} ${targetSpec.unit}`;
                        const rangeStr = `${hist.p25.toFixed(targetSpec.decimals)}–${fmt(hist.p75)}`;
                        this.el.breakdownSummary.textContent = [
                            `${t('analytics.median', 'Median')}: ${fmt(hist.median)}`,
                            `${t('analytics.typical_range', 'Typical (25–75%)')}: ${rangeStr}`,
                            `${hist.total} ${t('analytics.trips_word', 'trips')}`,
                        ].join('  ·  ');
                    } else {
                        this.el.breakdownSummary.textContent = '';
                    }
                }
                return;
            }

            const buckets = this.engine.computeFactorBreakdown(trips, viewMode, targetKey, defs, flags);
            const selectedOpt = this.el.breakdownGroup.selectedOptions?.[0];
            const groupLabel = selectedOpt ? selectedOpt.textContent : '';
            this.breakdownChart.render({
                mode: 'calendar',
                buckets,
                groupLabel,
                targetSpec,
                emptyText: this.emptyText(),
            });

            if (this.el.breakdownSummary) {
                const active = buckets.filter((b) => b.count > 0 && b.mean !== null);
                if (active.length >= 2 && targetSpec) {
                    const sorted = [...active].sort((a, b) => a.mean - b.mean);
                    const low = sorted[0];
                    const high = sorted[sorted.length - 1];
                    const fmt = (v) => `${v.toFixed(targetSpec.decimals)} ${targetSpec.unit}`;
                    this.el.breakdownSummary.textContent = [
                        `${t('analytics.lowest', 'Lowest')}: ${low.label} (${fmt(low.mean)})`,
                        `${t('analytics.highest', 'Highest')}: ${high.label} (${fmt(high.mean)})`,
                    ].join('  ·  ');
                } else {
                    this.el.breakdownSummary.textContent = '';
                }
            }
        }

        renderScatter(defs, flags) {
            const xSpec = defs[this.el.scatterX.value];
            const ySpec = defs[this.el.scatterY.value];
            const tz = window.appConfig?.timezone || 'UTC';
            const points = [];
            if (xSpec && ySpec) {
                (this.dataset.trips || []).forEach((trip) => {
                    const x = this.engine.extractDisplayValue(trip, xSpec.key, defs, flags);
                    const y = this.engine.extractDisplayValue(trip, ySpec.key, defs, flags);
                    if (x === null || y === null) return;
                    points.push({ x, y, label: window.safeLocaleString(trip.start_timestamp, undefined, { timeZone: tz }) });
                });
            }
            const analysis = this.engine.analyzeScatter(points, {
                excludeOutliers: this.el.excludeOutliers.checked,
                xSpec,
                ySpec,
            });
            this.scatterChart.render({
                analysis,
                xSpec,
                ySpec,
                showTrendline: this.el.showTrendline.checked,
                showBinnedCurve: this.el.showBinned.checked,
                emptyText: this.emptyText(),
            });

            const outliersText = analysis.excludedCount > 0
                ? ` (${t('analytics.outliers_hidden', '{count} outliers hidden', { count: analysis.excludedCount })})`
                : '';
            const tripsText = `${analysis.n} ${t('analytics.trips_word', 'trips')}${outliersText}`;
            const strength = this.engine.describeStrength(analysis.pearsonR);
            const corrLabel = t('analytics.correlation', 'Correlation');
            this.el.scatterSummary.textContent = strength
                ? `${corrLabel}: r = ${analysis.pearsonR >= 0 ? '+' : ''}${analysis.pearsonR.toFixed(2)} (${t(`analytics.strength_${strength.key}`, strength.fallback)})  ·  ${tripsText}`
                : `${corrLabel}: ${t('analytics.not_enough_data', 'not enough data')}  ·  ${tripsText}`;
        }

        plotCorrelationPair(row) {
            this.el.scatterX.value = row.xKey;
            this.el.scatterY.value = row.yKey;
            this.metricDefaults.onUserChoice('scatterY');
            // Mirror the table's outlier mode so the plot shows the same r and n as the clicked row.
            this.el.excludeOutliers.checked = this.el.corrExcludeOutliers.checked;
            this.saveState();
            const flags = this.engine.getUnitFlags();
            this.renderScatter(this.engine.getDefinitions(flags), flags);
            document.getElementById('factor-scatter-chart')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }

        renderBattery() {
            const matches = this.dataset.vin === this.battery?.vin;
            this.batteryPanel.render(this.battery, matches ? this.dataset.summary?.implied_full_ev_range_km : null);
        }

        renderAll() {
            const flags = this.engine.getUnitFlags();
            const defs = this.engine.getDefinitions(flags);
            this.renderKPIs(defs, flags);
            this.renderTrend(defs, flags);
            this.renderBreakdown(defs, flags);
            this.renderScatter(defs, flags);
            this.renderBattery();
            this.mileagePanel.render(this.timeRange.getRange());
            if (this.mileagePanel.data) this.serviceCard.render(this.mileagePanel.data);
        }

        // --- Events --------------------------------------------------------------

        bindEvents() {
            this.el.filtersToggle.addEventListener('click', () => this.toggleFilterStrip());
            [this.el.countrySelect, this.el.timeOfDay, this.el.driveMode, this.el.minDistInput].forEach((ctrl) => {
                ctrl.addEventListener('change', () => this.onScopeChange());
            });
            this.el.resetBtn.addEventListener('click', () => {
                this.el.countrySelect.value = DEFAULT_STATE.country;
                this.el.timeOfDay.value = DEFAULT_STATE.timeOfDay;
                this.el.driveMode.value = DEFAULT_STATE.driveMode;
                this.el.minDistInput.value = DEFAULT_STATE.minDist;
                this.onScopeChange();
            });

            // Registered before the listeners that save the state.
            Object.entries(this.metricDefaults.selects).forEach(([key, select]) => {
                select.addEventListener('change', () => this.metricDefaults.onUserChoice(key));
            });

            this.el.basisToggle.addEventListener('click', (event) => {
                const btn = event.target.closest('.segment');
                if (!btn || btn.dataset.basis === this.trendBasis) return;
                this.trendBasis = btn.dataset.basis;
                this.updateBasisToggle();
                this.saveState();
                this.renderAll();
            });

            [
                this.el.trendMetric, this.el.trendCompare, this.el.showRaw, this.el.showShort,
                this.el.showLong, this.el.showMean, this.el.breakdownGroup, this.el.breakdownMetric,
                this.el.scatterX, this.el.scatterY, this.el.showTrendline, this.el.showBinned,
                this.el.excludeOutliers,
            ].forEach((ctrl) => {
                ctrl.addEventListener('change', () => {
                    this.saveState();
                    this.renderAll();
                });
            });

            this.el.swapBtn.addEventListener('click', () => {
                [this.el.scatterX.value, this.el.scatterY.value] = [this.el.scatterY.value, this.el.scatterX.value];
                this.metricDefaults.onUserChoice('scatterY');
                this.saveState();
                this.renderAll();
            });

            this.correlations.bind(() => this.saveState());

            [
                this.el.mileageUnit, this.el.mileageShowBars, this.el.mileageShow7, this.el.mileageShow30,
                this.el.mileageShow90, this.el.mileageShow365, this.el.mileageAllowIncomplete,
            ].forEach((ctrl) => {
                ctrl.addEventListener('change', () => {
                    this.saveState();
                    this.mileagePanel.render(this.timeRange.getRange());
                });
            });
            this.serviceCard.bind();
            this.batteryPanel.bind(() => this.saveState());

            window.addEventListener('i18nUpdated', () => {
                this.refreshMetricDropdowns();
                this.updateBasisToggle();
                this.renderAll();
                this.correlations.render();
            });
        }

        async init() {
            await window.apiClient.loadAppConfig();
            this.refreshMetricDropdowns();
            const saved = this.loadSavedState();
            this.applyState(saved);
            this.bindEvents();

            try {
                const vehicles = await window.apiClient.getJson('api/vehicles');
                if (!vehicles || vehicles.length === 0) {
                    const noVehMsg = t('dashboard.no_vehicles', 'No vehicles found');
                    [this.trendChart, this.scatterChart, this.breakdownChart, this.mileagePanel.chart]
                        .forEach((c) => c.drawEmptyMessage(noVehMsg));
                    this.serviceCard.render(null);
                    return;
                }

                window.vehicleSelector.populateSelect(this.el.vehicleSelect, vehicles, {
                    containerEl: this.el.vehicleGroup,
                    allCarsFirst: true,
                    onChange: async (chosenVin) => {
                        await this.loadCountries(chosenVin, 'all');
                        this.onScopeChange();
                    },
                });

                this.batteryPanel.aliases = new Map(vehicles.map((v) => [v.vin, v.alias || v.vin]));
                await this.loadCountries(this.el.vehicleSelect.value, saved.country);
                this.updateFilterBadge();
                if (this.countActiveFilters() > 0) this.toggleFilterStrip(true);
                await Promise.all([this.fetchDataset(), this.fetchBattery(), this.fetchMileage()]);
            } catch (err) {
                console.error('Failed to initialize Driving Statistics page:', err);
                window.showErrorToast?.(`Failed to initialize statistics page: ${err.message}`);
            }
        }
    }

    const page = new AnalyticsPage();
    page.init();
});
