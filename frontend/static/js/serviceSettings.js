(function () {
    const t = (key, fallback, placeholders = {}) => {
        const text = window.i18n ? window.i18n.t(key, placeholders) : key;
        if (text !== key) return text;
        return Object.entries(placeholders).reduce((acc, [name, value]) => acc.replace(`{${name}}`, value), fallback);
    };

    // C-struct-like field specs: distances are edited in the display unit and stored in km.
    const NUMBER_FIELDS = [
        { key: 'interval_km', id: 'service-default-interval-km', isDistance: true, min: 1 },
        { key: 'interval_months', id: 'service-default-interval-months', isInteger: true, min: 0, emptyValue: 0 },
        { key: 'warn_days', id: 'service-default-warn-days', isInteger: true, min: 0, emptyValue: 0 },
        { key: 'warn_km', id: 'service-default-warn-km', isDistance: true, min: 0, emptyValue: 0 },
    ];

    /** Parses "MNT, xyz" into ['MNT', 'XYZ'] (upper-case, de-duplicated). */
    const parseCategories = (text) => Array.from(new Set(
        String(text || '').split(',').map((c) => c.trim().toUpperCase()).filter(Boolean)
    ));

    /** Settings page section with the global service reminder defaults and history categories. */
    class ServiceSettingsPanel {
        constructor() {
            this.form = document.getElementById('service-settings-form');
            this.notifyInput = document.getElementById('service-default-notify');
            this.categoriesInput = document.getElementById('service-history-categories');
            this.categoriesFound = document.getElementById('service-categories-found');
            this.statusEl = document.getElementById('service-settings-status');
            this.unitLabels = document.querySelectorAll('[data-service-unit]');
            this.available = [];
        }

        load(reminderCfg) {
            if (!this.form) return;
            const fmt = window.MileageFormat;
            const flags = fmt.flags();
            this.unitLabels.forEach((span) => { span.textContent = `(${fmt.unit(flags)})`; });
            NUMBER_FIELDS.forEach((field) => {
                const raw = reminderCfg[field.key];
                const input = document.getElementById(field.id);
                if (raw === null || raw === undefined || raw === '') {
                    input.value = '';
                    return;
                }
                const value = field.isDistance ? fmt.toDisplay(Number(raw), flags) : Number(raw);
                input.value = Number.isFinite(value) ? String(Math.round(value)) : '';
            });
            this.notifyInput.checked = reminderCfg.notify !== false;
            const categories = reminderCfg.history_categories;
            this.categoriesInput.value = Array.isArray(categories)
                ? categories.join(', ')
                : String(categories ?? 'MNT');
            this.loadAvailableCategories();
        }

        async loadAvailableCategories() {
            try {
                const data = await window.apiClient.getJson('/api/analytics/service_categories');
                this.available = data.available || [];
                this.renderAvailableCategories();
            } catch (err) {
                console.error('Failed to load service history categories:', err);
                this.categoriesFound.textContent = '';
            }
        }

        renderAvailableCategories() {
            if (!this.categoriesFound) return;
            if (this.available.length === 0) {
                this.categoriesFound.textContent = t(
                    'settings.service_categories_none',
                    'No service history stored yet. It is downloaded once a day during polling.'
                );
                return;
            }
            const list = this.available
                .map((item) => `${item.category || '?'} (${item.count})`)
                .join(', ');
            this.categoriesFound.textContent = t('settings.service_categories_found', 'Found in your service history: {list}', { list });
        }

        collect() {
            const flags = window.MileageFormat.flags();
            const settings = { notify: Boolean(this.notifyInput.checked) };
            NUMBER_FIELDS.forEach((field) => {
                const raw = document.getElementById(field.id).value.trim();
                if (raw === '' && field.emptyValue !== undefined) {
                    settings[field.key] = field.emptyValue;
                    return;
                }
                const num = Number(raw);
                if (raw === '' || !Number.isFinite(num) || num < field.min) {
                    throw new Error(t('settings.service_invalid', 'Please enter valid numbers for the service interval.'));
                }
                const value = field.isDistance ? window.MileageFormat.toKm(num, flags) : num;
                settings[field.key] = field.isInteger ? Math.round(value) : Math.round(value * 10) / 10;
            });
            settings.history_categories = parseCategories(this.categoriesInput.value);
            return { service_reminder: settings };
        }

        async save() {
            let payload;
            try {
                payload = this.collect();
            } catch (err) {
                window.showStatusMessage(this.statusEl, err.message, 'error');
                return;
            }
            try {
                await window.apiClient.saveConfig(payload, this.statusEl);
            } catch (err) {
                // saveConfig already surfaced the error; only log here.
                console.error('Failed to save service reminder settings:', err);
            }
        }

        bind() {
            if (!this.form) return;
            this.form.addEventListener('submit', (event) => {
                event.preventDefault();
                this.save();
            });
            window.addEventListener('i18nUpdated', () => this.renderAvailableCategories());
            window.addEventListener('databaseReplaced', () => this.loadAvailableCategories());
        }
    }

    window.ServiceSettingsPanel = ServiceSettingsPanel;
    window.parseServiceCategories = parseCategories;
})();
