const MQTT_SENSORS = {
    odometer: 'Odometer',
    lock_status: 'Lock Status',
    fuel_level: 'Fuel Level',
    fuel_consumption: 'Fuel Consumption',
    total_range: 'Total Range',
    battery_level: 'EV Battery %',
    ev_range: 'EV Range',
    score: 'Global Score',
    location_lat_long: 'Location (Lat/Long)',
    location: 'Location (Address)',
    highway_distance: 'Total Highway Distance',
    total_ev_distance: 'Total EV Distance',
    service_distance: 'Distance to Service',
    service_due_date: 'Service Due Date',
    last_trip: 'Last Trip',
    distance_30d: 'Distance (30 days)',
    consumption_30d: 'Fuel Consumption (30 days)',
    ev_share_30d: 'EV Share (30 days)',
    location_tracker: 'Location on Map (Home Assistant)',
    trip_event: 'New Trip Event (Home Assistant)',
    poll_button: 'Poll Now Button',
    climate_status: 'Climate Status',
    cabin_temperature: 'Cabin Temperature',
    climate_target_temperature: 'Climate Target Temperature',
    last_notification: 'Last Notification',
    charging_status: 'Charging Status',
    charging: 'Charging (on/off)',
    charge_time_remaining: 'Charge Time Remaining',
    doors_open: 'Doors (open/closed)',
    windows_open: 'Windows (open/closed)',
    trunk_open: 'Trunk (open/closed)',
    hood_open: 'Hood (open/closed)',
    lock_control: 'Door Lock Control (needs remote control via MQTT)',
    climate_control: 'Climate Control (needs remote control via MQTT)',
};

class SettingsPage {
    constructor() {
        this.credentialsForm = document.getElementById('credentials-form');
        this.usernameInput = document.getElementById('username');
        this.passwordInput = document.getElementById('password');
        this.credentialsMessage = document.getElementById('credentials-message');

        this.pollingSettingsForm = document.getElementById('polling-settings-form');
        this.apiRetriesForm = document.getElementById('api-retries-form');
        this.displaySettingsForm = document.getElementById('display-settings-form');
        this.timezoneSettingsForm = document.getElementById('timezone-settings-form');
        this.geocodingSettingsForm = document.getElementById('geocoding-settings-form');
        this.mqttSettingsForm = document.getElementById('mqtt-settings-form');

        this.geocodingProviderSelect = document.getElementById('geocoding-provider');
        this.opencageKeyGroup = document.getElementById('opencage-key-group');
        this.googleMapsKeyGroup = document.getElementById('google-maps-key-group');

        this.pollingStatusMessage = document.getElementById('polling-status-message');
        this.apiRetriesStatusMessage = document.getElementById('api-retries-status-message');
        this.displayStatusMessage = document.getElementById('display-status-message');
        this.timezoneStatusMessage = document.getElementById('timezone-status-message');
        this.geocodingStatusMessage = document.getElementById('geocoding-status-message');
        this.mqttStatusMessage = document.getElementById('mqtt-status-message');

        this.mqttTestBtn = document.getElementById('mqtt-test-btn');
        this.mqttSensorSelection = document.getElementById('mqtt-sensor-selection');

        this.intervalSettingsDiv = document.getElementById('interval-settings');
        this.fixedTimeSettingsDiv = document.getElementById('fixed-time-settings');

        this.backfillGeocodeBtn = document.getElementById('backfill-geocode-btn');
        this.forceRegeocodeBtn = document.getElementById('force-regeocode-btn');
        this.langSelect = document.getElementById('language-select');

        this.geocoderTester = new window.GeocoderTester();
        this.weatherSettings = new window.WeatherSettingsPanel();
        this.remoteControlSettings = new window.RemoteControlSettingsPanel();
        this.updateSettings = new window.UpdateSettingsPanel();
        this.serviceSettings = new window.ServiceSettingsPanel();
        this.authSettings = new window.AuthSettingsPanel();
        this.databaseSettings = new window.DatabaseSettingsPanel();
    }

    async init() {
        this.populateTimezones();
        this.populateCheckboxes(this.mqttSensorSelection, MQTT_SENSORS, 'mqtt-sensor');
        this.bindEvents();
        this.weatherSettings.bind();
        this.remoteControlSettings.bind();
        this.updateSettings.bind();
        this.serviceSettings.bind();
        this.authSettings.bind();
        this.databaseSettings.bind();
        if (!window.isViewOnly()) {
            try {
                this.geocoderTester.init();
            } catch (err) {
                console.error('Failed to initialize geocoder tester:', err);
            }
        }
        const config = await this.loadSettings();
        // View-only accounts cannot read the stored Toyota account (their admin sections are hidden).
        if (config?.security?.can_edit !== false) await this.loadUsername();
    }

    populateCheckboxes(container, sensorMap, prefix) {
        if (!container) return;
        for (const [key, label] of Object.entries(sensorMap)) {
            const labelEl = document.createElement('label');
            const checkbox = document.createElement('input');
            checkbox.type = 'checkbox';
            checkbox.id = `${prefix}-${key}`;
            checkbox.name = key;
            checkbox.dataset.sensorKey = key;
            labelEl.appendChild(checkbox);
            labelEl.appendChild(document.createTextNode(` ${label}`));
            container.appendChild(labelEl);
        }
    }

    populateTimezones() {
        const tzSelect = document.getElementById('timezone');
        if (!tzSelect) return;

        let timezones = [];
        if (typeof Intl !== 'undefined' && typeof Intl.supportedValuesOf === 'function') {
            timezones = Intl.supportedValuesOf('timeZone');
        } else {
            timezones = ['UTC', 'Europe/London', 'Europe/Berlin', 'America/New_York', 'America/Los_Angeles'];
        }

        const now = new Date();
        timezones.forEach((tz) => {
            const option = document.createElement('option');
            option.value = tz;
            try {
                const formatter = new Intl.DateTimeFormat('en-US', {
                    timeZone: tz,
                    year: 'numeric', month: 'numeric', day: 'numeric',
                    hour: 'numeric', minute: 'numeric', second: 'numeric',
                    hour12: false,
                });
                const parts = formatter.formatToParts(now);
                const getPart = (type) => {
                    const part = parts.find((p) => p.type === type);
                    let val = parseInt(part ? part.value : '0', 10);
                    if (type === 'hour' && val === 24) val = 0;
                    return val;
                };

                const tzDate = Date.UTC(
                    getPart('year'), getPart('month') - 1, getPart('day'),
                    getPart('hour'), getPart('minute'), getPart('second')
                );
                const utcDate = Date.UTC(
                    now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(),
                    now.getUTCHours(), now.getUTCMinutes(), now.getUTCSeconds()
                );

                const offset = tzDate - utcDate;
                const hours = Math.floor(Math.abs(offset) / 3600000);
                const minutes = Math.floor((Math.abs(offset) % 3600000) / 60000);
                const sign = offset >= 0 ? '+' : '-';
                const offsetString = `UTC${sign}${hours.toString().padStart(2, '0')}:${minutes.toString().padStart(2, '0')}`;
                option.textContent = `${tz} (${offsetString})`;
            } catch (err) {
                console.warn(`Could not compute UTC offset for timezone '${tz}':`, err);
                option.textContent = tz;
            }
            tzSelect.appendChild(option);
        });
    }

    togglePollingInputs() {
        const checkedMode = document.querySelector('input[name="poll_mode"]:checked');
        if (!checkedMode) return;
        const mode = checkedMode.value;
        if (this.intervalSettingsDiv) {
            this.intervalSettingsDiv.classList.toggle('hidden', mode !== 'interval');
        }
        if (this.fixedTimeSettingsDiv) {
            this.fixedTimeSettingsDiv.classList.toggle('hidden', mode !== 'fixed_time');
        }
        document.getElementById('charging-poll-settings')?.classList.toggle(
            'hidden', !document.getElementById('charging-poll-enabled')?.checked
        );
    }

    toggleGeocodingProviderFields() {
        if (!this.geocodingProviderSelect) return;
        const provider = this.geocodingProviderSelect.value;
        if (this.opencageKeyGroup) {
            this.opencageKeyGroup.classList.toggle('hidden', provider !== 'opencage');
        }
        if (this.googleMapsKeyGroup) {
            this.googleMapsKeyGroup.classList.toggle('hidden', provider !== 'google_maps');
        }
    }

    collectMqttSettings(includeEmptyPassword = true) {
        const enabledSensors = {};
        document.querySelectorAll('#mqtt-sensor-selection input[type="checkbox"]').forEach((cb) => {
            enabledSensors[cb.dataset.sensorKey] = cb.checked;
        });

        const getVal = (id) => document.getElementById(id)?.value || '';
        const getCheck = (id) => document.getElementById(id)?.checked || false;

        const settings = {
            enabled: getCheck('mqtt-enabled'),
            host: getVal('mqtt-host'),
            port: parseInt(getVal('mqtt-port') || '1883', 10),
            username: getVal('mqtt-username'),
            password: getVal('mqtt-password'),
            base_topic: getVal('mqtt-base-topic'),
            discovery_prefix: getVal('mqtt-discovery-prefix'),
            ha_extras: getCheck('mqtt-ha-extras'),
            enabled_sensors: enabledSensors,
        };

        if (!includeEmptyPassword && !settings.password) {
            delete settings.password;
        }
        return settings;
    }

    async loadUsername() {
        try {
            const data = await window.apiClient.getJson('api/credentials');
            if (data.username && this.usernameInput) {
                this.usernameInput.value = data.username;
            }
        } catch (err) {
            console.error('Failed to load username:', err);
        }
    }

    async loadSettings() {
        try {
            const config = await window.apiClient.loadAppConfig();
            this.authSettings.load(config.security || {});
            if (config.security?.can_edit === false) return config;
            const setVal = (id, val) => {
                const el = document.getElementById(id);
                if (el) el.value = val;
            };
            const setCheck = (id, val) => {
                const el = document.getElementById(id);
                if (el) el.checked = val;
            };

            const polling = config.web_server?.polling || {};
            const pollModeEl = document.querySelector(`input[name="poll_mode"][value="${polling.mode || 'interval'}"]`);
            if (pollModeEl) pollModeEl.checked = true;

            setVal('refresh-interval', polling.interval_seconds || 3600);
            setVal('fixed-time', polling.fixed_time || '07:00');
            const chargingPollEl = document.getElementById('charging-poll-enabled');
            if (chargingPollEl) chargingPollEl.checked = Boolean(polling.charging_poll_enabled);
            setVal('charging-interval', polling.charging_interval_seconds || 900);
            this.togglePollingInputs();

            setVal('api-retries', config.api_retries || 3);
            setVal('api-retry-delay', config.api_retry_delay_seconds || 20);

            const unitSystemEl = document.querySelector(`input[name="unit_system"][value="${config.unit_system || 'metric'}"]`);
            if (unitSystemEl) unitSystemEl.checked = true;

            const tzInput = document.getElementById('timezone');
            if (tzInput) {
                const savedTz = config.timezone || Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
                tzInput.value = savedTz;
                if (tzInput.value !== savedTz) {
                    const option = document.createElement('option');
                    option.value = savedTz;
                    option.textContent = savedTz;
                    tzInput.appendChild(option);
                    tzInput.value = savedTz;
                }
            }

            setCheck('reverse-geocode-enabled', config.reverse_geocode_enabled !== false);
            setCheck('fetch-full-route', config.fetch_full_trip_route || false);

            const geocoding = config.geocoding || {};
            if (this.geocodingProviderSelect) {
                this.geocodingProviderSelect.value = geocoding.provider || 'nominatim';
                setVal('opencage-api-key', geocoding.opencage_api_key || '');
                setVal('google-maps-api-key', geocoding.google_maps_api_key || '');
                this.toggleGeocodingProviderFields();
            }

            this.weatherSettings.load(config.weather || {});
            this.remoteControlSettings.load(config.remote_control || {}, config.security || {});
            this.updateSettings.load(config.update_check || {});
            this.serviceSettings.load(config.service_reminder || {});
            this.databaseSettings.load(config.database || {});

            const mqtt = config.mqtt || {};
            setCheck('mqtt-enabled', mqtt.enabled || false);
            setVal('mqtt-host', mqtt.host || mqtt.broker || '');
            setVal('mqtt-port', mqtt.port || 1883);
            setVal('mqtt-username', mqtt.username || '');
            setVal('mqtt-password', mqtt.password || '');
            setVal('mqtt-base-topic', mqtt.base_topic || '');
            setVal('mqtt-discovery-prefix', mqtt.discovery_prefix || 'homeassistant');
            setCheck('mqtt-ha-extras', mqtt.ha_extras === true);

            const enabledSensors = mqtt.enabled_sensors || {};
            document.querySelectorAll('#mqtt-sensor-selection input[type="checkbox"]').forEach((cb) => {
                cb.checked = enabledSensors[cb.dataset.sensorKey] === true;
            });
            return config;
        } catch (err) {
            console.error(`Failed to load settings: ${err.message}`, err);
            window.showStatusMessage(this.pollingStatusMessage, `Failed to load settings: ${err.message}`, 'error');
            return null;
        }
    }

    bindEvents() {
        if (this.langSelect) {
            this.langSelect.value = localStorage.getItem('language') || 'en';
            this.langSelect.addEventListener('change', async (event) => {
                const newLang = event.target.value;
                localStorage.setItem('language', newLang);
                if (window.i18n) {
                    window.i18n.locale = newLang;
                    await window.i18n.init();
                }
                window.dispatchEvent(new Event('languageChanged'));
                window.dispatchEvent(new Event('themeChanged'));
            });
        }

        document.querySelectorAll('input[name="poll_mode"]').forEach((radio) => {
            radio.addEventListener('change', () => this.togglePollingInputs());
        });
        document.getElementById('charging-poll-enabled')?.addEventListener('change', () => this.togglePollingInputs());

        if (this.geocodingProviderSelect) {
            this.geocodingProviderSelect.addEventListener('change', () => this.toggleGeocodingProviderFields());
        }

        if (this.credentialsForm) {
            this.credentialsForm.addEventListener('submit', async (event) => {
                event.preventDefault();
                const username = this.usernameInput ? this.usernameInput.value : '';
                const password = this.passwordInput ? this.passwordInput.value : '';

                if (!password) {
                    window.showStatusMessage(this.credentialsMessage, 'Password is required to save credentials.', 'error');
                    return;
                }

                try {
                    const result = await window.apiClient.postJson('api/credentials', { username, password });
                    window.showStatusMessage(this.credentialsMessage, result.message, 'success');
                    if (this.passwordInput) this.passwordInput.value = '';

                    window.showStatusMessage(this.credentialsMessage, 'Credentials saved. Triggering data fetch...', 'info');
                    try {
                        await window.apiClient.postJson('api/force_poll');
                        window.showStatusMessage(this.credentialsMessage, 'Data fetch completed successfully!', 'success');
                    } catch (pollError) {
                        console.error('Data fetch after credentials save failed:', pollError);
                        window.showStatusMessage(this.credentialsMessage, `Data fetch failed: ${pollError.message}`, 'error');
                    }
                } catch (err) {
                    console.error('Failed to save credentials:', err);
                    window.showStatusMessage(this.credentialsMessage, `Error: ${err.message}`, 'error');
                }
            });
        }

        if (this.pollingSettingsForm) {
            this.pollingSettingsForm.addEventListener('submit', async (event) => {
                event.preventDefault();
                const formData = new FormData(this.pollingSettingsForm);
                const newSettings = {
                    web_server: {
                        polling: {
                            mode: formData.get('poll_mode'),
                            interval_seconds: parseInt(formData.get('interval_seconds'), 10),
                            fixed_time: formData.get('fixed_time'),
                            charging_poll_enabled: formData.has('charging_poll_enabled'),
                            charging_interval_seconds: Math.max(60, parseInt(formData.get('charging_interval_seconds'), 10) || 900),
                        },
                    },
                };
                try {
                    await window.apiClient.saveConfig(newSettings, this.pollingStatusMessage);
                } catch (err) {
                    console.error('Failed to save polling settings:', err);
                }
            });
        }

        if (this.apiRetriesForm) {
            this.apiRetriesForm.addEventListener('submit', async (event) => {
                event.preventDefault();
                const formData = new FormData(this.apiRetriesForm);
                const newSettings = {
                    api_retries: parseInt(formData.get('api_retries'), 10),
                    api_retry_delay_seconds: parseInt(formData.get('api_retry_delay_seconds'), 10),
                };
                try {
                    await window.apiClient.saveConfig(newSettings, this.apiRetriesStatusMessage);
                } catch (err) {
                    console.error('Failed to save API retry settings:', err);
                }
            });
        }

        if (this.displaySettingsForm) {
            this.displaySettingsForm.addEventListener('submit', async (event) => {
                event.preventDefault();
                const formData = new FormData(this.displaySettingsForm);
                const newSettings = { unit_system: formData.get('unit_system') };
                try {
                    await window.apiClient.saveConfig(newSettings, this.displayStatusMessage);
                } catch (err) {
                    console.error('Failed to save display settings:', err);
                }
            });
        }

        if (this.timezoneSettingsForm) {
            this.timezoneSettingsForm.addEventListener('submit', async (event) => {
                event.preventDefault();
                const formData = new FormData(this.timezoneSettingsForm);
                const newSettings = { timezone: formData.get('timezone') };
                try {
                    await window.apiClient.saveConfig(newSettings, this.timezoneStatusMessage);
                } catch (err) {
                    console.error('Failed to save timezone settings:', err);
                }
            });
        }

        if (this.geocodingSettingsForm) {
            this.geocodingSettingsForm.addEventListener('submit', async (event) => {
                event.preventDefault();
                const getVal = (id) => document.getElementById(id)?.value || '';
                const getCheck = (id) => document.getElementById(id)?.checked || false;

                const newSettings = {
                    reverse_geocode_enabled: getCheck('reverse-geocode-enabled'),
                    fetch_full_trip_route: getCheck('fetch-full-route'),
                    geocoding: {
                        provider: this.geocodingProviderSelect ? this.geocodingProviderSelect.value : 'nominatim',
                        opencage_api_key: getVal('opencage-api-key'),
                        google_maps_api_key: getVal('google-maps-api-key'),
                    },
                };
                try {
                    await window.apiClient.saveConfig(newSettings, this.geocodingStatusMessage);
                } catch (err) {
                    console.error('Failed to save geocoding settings:', err);
                }
            });
        }

        if (this.mqttSettingsForm) {
            this.mqttSettingsForm.addEventListener('submit', async (event) => {
                event.preventDefault();
                const newSettings = {
                    mqtt: this.collectMqttSettings(false),
                };
                try {
                    await window.apiClient.saveConfig(newSettings, this.mqttStatusMessage);
                } catch (err) {
                    console.error('Failed to save MQTT settings:', err);
                }
            });
        }

        if (this.mqttTestBtn) {
            this.mqttTestBtn.addEventListener('click', async () => {
                window.showStatusMessage(
                    this.mqttStatusMessage,
                    'Testing MQTT connection with current settings...',
                    'info'
                );
                const testSettings = this.collectMqttSettings(true);
                try {
                    const result = await window.apiClient.postJson('api/mqtt/test', testSettings);
                    window.showStatusMessage(this.mqttStatusMessage, result.message, 'success');
                } catch (err) {
                    console.error('MQTT connection test failed:', err);
                    window.showStatusMessage(this.mqttStatusMessage, `Error: ${err.message}`, 'error');
                }
            });
        }

        if (this.backfillGeocodeBtn) {
            this.backfillGeocodeBtn.addEventListener('click', async () => {
                this.backfillGeocodeBtn.disabled = true;
                window.showStatusMessage(
                    this.geocodingStatusMessage,
                    'Starting geocoding backfill. This may take some time.',
                    'info'
                );
                try {
                    const result = await window.apiClient.postJson('api/backfill_geocoding');
                    window.showStatusMessage(this.geocodingStatusMessage, result.message, 'success');
                } catch (err) {
                    console.error('Geocoding backfill failed:', err);
                    window.showStatusMessage(this.geocodingStatusMessage, `Error: ${err.message}`, 'error');
                } finally {
                    this.backfillGeocodeBtn.disabled = false;
                }
            });
        }

        if (this.forceRegeocodeBtn) {
            this.forceRegeocodeBtn.addEventListener('click', async () => {
                if (!confirm('Are you sure you want to re-geocode ALL trips? This might take a long time and consume API quota.')) {
                    return;
                }
                this.forceRegeocodeBtn.disabled = true;
                window.showStatusMessage(
                    this.geocodingStatusMessage,
                    'Starting forced geocoding for all trips. This will take a while.',
                    'info'
                );
                try {
                    const result = await window.apiClient.postJson('api/backfill_geocoding?force_all=true');
                    window.showStatusMessage(this.geocodingStatusMessage, result.message, 'success');
                } catch (err) {
                    console.error('Forced re-geocoding failed:', err);
                    window.showStatusMessage(this.geocodingStatusMessage, `Error: ${err.message}`, 'error');
                } finally {
                    this.forceRegeocodeBtn.disabled = false;
                }
            });
        }
    }
}

document.addEventListener('DOMContentLoaded', () => {
    const page = new SettingsPage();
    page.init();
});
