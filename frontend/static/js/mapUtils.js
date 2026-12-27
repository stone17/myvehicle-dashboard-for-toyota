const OSM_TILE_SPEC = {
    url: 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
    options: {
        maxZoom: 19,
        attribution: '&copy; OpenStreetMap contributors',
        // OSM blocks tile requests without a referrer, and Home Assistant serves Ingress pages
        // with "Referrer-Policy: no-referrer". This sends the origin only, never the Ingress path.
        referrerPolicy: 'strict-origin-when-cross-origin',
    },
};

class MapUtils {
    createOsmTileLayer() {
        return L.tileLayer(OSM_TILE_SPEC.url, OSM_TILE_SPEC.options);
    }

    addOsmTileLayer(map) {
        return this.createOsmTileLayer().addTo(map);
    }

    createBaseLayers() {
        const streets = this.createOsmTileLayer();
        const satellite = L.tileLayer(
            'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
            {
                maxZoom: 19,
                attribution: 'Tiles &copy; Esri',
            }
        );
        const dark = L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', {
            attribution: '&copy; OpenStreetMap contributors &copy; CARTO',
            subdomains: 'abcd',
            maxZoom: 20,
        });
        return { streets, satellite, dark };
    }

    createLayeredMap(containerOrId, center = [55.7, 13.2], zoom = 9) {
        const { streets, satellite, dark } = this.createBaseLayers();
        const map = L.map(containerOrId, {
            center,
            zoom,
            layers: [streets],
        });
        L.control.layers({ Streets: streets, Satellite: satellite, Dark: dark }).addTo(map);
        return map;
    }

    getMarkerIcons() {
        const startIcon = new L.Icon({
            iconUrl: 'https://raw.githubusercontent.com/pointhi/leaflet-color-markers/master/img/marker-icon-2x-green.png',
            shadowUrl: 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/0.7.7/images/marker-shadow.png',
            iconSize: [25, 41],
            iconAnchor: [12, 41],
            popupAnchor: [1, -34],
            shadowSize: [41, 41],
        });
        const endIcon = new L.Icon({
            iconUrl: 'https://raw.githubusercontent.com/pointhi/leaflet-color-markers/master/img/marker-icon-2x-red.png',
            shadowUrl: 'https://cdnjs.cloudflare.com/ajax/libs/leaflet/0.7.7/images/marker-shadow.png',
            iconSize: [25, 41],
            iconAnchor: [12, 41],
            popupAnchor: [1, -34],
            shadowSize: [41, 41],
        });
        return { startIcon, endIcon };
    }

    renderLocationMap(containerEl, lat, lon, label = '') {
        if (!containerEl || typeof L === 'undefined') return null;
        containerEl.innerHTML = '';
        const mapDiv = document.createElement('div');
        mapDiv.className = 'location-leaflet-map';
        containerEl.appendChild(mapDiv);

        const map = L.map(mapDiv).setView([lat, lon], 15);
        this.addOsmTileLayer(map);

        const marker = L.marker([lat, lon]).addTo(map);
        if (label) {
            marker.bindPopup(label);
        }

        setTimeout(() => {
            map.invalidateSize();
        }, 50);

        return map;
    }
}

window.mapUtils = new MapUtils();
