(function () {
    const REFRESH_DELAY_LIMITS = { min: 5, max: 120, fallback: 15 };

    // C-struct-like checkbox specification: input id -> remote_control config key and default value.
    const CHECKBOX_FIELDS = [
        { inputId: 'remote-allow-locks', configKey: 'allow_locks', defaultValue: true },
        { inputId: 'remote-allow-climate', configKey: 'allow_climate', defaultValue: true },
        { inputId: 'remote-confirm-actions', configKey: 'confirm_actions', defaultValue: true },
        { inputId: 'remote-auto-refresh', configKey: 'auto_refresh_after_command', defaultValue: true },
        { inputId: 'remote-allow-mqtt-commands', configKey: 'allow_mqtt_commands', defaultValue: false },
    ];

    /** Settings page section for the opt-in vehicle write-back (remote control) permissions. */
    class RemoteControlSettingsPanel {
        constructor() {
            this.form = document.getElementById('remote-control-settings-form');
            this.enabledInput = document.getElementById('remote-control-enabled');
            this.optionsFieldset = document.getElementById('remote-control-options');
            this.autoRefreshInput = document.getElementById('remote-auto-refresh');
            this.delayInput = document.getElementById('remote-refresh-delay');
            this.statusEl = document.getElementById('remote-control-status-message');
        }

        load(remoteCfg) {
            if (!this.form) return;
            this.enabledInput.checked = remoteCfg.enabled === true;
            CHECKBOX_FIELDS.forEach((spec) => {
                const input = document.getElementById(spec.inputId);
                if (input) input.checked = remoteCfg[spec.configKey] !== undefined ? remoteCfg[spec.configKey] === true : spec.defaultValue;
            });
            this.delayInput.value = this.clampDelay(remoteCfg.refresh_delay_seconds);
            this.toggleSubOptions();
        }

        clampDelay(value) {
            const delay = parseInt(value, 10);
            if (Number.isNaN(delay)) return REFRESH_DELAY_LIMITS.fallback;
            return Math.min(REFRESH_DELAY_LIMITS.max, Math.max(REFRESH_DELAY_LIMITS.min, delay));
        }

        /** Sub-options only apply while write-back is enabled; the delay only while auto refresh is on. */
        toggleSubOptions() {
            const enabled = Boolean(this.enabledInput?.checked);
            if (this.optionsFieldset) {
                this.optionsFieldset.disabled = !enabled;
                this.optionsFieldset.classList.toggle('is-disabled', !enabled);
            }
            if (this.delayInput) this.delayInput.disabled = !enabled || !this.autoRefreshInput?.checked;
        }

        collectSettings() {
            const settings = {
                enabled: Boolean(this.enabledInput?.checked),
                refresh_delay_seconds: this.clampDelay(this.delayInput?.value),
            };
            CHECKBOX_FIELDS.forEach((spec) => {
                settings[spec.configKey] = Boolean(document.getElementById(spec.inputId)?.checked);
            });
            return settings;
        }

        async save() {
            const submitBtn = this.form.querySelector('button[type="submit"]');
            if (submitBtn) submitBtn.disabled = true;
            try {
                const settings = this.collectSettings();
                await window.apiClient.saveConfig({ remote_control: settings }, this.statusEl);
                this.delayInput.value = settings.refresh_delay_seconds;
            } catch (err) {
                // saveConfig already surfaced the error toast/status; only log here.
                console.error('Failed to save remote control settings:', err);
            } finally {
                if (submitBtn) submitBtn.disabled = false;
            }
        }

        bind() {
            if (!this.form) return;
            this.enabledInput?.addEventListener('change', () => this.toggleSubOptions());
            this.autoRefreshInput?.addEventListener('change', () => this.toggleSubOptions());
            this.form.addEventListener('submit', (event) => {
                event.preventDefault();
                this.save();
            });
        }
    }

    window.RemoteControlSettingsPanel = RemoteControlSettingsPanel;
})();
