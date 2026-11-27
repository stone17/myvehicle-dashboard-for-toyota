(function () {
    class BaseAnalyticsChart {
        constructor(canvas) {
            this.canvas = canvas;
            this.chart = null;
            this.lastRenderArgs = null;
            window.addEventListener('themeChanged', () => {
                setTimeout(() => this.handleThemeChange(), 40);
            });
        }

        getThemePalette() {
            const style = getComputedStyle(document.documentElement);
            return {
                gridColor: style.getPropertyValue('--border-color').trim() || '#e0e0e0',
                textSubtle: style.getPropertyValue('--text-subtle').trim() || '#888888',
                textMain: style.getPropertyValue('--text-color').trim() || '#333333',
                accent: style.getPropertyValue('--accent-color').trim() || '#00529b',
            };
        }

        applyChartDefaults() {
            if (typeof Chart === 'undefined') return;
            const palette = this.getThemePalette();
            Chart.defaults.color = palette.textSubtle;
            Chart.defaults.borderColor = palette.gridColor;
        }

        handleThemeChange() {
            this.applyChartDefaults();
            if (this.lastRenderArgs) {
                this.render(...this.lastRenderArgs);
            }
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
            const palette = this.getThemePalette();
            ctx.font = '14px -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';
            ctx.fillStyle = palette.textSubtle;
            ctx.textAlign = 'center';
            ctx.fillText(message, this.canvas.width / 2, this.canvas.height / 2);
        }
    }

    class RollingTrendChart extends BaseAnalyticsChart {
        render(config) {
            this.lastRenderArgs = [config];
            this.applyChartDefaults();
            this.destroy();

            const {
                records,
                basis,
                leftSpec,
                rightSpec,
                rawLeft,
                windows,
                meanValue,
                rightSeries,
                rightSmoothedLabel,
                emptyText,
            } = config;

            if (!records || records.length === 0 || !leftSpec) {
                this.drawEmptyMessage(emptyText || 'No data available.');
                return;
            }

            const palette = this.getThemePalette();
            const tz = window.appConfig?.timezone || 'UTC';
            const labels = records.map((r, idx) => {
                if (basis === 'daily') {
                    return window.safeLocaleDateString(r.date, undefined, { month: 'short', day: 'numeric', timeZone: 'UTC' });
                }
                return `#${idx + 1} (${window.safeLocaleDateString(r.start_timestamp, undefined, { month: 'short', day: 'numeric', timeZone: tz })})`;
            });

            const datasets = [];

            if (rawLeft) {
                const isDense = records.length > 90;
                datasets.push({
                    label: `${leftSpec.label} (Raw)`,
                    data: rawLeft,
                    yAxisID: 'y',
                    borderColor: 'rgba(148, 163, 184, 0.55)',
                    backgroundColor: 'rgba(148, 163, 184, 0.25)',
                    borderWidth: 1.2,
                    pointRadius: isDense ? 1.2 : 2.5,
                    pointHoverRadius: 4,
                    tension: 0.1,
                    spanGaps: false,
                    order: 5,
                });
            }

            const windowStyles = [
                { color: '#e11d48', width: 2.5, dash: [] },
                { color: '#2563eb', width: 2.3, dash: [] },
                { color: '#16a34a', width: 2.2, dash: [6, 3] },
            ];

            (windows || []).forEach((win, idx) => {
                const st = windowStyles[idx % windowStyles.length];
                datasets.push({
                    label: `${leftSpec.label} (${win.label})`,
                    data: win.series,
                    yAxisID: 'y',
                    borderColor: st.color,
                    backgroundColor: 'transparent',
                    borderWidth: st.width,
                    borderDash: st.dash,
                    pointRadius: 0,
                    pointHoverRadius: 4,
                    tension: 0.25,
                    spanGaps: true,
                    order: idx + 1,
                });
            });

            if (meanValue !== null && meanValue !== undefined) {
                datasets.push({
                    label: `Period Mean (${meanValue.toFixed(leftSpec.decimals)} ${leftSpec.unit})`,
                    data: new Array(records.length).fill(meanValue),
                    yAxisID: 'y',
                    borderColor: '#d97706',
                    borderWidth: 1.5,
                    borderDash: [4, 4],
                    pointRadius: 0,
                    pointHoverRadius: 0,
                    fill: false,
                    order: 6,
                });
            }

            const hasRight = Boolean(rightSpec && rightSeries && rightSeries.some((v) => v !== null));
            const sameMetric = hasRight && rightSpec.key === leftSpec.key;
            const rightAxisId = sameMetric ? 'y' : 'y1';

            if (hasRight) {
                datasets.push({
                    label: rightSmoothedLabel || rightSpec.label,
                    data: rightSeries,
                    yAxisID: rightAxisId,
                    borderColor: '#8b5cf6',
                    backgroundColor: 'rgba(139, 92, 246, 0.10)',
                    borderWidth: 2,
                    borderDash: [3, 2],
                    pointRadius: records.length > 90 ? 0 : 1.8,
                    pointHoverRadius: 4,
                    tension: 0.25,
                    spanGaps: true,
                    fill: false,
                    order: 3,
                });
            }

            const scales = {
                x: {
                    ticks: { maxTicksLimit: 12, maxRotation: 0, autoSkip: true },
                    grid: { color: palette.gridColor },
                },
                y: {
                    type: 'linear',
                    display: true,
                    position: 'left',
                    title: { display: true, text: `${leftSpec.label} (${leftSpec.unit})`, color: palette.textMain },
                    grid: { color: palette.gridColor },
                },
            };

            if (hasRight && !sameMetric) {
                scales.y1 = {
                    type: 'linear',
                    display: true,
                    position: 'right',
                    title: { display: true, text: `${rightSpec.label} (${rightSpec.unit})`, color: '#8b5cf6' },
                    grid: { drawOnChartArea: false },
                };
            }

            this.chart = new Chart(this.canvas, {
                type: 'line',
                data: { labels, datasets },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    animation: { duration: 220 },
                    interaction: { mode: 'index', intersect: false },
                    scales,
                    plugins: {
                        legend: { position: 'top', labels: { boxWidth: 14, usePointStyle: false } },
                        tooltip: {
                            callbacks: {
                                title: (items) => {
                                    if (!items.length) return '';
                                    const rec = records[items[0].dataIndex];
                                    if (basis === 'daily') {
                                        return `${rec.date} (${rec.trip_count || 0} trips)`;
                                    }
                                    return window.safeLocaleString(rec.start_timestamp, undefined, { timeZone: tz });
                                },
                                label: (ctx) => {
                                    if (ctx.parsed.y === null || ctx.parsed.y === undefined) return null;
                                    const spec = ctx.dataset.yAxisID === 'y1' && rightSpec ? rightSpec : leftSpec;
                                    return `${ctx.dataset.label}: ${ctx.parsed.y.toFixed(spec.decimals)} ${spec.unit}`;
                                },
                            },
                        },
                    },
                },
            });
        }
    }

    class CorrelationScatterChart extends BaseAnalyticsChart {
        interpolateColor(t) {
            const clamped = Math.max(0, Math.min(1, t));
            const stops = [
                [37, 99, 235],
                [16, 185, 129],
                [245, 158, 11],
                [225, 29, 72],
            ];
            const scaled = clamped * (stops.length - 1);
            const idx = Math.min(stops.length - 2, Math.floor(scaled));
            const frac = scaled - idx;
            const c1 = stops[idx];
            const c2 = stops[idx + 1];
            const r = Math.round(c1[0] + (c2[0] - c1[0]) * frac);
            const g = Math.round(c1[1] + (c2[1] - c1[1]) * frac);
            const b = Math.round(c1[2] + (c2[2] - c1[2]) * frac);
            return `rgba(${r}, ${g}, ${b}, 0.78)`;
        }

        render(config) {
            this.lastRenderArgs = [config];
            this.applyChartDefaults();
            this.destroy();

            const {
                analysis,
                xSpec,
                ySpec,
                colorMode,
                colorSpec,
                showTrendline,
                showBinnedCurve,
                emptyText,
            } = config;

            if (!analysis || !analysis.points || analysis.points.length === 0 || !xSpec || !ySpec) {
                this.drawEmptyMessage(emptyText || 'Not enough paired data points for scatter plot.');
                return { minColor: null, maxColor: null };
            }

            const palette = this.getThemePalette();
            const pts = analysis.points;
            let pointColors = 'rgba(37, 99, 235, 0.62)';
            let minColor = null;
            let maxColor = null;

            if (colorMode === 'night_trip') {
                pointColors = pts.map((p) => (p.night ? 'rgba(99, 102, 241, 0.82)' : 'rgba(245, 158, 11, 0.78)'));
            } else if (colorMode && colorMode !== 'none') {
                const validC = pts.map((p) => p.c).filter((v) => v !== null && v !== undefined && !Number.isNaN(v));
                if (validC.length > 0) {
                    minColor = Math.min(...validC);
                    maxColor = Math.max(...validC);
                    const span = maxColor - minColor || 1;
                    pointColors = pts.map((p) => {
                        if (p.c === null || p.c === undefined || Number.isNaN(p.c)) {
                            return 'rgba(148, 163, 184, 0.45)';
                        }
                        return this.interpolateColor((p.c - minColor) / span);
                    });
                }
            }

            const datasets = [
                {
                    type: 'scatter',
                    label: `${ySpec.label} vs ${xSpec.label}`,
                    data: pts,
                    backgroundColor: pointColors,
                    borderColor: 'rgba(15, 23, 42, 0.18)',
                    borderWidth: 0.8,
                    pointRadius: pts.length > 250 ? 3.2 : 4.5,
                    pointHoverRadius: 6.5,
                    order: 3,
                },
            ];

            if (showTrendline && analysis.regression && pts.length >= 3) {
                const xs = pts.map((p) => p.x);
                const minX = Math.min(...xs);
                const maxX = Math.max(...xs);
                datasets.push({
                    type: 'line',
                    label: 'Linear Trend',
                    data: [
                        { x: minX, y: analysis.regression.predict(minX) },
                        { x: maxX, y: analysis.regression.predict(maxX) },
                    ],
                    borderColor: '#e11d48',
                    borderWidth: 2.2,
                    borderDash: [6, 4],
                    pointRadius: 0,
                    fill: false,
                    order: 1,
                });
            }

            if (showBinnedCurve && analysis.binnedCurve && analysis.binnedCurve.length >= 2) {
                datasets.push({
                    type: 'line',
                    label: 'Binned Average',
                    data: analysis.binnedCurve,
                    borderColor: '#0ea5e9',
                    backgroundColor: '#0ea5e9',
                    borderWidth: 2.6,
                    pointRadius: 4,
                    pointHoverRadius: 6,
                    tension: 0.32,
                    fill: false,
                    order: 2,
                });
            }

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
                            position: 'bottom',
                            title: { display: true, text: `${xSpec.label} (${xSpec.unit})`, color: palette.textMain },
                            grid: { color: palette.gridColor },
                        },
                        y: {
                            type: 'linear',
                            position: 'left',
                            title: { display: true, text: `${ySpec.label} (${ySpec.unit})`, color: palette.textMain },
                            grid: { color: palette.gridColor },
                        },
                    },
                    plugins: {
                        legend: { position: 'top', labels: { boxWidth: 12 } },
                        tooltip: {
                            callbacks: {
                                label: (ctx) => {
                                    const raw = ctx.raw || {};
                                    if (ctx.dataset.label === 'Linear Trend') {
                                        return `Trend: ${ctx.parsed.y.toFixed(ySpec.decimals)} ${ySpec.unit}`;
                                    }
                                    if (ctx.dataset.label === 'Binned Average') {
                                        return `Bin Avg (n=${raw.count}): ${ctx.parsed.y.toFixed(ySpec.decimals)} ${ySpec.unit} @ ${ctx.parsed.x.toFixed(xSpec.decimals)} ${xSpec.unit}`;
                                    }
                                    const lines = [
                                        `${xSpec.label}: ${ctx.parsed.x.toFixed(xSpec.decimals)} ${xSpec.unit}`,
                                        `${ySpec.label}: ${ctx.parsed.y.toFixed(ySpec.decimals)} ${ySpec.unit}`,
                                    ];
                                    if (colorMode === 'night_trip') {
                                        lines.push(raw.night ? 'Night Trip' : 'Daytime Trip');
                                    } else if (colorSpec && raw.c !== null && raw.c !== undefined) {
                                        lines.push(`${colorSpec.label}: ${raw.c.toFixed(colorSpec.decimals)} ${colorSpec.unit}`);
                                    }
                                    if (raw.label) {
                                        lines.unshift(raw.label);
                                    }
                                    return lines;
                                },
                            },
                        },
                    },
                },
            });

            return { minColor, maxColor };
        }
    }

    class FactorBreakdownChart extends BaseAnalyticsChart {
        render(config) {
            this.lastRenderArgs = [config];
            this.applyChartDefaults();
            this.destroy();

            const { buckets, targetSpec, emptyText } = config;
            const nonEmpty = (buckets || []).some((b) => b.count > 0 && b.mean !== null);
            if (!buckets || !nonEmpty || !targetSpec) {
                this.drawEmptyMessage(emptyText || 'No data available for breakdown.');
                return;
            }

            const palette = this.getThemePalette();
            const labels = buckets.map((b) => b.label);

            this.chart = new Chart(this.canvas, {
                type: 'bar',
                data: {
                    labels,
                    datasets: [
                        {
                            type: 'bar',
                            label: `${targetSpec.label} (Weighted Avg)`,
                            data: buckets.map((b) => b.mean),
                            yAxisID: 'y',
                            backgroundColor: `${targetSpec.color || '#2563eb'}BF`,
                            borderColor: targetSpec.color || '#2563eb',
                            borderWidth: 1,
                            borderRadius: 4,
                            order: 2,
                        },
                        {
                            type: 'line',
                            label: 'Trips in Group',
                            data: buckets.map((b) => b.count),
                            yAxisID: 'y1',
                            borderColor: '#64748b',
                            backgroundColor: 'rgba(100, 116, 139, 0.2)',
                            borderWidth: 2,
                            pointRadius: 3.5,
                            tension: 0.2,
                            order: 1,
                        },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    animation: { duration: 200 },
                    interaction: { mode: 'index', intersect: false },
                    scales: {
                        x: { grid: { color: palette.gridColor } },
                        y: {
                            type: 'linear',
                            position: 'left',
                            title: { display: true, text: `${targetSpec.label} (${targetSpec.unit})`, color: palette.textMain },
                            grid: { color: palette.gridColor },
                        },
                        y1: {
                            type: 'linear',
                            position: 'right',
                            beginAtZero: true,
                            title: { display: true, text: 'Trips', color: palette.textSubtle },
                            grid: { drawOnChartArea: false },
                        },
                    },
                    plugins: {
                        legend: { position: 'top', labels: { boxWidth: 12 } },
                        tooltip: {
                            callbacks: {
                                label: (ctx) => {
                                    const b = buckets[ctx.dataIndex];
                                    if (ctx.dataset.yAxisID === 'y1') {
                                        return `Trips: ${b.count}`;
                                    }
                                    if (ctx.parsed.y === null || ctx.parsed.y === undefined) return 'N/A';
                                    const medText = b.median !== null ? ` (Median: ${b.median.toFixed(targetSpec.decimals)} ${targetSpec.unit})` : '';
                                    return `${targetSpec.label}: ${ctx.parsed.y.toFixed(targetSpec.decimals)} ${targetSpec.unit}${medText}`;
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
        RollingTrendChart,
        CorrelationScatterChart,
        FactorBreakdownChart,
    };
})();
