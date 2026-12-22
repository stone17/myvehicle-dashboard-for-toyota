(function () {
    const MAP_FILTERS_STORAGE_KEY = 'vehicle_map_filters';
    const getStorageItem = (key, fallbackKey) => localStorage.getItem(key) || localStorage.getItem(fallbackKey);

    class TripsMapController {
        constructor(options = {}) {
            this.onAreaFilterChanged = options.onAreaFilterChanged || (() => {});
            this.getAllTrips = options.getAllTrips || (() => []);
            this.getDisplayedTrips = options.getDisplayedTrips || (() => []);

            this.mapPanel = document.getElementById('map-panel');
            this.mapPanelTitle = document.getElementById('map-panel-title');
            this.mapTripStats = document.getElementById('map-trip-stats');
            this.closeMapPanelBtn = document.getElementById('close-map-panel-btn');
            this.prevTripBtn = document.getElementById('prev-trip-btn');
            this.nextTripBtn = document.getElementById('next-trip-btn');

            this.heatmapTitle = document.getElementById('heatmap-title');
            this.heatmapOverlay = document.getElementById('heatmap-overlay');
            this.heatmapMapContainer = document.getElementById('heatmap-map');
            this.closeHeatmapBtn = document.getElementById('close-heatmap-btn');
            this.heatmapLoading = document.getElementById('heatmap-loading');

            this.map = null;
            this.heatmapMap = null;
            this.heatLayer = null;
            this.currentMapLayers = [];
            this.drawControl = null;
            this.drawnItems = null;
            this.areaFilterMode = null;
            this.routeRequestId = 0;
            this.currentTripContext = { tripId: null, rowIndex: -1 };
            this.activeFilters = {
                area: { bounds: null, layer: null },
                start: { bounds: null, layer: null },
                end: { bounds: null, layer: null }
            };
        }

        isMobile() {
            return this.overlayQuery.matches;
        }

        init() {
            this.overlayQuery = window.matchMedia('(max-width: 1024px)');
            this.overlayQuery.addEventListener('change', () => {
                if (!this.mapPanel || !this.mapPanel.classList.contains('visible')) return;
                this.mapPanel.classList.toggle('is-overlay', this.isMobile());
                setTimeout(() => this.map?.invalidateSize(), 50);
            });

            this.map = window.mapUtils.createLayeredMap('map', [55.7, 13.2], 9);
            this.layerToggles = new window.TripMapLayerToggles(this.map);
            this.drawnItems = new L.FeatureGroup();
            this.map.addLayer(this.drawnItems);
            this.drawControl = new L.Control.Draw({
                draw: {
                    polygon: false,
                    polyline: false,
                    circle: false,
                    marker: false,
                    circlemarker: false,
                    rectangle: { shapeOptions: { color: '#00529b' } }
                },
                edit: { featureGroup: this.drawnItems, remove: false, edit: false }
            });
            this.map.addControl(this.drawControl);

            this.map.on(L.Draw.Event.CREATED, (e) => {
                const layer = e.layer;
                const bounds = layer.getBounds();

                if (this.areaFilterMode === 'area') {
                    if (this.activeFilters.area.layer) this.drawnItems.removeLayer(this.activeFilters.area.layer);
                    this.activeFilters.area = { bounds, layer };
                } else if (this.areaFilterMode === 'start') {
                    if (this.activeFilters.start.layer) this.drawnItems.removeLayer(this.activeFilters.start.layer);
                    this.activeFilters.start = { bounds, layer };
                } else if (this.areaFilterMode === 'end') {
                    if (this.activeFilters.end.layer) this.drawnItems.removeLayer(this.activeFilters.end.layer);
                    this.activeFilters.end = { bounds, layer };
                }
                this.drawnItems.addLayer(layer);
                this.onAreaFilterChanged();
            });

            if (this.closeMapPanelBtn) {
                this.closeMapPanelBtn.addEventListener('click', () => this.closeMap());
            }
            if (this.prevTripBtn) {
                this.prevTripBtn.addEventListener('click', () => {
                    const displayed = this.getDisplayedTrips();
                    const newIndex = this.currentTripContext.rowIndex - 1;
                    if (newIndex >= 0) this.showTripOnMap(displayed[newIndex], newIndex);
                });
            }
            if (this.nextTripBtn) {
                this.nextTripBtn.addEventListener('click', () => {
                    const displayed = this.getDisplayedTrips();
                    const newIndex = this.currentTripContext.rowIndex + 1;
                    if (newIndex < displayed.length) this.showTripOnMap(displayed[newIndex], newIndex);
                });
            }
            if (this.closeHeatmapBtn) {
                this.closeHeatmapBtn.addEventListener('click', () => this.closeHeatmap());
            }
        }

        initHeatmapMap() {
            if (this.heatmapMap) return;
            this.heatmapMap = window.mapUtils.createLayeredMap(this.heatmapMapContainer, [55.7, 13.2], 9);
        }

        removeHeatLayer() {
            if (this.heatLayer && this.heatmapMap) {
                this.heatmapMap.removeLayer(this.heatLayer);
            }
            this.heatLayer = null;
        }

        closeHeatmap() {
            // Invalidate any in-flight request and drop the heat layer: leaflet.heat
            // redraws on resize/zoom, and on a hidden (0x0) map its canvas has zero
            // width, which makes getImageData throw.
            this.heatmapRequestId = (this.heatmapRequestId || 0) + 1;
            this.removeHeatLayer();
            this.heatmapOverlay.classList.remove('visible');
            if (this.heatmapLoading) this.heatmapLoading.classList.remove('visible');
        }

        isHeatmapMapRenderable() {
            if (!this.heatmapOverlay.classList.contains('visible')) return false;
            // The map caches its size; while the overlay was hidden a window resize
            // may have recorded 0x0, so re-measure before drawing on it.
            this.heatmapMap.invalidateSize(false);
            const size = this.heatmapMap.getSize();
            return size.x > 0 && size.y > 0;
        }

        clearMap() {
            if (!this.map) return;
            this.currentMapLayers.forEach((layer) => this.map.removeLayer(layer));
            this.currentMapLayers = [];
            this.layerToggles?.clear();
            this.map.closePopup();
        }

        closeMap() {
            this.routeRequestId += 1;
            if (!this.mapPanel) return;
            this.mapPanel.classList.remove('visible', 'is-overlay');
        }

        fitMapToBoundsOfAllTrips() {
            const trips = this.getAllTrips();
            if (!trips || trips.length === 0) {
                this.map.setView([55.7, 13.2], 9);
                return;
            }
            const bounds = L.latLngBounds();
            trips.forEach((trip) => {
                if (window.hasCoordinates(trip.start_lat, trip.start_lon)) bounds.extend([trip.start_lat, trip.start_lon]);
                if (window.hasCoordinates(trip.end_lat, trip.end_lon)) bounds.extend([trip.end_lat, trip.end_lon]);
            });
            if (bounds.isValid()) {
                this.map.fitBounds(bounds.pad(0.1));
            } else {
                this.map.setView([55.7, 13.2], 9);
            }
        }

        saveFiltersToStorage() {
            const serializableFilters = {
                area: this.activeFilters.area.bounds ? this.activeFilters.area.bounds.toBBoxString() : null,
                start: this.activeFilters.start.bounds ? this.activeFilters.start.bounds.toBBoxString() : null,
                end: this.activeFilters.end.bounds ? this.activeFilters.end.bounds.toBBoxString() : null
            };
            localStorage.setItem(MAP_FILTERS_STORAGE_KEY, JSON.stringify(serializableFilters));
        }

        loadFiltersFromStorage() {
            const raw = getStorageItem(MAP_FILTERS_STORAGE_KEY, 'mytoyota_map_filters');
            if (!raw) return;
            let savedFilters = null;
            try {
                savedFilters = JSON.parse(raw);
            } catch (error) {
                console.error('Failed to parse saved map filters:', error);
                localStorage.removeItem(MAP_FILTERS_STORAGE_KEY);
                return;
            }
            if (!savedFilters) return;

            this.drawnItems.clearLayers();
            this.activeFilters = {
                area: { bounds: null, layer: null },
                start: { bounds: null, layer: null },
                end: { bounds: null, layer: null }
            };

            const createFilterFromBBox = (bboxString, color) => {
                if (!bboxString) return null;
                const coords = bboxString.split(',').map(Number);
                const southWest = [coords[1], coords[0]];
                const northEast = [coords[3], coords[2]];
                const bounds = L.latLngBounds([southWest, northEast]);
                const layer = L.rectangle(bounds, { color, weight: 1 });
                return { bounds, layer };
            };

            const areaFilter = createFilterFromBBox(savedFilters.area, '#5bc0de');
            if (areaFilter) {
                this.activeFilters.area = areaFilter;
                this.drawnItems.addLayer(areaFilter.layer);
            }
            const startFilter = createFilterFromBBox(savedFilters.start, '#5cb85c');
            if (startFilter) {
                this.activeFilters.start = startFilter;
                this.drawnItems.addLayer(startFilter.layer);
            }
            const endFilter = createFilterFromBBox(savedFilters.end, '#337ab7');
            if (endFilter) {
                this.activeFilters.end = endFilter;
                this.drawnItems.addLayer(endFilter.layer);
            }
        }

        startAreaDrawing(mode) {
            this.areaFilterMode = mode;
            if (mode === 'area') {
                this.activeFilters.start = { bounds: null, layer: null };
                this.activeFilters.end = { bounds: null, layer: null };
                this.drawnItems.clearLayers();
            } else if (mode === 'start') {
                if (this.activeFilters.area.layer) this.drawnItems.removeLayer(this.activeFilters.area.layer);
                this.activeFilters.area = { bounds: null, layer: null };
                if (this.activeFilters.start.layer) this.drawnItems.removeLayer(this.activeFilters.start.layer);
            } else if (mode === 'end') {
                if (this.activeFilters.area.layer) this.drawnItems.removeLayer(this.activeFilters.area.layer);
                this.activeFilters.area = { bounds: null, layer: null };
                if (this.activeFilters.end.layer) this.drawnItems.removeLayer(this.activeFilters.end.layer);
            }

            if (!this.mapPanel.classList.contains('visible')) {
                this.routeRequestId += 1;
                this.clearMap();
                this.mapPanelTitle.textContent = 'Select Area on Map';
                this.mapTripStats.replaceChildren();
                this.mapPanel.classList.toggle('is-overlay', this.isMobile());
                this.mapPanel.classList.add('visible');
                setTimeout(() => {
                    this.map.invalidateSize();
                    this.fitMapToBoundsOfAllTrips();
                }, 50);
            }
            new L.Draw.Rectangle(this.map, this.drawControl.options.draw.rectangle).enable();
        }

        clearAreaFilters() {
            this.activeFilters = {
                area: { bounds: null, layer: null },
                start: { bounds: null, layer: null },
                end: { bounds: null, layer: null }
            };
            if (this.drawnItems) this.drawnItems.clearLayers();
        }

        hasAnyAreaFilter() {
            return Boolean(
                this.activeFilters.area.bounds ||
                this.activeFilters.start.bounds ||
                this.activeFilters.end.bounds
            );
        }

        getActiveAreaLabels() {
            const labels = [];
            if (this.activeFilters.area.bounds) labels.push('Area (Start/End)');
            if (this.activeFilters.start.bounds) labels.push('Start Area');
            if (this.activeFilters.end.bounds) labels.push('End Area');
            return labels;
        }

        filterTripsByBounds(trips) {
            let filtered = trips;
            if (this.activeFilters.area.bounds) {
                filtered = filtered.filter((trip) =>
                    (window.hasCoordinates(trip.start_lat, trip.start_lon) && this.activeFilters.area.bounds.contains([trip.start_lat, trip.start_lon])) ||
                    (window.hasCoordinates(trip.end_lat, trip.end_lon) && this.activeFilters.area.bounds.contains([trip.end_lat, trip.end_lon]))
                );
            }
            if (this.activeFilters.start.bounds) {
                filtered = filtered.filter((trip) =>
                    window.hasCoordinates(trip.start_lat, trip.start_lon) && this.activeFilters.start.bounds.contains([trip.start_lat, trip.start_lon])
                );
            }
            if (this.activeFilters.end.bounds) {
                filtered = filtered.filter((trip) =>
                    window.hasCoordinates(trip.end_lat, trip.end_lon) && this.activeFilters.end.bounds.contains([trip.end_lat, trip.end_lon])
                );
            }
            return filtered;
        }

        appendBoundsQueryParams(params) {
            const formatBounds = (b) => `${b.getSouth()},${b.getWest()},${b.getNorth()},${b.getEast()}`;
            if (this.activeFilters.area.bounds) {
                params.set('area_bounds', formatBounds(this.activeFilters.area.bounds));
            }
            if (this.activeFilters.start.bounds) {
                params.set('start_bounds', formatBounds(this.activeFilters.start.bounds));
            }
            if (this.activeFilters.end.bounds) {
                params.set('end_bounds', formatBounds(this.activeFilters.end.bounds));
            }
        }

        plotGpsRoute(routePoints, behaviourEvents) {
            this.clearMap();
            const validPoints = (routePoints || []).filter((p) => p && window.hasCoordinates(p.lat, p.lon));
            if (validPoints.length === 0) return;
            const { startIcon, endIcon } = window.mapUtils.getMarkerIcons();
            const latLngs = validPoints.map((p) => [p.lat, p.lon]);
            const polyline = L.polyline(latLngs, { color: '#00529b', weight: 5 }).addTo(this.map);
            this.currentMapLayers.push(polyline);
            const startMarker = L.marker(latLngs[0], { icon: startIcon }).addTo(this.map).bindPopup('<b>Start of Trip</b>');
            this.currentMapLayers.push(startMarker);
            const endMarker = L.marker(latLngs[latLngs.length - 1], { icon: endIcon }).addTo(this.map).bindPopup('<b>End of Trip</b>');
            this.currentMapLayers.push(endMarker);
            this.layerToggles.setTripData(routePoints, behaviourEvents);
            this.map.fitBounds(polyline.getBounds().pad(0.1));
        }

        plotEstimatedRoute(startLat, startLon, endLat, endLon, behaviourEvents) {
            this.clearMap();
            this.layerToggles.setTripData(null, behaviourEvents);
            if (!window.hasCoordinates(startLat, startLon) || !window.hasCoordinates(endLat, endLon)) return;
            const { startIcon, endIcon } = window.mapUtils.getMarkerIcons();
            const startLatLng = [startLat, startLon];
            const endLatLng = [endLat, endLon];
            const polyline = L.polyline([startLatLng, endLatLng], { color: '#d9534f', weight: 3, dashArray: '10, 10' }).addTo(this.map);
            this.currentMapLayers.push(polyline);
            const startMarker = L.marker(startLatLng, { icon: startIcon }).addTo(this.map).bindPopup('<b>Trip Start</b><br>(Estimated Route)');
            this.currentMapLayers.push(startMarker);
            const endMarker = L.marker(endLatLng, { icon: endIcon }).addTo(this.map).bindPopup('<b>Trip End</b><br>(Estimated Route)');
            this.currentMapLayers.push(endMarker);
            this.layerToggles.restack();
            const bounds = L.latLngBounds([startLatLng, endLatLng]);
            (behaviourEvents || []).forEach((ev) => {
                if (ev && window.hasCoordinates(ev.lat, ev.lon)) bounds.extend([ev.lat, ev.lon]);
            });
            this.map.fitBounds(bounds, { padding: [50, 50] });
        }

        updateNavButtonsState() {
            const displayed = this.getDisplayedTrips();
            if (this.prevTripBtn) this.prevTripBtn.disabled = this.currentTripContext.rowIndex <= 0;
            if (this.nextTripBtn) this.nextTripBtn.disabled = this.currentTripContext.rowIndex >= displayed.length - 1;
        }

        async showTripOnMap(trip, rowIndex) {
            if (!trip) return;
            this.currentTripContext = { tripId: trip.id, rowIndex };

            const { isImperial, isUk } = window.unitFormatter.getUnitSystemInfo();
            const distance = isImperial ? (trip.distance_mi || 0) : (trip.distance_km || 0);
            const consumption = isImperial
                ? ((isUk ? trip.mpg_uk : trip.mpg) || 0)
                : (trip.fuel_consumption_l_100km || 0);
            const evRatio = (trip.distance_km > 0 && trip.ev_distance_km)
                ? (trip.ev_distance_km / trip.distance_km) * 100
                : 0;
            const duration = window.unitFormatter.formatDurationHms(trip.duration_seconds || 0);
            const dateStr = window.safeLocaleDateString(trip.start_timestamp, undefined, { timeZone: window.appConfig?.timezone || 'UTC' });

            const distText = `${distance.toFixed(1)} ${isImperial ? 'mi' : 'km'}`;
            const consText = `${consumption.toFixed(1)} ${isImperial ? 'mpg' : 'L/100km'}`;

            const titleStats = document.createElement('span');
            titleStats.className = 'map-title-stats';
            titleStats.textContent = `(${distText} | ${duration} | ${consText})`;
            this.mapPanelTitle.replaceChildren(document.createTextNode(`Trip on ${dateStr} `), titleStats);

            const statItems = [
                ['Time', duration],
                ['Dist', distText],
                ['EV', `${evRatio.toFixed(0)}%`],
                ['Fuel', consText],
            ];
            this.mapTripStats.replaceChildren(...statItems.map(([label, value]) => {
                const item = document.createElement('div');
                const labelEl = document.createElement('span');
                labelEl.textContent = `${label}:`;
                const valueEl = document.createElement('strong');
                valueEl.textContent = value;
                item.append(labelEl, ' ', valueEl);
                return item;
            }));
            this.mapPanel.classList.toggle('is-overlay', this.isMobile());

            this.mapPanel.classList.add('visible');
            this.updateNavButtonsState();
            this.clearMap();

            const requestId = ++this.routeRequestId;
            const loadingPopup = L.popup().setLatLng(this.map.getCenter()).setContent('Loading route...').openOn(this.map);
            setTimeout(async () => {
                if (requestId !== this.routeRequestId) return;
                this.map.invalidateSize();
                try {
                    const data = await window.apiClient.getJson(`/api/trips/${trip.id}/route`);
                    if (requestId !== this.routeRequestId) return;
                    this.map.closePopup(loadingPopup);
                    if (data.route && data.route.some((p) => p && window.hasCoordinates(p.lat, p.lon))) {
                        this.plotGpsRoute(data.route, data.behaviours);
                    } else {
                        this.plotEstimatedRoute(trip.start_lat, trip.start_lon, trip.end_lat, trip.end_lon, data.behaviours);
                    }
                } catch (error) {
                    if (requestId !== this.routeRequestId) return;
                    this.map.closePopup(loadingPopup);
                    console.error(`Error loading trip route: ${error.message}`);
                    this.plotEstimatedRoute(trip.start_lat, trip.start_lon, trip.end_lat, trip.end_lon);
                }
            }, 50);
        }

        async showBulkHeatmap(vin, filterParams) {
            const displayed = this.getDisplayedTrips();
            if (!displayed || displayed.length === 0) {
                if (window.showErrorToast) window.showErrorToast('No trips to display in the heatmap.');
                return;
            }

            const requestId = (this.heatmapRequestId || 0) + 1;
            this.heatmapRequestId = requestId;

            this.heatmapOverlay.classList.add('visible');
            this.initHeatmapMap();
            this.removeHeatLayer();
            this.heatmapMap.invalidateSize(false);

            const originalTitle = 'Trips Heatmap';
            this.heatmapTitle.textContent = 'Loading heatmap points...';
            if (this.heatmapLoading) this.heatmapLoading.classList.add('visible');

            const queryParams = new URLSearchParams(filterParams);
            this.appendBoundsQueryParams(queryParams);
            const queryStr = queryParams.toString();
            const url = `/api/vehicles/${encodeURIComponent(vin)}/heatmap${queryStr ? `?${queryStr}` : ''}`;

            try {
                const allPoints = await window.apiClient.getJson(url);
                // Overlay closed or a newer request started while we were loading.
                if (requestId !== this.heatmapRequestId) return;

                if (!Array.isArray(allPoints) || allPoints.length === 0) {
                    if (window.showErrorToast) {
                        window.showErrorToast('None of the selected trips contain detailed route data for a heatmap.');
                    }
                    return;
                }

                if (!this.isHeatmapMapRenderable()) return;

                const bounds = L.latLngBounds(allPoints);
                if (bounds.isValid()) {
                    this.heatmapMap.fitBounds(bounds.pad(0.1), { animate: false });
                } else {
                    this.heatmapMap.setView([55.7, 13.2], 9, { animate: false });
                }
                this.heatLayer = L.heatLayer(allPoints, { radius: 20, blur: 15, maxZoom: 18 }).addTo(this.heatmapMap);
            } catch (error) {
                if (requestId !== this.heatmapRequestId) return;
                console.error('Error generating bulk heatmap:', error);
                if (window.showErrorToast) {
                    window.showErrorToast(`Failed to generate heatmap: ${error.message}`);
                }
            } finally {
                if (requestId === this.heatmapRequestId) {
                    this.heatmapTitle.textContent = originalTitle;
                    if (this.heatmapLoading) this.heatmapLoading.classList.remove('visible');
                }
            }
        }
    }

    window.TripsMapController = TripsMapController;
})();
