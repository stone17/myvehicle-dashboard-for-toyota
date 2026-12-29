(function () {
    // Keep in sync with the swatches in analytics.css.
    const BATTERY_COLORS = { level: '#2563eb', charging: '#d97706', range: '#0d9488' };
    // Line styles tell several cars apart; the colors keep their meaning.
    const VEHICLE_DASHES = [[], [6, 3], [2, 3], [10, 3, 2, 3]];
    const DENSE_READINGS = 150;
    const DAY_MS = 86400000;
    const MAX_DATE_TICKS = 8;
    const DATE_FORMAT = { day: 'numeric', month: 'short' };
    const TIME_FORMAT = { hour: '2-digit', minute: '2-digit' };
    const DATE_TIME_FORMAT = { ...DATE_FORMAT, year: 'numeric', ...TIME_FORMAT };
    const SHORT_DATE_TIME_FORMAT = { day: 'numeric', month: 'numeric', ...TIME_FORMAT };

    const t = (key, fallback, placeholders) => window.translateText(`analytics.${key}`, fallback, placeholders);
    const isKnown = (value) => value !== null && value !== undefined;
    const formatDate = (value, options) => window.safeLocaleString(value, window.i18n?.locale || undefined, {
        ...options, timeZone: window.appConfig?.timezone || 'UTC',
    });
    const percent = (value) => `${window.MileageFormat.number(value, 0)} %`;

    /** Battery level over time (one line per car) with an optional electric range axis. */
    class BatteryChart extends window.AnalyticsChartClasses.BaseAnalyticsChart {
        static groupByVin(readings) {
            const byVin = new Map();
            readings.forEach((reading) => {
                if (!byVin.has(reading.vin)) byVin.set(reading.vin, []);
                byVin.get(reading.vin).push(reading);
            });
            return byVin;
        }

        /** A line segment is a charge if the level rose, or the car was charging at both of its ends. */
        static isChargingSegment(from, to) {
            return to.battery_level > from.battery_level || (from.is_charging && to.is_charging);
        }

        /** Evenly spaced whole days, which a linear axis would not pick on its own. */
        static dateTicks(first, last) {
            const step = Math.max(1, Math.ceil((last - first) / DAY_MS / (MAX_DATE_TICKS - 1))) * DAY_MS;
            const ticks = [];
            for (let value = first; value <= last; value += step) ticks.push({ value });
            return ticks;
        }

        lineDataset(readings, key, style) {
            return {
                data: readings.map((r) => ({ x: new Date(r.timestamp).getTime(), y: style.convert(r[key]) })),
                borderWidth: 2,
                tension: 0,
                spanGaps: true,
                pointHoverRadius: 5,
                ...style,
            };
        }

        render(config) {
            const palette = this.prepare(config);
            const { readings, showRange, aliases, flags, emptyText } = config;
            if (readings.length === 0) {
                this.drawEmptyMessage(emptyText);
                return;
            }

            const radius = readings.length > DENSE_READINGS ? 0 : 3;
            const byVin = BatteryChart.groupByVin(readings);
            const levelLabel = t('battery_level', 'Battery level');
            const rangeLabel = t('battery_show_range', 'Electric range');
            const rangeUnit = window.MileageFormat.unit(flags);
            const datasets = [];
            [...byVin.entries()].forEach(([vin, rows], index) => {
                const suffix = byVin.size > 1 ? ` · ${aliases.get(vin) || vin}` : '';
                const borderDash = VEHICLE_DASHES[index % VEHICLE_DASHES.length];
                const pointColors = rows.map((r) => (r.is_charging ? BATTERY_COLORS.charging : BATTERY_COLORS.level));
                datasets.push(this.lineDataset(rows, 'battery_level', {
                    label: `${levelLabel}${suffix}`,
                    convert: (value) => value,
                    yAxisID: 'y',
                    borderColor: BATTERY_COLORS.level,
                    borderDash,
                    backgroundColor: pointColors,
                    pointBorderColor: pointColors,
                    pointRadius: radius,
                    segment: {
                        borderColor: (ctx) => (BatteryChart.isChargingSegment(rows[ctx.p0DataIndex], rows[ctx.p1DataIndex])
                            ? BATTERY_COLORS.charging
                            : undefined),
                    },
                    order: 1,
                }));
                if (showRange && rows.some((r) => isKnown(r.battery_range))) {
                    datasets.push(this.lineDataset(rows, 'battery_range', {
                        label: `${rangeLabel}${suffix}`,
                        convert: (value) => (isKnown(value) ? window.MileageFormat.toDisplay(value, flags) : null),
                        yAxisID: 'y1',
                        borderColor: BATTERY_COLORS.range,
                        backgroundColor: BATTERY_COLORS.range,
                        borderDash,
                        borderWidth: 1.5,
                        pointRadius: 0,
                        order: 2,
                    }));
                }
            });

            const times = readings.map((r) => new Date(r.timestamp).getTime());
            const first = times[0];
            const last = times[times.length - 1];
            const tickFormat = last - first > 365 * DAY_MS ? { month: 'short', year: 'numeric' } : DATE_FORMAT;
            const scales = {
                x: {
                    type: 'linear',
                    min: first,
                    max: last > first ? last : first + 1,
                    grid: { color: palette.gridColor },
                    afterBuildTicks: (axis) => { axis.ticks = BatteryChart.dateTicks(first, last); },
                    ticks: { maxRotation: 0, callback: (value) => formatDate(value, tickFormat) },
                },
                y: {
                    min: 0,
                    max: 100,
                    title: { display: true, text: `${levelLabel} (%)`, color: palette.textMain },
                    grid: { color: palette.gridColor },
                },
            };
            if (datasets.some((ds) => ds.yAxisID === 'y1')) {
                scales.y1 = {
                    position: 'right',
                    beginAtZero: true,
                    title: { display: true, text: `${rangeLabel} (${rangeUnit})`, color: palette.textMain },
                    grid: { drawOnChartArea: false },
                };
            }

            this.chart = new Chart(this.canvas, {
                type: 'line',
                data: { datasets },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    animation: { duration: 200 },
                    interaction: { mode: 'nearest', axis: 'x', intersect: false },
                    scales,
                    plugins: {
                        // The toggles above the chart act as the legend, except for telling cars apart.
                        legend: {
                            display: byVin.size > 1,
                            labels: {
                                usePointStyle: true,
                                pointStyle: 'line',
                                pointStyleWidth: 28,
                                generateLabels: (chart) => Chart.defaults.plugins.legend.labels.generateLabels(chart)
                                    .map((item) => ({ ...item, lineDash: chart.data.datasets[item.datasetIndex].borderDash })),
                            },
                        },
                        tooltip: {
                            callbacks: {
                                title: (items) => (items.length ? formatDate(items[0].parsed.x, DATE_TIME_FORMAT) : ''),
                                label: (ctx) => {
                                    if (!isKnown(ctx.parsed.y)) return null;
                                    const unit = ctx.dataset.yAxisID === 'y1' ? rangeUnit : '%';
                                    return `${ctx.dataset.label}: ${window.MileageFormat.number(ctx.parsed.y, 0)} ${unit}`;
                                },
                            },
                        },
                    },
                },
            });
        }
    }

    /** "Battery & Charging" section: history chart, charging summary and sessions, and the battery capacity. */
    class BatteryPanel {
        constructor(root, { onSaved }) {
            const q = (id) => root.querySelector(`#battery-${id}`);
            this.root = root;
            this.onSaved = onSaved;
            this.data = null;
            this.fullRangeKm = null;
            this.aliases = new Map();
            this.el = {
                showRange: q('show-range'),
                editBtn: q('edit-btn'),
                body: q('body'),
                facts: q('facts'),
                capacityHint: q('capacity-hint'),
                sessionsEmpty: q('sessions-empty'),
                sessions: q('sessions'),
                form: q('config-form'),
                capacity: q('capacity'),
                cancelBtn: q('cancel-btn'),
                status: q('config-status'),
            };
            this.chart = new BatteryChart(q('chart'));
            this.sessionTable = new window.SortableTable(this.el.sessions, { sortKey: 'start' });
        }

        bind(onStateChange) {
            this.el.showRange.addEventListener('change', () => {
                onStateChange();
                this.renderChart();
            });
            this.el.editBtn.addEventListener('click', () => this.toggleForm());
            this.el.cancelBtn.addEventListener('click', () => this.toggleForm(false));
            this.el.form.addEventListener('submit', (event) => {
                event.preventDefault();
                this.save();
            });
        }

        // --- Rendering -----------------------------------------------------------

        /** Shows the battery payload; the section stays hidden for cars that report no battery level. */
        render(data, fullRangeKm = null) {
            if (data?.vin !== this.data?.vin) this.toggleForm(false);
            this.data = data;
            this.fullRangeKm = fullRangeKm;
            this.root.classList.toggle('hidden', !data?.has_battery_data);
            if (!data?.has_battery_data) {
                this.chart.destroy();
                return;
            }
            const canEdit = data.vin !== 'all' && !window.isViewOnly();
            this.el.editBtn.classList.toggle('hidden', !canEdit);
            this.renderChart();
            this.renderFacts(data.charging_summary);
            this.renderCapacityHint(data, canEdit);
            this.renderSessions(data.sessions);
        }

        renderChart() {
            if (!this.data?.has_battery_data) return;
            this.chart.render({
                readings: this.data.readings,
                showRange: this.el.showRange.checked,
                aliases: this.aliases,
                flags: window.MileageFormat.flags(),
                emptyText: t('battery_no_readings', 'No battery level recorded in this period.'),
            });
        }

        /** "+12.3 kWh (+68 %)", or only the percentage while the capacity is unknown. */
        static addedText(kwh, soc) {
            if (!isKnown(soc)) return '–';
            const socText = `+${percent(soc)}`;
            return isKnown(kwh) ? `+${window.MileageFormat.number(kwh, 1)} kWh (${socText})` : socText;
        }

        renderFacts(summary) {
            const hasSessions = summary.session_count > 0;
            const facts = [
                [t('battery_sessions', 'Charging sessions'), String(summary.session_count)],
                [t('battery_added', 'Charge added'), hasSessions
                    ? BatteryPanel.addedText(summary.total_added_kwh, summary.total_added_soc_pct) : '–'],
                [t('battery_avg_levels', 'Avg plug-in → unplug'), hasSessions
                    ? `${percent(summary.avg_start_soc_pct)} → ${percent(summary.avg_end_soc_pct)}` : '–'],
                [t('battery_full_range', 'Range per full charge'), this.fullRangeKm
                    ? `~${window.MileageFormat.distance(this.fullRangeKm)}` : '–'],
            ];
            this.el.facts.replaceChildren(...facts.flatMap(([label, value]) => {
                const dt = document.createElement('dt');
                const dd = document.createElement('dd');
                dt.textContent = label;
                dd.textContent = value;
                return [dt, dd];
            }));
        }

        renderCapacityHint(data, canEdit) {
            const showHint = !data.any_capacity_configured && !window.isViewOnly();
            this.el.capacityHint.classList.toggle('hidden', !showHint);
            this.el.capacityHint.textContent = canEdit
                ? t('battery_capacity_hint', 'Set the battery capacity with ⚙ to also see energy in kWh.')
                : t('battery_capacity_hint_all', 'Select a single vehicle to set its battery capacity and see energy in kWh.');
        }

        static statusLabel(status) {
            switch (status) {
                case 'completed': return t('battery_status_completed', 'Completed');
                case 'charging': return t('battery_status_charging', 'Charging');
                default: return t('battery_status_unplugged', 'Unplugged');
            }
        }

        renderSessions(sessions) {
            this.el.sessions.classList.toggle('hidden', sessions.length === 0);
            this.el.sessionsEmpty.classList.toggle('hidden', sessions.length > 0);
            if (sessions.length === 0) return;
            const columns = [
                {
                    key: 'start',
                    label: t('battery_col_start', 'Start'),
                    numeric: true,
                    value: (s) => new Date(s.start_timestamp).getTime(),
                    text: (s) => formatDate(s.start_timestamp, SHORT_DATE_TIME_FORMAT),
                    title: (s) => formatDate(s.start_timestamp, DATE_TIME_FORMAT),
                },
                {
                    key: 'level',
                    label: t('battery_col_level', 'Level'),
                    numeric: true,
                    value: (s) => s.start_soc_pct,
                    text: (s) => `${window.MileageFormat.number(s.start_soc_pct, 0)} → ${percent(s.end_soc_pct)}`,
                },
                {
                    key: 'added',
                    label: t('battery_col_added', 'Added'),
                    numeric: true,
                    value: (s) => s.added_kwh ?? s.added_soc_pct,
                    text: (s) => (isKnown(s.added_kwh)
                        ? `${window.MileageFormat.number(s.added_kwh, 1)} kWh` : percent(s.added_soc_pct)),
                    title: (s) => (isKnown(s.added_range_km) ? `+${window.MileageFormat.distance(s.added_range_km)}` : ''),
                },
                {
                    key: 'duration',
                    label: t('battery_col_duration', 'Duration'),
                    numeric: true,
                    value: (s) => s.duration_minutes,
                    // The panel is narrow: only a running charge spells out its status.
                    text: (s) => (s.status === 'charging'
                        ? `${BatteryPanel.statusLabel(s.status)}…`
                        : (isKnown(s.duration_minutes) ? window.unitFormatter.formatMinutes(s.duration_minutes) : '–')),
                    title: (s) => (isKnown(s.duration_minutes)
                        ? `${window.unitFormatter.formatMinutes(s.duration_minutes)} · ${BatteryPanel.statusLabel(s.status)}`
                        : BatteryPanel.statusLabel(s.status)),
                },
            ];
            if (this.data.vin === 'all') {
                const alias = (s) => this.aliases.get(s.vin) || s.vin;
                columns.splice(1, 0, { key: 'vehicle', label: t('battery_col_vehicle', 'Vehicle'), value: alias, text: alias });
            }
            this.sessionTable.render(columns, sessions);
        }

        // --- Battery capacity ------------------------------------------------------

        toggleForm(forceOpen = null) {
            const open = forceOpen ?? this.el.form.classList.contains('hidden');
            this.el.form.classList.toggle('hidden', !open);
            this.el.body.classList.toggle('hidden', open);
            this.el.editBtn.setAttribute('aria-expanded', String(open));
            if (open) {
                this.el.capacity.value = this.data?.capacity_kwh ?? '';
                this.el.capacity.focus();
            }
        }

        readCapacity() {
            // A number input reports unreadable text as an empty value, which would clear the capacity.
            if (this.el.capacity.validity.badInput) return NaN;
            const raw = this.el.capacity.value.trim();
            return raw === '' ? null : Number(raw);
        }

        async save() {
            const vin = this.data?.vin;
            if (!vin || vin === 'all') return;
            const capacity = this.readCapacity();
            if (capacity !== null && !(capacity > 0 && capacity <= 300)) {
                window.showErrorToast?.(t('battery_invalid_capacity', 'Please enter a capacity between 0 and 300 kWh.'));
                return;
            }
            const submitBtn = this.el.form.querySelector('button[type="submit"]');
            submitBtn.disabled = true;
            try {
                await window.apiClient.postJson(`api/analytics/battery_config/${encodeURIComponent(vin)}`, { capacity_kwh: capacity });
                this.toggleForm(false);
                window.showStatusMessage(this.el.status, t('battery_saved', 'Battery capacity saved.'), 'success');
                await this.onSaved?.();
            } catch (err) {
                console.error('Failed to save the battery capacity:', err);
                window.showErrorToast?.(`${t('battery_save_failed', 'Could not save the battery capacity')}: ${err.message}`);
            } finally {
                submitBtn.disabled = false;
            }
        }
    }

    window.BatteryPanel = BatteryPanel;
})();
