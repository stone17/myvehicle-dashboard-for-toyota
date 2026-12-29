document.addEventListener('DOMContentLoaded', () => {
    const vehicleContainer = document.getElementById('vehicle-container');
    const vehicleTemplate = document.getElementById('vehicle-template');

    if (!vehicleContainer || !vehicleTemplate) {
        console.error('Dashboard UI elements are missing.');
        return;
    }

    class DashboardPage {
        constructor() {
            this.activeLocationMap = null;
        }

        async init() {
            await window.apiClient.loadAppConfig();
            if (!window.appConfig.dashboard_sensors) {
                window.appConfig.dashboard_sensors = {};
            }
            await this.loadVehicleData();
        }

        destroyLocationMap() {
            if (this.activeLocationMap) {
                this.activeLocationMap.remove();
                this.activeLocationMap = null;
            }
        }

        renderVehicle(vehicleToRender, vehicles) {
            this.destroyLocationMap();
            vehicleContainer.innerHTML = '';

            if (!vehicleToRender) {
                vehicleContainer.innerHTML = '<p class="error">No vehicle data available.</p>';
                return;
            }

            const vehicleFragment = vehicleTemplate.content.cloneNode(true);
            const vehicleCard = vehicleFragment.querySelector('.vehicle-wrapper');

            window.dashboardStats.buildStatCards(vehicleCard);
            window.dashboardStats.populateStatValues(vehicleCard, vehicleToRender);

            const aliasEl = vehicleCard.querySelector('.alias');
            if (vehicleToRender.aliasLink) {
                const link = document.createElement('a');
                link.href = vehicleToRender.aliasLink;
                link.textContent = vehicleToRender.alias;
                aliasEl.replaceChildren(link);
            } else {
                aliasEl.textContent = vehicleToRender.alias;
            }
            vehicleCard.querySelector('.model-name').textContent = vehicleToRender.model_name || '';

            const vehicleSelect = vehicleCard.querySelector('.vehicle-select');
            window.vehicleSelector.populateSelect(vehicleSelect, vehicles, {
                allCarsFirst: false,
                onChange: (_chosenVin, selectedVehicle) => {
                    this.renderVehicle(selectedVehicle, vehicles);
                }
            });

            let serverLastUpdated = vehicleToRender.last_updated;
            const optimisticLastUpdated = localStorage.getItem(`optimistic_last_updated_${vehicleToRender.vin}`);
            if (optimisticLastUpdated) {
                if (!serverLastUpdated || serverLastUpdated === 'Never' || new Date(optimisticLastUpdated) > new Date(serverLastUpdated)) {
                    serverLastUpdated = optimisticLastUpdated;
                } else {
                    localStorage.removeItem(`optimistic_last_updated_${vehicleToRender.vin}`);
                }
            }

            const formattedDate = serverLastUpdated && serverLastUpdated !== 'Never'
                ? window.safeLocaleString(serverLastUpdated, undefined, { timeZone: window.appConfig?.timezone || 'UTC' })
                : (window.i18n ? window.i18n.t('dashboard.never') : 'Never');

            const lastUpdatedTimeEl = vehicleCard.querySelector('.last-updated-time');
            if (lastUpdatedTimeEl) {
                lastUpdatedTimeEl.textContent = formattedDate;
            }

            window.dashboardStats.updateStatusPanel(vehicleCard, vehicleToRender.status);
            window.vehicleControls.render(vehicleCard, vehicleToRender, { onReload: () => this.loadVehicleData() });
            window.dashboardStats.applyStatOrder(vehicleCard, vehicleToRender.vin);
            window.dashboardStats.setupStatEditing(vehicleCard, vehicleToRender.vin);

            const refreshBtn = vehicleCard.querySelector('.force-poll');
            if (refreshBtn && !window.isViewOnly()) {
                refreshBtn.addEventListener('click', (e) => this.handlePollRequest('api/force_poll', e.target, vehicleToRender.vin));
            }

            this.bindChartControls(vehicleCard, vehicleToRender.vin);

            if (window.i18n) {
                window.i18n.translateDOM(vehicleFragment);
            }
            vehicleContainer.appendChild(vehicleFragment);

            const dashboard = vehicleToRender.dashboard || {};
            const mapContainer = vehicleContainer.querySelector('.location-map-container');
            if (mapContainer) {
                if (window.hasCoordinates(dashboard.latitude, dashboard.longitude) && typeof L !== 'undefined') {
                    this.activeLocationMap = window.mapUtils.renderLocationMap(
                        mapContainer,
                        dashboard.latitude,
                        dashboard.longitude,
                        vehicleToRender.alias || vehicleToRender.vin
                    );
                } else {
                    const unavailableText = window.i18n
                        ? window.i18n.t('dashboard.location_unavailable')
                        : 'Location data not available.';
                    const msg = document.createElement('p');
                    msg.className = 'location-unavailable-msg';
                    msg.textContent = unavailableText;
                    mapContainer.replaceChildren(msg);
                }
            }
        }

        bindChartControls(vehicleCard, vin) {
            const leftMetricSelect = vehicleCard.querySelector('.chart-metric-select[data-axis="left"]');
            const rightMetricSelect = vehicleCard.querySelector('.chart-metric-select[data-axis="right"]');
            const periodSelect = vehicleCard.querySelector('.chart-period-select');
            const histogramToggleBtn = vehicleCard.querySelector('.histogram-toggle-btn');
            const rollingAvgBtnLeft = vehicleCard.querySelector('.rolling-avg-btn[data-axis="left"]');
            const rollingAvgBtnRight = vehicleCard.querySelector('.rolling-avg-btn[data-axis="right"]');
            const chartCanvas = vehicleCard.querySelector('.history-chart');
            const settingsKey = `chartSettings-${vin}`;

            const updateChart = () => {
                const metric1 = leftMetricSelect.value;
                const metric2 = rightMetricSelect.value;
                const period = periodSelect.value;
                const isHistogram = histogramToggleBtn.classList.contains('active');
                const isRollingAvgLeft = rollingAvgBtnLeft.classList.contains('active');
                const isRollingAvgRight = rollingAvgBtnRight.classList.contains('active');

                localStorage.setItem(settingsKey, JSON.stringify({
                    metric1, metric2, period, isHistogram, isRollingAvgLeft, isRollingAvgRight
                }));

                window.dashboardCharts.renderHistoryChart(
                    vin,
                    chartCanvas,
                    metric1,
                    metric2,
                    period,
                    isHistogram,
                    isRollingAvgLeft,
                    isRollingAvgRight
                );
            };

            const savedSettings = localStorage.getItem(settingsKey);
            if (savedSettings) {
                try {
                    const settings = JSON.parse(savedSettings);
                    leftMetricSelect.value = settings.metric1 || 'distance_km';
                    rightMetricSelect.value = settings.metric2 || 'none';
                    periodSelect.value = settings.period || '30';
                    if (settings.isHistogram) histogramToggleBtn.classList.add('active');
                    if (settings.isRollingAvgLeft) rollingAvgBtnLeft.classList.add('active');
                    if (settings.isRollingAvgRight) rollingAvgBtnRight.classList.add('active');
                } catch (error) {
                    console.error('Error parsing saved chart settings:', error);
                    localStorage.removeItem(settingsKey);
                }
            }

            const setUIState = () => {
                // Battery level and range come from the readings, so there is no value per trip to count.
                const isDailyOnly = leftMetricSelect.selectedOptions[0]?.dataset.dailyOnly !== undefined;
                histogramToggleBtn.disabled = isDailyOnly;
                if (isDailyOnly) histogramToggleBtn.classList.remove('active');

                const isHistogram = histogramToggleBtn.classList.contains('active');
                const isRollingAvg = rollingAvgBtnLeft.classList.contains('active') || rollingAvgBtnRight.classList.contains('active');

                if (isHistogram && isRollingAvg) {
                    rollingAvgBtnLeft.classList.remove('active');
                    rollingAvgBtnRight.classList.remove('active');
                }

                rightMetricSelect.disabled = isHistogram;
                rollingAvgBtnRight.disabled = isHistogram;
                if (isHistogram) {
                    rightMetricSelect.value = 'none';
                    rollingAvgBtnRight.classList.remove('active');
                }
            };

            histogramToggleBtn.addEventListener('click', () => {
                histogramToggleBtn.classList.toggle('active');
                if (histogramToggleBtn.classList.contains('active')) {
                    rollingAvgBtnLeft.classList.remove('active');
                    rollingAvgBtnRight.classList.remove('active');
                }
                setUIState();
                updateChart();
            });

            rollingAvgBtnLeft.addEventListener('click', () => {
                rollingAvgBtnLeft.classList.toggle('active');
                if (rollingAvgBtnLeft.classList.contains('active')) {
                    histogramToggleBtn.classList.remove('active');
                }
                setUIState();
                updateChart();
            });

            rollingAvgBtnRight.addEventListener('click', () => {
                rollingAvgBtnRight.classList.toggle('active');
                setUIState();
                updateChart();
            });

            leftMetricSelect.addEventListener('change', () => {
                setUIState();
                updateChart();
            });
            rightMetricSelect.addEventListener('change', updateChart);
            periodSelect.addEventListener('change', updateChart);

            setUIState();
            updateChart();
        }

        async loadVehicleData() {
            try {
                const vehicles = await window.apiClient.getJson('api/vehicles');
                let vehicleToRender;
                if (!vehicles || vehicles.length === 0) {
                    vehicleToRender = {
                        vin: 'N/A',
                        alias: 'Please enter credentials',
                        aliasLink: 'settings',
                        model_name: '',
                        dashboard: {},
                        statistics: { overall: {}, daily: {} },
                        status: {},
                        last_updated: 'Never'
                    };
                } else {
                    vehicleToRender = window.vehicleSelector.resolveSelectedVehicle(vehicles);
                }
                this.renderVehicle(vehicleToRender, vehicles);
            } catch (error) {
                console.error('CRITICAL ERROR in loadVehicleData:', error);
                if (window.showErrorToast) {
                    window.showErrorToast(`Failed to fetch vehicle data: ${error.message}`);
                }
                const errorEl = document.createElement('p');
                errorEl.className = 'error';
                errorEl.textContent = `Failed to fetch data. Is the backend running? Error: ${error.message}`;
                vehicleContainer.replaceChildren(errorEl);
            }
        }

        async handlePollRequest(url, clickedButton, vin) {
            const allPollButtons = document.querySelectorAll('.force-poll');
            allPollButtons.forEach((btn) => { btn.disabled = true; });
            const originalText = clickedButton.textContent;
            clickedButton.textContent = 'Updating...';

            if (vin) {
                localStorage.setItem(`optimistic_last_updated_${vin}`, new Date().toISOString());
            }

            try {
                await window.apiClient.postJson(url, {});
                await window.apiClient.loadAppConfig();
                await this.loadVehicleData();
            } catch (error) {
                console.error('Poll request failed:', error);
                if (window.showErrorToast) {
                    window.showErrorToast(`Poll request failed: ${error.message}`);
                }
            } finally {
                allPollButtons.forEach((btn) => { btn.disabled = false; });
                clickedButton.textContent = originalText;
            }
        }
    }

    const page = new DashboardPage();
    page.init();
});
