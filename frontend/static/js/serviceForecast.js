(function () {
    const DISMISS_STORAGE_KEY = 'serviceReminderDismissed';
    const TOAST_SESSION_KEY = 'serviceReminderShown';
    const ALERT_STATUSES = ['due_soon', 'overdue'];

    const t = (key, fallback, placeholders = {}) => {
        const text = window.i18n ? window.i18n.t(key, placeholders) : key;
        if (text !== key) return text;
        return Object.entries(placeholders).reduce((acc, [name, value]) => acc.replace(`{${name}}`, value), fallback);
    };

    /** Web storage can throw when blocked by the browser; treat that as "nothing stored". */
    const safeStorage = (storageName) => ({
        get(key) {
            try {
                return window[storageName].getItem(key);
            } catch (err) {
                console.warn(`${storageName} unavailable:`, err);
                return null;
            }
        },
        set(key, value) {
            try {
                window[storageName].setItem(key, value);
            } catch (err) {
                console.warn(`${storageName} unavailable:`, err);
            }
        },
    });

    /** Locale and unit aware formatting of canonical km values and ISO dates. */
    class MileageFormat {
        static flags() {
            return window.unitFormatter.getUnitFlags();
        }

        static unit(flags = MileageFormat.flags()) {
            return flags.isImperial ? 'mi' : 'km';
        }

        /** Canonical km to the display unit (km or mi). */
        static toDisplay(km, flags = MileageFormat.flags()) {
            if (km === null || km === undefined || Number.isNaN(km)) return null;
            return window.unitFormatter.convertDistance(km, flags.isImperial);
        }

        /** Display unit (km or mi) back to canonical km. */
        static toKm(value, flags = MileageFormat.flags()) {
            if (value === null || value === undefined || Number.isNaN(value)) return null;
            return flags.isImperial ? value / window.unitFormatter.KM_TO_MI : value;
        }

        static number(value, decimals = 0) {
            try {
                return new Intl.NumberFormat(window.i18n?.locale || undefined, {
                    maximumFractionDigits: decimals,
                    minimumFractionDigits: decimals,
                }).format(value);
            } catch (err) {
                console.warn('Number formatting failed:', err);
                return value.toFixed(decimals);
            }
        }

        static distance(km, decimals = 0, flags = MileageFormat.flags()) {
            const value = MileageFormat.toDisplay(km, flags);
            if (value === null) return '–';
            return `${MileageFormat.number(value, decimals)} ${MileageFormat.unit(flags)}`;
        }

        static date(iso, options = { day: 'numeric', month: 'short', year: 'numeric' }) {
            if (!iso) return '–';
            return window.safeLocaleDateString(`${iso.slice(0, 10)}T12:00:00Z`, window.i18n?.locale || undefined, {
                ...options,
                timeZone: 'UTC',
            });
        }
    }

    /** Turns a service forecast from the API into user-facing text (shared by the card and the toast). */
    class ServiceForecastText {
        static statusLabel(status) {
            switch (status) {
                case 'ok': return t('analytics.service_status_ok', 'On track');
                case 'due_soon': return t('analytics.service_status_due_soon', 'Due soon');
                case 'overdue': return t('analytics.service_status_overdue', 'Overdue');
                default: return t('analytics.service_status_unknown', 'No data');
            }
        }

        static remaining(forecast) {
            if (forecast.remaining_km === null || forecast.remaining_km === undefined) return null;
            const distance = MileageFormat.distance(Math.abs(forecast.remaining_km));
            return forecast.remaining_km <= 0
                ? t('analytics.service_overdue_by', 'Overdue by {distance}', { distance })
                : t('analytics.service_remaining', '{distance} to go', { distance });
        }

        static dueSentence(forecast) {
            if (!forecast.due_date) return '';
            const date = MileageFormat.date(forecast.due_date);
            return forecast.due_reason === 'time'
                ? t('analytics.service_due_by_time', 'Time limit reached on {date}.', { date })
                : t('analytics.service_due_by_distance', 'Expected around {date}.', { date });
        }

        static reminderMessage(forecast) {
            const vehicle = forecast.alias || forecast.vin;
            const remaining = ServiceForecastText.remaining(forecast);
            const key = forecast.status === 'overdue' ? 'analytics.service_toast_overdue' : 'analytics.service_toast_due_soon';
            const fallback = forecast.status === 'overdue'
                ? 'Service overdue for {vehicle}.'
                : 'Service due soon for {vehicle}.';
            return [t(key, fallback, { vehicle }), remaining, ServiceForecastText.dueSentence(forecast)]
                .filter(Boolean)
                .join(' ');
        }

        /** Identifies one reminder: a dismissal holds until the status, threshold or time limit changes. */
        static reminderKey(forecast) {
            return [forecast.vin, forecast.status, forecast.next_due_km, forecast.time_due_date].join('|');
        }
    }

    /** Shows a toast on any page when a vehicle's service is due soon or overdue. */
    class ServiceReminderNotifier {
        constructor() {
            this.local = safeStorage('localStorage');
            this.session = safeStorage('sessionStorage');
        }

        readDismissed() {
            try {
                return JSON.parse(this.local.get(DISMISS_STORAGE_KEY) || '{}') || {};
            } catch (err) {
                console.warn('Ignoring unreadable dismissed service reminders:', err);
                return {};
            }
        }

        dismiss(forecast) {
            const dismissed = this.readDismissed();
            dismissed[forecast.vin] = ServiceForecastText.reminderKey(forecast);
            this.local.set(DISMISS_STORAGE_KEY, JSON.stringify(dismissed));
            return true;
        }

        shouldNotify(forecast, dismissed, shown) {
            if (!forecast.notify || !ALERT_STATUSES.includes(forecast.status)) return false;
            const key = ServiceForecastText.reminderKey(forecast);
            return dismissed[forecast.vin] !== key && !shown.includes(key);
        }

        async init() {
            try {
                const waitForI18n = window.waitForTranslations ? window.waitForTranslations() : Promise.resolve();
                // Distances need the configured unit system, which not every page has loaded yet.
                const configReady = window.appConfig?.unit_system ? Promise.resolve() : window.apiClient.loadAppConfig();
                const [forecasts] = await Promise.all([
                    window.apiClient.getJson('api/analytics/service_forecasts'),
                    waitForI18n,
                    configReady,
                ]);
                this.notify(Array.isArray(forecasts) ? forecasts : []);
            } catch (err) {
                console.error('Failed to load service reminders:', err);
            }
        }

        notify(forecasts) {
            if (!window.showToast) return;
            const dismissed = this.readDismissed();
            const shown = (this.session.get(TOAST_SESSION_KEY) || '').split('\n').filter(Boolean);
            forecasts.filter((f) => this.shouldNotify(f, dismissed, shown)).forEach((forecast) => {
                shown.push(ServiceForecastText.reminderKey(forecast));
                const actions = [{ label: t('analytics.service_dismiss', 'Dismiss'), onClick: () => this.dismiss(forecast) }];
                if (!/(?:^|\/)analytics\/?$/.test(window.location.pathname)) {
                    actions.unshift({
                        label: t('analytics.service_view', 'View forecast'),
                        onClick: () => { window.location.assign('analytics'); },
                    });
                }
                window.showToast(ServiceForecastText.reminderMessage(forecast), forecast.status === 'overdue' ? 'error' : 'info', true, actions);
            });
            this.session.set(TOAST_SESSION_KEY, shown.join('\n'));
        }
    }

    window.MileageFormat = MileageFormat;
    window.ServiceForecastText = ServiceForecastText;
    window.ServiceReminderNotifier = ServiceReminderNotifier;
    document.addEventListener('DOMContentLoaded', () => {
        window.serviceReminder = new ServiceReminderNotifier();
        window.serviceReminder.init();
    });
})();
