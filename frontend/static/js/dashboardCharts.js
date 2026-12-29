(function () {
    // Consumption averages over several days: total used per total distance (daily_summary fields).
    const CONSUMPTION_TOTALS = {
        fuel_consumption_l_100km: { used: 'fuel_total_l', distance: 'distance_km', noDistance: 0 },
        battery_consumption_kwh_100km: { used: 'battery_kwh', distance: 'battery_kwh_distance_km', noDistance: null },
        battery_consumption_pct_100km: { used: 'battery_used_pct', distance: 'battery_matched_distance_km', noDistance: null },
    };

    class DashboardCharts {
        constructor() {
            this.vehicleCharts = {};
            this.chartRequestIds = {};
            this.bindThemeUpdates();
        }

        bindThemeUpdates() {
            this.updateChartColors();
            window.addEventListener('themeChanged', () => {
                setTimeout(() => this.updateChartColors(), 50);
            });
        }

        getThemeColors() {
            const style = getComputedStyle(document.documentElement);
            return {
                grid: style.getPropertyValue('--border-color').trim() || '#e0e0e0',
                text: style.getPropertyValue('--text-subtle').trim() || '#888',
            };
        }

        updateChartColors() {
            if (typeof Chart === 'undefined') return;
            const { grid, text } = this.getThemeColors();

            Chart.defaults.color = text;
            Chart.defaults.borderColor = grid;

            Object.values(this.vehicleCharts).forEach((chart) => {
                Object.values(chart.options.scales || {}).forEach((scale) => {
                    if (scale.grid && scale.grid.drawOnChartArea !== false) scale.grid.color = grid;
                    if (scale.ticks) scale.ticks.color = text;
                    if (scale.title) scale.title.color = text;
                });
                chart.update();
            });
        }

        toDisplayValues(values, config, isImperial) {
            return values.map((val) => {
                if (val === null || val === undefined) return null;
                let converted = isImperial && config.convert ? config.convert(val) : val;
                if (config.isDuration) converted /= 60;
                return converted;
            });
        }

        getMetricConfig(isImperial, isUk) {
            const uf = window.unitFormatter;
            const kmToMi = uf ? uf.KM_TO_MI : 0.621371;
            const t = (key, fallback) => (window.i18n ? window.i18n.t(key) : fallback);

            return {
                distance_km: {
                    label: t('dashboard.metrics.distance_km', 'Distance'),
                    unit: { metric: 'km', imperial: 'mi' },
                    color: '#00529b',
                    convert: (val) => val * kmToMi
                },
                fuel_consumption_l_100km: {
                    label: t('dashboard.metrics.fuel_consumption_l_100km', 'Consumption'),
                    unit: { metric: 'L/100km', imperial: isUk ? 'UK MPG' : 'US MPG' },
                    color: '#d9534f',
                    convert: (val) => (uf ? uf.l100kmToMpg(val, isUk) : (val > 0 ? (isUk ? 282.481 : 235.214) / val : 0))
                },
                ev_distance_km: {
                    label: t('dashboard.metrics.ev_distance_km', 'EV Distance'),
                    unit: { metric: 'km', imperial: 'mi' },
                    color: '#5cb85c',
                    convert: (val) => val * kmToMi
                },
                ev_duration_seconds: {
                    label: t('dashboard.metrics.ev_duration_seconds', 'EV Duration'),
                    unit: { metric: 'minutes', imperial: 'minutes' },
                    color: '#f0ad4e',
                    isDuration: true
                },
                score_global: {
                    label: t('dashboard.metrics.score_global', 'Driving Score'),
                    unit: { metric: 'Score', imperial: 'Score' },
                    color: '#5bc0de'
                },
                average_speed_kmh: {
                    label: t('dashboard.metrics.average_speed_kmh', 'Average Speed'),
                    unit: { metric: 'km/h', imperial: 'mph' },
                    color: '#337ab7',
                    convert: (val) => val * kmToMi
                },
                max_speed_kmh: {
                    label: t('dashboard.metrics.max_speed_kmh', 'Max Speed'),
                    unit: { metric: 'km/h', imperial: 'mph' },
                    color: '#BF55EC',
                    convert: (val) => val * kmToMi
                },
                duration_seconds: {
                    label: t('dashboard.metrics.duration_seconds', 'Trip Duration'),
                    unit: { metric: 'minutes', imperial: 'minutes' },
                    color: '#777',
                    isDuration: true
                },
                battery_consumption_kwh_100km: {
                    label: t('dashboard.metrics.battery_consumption_kwh_100km', 'Electric Consumption'),
                    unit: { metric: 'kWh/100km', imperial: 'mi/kWh' },
                    color: '#0d9488',
                    spanGaps: true,
                    convert: (val) => uf.kwh100kmToMiPerKwh(val) || null
                },
                battery_consumption_pct_100km: {
                    label: t('dashboard.metrics.battery_consumption_pct_100km', 'Battery Drain'),
                    unit: { metric: '%/100km', imperial: '%/100mi' },
                    color: '#059669',
                    spanGaps: true,
                    convert: (val) => val / kmToMi
                },
                battery_level: {
                    label: t('dashboard.metrics.battery_level', 'Battery Level'),
                    unit: { metric: '%', imperial: '%' },
                    color: '#2563eb',
                    spanGaps: true
                },
                battery_range: {
                    label: t('dashboard.metrics.battery_range', 'EV Range'),
                    unit: { metric: 'km', imperial: 'mi' },
                    color: '#7c3aed',
                    spanGaps: true,
                    convert: (val) => val * kmToMi
                },
                none: {
                    label: t('dashboard.metrics.none', 'None'),
                    unit: { metric: '', imperial: '' },
                    color: '#fff'
                }
            };
        }

        calculateSummary(values, metric, isImperial, metricConfig, aggregationType) {
            if (!metric || metric === 'none') return null;
            const config = metricConfig[metric];
            if (!config) return null;

            const processedValues = this.toDisplayValues(values, config, isImperial);
            const filteredValues = processedValues.filter((v) => v !== null && v > 0);
            if (filteredValues.length === 0) {
                const avgText = window.i18n ? window.i18n.t('dashboard.avg') : 'Avg';
                return `${avgText} ${config.label}: <strong>N/A</strong>`;
            }

            const sum = filteredValues.reduce((a, b) => a + b, 0);
            const avg = sum / filteredValues.length;

            const sortedValues = [...filteredValues].sort((a, b) => a - b);
            const mid = Math.floor(sortedValues.length / 2);
            const median = sortedValues.length % 2 !== 0
                ? sortedValues[mid]
                : (sortedValues[mid - 1] + sortedValues[mid]) / 2;

            const unit = config.unit[isImperial ? 'imperial' : 'metric'];
            const contextString = aggregationType === 'day' ? 'Daily' : 'Per Trip';

            return `${contextString} Avg. ${config.label}: <strong>${avg.toFixed(1)} ${unit}</strong> (Median: <strong>${median.toFixed(1)} ${unit}</strong>)`;
        }

        calculateWeightedRollingAverage(dailyData, windowSize = 7, metric = 'fuel_consumption_l_100km') {
            const totals = CONSUMPTION_TOTALS[metric];
            const rollingAverages = [];
            for (let i = 0; i < dailyData.length; i++) {
                if (i < windowSize - 1) {
                    rollingAverages.push(null);
                } else {
                    let totalUsed = 0;
                    let totalDistance = 0;
                    for (let j = 0; j < windowSize; j++) {
                        const dataPoint = dailyData[i - j];
                        totalUsed += dataPoint[totals.used] || 0;
                        totalDistance += dataPoint[totals.distance] || 0;
                    }
                    const average = totalDistance > 0 ? (totalUsed / totalDistance) * 100 : totals.noDistance;
                    rollingAverages.push(average);
                }
            }
            return rollingAverages;
        }

        calculateSimpleRollingAverage(data, windowSize = 7) {
            const rollingAverages = [];
            for (let i = 0; i < data.length; i++) {
                if (i < windowSize - 1) {
                    rollingAverages.push(null);
                } else {
                    let sum = 0;
                    let count = 0;
                    for (let j = 0; j < windowSize; j++) {
                        const value = data[i - j];
                        if (value !== null && value !== undefined) {
                            sum += value;
                            count++;
                        }
                    }
                    rollingAverages.push(count > 0 ? sum / count : null);
                }
            }
            return rollingAverages;
        }

        async renderHistoryChart(vin, canvas, metric1, metric2, period, isHistogram, isRollingAvgLeft, isRollingAvgRight) {
            const requestId = (this.chartRequestIds[vin] = (this.chartRequestIds[vin] || 0) + 1);
            if (this.vehicleCharts[vin]) {
                this.vehicleCharts[vin].destroy();
                delete this.vehicleCharts[vin];
            }

            try {
                const { isImperial, isUk } = window.unitFormatter.getUnitSystemInfo();
                const metricConfig = this.getMetricConfig(isImperial, isUk);

                try {
                    const countData = await window.apiClient.getJson(`api/vehicles/${vin}/trip_count?period=${period}`);
                    if (requestId !== this.chartRequestIds[vin]) return;
                    const tripCountEl = canvas.closest('.charts-panel').querySelector('.trip-count');
                    if (tripCountEl) tripCountEl.textContent = `(${countData.trip_count} trips)`;
                } catch (error) {
                    console.error('Failed to fetch trip count:', error);
                }

                const summaryContainer = canvas.closest('.charts-panel').querySelector('.chart-summary');

                if (isHistogram) {
                    const tripData = await window.apiClient.getJson(`api/vehicles/${vin}/trip_data?period=${period}&metric=${metric1}`);
                    if (requestId !== this.chartRequestIds[vin]) return;
                    summaryContainer.innerHTML = this.calculateSummary(tripData.values, metric1, isImperial, metricConfig, 'trip') || '';
                    this.renderHistogramPlot(canvas, tripData.values, metric1, isImperial, metricConfig, vin, summaryContainer);
                } else {
                    let adjustedPeriod = period;
                    const rollingAvgWindow = 7;
                    const isRollingAvg = isRollingAvgLeft || isRollingAvgRight;
                    const parsedPeriod = parseInt(period, 10);

                    if (isRollingAvg && !Number.isNaN(parsedPeriod)) {
                        adjustedPeriod = parsedPeriod + rollingAvgWindow;
                    }

                    const dailyData = await window.apiClient.getJson(`api/vehicles/${vin}/daily_summary?period=${adjustedPeriod}`);
                    if (requestId !== this.chartRequestIds[vin]) return;
                    this.renderLineChart(canvas, dailyData, metric1, metric2, isImperial, metricConfig, vin, isRollingAvgLeft, isRollingAvgRight, period);

                    const summary1 = this.calculateSummary(dailyData.map((d) => d[metric1]), metric1, isImperial, metricConfig, 'day');
                    const summary2 = this.calculateSummary(dailyData.map((d) => d[metric2]), metric2, isImperial, metricConfig, 'day');
                    summaryContainer.innerHTML = [summary1, summary2].filter(Boolean).join('<br>');
                }
            } catch (error) {
                if (requestId !== this.chartRequestIds[vin]) return;
                console.error(`[renderHistoryChart] CRITICAL ERROR for VIN ${vin}:`, error);
                const summaryContainer = canvas.closest('.charts-panel').querySelector('.chart-summary');
                if (summaryContainer) {
                    const errText = window.i18n ? window.i18n.t('dashboard.error_chart') : 'Error rendering chart. See console for details.';
                    summaryContainer.innerHTML = `<span class="error">${errText}</span>`;
                }
            }
        }

        renderLineChart(canvas, dailyData, metric1, metric2, isImperial, metricConfig, vin, isRollingAvgLeft, isRollingAvgRight, originalPeriod) {
            if (!dailyData || dailyData.length === 0) {
                const ctx = canvas.getContext('2d');
                ctx.clearRect(0, 0, canvas.width, canvas.height);
                ctx.font = '16px sans-serif';
                ctx.fillStyle = '#888';
                ctx.textAlign = 'center';
                const noData = window.i18n ? window.i18n.t('dashboard.no_data') : 'No historical data available for this period.';
                ctx.fillText(noData, canvas.width / 2, canvas.height / 2);
                return;
            }

            const isRollingAvg = isRollingAvgLeft || isRollingAvgRight;
            const parsedOriginalPeriod = parseInt(originalPeriod, 10);
            let chartData = [...dailyData];
            if (isRollingAvg && !Number.isNaN(parsedOriginalPeriod) && dailyData.length > parsedOriginalPeriod) {
                chartData = dailyData.slice(dailyData.length - parsedOriginalPeriod);
            }

            const tz = window.appConfig?.timezone || 'UTC';
            const labels = chartData.map((d) => window.safeLocaleDateString(d.date, undefined, { month: 'short', day: 'numeric', timeZone: tz }));
            const datasets = [];
            const yAxes = {};

            const syncAxes = metric1 === metric2 && metric1 !== 'none';
            const yAxisID2 = syncAxes ? 'y' : 'y1';

            const createDataset = (metric, yAxisID, isRollingAvgY) => {
                if (!metric || metric === 'none') return null;
                const config = metricConfig[metric];
                let data;

                if (isRollingAvgY) {
                    if (CONSUMPTION_TOTALS[metric]) {
                        data = this.calculateWeightedRollingAverage(dailyData, 7, metric);
                    } else {
                        data = this.calculateSimpleRollingAverage(dailyData.map((d) => d[metric]));
                    }
                    if (isRollingAvg && !Number.isNaN(parsedOriginalPeriod) && dailyData.length > parsedOriginalPeriod) {
                        data = data.slice(dailyData.length - parsedOriginalPeriod);
                    }
                } else {
                    data = chartData.map((d) => d[metric]);
                }

                data = this.toDisplayValues(data, config, isImperial);

                return {
                    label: isRollingAvgY ? `${config.label} (7-day Avg)` : config.label,
                    data,
                    borderColor: config.color,
                    backgroundColor: isRollingAvgY ? 'transparent' : `${config.color}33`,
                    yAxisID,
                    tension: 0.1,
                    fill: !isRollingAvgY,
                    borderDash: isRollingAvgY ? [5, 5] : [],
                    pointRadius: isRollingAvgY ? 0 : 2,
                    spanGaps: Boolean(config.spanGaps)
                };
            };

            const dataset1 = createDataset(metric1, 'y', isRollingAvgLeft);
            if (dataset1) datasets.push(dataset1);

            const dataset2 = createDataset(metric2, yAxisID2, isRollingAvgRight);
            if (dataset2) datasets.push(dataset2);

            const config1 = metricConfig[metric1];
            if (metric1 !== 'none') {
                yAxes.y = {
                    type: 'linear',
                    display: true,
                    position: 'left',
                    title: { display: true, text: `${config1.label} (${config1.unit[isImperial ? 'imperial' : 'metric']})` },
                    grid: { color: this.getThemeColors().grid }
                };
            }

            const config2 = metricConfig[metric2];
            if (metric2 !== 'none' && !syncAxes) {
                yAxes.y1 = {
                    type: 'linear',
                    display: true,
                    position: 'right',
                    title: { display: true, text: `${config2.label} (${config2.unit[isImperial ? 'imperial' : 'metric']})` },
                    grid: { drawOnChartArea: false }
                };
            }

            if (datasets.length === 0) {
                yAxes.y = { display: true, beginAtZero: true };
            }

            this.vehicleCharts[vin] = new Chart(canvas, {
                type: 'line',
                data: { labels, datasets },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    interaction: { mode: 'index', intersect: false },
                    scales: { x: { title: { display: true, text: 'Date' } }, ...yAxes },
                    plugins: {
                        tooltip: {
                            callbacks: {
                                title: (tooltipItems) => window.safeLocaleDateString(chartData[tooltipItems[0].dataIndex].date, undefined, { timeZone: tz }),
                                label: (context) => {
                                    const metric = context.dataset.yAxisID === 'y' ? metric1 : metric2;
                                    const config = metricConfig[metric];
                                    let label = context.dataset.label || '';
                                    if (label) label += ': ';
                                    if (context.parsed.y !== null) {
                                        const unit = config.unit[isImperial ? 'imperial' : 'metric'];
                                        label += `${context.parsed.y.toFixed(1)} ${unit}`;
                                    }
                                    return label;
                                }
                            }
                        }
                    }
                }
            });
        }

        renderHistogramPlot(canvas, tripValues, metric, isImperial, metricConfig, vin, summaryContainer) {
            if (metric === 'none') return;
            const config = metricConfig[metric];

            const values = this.toDisplayValues(tripValues, config, isImperial).filter((v) => v !== null);

            if (values.length < 4) {
                const ctx = canvas.getContext('2d');
                ctx.clearRect(0, 0, canvas.width, canvas.height);
                ctx.font = '16px sans-serif';
                ctx.fillStyle = '#888';
                ctx.textAlign = 'center';
                ctx.fillText('Not enough data for histogram.', canvas.width / 2, canvas.height / 2);
                return;
            }

            const sortedValues = [...values].sort((a, b) => a - b);
            const q1 = sortedValues[Math.floor(sortedValues.length / 4)];
            const q3 = sortedValues[Math.floor((sortedValues.length * 3) / 4)];
            const iqr = q3 - q1;
            const lowerBound = q1 - 1.5 * iqr;
            const upperBound = q3 + 1.5 * iqr;

            const filteredValues = values.filter((v) => v >= lowerBound && v <= upperBound);
            const outliersRemovedCount = values.length - filteredValues.length;

            if (summaryContainer && outliersRemovedCount > 0) {
                const outlierNote = document.createElement('div');
                outlierNote.className = 'outlier-note';
                outlierNote.textContent = `(${outliersRemovedCount} outlier trip(s) not shown in chart)`;
                summaryContainer.appendChild(outlierNote);
            }

            const minValue = Math.min(...filteredValues);
            const maxValue = Math.max(...filteredValues);
            const range = maxValue - minValue;

            if (range === 0) {
                const ctx = canvas.getContext('2d');
                ctx.clearRect(0, 0, canvas.width, canvas.height);
                ctx.font = '16px sans-serif';
                ctx.fillStyle = '#888';
                ctx.textAlign = 'center';
                ctx.fillText(`All trips have the same value: ${minValue.toFixed(1)}`, canvas.width / 2, canvas.height / 2);
                return;
            }

            const numBins = Math.ceil(1 + Math.log2(filteredValues.length));
            const binSize = range / numBins;
            const bins = new Array(numBins).fill(0);
            const labels = [];
            for (let i = 0; i < numBins; i++) {
                labels.push((minValue + i * binSize).toFixed(1));
            }
            for (const value of filteredValues) {
                let binIndex = Math.floor((value - minValue) / binSize);
                if (value === maxValue) binIndex = numBins - 1;
                if (binIndex >= 0 && binIndex < numBins) bins[binIndex]++;
            }

            const datasets = [{
                type: 'bar',
                label: window.i18n ? window.i18n.t('dashboard.trips') : 'Trips',
                data: bins,
                yAxisID: 'y',
                backgroundColor: `${config.color}B3`,
                barPercentage: 1.0,
                categoryPercentage: 1.0
            }];

            this.vehicleCharts[vin] = new Chart(canvas, {
                type: 'bar',
                data: { labels, datasets },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    interaction: { mode: 'index', intersect: false },
                    scales: {
                        x: { title: { display: true, text: `${config.label} (${config.unit[isImperial ? 'imperial' : 'metric']})` } },
                        y: {
                            type: 'linear',
                            position: 'left',
                            title: { display: true, text: 'Number of Trips' }
                        }
                    },
                    plugins: { legend: { display: false } }
                }
            });
        }
    }

    window.dashboardCharts = new DashboardCharts();
})();
