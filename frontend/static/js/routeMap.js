(function () {
    // Track colours; keep in sync with the legend swatches in routes.css.
    const TRACK_STYLES = {
        there: { color: '#2563eb', weight: 3 },
        back: { color: '#d97706', weight: 3 },
        selected: { color: '#e11d48', weight: 5, opacity: 1 },
        estimated: { color: '#64748b', weight: 3, opacity: 0.8, dashArray: '8, 8' },
    };
    const PLACE_COLORS = { start: '#16a34a', end: '#dc2626' };

    /** Map of one route: the two places with their radius and every driven track. */
    class RouteMap {
        constructor(container, { onTrackClick, describeTrip }) {
            this.container = container;
            this.onTrackClick = onTrackClick;
            this.describeTrip = describeTrip;
            this.map = null;
            this.routeLayer = null;
            this.selectionLayer = null;
        }

        /** The map is created on first use: Leaflet cannot size itself in a hidden container. */
        ensureMap() {
            if (!this.map) {
                this.map = window.mapUtils.createLayeredMap(this.container);
                this.routeLayer = L.featureGroup().addTo(this.map);
                this.selectionLayer = L.featureGroup().addTo(this.map);
                new ResizeObserver(() => this.map.invalidateSize()).observe(this.container);
            }
            this.map.invalidateSize();
        }

        /** Shows the places; tracks follow with showTracks once they are loaded. */
        showPlaces(start, end, radiusM) {
            this.ensureMap();
            this.routeLayer.clearLayers();
            this.selectionLayer.clearLayers();
            [[end, PLACE_COLORS.end], [start, PLACE_COLORS.start]].forEach(([place, color]) => {
                const latLng = [place.lat, place.lon];
                L.circle(latLng, { radius: radiusM, color, weight: 1, fillOpacity: 0.12 }).addTo(this.routeLayer);
                const label = document.createElement('span');
                label.textContent = place.label;
                L.circleMarker(latLng, { radius: 7, color: '#ffffff', weight: 2, fillColor: color, fillOpacity: 1 })
                    .bindTooltip(label)
                    .addTo(this.routeLayer);
            });
            this.fit();
        }

        /** Draws the tracks ([{ trip_id, points }]) under the places; a dashed line stands in when there are none. */
        showTracks(tracks, start, end, reversedIds) {
            // Many overlapping tracks: thin opacity makes the usual roads stand out from detours.
            const opacity = Math.max(0.15, Math.min(0.7, 6 / Math.max(1, tracks.length)));
            tracks.forEach((track) => {
                const style = reversedIds.has(track.trip_id) ? TRACK_STYLES.back : TRACK_STYLES.there;
                L.polyline(track.points, { ...style, opacity })
                    .bindTooltip(() => this.describeTrip(track.trip_id), { sticky: true })
                    .on('click', () => this.onTrackClick(track.trip_id))
                    .addTo(this.routeLayer)
                    .bringToBack();
            });
            if (tracks.length === 0) {
                L.polyline([[start.lat, start.lon], [end.lat, end.lon]], TRACK_STYLES.estimated).addTo(this.routeLayer);
            }
            this.fit();
        }

        /** Highlights one track; an empty list clears the highlight. */
        highlight(points) {
            this.selectionLayer?.clearLayers();
            if (points?.length) {
                L.polyline(points, { ...TRACK_STYLES.selected, interactive: false }).addTo(this.selectionLayer);
            }
        }

        fit() {
            const bounds = this.routeLayer.getBounds();
            if (bounds.isValid()) this.map.fitBounds(bounds.pad(0.05), { animate: false });
        }
    }

    window.RouteMap = RouteMap;
})();
