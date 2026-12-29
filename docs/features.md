[← Back to the README](../README.md)

# Features

> The screenshots use a synthetic demo vehicle and generated trips. They contain no real vehicle or location data.

## Vehicle & Trips

![Trip history with route map and time range picker](screenshots/trips.png)

*   **Live Dashboard:** Current vehicle stats such as odometer, fuel level, range, EV distance and highway share, plus the car's location on an OpenStreetMap map. Choose which tiles to show.
*   **Historical Charts:** Interactive dual-axis charts of daily distance, fuel and electric consumption, battery level, electric range, and more.
*   **Detailed Vehicle Status:** A compact, icon-driven panel showing the status of doors, windows, hood, and trunk.
*   **Climate & Heaters:** View cabin temperature, target/preset temperature, front/rear defrosters, steering wheel heater, and per-seat heater levels (*Off / Low / Medium / High*).
*   **Opt-In Remote Vehicle Control (Write-Back):** Read-only by default. When the login wall is active (`ALLOW_UNSECURE=false`) and write-back is enabled in Settings, Full Access users can lock/unlock doors and trunk, wake/refresh status, and start/update/stop climate with bundled temperature and heater options. See [Login Wall & User Accounts](access-control.md).
*   **Trip History:** A sortable, filterable table of all your trips with configurable, reorderable columns. Click a trip to see its GPS route on the map, and step through trips with *Prev / Next*.
*   **Map Analysis Tools:** Filter trips by drawing an area (or separate start/end areas) on the map, filter by country, and show a heatmap of the selected trips.
*   **CSV Export:** Export the filtered trip list, including the outdoor temperature, to CSV.
*   **Database Export & Import:** Download the whole database as a [backup or to move it](installation.md#backup--moving-to-another-installation) to another installation. Before an import, the current database is saved so you can go back to it.
*   **Notifications:** View the notifications the vehicle reported.

## Driving Statistics

![Trend, distance, next service, distribution, factor comparison and parameter correlations](screenshots/statistics.png)

*   **Shared Time Range Picker:** One-click presets (*7D, 30D, 90D, YTD, 1Y, All*), a custom date range, and arrows to step back or forward a period. It is used on both the Statistics and Trip History pages.
*   **KPI Overview:** Trip count, average consumption, total distance, EV share (distance and time), average speed, and driving score for the selected range. Electric cars show electric consumption and charging instead of fuel, plug-in hybrids show both.
*   **Drive Mode Filter:** Show all trips, only those driven without fuel, or only those that used fuel. It is available on the Statistics, Compare Trips and Trip History pages, and also applies to the heatmap and the CSV export.
*   **Trend Over Time:** Any metric per day or per trip, with 7-day and 30-day rolling averages, the period average, and an optional second metric to compare against.
*   **Trip Distribution:** A histogram of any metric showing median and typical (25–75%) range, or a breakdown by weekday, hour of day, month, or day vs. night.
*   **Factor Comparison:** A scatter plot of any two metrics (e.g. outdoor temperature vs. fuel consumption) with a trendline, binned averages, and the correlation coefficient.
*   **Parameter Correlations:** Pick a parameter (fuel consumption by default) or *All Combinations*, then click *Compute Correlations*. You get a table with Pearson *r*, Spearman *ρ*, *R²*, strength, and trip count for every factor. Click a row to plot that pair.
*   **Outlier Handling:** *Hide Outliers* (on by default) removes extreme values, such as very short trips with huge L/100km readings, from the scatter plot and correlations. Trendlines are clipped to physically valid ranges.

## Battery & Charging

For plug-in hybrids and electric cars. Everything here comes from the battery level that Toyota reports with each data update; cars that report none do not show this section.

*   **Battery Level & Range:** The battery level over time on the Statistics page, with charging highlighted and the electric range as an optional second line.
*   **Charging Sessions:** Number of sessions, charge added, average level when plugging in and unplugging, and a list of the sessions in the selected period.
*   **Electric Consumption per Trip:** The battery level before and after a trip gives its battery use. If several trips happened between two updates, only their sum is known: it counts towards the day and the period, and the single trips stay empty. Trips are also left out if the car may have charged in between or the odometer does not match.
*   **Range per Full Charge:** Estimated from the battery used on trips driven without fuel.
*   **Percent or kWh:** The API reports percent only. Enter the battery capacity with the gear button in the *Charging & Battery* card to also see kWh and kWh/100km (mi/kWh with imperial units).
*   **More Precise Data:** Toyota reports whole percents, so short trips are only a rough estimate. A shorter polling interval separates more trips, and *Poll more often while charging* in the settings records charging in more detail.

## Service Reminder

*   **Next Service Forecast:** Estimates when the next service is due from the interval, your last service and how much you drive. It is shown on the Statistics page.
*   **Reminder:** Shows a message on every page when a service is due soon. Intervals and lead times can be set for all cars in the settings, or per vehicle in the *Next Service* card.

## Compare Trips

![Repeated trips, their tracks on a map, and statistics for the selected route](screenshots/compare-trips.png)

*   **Repeated Trips:** Finds trips you drove more than once between the same start and stop, and shows how often. A radius (50 m to 1 km, 100 m by default) decides how close two starts or stops must be to count as the same place, and the way back can count as the same trip. All recorded trips are used unless you pick a time range.
*   **Map:** Shows both places and the GPS tracks of up to 200 trips, so detours stand out. Click a track or a trip in the list to highlight it.
*   **Statistics per Route:** Averages, typical ranges and the distribution of any metric, any metric against another parameter (fuel consumption over outdoor temperature by default), and every single trip compared with the median.

## Weather & Location Enrichment

![Weather and outdoor temperature settings](screenshots/settings-weather.png)

*   **Outdoor Temperature per Trip:** The average outdoor temperature along each trip is fetched automatically for new trips from a weather-history provider. It is available on every Statistics chart, in the correlation table, and as a Trip History column. Providers are [Open-Meteo](https://open-meteo.com/) (free, no API key, default), Visual Crossing, and OpenWeatherMap. Missing temperatures can be backfilled from the Settings page.
*   **Reverse Geocoding:** Trip start/end coordinates are converted to street addresses with Nominatim (free, default), OpenCage, or Google Maps. Includes a provider tester and backfill buttons.

## Integration & Operation

![Navigation menu, trip map and statistics on a phone](screenshots/mobile.png)

*   **Backfill:** Fetch your past trips directly from the Toyota API (last week, month, year, or everything).
*   **MQTT Integration:** Publish vehicle data and trip insights to [Home Assistant](home-assistant.md) through MQTT auto-discovery. Also works with [Domoticz](domoticz.md) and other MQTT-based systems.
*   **Charging & Battery:** Publishes the charging status and the time until the battery is full to Home Assistant. The battery level of plug-in cars is recorded whenever it changed since the last poll, also while parked, as a basis for the [charging statistics](#battery--charging).
*   **Dynamic Control via MQTT:** Trigger data refreshes and control application settings (like polling frequency) via [MQTT commands](mqtt-commands.md).
*   **Configurable Polling:** Set the data refresh schedule to a fixed interval or a specific time of day, optionally with more frequent updates while the car is charging.
*   **Secure Credential Management:** Securely save your connected services username and password via the web interface. Credentials are encrypted on disk, and API keys are masked in the UI and logs.
*   **Optional Login Wall & Role-Based Accounts:** Enable sign-in via `ALLOW_UNSECURE=false` in Docker Compose (on by default in the Home Assistant app) with **Full Access** (`admin`) and **View-Only** (`viewer`) accounts; remote vehicle control is refused whenever `ALLOW_UNSECURE=true`. See [Login Wall & User Accounts](access-control.md).
*   **Localization & Units:** UI in English, German, Spanish, French, and Dutch. Metric, imperial (US) or imperial (UK) units (including °C/°F), and a configurable timezone.
*   **Responsive UI:** Collapsible sidebar on desktop; on phones, a slide-in menu opened from the top-left button. Light and dark themes.
*   **Home Assistant App or Docker:** Install it from the Home Assistant app store after [adding the repository](installation.md#home-assistant-app), use the ready-made Docker image for `amd64` and `arm64`, or build it yourself.
*   **Update Notifications:** Optionally checks GitHub once a day and shows a notification in the sidebar when new commits or a new release are available.
