class LogsPage {
    constructor() {
        this.logStream = new window.LogStreamController('log-content', 1000);
        this.rawViewer = new window.RawResponseViewer();

        this.saveRawCheckbox = document.getElementById('save-raw-responses');
        this.rawRetentionGroup = document.getElementById('raw-retention-group');
        this.rawRetentionSelect = document.getElementById('raw-responses-retention');
        this.appLogLevelSelect = document.getElementById('app-log-level');
        this.logHistorySizeInput = document.getElementById('log-history-size');
        this.saveLogSettingsBtn = document.getElementById('save-log-settings-btn');
        this.logSettingsStatusMessage = document.getElementById('log-settings-status-message');
    }

    async init() {
        this.logStream.connect();
        this.rawViewer.init();
        this.bindEvents();
        await this.loadLogSettings();
    }

    bindEvents() {
        if (this.saveRawCheckbox) {
            this.saveRawCheckbox.addEventListener('change', () => {
                const isChecked = this.saveRawCheckbox.checked;
                if (this.rawRetentionGroup) {
                    this.rawRetentionGroup.classList.toggle('hidden', !isChecked);
                }
                this.rawViewer.setVisible(isChecked);
            });
        }

        if (this.saveLogSettingsBtn) {
            this.saveLogSettingsBtn.addEventListener('click', () => this.saveLogSettings());
        }
    }

    async loadLogSettings() {
        try {
            const config = await window.apiClient.loadAppConfig();
            const levels = config.logging?.levels || {};
            if (this.appLogLevelSelect) {
                this.appLogLevelSelect.value = levels.app || 'INFO';
            }
            if (this.logHistorySizeInput) {
                this.logHistorySizeInput.value = config.log_history_size || 200;
            }
            if (this.saveRawCheckbox) {
                const enabled = config.save_raw_responses === true;
                this.saveRawCheckbox.checked = enabled;
                if (this.rawRetentionGroup) {
                    this.rawRetentionGroup.classList.toggle('hidden', !enabled);
                }
                if (this.rawRetentionSelect) {
                    this.rawRetentionSelect.value = config.raw_responses_retention || 'always';
                }
                this.rawViewer.setVisible(enabled);
            }
        } catch (err) {
            console.error('Failed to load log settings:', err);
            window.showStatusMessage(this.logSettingsStatusMessage, `Failed to load settings: ${err.message}`, 'error');
        }
    }

    async saveLogSettings() {
        const appLogLevel = this.appLogLevelSelect ? this.appLogLevelSelect.value : 'INFO';
        const logHistorySize = this.logHistorySizeInput
            ? parseInt(this.logHistorySizeInput.value, 10)
            : 200;

        const newSettings = {
            logging: {
                levels: {
                    app: appLogLevel,
                },
            },
            log_history_size: logHistorySize,
            save_raw_responses: this.saveRawCheckbox ? this.saveRawCheckbox.checked : false,
            raw_responses_retention: this.rawRetentionSelect ? this.rawRetentionSelect.value : 'always',
        };

        try {
            await window.apiClient.saveConfig(newSettings, this.logSettingsStatusMessage);
        } catch (err) {
            console.error('Failed to save log settings:', err);
        }
    }
}

document.addEventListener('DOMContentLoaded', () => {
    const page = new LogsPage();
    page.init();
});
