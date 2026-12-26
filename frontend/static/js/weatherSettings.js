(function () {
    const FALLBACK_LOCATION = { lat: 52.52, lon: 13.405 };

    // C-struct-like provider specification: provider id -> API key input group/field (null = keyless).
    const PROVIDER_KEY_FIELDS = {
        open_meteo: null,
        visual_crossing: { groupId: 'visual-crossing-key-group', inputId: 'visual-crossing-api-key', configKey: 'visual_crossing_api_key' },
        openweathermap: { groupId: 'openweathermap-key-group', inputId: 'openweathermap-api-key', configKey: 'openweathermap_api_key' },
    };

    const t = (key, fallback) => {
        const text = window.i18n ? window.i18n.t(key) : key;
        return text === key ? fallback : text;
    };

    /** Settings page section for weather history provider configuration, testing and backfill. */
    class WeatherSettingsPanel {
        constructor() {
            this.form = document.getElementById('weather-settings-form');
            this.enabledInput = document.getElementById('weather-enabled');
            this.providerSelect = document.getElementById('weather-provider');
            this.statusEl = document.getElementById('weather-status-message');
            this.testBtn = document.getElementById('test-weather-btn');
            this.backfillBtn = document.getElementById('backfill-weather-btn');
            this.forceBtn = document.getElementById('force-reweather-btn');
        }

        load(weatherCfg) {
            if (!this.form) return;
            this.enabledInput.checked = weatherCfg.enabled !== false;
            this.providerSelect.value = PROVIDER_KEY_FIELDS[weatherCfg.provider] !== undefined
                ? weatherCfg.provider
                : 'open_meteo';
            Object.values(PROVIDER_KEY_FIELDS).filter(Boolean).forEach((spec) => {
                const input = document.getElementById(spec.inputId);
                if (input) input.value = weatherCfg[spec.configKey] || '';
            });
            this.toggleKeyFields();
            this.refreshStatus();
        }

        toggleKeyFields() {
            const provider = this.providerSelect?.value;
            Object.entries(PROVIDER_KEY_FIELDS).forEach(([id, spec]) => {
                if (spec) document.getElementById(spec.groupId)?.classList.toggle('hidden', id !== provider);
            });
        }

        collectSettings() {
            const settings = {
                enabled: Boolean(this.enabledInput?.checked),
                provider: this.providerSelect?.value || 'open_meteo',
            };
            Object.values(PROVIDER_KEY_FIELDS).filter(Boolean).forEach((spec) => {
                settings[spec.configKey] = document.getElementById(spec.inputId)?.value || '';
            });
            return settings;
        }

        async refreshStatus() {
            try {
                const status = await window.apiClient.getJson('/api/weather_status');
                if (status.pending > 0) {
                    window.showStatusMessage(
                        this.statusEl,
                        `${status.pending} / ${status.total} ${t('settings.weather_pending', 'trips without outdoor temperature.')}`,
                        'info',
                        0
                    );
                }
            } catch (err) {
                console.error('Failed to load weather status:', err);
                window.showErrorToast?.(`Failed to load weather status: ${err.message}`);
            }
        }

        async latestVehicleLocation() {
            try {
                const vehicles = await window.apiClient.getJson('/api/vehicles');
                const located = (vehicles || []).map((v) => v.dashboard || {})
                    .find((d) => window.hasCoordinates(d.latitude, d.longitude));
                return located ? { lat: Number(located.latitude), lon: Number(located.longitude) } : FALLBACK_LOCATION;
            } catch (err) {
                console.error('Failed to read cached vehicle location, using fallback coordinates:', err);
                return FALLBACK_LOCATION;
            }
        }

        /** Disables a button while an async action runs (keeps its translated label intact). */
        async runAction(button, action) {
            if (button) button.disabled = true;
            try {
                await action();
            } catch (err) {
                console.error('Weather settings action failed:', err);
                window.showStatusMessage(this.statusEl, `Error: ${err.message}`, 'error');
            } finally {
                if (button) button.disabled = false;
            }
        }

        async save() {
            try {
                await window.apiClient.saveConfig({ weather: this.collectSettings() }, this.statusEl);
                this.refreshStatus();
            } catch (err) {
                // saveConfig already surfaced the error toast/status; only log here.
                console.error('Failed to save weather settings:', err);
            }
        }

        async test() {
            const settings = this.collectSettings();
            const location = await this.latestVehicleLocation();
            const result = await window.apiClient.postJson('/api/weather/test', {
                lat: location.lat,
                lon: location.lon,
                provider: settings.provider,
                visual_crossing_api_key: settings.visual_crossing_api_key,
                openweathermap_api_key: settings.openweathermap_api_key,
            });
            const uf = window.unitFormatter;
            const { isFahrenheit } = uf.getUnitFlags();
            const temp = uf.convertTemperature(result.temperature_c, isFahrenheit);
            const unit = uf.getLabels().temperature;
            window.showStatusMessage(
                this.statusEl,
                `${result.provider}: ${temp.toFixed(1)} ${unit} @ ${location.lat.toFixed(3)}, ${location.lon.toFixed(3)}`,
                'success'
            );
        }

        async backfill(forceAll) {
            const result = await window.apiClient.postJson(`/api/backfill_weather${forceAll ? '?force_all=true' : ''}`);
            window.showStatusMessage(this.statusEl, result.message, 'success');
        }

        bind() {
            if (!this.form) return;
            this.providerSelect?.addEventListener('change', () => this.toggleKeyFields());
            window.addEventListener('databaseReplaced', () => {
                window.clearStatusMessage(this.statusEl); // refreshStatus() only writes if there are pending trips.
                this.refreshStatus();
            });
            this.form.addEventListener('submit', (event) => {
                event.preventDefault();
                const submitBtn = this.form.querySelector('button[type="submit"]');
                this.runAction(submitBtn, () => this.save());
            });
            this.testBtn?.addEventListener('click', () => this.runAction(this.testBtn, () => this.test()));
            this.backfillBtn?.addEventListener('click', () => this.runAction(this.backfillBtn, () => this.backfill(false)));
            this.forceBtn?.addEventListener('click', () => {
                const question = t('settings.weather_force_confirm',
                    'Re-fetch the outdoor temperature for ALL trips? This may take a while and consume API quota.');
                if (!confirm(question)) return;
                this.runAction(this.forceBtn, () => this.backfill(true));
            });
        }
    }

    window.WeatherSettingsPanel = WeatherSettingsPanel;
})();
