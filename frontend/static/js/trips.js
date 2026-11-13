document.addEventListener('DOMContentLoaded', () => {
    const TRIP_FILTERS_STORAGE_KEY = 'vehicle_trip_list_filters';
    const getStorageItem = (key, fallbackKey) => localStorage.getItem(key) || localStorage.getItem(fallbackKey);

    class TripsPage {
        constructor() {
            this.vinSelect = document.getElementById('global-vehicle-select');
            this.vehicleSelectorGroup = document.getElementById('vehicle-selector-group');
            this.periodSelect = document.getElementById('period-select');
            this.fromDateInput = document.getElementById('from-date-input');
            this.toDateInput = document.getElementById('to-date-input');
            this.countrySelect = document.getElementById('country-select');

            this.filterAreaBtn = document.getElementById('filter-area-btn');
            this.filterStartAreaBtn = document.getElementById('filter-start-area-btn');
            this.filterEndAreaBtn = document.getElementById('filter-end-area-btn');
            this.clearMapFilterBtn = document.getElementById('clear-map-filter-btn');
            this.activeFiltersDisplay = document.getElementById('active-filters-display');
            this.filterStatusIndicator = document.getElementById('filter-status-indicator');
            this.showHeatmapBtn = document.getElementById('show-heatmap-btn');
            this.exportCsvBtn = document.getElementById('export-csv-btn');

            this.backfillControls = document.querySelector('.backfill-buttons');
            this.backfillStatusMessage = document.getElementById('backfill-status-message');
            this.geocodeProgressContainer = document.getElementById('geocode-progress-container');
            this.geocodeProgressBar = document.getElementById('geocode-progress-bar');
            this.geocodeProgressText = document.getElementById('geocode-progress-text');

            this.originalTrips = [];
            this.vehiclesList = [];
            this.geocodeInterval = null;

            this.tableCtrl = new window.TripsTableController({
                onRowClick: (trip, index) => this.mapCtrl.showTripOnMap(trip, index),
                onSortChange: () => this.loadTrips(true)
            });

            this.mapCtrl = new window.TripsMapController({
                onAreaFilterChanged: () => this.applyFilters(),
                getAllTrips: () => this.originalTrips,
                getDisplayedTrips: () => this.tableCtrl.displayedTrips
            });
        }

        buildDateAndCountryParams() {
            const params = new URLSearchParams();
            const periodDays = this.periodSelect.value;
            if (periodDays === 'custom') {
                if (this.fromDateInput.value) params.append('start_date', this.fromDateInput.value);
                if (this.toDateInput.value) params.append('end_date', this.toDateInput.value);
            } else if (periodDays !== 'all') {
                const date = new Date();
                date.setDate(date.getDate() - parseInt(periodDays, 10));
                const year = date.getFullYear();
                const month = String(date.getMonth() + 1).padStart(2, '0');
                const day = String(date.getDate()).padStart(2, '0');
                params.append('start_date', `${year}-${month}-${day}`);
            }

            const selectedCountries = Array.from(this.countrySelect.selectedOptions).map((opt) => opt.value);
            if (selectedCountries.length > 0 && !selectedCountries.includes('all')) {
                params.append('countries', selectedCountries.join(','));
            }
            return params;
        }

        saveTripFilters() {
            const selectedCountries = Array.from(this.countrySelect.selectedOptions).map((opt) => opt.value);
            const filters = {
                period: this.periodSelect.value,
                countries: selectedCountries,
                fromDate: this.fromDateInput.value,
                toDate: this.toDateInput.value
            };
            localStorage.setItem(TRIP_FILTERS_STORAGE_KEY, JSON.stringify(filters));
        }

        loadAndApplyTripFilters() {
            const raw = getStorageItem(TRIP_FILTERS_STORAGE_KEY, 'mytoyota_trip_list_filters');
            if (!raw) return {};
            try {
                const savedFilters = JSON.parse(raw);
                if (savedFilters) {
                    if (savedFilters.period) this.periodSelect.value = savedFilters.period;
                    if (savedFilters.fromDate) this.fromDateInput.value = savedFilters.fromDate;
                    if (savedFilters.toDate) this.toDateInput.value = savedFilters.toDate;
                }
                return savedFilters || {};
            } catch (error) {
                console.error('Failed to parse saved trip filters:', error);
                localStorage.removeItem(TRIP_FILTERS_STORAGE_KEY);
                return {};
            }
        }

        async loadVins() {
            try {
                this.vehiclesList = await window.apiClient.getJson('/api/vehicles');
                if (!this.vehiclesList || this.vehiclesList.length === 0) {
                    if (this.vehicleSelectorGroup) this.vehicleSelectorGroup.classList.add('hidden');
                    const noVehiclesMsg = window.i18n ? window.i18n.t('dashboard.no_vehicles') : 'No vehicles found';
                    this.tableCtrl.setCenteredMessage(noVehiclesMsg);
                    return;
                }

                window.vehicleSelector.populateSelect(this.vinSelect, this.vehiclesList, {
                    containerEl: this.vehicleSelectorGroup,
                    allCarsFirst: true,
                    onChange: async () => {
                        const savedFilters = this.loadAndApplyTripFilters();
                        await this.loadCountryFilter(savedFilters.countries || []);
                        await this.loadTrips(false);
                    }
                });
            } catch (error) {
                console.error('Failed to load vehicle list:', error);
                const errMsg = window.i18n
                    ? `${window.i18n.t('dashboard.error_loading_vehicles')} ${error.message}`
                    : `Could not load vehicle list: ${error.message}`;
                this.tableCtrl.setCenteredMessage(errMsg);
            }
        }

        async loadCountryFilter(savedCountries = []) {
            const selectedVin = this.vinSelect ? this.vinSelect.value : null;
            if (!selectedVin) return;
            try {
                const countries = await window.apiClient.getJson(`/api/vehicles/${encodeURIComponent(selectedVin)}/countries`);
                this.countrySelect.innerHTML = '';

                const allOption = new Option('[All Countries]', 'all');
                this.countrySelect.appendChild(allOption);

                if (Array.isArray(countries) && countries.length > 0) {
                    countries.forEach((country) => {
                        const option = new Option(country, country);
                        if (savedCountries.includes(country)) {
                            option.selected = true;
                        }
                        this.countrySelect.appendChild(option);
                    });
                }

                allOption.selected = !(savedCountries.length > 0 && countries.length > 0);
            } catch (error) {
                console.error('Could not load country filter:', error);
                this.countrySelect.innerHTML = '<option disabled>Error loading countries</option>';
            }
        }

        async loadTrips(keepFilters = false) {
            const selectedVin = this.vinSelect ? this.vinSelect.value : null;
            if (!selectedVin) return;

            if (!keepFilters) {
                this.mapCtrl.closeMap();
            }

            const loadingText = window.i18n ? window.i18n.t('trips.loading_trips') : 'Loading trips...';
            this.tableCtrl.setCenteredMessage(loadingText);
            this.tableCtrl.updateSortIndicators();

            try {
                const params = this.buildDateAndCountryParams();
                params.set('sort_by', this.tableCtrl.currentSort.by);
                params.set('sort_direction', this.tableCtrl.currentSort.direction);
                params.set('unit_system', window.appConfig?.unit_system || 'metric');
                params.set('vin', selectedVin);

                this.originalTrips = await window.apiClient.getJson(`/api/trips?${params.toString()}`);

                if (keepFilters) {
                    this.applyFilters();
                } else {
                    this.mapCtrl.clearAreaFilters();
                    this.applyFilters();
                }
            } catch (error) {
                console.error('Error loading trips:', error);
                const errMsg = window.i18n
                    ? `${window.i18n.t('trips.error_loading')} ${error.message}`
                    : `Error loading trips: ${error.message}`;
                this.tableCtrl.setCenteredMessage(errMsg);
            }
        }

        applyFilters() {
            let filteredTrips = this.originalTrips;

            if (this.periodSelect.value === 'custom') {
                const fromDate = this.fromDateInput.value;
                const toDate = this.toDateInput.value;
                if (fromDate) {
                    filteredTrips = filteredTrips.filter((trip) => {
                        if (!trip.start_timestamp) return false;
                        return trip.start_timestamp.split('T')[0] >= fromDate;
                    });
                }
                if (toDate) {
                    filteredTrips = filteredTrips.filter((trip) => {
                        if (!trip.start_timestamp) return false;
                        return trip.start_timestamp.split('T')[0] <= toDate;
                    });
                }
            }

            filteredTrips = this.mapCtrl.filterTripsByBounds(filteredTrips);
            this.tableCtrl.renderTable(filteredTrips);
            this.updateActiveFiltersDisplay();
            this.mapCtrl.saveFiltersToStorage();
        }

        updateActiveFiltersDisplay() {
            const activeMapFilters = this.mapCtrl.getActiveAreaLabels();
            const hasMapFilter = activeMapFilters.length > 0;

            if (hasMapFilter) {
                this.activeFiltersDisplay.textContent = `Active Map Filters: ${activeMapFilters.join(', ')}`;
                this.clearMapFilterBtn.classList.remove('hidden');
            } else {
                this.activeFiltersDisplay.textContent = '';
                this.clearMapFilterBtn.classList.add('hidden');
            }

            const selectedCountries = Array.from(this.countrySelect.selectedOptions).map((opt) => opt.value);
            const hasCountryFilter = selectedCountries.length > 0 && !selectedCountries.includes('all');

            if (hasMapFilter || hasCountryFilter) {
                this.filterStatusIndicator.textContent = '(Filter Active)';
                this.filterStatusIndicator.classList.add('visible');
            } else {
                this.filterStatusIndicator.classList.remove('visible');
            }
        }

        async updateGeocodeProgress() {
            try {
                const data = await window.apiClient.getJson('/api/geocode_status');
                if (data.pending > 0) {
                    this.geocodeProgressContainer.classList.add('visible');
                    const percent = data.total > 0 ? Math.round(((data.total - data.pending) / data.total) * 100) : 0;
                    this.geocodeProgressBar.value = percent;
                    this.geocodeProgressText.textContent = `${data.total - data.pending} / ${data.total} trips geocoded (${percent}%).`;
                } else {
                    this.geocodeProgressContainer.classList.remove('visible');
                    if (this.geocodeInterval) {
                        clearInterval(this.geocodeInterval);
                        this.geocodeInterval = null;
                    }
                }
            } catch (error) {
                console.error('Failed to get geocode status:', error);
            }
        }

        bindControls() {
            this.filterAreaBtn.addEventListener('click', () => this.mapCtrl.startAreaDrawing('area'));
            this.filterStartAreaBtn.addEventListener('click', () => this.mapCtrl.startAreaDrawing('start'));
            this.filterEndAreaBtn.addEventListener('click', () => this.mapCtrl.startAreaDrawing('end'));
            this.clearMapFilterBtn.addEventListener('click', () => {
                this.mapCtrl.clearAreaFilters();
                this.applyFilters();
            });

            this.showHeatmapBtn.addEventListener('click', () => {
                const selectedVin = this.vinSelect ? this.vinSelect.value : null;
                if (!selectedVin) {
                    if (window.showErrorToast) window.showErrorToast('Please select a vehicle first.');
                    return;
                }
                const filterParams = this.buildDateAndCountryParams();
                this.mapCtrl.showBulkHeatmap(selectedVin, filterParams);
            });

            this.periodSelect.addEventListener('change', () => {
                if (this.periodSelect.value !== 'custom') {
                    this.fromDateInput.value = '';
                    this.toDateInput.value = '';
                }
                this.saveTripFilters();
                this.loadTrips(true);
            });

            this.fromDateInput.addEventListener('change', () => {
                if (this.fromDateInput.value) this.periodSelect.value = 'custom';
                this.saveTripFilters();
                this.loadTrips(true);
            });

            this.toDateInput.addEventListener('change', () => {
                if (this.toDateInput.value) this.periodSelect.value = 'custom';
                this.saveTripFilters();
                this.loadTrips(true);
            });

            this.countrySelect.addEventListener('change', () => {
                const selectedValues = Array.from(this.countrySelect.selectedOptions).map((opt) => opt.value);
                const allOption = this.countrySelect.querySelector('option[value="all"]');

                if (selectedValues.length > 1 && selectedValues.includes('all')) {
                    allOption.selected = false;
                } else if (selectedValues.includes('all')) {
                    Array.from(this.countrySelect.options).forEach((opt) => {
                        if (opt.value !== 'all') opt.selected = false;
                    });
                } else if (selectedValues.length === 0 && allOption) {
                    allOption.selected = true;
                }

                this.saveTripFilters();
                this.loadTrips(true);
            });

            this.backfillControls.addEventListener('click', async (event) => {
                if (event.target.tagName !== 'BUTTON') return;
                const vin = this.vinSelect ? this.vinSelect.value : null;
                const period = event.target.dataset.period;
                if (!vin || vin === 'all') {
                    window.showStatusMessage(this.backfillStatusMessage, 'Please select a specific vehicle to backfill.', 'error', 0);
                    return;
                }
                const button = event.target;
                const originalLabel = button.textContent;
                button.disabled = true;
                button.textContent = 'Fetching...';
                window.showStatusMessage(this.backfillStatusMessage, `Fetching trips for '${period}'... This may take a moment.`, 'info', 0);
                try {
                    const result = await window.apiClient.postJson(`/api/vehicles/${encodeURIComponent(vin)}/fetch_trips`, { period });
                    window.showStatusMessage(this.backfillStatusMessage, result.message || 'Trips fetched successfully.', 'success', 0);
                    const savedFilters = this.loadAndApplyTripFilters();
                    await this.loadCountryFilter(savedFilters.countries || []);
                    await this.loadTrips(false);
                } catch (error) {
                    console.error('Backfill trip fetch failed:', error);
                    window.showStatusMessage(this.backfillStatusMessage, `Error: ${error.message}`, 'error', 0);
                } finally {
                    button.disabled = false;
                    button.textContent = originalLabel;
                }
            });

            this.exportCsvBtn.addEventListener('click', () => {
                const selectedVin = this.vinSelect ? this.vinSelect.value : null;
                if (!selectedVin) {
                    if (window.showErrorToast) window.showErrorToast('Please select a vehicle first.');
                    return;
                }
                const params = this.buildDateAndCountryParams();
                params.set('vin', selectedVin);
                params.set('unit_system', window.appConfig?.unit_system || 'metric');
                window.location.href = `/api/export/trips.csv?${params.toString()}`;
            });
        }

        async init() {
            const savedFilters = this.loadAndApplyTripFilters();
            this.mapCtrl.init();
            this.mapCtrl.loadFiltersFromStorage();
            await window.apiClient.loadAppConfig();
            this.tableCtrl.updateUnitHeaders();
            this.tableCtrl.init();
            this.bindControls();

            await this.loadVins();
            if (this.vinSelect && this.vinSelect.value) {
                await this.loadCountryFilter(savedFilters.countries || []);
                await this.loadTrips(true);
            }
            if (!this.geocodeInterval) {
                this.geocodeInterval = setInterval(() => this.updateGeocodeProgress(), 5000);
            }
        }
    }

    const page = new TripsPage();
    page.init();
});
