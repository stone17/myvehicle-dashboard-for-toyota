(function () {
    const LAYER_STATE_STORAGE_KEY = 'trip_map_layers';

    const isFlagSet = (value) => value === true || String(value).toLowerCase() === 'true';
    const hasDefinedValue = (value) => value !== undefined && value !== null;
    const translate = (key, fallback) => {
        if (!window.i18n) return fallback;
        const text = window.i18n.t(key);
        return text === key ? fallback : text;
    };

    // C-struct-like spec per route-flag layer: which point keys it reads and how it is drawn.
    // A flag on point i marks the segment from point i-1 to point i (same rule as the backend metrics).
    const SEGMENT_LAYER_SPECS = {
        highway: {
            keys: ['highway'],
            style: { color: '#8e44ad', weight: 12, opacity: 0.4, lineCap: 'butt' },
        },
        ev: {
            keys: ['is_ev', 'isEv'],
            style: { color: '#28a745', weight: 5, opacity: 1 },
        },
        overspeed: {
            keys: ['overspeed', 'overSpeed'],
            style: { color: '#d9534f', weight: 3, opacity: 1 },
        },
    };

    const EVENT_MARKER_STYLE = { radius: 7, color: '#ffffff', weight: 2, fillColor: '#f0ad4e', fillOpacity: 1 };
    const GOOD_EVENT_MARKER_STYLE = { radius: 7, color: '#ffffff', weight: 2, fillColor: '#17a2b8', fillOpacity: 1 };

    // Single-letter category codes returned by Toyota's Connected Services EU behaviours payload.
    const EVENT_TYPE_CODES = {
        A: ['trips.map_layers.type_acceleration', 'Acceleration'],
        B: ['trips.map_layers.type_braking', 'Braking'],
        C: ['trips.map_layers.type_constant_speed', 'Constant speed'],
    };

    const readPointFlag = (point, keys) => {
        if (!point || typeof point !== 'object') return undefined;
        for (const key of keys) {
            if (hasDefinedValue(point[key])) return point[key];
        }
        return undefined;
    };

    class TripMapLayerToggles {
        constructor(map) {
            this.map = map;
            this.container = document.getElementById('map-layer-toggles');
            this.buttons = this.container ? Array.from(this.container.querySelectorAll('.map-layer-toggle')) : [];
            this.layers = {};
            this.recorded = {};
            this.enabled = this.loadState();

            this.buttons.forEach((button) => {
                button.addEventListener('click', () => this.toggle(button.dataset.layer));
            });
            this.syncButtons();
        }

        loadState() {
            try {
                const saved = JSON.parse(localStorage.getItem(LAYER_STATE_STORAGE_KEY) || '{}');
                return saved && typeof saved === 'object' ? saved : {};
            } catch (error) {
                console.error('Failed to parse saved trip map layer state:', error);
                localStorage.removeItem(LAYER_STATE_STORAGE_KEY);
                return {};
            }
        }

        toggle(name) {
            this.enabled[name] = !this.enabled[name];
            localStorage.setItem(LAYER_STATE_STORAGE_KEY, JSON.stringify(this.enabled));
            this.applyLayer(name);
            this.restack();
            this.syncButtons();
        }

        restack() {
            // SVG paths stack in insertion order, so re-assert the intended order after any change:
            // highway halo under the route, then EV, the thin over-speed line, and event dots on top.
            const onMap = (name) => this.layers[name] && this.map.hasLayer(this.layers[name]);
            if (onMap('highway')) this.layers.highway.bringToBack();
            ['ev', 'overspeed', 'events'].forEach((name) => {
                if (onMap(name)) this.layers[name].bringToFront();
            });
        }

        applyLayer(name) {
            const layer = this.layers[name];
            if (!layer) return;
            const shouldShow = Boolean(this.enabled[name]);
            if (shouldShow && !this.map.hasLayer(layer)) {
                layer.addTo(this.map);
            } else if (!shouldShow && this.map.hasLayer(layer)) {
                this.map.removeLayer(layer);
            }
        }

        syncButtons() {
            const unavailableText = translate('trips.map_layers.unavailable', 'Not available for this trip');
            const noneText = translate('trips.map_layers.none_on_trip', 'None on this trip');
            this.buttons.forEach((button) => {
                const name = button.dataset.layer;
                const available = Boolean(this.layers[name]);
                button.disabled = !available;
                button.title = available ? '' : (this.recorded[name] ? noneText : unavailableText);
                button.setAttribute('aria-pressed', String(available && Boolean(this.enabled[name])));
                button.classList.toggle('active', available && Boolean(this.enabled[name]));
            });
            const countEl = this.container?.querySelector('[data-layer="events"] .map-layer-count');
            if (countEl) {
                const count = this.layers.events ? this.layers.events.getLayers().length : 0;
                countEl.textContent = count > 0 ? ` (${count})` : '';
            }
        }

        clear() {
            Object.values(this.layers).forEach((layer) => this.map.removeLayer(layer));
            this.layers = {};
            this.recorded = {};
            this.syncButtons();
        }

        buildSegmentLayer(routePoints, spec) {
            const runs = [];
            let currentRun = null;
            for (let i = 1; i < routePoints.length; i++) {
                const prev = routePoints[i - 1];
                const curr = routePoints[i];
                if (
                    prev && curr &&
                    window.hasCoordinates(prev.lat, prev.lon) &&
                    window.hasCoordinates(curr.lat, curr.lon) &&
                    isFlagSet(readPointFlag(curr, spec.keys))
                ) {
                    if (!currentRun) {
                        currentRun = [[prev.lat, prev.lon]];
                        runs.push(currentRun);
                    }
                    currentRun.push([curr.lat, curr.lon]);
                } else {
                    currentRun = null;
                }
            }
            if (runs.length === 0) return null;
            return L.featureGroup(runs.map((latLngs) => L.polyline(latLngs, { ...spec.style, interactive: false })));
        }

        buildEventPopup(event) {
            const popup = document.createElement('div');
            const title = document.createElement('b');
            title.textContent = this.formatEventType(event.type);
            popup.appendChild(title);

            const lines = [];
            if (typeof event.good === 'boolean') {
                lines.push({
                    text: event.good
                        ? translate('trips.map_layers.good_event', 'Positive driving')
                        : translate('trips.map_layers.coaching_event', 'Coaching tip'),
                    note: false,
                });
            }
            if (event.ts) {
                lines.push({
                    text: window.safeLocaleTimeString(event.ts, undefined, { timeZone: window.appConfig?.timezone || 'UTC' }),
                    note: false,
                });
            }
            (event.params || []).forEach((param) => {
                if (param?.name == null || param.value == null) return;
                lines.push({
                    text: `${this.formatLabel(param.name)}: ${param.value}${param.unit ? ` ${param.unit}` : ''}`,
                    note: false,
                });
            });
            if (event.estimated === true) {
                lines.push({
                    text: translate('trips.map_layers.position_estimated', 'Approximate position'),
                    note: true,
                });
            }

            lines.forEach(({ text, note }) => {
                popup.appendChild(document.createElement('br'));
                const line = document.createElement('span');
                line.textContent = text;
                if (note) line.className = 'map-event-note';
                popup.appendChild(line);
            });
            return popup;
        }

        formatLabel(rawName) {
            const words = String(rawName).replace(/([a-z])([A-Z])/g, '$1 $2').replace(/[_-]+/g, ' ').trim().toLowerCase();
            return words ? words.charAt(0).toUpperCase() + words.slice(1) : '';
        }

        formatEventType(rawType) {
            if (!rawType) return translate('trips.map_layers.event', 'Driving event');
            const trimmed = String(rawType).trim();
            const mapped = EVENT_TYPE_CODES[trimmed.toUpperCase()];
            if (mapped) return translate(mapped[0], mapped[1]);
            return this.formatLabel(trimmed) || translate('trips.map_layers.event', 'Driving event');
        }

        buildEventLayer(events) {
            // Draw positive markers first so coaching warnings stay visible when events cluster at an intersection.
            const ordered = (events || [])
                .filter((event) => event && window.hasCoordinates(event.lat, event.lon))
                .slice()
                .sort((a, b) => Number(b.good === true) - Number(a.good === true));
            const markers = ordered.map((event) => {
                const style = event.good === true ? GOOD_EVENT_MARKER_STYLE : EVENT_MARKER_STYLE;
                return L.circleMarker([event.lat, event.lon], style).bindPopup(() => this.buildEventPopup(event));
            });
            return markers.length > 0 ? L.featureGroup(markers) : null;
        }

        setTripData(routePoints, events) {
            this.clear();
            const validRoutePoints = Array.isArray(routePoints)
                ? routePoints.filter((p) => p && window.hasCoordinates(p.lat, p.lon))
                : [];
            if (validRoutePoints.length > 1) {
                Object.entries(SEGMENT_LAYER_SPECS).forEach(([name, spec]) => {
                    this.recorded[name] = routePoints.some((p) => readPointFlag(p, spec.keys) !== undefined);
                    const layer = this.buildSegmentLayer(routePoints, spec);
                    if (layer) this.layers[name] = layer;
                });
            }
            this.recorded.events = Array.isArray(events);
            const eventLayer = this.buildEventLayer(events);
            if (eventLayer) this.layers.events = eventLayer;

            Object.keys(this.layers).forEach((name) => this.applyLayer(name));
            this.restack();
            this.syncButtons();
        }
    }

    window.TripMapLayerToggles = TripMapLayerToggles;
})();
