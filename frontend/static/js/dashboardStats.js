(function () {
    const ALL_DASHBOARD_STATS = {
        odometer: { title: 'Odometer', element: '<span><span class="odometer">N/A</span></span>' },
        range: { title: 'Range Left', element: '<span><span class="total_range">N/A</span></span>' },
        total_ev_distance: { title: 'Total EV Distance', element: '<span><span class="total_ev_distance_km">N/A</span> (<span class="ev_ratio_percent">N/A</span>%)</span>' },
        fuel_level: { title: 'Fuel Level (%)', element: '<span><span class="fuel_level">N/A</span></span>' },
        daily_distance: { title: "Today's Distance", element: '<span><span class="daily_distance">N/A</span></span>' },
        consumption: { title: 'Consumption', element: '<span><span class="overall_fuel_consumption">N/A</span></span>' },
        total_fuel: { title: 'Total Fuel', element: '<span><span class="total_fuel_l">N/A</span></span>' },
        duration: { title: 'Time Driven (h)', element: '<span><span class="total_duration">N/A</span></span>' },
        ev_level: { title: 'EV Level', element: '<span><span class="battery_level">N/A</span>%</span>' },
        ev_range: { title: 'EV Range', element: '<span><span class="battery_range">N/A</span> <span class="battery-range-ac-span">(AC: <span class="battery_range_with_ac">N/A</span>)</span></span>' },
        charging_status: { title: 'Charging', element: '<span><span class="charging_status">N/A</span></span>' },
        max_speed: { title: 'Max Speed Ever', element: '<span><span class="overall_max_speed">N/A</span></span>' },
        countries: { title: 'Countries Visited', element: '<span><span class="all_countries">N/A</span></span>' },
        highway_distance: { title: 'Highway Distance', element: '<span><span class="total_highway_distance_km">N/A</span> (<span class="highway_ratio_percent">N/A</span>%)</span>' }
    };

    class DashboardStats {
        buildStatCards(vehicleCard) {
            const uf = window.unitFormatter;
            const distanceUnit = uf.getDistanceUnit();
            const consumptionUnit = uf.getConsumptionUnit();
            const fuelUnit = uf.getVolumeUnit();
            const speedUnit = uf.getSpeedUnit();

            const statsContainer = vehicleCard.querySelector('.vehicle-stats');
            statsContainer.innerHTML = '';

            for (const [key, statInfo] of Object.entries(ALL_DASHBOARD_STATS)) {
                const statEl = document.createElement('div');
                statEl.className = `stat stat-${key}`;
                statEl.dataset.statKey = key;

                const h3 = document.createElement('h3');
                h3.textContent = window.i18n ? window.i18n.t(`dashboard.stats.${key}`) : statInfo.title;

                const p = document.createElement('p');
                p.innerHTML = statInfo.element;

                statEl.appendChild(h3);
                statEl.appendChild(p);
                statsContainer.appendChild(statEl);
            }

            const updateUnit = (key, unit) => {
                const h3 = statsContainer.querySelector(`.stat-${key} h3`);
                if (h3) {
                    const translatedTitle = window.i18n ? window.i18n.t(`dashboard.stats.${key}`) : ALL_DASHBOARD_STATS[key].title;
                    h3.textContent = `${translatedTitle} (${unit})`;
                }
            };

            updateUnit('odometer', distanceUnit);
            updateUnit('range', distanceUnit);
            updateUnit('total_ev_distance', distanceUnit);
            updateUnit('daily_distance', distanceUnit);
            updateUnit('consumption', consumptionUnit);
            updateUnit('total_fuel', fuelUnit);
            updateUnit('max_speed', speedUnit);
            updateUnit('highway_distance', distanceUnit);

            const evRangeEl = statsContainer.querySelector('.stat-ev_range h3');
            if (evRangeEl) {
                const tTitle = window.i18n ? window.i18n.t('dashboard.stats.ev_range') : 'EV Range';
                evRangeEl.innerHTML = `${tTitle} (<span class="distance_unit">${distanceUnit}</span>)`;
            }
        }

        populateStatValues(vehicleCard, vehicleToRender) {
            const uf = window.unitFormatter;
            const { isImperial, isUk } = uf.getUnitSystemInfo();

            const dashboard = vehicleToRender.dashboard || {};
            const statsOverall = vehicleToRender.statistics?.overall || {};
            const statsDaily = vehicleToRender.statistics?.daily || {};

            const odometerKm = dashboard.odometer || 0;
            const rangeKm = dashboard.total_range || 0;
            const batteryRangeKm = dashboard.battery_range ?? 'N/A';
            const batteryRangeWithAcKm = dashboard.battery_range_with_ac ?? 'N/A';
            const evDistanceKm = statsOverall.total_ev_distance_km || 0;
            const dailyDistanceKm = statsDaily.distance || 0;
            const consumptionL100km = statsOverall.fuel_consumption_l_100km || 0;
            const totalFuelL = statsOverall.total_fuel_l || 0;
            const overallMaxSpeedKmh = statsOverall.overall_max_speed_kmh ?? 'N/A';
            const allCountries = statsOverall.countries || 'N/A';
            const totalHighwayDistKm = statsOverall.total_highway_distance_km || 0;
            const highwayRatio = statsOverall.highway_ratio_percent !== undefined
                ? (typeof statsOverall.highway_ratio_percent === 'number'
                    ? Math.round(statsOverall.highway_ratio_percent * 10) / 10
                    : statsOverall.highway_ratio_percent)
                : 'N/A';

            const setVal = (selector, val) => {
                const el = vehicleCard.querySelector(selector);
                if (el) el.textContent = val;
            };

            setVal('.fuel_level', dashboard.fuel_level !== undefined && dashboard.fuel_level !== null ? dashboard.fuel_level : 'N/A');
            const evRatio = statsOverall.ev_ratio_percent !== undefined
                ? (typeof statsOverall.ev_ratio_percent === 'number'
                    ? Math.round(statsOverall.ev_ratio_percent * 10) / 10
                    : statsOverall.ev_ratio_percent)
                : 'N/A';
            setVal('.ev_ratio_percent', evRatio);
            setVal('.total_duration', Math.round((statsOverall.total_duration_seconds || 0) / 3600));
            setVal('.highway_ratio_percent', highwayRatio);

            if (isImperial) {
                setVal('.odometer', Math.round(odometerKm * uf.KM_TO_MI));
                setVal('.total_range', Math.round(rangeKm * uf.KM_TO_MI));
                setVal('.total_ev_distance_km', Math.round(evDistanceKm * uf.KM_TO_MI));
                setVal('.daily_distance', (dailyDistanceKm * uf.KM_TO_MI).toFixed(1));
                setVal('.overall_fuel_consumption', uf.l100kmToMpg(consumptionL100km, isUk).toFixed(1));
                setVal('.total_fuel_l', (totalFuelL * (isUk ? uf.L_TO_GAL_UK : uf.L_TO_GAL_US)).toFixed(2));
                setVal('.battery_range', batteryRangeKm !== 'N/A' ? Math.round(batteryRangeKm * uf.KM_TO_MI) : 'N/A');
                setVal('.battery_range_with_ac', batteryRangeWithAcKm !== 'N/A' ? Math.round(batteryRangeWithAcKm * uf.KM_TO_MI) : 'N/A');
                setVal('.overall_max_speed', overallMaxSpeedKmh !== 'N/A' ? Math.round(overallMaxSpeedKmh * uf.KM_TO_MI) : 'N/A');
                setVal('.total_highway_distance_km', Math.round(totalHighwayDistKm * uf.KM_TO_MI));
            } else {
                setVal('.odometer', Math.round(odometerKm));
                setVal('.total_range', Math.round(rangeKm));
                setVal('.total_ev_distance_km', Math.round(evDistanceKm));
                setVal('.daily_distance', (dailyDistanceKm || 0).toFixed(1));
                setVal('.overall_fuel_consumption', consumptionL100km.toFixed(1));
                setVal('.total_fuel_l', totalFuelL.toFixed(2));
                setVal('.battery_range', batteryRangeKm !== 'N/A' ? Math.round(batteryRangeKm) : 'N/A');
                setVal('.battery_range_with_ac', batteryRangeWithAcKm !== 'N/A' ? Math.round(batteryRangeWithAcKm) : 'N/A');
                setVal('.overall_max_speed', overallMaxSpeedKmh !== 'N/A' ? Math.round(overallMaxSpeedKmh) : 'N/A');
                setVal('.total_highway_distance_km', Math.round(totalHighwayDistKm));
            }

            setVal('.all_countries', allCountries);
            setVal('.battery_level', dashboard.battery_level !== undefined && dashboard.battery_level !== null ? dashboard.battery_level : 'N/A');

            let chargeStatus = dashboard.charging_status ?? 'N/A';
            if (chargeStatus && typeof chargeStatus === 'string') {
                chargeStatus = chargeStatus.replace(/([A-Z])/g, ' $1').trim();
                chargeStatus = chargeStatus.charAt(0).toUpperCase() + chargeStatus.slice(1);
                // The vehicle only reports the remaining time while it is charging.
                const minutesLeft = dashboard.charge_minutes_remaining;
                if (typeof minutesLeft === 'number' && minutesLeft > 0) {
                    chargeStatus += ` (${window.unitFormatter.formatMinutes(minutesLeft)})`;
                }
            }
            setVal('.charging_status', chargeStatus);
            setVal('.vin-value', vehicleToRender.vin);
        }

        applyVisibilityAndSpan(statsContainer) {
            const enabledSensors = window.appConfig?.dashboard_sensors || {};
            statsContainer.querySelectorAll('.stat[data-stat-key]').forEach((el) => {
                const key = el.dataset.statKey;
                el.classList.toggle('hidden', enabledSensors[key] === false);
                el.classList.remove('span-two-cols');
            });

            const visibleStats = Array.from(statsContainer.querySelectorAll('.stat')).filter(
                (el) => !el.classList.contains('hidden')
            );
            if (visibleStats.length % 2 !== 0) {
                const lastVisibleStat = visibleStats[visibleStats.length - 1];
                if (lastVisibleStat) {
                    lastVisibleStat.classList.add('span-two-cols');
                }
            }
        }

        applyStatOrder(vehicleCard, vin) {
            const statsContainer = vehicleCard.querySelector('.vehicle-stats');
            const savedOrder = localStorage.getItem(`statOrder-${vin}`);
            if (savedOrder) {
                try {
                    const statOrder = JSON.parse(savedOrder);
                    const stats = Array.from(statsContainer.children);
                    const statMap = new Map(stats.map((s) => [s.dataset.statKey, s]));
                    statOrder.forEach((key) => {
                        const stat = statMap.get(key);
                        if (stat) statsContainer.appendChild(stat);
                    });
                } catch (error) {
                    console.error('Error applying saved stat order:', error);
                    localStorage.removeItem(`statOrder-${vin}`);
                }
            }
            this.applyVisibilityAndSpan(statsContainer);
        }

        setupStatEditing(vehicleCard, vin) {
            const statsContainer = vehicleCard.querySelector('.vehicle-stats');
            const editBtn = vehicleCard.querySelector('.edit-stats-btn');
            if (!editBtn || !statsContainer || window.isViewOnly()) return;

            let sortableInstance = null;
            let isEditMode = false;

            const toggleEditMode = async () => {
                isEditMode = !isEditMode;
                statsContainer.classList.toggle('edit-mode', isEditMode);
                editBtn.textContent = isEditMode
                    ? (window.i18n ? window.i18n.t('dashboard.done') || 'Done' : 'Done')
                    : (window.i18n ? window.i18n.t('dashboard.edit') : 'Edit');

                if (isEditMode) {
                    Object.keys(ALL_DASHBOARD_STATS).forEach((key) => {
                        const statEl = statsContainer.querySelector(`.stat[data-stat-key="${key}"]`);
                        if (statEl) {
                            statEl.classList.remove('hidden', 'span-two-cols');
                            const isEnabled = window.appConfig?.dashboard_sensors?.[key] !== false;
                            statEl.classList.toggle('disabled', !isEnabled);

                            if (!statEl.querySelector('input[type="checkbox"]')) {
                                const checkbox = document.createElement('input');
                                checkbox.type = 'checkbox';
                                checkbox.checked = isEnabled;
                                checkbox.addEventListener('change', (e) => {
                                    statEl.classList.toggle('disabled', !e.target.checked);
                                    if (!window.appConfig.dashboard_sensors) {
                                        window.appConfig.dashboard_sensors = {};
                                    }
                                    window.appConfig.dashboard_sensors[key] = e.target.checked;
                                });
                                statEl.insertBefore(checkbox, statEl.firstChild);
                            }
                        }
                    });

                    if (typeof Sortable !== 'undefined') {
                        sortableInstance = new Sortable(statsContainer, {
                            animation: 150,
                            ghostClass: 'sortable-ghost'
                        });
                    }
                } else {
                    if (sortableInstance) {
                        sortableInstance.destroy();
                        sortableInstance = null;
                    }

                    const statOrder = Array.from(statsContainer.children).map((s) => s.dataset.statKey);
                    localStorage.setItem(`statOrder-${vin}`, JSON.stringify(statOrder));

                    Object.keys(ALL_DASHBOARD_STATS).forEach((key) => {
                        const statEl = statsContainer.querySelector(`.stat[data-stat-key="${key}"]`);
                        if (statEl) {
                            const checkbox = statEl.querySelector('input[type="checkbox"]');
                            if (checkbox) statEl.removeChild(checkbox);
                        }
                    });

                    this.applyVisibilityAndSpan(statsContainer);

                    try {
                        await window.apiClient.saveConfig({ dashboard_sensors: window.appConfig?.dashboard_sensors || {} });
                    } catch (error) {
                        console.error('Error saving dashboard sensor settings:', error);
                        if (window.showErrorToast) {
                            window.showErrorToast(`Failed to save dashboard sensor settings: ${error.message}`);
                        }
                    }
                }
            };

            editBtn.addEventListener('click', toggleEditMode);
        }

        updateStatusPanel(panel, vehicleStatus) {
            if (!vehicleStatus) return;

            const errorTextEl = panel.querySelector('.lock-status-error');
            if (errorTextEl) {
                if (vehicleStatus.error) {
                    errorTextEl.classList.add('visible');
                    errorTextEl.textContent = window.i18n
                        ? (window.i18n.t('dashboard.status.error_retrieving') || 'Failed to retrieve lock status')
                        : 'Failed to retrieve lock status';
                } else {
                    errorTextEl.classList.remove('visible');
                }
            }

            const spans = panel.querySelectorAll('.status-timestamp span');
            const statusTimestamp = spans.length > 1 ? spans[1] : null;
            if (statusTimestamp) {
                statusTimestamp.textContent = vehicleStatus.last_update_timestamp
                    ? window.safeLocaleString(vehicleStatus.last_update_timestamp, undefined, { timeZone: window.appConfig?.timezone || 'UTC' })
                    : 'N/A';
            }

            const lockStatusText = panel.querySelector('.lock-status-text');
            const openStatusText = panel.querySelector('.open-status-text');
            let isCompletelyLocked = true;
            const openItems = [];

            const updateItem = (key, isClosed, isLocked) => {
                const liElement = panel.querySelector(`li[data-status-key="${key}"]`);
                if (!liElement) return;
                const statusIconElement = liElement.querySelector('.status-icon');
                let statusSymbol = '❔';
                let statusClass = 'unknown';
                if (isClosed === false) {
                    statusSymbol = '●';
                    statusClass = 'open';
                } else if (isClosed === true) {
                    if (isLocked === true) {
                        statusSymbol = '🔒';
                        statusClass = 'locked';
                    } else {
                        statusSymbol = '●';
                        statusClass = 'closed';
                    }
                }
                statusIconElement.textContent = statusSymbol;
                liElement.className = statusClass;
            };

            if (vehicleStatus.doors) {
                Object.values(vehicleStatus.doors).forEach((door) => {
                    if (door.closed === false) openItems.push('door');
                    if (door.locked === false) isCompletelyLocked = false;
                });
                updateItem('doors.front_left', vehicleStatus.doors.front_left?.closed, vehicleStatus.doors.front_left?.locked);
                updateItem('doors.front_right', vehicleStatus.doors.front_right?.closed, vehicleStatus.doors.front_right?.locked);
                updateItem('doors.rear_left', vehicleStatus.doors.rear_left?.closed, vehicleStatus.doors.rear_left?.locked);
                updateItem('doors.rear_right', vehicleStatus.doors.rear_right?.closed, vehicleStatus.doors.rear_right?.locked);
            } else {
                isCompletelyLocked = false;
            }

            if (vehicleStatus.windows) {
                Object.values(vehicleStatus.windows).forEach((win) => {
                    if (win.closed === false) openItems.push('window');
                });
                updateItem('windows.front_left', vehicleStatus.windows.front_left?.closed, null);
                updateItem('windows.front_right', vehicleStatus.windows.front_right?.closed, null);
                updateItem('windows.rear_left', vehicleStatus.windows.rear_left?.closed, null);
                updateItem('windows.rear_right', vehicleStatus.windows.rear_right?.closed, null);
            }

            if (vehicleStatus.trunk_closed === false) openItems.push('trunk');
            if (vehicleStatus.hood_closed === false) openItems.push('hood');
            if (vehicleStatus.trunk_locked === false) isCompletelyLocked = false;
            updateItem('trunk', vehicleStatus.trunk_closed, vehicleStatus.trunk_locked);
            updateItem('hood', vehicleStatus.hood_closed, null);

            if (lockStatusText) {
                if (isCompletelyLocked) {
                    lockStatusText.textContent = window.i18n ? `(${window.i18n.t('dashboard.status.locked')})` : '(Locked)';
                    lockStatusText.className = 'lock-status-text locked';
                } else {
                    lockStatusText.textContent = window.i18n ? `(${window.i18n.t('dashboard.status.unlocked')})` : '(Unlocked)';
                    lockStatusText.className = 'lock-status-text unlocked';
                }
            }

            if (openStatusText) {
                const uniqueOpenItems = [...new Set(openItems)];
                if (uniqueOpenItems.length > 0) {
                    const message = uniqueOpenItems.map((item) => `${item.charAt(0).toUpperCase() + item.slice(1)}(s)`).join(' & ') + ' open';
                    openStatusText.textContent = window.i18n ? `${window.i18n.t('dashboard.status.warning')}: ${message}` : `Warning: ${message}`;
                } else {
                    openStatusText.textContent = '';
                }
            }
        }
    }

    window.dashboardStats = new DashboardStats();
})();
