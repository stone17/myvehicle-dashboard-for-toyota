(function () {
    const AVG_MONTH_DAYS = 365.25 / 12;
    const STATUS_CLASSES = ['status-ok', 'status-due_soon', 'status-overdue', 'status-unknown'];

    // C-struct-like form field specs: distance fields are edited in the display unit, stored in km.
    const FORM_FIELDS = [
        { key: 'interval_km', id: 'service-interval-km', isDistance: true },
        { key: 'interval_months', id: 'service-interval-months', isInteger: true },
        { key: 'last_service_km', id: 'service-last-km', isDistance: true },
        { key: 'last_service_date', id: 'service-last-date', isDate: true },
        { key: 'warn_days', id: 'service-warn-days', isInteger: true },
        { key: 'warn_km', id: 'service-warn-km', isDistance: true },
    ];

    const t = (key, fallback, placeholders = {}) => {
        const text = window.i18n ? window.i18n.t(key, placeholders) : key;
        if (text !== key) return text;
        return Object.entries(placeholders).reduce((acc, [name, value]) => acc.replace(`{${name}}`, value), fallback);
    };

    /** Typical distance per calendar month (12 bars) behind the seasonal forecast. */
    class SeasonalProfileChart extends window.AnalyticsChartClasses.BaseAnalyticsChart {
        render(config) {
            const palette = this.prepare(config);
            const { values, currentMonth, unitLabel } = config;
            const labels = window.analyticsMetrics.localizedNames(12, (i) => new Date(Date.UTC(2024, i, 1)), { month: 'narrow' });
            this.chart = new Chart(this.canvas, {
                type: 'bar',
                data: {
                    labels,
                    datasets: [{
                        data: values,
                        backgroundColor: values.map((_v, i) => (i === currentMonth ? '#2563eb' : 'rgba(100, 116, 139, 0.45)')),
                        borderWidth: 0,
                    }],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    animation: { duration: 200 },
                    plugins: {
                        legend: { display: false },
                        tooltip: {
                            callbacks: {
                                label: (ctx) => (ctx.parsed.y === null ? null : `${window.MileageFormat.number(ctx.parsed.y, 0)} ${unitLabel}`),
                            },
                        },
                    },
                    scales: {
                        x: { grid: { display: false } },
                        y: { beginAtZero: true, ticks: { maxTicksLimit: 3 }, grid: { color: palette.gridColor } },
                    },
                },
            });
        }
    }

    /** "Next service" card: forecast summary, seasonal pattern and the per-vehicle service plan form. */
    class ServiceForecastCard {
        constructor(root, { onSaved }) {
            this.root = root;
            this.onSaved = onSaved;
            this.data = null;
            const q = (sel) => root.querySelector(sel);
            this.el = {
                badge: q('#service-status-badge'),
                editBtn: q('#service-edit-btn'),
                body: q('#service-forecast-body'),
                message: q('#service-forecast-message'),
                details: q('#service-forecast-details'),
                headline: q('#service-remaining'),
                headlineSub: q('#service-remaining-sub'),
                progress: q('#service-progress'),
                progressFill: q('#service-progress-fill'),
                expected: q('#service-expected'),
                range: q('#service-range'),
                timeDue: q('#service-time-due'),
                anchor: q('#service-anchor'),
                note: q('#service-note'),
                seasonalWrap: q('#service-seasonal-wrap'),
                seasonalHint: q('#service-seasonal-hint'),
                form: q('#service-plan-form'),
                notify: q('#service-notify'),
                cancelBtn: q('#service-cancel-btn'),
                status: q('#service-plan-status'),
                unitLabels: root.querySelectorAll('[data-service-distance-unit]'),
            };
            this.seasonalChart = new SeasonalProfileChart(q('#service-seasonal-chart'));
        }

        bind() {
            this.el.editBtn.addEventListener('click', () => this.toggleForm());
            this.el.cancelBtn.addEventListener('click', () => this.toggleForm(false));
            this.el.form.addEventListener('submit', (event) => {
                event.preventDefault();
                this.save();
            });
        }

        // --- Rendering -----------------------------------------------------------

        showMessage(text) {
            this.el.message.textContent = text;
            this.el.message.classList.remove('hidden');
            this.el.details.classList.add('hidden');
        }

        setBadge(status) {
            this.el.badge.classList.remove(...STATUS_CLASSES);
            this.el.badge.classList.toggle('hidden', !status);
            if (!status) return;
            this.el.badge.classList.add(`status-${status}`);
            this.el.badge.textContent = window.ServiceForecastText.statusLabel(status);
        }

        render(data) {
            this.data = data;
            const service = data?.service;
            this.el.editBtn.classList.toggle('hidden', !service || window.isViewOnly());
            if (!service) {
                this.toggleForm(false);
                this.setBadge(null);
                this.showMessage(t('analytics.service_select_vehicle', 'Select a single vehicle to see its service forecast.'));
                this.seasonalChart.destroy();
                this.el.seasonalWrap.classList.add('hidden');
                return;
            }

            this.setBadge(service.status);
            this.renderSeasonal(data.seasonal);
            if (service.odometer_km === null && !service.time_due_date) {
                this.showMessage(t('analytics.service_no_odometer', 'No odometer reading stored yet. The forecast appears after the next data update.'));
                return;
            }
            this.el.message.classList.add('hidden');
            this.el.details.classList.remove('hidden');
            this.renderHeadline(service);
            this.renderFacts(service);
        }

        renderHeadline(service) {
            const fmt = window.MileageFormat;
            this.el.headline.textContent = window.ServiceForecastText.remaining(service)
                || t('analytics.service_interval_not_set', 'No distance interval set');
            const sub = [];
            if (service.next_due_km !== null) sub.push(t('analytics.service_at', 'Service at {distance}', { distance: fmt.distance(service.next_due_km) }));
            if (service.odometer_km !== null) sub.push(t('analytics.service_odometer', 'Odometer {distance}', { distance: fmt.distance(service.odometer_km) }));
            this.el.headlineSub.textContent = sub.join(' · ');

            const canShowProgress = service.interval_km && service.next_due_km !== null && service.odometer_km !== null;
            this.el.progress.classList.toggle('hidden', !canShowProgress);
            if (canShowProgress) {
                const done = (service.odometer_km - (service.next_due_km - service.interval_km)) / service.interval_km;
                const pct = Math.max(0, Math.min(1, done)) * 100;
                this.el.progressFill.style.width = `${pct.toFixed(1)}%`;
                this.el.progress.className = `service-progress status-${service.status}`;
                this.el.progress.setAttribute('aria-valuenow', pct.toFixed(0));
            }
        }

        methodLabel(service) {
            if (service.projection_method === 'seasonal') return t('analytics.service_method_seasonal', 'seasonal pace');
            if (service.pace) return t('analytics.service_method_window', '{days}-day pace', { days: service.pace.window_days });
            return '';
        }

        renderFacts(service) {
            const fmt = window.MileageFormat;
            const method = this.methodLabel(service);
            this.el.expected.textContent = service.projected_date
                ? `${fmt.date(service.projected_date)}${method ? ` (${method})` : ''}`
                : t('analytics.service_not_enough_trips', 'Not enough trips yet');
            this.el.range.textContent = service.projected_earliest && service.projected_latest
                && service.projected_earliest !== service.projected_latest
                ? `${fmt.date(service.projected_earliest)} – ${fmt.date(service.projected_latest)}`
                : '–';
            this.el.timeDue.textContent = service.time_due_date
                ? fmt.date(service.time_due_date)
                : t('analytics.service_no_time_limit', 'Not set (needs last service date)');

            const anchorParts = [];
            if (service.anchor_km !== null) anchorParts.push(fmt.distance(service.anchor_km));
            if (service.anchor_date) anchorParts.push(fmt.date(service.anchor_date));
            if (service.anchor_source === 'service_history') {
                const category = service.history_anchor?.category;
                const source = t('analytics.service_from_history', 'from service history');
                anchorParts.push(category ? `${source} (${category})` : source);
            }
            const categories = service.history_categories || [];
            const fallback = categories.length
                ? t('analytics.service_anchor_no_history', 'No {categories} record in the service history: assuming services at every {distance}', {
                    categories: categories.join('/'),
                    distance: fmt.distance(service.interval_km),
                })
                : t('analytics.service_anchor_unknown', 'Unknown: assuming services at every {distance}', {
                    distance: fmt.distance(service.interval_km),
                });
            this.el.anchor.textContent = anchorParts.length ? anchorParts.join(' · ') : fallback;

            const notes = [];
            if (service.pace) {
                notes.push(t('analytics.service_pace_note', 'Recent pace: {distance}/day over {days} days.', {
                    distance: fmt.distance(service.pace.km_per_day, 1),
                    days: service.pace.window_days,
                }));
            }
            notes.push(t('analytics.service_warn_note', 'Reminder {days} days or {distance} ahead.', {
                days: service.warn_days,
                distance: fmt.distance(service.warn_km),
            }));
            this.el.note.textContent = notes.join(' ');
        }

        renderSeasonal(seasonal) {
            const perDay = seasonal?.km_per_day_by_month;
            const hasProfile = Array.isArray(perDay) && perDay.some((v) => v !== null);
            this.el.seasonalWrap.classList.remove('hidden');
            this.el.seasonalHint.classList.toggle('hidden', hasProfile);
            this.seasonalChart.canvas.parentElement.classList.toggle('hidden', !hasProfile);
            if (!hasProfile) {
                this.seasonalChart.destroy();
                return;
            }
            const flags = window.MileageFormat.flags();
            const values = perDay.map((v) => (v === null ? null : window.MileageFormat.toDisplay(v * AVG_MONTH_DAYS, flags)));
            this.seasonalChart.render({
                values,
                currentMonth: new Date().getMonth(),
                unitLabel: `${window.MileageFormat.unit(flags)} ${t('analytics.mileage_unit_month', 'per month')}`,
            });
        }

        // --- Service plan form -----------------------------------------------------

        toggleForm(forceOpen = null) {
            const open = forceOpen ?? this.el.form.classList.contains('hidden');
            if (open && !this.data?.service) return;
            this.el.form.classList.toggle('hidden', !open);
            this.el.body.classList.toggle('hidden', open);
            this.el.editBtn.setAttribute('aria-expanded', String(open));
            if (open) this.populateForm(this.data.service);
        }

        displayValue(field, value, flags) {
            if (value === null || value === undefined || value === '') return '';
            if (field.isDate) return String(value).slice(0, 10);
            const num = field.isDistance ? window.MileageFormat.toDisplay(Number(value), flags) : Number(value);
            return Number.isFinite(num) ? String(Math.round(num)) : '';
        }

        populateForm(service) {
            const flags = window.MileageFormat.flags();
            this.el.unitLabels.forEach((span) => { span.textContent = `(${window.MileageFormat.unit(flags)})`; });
            const configured = service.configured || {};
            const defaults = service.defaults || {};
            const history = service.history_anchor || {};
            const autoText = t('analytics.service_auto', 'auto');
            FORM_FIELDS.forEach((field) => {
                const input = this.root.querySelector(`#${field.id}`);
                input.value = this.displayValue(field, configured[field.key], flags);
                let fallback = defaults[field.key];
                if (field.key === 'last_service_km') fallback = history.km;
                if (field.key === 'last_service_date') fallback = history.date;
                const shown = this.displayValue(field, fallback, flags);
                input.placeholder = shown ? `${autoText}: ${shown}` : autoText;
                if (field.isDate) input.title = input.placeholder;
            });
            this.el.notify.checked = configured.notify ?? defaults.notify ?? true;
        }

        readForm() {
            const flags = window.MileageFormat.flags();
            const payload = { notify: Boolean(this.el.notify.checked) };
            FORM_FIELDS.forEach((field) => {
                const raw = this.root.querySelector(`#${field.id}`).value.trim();
                if (raw === '') {
                    payload[field.key] = null;
                } else if (field.isDate) {
                    payload[field.key] = raw;
                } else {
                    const num = Number(raw);
                    if (!Number.isFinite(num) || num < 0) {
                        throw new Error(t('analytics.service_invalid_number', 'Please enter a positive number.'));
                    }
                    const value = field.isDistance ? window.MileageFormat.toKm(num, flags) : num;
                    payload[field.key] = field.isInteger ? Math.round(value) : Math.round(value * 10) / 10;
                }
            });
            return payload;
        }

        async save() {
            const vin = this.data?.vin;
            if (!vin || vin === 'all') return;
            const submitBtn = this.el.form.querySelector('button[type="submit"]');
            submitBtn.disabled = true;
            try {
                const data = await window.apiClient.postJson(`/api/analytics/service_plan/${encodeURIComponent(vin)}`, this.readForm());
                this.toggleForm(false);
                window.showStatusMessage(this.el.status, t('analytics.service_saved', 'Service plan saved.'), 'success');
                this.onSaved?.(data);
            } catch (err) {
                console.error('Failed to save service plan:', err);
                window.showErrorToast?.(`${t('analytics.service_save_failed', 'Could not save the service plan')}: ${err.message}`);
            } finally {
                submitBtn.disabled = false;
            }
        }
    }

    window.ServiceForecastCard = ServiceForecastCard;
})();
