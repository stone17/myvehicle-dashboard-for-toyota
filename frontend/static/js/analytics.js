document.addEventListener('DOMContentLoaded', () => {
    const STORAGE_KEY = 'vehicle_analytics_state_v1';

    const PRESETS = {
        fuel_windows: {
            basis: 'daily',
            windowUnit: 'days',
            leftMetric: 'fuel_consumption_l_100km',
            rightMetric: 'none',
            showRaw: true,
            w1Enabled: true,
            w1Size: 7,
            w2Enabled: true,
            w2Size: 30,
            w3Enabled: false,
            w3Size: 90,
            corrX: 'ev_ratio_pct',
            corrY: 'fuel_consumption_l_100km',
            breakdownGroup: 'distance',
            breakdownMetric: 'fuel_consumption_l_100km',
        },
        fuel_ev: {
            basis: 'daily',
            windowUnit: 'days',
            leftMetric: 'fuel_consumption_l_100km',
            rightMetric: 'ev_ratio_pct',
            showRaw: false,
            w1Enabled: true,
            w1Size: 14,
            w2Enabled: false,
            w2Size: 30,
            w3Enabled: false,
            w3Size: 90,
            smoothRight: true,
            corrX: 'ev_ratio_pct',
            corrY: 'fuel_consumption_l_100km',
            breakdownGroup: 'ev_ratio',
            breakdownMetric: 'fuel_consumption_l_100km',
        },
        fuel_speed: {
            basis: 'trip',
            windowUnit: 'trips',
            leftMetric: 'fuel_consumption_l_100km',
            rightMetric: 'average_speed_kmh',
            showRaw: false,
            w1Enabled: true,
            w1Size: 15,
            w2Enabled: false,
            w2Size: 50,
            w3Enabled: false,
            w3Size: 100,
            smoothRight: true,
            corrX: 'average_speed_kmh',
            corrY: 'fuel_consumption_l_100km',
            breakdownGroup: 'speed',
            breakdownMetric: 'fuel_consumption_l_100km',
        },
        fuel_highway: {
            basis: 'daily',
            windowUnit: 'days',
            leftMetric: 'fuel_consumption_l_100km',
            rightMetric: 'highway_ratio_pct',
            showRaw: false,
            w1Enabled: true,
            w1Size: 14,
            w2Enabled: false,
            w2Size: 30,
            w3Enabled: false,
            w3Size: 90,
            smoothRight: true,
            corrX: 'highway_ratio_pct',
            corrY: 'fuel_consumption_l_100km',
            breakdownGroup: 'distance',
            breakdownMetric: 'fuel_consumption_l_100km',
        },
        hybrid_scores: {
            basis: 'trip',
            windowUnit: 'trips',
            leftMetric: 'score_global',
            rightMetric: 'eco_ratio_pct',
            showRaw: true,
            w1Enabled: true,
            w1Size: 10,
            w2Enabled: true,
            w2Size: 30,
            w3Enabled: false,
            w3Size: 60,
            smoothRight: true,
            corrX: 'score_constant_speed',
            corrY: 'fuel_consumption_l_100km',
            breakdownGroup: 'hour',
            breakdownMetric: 'score_global',
        },
    };

    class AnalyticsPage {
        constructor() {
            this.engine = window.analyticsMetrics;
            const { RollingTrendChart, CorrelationScatterChart, FactorBreakdownChart } = window.AnalyticsChartClasses;

            this.rollingChart = new RollingTrendChart(document.getElementById('rolling-trend-chart'));
            this.scatterChart = new CorrelationScatterChart(document.getElementById('correlation-scatter-chart'));
            this.breakdownChart = new FactorBreakdownChart(document.getElementById('factor-breakdown-chart'));

            this.dataset = { trips: [], daily: [], summary: {} };
            this.vehicles = [];
            this.activePreset = 'fuel_windows';

            this.cacheElements();
        }

        cacheElements() {
            this.el = {
                subtitleBadge: document.getElementById('analytics-subtitle-badge'),
                presetBar: document.getElementById('analytics-preset-bar'),
                vehicleGroup: document.getElementById('analytics-vehicle-group'),
                vehicleSelect: document.getElementById('analytics-vehicle-select'),
                periodSelect: document.getElementById('analytics-period-select'),
                fromWrap: document.getElementById('analytics-from-wrap'),
                toWrap: document.getElementById('analytics-to-wrap'),
                fromDate: document.getElementById('analytics-from-date'),
                toDate: document.getElementById('analytics-to-date'),
                countrySelect: document.getElementById('analytics-country-select'),
                minDistInput: document.getElementById('analytics-min-dist'),
                minDistUnit: document.getElementById('min-dist-unit-label'),
                timeOfDay: document.getElementById('analytics-time-of-day'),
                resetBtn: document.getElementById('analytics-reset-btn'),

                kpiTripsVal: document.getElementById('kpi-trips-val'),
                kpiTripsSub: document.getElementById('kpi-trips-sub'),
                kpiConsVal: document.getElementById('kpi-consumption-val'),
                kpiConsSub: document.getElementById('kpi-consumption-sub'),
                kpiDistVal: document.getElementById('kpi-distance-val'),
                kpiDistSub: document.getElementById('kpi-distance-sub'),
                kpiEvVal: document.getElementById('kpi-ev-val'),
                kpiEvSub: document.getElementById('kpi-ev-sub'),
                kpiSpeedVal: document.getElementById('kpi-speed-val'),
                kpiSpeedSub: document.getElementById('kpi-speed-sub'),
                kpiScoreVal: document.getElementById('kpi-score-val'),
                kpiScoreSub: document.getElementById('kpi-score-sub'),

                rollingBasis: document.getElementById('rolling-basis-select'),
                rollingUnit: document.getElementById('rolling-unit-select'),
                rollingWeight: document.getElementById('rolling-weight-select'),
                rollingLeft: document.getElementById('rolling-left-metric'),
                rollingRight: document.getElementById('rolling-right-metric'),
                showRaw: document.getElementById('rolling-show-raw'),
                w1Enabled: document.getElementById('rolling-w1-enabled'),
                w1Size: document.getElementById('rolling-w1-size'),
                w2Enabled: document.getElementById('rolling-w2-enabled'),
                w2Size: document.getElementById('rolling-w2-size'),
                w3Enabled: document.getElementById('rolling-w3-enabled'),
                w3Size: document.getElementById('rolling-w3-size'),
                quickWinChips: document.getElementById('rolling-quick-win-chips'),
                showMean: document.getElementById('rolling-show-mean'),
                smoothRightWrap: document.getElementById('rolling-smooth-right-wrap'),
                smoothRight: document.getElementById('rolling-smooth-right'),
                rollingFooter: document.getElementById('rolling-stats-footer'),

                corrSwapBtn: document.getElementById('corr-swap-btn'),
                corrX: document.getElementById('corr-x-metric'),
                corrY: document.getElementById('corr-y-metric'),
                corrColor: document.getElementById('corr-color-metric'),
                corrSource: document.getElementById('corr-source-select'),
                corrTrend: document.getElementById('corr-show-trendline'),
                corrBinned: document.getElementById('corr-show-binned'),
                corrOutliers: document.getElementById('corr-filter-outliers'),
                corrBadges: document.getElementById('corr-badges-strip'),
                corrColorLegend: document.getElementById('corr-color-legend'),

                rankingMethod: document.getElementById('ranking-method-select'),
                rankingTargetName: document.getElementById('ranking-target-name'),
                rankingList: document.getElementById('correlation-ranking-list'),

                breakdownGroup: document.getElementById('breakdown-group-select'),
                breakdownMetric: document.getElementById('breakdown-metric-select'),
            };
        }

        populateMetricSelect(selectEl, defs, { includeNone = false, noneLabel = 'None', excludeTripOnly = false } = {}) {
            if (!selectEl) return;
            const prev = selectEl.value;
            selectEl.innerHTML = '';

            if (includeNone) {
                selectEl.appendChild(new Option(noneLabel, 'none'));
            }

            const grouped = {};
            Object.values(defs).forEach((spec) => {
                if (excludeTripOnly && spec.tripOnly) return;
                if (!grouped[spec.category]) grouped[spec.category] = [];
                grouped[spec.category].push(spec);
            });

            Object.entries(grouped).forEach(([cat, specs]) => {
                const group = document.createElement('optgroup');
                group.label = cat;
                specs.forEach((spec) => {
                    group.appendChild(new Option(`${spec.label} (${spec.unit})`, spec.key));
                });
                selectEl.appendChild(group);
            });

            if (prev && Array.from(selectEl.options).some((o) => o.value === prev)) {
                selectEl.value = prev;
            }
        }

        populateColorSelect(defs) {
            const sel = this.el.corrColor;
            const prev = sel.value;
            sel.innerHTML = '';
            sel.appendChild(new Option('None (Uniform)', 'none'));
            sel.appendChild(new Option('Day vs Night', 'night_trip'));

            const colorCandidates = [
                'ev_ratio_pct',
                'highway_ratio_pct',
                'average_speed_kmh',
                'distance_km',
                'score_global',
                'fuel_consumption_l_100km',
                'hour_of_day',
            ];
            colorCandidates.forEach((key) => {
                if (defs[key]) {
                    sel.appendChild(new Option(`${defs[key].label} (${defs[key].unit})`, key));
                }
            });

            if (prev && Array.from(sel.options).some((o) => o.value === prev)) {
                sel.value = prev;
            } else {
                sel.value = 'highway_ratio_pct';
            }
        }

        refreshMetricDropdowns() {
            const flags = this.engine.getUnitFlags();
            const defs = this.engine.getDefinitions(flags);
            const isDailyRolling = this.el.rollingBasis.value === 'daily';

            this.el.minDistUnit.textContent = `(${flags.isImperial ? 'mi' : 'km'})`;

            this.populateMetricSelect(this.el.rollingLeft, defs, { excludeTripOnly: isDailyRolling });
            this.populateMetricSelect(this.el.rollingRight, defs, { includeNone: true, excludeTripOnly: isDailyRolling });
            this.populateMetricSelect(this.el.corrX, defs);
            this.populateMetricSelect(this.el.corrY, defs);
            this.populateMetricSelect(this.el.breakdownMetric, defs);
            this.populateColorSelect(defs);
        }

        updateWindowUnitUI() {
            const flags = this.engine.getUnitFlags();
            const unit = this.el.rollingUnit.value;
            const distUnit = flags.isImperial ? 'mi' : 'km';
            const tag = unit === 'days' ? 'd' : (unit === 'trips' ? 'tr' : distUnit);

            document.querySelectorAll('.win-unit-tag').forEach((span) => {
                span.textContent = tag;
            });

            const chipPresets = unit === 'days'
                ? [[7, 30], [14, 60], [30, 90]]
                : (unit === 'trips' ? [[5, 20], [10, 40], [25, 100]] : [[50, 250], [100, 500], [250, 1000]]);

            this.el.quickWinChips.innerHTML = '';
            chipPresets.forEach(([a, b]) => {
                const btn = document.createElement('button');
                btn.type = 'button';
                btn.className = 'quick-win-btn';
                btn.textContent = `${a}/${b}${tag}`;
                btn.addEventListener('click', () => {
                    this.el.w1Enabled.checked = true;
                    this.el.w1Size.value = String(a);
                    this.el.w2Enabled.checked = true;
                    this.el.w2Size.value = String(b);
                    this.clearActivePresetHighlight();
                    this.saveState();
                    this.renderAllCharts();
                });
                this.el.quickWinChips.appendChild(btn);
            });
        }

        updateCustomDateVisibility() {
            const isCustom = this.el.periodSelect.value === 'custom';
            this.el.fromWrap.classList.toggle('hidden', !isCustom);
            this.el.toWrap.classList.toggle('hidden', !isCustom);
            this.el.smoothRightWrap.classList.toggle('hidden', this.el.rollingRight.value === 'none');
        }

        applyPreset(presetName, shouldRender = true) {
            const p = PRESETS[presetName];
            if (!p) return;
            this.activePreset = presetName;

            this.el.rollingBasis.value = p.basis;
            this.el.rollingUnit.value = p.windowUnit;
            this.refreshMetricDropdowns();
            this.updateWindowUnitUI();

            this.el.rollingLeft.value = p.leftMetric;
            this.el.rollingRight.value = p.rightMetric;
            this.el.showRaw.checked = Boolean(p.showRaw);
            this.el.w1Enabled.checked = Boolean(p.w1Enabled);
            this.el.w1Size.value = String(p.w1Size);
            this.el.w2Enabled.checked = Boolean(p.w2Enabled);
            this.el.w2Size.value = String(p.w2Size);
            this.el.w3Enabled.checked = Boolean(p.w3Enabled);
            this.el.w3Size.value = String(p.w3Size);
            if (p.smoothRight !== undefined) this.el.smoothRight.checked = Boolean(p.smoothRight);

            this.el.corrX.value = p.corrX;
            this.el.corrY.value = p.corrY;
            this.el.breakdownGroup.value = p.breakdownGroup;
            this.el.breakdownMetric.value = p.breakdownMetric;

            this.el.presetBar.querySelectorAll('.preset-chip').forEach((btn) => {
                btn.classList.toggle('active', btn.dataset.preset === presetName);
            });

            this.updateCustomDateVisibility();
            if (shouldRender) {
                this.saveState();
                this.renderAllCharts();
            }
        }

        clearActivePresetHighlight() {
            this.activePreset = null;
            this.el.presetBar.querySelectorAll('.preset-chip').forEach((btn) => btn.classList.remove('active'));
        }

        saveState() {
            const state = {
                period: this.el.periodSelect.value,
                fromDate: this.el.fromDate.value,
                toDate: this.el.toDate.value,
                country: this.el.countrySelect.value,
                minDist: this.el.minDistInput.value,
                timeOfDay: this.el.timeOfDay.value,
                rollingBasis: this.el.rollingBasis.value,
                rollingUnit: this.el.rollingUnit.value,
                rollingWeight: this.el.rollingWeight.value,
                rollingLeft: this.el.rollingLeft.value,
                rollingRight: this.el.rollingRight.value,
                showRaw: this.el.showRaw.checked,
                w1Enabled: this.el.w1Enabled.checked,
                w1Size: this.el.w1Size.value,
                w2Enabled: this.el.w2Enabled.checked,
                w2Size: this.el.w2Size.value,
                w3Enabled: this.el.w3Enabled.checked,
                w3Size: this.el.w3Size.value,
                showMean: this.el.showMean.checked,
                smoothRight: this.el.smoothRight.checked,
                corrX: this.el.corrX.value,
                corrY: this.el.corrY.value,
                corrColor: this.el.corrColor.value,
                corrSource: this.el.corrSource.value,
                corrTrend: this.el.corrTrend.checked,
                corrBinned: this.el.corrBinned.checked,
                corrOutliers: this.el.corrOutliers.checked,
                rankingMethod: this.el.rankingMethod.value,
                breakdownGroup: this.el.breakdownGroup.value,
                breakdownMetric: this.el.breakdownMetric.value,
                activePreset: this.activePreset,
            };
            localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
        }

        restoreState() {
            this.applyPreset('fuel_windows', false);
            const raw = localStorage.getItem(STORAGE_KEY);
            if (!raw) return null;
            try {
                const s = JSON.parse(raw);
                if (s.period) this.el.periodSelect.value = s.period;
                if (s.fromDate) this.el.fromDate.value = s.fromDate;
                if (s.toDate) this.el.toDate.value = s.toDate;
                if (s.minDist !== undefined) this.el.minDistInput.value = s.minDist;
                if (s.timeOfDay) this.el.timeOfDay.value = s.timeOfDay;
                if (s.rollingBasis) this.el.rollingBasis.value = s.rollingBasis;
                if (s.rollingUnit) this.el.rollingUnit.value = s.rollingUnit;
                if (s.rollingWeight) this.el.rollingWeight.value = s.rollingWeight;

                this.refreshMetricDropdowns();
                this.updateWindowUnitUI();

                if (s.rollingLeft) this.el.rollingLeft.value = s.rollingLeft;
                if (s.rollingRight) this.el.rollingRight.value = s.rollingRight;
                if (s.showRaw !== undefined) this.el.showRaw.checked = s.showRaw;
                if (s.w1Enabled !== undefined) this.el.w1Enabled.checked = s.w1Enabled;
                if (s.w1Size) this.el.w1Size.value = s.w1Size;
                if (s.w2Enabled !== undefined) this.el.w2Enabled.checked = s.w2Enabled;
                if (s.w2Size) this.el.w2Size.value = s.w2Size;
                if (s.w3Enabled !== undefined) this.el.w3Enabled.checked = s.w3Enabled;
                if (s.w3Size) this.el.w3Size.value = s.w3Size;
                if (s.showMean !== undefined) this.el.showMean.checked = s.showMean;
                if (s.smoothRight !== undefined) this.el.smoothRight.checked = s.smoothRight;
                if (s.corrX) this.el.corrX.value = s.corrX;
                if (s.corrY) this.el.corrY.value = s.corrY;
                if (s.corrColor) this.el.corrColor.value = s.corrColor;
                if (s.corrSource) this.el.corrSource.value = s.corrSource;
                if (s.corrTrend !== undefined) this.el.corrTrend.checked = s.corrTrend;
                if (s.corrBinned !== undefined) this.el.corrBinned.checked = s.corrBinned;
                if (s.corrOutliers !== undefined) this.el.corrOutliers.checked = s.corrOutliers;
                if (s.rankingMethod) this.el.rankingMethod.value = s.rankingMethod;
                if (s.breakdownGroup) this.el.breakdownGroup.value = s.breakdownGroup;
                if (s.breakdownMetric) this.el.breakdownMetric.value = s.breakdownMetric;

                this.activePreset = s.activePreset || null;
                this.el.presetBar.querySelectorAll('.preset-chip').forEach((btn) => {
                    btn.classList.toggle('active', btn.dataset.preset === this.activePreset);
                });
                this.updateCustomDateVisibility();
                return s;
            } catch (err) {
                console.error('Failed to restore analytics state:', err);
                localStorage.removeItem(STORAGE_KEY);
                return null;
            }
        }

        async loadCountries(vin, savedCountry = 'all') {
            if (!vin) return;
            try {
                const countries = await window.apiClient.getJson(`/api/vehicles/${encodeURIComponent(vin)}/countries`);
                const allText = window.i18n ? window.i18n.t('analytics.all_countries') : '[All Countries]';
                this.el.countrySelect.innerHTML = '';
                this.el.countrySelect.appendChild(new Option(allText, 'all'));
                if (Array.isArray(countries)) {
                    countries.forEach((c) => this.el.countrySelect.appendChild(new Option(c, c)));
                }
                if (savedCountry && Array.from(this.el.countrySelect.options).some((o) => o.value === savedCountry)) {
                    this.el.countrySelect.value = savedCountry;
                }
            } catch (err) {
                console.error('Failed to load country options for analytics:', err);
                if (window.showErrorToast) {
                    window.showErrorToast(`Could not load country filter: ${err.message}`);
                }
            }
        }

        buildDatasetQueryParams(vin) {
            const params = new URLSearchParams();
            params.set('vin', vin);

            const period = this.el.periodSelect.value;
            if (period === 'custom') {
                if (this.el.fromDate.value) params.set('start_date', this.el.fromDate.value);
                if (this.el.toDate.value) params.set('end_date', this.el.toDate.value);
            } else if (period !== 'all') {
                const d = new Date();
                d.setDate(d.getDate() - parseInt(period, 10));
                const yyyy = d.getFullYear();
                const mm = String(d.getMonth() + 1).padStart(2, '0');
                const dd = String(d.getDate()).padStart(2, '0');
                params.set('start_date', `${yyyy}-${mm}-${dd}`);
            }

            if (this.el.countrySelect.value && this.el.countrySelect.value !== 'all') {
                params.set('countries', this.el.countrySelect.value);
            }

            const minDistRaw = parseFloat(this.el.minDistInput.value);
            if (!Number.isNaN(minDistRaw) && minDistRaw > 0) {
                const flags = this.engine.getUnitFlags();
                const minDistKm = flags.isImperial ? minDistRaw / 0.621371 : minDistRaw;
                params.set('min_distance_km', minDistKm.toFixed(3));
            }

            if (this.el.timeOfDay.value && this.el.timeOfDay.value !== 'all') {
                params.set('time_of_day', this.el.timeOfDay.value);
            }

            return params;
        }

        async fetchDataset() {
            const vin = this.el.vehicleSelect?.value;
            if (!vin) return;

            try {
                const params = this.buildDatasetQueryParams(vin);
                this.dataset = await window.apiClient.getJson(`/api/analytics/dataset?${params.toString()}`);
                this.renderKPIs();
                this.renderAllCharts();
            } catch (err) {
                console.error('Failed to fetch analytics dataset:', err);
                if (window.showErrorToast) {
                    window.showErrorToast(`Failed to load analytics data: ${err.message}`);
                }
            }
        }

        renderKPIs() {
            const s = this.dataset.summary || {};
            const trips = this.dataset.trips || [];
            const flags = this.engine.getUnitFlags();
            const defs = this.engine.getDefinitions(flags);

            this.el.subtitleBadge.textContent = `(${s.trip_count || 0} trips)`;
            this.el.kpiTripsVal.textContent = String(s.trip_count || 0);
            this.el.kpiTripsSub.textContent = `${s.active_days || 0} active days`;

            const consSpec = defs.fuel_consumption_l_100km;
            const weightedCons = this.engine.convertCanonicalValue(s.weighted_consumption_l_100km, consSpec, flags);
            const tripConsVals = trips
                .map((t) => this.engine.extractDisplayValue(t, 'fuel_consumption_l_100km', defs, flags))
                .filter((v) => v !== null);
            const medCons = this.engine.computeMedian(tripConsVals);
            this.el.kpiConsVal.textContent = weightedCons !== null ? `${weightedCons.toFixed(consSpec.decimals)} ${consSpec.unit}` : 'N/A';
            this.el.kpiConsSub.textContent = medCons !== null ? `Median trip: ${medCons.toFixed(consSpec.decimals)} ${consSpec.unit}` : '';

            const distSpec = defs.distance_km;
            const fuelSpec = defs.fuel_liters;
            const totDist = this.engine.convertCanonicalValue(s.total_distance_km || 0, distSpec, flags);
            const totFuel = this.engine.convertCanonicalValue(s.total_fuel_liters || 0, fuelSpec, flags);
            this.el.kpiDistVal.textContent = totDist !== null ? `${totDist.toFixed(0)} ${distSpec.unit}` : '0';
            this.el.kpiDistSub.textContent = totFuel !== null ? `Fuel: ${totFuel.toFixed(1)} ${fuelSpec.unit}` : '';

            this.el.kpiEvVal.textContent = s.weighted_ev_ratio_pct !== null && s.weighted_ev_ratio_pct !== undefined
                ? `${s.weighted_ev_ratio_pct.toFixed(1)} %`
                : 'N/A';
            const evTimeMean = this.engine.computeOverallMetricMean(trips, 'ev_time_ratio_pct', true, defs, flags);
            this.el.kpiEvSub.textContent = evTimeMean !== null ? `Time in EV: ${evTimeMean.toFixed(1)} %` : '';

            const spdSpec = defs.average_speed_kmh;
            const avgSpd = this.engine.convertCanonicalValue(s.weighted_average_speed_kmh, spdSpec, flags);
            this.el.kpiSpeedVal.textContent = avgSpd !== null ? `${avgSpd.toFixed(1)} ${spdSpec.unit}` : 'N/A';
            this.el.kpiSpeedSub.textContent = s.weighted_highway_ratio_pct !== null && s.weighted_highway_ratio_pct !== undefined
                ? `Highway: ${s.weighted_highway_ratio_pct.toFixed(1)} %`
                : '';

            this.el.kpiScoreVal.textContent = s.weighted_score_global !== null && s.weighted_score_global !== undefined
                ? `${s.weighted_score_global.toFixed(1)} pts`
                : 'N/A';
            const ecoMean = this.engine.computeOverallMetricMean(trips, 'eco_ratio_pct', true, defs, flags);
            this.el.kpiScoreSub.textContent = ecoMean !== null ? `HDC Eco: ${ecoMean.toFixed(1)} %` : '';
        }

        renderRollingSection(defs, flags) {
            const basis = this.el.rollingBasis.value;
            const windowUnit = this.el.rollingUnit.value;
            const isWeighted = this.el.rollingWeight.value === 'weighted';
            const leftKey = this.el.rollingLeft.value;
            const rightKey = this.el.rollingRight.value;
            const leftSpec = defs[leftKey];
            const rightSpec = rightKey !== 'none' ? defs[rightKey] : null;

            const records = basis === 'daily' ? (this.dataset.daily || []) : (this.dataset.trips || []);
            const emptyText = window.i18n ? window.i18n.t('analytics.no_data') : 'No trip data matches the current filters.';

            const distTag = flags.isImperial ? 'mi' : 'km';
            const unitSuffix = windowUnit === 'days' ? 'd' : (windowUnit === 'trips' ? ' trips' : ` ${distTag}`);

            const rawLeft = this.el.showRaw.checked
                ? records.map((r) => (r.trip_count === 0 && !leftSpec.isAdditive ? null : this.engine.extractDisplayValue(r, leftKey, defs, flags)))
                : null;

            const windows = [];
            const winInputs = [
                [this.el.w1Enabled.checked, parseInt(this.el.w1Size.value, 10) || 7],
                [this.el.w2Enabled.checked, parseInt(this.el.w2Size.value, 10) || 30],
                [this.el.w3Enabled.checked, parseInt(this.el.w3Size.value, 10) || 90],
            ];

            winInputs.forEach(([enabled, size]) => {
                if (!enabled) return;
                const series = this.engine.computeRollingSeries(records, leftKey, {
                    windowSize: size,
                    windowUnit,
                    weighted: isWeighted,
                    defs,
                    unitFlags: flags,
                });
                windows.push({ label: `Rolling ${size}${unitSuffix}`, size, series });
            });

            const meanVal = this.engine.computeOverallMetricMean(records, leftKey, isWeighted, defs, flags);
            const meanToDraw = this.el.showMean.checked ? meanVal : null;

            let rightSeries = null;
            let rightSmoothedLabel = null;
            if (rightSpec) {
                const w1Size = parseInt(this.el.w1Size.value, 10) || 7;
                if (this.el.smoothRight.checked) {
                    rightSeries = this.engine.computeRollingSeries(records, rightKey, {
                        windowSize: w1Size,
                        windowUnit,
                        weighted: isWeighted,
                        defs,
                        unitFlags: flags,
                    });
                    rightSmoothedLabel = `${rightSpec.label} (Rolling ${w1Size}${unitSuffix})`;
                } else {
                    rightSeries = records.map((r) => (r.trip_count === 0 && !rightSpec.isAdditive ? null : this.engine.extractDisplayValue(r, rightKey, defs, flags)));
                    rightSmoothedLabel = `${rightSpec.label} (Raw)`;
                }
            }

            this.rollingChart.render({
                records,
                basis,
                leftSpec,
                rightSpec,
                rawLeft,
                windows,
                meanValue: meanToDraw,
                rightSeries,
                rightSmoothedLabel,
                emptyText,
            });

            const footerParts = [];
            if (meanVal !== null) {
                footerParts.push(`Period Mean: <strong>${meanVal.toFixed(leftSpec.decimals)} ${leftSpec.unit}</strong>`);
            }
            windows.forEach((w) => {
                const nonNull = w.series.filter((v) => v !== null && v !== undefined);
                if (nonNull.length > 0) {
                    const latest = nonNull[nonNull.length - 1];
                    const minV = Math.min(...nonNull);
                    const maxV = Math.max(...nonNull);
                    footerParts.push(
                        `${w.label} Latest: <strong>${latest.toFixed(leftSpec.decimals)} ${leftSpec.unit}</strong> (${minV.toFixed(leftSpec.decimals)}–${maxV.toFixed(leftSpec.decimals)})`
                    );
                }
            });

            if (rightSpec && rightSeries && windows.length > 0) {
                const xs = [];
                const ys = [];
                for (let i = 0; i < records.length; i++) {
                    const lv = windows[0].series[i];
                    const rv = rightSeries[i];
                    if (lv !== null && rv !== null) {
                        xs.push(lv);
                        ys.push(rv);
                    }
                }
                const overlayR = this.engine.pearson(xs, ys);
                if (overlayR !== null) {
                    footerParts.push(`Overlay Trend Correlation (r): <strong>${overlayR >= 0 ? '+' : ''}${overlayR.toFixed(2)}</strong>`);
                }
            }

            this.el.rollingFooter.innerHTML = footerParts.map((p) => `<span>${p}</span>`).join('');
        }

        buildCorrelationSeriesProvider(defs, flags) {
            const source = this.el.corrSource.value;
            const cache = {};

            if (source === 'rolling') {
                const basis = this.el.rollingBasis.value;
                const records = basis === 'daily' ? (this.dataset.daily || []) : (this.dataset.trips || []);
                const w1Size = parseInt(this.el.w1Size.value, 10) || 7;
                const windowUnit = this.el.rollingUnit.value;
                const weighted = this.el.rollingWeight.value === 'weighted';
                return {
                    records,
                    getSeries: (key) => {
                        if (defs[key]?.tripOnly && basis === 'daily') return [];
                        if (!cache[key]) {
                            cache[key] = this.engine.computeRollingSeries(records, key, {
                                windowSize: w1Size,
                                windowUnit,
                                weighted,
                                defs,
                                unitFlags: flags,
                            });
                        }
                        return cache[key];
                    },
                };
            }

            if (source === 'daily') {
                const activeDays = (this.dataset.daily || []).filter((d) => d.trip_count > 0);
                return {
                    records: activeDays,
                    getSeries: (key) => {
                        if (defs[key]?.tripOnly) return [];
                        if (!cache[key]) {
                            cache[key] = activeDays.map((d) => this.engine.extractDisplayValue(d, key, defs, flags));
                        }
                        return cache[key];
                    },
                };
            }

            const trips = this.dataset.trips || [];
            return {
                records: trips,
                getSeries: (key) => {
                    if (!cache[key]) {
                        cache[key] = trips.map((t) => this.engine.extractDisplayValue(t, key, defs, flags));
                    }
                    return cache[key];
                },
            };
        }

        describeStrength(r) {
            if (r === null) return { text: 'N/A', cls: '' };
            const abs = Math.abs(r);
            const strength = abs >= 0.65 ? 'Strong' : (abs >= 0.35 ? 'Moderate' : (abs >= 0.15 ? 'Weak' : 'Very Weak'));
            const cls = abs >= 0.55 ? (r > 0 ? 'strong-pos' : 'strong-neg') : (abs >= 0.3 ? 'moderate' : '');
            return { text: strength, cls };
        }

        renderCorrelationSection(defs, flags) {
            const xKey = this.el.corrX.value;
            const yKey = this.el.corrY.value;
            const colorMode = this.el.corrColor.value;
            const xSpec = defs[xKey];
            const ySpec = defs[yKey];
            const colorSpec = colorMode !== 'none' && colorMode !== 'night_trip' ? defs[colorMode] : null;
            const tz = window.appConfig?.timezone || 'UTC';

            const provider = this.buildCorrelationSeriesProvider(defs, flags);
            const xSeries = provider.getSeries(xKey);
            const ySeries = provider.getSeries(yKey);
            const cSeries = colorSpec ? provider.getSeries(colorMode) : null;

            const rawPoints = [];
            for (let i = 0; i < provider.records.length; i++) {
                const xv = xSeries[i];
                const yv = ySeries[i];
                if (xv === null || xv === undefined || Number.isNaN(xv) || yv === null || yv === undefined || Number.isNaN(yv)) {
                    continue;
                }
                const rec = provider.records[i];
                const label = rec.start_timestamp
                    ? window.safeLocaleString(rec.start_timestamp, undefined, { timeZone: tz })
                    : rec.date;
                rawPoints.push({
                    x: xv,
                    y: yv,
                    c: cSeries ? cSeries[i] : null,
                    night: Boolean(rec.night_trip),
                    label,
                });
            }

            const analysis = this.engine.analyzeScatter(rawPoints, this.el.corrOutliers.checked);
            const emptyText = window.i18n ? window.i18n.t('analytics.no_data') : 'No trip data matches the current filters.';

            const { minColor, maxColor } = this.scatterChart.render({
                analysis,
                xSpec,
                ySpec,
                colorMode,
                colorSpec,
                showTrendline: this.el.corrTrend.checked,
                showBinnedCurve: this.el.corrBinned.checked,
                emptyText,
            });

            const pInfo = this.describeStrength(analysis.pearsonR);
            const rFmt = analysis.pearsonR !== null ? `${analysis.pearsonR >= 0 ? '+' : ''}${analysis.pearsonR.toFixed(2)} (${pInfo.text})` : 'N/A';
            const rhoFmt = analysis.spearmanRho !== null ? `${analysis.spearmanRho >= 0 ? '+' : ''}${analysis.spearmanRho.toFixed(2)}` : 'N/A';
            const r2Fmt = analysis.regression?.r2 !== null && analysis.regression?.r2 !== undefined ? analysis.regression.r2.toFixed(2) : 'N/A';
            const slopeFmt = analysis.regression
                ? `${analysis.regression.slope >= 0 ? '+' : ''}${analysis.regression.slope.toFixed(3)} ${ySpec.unit} / ${xSpec.unit}`
                : 'N/A';
            const outlierNote = analysis.outliersRemoved > 0 ? ` (${analysis.outliersRemoved} outliers hidden)` : '';

            this.el.corrBadges.innerHTML = `
                <span class="stat-badge ${pInfo.cls}">Pearson r: <strong>${rFmt}</strong></span>
                <span class="stat-badge">Spearman &rho;: <strong>${rhoFmt}</strong></span>
                <span class="stat-badge">R&sup2;: <strong>${r2Fmt}</strong></span>
                <span class="stat-badge">Slope: <strong>${slopeFmt}</strong></span>
                <span class="stat-badge">n = <strong>${analysis.n}</strong>${outlierNote}</span>
            `;

            if (colorMode === 'night_trip' && analysis.points.length > 0) {
                this.el.corrColorLegend.classList.remove('hidden');
                this.el.corrColorLegend.innerHTML = `
                    <span><span class="legend-dot" style="background:#f59e0b"></span>Daytime</span>
                    <span><span class="legend-dot" style="background:#6366f1"></span>Night Trip</span>
                `;
            } else if (colorSpec && minColor !== null && maxColor !== null) {
                this.el.corrColorLegend.classList.remove('hidden');
                this.el.corrColorLegend.innerHTML = `
                    <span>${colorSpec.label}: ${minColor.toFixed(colorSpec.decimals)} ${colorSpec.unit}</span>
                    <span class="color-gradient-strip"></span>
                    <span>${maxColor.toFixed(colorSpec.decimals)} ${colorSpec.unit}</span>
                `;
            } else {
                this.el.corrColorLegend.classList.add('hidden');
            }

            this.renderCorrelationRanking(provider, yKey, xKey, defs);
        }

        renderCorrelationRanking(provider, targetKey, activeXKey, defs) {
            const method = this.el.rankingMethod.value;
            this.el.rankingTargetName.textContent = defs[targetKey] ? `${defs[targetKey].label} (${defs[targetKey].unit})` : targetKey;

            const ranked = this.engine.rankCorrelations((k) => provider.getSeries(k), targetKey, defs, method);
            this.el.rankingList.innerHTML = '';

            if (ranked.length === 0) {
                this.el.rankingList.innerHTML = '<p class="subtle-hint">Need at least 3 data points to compute correlations.</p>';
                return;
            }

            ranked.forEach((item) => {
                const btn = document.createElement('button');
                btn.type = 'button';
                btn.className = `ranking-row ${item.key === activeXKey ? 'active' : ''}`;

                const halfPct = Math.min(50, Math.abs(item.coef) * 50);
                const leftStyle = item.coef >= 0 ? 'left: 50%;' : `left: ${(50 - halfPct).toFixed(1)}%;`;
                const sign = item.coef >= 0 ? '+' : '';

                btn.innerHTML = `
                    <span class="ranking-metric-name" title="${item.label} (${item.category})">${item.label}</span>
                    <span class="ranking-bar-track">
                        <span class="ranking-bar-center"></span>
                        <span class="ranking-bar-fill ${item.coef >= 0 ? 'pos' : 'neg'}" style="${leftStyle} width: ${halfPct.toFixed(1)}%;"></span>
                    </span>
                    <span class="ranking-coef">${sign}${item.coef.toFixed(2)}</span>
                `;

                btn.addEventListener('click', () => {
                    this.el.corrX.value = item.key;
                    this.clearActivePresetHighlight();
                    this.saveState();
                    const flags = this.engine.getUnitFlags();
                    this.renderCorrelationSection(this.engine.getDefinitions(flags), flags);
                });

                this.el.rankingList.appendChild(btn);
            });
        }

        renderBreakdownSection(defs, flags) {
            const groupBy = this.el.breakdownGroup.value;
            const targetKey = this.el.breakdownMetric.value;
            const targetSpec = defs[targetKey];
            const buckets = this.engine.computeFactorBreakdown(this.dataset.trips || [], groupBy, targetKey, defs, flags);
            const emptyText = window.i18n ? window.i18n.t('analytics.no_data') : 'No trip data matches the current filters.';

            this.breakdownChart.render({
                buckets,
                targetSpec,
                emptyText,
            });
        }

        renderAllCharts() {
            const flags = this.engine.getUnitFlags();
            const defs = this.engine.getDefinitions(flags);
            this.renderRollingSection(defs, flags);
            this.renderCorrelationSection(defs, flags);
            this.renderBreakdownSection(defs, flags);
        }

        bindEvents() {
            this.el.presetBar.addEventListener('click', (e) => {
                const chip = e.target.closest('.preset-chip');
                if (!chip) return;
                this.applyPreset(chip.dataset.preset, true);
            });

            const onScopeChange = () => {
                this.updateCustomDateVisibility();
                this.saveState();
                this.fetchDataset();
            };

            this.el.periodSelect.addEventListener('change', onScopeChange);
            this.el.fromDate.addEventListener('change', onScopeChange);
            this.el.toDate.addEventListener('change', onScopeChange);
            this.el.countrySelect.addEventListener('change', onScopeChange);
            this.el.minDistInput.addEventListener('change', onScopeChange);
            this.el.timeOfDay.addEventListener('change', onScopeChange);

            this.el.resetBtn.addEventListener('click', () => {
                localStorage.removeItem(STORAGE_KEY);
                this.el.periodSelect.value = '90';
                this.el.fromDate.value = '';
                this.el.toDate.value = '';
                this.el.countrySelect.value = 'all';
                this.el.minDistInput.value = '0';
                this.el.timeOfDay.value = 'all';
                this.el.corrColor.value = 'highway_ratio_pct';
                this.el.corrSource.value = 'trips';
                this.el.corrOutliers.checked = false;
                this.el.corrTrend.checked = true;
                this.el.corrBinned.checked = true;
                this.applyPreset('fuel_windows', false);
                this.saveState();
                this.fetchDataset();
            });

            this.el.rollingBasis.addEventListener('change', () => {
                this.refreshMetricDropdowns();
                this.clearActivePresetHighlight();
                this.saveState();
                this.renderAllCharts();
            });

            this.el.rollingUnit.addEventListener('change', () => {
                const unit = this.el.rollingUnit.value;
                if (unit === 'days') {
                    this.el.w1Size.value = '7';
                    this.el.w2Size.value = '30';
                    this.el.w3Size.value = '90';
                } else if (unit === 'trips') {
                    this.el.w1Size.value = '10';
                    this.el.w2Size.value = '30';
                    this.el.w3Size.value = '80';
                } else {
                    this.el.w1Size.value = '100';
                    this.el.w2Size.value = '500';
                    this.el.w3Size.value = '1000';
                }
                this.updateWindowUnitUI();
                this.clearActivePresetHighlight();
                this.saveState();
                this.renderAllCharts();
            });

            const instantControls = [
                this.el.rollingWeight,
                this.el.rollingLeft,
                this.el.rollingRight,
                this.el.showRaw,
                this.el.w1Enabled,
                this.el.w1Size,
                this.el.w2Enabled,
                this.el.w2Size,
                this.el.w3Enabled,
                this.el.w3Size,
                this.el.showMean,
                this.el.smoothRight,
                this.el.corrX,
                this.el.corrY,
                this.el.corrColor,
                this.el.corrSource,
                this.el.corrTrend,
                this.el.corrBinned,
                this.el.corrOutliers,
                this.el.rankingMethod,
                this.el.breakdownGroup,
                this.el.breakdownMetric,
            ];

            instantControls.forEach((ctrl) => {
                if (!ctrl) return;
                ctrl.addEventListener('change', () => {
                    this.updateCustomDateVisibility();
                    this.clearActivePresetHighlight();
                    this.saveState();
                    this.renderAllCharts();
                });
            });

            this.el.corrSwapBtn.addEventListener('click', () => {
                const tmp = this.el.corrX.value;
                this.el.corrX.value = this.el.corrY.value;
                this.el.corrY.value = tmp;
                this.clearActivePresetHighlight();
                this.saveState();
                this.renderAllCharts();
            });
        }

        async init() {
            await window.apiClient.loadAppConfig();
            this.refreshMetricDropdowns();
            this.updateWindowUnitUI();
            const restored = this.restoreState();
            this.bindEvents();

            try {
                this.vehicles = await window.apiClient.getJson('/api/vehicles');
                if (!this.vehicles || this.vehicles.length === 0) {
                    const noVehMsg = window.i18n ? window.i18n.t('dashboard.no_vehicles') : 'No vehicles found';
                    this.rollingChart.drawEmptyMessage(noVehMsg);
                    this.scatterChart.drawEmptyMessage(noVehMsg);
                    this.breakdownChart.drawEmptyMessage(noVehMsg);
                    return;
                }

                window.vehicleSelector.populateSelect(this.el.vehicleSelect, this.vehicles, {
                    containerEl: this.el.vehicleGroup,
                    allCarsFirst: true,
                    onChange: async (chosenVin) => {
                        await this.loadCountries(chosenVin, 'all');
                        await this.fetchDataset();
                    },
                });

                const initialVin = this.el.vehicleSelect.value;
                await this.loadCountries(initialVin, restored?.country || 'all');
                await this.fetchDataset();
            } catch (err) {
                console.error('Failed to initialize Driving Analytics page:', err);
                if (window.showErrorToast) {
                    window.showErrorToast(`Failed to initialize analytics page: ${err.message}`);
                }
            }
        }
    }

    const page = new AnalyticsPage();
    page.init();
});
