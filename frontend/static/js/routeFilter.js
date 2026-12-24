(function () {
    const ANY_PLACE = '';

    /** Pure helpers on the /api/analytics/routes payload. */
    class RouteFilter {
        static get ANY_PLACE() {
            return ANY_PLACE;
        }

        /** Routes between the chosen places ('' = any); either orientation matches when directions are merged. */
        static visibleRoutes(routes, startId, stopId, bothDirections) {
            const matches = (placeId, wanted) => wanted === ANY_PLACE || String(placeId) === String(wanted);
            return routes.filter((r) => (matches(r.start_place, startId) && matches(r.end_place, stopId))
                || (bothDirections && matches(r.end_place, startId) && matches(r.start_place, stopId)));
        }

        /** Places with the number of listed trips that start or stop there, busiest first. */
        static placesByUse(places, routes) {
            const visits = new Map();
            routes.forEach((r) => new Set([r.start_place, r.end_place]).forEach((id) => {
                visits.set(id, (visits.get(id) || 0) + r.trip_count);
            }));
            return places
                .map((place) => ({ ...place, visits: visits.get(place.id) || 0 }))
                .sort((a, b) => b.visits - a.visits);
        }
    }

    window.RouteFilter = RouteFilter;
})();
