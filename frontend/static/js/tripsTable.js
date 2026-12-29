(function () {
    const COLUMN_PREF_KEY = 'vehicle_trip_columns';
    const COLUMN_ORDER_KEY = 'vehicle_trip_column_order';
    const getStorageItem = (key, fallbackKey) => localStorage.getItem(key) || localStorage.getItem(fallbackKey);

    class TripsTableController {
        constructor(options = {}) {
            this.onRowClick = options.onRowClick || (() => {});
            this.onSortChange = options.onSortChange || (() => {});

            this.tripsTableBody = document.getElementById('trips-table-body');
            this.tableHeaderRow = document.getElementById('trip-table-header-row');
            this.columnSelector = document.getElementById('column-selector');
            this.tripCountDisplay = document.getElementById('trip-count-display');

            this.currentSort = { by: 'start_timestamp', direction: 'desc' };
            this.displayedTrips = [];
        }

        init() {
            this.loadColumnPreferences();
            this.loadAndApplyColumnOrder();
            this.updateSortIndicators();

            if (this.columnSelector) {
                this.columnSelector.addEventListener('change', () => {
                    this.updateColumnVisibility();
                    this.saveColumnPreferences();
                });
            }

            if (this.tableHeaderRow) {
                this.tableHeaderRow.addEventListener('click', (event) => {
                    const headerCell = event.target.closest('th.sortable');
                    if (!headerCell) return;
                    const sortBy = headerCell.dataset.sort;
                    if (this.currentSort.by === sortBy) {
                        this.currentSort.direction = this.currentSort.direction === 'asc' ? 'desc' : 'asc';
                    } else {
                        this.currentSort.by = sortBy;
                        this.currentSort.direction = 'desc';
                    }
                    this.onSortChange(this.currentSort);
                });

                if (typeof Sortable !== 'undefined') {
                    new Sortable(this.tableHeaderRow, {
                        animation: 150,
                        // Touch: drag only after a hold, otherwise a slightly moving tap never sorts.
                        delay: 300,
                        delayOnTouchOnly: true,
                        touchStartThreshold: 10,
                        fallbackTolerance: 8,
                        onEnd: (event) => {
                            const newOrder = Array.from(event.target.querySelectorAll('th')).map((th) => th.dataset.column);
                            localStorage.setItem(COLUMN_ORDER_KEY, JSON.stringify(newOrder));
                            this.reorderTableBody(newOrder);
                        }
                    });
                }
            }
        }

        updateUnitHeaders() {
            const labels = window.unitFormatter.getLabels();
            document.querySelectorAll('th .unit[data-unit-type="distance"]').forEach((span) => {
                span.textContent = labels.distance;
            });
            document.querySelectorAll('th .unit[data-unit-type="speed"]').forEach((span) => {
                span.textContent = labels.speed;
            });
            const consumptionUnit = document.querySelector('th .unit[data-unit-type="consumption"]');
            if (consumptionUnit) {
                consumptionUnit.textContent = labels.consumptionShort;
            }
            const electricUnit = document.querySelector('th .unit[data-unit-type="electric-consumption"]');
            if (electricUnit) electricUnit.textContent = labels.electricConsumption;
            document.querySelectorAll('th .unit[data-unit-type="temperature"]').forEach((span) => {
                span.textContent = labels.temperature;
            });
        }

        updateSortIndicators() {
            if (!this.tableHeaderRow) return;
            this.tableHeaderRow.querySelectorAll('th.sortable .sort-indicator').forEach((span) => {
                span.textContent = ' ⇅';
                span.classList.remove('active');
            });
            const activeHeader = this.tableHeaderRow.querySelector(`th[data-sort="${this.currentSort.by}"]`);
            if (activeHeader) {
                const indicator = activeHeader.querySelector('.sort-indicator');
                if (indicator) {
                    indicator.textContent = this.currentSort.direction === 'asc' ? ' ▲' : ' ▼';
                    indicator.classList.add('active');
                }
            }
        }

        setCenteredMessage(message) {
            if (!this.tripsTableBody) return;
            this.tripsTableBody.innerHTML = `<tr><td colspan="30" class="centered-cell">${message}</td></tr>`;
        }

        renderTable(trips) {
            if (this.tripCountDisplay) {
                this.tripCountDisplay.textContent = `(${trips.length} trips displayed)`;
            }
            this.displayedTrips = trips;
            const uf = window.unitFormatter;
            const { isImperial, isUk, isFahrenheit } = uf.getUnitFlags();
            const tz = window.appConfig?.timezone || 'UTC';

            this.tripsTableBody.innerHTML = '';
            if (trips.length === 0) {
                const msg = window.i18n
                    ? window.i18n.t('trips.no_trips_filter')
                    : 'No trips found for the current filter.';
                this.setCenteredMessage(msg);
                return;
            }

            const formatTimestamp = (ts) => (
                !ts
                    ? 'N/A'
                    : `${window.safeLocaleDateString(ts, undefined, { timeZone: tz })}<br><span class="unit">${window.safeLocaleTimeString(ts, undefined, { timeZone: tz })}</span>`
            );
            const formatNumber = (num, digits = 2) => (num === null || num === undefined ? 'N/A' : Number(num).toFixed(digits));
            const hasValue = (value) => value !== null && value !== undefined;
            // Without electricity used there is no meaningful mi/kWh.
            const formatElectric = (kwh100km) => formatNumber(
                isImperial && hasValue(kwh100km) ? (uf.kwh100kmToMiPerKwh(kwh100km) || null) : kwh100km
            );
            const formatDuration = (s) => uf.formatDurationHms(s);
            const formatBoolean = (b) => (b === null || b === undefined ? 'N/A' : (b ? 'Yes' : 'No'));
            const formatArray = (arr) => (arr && arr.length > 0 ? arr.join(', ') : 'N/A');

            let totalDistKm = 0;
            let totalDurS = 0;
            let totalEvDistKm = 0;
            let totalEvDurS = 0;
            let totalFuelLiters = 0;
            let maxSpeedKmh = 0;
            let totalOverspeedDistKm = 0;
            let totalOverspeedDurS = 0;
            let totalHighwayDistKm = 0;
            let totalHighwayDurS = 0;
            let totalHdcEcoDistKm = 0;
            let totalHdcEcoDurS = 0;
            let totalHdcPwrDistKm = 0;
            let totalHdcPwrDurS = 0;
            let totalHdcChgDistKm = 0;
            let totalHdcChgDurS = 0;
            let validFuelTripsDistKm = 0;
            let totalBatteryPct = null;
            let totalBatteryKwh = 0;
            let batteryKwhDistKm = 0;
            let tempWeightedSum = 0;
            let tempWeight = 0;

            trips.forEach((trip) => {
                if (trip.distance_km) totalDistKm += trip.distance_km;
                if (trip.duration_seconds) totalDurS += trip.duration_seconds;
                if (trip.ev_distance_km) totalEvDistKm += trip.ev_distance_km;
                if (trip.ev_duration_seconds) totalEvDurS += trip.ev_duration_seconds;
                if (trip.max_speed_kmh && trip.max_speed_kmh > maxSpeedKmh) maxSpeedKmh = trip.max_speed_kmh;

                if (trip.distance_km && trip.fuel_consumption_l_100km) {
                    totalFuelLiters += (trip.distance_km * trip.fuel_consumption_l_100km) / 100;
                    validFuelTripsDistKm += trip.distance_km;
                }

                if (trip.length_overspeed_km) totalOverspeedDistKm += trip.length_overspeed_km;
                if (trip.duration_overspeed_seconds) totalOverspeedDurS += trip.duration_overspeed_seconds;
                if (trip.length_highway_km) totalHighwayDistKm += trip.length_highway_km;
                if (trip.duration_highway_seconds) totalHighwayDurS += trip.duration_highway_seconds;
                if (trip.hdc_eco_distance_km) totalHdcEcoDistKm += trip.hdc_eco_distance_km;
                if (trip.hdc_eco_duration_seconds) totalHdcEcoDurS += trip.hdc_eco_duration_seconds;
                if (trip.hdc_power_distance_km) totalHdcPwrDistKm += trip.hdc_power_distance_km;
                if (trip.hdc_power_duration_seconds) totalHdcPwrDurS += trip.hdc_power_duration_seconds;
                if (trip.hdc_charge_distance_km) totalHdcChgDistKm += trip.hdc_charge_distance_km;
                if (trip.hdc_charge_duration_seconds) totalHdcChgDurS += trip.hdc_charge_duration_seconds;
                if (hasValue(trip.battery_used_pct)) totalBatteryPct = (totalBatteryPct ?? 0) + trip.battery_used_pct;
                if (hasValue(trip.battery_kwh) && trip.distance_km) {
                    totalBatteryKwh += trip.battery_kwh;
                    batteryKwhDistKm += trip.distance_km;
                }
                // 0.0 °C is a valid reading: only skip missing temperatures.
                if (trip.outside_temp_c !== null && trip.outside_temp_c !== undefined) {
                    const weight = trip.duration_seconds > 0 ? trip.duration_seconds : 1;
                    tempWeightedSum += trip.outside_temp_c * weight;
                    tempWeight += weight;
                }
            });
            const avgTempC = tempWeight > 0 ? tempWeightedSum / tempWeight : null;

            const avgFuelL100km = validFuelTripsDistKm > 0 ? (totalFuelLiters / validFuelTripsDistKm) * 100 : 0;
            const avgElectric = batteryKwhDistKm > 0 ? (totalBatteryKwh / batteryKwhDistKm) * 100 : null;
            const avgMpg = uf.l100kmToMpg(avgFuelL100km, isUk);
            const avgSpeedKmh = totalDurS > 0 ? totalDistKm / (totalDurS / 3600) : 0;

            const summaryRow = this.tripsTableBody.insertRow();
            summaryRow.className = 'summary-row';
            summaryRow.innerHTML = `
                <td data-column="start-time">Totals / Averages</td>
                <td data-column="end-time"></td>
                <td data-column="distance">${formatNumber(uf.convertDistance(totalDistKm, isImperial))}</td>
                <td data-column="consumption">${formatNumber(isImperial ? avgMpg : avgFuelL100km)}</td>
                <td data-column="start-address"></td>
                <td data-column="end-address"></td>
                <td data-column="duration">${formatDuration(totalDurS)}</td>
                <td data-column="avg-speed">${formatNumber(uf.convertSpeed(avgSpeedKmh, isImperial))}</td>
                <td data-column="max-speed">${formatNumber(uf.convertSpeed(maxSpeedKmh, isImperial), 0)}</td>
                <td data-column="score-global"></td>
                <td data-column="night-trip"></td>
                <td data-column="countries"></td>
                <td data-column="outside-temp">${formatNumber(uf.convertTemperature(avgTempC, isFahrenheit), 1)}</td>
                <td data-column="overspeed-dist">${formatNumber(uf.convertDistance(totalOverspeedDistKm, isImperial))}</td>
                <td data-column="overspeed-dur">${formatDuration(totalOverspeedDurS)}</td>
                <td data-column="highway-dist">${formatNumber(uf.convertDistance(totalHighwayDistKm, isImperial))}</td>
                <td data-column="highway-dur">${formatDuration(totalHighwayDurS)}</td>
                <td data-column="score-accel"></td>
                <td data-column="score-brake"></td>
                <td data-column="score-const"></td>
                <td data-column="ev-dist">${formatNumber(uf.convertDistance(totalEvDistKm, isImperial))}</td>
                <td data-column="ev-dur">${formatDuration(totalEvDurS)}</td>
                <td data-column="battery-used">${formatNumber(totalBatteryPct, 1)}</td>
                <td data-column="electric-cons">${formatElectric(avgElectric)}</td>
                <td data-column="hdc-eco-dist">${formatNumber(uf.convertDistance(totalHdcEcoDistKm, isImperial))}</td>
                <td data-column="hdc-eco-dur">${formatDuration(totalHdcEcoDurS)}</td>
                <td data-column="hdc-pwr-dist">${formatNumber(uf.convertDistance(totalHdcPwrDistKm, isImperial))}</td>
                <td data-column="hdc-pwr-dur">${formatDuration(totalHdcPwrDurS)}</td>
                <td data-column="hdc-chg-dist">${formatNumber(uf.convertDistance(totalHdcChgDistKm, isImperial))}</td>
                <td data-column="hdc-chg-dur">${formatDuration(totalHdcChgDurS)}</td>`;

            trips.forEach((trip, index) => {
                const row = this.tripsTableBody.insertRow();
                row.innerHTML = `
                    <td data-column="start-time">${formatTimestamp(trip.start_timestamp)}</td>
                    <td data-column="end-time">${formatTimestamp(trip.end_timestamp)}</td>
                    <td data-column="distance">${formatNumber(isImperial ? trip.distance_mi : trip.distance_km)}</td>
                    <td data-column="consumption">${formatNumber(isImperial ? (isUk ? trip.mpg_uk : trip.mpg) : trip.fuel_consumption_l_100km)}</td>
                    <td data-column="start-address">${trip.start_address || 'N/A'}</td>
                    <td data-column="end-address">${trip.end_address || 'N/A'}</td>
                    <td data-column="duration">${formatDuration(trip.duration_seconds)}</td>
                    <td data-column="avg-speed">${formatNumber(isImperial ? trip.average_speed_mph : trip.average_speed_kmh)}</td>
                    <td data-column="max-speed">${formatNumber(uf.convertSpeed(trip.max_speed_kmh, isImperial), 0)}</td>
                    <td data-column="score-global">${trip.score_global || 'N/A'}</td>
                    <td data-column="night-trip">${formatBoolean(trip.night_trip)}</td>
                    <td data-column="countries">${formatArray(trip.countries)}</td>
                    <td data-column="outside-temp">${formatNumber(uf.convertTemperature(trip.outside_temp_c, isFahrenheit), 1)}</td>
                    <td data-column="overspeed-dist">${formatNumber(uf.convertDistance(trip.length_overspeed_km, isImperial))}</td>
                    <td data-column="overspeed-dur">${formatDuration(trip.duration_overspeed_seconds)}</td>
                    <td data-column="highway-dist">${formatNumber(uf.convertDistance(trip.length_highway_km, isImperial))}</td>
                    <td data-column="highway-dur">${formatDuration(trip.duration_highway_seconds)}</td>
                    <td data-column="score-accel">${trip.score_acceleration || 'N/A'}</td>
                    <td data-column="score-brake">${trip.score_braking || 'N/A'}</td>
                    <td data-column="score-const">${trip.score_constant_speed || 'N/A'}</td>
                    <td data-column="ev-dist">${formatNumber(isImperial ? trip.ev_distance_mi : trip.ev_distance_km)}</td>
                    <td data-column="ev-dur">${formatDuration(trip.ev_duration_seconds)}</td>
                    <td data-column="battery-used">${formatNumber(trip.battery_used_pct, 1)}</td>
                    <td data-column="electric-cons">${formatElectric(trip.battery_consumption_kwh_100km)}</td>
                    <td data-column="hdc-eco-dist">${formatNumber(uf.convertDistance(trip.hdc_eco_distance_km, isImperial))}</td>
                    <td data-column="hdc-eco-dur">${formatDuration(trip.hdc_eco_duration_seconds)}</td>
                    <td data-column="hdc-pwr-dist">${formatNumber(uf.convertDistance(trip.hdc_power_distance_km, isImperial))}</td>
                    <td data-column="hdc-pwr-dur">${formatDuration(trip.hdc_power_duration_seconds)}</td>
                    <td data-column="hdc-chg-dist">${formatNumber(uf.convertDistance(trip.hdc_charge_distance_km, isImperial))}</td>
                    <td data-column="hdc-chg-dur">${formatDuration(trip.hdc_charge_duration_seconds)}</td>`;
                row.addEventListener('click', () => this.onRowClick(trip, index));
            });

            this.updateColumnVisibility();
            this.loadAndApplyColumnOrder();
        }

        updateColumnVisibility() {
            if (!this.columnSelector) return;
            this.columnSelector.querySelectorAll('input[type="checkbox"]').forEach((checkbox) => {
                const column = checkbox.dataset.column;
                const shouldHide = !checkbox.checked;
                document.querySelectorAll(`.trips-list-container th[data-column="${column}"], .trips-list-container td[data-column="${column}"]`).forEach((cell) => {
                    cell.classList.toggle('col-hidden', shouldHide);
                });
            });
        }

        saveColumnPreferences() {
            const preferences = {};
            this.columnSelector.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
                preferences[cb.dataset.column] = cb.checked;
            });
            localStorage.setItem(COLUMN_PREF_KEY, JSON.stringify(preferences));
        }

        loadColumnPreferences() {
            const raw = getStorageItem(COLUMN_PREF_KEY, 'mytoyota_trip_columns');
            if (raw) {
                try {
                    const preferences = JSON.parse(raw);
                    if (preferences) {
                        this.columnSelector.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
                            cb.checked = preferences[cb.dataset.column] === undefined
                                ? cb.defaultChecked
                                : preferences[cb.dataset.column];
                        });
                    }
                } catch (error) {
                    console.error('Failed to parse saved column preferences:', error);
                    localStorage.removeItem(COLUMN_PREF_KEY);
                }
            }
            this.updateColumnVisibility();
        }

        reorderTableBody(order) {
            this.tripsTableBody.querySelectorAll('tr').forEach((row) => {
                if (row.children.length > 1) {
                    const cells = Array.from(row.children);
                    const fragment = document.createDocumentFragment();
                    order.forEach((columnName) => {
                        const cell = cells.find((c) => c.dataset.column === columnName);
                        if (cell) fragment.appendChild(cell);
                    });
                    row.innerHTML = '';
                    row.appendChild(fragment);
                }
            });
        }

        applyColumnOrder(savedOrder) {
            const headers = Array.from(this.tableHeaderRow.querySelectorAll('th'));
            const fragment = document.createDocumentFragment();
            const savedColumns = new Set(savedOrder);

            savedOrder.forEach((columnName) => {
                const header = headers.find((h) => h.dataset.column === columnName);
                if (header) fragment.appendChild(header);
            });

            headers.forEach((header) => {
                if (!savedColumns.has(header.dataset.column)) {
                    fragment.appendChild(header);
                }
            });

            this.tableHeaderRow.innerHTML = '';
            this.tableHeaderRow.appendChild(fragment);

            const newCompleteOrder = Array.from(this.tableHeaderRow.querySelectorAll('th')).map((th) => th.dataset.column);
            this.reorderTableBody(newCompleteOrder);
        }

        loadAndApplyColumnOrder() {
            const savedOrder = getStorageItem(COLUMN_ORDER_KEY, 'mytoyota_trip_column_order');
            if (savedOrder) {
                try {
                    this.applyColumnOrder(JSON.parse(savedOrder));
                } catch (error) {
                    console.error('Failed to apply saved column order:', error);
                    localStorage.removeItem(COLUMN_ORDER_KEY);
                }
            }
        }
    }

    window.TripsTableController = TripsTableController;
})();
