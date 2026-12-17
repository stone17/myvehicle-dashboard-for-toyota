(function () {
    const t = (key, fallback) => {
        if (!window.i18n) return fallback;
        const text = window.i18n.t(key);
        return text === key ? fallback : text;
    };

    // C-struct-like line styles for the trend series.
    const TREND_SERIES_STYLES = {
        raw: { color: 'rgba(148, 163, 184, 0.75)', fill: 'rgba(148, 163, 184, 0.25)', width: 1.2, dash: [], order: 5 },
        short: { color: '#e11d48', width: 2.4, dash: [], order: 1 },
        long: { color: '#2563eb', width: 2.2, dash: [6, 3], order: 2 },
        mean: { color: '#d97706', width: 1.5, dash: [4, 4], order: 6 },
        compare: { color: '#8b5cf6', width: 2, dash: [3, 2], order: 3 },
    };

    class BaseAnalyticsChart {
        constructor(canvas) {
            this.canvas = canvas;
            this.chart = null;
            this.lastConfig = null;
            window.addEventListener('themeChanged', () => {
                setTimeout(() => {
                    if (this.lastConfig) this.render(this.lastConfig);
                }, 40);
            });
        }

        getThemePalette() {
            const style = getComputedStyle(document.documentElement);
            return {
                gridColor: style.getPropertyValue('--border-color').trim() || '#e0e0e0',
                textSubtle: style.getPropertyValue('--text-subtle').trim() || '#888888',
                textMain: style.getPropertyValue('--text-color').trim() || '#333333',
            };
        }

        prepare(config) {
            this.lastConfig = config;
            this.destroy();
            const palette = this.getThemePalette();
            if (typeof Chart !== 'undefined') {
                Chart.defaults.color = palette.textSubtle;
                Chart.defaults.borderColor = palette.gridColor;
            }
            return palette;
        }

        destroy() {
            if (this.chart) {
                this.chart.destroy();
                this.chart = null;
            }
        }

        drawEmptyMessage(message) {
            this.destroy();
            if (!this.canvas) return;
            const ctx = this.canvas.getContext('2d');
            const rect = this.canvas.parentElement?.getBoundingClientRect();
            if (rect && rect.width > 0 && rect.height > 0) {
                this.canvas.width = rect.width;
                this.canvas.height = rect.height;
            }
            ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
            ctx.font = '14px -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';
            ctx.fillStyle = this.getThemePalette().textSubtle;
            ctx.textAlign = 'center';
            ctx.fillText(message, this.canvas.width / 2, this.canvas.height / 2);
        }

        axisTitle(spec, color) {
            return { display: true, text: `${spec.label} (${spec.unit})`, color };
        }
    }

    class TrendChart extends BaseAnalyticsChart {
        lineDataset(label, data, styleKey, extra = {}) {
            const st = TREND_SERIES_STYLES[styleKey];
            return {
                label,
                data,
                yAxisID: 'y',
                borderColor: st.color,
                backgroundColor: st.fill || 'transparent',
                borderWidth: st.width,
                borderDash: st.dash,
                pointRadius: 0,
                pointHoverRadius: 4,
                tension: 0.25,
                spanGaps: true,
                fill: false,
                order: st.order,
                ...extra,
            };
        }

        render(config) {
            const palette = this.prepare(config);
            const { records, basis, spec, series, compareSpec, compareSeries, compareLabel, emptyText } = config;

            if (!records || records.length === 0 || !spec) {
                this.drawEmptyMessage(emptyText);
                return;
            }

            const tz = window.appConfig?.timezone || 'UTC';
            const shortDate = { month: 'short', day: 'numeric' };
            const labels = records.map((r) => (basis === 'daily'
                ? window.safeLocaleDateString(`${r.date}T12:00:00Z`, undefined, { ...shortDate, timeZone: 'UTC' })
                : window.safeLocaleDateString(r.start_timestamp, undefined, { ...shortDate, timeZone: tz })));

            const isDense = records.length > 90;
            const datasets = series.map((s) => this.lineDataset(
                s.label,
                s.data,
                s.style,
                s.style === 'raw' ? { pointRadius: isDense ? 1.2 : 2.5, tension: 0.1, spanGaps: false } : {}
            ));

            const hasCompare = Boolean(compareSpec && compareSeries && compareSeries.some((v) => v !== null));
            const sameAxis = hasCompare && compareSpec.key === spec.key;
            if (hasCompare) {
                datasets.push(this.lineDataset(compareLabel, compareSeries, 'compare', {
                    yAxisID: sameAxis ? 'y' : 'y1',
                    pointRadius: isDense ? 0 : 1.8,
                }));
            }

            const scales = {
                x: { ticks: { maxTicksLimit: 10, maxRotation: 0, autoSkip: true }, grid: { color: palette.gridColor } },
                y: { position: 'left', title: this.axisTitle(spec, palette.textMain), grid: { color: palette.gridColor } },
            };
            if (hasCompare && !sameAxis) {
                scales.y1 = {
                    position: 'right',
                    title: this.axisTitle(compareSpec, TREND_SERIES_STYLES.compare.color),
                    grid: { drawOnChartArea: false },
                };
            }

            const tripsWord = t('analytics.trips_word', 'trips');
            this.chart = new Chart(this.canvas, {
                type: 'line',
                data: { labels, datasets },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    animation: { duration: 200 },
                    interaction: { mode: 'index', intersect: false },
                    scales,
                    plugins: {
                        legend: { position: 'top', labels: { boxWidth: 12 } },
                        tooltip: {
                            callbacks: {
                                title: (items) => {
                                    if (!items.length) return '';
                                    const rec = records[items[0].dataIndex];
                                    return basis === 'daily'
                                        ? `${rec.date} (${rec.trip_count || 0} ${tripsWord})`
                                        : window.safeLocaleString(rec.start_timestamp, undefined, { timeZone: tz });
                                },
                                label: (ctx) => {
                                    if (ctx.parsed.y === null || ctx.parsed.y === undefined) return null;
                                    const s = ctx.dataset.yAxisID === 'y1' ? compareSpec : spec;
                                    return `${ctx.dataset.label}: ${ctx.parsed.y.toFixed(s.decimals)} ${s.unit}`;
                                },
                            },
                        },
                    },
                },
            });
        }
    }

    class FactorScatterChart extends BaseAnalyticsChart {
        render(config) {
            const palette = this.prepare(config);
            const { analysis, xSpec, ySpec, showTrendline, showBinnedCurve, emptyText } = config;

            if (!analysis || analysis.points.length === 0 || !xSpec || !ySpec) {
                this.drawEmptyMessage(emptyText);
                return;
            }

            const pts = analysis.points;
            const engine = window.analyticsMetrics;
            const trendLabel = t('analytics.show_trendline', 'Trendline');
            const binnedLabel = t('analytics.show_binned', 'Binned Average');
            // Dense clouds (thousands of trips) get smaller, more transparent dots so overlap reads as density.
            const density = pts.length > 1000
                ? { pointRadius: 2.0, backgroundColor: 'rgba(37, 99, 235, 0.28)', borderWidth: 0 }
                : pts.length > 250
                    ? { pointRadius: 2.8, backgroundColor: 'rgba(37, 99, 235, 0.42)', borderWidth: 0.5 }
                    : { pointRadius: 4.2, backgroundColor: 'rgba(37, 99, 235, 0.58)', borderWidth: 0.8 };
            const datasets = [{
                type: 'scatter',
                label: t('analytics.trips_label', 'Trips'),
                data: pts,
                borderColor: 'rgba(15, 23, 42, 0.18)',
                ...density,
                pointHoverRadius: 6.5,
                order: 3,
            }];

            const trendSegment = showTrendline
                ? engine.clipTrendlineSegment(analysis.regression, pts, xSpec, ySpec)
                : [];
            if (trendSegment.length === 2) {
                datasets.push({
                    type: 'line',
                    label: trendLabel,
                    data: trendSegment,
                    borderColor: '#e11d48',
                    borderWidth: 2.2,
                    borderDash: [6, 4],
                    pointRadius: 0,
                    fill: false,
                    order: 1,
                });
            }

            if (showBinnedCurve && analysis.binnedCurve.length >= 2) {
                datasets.push({
                    type: 'line',
                    label: binnedLabel,
                    data: analysis.binnedCurve,
                    borderColor: '#0ea5e9',
                    backgroundColor: '#0ea5e9',
                    borderWidth: 2.6,
                    pointRadius: 4,
                    tension: 0.3,
                    fill: false,
                    order: 2,
                });
            }

            const fmt = (v, s) => `${v.toFixed(s.decimals)} ${s.unit}`;
            // Never pad an axis into physically impossible values (< 0 or > 100 %).
            const clampToPhysical = (spec) => (scale) => {
                const phys = engine.getPhysicalBounds(spec);
                if (phys.min === 0 && scale.min < 0) scale.min = 0;
                if (phys.max === 100 && scale.max > 100) scale.max = 100;
            };
            this.chart = new Chart(this.canvas, {
                type: 'scatter',
                data: { datasets },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    animation: { duration: 200 },
                    scales: {
                        x: {
                            type: 'linear',
                            title: this.axisTitle(xSpec, palette.textMain),
                            grid: { color: palette.gridColor },
                            afterDataLimits: clampToPhysical(xSpec),
                        },
                        y: {
                            type: 'linear',
                            title: this.axisTitle(ySpec, palette.textMain),
                            grid: { color: palette.gridColor },
                            afterDataLimits: clampToPhysical(ySpec),
                        },
                    },
                    plugins: {
                        // The series toggles above the canvas already label each series.
                        legend: { display: false },
                        tooltip: {
                            callbacks: {
                                label: (ctx) => {
                                    const raw = ctx.raw || {};
                                    if (ctx.dataset.label === trendLabel) return `${trendLabel}: ${fmt(ctx.parsed.y, ySpec)}`;
                                    if (ctx.dataset.label === binnedLabel) {
                                        return `${binnedLabel} (n=${raw.count}): ${fmt(ctx.parsed.y, ySpec)}`;
                                    }
                                    const lines = [
                                        `${xSpec.label}: ${fmt(ctx.parsed.x, xSpec)}`,
                                        `${ySpec.label}: ${fmt(ctx.parsed.y, ySpec)}`,
                                    ];
                                    if (raw.label) lines.unshift(raw.label);
                                    return lines;
                                },
                            },
                        },
                    },
                },
            });
        }
    }

    /**
     * Single-axis bar chart supporting two clear, non-overlapping modes:
     * 1. 'histogram': X = metric value bins, Y = Number of Trips (true trip distribution)
     * 2. 'calendar':  X = Weekday / Hour / Month / Day-Night, Y = weighted metric average
     */
    class DistributionChart extends BaseAnalyticsChart {
        render(config) {
            const palette = this.prepare(config);
            const { mode = 'histogram', targetSpec, emptyText } = config;
            if (!targetSpec) {
                this.drawEmptyMessage(emptyText);
                return;
            }

            if (mode === 'histogram') {
                this.renderHistogram(config, palette);
            } else {
                this.renderCalendarPattern(config, palette);
            }
        }

        renderHistogram(config, palette) {
            const { bins, total, targetSpec, emptyText } = config;
            if (!bins || bins.length === 0 || !total) {
                this.drawEmptyMessage(emptyText);
                return;
            }

            const numTripsLabel = t('analytics.num_trips', 'Number of Trips');
            const tripsWord = t('analytics.trips_word', 'trips');

            this.chart = new Chart(this.canvas, {
                type: 'bar',
                data: {
                    labels: bins.map((b) => b.label),
                    datasets: [{
                        label: numTripsLabel,
                        data: bins.map((b) => b.count),
                        backgroundColor: `${targetSpec.color}BF`,
                        borderColor: targetSpec.color,
                        borderWidth: 1,
                        borderRadius: 4,
                    }],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    animation: { duration: 200 },
                    interaction: { mode: 'index', intersect: false },
                    scales: {
                        x: {
                            title: this.axisTitle(targetSpec, palette.textMain),
                            grid: { color: palette.gridColor },
                        },
                        y: {
                            position: 'left',
                            beginAtZero: true,
                            ticks: { precision: 0 },
                            title: { display: true, text: numTripsLabel, color: palette.textMain },
                            grid: { color: palette.gridColor },
                        },
                    },
                    plugins: {
                        legend: { display: false },
                        tooltip: {
                            callbacks: {
                                title: (items) => (items.length ? `${bins[items[0].dataIndex].label} ${targetSpec.unit}` : ''),
                                label: (ctx) => {
                                    const b = bins[ctx.dataIndex];
                                    return `${b.count} ${tripsWord} (${b.sharePct.toFixed(1)}%)`;
                                },
                            },
                        },
                    },
                },
            });
        }

        renderCalendarPattern(config, palette) {
            const { buckets, groupLabel, targetSpec, emptyText } = config;
            const hasData = (buckets || []).some((b) => b.count > 0 && b.mean !== null);
            if (!hasData) {
                this.drawEmptyMessage(emptyText);
                return;
            }

            const tripsLabel = t('analytics.trips_label', 'Trips');
            const medianLabel = t('analytics.median', 'Median');
            const fmt = (v) => `${v.toFixed(targetSpec.decimals)} ${targetSpec.unit}`;

            this.chart = new Chart(this.canvas, {
                type: 'bar',
                data: {
                    labels: buckets.map((b) => b.label),
                    datasets: [{
                        label: targetSpec.label,
                        data: buckets.map((b) => b.mean),
                        backgroundColor: `${targetSpec.color}BF`,
                        borderColor: targetSpec.color,
                        borderWidth: 1,
                        borderRadius: 4,
                    }],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    animation: { duration: 200 },
                    interaction: { mode: 'index', intersect: false },
                    scales: {
                        x: {
                            title: groupLabel ? { display: true, text: groupLabel, color: palette.textMain } : { display: false },
                            grid: { color: palette.gridColor },
                        },
                        y: {
                            position: 'left',
                            title: this.axisTitle(targetSpec, palette.textMain),
                            grid: { color: palette.gridColor },
                        },
                    },
                    plugins: {
                        legend: { display: false },
                        tooltip: {
                            callbacks: {
                                label: (ctx) => {
                                    const b = buckets[ctx.dataIndex];
                                    if (ctx.parsed.y === null || ctx.parsed.y === undefined) return `${tripsLabel}: 0`;
                                    const medText = b.median !== null ? ` (${medianLabel}: ${fmt(b.median)})` : '';
                                    return [
                                        `${targetSpec.label}: ${fmt(ctx.parsed.y)}${medText}`,
                                        `${tripsLabel}: ${b.count}`,
                                    ];
                                },
                            },
                        },
                    },
                },
            });
        }
    }

    window.AnalyticsChartClasses = {
        BaseAnalyticsChart,
        TrendChart,
        FactorScatterChart,
        DistributionChart,
        FactorBreakdownChart: DistributionChart,
    };
})();
