class VehicleSelector {
    buildAggregatedVehicle(vehicles) {
        const aggregated = {
            vin: 'all',
            alias: 'All Cars',
            model_name: 'Aggregated Data',
            dashboard: {
                odometer: vehicles.reduce((sum, v) => sum + (v.dashboard?.odometer || 0), 0),
                total_range: vehicles.reduce((sum, v) => sum + (v.dashboard?.total_range || 0), 0),
                fuel_level: null,
                battery_level: null,
                battery_range: vehicles.reduce((sum, v) => sum + (v.dashboard?.battery_range || 0), 0),
                battery_range_with_ac: vehicles.reduce((sum, v) => sum + (v.dashboard?.battery_range_with_ac || 0), 0),
            },
            statistics: {
                overall: {
                    total_distance: vehicles.reduce((sum, v) => sum + (v.statistics?.overall?.total_distance || 0), 0),
                    total_ev_distance_km: vehicles.reduce((sum, v) => sum + (v.statistics?.overall?.total_ev_distance_km || 0), 0),
                    total_fuel_l: vehicles.reduce((sum, v) => sum + (v.statistics?.overall?.total_fuel_l || 0), 0),
                    total_duration_seconds: vehicles.reduce((sum, v) => sum + (v.statistics?.overall?.total_duration_seconds || 0), 0),
                    total_highway_distance_km: vehicles.reduce((sum, v) => sum + (v.statistics?.overall?.total_highway_distance_km || 0), 0),
                    overall_max_speed_kmh: Math.max(0, ...vehicles.map((v) => v.statistics?.overall?.overall_max_speed_kmh || 0)),
                    countries: [...new Set(vehicles.flatMap((v) => (v.statistics?.overall?.countries || '').split(', ')))]
                        .filter((c) => c && c !== 'N/A')
                        .join(', '),
                },
                daily: {
                    distance: vehicles.reduce((sum, v) => sum + (v.statistics?.daily?.distance || 0), 0),
                },
            },
            notifications: vehicles
                .flatMap((v) => v.notifications || [])
                .sort((a, b) => new Date(b.date) - new Date(a.date)),
            service_history: vehicles
                .flatMap((v) => v.service_history || [])
                .sort((a, b) => new Date(b.service_date) - new Date(a.service_date)),
            status: null,
            last_updated: vehicles[0]?.last_updated || 'Never',
        };

        const totDist = aggregated.statistics.overall.total_distance;
        if (totDist > 0) {
            aggregated.statistics.overall.ev_ratio_percent = Math.round(
                (aggregated.statistics.overall.total_ev_distance_km / totDist) * 100
            );
            aggregated.statistics.overall.highway_ratio_percent = Math.round(
                (aggregated.statistics.overall.total_highway_distance_km / totDist) * 100
            );
            aggregated.statistics.overall.fuel_consumption_l_100km =
                (aggregated.statistics.overall.total_fuel_l / totDist) * 100;
        }
        return aggregated;
    }

    resolveSelectedVehicle(vehicles) {
        if (!vehicles || vehicles.length === 0) return null;
        const savedVin = localStorage.getItem('selected_vin');
        if (savedVin === 'all' && vehicles.length > 1) {
            return this.buildAggregatedVehicle(vehicles);
        }
        const match = vehicles.find((v) => v.vin === savedVin);
        if (match) return match;
        localStorage.setItem('selected_vin', vehicles[0].vin);
        return vehicles[0];
    }

    populateSelect(selectEl, vehicles, options = {}) {
        const {
            containerEl = null,
            allCarsFirst = false,
            onChange = null,
        } = options;

        if (!selectEl) return null;
        selectEl.innerHTML = '';

        const visibilityTarget = containerEl || selectEl;
        if (!vehicles || vehicles.length <= 1) {
            visibilityTarget.classList.add('hidden');
            if (vehicles && vehicles.length === 1) {
                selectEl.appendChild(new Option(`${vehicles[0].alias} (${vehicles[0].vin})`, vehicles[0].vin));
                localStorage.setItem('selected_vin', vehicles[0].vin);
                selectEl.value = vehicles[0].vin;
            }
            return selectEl;
        }

        visibilityTarget.classList.remove('hidden');
        if (allCarsFirst) {
            selectEl.appendChild(new Option('All Cars', 'all'));
        }
        vehicles.forEach((v) => {
            selectEl.appendChild(new Option(`${v.alias} (${v.vin})`, v.vin));
        });
        if (!allCarsFirst) {
            selectEl.appendChild(new Option('All Cars', 'all'));
        }

        const savedVin = localStorage.getItem('selected_vin');
        if (savedVin && (savedVin === 'all' || vehicles.some((v) => v.vin === savedVin))) {
            selectEl.value = savedVin;
        } else {
            localStorage.setItem('selected_vin', vehicles[0].vin);
            selectEl.value = vehicles[0].vin;
        }

        if (onChange) {
            selectEl.onchange = (event) => {
                const chosenVin = event.target.value;
                localStorage.setItem('selected_vin', chosenVin);
                const selectedObj = chosenVin === 'all'
                    ? this.buildAggregatedVehicle(vehicles)
                    : vehicles.find((v) => v.vin === chosenVin);
                onChange(chosenVin, selectedObj);
            };
        }

        return selectEl;
    }
}

window.vehicleSelector = new VehicleSelector();
