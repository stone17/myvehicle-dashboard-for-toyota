class GeocoderTester {
    constructor() {
        this.mapContainer = document.getElementById('geocoding-map');
        this.testTripSelect = document.getElementById('test-trip-select');
        this.testGeocodeBtn = document.getElementById('test-geocode-btn');
        this.geocodingTestResult = document.getElementById('geocoding-test-result');
        this.geocodingProviderSelect = document.getElementById('geocoding-provider');

        this.geocodingMap = null;
        this.startMarker = null;
        this.endMarker = null;
        this.routeLine = null;
        this.loadRequestId = 0;
    }

    init() {
        if (this.mapContainer) {
            this.geocodingMap = L.map('geocoding-map').setView([52.52, 13.405], 13);
            window.mapUtils.addOsmTileLayer(this.geocodingMap);
        }

        if (this.testGeocodeBtn) {
            this.testGeocodeBtn.addEventListener('click', () => this.runGeocodeTest());
        }

        if (this.testTripSelect) {
            this.testTripSelect.addEventListener('change', (event) => this.selectTrip(event.target.value));
        }

        window.addEventListener('databaseReplaced', () => this.loadRecentTrips());
        this.loadRecentTrips();
    }

    clearMapLayers() {
        if (!this.geocodingMap) return;
        if (this.startMarker) {
            this.geocodingMap.removeLayer(this.startMarker);
            this.startMarker = null;
        }
        if (this.endMarker) {
            this.geocodingMap.removeLayer(this.endMarker);
            this.endMarker = null;
        }
        if (this.routeLine) {
            this.geocodingMap.removeLayer(this.routeLine);
            this.routeLine = null;
        }
    }

    updateMapWithCoords(startLat, startLon, endLat, endLon) {
        if (!this.geocodingMap) return;
        this.clearMapLayers();

        const bounds = [];
        if (window.hasCoordinates(startLat, startLon)) {
            this.startMarker = L.marker([startLat, startLon]).addTo(this.geocodingMap);
            this.startMarker.bindTooltip('Start');
            bounds.push([startLat, startLon]);
        }
        if (window.hasCoordinates(endLat, endLon)) {
            this.endMarker = L.marker([endLat, endLon]).addTo(this.geocodingMap);
            this.endMarker.bindTooltip('End');
            bounds.push([endLat, endLon]);
        }
        if (bounds.length === 2) {
            this.routeLine = L.polyline(bounds, {
                color: '#3388ff',
                weight: 3,
                dashArray: '5, 5',
            }).addTo(this.geocodingMap);
        }
        if (bounds.length > 0) {
            this.geocodingMap.fitBounds(L.latLngBounds(bounds).pad(0.2), { maxZoom: 15 });
        }
    }

    selectTrip(value) {
        const startLatEl = document.getElementById('test-start-lat');
        const startLonEl = document.getElementById('test-start-lon');
        const endLatEl = document.getElementById('test-end-lat');
        const endLonEl = document.getElementById('test-end-lon');

        if (!value) {
            if (startLatEl) startLatEl.value = '';
            if (startLonEl) startLonEl.value = '';
            if (endLatEl) endLatEl.value = '';
            if (endLonEl) endLonEl.value = '';
            this.clearMapLayers();
            return;
        }

        try {
            const coords = JSON.parse(value);
            if (startLatEl) startLatEl.value = coords.start_lat ?? '';
            if (startLonEl) startLonEl.value = coords.start_lon ?? '';
            if (endLatEl) endLatEl.value = coords.end_lat ?? '';
            if (endLonEl) endLonEl.value = coords.end_lon ?? '';
            this.updateMapWithCoords(
                coords.start_lat,
                coords.start_lon,
                coords.end_lat,
                coords.end_lon
            );
        } catch (err) {
            console.error('Failed to parse selected trip coordinates:', err);
        }
    }

    async loadRecentTrips() {
        if (!this.testTripSelect) return;
        const requestId = ++this.loadRequestId;
        const hadSelectedTrip = Boolean(this.testTripSelect.value);
        // Keep only the initial manual-entry option so reloads replace previous trips cleanly.
        while (this.testTripSelect.options.length > 1) {
            this.testTripSelect.remove(1);
        }
        this.testTripSelect.value = '';
        if (hadSelectedTrip) this.selectTrip('');

        try {
            const vehicles = await window.apiClient.getJson('/api/vehicles');
            if (requestId !== this.loadRequestId || !vehicles || vehicles.length === 0) return;

            const vin = vehicles[0].vin;
            const trips = await window.apiClient.getJson(`/api/trips?vin=${encodeURIComponent(vin)}`);
            if (requestId !== this.loadRequestId) return;

            trips.slice(0, 20).forEach((trip) => {
                const option = document.createElement('option');
                option.value = JSON.stringify({
                    start_lat: trip.start_lat,
                    start_lon: trip.start_lon,
                    end_lat: trip.end_lat,
                    end_lon: trip.end_lon,
                });
                const tz = document.getElementById('timezone')?.value || 'UTC';
                const date = window.safeLocaleString(trip.start_timestamp, undefined, { timeZone: tz });
                const dist = typeof trip.distance_km === 'number' ? trip.distance_km.toFixed(1) : '0.0';
                option.textContent = `${date} - ${dist} km`;
                this.testTripSelect.appendChild(option);
            });
        } catch (err) {
            console.error('Failed to load trips for geocoder testing:', err);
        }
    }

    async runGeocodeTest() {
        const startLat = document.getElementById('test-start-lat')?.value || '';
        const startLon = document.getElementById('test-start-lon')?.value || '';
        const endLat = document.getElementById('test-end-lat')?.value || '';
        const endLon = document.getElementById('test-end-lon')?.value || '';

        const hasStart = window.hasCoordinates(startLat, startLon);
        const hasEnd = window.hasCoordinates(endLat, endLon);
        if (!hasStart && !hasEnd) {
            window.showStatusMessage(
                this.geocodingTestResult,
                'Please provide at least one set of coordinates.',
                'error',
                0
            );
            return;
        }

        const provider = this.geocodingProviderSelect ? this.geocodingProviderSelect.value : 'nominatim';
        const opencageKey = document.getElementById('opencage-api-key')?.value || '';
        const googleMapsKey = document.getElementById('google-maps-api-key')?.value || '';

        window.showStatusMessage(this.geocodingTestResult, 'Testing geocoder...', 'info', 0);
        if (this.testGeocodeBtn) this.testGeocodeBtn.disabled = true;

        this.updateMapWithCoords(startLat, startLon, endLat, endLon);

        const requestBase = {
            provider,
            opencage_api_key: opencageKey,
            google_maps_api_key: googleMapsKey,
        };
        const points = [
            { label: 'Start', enabled: hasStart, lat: startLat, lon: startLon, marker: this.startMarker },
            { label: 'End', enabled: hasEnd, lat: endLat, lon: endLon, marker: this.endMarker },
        ];

        try {
            const resultNodes = [];
            for (const point of points.filter((p) => p.enabled)) {
                const line = document.createElement('div');
                const strong = document.createElement('strong');
                line.appendChild(strong);
                try {
                    const data = await window.apiClient.postJson('/api/geocoding/test', {
                        ...requestBase,
                        lat: parseFloat(point.lat),
                        lon: parseFloat(point.lon),
                    });
                    strong.textContent = `${point.label}: `;
                    line.appendChild(document.createTextNode(data.address ?? ''));
                    if (point.marker) {
                        const popup = document.createElement('div');
                        popup.textContent = `${point.label} Result: ${data.address ?? ''}`;
                        point.marker.bindPopup(popup).openPopup();
                    }
                } catch (pointErr) {
                    console.error(`${point.label} coordinate geocoding test failed:`, pointErr);
                    strong.textContent = `${point.label} Error: `;
                    line.appendChild(document.createTextNode(pointErr.message));
                }
                resultNodes.push(line);
            }

            if (this.geocodingTestResult) {
                if (this.geocodingTestResult.timeoutId) {
                    clearTimeout(this.geocodingTestResult.timeoutId);
                    this.geocodingTestResult.timeoutId = null;
                }
                this.geocodingTestResult.replaceChildren(...resultNodes);
                this.geocodingTestResult.className = 'status-message success visible';
            }
        } catch (err) {
            console.error('Geocoder test failed:', err);
            window.showStatusMessage(this.geocodingTestResult, `Error: ${err.message}`, 'error', 0);
        } finally {
            if (this.testGeocodeBtn) this.testGeocodeBtn.disabled = false;
        }
    }
}

window.GeocoderTester = GeocoderTester;
