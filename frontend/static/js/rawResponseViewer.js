class RawResponseViewer {
    constructor() {
        this.rawViewerPanel = document.getElementById('raw-viewer-panel');
        this.rawPollSelector = document.getElementById('raw-poll-selector');
        this.refreshRawBtn = document.getElementById('refresh-raw-btn');
        this.downloadPollLink = document.getElementById('download-poll-link');
        this.rawFilesContainer = document.getElementById('raw-files-container');
        this.rawFilesDescriptor = document.getElementById('raw-files-descriptor');
        this.rawContent = document.getElementById('raw-response-content');
        this.tripsSummaryPanel = document.getElementById('trips-summary-panel');
        this.tripsSummaryBody = document.getElementById('trips-summary-body');
        this.showAllMapBtn = document.getElementById('show-all-map-btn');
        this.mapModal = document.getElementById('map-modal');
        this.closeMapModalBtn = document.getElementById('close-map-modal');

        this.allPolls = [];
        this.modalMap = null;
        this.mapLayers = [];
        this.cachedDateFormatter = null;
        this.cachedFormatterTz = null;
    }

    init() {
        this.initMapModal();

        if (this.rawPollSelector) {
            this.rawPollSelector.addEventListener('change', () => this.onPollSelected());
        }
        if (this.refreshRawBtn) {
            this.refreshRawBtn.addEventListener('click', async () => {
                await this.fetchRawPollsList();
                if (this.rawPollSelector && this.rawPollSelector.value) {
                    this.onPollSelected();
                }
            });
        }
    }

    setVisible(isVisible) {
        if (!this.rawViewerPanel) return;
        this.rawViewerPanel.classList.toggle('hidden', !isVisible);
        if (isVisible) {
            this.fetchRawPollsList();
        }
    }

    formatTZDate(dateObj) {
        const tz = window.appConfig?.timezone || 'UTC';
        try {
            if (!this.cachedDateFormatter || this.cachedFormatterTz !== tz) {
                this.cachedDateFormatter = new Intl.DateTimeFormat('en-GB', {
                    timeZone: tz,
                    year: '2-digit',
                    month: '2-digit',
                    day: '2-digit',
                    hour: '2-digit',
                    minute: '2-digit',
                    hour12: false,
                });
                this.cachedFormatterTz = tz;
            }
            const parts = this.cachedDateFormatter.formatToParts(dateObj);
            const partMap = {};
            parts.forEach((part) => {
                partMap[part.type] = part.value;
            });
            return `${partMap.year}/${partMap.month}/${partMap.day}-${partMap.hour}:${partMap.minute}`;
        } catch (err) {
            console.warn(`Invalid timezone '${tz}' in formatTZDate, using local fallback:`, err);
            const yy = String(dateObj.getFullYear()).slice(2);
            const mm = String(dateObj.getMonth() + 1).padStart(2, '0');
            const dd = String(dateObj.getDate()).padStart(2, '0');
            const hh = String(dateObj.getHours()).padStart(2, '0');
            const mins = String(dateObj.getMinutes()).padStart(2, '0');
            return `${yy}/${mm}/${dd}-${hh}:${mins}`;
        }
    }

    async fetchRawPollsList() {
        if (!this.rawPollSelector) return;
        try {
            this.allPolls = await window.apiClient.getJson('/api/raw_responses');
            const defaultOption = this.rawPollSelector.querySelector('option[disabled]');
            this.rawPollSelector.innerHTML = '';
            const fragment = document.createDocumentFragment();
            if (defaultOption) fragment.appendChild(defaultOption);

            this.allPolls.forEach((poll) => {
                const opt = document.createElement('option');
                opt.value = poll.poll_id;

                const d = new Date(poll.mtime * 1000);
                const dateStr = this.formatTZDate(d);

                const match = poll.poll_id.match(/^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})_(.+)$/);
                let typeStr = match ? match[7] : poll.poll_id;

                if (typeStr === 'fetch' || typeStr === 'backfill_trips') {
                    const count = poll.trip_count || 0;
                    opt.textContent = `${dateStr} (${count} trips)`;
                } else if (match) {
                    typeStr = typeStr.replace(/_/g, ' ');
                    typeStr = typeStr.charAt(0).toUpperCase() + typeStr.slice(1);
                    opt.textContent = `${dateStr} (${typeStr})`;
                } else {
                    opt.textContent = `${dateStr} (${poll.poll_id})`;
                }
                fragment.appendChild(opt);
            });
            this.rawPollSelector.appendChild(fragment);
        } catch (err) {
            console.error('Failed to fetch raw polls list:', err);
        }
    }

    onPollSelected() {
        if (!this.rawPollSelector || !this.rawFilesContainer || !this.rawContent) return;
        const pollId = this.rawPollSelector.value;
        this.rawFilesContainer.innerHTML = '';
        this.rawContent.textContent = '';

        const poll = this.allPolls.find((p) => p.poll_id === pollId);
        if (poll && poll.files && poll.files.length > 0) {
            if (this.downloadPollLink) {
                this.downloadPollLink.classList.remove('hidden');
                this.downloadPollLink.href = `/api/raw_responses/${encodeURIComponent(pollId)}/download`;
            }

            poll.files.forEach((file, index) => {
                const item = document.createElement('div');
                item.className = 'raw-file-item';

                let displayName = file.filename;
                const nameMatch = file.filename.match(/^\d{8}_\d{6}_(.+?)(?:\.json)?$/);
                if (nameMatch) {
                    displayName = nameMatch[1];
                }
                item.textContent = displayName;
                item.title = file.filename;
                item.addEventListener('click', () => this.loadRawFile(pollId, file.filename, item));
                this.rawFilesContainer.appendChild(item);

                if (index === 0) {
                    this.loadRawFile(pollId, file.filename, item);
                }
            });
        } else if (this.downloadPollLink) {
            this.downloadPollLink.classList.add('hidden');
        }
    }

    extractCoordinates(trip) {
        const start = (trip.start_lat && trip.start_lon)
            ? { lat: trip.start_lat, lon: trip.start_lon }
            : (trip.summary?.startLat && trip.summary?.startLon
                ? { lat: trip.summary.startLat, lon: trip.summary.startLon }
                : (trip.summary?.start_lat && trip.summary?.start_lon
                    ? { lat: trip.summary.start_lat, lon: trip.summary.start_lon }
                    : (trip.locations?.start
                        ? { lat: trip.locations.start.lat, lon: trip.locations.start.lon }
                        : null)));

        const end = (trip.end_lat && trip.end_lon)
            ? { lat: trip.end_lat, lon: trip.end_lon }
            : (trip.summary?.endLat && trip.summary?.endLon
                ? { lat: trip.summary.endLat, lon: trip.summary.endLon }
                : (trip.summary?.end_lat && trip.summary?.end_lon
                    ? { lat: trip.summary.end_lat, lon: trip.summary.end_lon }
                    : (trip.locations?.end
                        ? { lat: trip.locations.end.lat, lon: trip.locations.end.lon }
                        : null)));
        return { start, end };
    }

    extractTripsFromRawJson(data) {
        if (!data) return [];

        const buildRouteOnlyTrip = (routeArray) => {
            const startPt = routeArray[0];
            const endPt = routeArray[routeArray.length - 1];
            return [{
                id: 'Route File',
                start_time: startPt ? startPt.ts : null,
                route: routeArray,
                summary: {
                    startLat: startPt ? startPt.lat : null,
                    startLon: startPt ? startPt.lon : null,
                    endLat: endPt ? endPt.lat : null,
                    endLon: endPt ? endPt.lon : null,
                    distance: 0,
                },
            }];
        };

        if (data.payload && Array.isArray(data.payload.route)) {
            return buildRouteOnlyTrip(data.payload.route);
        }
        if (Array.isArray(data.route)) {
            return buildRouteOnlyTrip(data.route);
        }
        if (Array.isArray(data) && data.length > 0 && data[0].lat !== undefined && data[0].lon !== undefined) {
            return buildRouteOnlyTrip(data);
        }

        const isTrip = (obj) => {
            if (!obj || typeof obj !== 'object') return false;
            if (obj.start_time || obj.start_timestamp) return true;
            if (obj.summary && (obj.summary.startTs || obj.summary.start_ts || obj.summary.start_time || obj.summary.start_timestamp)) {
                return true;
            }
            return false;
        };

        if (data.payload && Array.isArray(data.payload.trips)) return data.payload.trips;
        if (data.payload && isTrip(data.payload)) return [data.payload];
        if (Array.isArray(data)) return data.filter(isTrip);
        if (isTrip(data)) return [data];
        return [];
    }

    getTripStartTimestamp(trip) {
        return (
            trip.start_time ||
            trip.start_timestamp ||
            (trip.summary && (trip.summary.startTs || trip.summary.start_ts || trip.summary.start_timestamp))
        );
    }

    initMapModal() {
        if (this.closeMapModalBtn && this.mapModal) {
            this.closeMapModalBtn.addEventListener('click', () => {
                this.mapModal.classList.remove('visible');
            });
        }
    }

    showTripsOnMap(trips) {
        if (!this.mapModal) return;
        this.mapModal.classList.add('visible');

        if (!this.modalMap) {
            this.modalMap = L.map('modal-map').setView([0, 0], 2);
            window.mapUtils.addOsmTileLayer(this.modalMap);
        }

        this.mapLayers.forEach((layer) => this.modalMap.removeLayer(layer));
        this.mapLayers = [];

        const bounds = L.latLngBounds();
        const colors = ['#007bff', '#28a745', '#dc3545', '#fd7e14', '#6f42c1'];

        trips.forEach((trip, index) => {
            let route = trip.route || (trip._trip && trip._trip.route);
            let isFallback = false;
            if (!route || !Array.isArray(route) || route.length === 0) {
                const coords = this.extractCoordinates(trip);
                if (
                    coords.start && coords.end &&
                    coords.start.lat !== undefined && coords.start.lon !== undefined &&
                    coords.end.lat !== undefined && coords.end.lon !== undefined
                ) {
                    route = [coords.start, coords.end];
                    isFallback = true;
                }
            }
            if (!route || !Array.isArray(route) || route.length === 0) return;

            const latLngs = route
                .map((pt) => [pt.lat, pt.lon])
                .filter((pt) => pt[0] !== undefined && pt[1] !== undefined);
            if (latLngs.length === 0) return;

            const color = colors[index % colors.length];
            const polylineOptions = { color, weight: 4, opacity: 0.8 };
            if (isFallback) {
                polylineOptions.dashArray = '5, 10';
            }
            const polyline = L.polyline(latLngs, polylineOptions).addTo(this.modalMap);
            this.mapLayers.push(polyline);

            latLngs.forEach((ll) => bounds.extend(ll));

            const startMarker = L.circleMarker(latLngs[0], {
                radius: 6, fillColor: 'green', color: 'white', weight: 2, fillOpacity: 1,
            }).addTo(this.modalMap);
            const endMarker = L.circleMarker(latLngs[latLngs.length - 1], {
                radius: 6, fillColor: 'red', color: 'white', weight: 2, fillOpacity: 1,
            }).addTo(this.modalMap);
            this.mapLayers.push(startMarker, endMarker);
        });

        setTimeout(() => {
            this.modalMap.invalidateSize();
            if (!bounds.isValid()) return;
            if (bounds.getNorthEast().equals(bounds.getSouthWest())) {
                this.modalMap.setView(bounds.getCenter(), 15);
            } else {
                this.modalMap.fitBounds(bounds, { padding: [30, 30] });
            }
        }, 100);
    }

    truncateJsonData(data) {
        if (Array.isArray(data)) {
            if (data.length > 5) {
                const truncated = data.slice(0, 5).map((item) => this.truncateJsonData(item));
                truncated.push(`... and ${data.length - 5} more items truncated ...`);
                return truncated;
            }
            return data.map((item) => this.truncateJsonData(item));
        }
        if (data !== null && typeof data === 'object') {
            const result = {};
            for (const key of Object.keys(data)) {
                result[key] = this.truncateJsonData(data[key]);
            }
            return result;
        }
        return data;
    }

    async processAndRenderTrips(poll, filename, data) {
        if (
            poll && poll.metadata && poll.metadata.updates &&
            (!poll.metadata.updates.trips || poll.metadata.updates.trips.length === 0)
        ) {
            if (this.tripsSummaryPanel) this.tripsSummaryPanel.classList.remove('visible');
            return;
        }

        const lowerFilename = filename.toLowerCase();
        if (!lowerFilename.includes('trip') && !lowerFilename.includes('route') && !lowerFilename.includes('data')) {
            if (this.tripsSummaryPanel) this.tripsSummaryPanel.classList.remove('visible');
            return;
        }

        const trips = this.extractTripsFromRawJson(data);
        if (!trips || trips.length === 0) {
            if (this.tripsSummaryPanel) this.tripsSummaryPanel.classList.remove('visible');
            return;
        }

        if (this.tripsSummaryPanel) this.tripsSummaryPanel.classList.add('visible');
        if (this.tripsSummaryBody) {
            this.tripsSummaryBody.innerHTML = '<tr><td colspan="4" class="centered-cell">Checking database...</td></tr>';
        }

        const checkItems = trips.map((t) => ({
            id: t.id || null,
            start_timestamp: this.getTripStartTimestamp(t) || null,
        }));

        let dbStatus = {};
        try {
            dbStatus = await window.apiClient.postJson('/api/raw_responses/check_trips', { items: checkItems });
        } catch (err) {
            console.error('Failed to check trips against database:', err);
        }

        if (this.tripsSummaryBody) this.tripsSummaryBody.innerHTML = '';
        const mapableTrips = [];
        const unitFlags = window.unitFormatter.getUnitFlags();

        trips.forEach((trip) => {
            const id = trip.id;
            const startTs = this.getTripStartTimestamp(trip);
            const key = id || startTs;
            const exists = dbStatus[key];

            const tr = document.createElement('tr');

            const timeTd = document.createElement('td');
            timeTd.textContent = startTs ? this.formatTZDate(new Date(startTs)) : 'Unknown';
            tr.appendChild(timeTd);

            const distTd = document.createElement('td');
            let distKm = trip.distance || (trip.summary && trip.summary.distance);
            if (distKm === undefined && trip.summary && trip.summary.length !== undefined) {
                distKm = trip.summary.length / 1000;
            }
            distKm = distKm || 0;
            const convertedDist = window.unitFormatter.convertDistance(distKm, unitFlags.isImperial) ?? 0;
            distTd.textContent = `${convertedDist.toFixed(1)} ${unitFlags.isImperial ? 'mi' : 'km'}`;
            tr.appendChild(distTd);

            const statusTd = document.createElement('td');
            const statusSpan = document.createElement('span');
            if (exists) {
                statusSpan.className = 'db-status-ok';
                statusSpan.textContent = '\u2714 In Database';
            } else {
                statusSpan.className = 'db-status-missing';
                statusSpan.textContent = '\u274C Missing';
            }
            statusTd.appendChild(statusSpan);
            tr.appendChild(statusTd);

            const actionTd = document.createElement('td');
            const mapBtn = document.createElement('button');
            mapBtn.type = 'button';
            mapBtn.className = 'btn secondary-btn compact-map-btn';
            mapBtn.textContent = 'Map';

            let route = trip.route || (trip._trip && trip._trip.route);
            if (!route || !Array.isArray(route) || route.length === 0) {
                const coords = this.extractCoordinates(trip);
                if (
                    coords.start && coords.end &&
                    coords.start.lat !== undefined && coords.start.lon !== undefined &&
                    coords.end.lat !== undefined && coords.end.lon !== undefined
                ) {
                    route = [coords.start, coords.end];
                    trip.route = route;
                }
            }
            if (route && Array.isArray(route) && route.length > 0) {
                mapableTrips.push(trip);
                mapBtn.addEventListener('click', () => this.showTripsOnMap([trip]));
            } else {
                mapBtn.disabled = true;
            }
            actionTd.appendChild(mapBtn);
            tr.appendChild(actionTd);

            if (this.tripsSummaryBody) this.tripsSummaryBody.appendChild(tr);
        });

        if (this.showAllMapBtn) {
            this.showAllMapBtn.disabled = mapableTrips.length === 0;
            this.showAllMapBtn.onclick = () => this.showTripsOnMap(mapableTrips);
        }
    }

    async loadRawFile(pollId, filename, itemEl) {
        if (itemEl) {
            document.querySelectorAll('.raw-file-item').forEach((el) => el.classList.remove('active'));
            itemEl.classList.add('active');
        }

        const url = `/api/raw_responses/${encodeURIComponent(pollId)}/${encodeURIComponent(filename)}`;
        let fileSize = 0;
        const poll = this.allPolls.find((p) => p.poll_id === pollId);
        if (poll) {
            const fileObj = poll.files.find((f) => f.filename === filename);
            if (fileObj) {
                if (fileObj.size) fileSize = fileObj.size;
                if (this.rawFilesDescriptor && fileObj.mtime) {
                    const tz = window.appConfig?.timezone || 'UTC';
                    this.rawFilesDescriptor.textContent = window.safeLocaleString(
                        new Date(fileObj.mtime * 1000),
                        undefined,
                        { timeZone: tz }
                    );
                    this.rawFilesDescriptor.classList.add('visible');
                } else if (this.rawFilesDescriptor) {
                    this.rawFilesDescriptor.classList.remove('visible');
                }
            }
        }

        if (fileSize > 150 * 1024) {
            const kbSize = (fileSize / 1024).toFixed(1);
            this.rawContent.innerHTML = `
                <div class="large-file-warning">
                    <h3>Large File Warning</h3>
                    <p>This file is very large (${kbSize} KB). Rendering the full JSON may freeze your browser.</p>
                    <div class="large-file-actions">
                        <button type="button" id="btn-render-truncated" class="btn btn-primary">Render Truncated (Fast)</button>
                        <button type="button" id="btn-render-full" class="btn secondary-btn">Render Full (Slow)</button>
                        <a id="btn-download-raw" class="btn secondary-btn">Download File</a>
                    </div>
                </div>
            `;

            const downloadLink = document.getElementById('btn-download-raw');
            if (downloadLink) {
                downloadLink.href = url;
                downloadLink.download = filename;
            }

            const truncatedBtn = document.getElementById('btn-render-truncated');
            if (truncatedBtn) {
                truncatedBtn.addEventListener('click', async () => {
                    this.rawContent.textContent = 'Loading...';
                    try {
                        const data = await window.apiClient.getJson(url);
                        this.rawContent.textContent = JSON.stringify(this.truncateJsonData(data), null, 2);
                    } catch (err) {
                        console.error('Failed to render truncated raw JSON:', err);
                        this.rawContent.textContent = err.message;
                    }
                });
            }

            const fullBtn = document.getElementById('btn-render-full');
            if (fullBtn) {
                fullBtn.addEventListener('click', async () => {
                    this.rawContent.textContent = 'Loading...';
                    try {
                        const data = await window.apiClient.getJson(url);
                        this.rawContent.textContent = JSON.stringify(data, null, 2);
                        await this.processAndRenderTrips(poll, filename, data);
                    } catch (err) {
                        console.error('Failed to render full raw JSON:', err);
                        this.rawContent.textContent = err.message;
                    }
                });
            }
        } else {
            try {
                const data = await window.apiClient.getJson(url);
                this.rawContent.textContent = JSON.stringify(data, null, 2);
                await this.processAndRenderTrips(poll, filename, data);
            } catch (err) {
                console.error(`Failed to load raw file ${filename}:`, err);
                this.rawContent.textContent = err.message;
            }
        }
    }
}

window.RawResponseViewer = RawResponseViewer;
