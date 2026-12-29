[← Back to the README](../README.md)

# Configuration

Most settings can be changed on the **Settings** page. They are stored in `data/user_config.yaml`, which you can also edit by hand. To keep the whole `data` folder somewhere else, set the environment variable `APP_DATA_DIR` to its path. A dot in the names below means nesting, e.g. `web_server.polling` is `polling` inside `web_server`.

The defaults are in `backend/default_config.yaml` and should not be changed. The Home Assistant app has a few of its own in `backend/addon_default_config.yaml`. Versions up to 0.6.0 kept them in `data/mytoyota_config.yaml`; if you changed that file, move your changes to `data/user_config.yaml`.
 
*   `logging.levels.app`: Verbosity of the logs (`DEBUG`, `INFO`, `WARNING`, ...).
*   `log_history_size`: The number of recent log lines to keep in memory for the web UI.
*   `api_retries` / `api_retry_delay_seconds`: How often to retry a failing API call, and how long to wait in between.
*   `web_server.polling`: Configure the data refresh schedule.
    *   `mode`: Can be `interval` (poll every X seconds) or `fixed_time` (poll once per day at a specific time).
    *   `interval_seconds`: The interval for `interval` mode.
    *   `fixed_time`: The time for `fixed_time` mode (e.g., `"07:00"`).
    *   `charging_poll_enabled`: Poll more often while a vehicle is charging (default `false`). Works in both modes. It starts once a regular poll has found the vehicle charging, and ends when charging stops.
    *   `charging_interval_seconds`: The interval while charging (default `900`, at least `60`). It is only used if it is shorter than the normal schedule.
*   `timezone`: IANA timezone used for all displayed dates and day boundaries (e.g., `Europe/Berlin`). Defaults to `UTC`.
*   `unit_system`: `metric` (km, L/100km, °C), `imperial_us` (miles, US MPG, °F) or `imperial_uk` (miles, UK MPG, °C).
*   `geocoding`: Reverse geocoding of trip addresses.
    *   `provider`: `nominatim` (free, default), `opencage` or `google_maps`.
    *   `opencage_api_key` / `google_maps_api_key`: API key for the selected provider.
*   `reverse_geocode_enabled`: Enable or disable converting trip coordinates into addresses.
*   `fetch_full_trip_route`: Fetch the full GPS route of each trip.
*   `weather`: Outdoor temperature per trip.
    *   `enabled`: Fetch the average outdoor temperature for new trips automatically.
    *   `provider`: `open_meteo` (free, no API key, default), `visual_crossing` or `openweathermap`.
    *   `visual_crossing_api_key` / `openweathermap_api_key`: API key for the selected provider (OpenWeatherMap needs a *One Call 3.0* subscription for historical data).
*   `dashboard_sensors`: Choose which tiles appear in the dashboard's *Current Statistics* panel.
*   `service_reminder`: Forecast and reminder for the next service.
    *   `interval_km` / `interval_months`: Service interval (`0` months means no time limit).
    *   `warn_km` / `warn_days`: How far ahead to remind you.
    *   `notify`: Show the reminder on every page.
    *   `history_categories`: Service history categories that count as a service (default `MNT`; empty accepts every record).
*   `battery.vehicles.<vin>.capacity_kwh`: Battery capacity of a vehicle in kWh (up to 300). It turns battery percent into kWh; without it, battery use is shown in percent. Can also be set in the *Charging & Battery* card on the Statistics page. Use the usable (net) capacity for the most accurate values.

    ```yaml
    battery:
      vehicles:
        YOUR_VIN:
          capacity_kwh: 64.0
    ```
*   `database`: Copies of the database, see [Backup](installation.md#backup--moving-to-another-installation).
    *   `copies_to_keep`: How many copies saved before an import are kept (1–10, default `3`).
*   `mqtt`: Broker connection and published sensors, see [Home Assistant](home-assistant.md) and [Domoticz](domoticz.md).
*   `remote_control`: Opt-in vehicle write-back settings (`enabled: false` by default so the dashboard stays strictly read-only). Requires `ALLOW_UNSECURE=false` and a Full Access (`admin`) account, see [Login Wall & User Accounts](access-control.md).
    *   `allow_locks` / `allow_climate`: Independently allow door/trunk lock commands and bundled V2 climate + defroster + steering/seat heater commands.
    *   `confirm_actions`: Ask for confirmation in the browser before sending a command.
    *   `auto_refresh_after_command` / `refresh_delay_seconds`: Schedule a lightweight targeted status refresh (5–120 s, default `15`) after a command is accepted.
    *   `allow_mqtt_commands`: Separate opt-in (`false` by default) allowing vehicle commands over the [MQTT command topic](mqtt-commands.md).
*   `update_check`: GitHub update check (enabled by default, configurable in the **Updates** section of the settings).
    *   `enabled`: Check GitHub automatically.
    *   `interval_hours`: Hours between checks (1–720, default `24`). Failed checks are retried after one hour.
    *   `notify_on`: `commits` (notify about every new commit on the branch, default) or `releases` (only new releases). The ready-made Docker image always uses `releases`.
    *   `repository` / `branch`: Where to look for updates (default `stone17/myvehicle-dashboard-for-toyota`, `main`).
    *   `dismissed`: Set automatically when a notification is dismissed; it reappears as soon as something newer is published.

> **Privacy note:** Reverse geocoding and weather lookups send trip coordinates and timestamps to the selected third-party provider. Disable them in the settings if you don't want that. The update check only reads public data of the GitHub repository and of the pytoyoda package on PyPI; no personal or vehicle data is sent.

## Update Check

The running version is identified by `__version__` in `backend/version.py` plus the git commit it was built from. The commit is read from the `.git` directory that `git clone` + `docker compose up --build` copies into the image (no `git` binary needed). For images built without `.git`, pass it explicitly: `docker build --build-arg GIT_SHA=$(git rev-parse HEAD) .`

Each check compares that commit with the head of the configured branch (this works without any releases) and the latest GitHub release, falling back to the highest version tag, with `__version__` (this covers installs without git metadata).

It also compares the installed pytoyoda version with the latest release on PyPI. The installed version is shown in the sidebar under the app version and in the **Updates** section of the settings. When only pytoyoda is outdated, the notification says so and tells you how to update: pull the ready-made image, or rebuild your own without cache (see [Installation](installation.md)). A dashboard update takes precedence, since it brings the newest pytoyoda as well.
