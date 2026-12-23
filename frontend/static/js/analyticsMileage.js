(function () {
    const DAY_MS = 86400000;
    const DAYS_PER_YEAR = 365.25;

    // C-struct-like rate units: rolling lines are km/day x days, bars are calendar bucket totals.
    const RATE_UNITS = {
        day: { days: 1, bucket: 'day', key: 'analytics.mileage_unit_day', fallback: 'per day' },
        week: { days: 7, bucket: 'week', key: 'analytics.mileage_unit_week', fallback: 'per week' },
        month: { days: DAYS_PER_YEAR / 12, bucket: 'month', key: 'analytics.mileage_unit_month', fallback: 'per month' },
        year: { days: DAYS_PER_YEAR, bucket: 'year', key: 'analytics.mileage_unit_year', fallback: 'per year' },
    };

    // Rolling windows (days) and their line styles.
    const ROLLING_SERIES = [
        { days: 7, key: 'analytics.mileage_avg_7', fallback: '7-day avg', color: '#0d9488', dash: [] },
        { days: 30, key: 'analytics.mileage_avg_30', fallback: '30-day avg', color: '#e11d48', dash: [] },
        { days: 90, key: 'analytics.mileage_avg_90', fallback: '90-day avg', color: '#2563eb', dash: [6, 3] },
        { days: 365, key: 'analytics.mileage_avg_365', fallback: '365-day avg', color: '#d97706', dash: [3, 3] },
    ];
    // Alpha suffix for the stretch of a line whose window is not yet full.
    const INCOMPLETE_ALPHA = '66';
    const BAR_COLORS = { full: 'rgba(100, 116, 139, 0.45)', partial: 'rgba(148, 163, 184, 0.22)' };

    const t = (key, fallback, placeholders = {}) => {
        const text = window.i18n ? window.i18n.t(key, placeholders) : key;
        if (text !== key) return text;
        return Object.entries(placeholders).reduce((acc, [name, value]) => acc.replace(`{${name}}`, value), fallback);
    };

    const toUtcDate = (iso) => new Date(`${iso}T00:00:00Z`);
    const toIso = (date) => date.toISOString().slice(0, 10);

    /** Pure distance-over-time math on a calendar-filled [{date, distance_km}] series. */
    class MileageMath {
        static prefixSums(daily) {
            const prefix = [0];
            daily.forEach((d) => prefix.push(prefix[prefix.length - 1] + (d.distance_km || 0)));
            return prefix;
        }

        /**
         * Average km/day over the trailing `windowDays` days. Until a full window exists the value is
         * null, or with `allowIncomplete` the average over the days available so far.
         */
        static rollingPerDay(daily, windowDays, prefix = MileageMath.prefixSums(daily), { allowIncomplete = false } = {}) {
            return daily.map((_d, i) => {
                const span = Math.min(i + 1, windowDays);
                if (span < windowDays && !allowIncomplete) return null;
                return (prefix[i + 1] - prefix[i + 1 - span]) / span;
            });
        }

        /** Total of the last `days` days of the series, or null when the series is shorter. */
        static trailingTotal(daily, days, prefix = MileageMath.prefixSums(daily)) {
            const n = daily.length;
            return n < days ? null : prefix[n] - prefix[n - days];
        }

        static bucketStart(iso, bucket) {
            switch (bucket) {
                case 'week': {
                    const date = toUtcDate(iso);
                    const mondayOffset = (date.getUTCDay() + 6) % 7;
                    return toIso(new Date(date.getTime() - mondayOffset * DAY_MS));
                }
                case 'month': return `${iso.slice(0, 7)}-01`;
                case 'year': return `${iso.slice(0, 4)}-01-01`;
                default: return iso;
            }
        }

        static bucketLength(startIso, bucket) {
            const start = toUtcDate(startIso);
            switch (bucket) {
                case 'week': return 7;
                case 'month': return new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + 1, 0)).getUTCDate();
                case 'year': {
                    const year = start.getUTCFullYear();
                    return (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0 ? 366 : 365;
                }
                default: return 1;
            }
        }

        /** Calendar bucket totals over daily[from..to]; buckets cut by the range or still running are partial. */
        static bucketTotals(daily, from, to, bucket) {
            const buckets = [];
            for (let i = from; i <= to; i++) {
                const start = MileageMath.bucketStart(daily[i].date, bucket);
                let current = buckets[buckets.length - 1];
                if (!current || current.start !== start) {
                    current = { start, firstIdx: i, lastIdx: i, total: 0, days: 0 };
                    buckets.push(current);
                }
                current.lastIdx = i;
                current.total += daily[i].distance_km || 0;
                current.days += 1;
            }
            return buckets.map((b) => ({ ...b, partial: b.days < MileageMath.bucketLength(b.start, bucket) }));
        }

        /** Index range of daily inside [startDate, endDate] (either may be empty = open), or null. */
        static clipIndices(daily, startDate, endDate) {
            if (!Array.isArray(daily) || daily.length === 0) return null;
            let from = 0;
            let to = daily.length - 1;
            while (from <= to && startDate && daily[from].date < startDate) from++;
            while (to >= from && endDate && daily[to].date > endDate) to--;
            return from <= to ? { from, to } : null;
        }
    }

    /** Nearest element of every visible dataset (bars only when the pointer is over them). */
    const nearestPerDataset = (chart, event) => {
        const pos = Chart.helpers.getRelativePosition(event, chart);
        const items = [];
        chart.data.datasets.forEach((ds, datasetIndex) => {
            const meta = chart.getDatasetMeta(datasetIndex);
            if (!chart.isDatasetVisible(datasetIndex)) return;
            let best = -1;
            let bestDist = Infinity;
            meta.data.forEach((el, index) => {
                if (el.skip) return;
                const dist = Math.abs(el.x - pos.x);
                if (dist < bestDist) {
                    bestDist = dist;
                    best = index;
                }
            });
            if (best < 0) return;
            const element = meta.data[best];
            const reach = ds.type === 'bar' ? (element.width || 0) / 2 : 24;
            if (bestDist <= reach) items.push({ element, datasetIndex, index: best });
        });
        return items;
    };

    // Plain base when the chart classes are absent (e.g. unit tests of MileageMath only).
    const BaseChart = window.AnalyticsChartClasses?.BaseAnalyticsChart || class {};

    class MileageChart extends BaseChart {
        render(config) {
            const palette = this.prepare(config);
            const { daily, from, to, bars, lines, unitLabel, axisTitle, emptyText } = config;
            if (!daily || from === undefined || from === null) {
                this.drawEmptyMessage(emptyText);
                return;
            }

            const span = to - from;
            const tickFormat = span > 400 ? { month: 'short', year: 'numeric' } : { month: 'short', day: 'numeric' };
            const dateLabel = (idx, options) => {
                const rec = daily[Math.max(0, Math.min(daily.length - 1, Math.round(idx)))];
                return rec ? window.MileageFormat.date(rec.date, options) : '';
            };

            const datasets = [];
            if (bars) {
                datasets.push({
                    type: 'bar',
                    label: t('analytics.mileage_actual', 'Driven'),
                    data: bars.map((b) => ({ x: (b.firstIdx + b.lastIdx) / 2, y: b.value, bucket: b })),
                    backgroundColor: bars.map((b) => (b.partial ? BAR_COLORS.partial : BAR_COLORS.full)),
                    borderWidth: 0,
                    barPercentage: 0.92,
                    categoryPercentage: 1,
                    grouped: false,
                    order: 10,
                });
            }
            lines.forEach((line) => {
                const data = [];
                for (let i = from; i <= to; i++) data.push({ x: i, y: line.data[i] });
                datasets.push({
                    type: 'line',
                    label: line.label,
                    data,
                    windowDays: line.windowDays,
                    // Faded until the window is full (only drawn with "allow incomplete").
                    segment: {
                        borderColor: (ctx) => (from + ctx.p1DataIndex < line.windowDays - 1 ? `${line.color}${INCOMPLETE_ALPHA}` : undefined),
                    },
                    borderColor: line.color,
                    backgroundColor: line.color,
                    borderDash: line.dash,
                    borderWidth: 2.2,
                    pointRadius: 0,
                    pointHoverRadius: 4,
                    tension: 0.2,
                    spanGaps: false,
                    order: 1,
                });
            });

            const fmt = (v) => window.MileageFormat.number(v, 0);
            this.chart = new Chart(this.canvas, {
                type: 'bar',
                data: { datasets },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    animation: { duration: 200 },
                    interaction: { mode: 'mileageNearest', intersect: false },
                    scales: {
                        x: {
                            type: 'linear',
                            min: from - 0.5,
                            max: to + 0.5,
                            offset: false,
                            grid: { color: palette.gridColor },
                            ticks: { maxTicksLimit: 8, maxRotation: 0, callback: (v) => dateLabel(v, tickFormat) },
                        },
                        y: {
                            beginAtZero: true,
                            title: { display: true, text: axisTitle, color: palette.textMain },
                            grid: { color: palette.gridColor },
                        },
                    },
                    plugins: {
                        // The series toggles above the chart already act as the legend.
                        legend: { display: false },
                        tooltip: {
                            callbacks: {
                                title: (items) => (items.length ? dateLabel(items[0].parsed.x, { day: 'numeric', month: 'short', year: 'numeric' }) : ''),
                                label: (ctx) => {
                                    if (ctx.parsed.y === null || ctx.parsed.y === undefined) return null;
                                    const bucket = ctx.raw?.bucket;
                                    if (bucket) {
                                        const range = bucket.firstIdx === bucket.lastIdx
                                            ? dateLabel(bucket.firstIdx, { day: 'numeric', month: 'short' })
                                            : `${dateLabel(bucket.firstIdx, { day: 'numeric', month: 'short' })} – ${dateLabel(bucket.lastIdx, { day: 'numeric', month: 'short', year: 'numeric' })}`;
                                        const partial = bucket.partial
                                            ? ` (${t('analytics.mileage_partial', 'partial, {days} days', { days: bucket.days })})`
                                            : '';
                                        return `${ctx.dataset.label} ${range}: ${fmt(ctx.parsed.y)} ${unitLabel}${partial}`;
                                    }
                                    const windowDays = ctx.dataset.windowDays;
                                    const incomplete = windowDays && ctx.parsed.x < windowDays - 1
                                        ? ` (${t('analytics.mileage_incomplete_window', '{days} of {window} days', { days: ctx.parsed.x + 1, window: windowDays })})`
                                        : '';
                                    return `${ctx.dataset.label}: ${fmt(ctx.parsed.y)} ${unitLabel}${incomplete}`;
                                },
                            },
                        },
                    },
                },
            });
        }
    }

    /** "Distance over time" panel: rolling averages of driven distance plus calendar totals. */
    class MileagePanel {
        constructor({ canvas, unitSelect, showBars, rollingToggles, allowIncomplete, footer }) {
            this.chart = new MileageChart(canvas);
            this.el = { unitSelect, showBars, rollingToggles, allowIncomplete, footer };
            this.data = null;
            this.vin = null;
            this.requestId = 0;
        }

        /** Fetches the all-time series for a VIN; returns the API payload (also used by the service card). */
        async load(vin) {
            const requestId = ++this.requestId;
            const data = await window.apiClient.getJson(`/api/analytics/mileage?vin=${encodeURIComponent(vin)}`);
            if (requestId !== this.requestId) return null;
            this.vin = vin;
            this.data = data;
            return data;
        }

        render(range = {}) {
            const daily = this.data?.daily || [];
            const clip = MileageMath.clipIndices(daily, range.startDate, range.endDate);
            const emptyText = t('analytics.mileage_no_data', 'No trips recorded in this period.');
            if (!clip) {
                this.chart.render({ daily: null, emptyText });
                this.el.footer.textContent = '';
                return;
            }

            const flags = window.MileageFormat.flags();
            const rate = RATE_UNITS[this.el.unitSelect.value] || RATE_UNITS.month;
            const distUnit = window.MileageFormat.unit(flags);
            const toDisplay = (km) => (km === null ? null : window.MileageFormat.toDisplay(km, flags));
            const prefix = MileageMath.prefixSums(daily);
            const rollingOptions = { allowIncomplete: Boolean(this.el.allowIncomplete?.checked) };

            const lines = ROLLING_SERIES
                .filter((s) => this.el.rollingToggles[s.days]?.checked)
                .map((s) => ({
                    label: t(s.key, s.fallback),
                    color: s.color,
                    dash: s.dash,
                    windowDays: s.days,
                    data: MileageMath.rollingPerDay(daily, s.days, prefix, rollingOptions).map((v) => toDisplay(v === null ? null : v * rate.days)),
                }));
            const bars = this.el.showBars.checked
                ? MileageMath.bucketTotals(daily, clip.from, clip.to, rate.bucket).map((b) => ({ ...b, value: toDisplay(b.total) }))
                : null;

            this.chart.render({
                daily,
                from: clip.from,
                to: clip.to,
                bars,
                lines,
                unitLabel: distUnit,
                axisTitle: `${distUnit} ${t(rate.key, rate.fallback)}`,
                emptyText,
            });
            this.renderFooter(daily, prefix, clip);
        }

        renderFooter(daily, prefix, clip) {
            const parts = [];
            const inRange = prefix[clip.to + 1] - prefix[clip.from];
            parts.push(`${t('analytics.mileage_in_period', 'In period')}: ${window.MileageFormat.distance(inRange)}`);
            [30, 365].forEach((days) => {
                const total = MileageMath.trailingTotal(daily, days, prefix);
                if (total !== null) {
                    parts.push(`${t('analytics.mileage_last_days', 'Last {days} days', { days })}: ${window.MileageFormat.distance(total)}`);
                }
            });
            this.el.footer.textContent = parts.join('  ·  ');
        }
    }

    if (typeof Chart !== 'undefined' && Chart.Interaction?.modes) {
        Chart.Interaction.modes.mileageNearest = nearestPerDataset;
    }

    window.MileageMath = MileageMath;
    window.MileagePanel = MileagePanel;
})();
