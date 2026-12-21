(function () {
    const HEATING_KEYS = ['steering_heater', 'front_defroster', 'rear_defogger'];
    const SEAT_KEYS = ['driver_seat', 'passenger_seat', 'rear_driver_seat', 'rear_passenger_seat'];
    const SEAT_LEVELS = ['off', 'low', 'medium', 'high'];
    const TEMP_LIMITS_C = { min: 15, max: 30, fallback: 21 };
    // Slices of the vehicle dict that a command response may update.
    const COMMAND_SLICES = ['status', 'climate', 'capabilities'];

    // C-struct-like climate state specification: state -> badge i18n key, fallback text and CSS modifier.
    const CLIMATE_STATES = {
        running: { key: 'dashboard.climate.state_running', fallback: 'Running', css: 'running' },
        starting: { key: 'dashboard.climate.state_starting', fallback: 'Starting', css: 'pending' },
        stopping: { key: 'dashboard.climate.state_stopping', fallback: 'Stopping', css: 'pending' },
        stopped: { key: 'dashboard.climate.state_stopped', fallback: 'Stopped', css: 'stopped' },
        unsupported: { key: 'dashboard.climate.state_unsupported', fallback: 'Unsupported', css: 'unsupported' },
    };

    // C-struct-like command specification: command id -> endpoint and confirmation text.
    const COMMANDS = {
        lock: { path: 'lock', confirmKey: 'dashboard.controls.confirm_lock', confirmFallback: 'Send a remote {action} command to the {target}?' },
        climate: { path: 'climate', confirmKey: 'dashboard.climate.confirm', confirmFallback: 'Send a remote climate {action} command to the vehicle?' },
        refresh: { path: 'refresh', confirmKey: 'dashboard.controls.confirm_refresh', confirmFallback: 'Wake the vehicle to refresh its status? This uses a little 12V battery.' },
    };

    const t = (key, fallback, placeholders = {}) => {
        const text = window.i18n ? window.i18n.t(key, placeholders) : key;
        if (text !== key) return text;
        return Object.entries(placeholders).reduce((acc, [name, value]) => acc.replace(`{${name}}`, value), fallback);
    };

    /** Sets a translated text and keeps data-i18n in sync so a later translateDOM() does not revert it. */
    const setText = (el, key, fallback) => {
        if (!el) return;
        el.dataset.i18n = key;
        el.textContent = t(key, fallback);
    };

    const onOffSpec = (value) => {
        if (value === true) return { key: 'dashboard.climate.on', fallback: 'On' };
        if (value === false) return { key: 'dashboard.climate.off', fallback: 'Off' };
        return null;
    };

    const seatLevelSpec = (level) => (level ? { key: `dashboard.climate.level_${level}`, fallback: level } : null);

    /** Dashboard write-back controls: door/trunk locks in the status panel and the climate & heaters panel. */
    class VehicleControls {
        constructor() {
            this.reloadTimer = null;
            this.inFlightVins = new Set();
        }

        remoteSettings() {
            return window.appConfig?.remote_control || {};
        }

        canControl(permissionKey) {
            const remote = this.remoteSettings();
            return remote.enabled === true && remote[permissionKey] === true;
        }

        /** Renders both control areas; onReload reloads all vehicle data (used after auto refresh). */
        render(vehicleCard, vehicle, { onReload } = {}) {
            clearTimeout(this.reloadTimer);
            this.reloadTimer = null;
            this.vehicleCard = vehicleCard;
            this.vehicle = vehicle;
            this.onReload = onReload;
            this.renderLockoutNote();
            this.renderLockActions();
            this.renderClimatePanel();
            if (this.hasVin() && this.inFlightVins.has(this.vehicle.vin)) {
                this.setButtonsDisabled(this.vehicleCard, true);
            }
        }

        /** Explains missing controls when remote control was enabled but ALLOW_UNSECURE=true refuses it. */
        renderLockoutNote() {
            const note = this.vehicleCard.querySelector('.remote-lockout-note');
            const security = window.appConfig?.security || {};
            note?.classList.toggle('hidden', !(security.allow_unsecure === true && security.remote_control_configured_on_disk === true));
        }

        // --- Locks -----------------------------------------------------------------------------

        renderLockActions() {
            const bar = this.vehicleCard.querySelector('.lock-actions');
            if (!bar) return;
            const capabilities = this.vehicle.capabilities || {};
            const visible = this.canControl('allow_locks') && capabilities.door_lock !== false && this.hasVin();
            bar.classList.toggle('hidden', !visible);
            if (!visible) return;
            bar.querySelectorAll('.trunk-action').forEach((btn) => btn.classList.toggle('hidden', capabilities.trunk_lock !== true));
            bar.querySelectorAll('[data-lock-action]').forEach((btn) => {
                btn.onclick = () => {
                    const { lockAction, lockTarget } = btn.dataset;
                    const placeholders = {
                        action: t(`dashboard.controls.action_${lockAction}`, lockAction),
                        target: t(`dashboard.controls.target_${lockTarget}`, lockTarget),
                    };
                    this.send('lock', { action: lockAction, target: lockTarget }, placeholders);
                };
            });
            this.bindRefreshButton(bar);
        }

        bindRefreshButton(container) {
            const btn = container.querySelector('[data-refresh-target]');
            if (btn) btn.onclick = () => this.send('refresh', { target: btn.dataset.refreshTarget });
        }

        hasVin() {
            return Boolean(this.vehicle.vin) && this.vehicle.vin !== 'N/A';
        }

        // --- Climate ---------------------------------------------------------------------------

        climateState(climate, capabilities) {
            if (!climate.available && capabilities.climate !== true) return 'unsupported';
            return CLIMATE_STATES[climate.status] ? climate.status : 'stopped';
        }

        renderClimatePanel() {
            const panel = this.vehicleCard.querySelector('.climate-panel');
            if (!panel) return;
            const climate = this.vehicle.climate || {};
            const capabilities = this.vehicle.capabilities || {};
            const state = this.climateState(climate, capabilities);

            // Cache entries written before climate support (or no poll yet) carry no climate dict at all.
            const noData = !this.vehicle.climate;
            const badge = panel.querySelector('.climate-badge');
            const spec = CLIMATE_STATES[state];
            setText(badge, spec.key, spec.fallback);
            badge.className = `climate-badge ${spec.css}`;
            badge.classList.toggle('hidden', noData);

            const unsupported = state === 'unsupported';
            const message = panel.querySelector('.climate-unsupported');
            setText(
                message,
                noData ? 'dashboard.climate.no_data' : 'dashboard.climate.unsupported',
                noData ? 'No climate data yet. It appears after the next poll.' : 'Remote climate is not supported by this vehicle.'
            );
            message.classList.toggle('hidden', !unsupported);
            panel.querySelector('.climate-content').classList.toggle('hidden', unsupported);
            if (unsupported) return;

            panel.querySelector('.climate-error').classList.toggle('visible', climate.error === true);
            const updated = panel.querySelector('.climate-updated');
            updated.textContent = climate.updated_at
                ? window.safeLocaleString(climate.updated_at, undefined, { timeZone: window.appConfig?.timezone || 'UTC' })
                : 'N/A';

            this.renderClimateMetrics(panel, climate);
            const writable = this.canControl('allow_climate') && capabilities.climate !== false && this.hasVin();
            panel.querySelector('.climate-options').classList.toggle('hidden', writable);
            panel.querySelector('.climate-form').classList.toggle('hidden', !writable);
            if (writable) {
                this.renderClimateForm(panel, climate, capabilities);
            } else {
                this.renderClimateOptions(panel, climate, capabilities);
            }
        }

        formatTemperature(celsius, digits = 1) {
            if (celsius === null || celsius === undefined) return '–';
            const uf = window.unitFormatter;
            const value = uf.convertTemperature(celsius, uf.getUnitFlags().isFahrenheit);
            return `${value.toFixed(digits)} ${uf.getLabels().temperature}`;
        }

        renderClimateMetrics(panel, climate) {
            const cabinMetric = panel.querySelector('.climate-cabin-metric');
            cabinMetric.classList.toggle('hidden', climate.current_temp_c === null || climate.current_temp_c === undefined);
            panel.querySelector('.climate-cabin').textContent = this.formatTemperature(climate.current_temp_c);

            const presetShown = climate.is_on !== true && climate.using_preset === true;
            setText(
                panel.querySelector('.climate-target-label'),
                presetShown ? 'dashboard.climate.preset_temp' : 'dashboard.climate.target_temp',
                presetShown ? 'Target (Preset)' : 'Target'
            );
            panel.querySelector('.climate-target').textContent = this.formatTemperature(climate.target_temp_c);
            const minutes = climate.duration_minutes;
            panel.querySelector('.climate-duration').textContent = (minutes === null || minutes === undefined)
                ? '–'
                : `${minutes} ${t('dashboard.climate.minutes', 'min')}`;
        }

        /** Option rows worth showing: equipped (capability true) or reported by the vehicle (non-null value). */
        visibleOptions(climate, capabilities) {
            const preset = climate.preset || {};
            const valueOf = (section, key) => {
                const live = climate[section]?.[key];
                return (live !== null && live !== undefined) ? live : preset[section]?.[key];
            };
            const present = (section, key) => {
                const value = valueOf(section, key);
                return value !== null && value !== undefined;
            };
            // Heating toggles fall back to visible when capability flags are absent (older cache entries).
            return {
                valueOf,
                heating: HEATING_KEYS.filter((key) => capabilities[key] !== false || present('heating', key)),
                seats: SEAT_KEYS.filter((key) => capabilities.seat_heaters?.[key] === true || present('seat_heaters', key)),
            };
        }

        renderClimateOptions(panel, climate, capabilities) {
            const list = panel.querySelector('.climate-options');
            const { heating, seats, valueOf } = this.visibleOptions(climate, capabilities);
            const row = (labelKey, fallback, valueSpec) => {
                const li = document.createElement('li');
                const label = document.createElement('span');
                setText(label, labelKey, fallback);
                const valueEl = document.createElement('span');
                valueEl.className = 'climate-option-value';
                if (valueSpec) {
                    setText(valueEl, valueSpec.key, valueSpec.fallback);
                } else {
                    valueEl.textContent = '–';
                }
                li.append(label, valueEl);
                return li;
            };
            list.replaceChildren(
                ...heating.map((key) => row(`dashboard.climate.${key}`, key, onOffSpec(valueOf('heating', key)))),
                ...seats.map((key) => row(`dashboard.climate.seat_${key}`, key, seatLevelSpec(valueOf('seat_heaters', key))))
            );
        }

        renderClimateForm(panel, climate, capabilities) {
            const form = panel.querySelector('.climate-form');
            const { heating, seats } = this.visibleOptions(climate, capabilities);
            // Running climate shows its live settings, otherwise the saved preset pre-fills the form.
            const source = climate.is_on === true ? climate : (climate.preset || {});
            const pick = (section, key) => source[section]?.[key] ?? climate[section]?.[key] ?? null;
            let targetC = source.target_temp_c ?? climate.target_temp_c ?? TEMP_LIMITS_C.fallback;
            targetC = Math.min(TEMP_LIMITS_C.max, Math.max(TEMP_LIMITS_C.min, Number(targetC)));

            const tempValue = form.querySelector('.temp-value');
            const stepDigits = window.unitFormatter.getUnitFlags().isFahrenheit ? 0 : 1;
            const showTemp = () => { tempValue.textContent = this.formatTemperature(targetC, stepDigits); };
            form.querySelectorAll('.temp-step').forEach((btn) => {
                btn.onclick = () => {
                    targetC = this.stepTemperature(targetC, Number(btn.dataset.step));
                    showTemp();
                };
            });
            showTemp();

            const toggles = form.querySelector('.climate-toggles');
            toggles.replaceChildren(...heating.map((key) => {
                const label = document.createElement('label');
                label.className = 'climate-toggle';
                const input = document.createElement('input');
                input.type = 'checkbox';
                input.dataset.heatingKey = key;
                input.checked = pick('heating', key) === true;
                const text = document.createElement('span');
                setText(text, `dashboard.climate.${key}`, key);
                label.append(input, text);
                return label;
            }));

            const seatsEl = form.querySelector('.climate-seats');
            seatsEl.replaceChildren(...seats.map((key) => {
                const label = document.createElement('label');
                label.className = 'climate-seat';
                const text = document.createElement('span');
                setText(text, `dashboard.climate.seat_${key}`, key);
                const select = document.createElement('select');
                select.dataset.seatKey = key;
                SEAT_LEVELS.forEach((level) => {
                    const option = document.createElement('option');
                    option.value = level;
                    setText(option, `dashboard.climate.level_${level}`, level);
                    select.appendChild(option);
                });
                select.value = pick('seat_heaters', key) || 'off';
                label.append(text, select);
                return label;
            }));

            form.querySelector('.climate-save-settings').checked = false;
            const startBtn = form.querySelector('.climate-start');
            const isOn = climate.is_on === true;
            setText(startBtn, isOn ? 'dashboard.climate.update' : 'dashboard.climate.start', isOn ? 'Update Climate' : 'Start Climate');
            startBtn.onclick = () => this.send('climate', this.collectClimateStart(form, targetC), { action: t('dashboard.climate.action_start', 'start') });
            form.querySelector('.climate-stop').onclick = () => this.send('climate', { command: 'stop' }, { action: t('dashboard.climate.action_stop', 'stop') });
            form.onsubmit = (event) => event.preventDefault();
            this.bindRefreshButton(form);
        }

        /** One step is 0.5 °C in metric or 1 °F in imperial_us; the result is kept in °C within 15–30 °C. */
        stepTemperature(celsius, direction) {
            const { isFahrenheit } = window.unitFormatter.getUnitFlags();
            let next;
            if (isFahrenheit) {
                const fahrenheit = Math.round(celsius * 9 / 5 + 32) + direction;
                next = (fahrenheit - 32) * 5 / 9;
            } else {
                next = Math.round((celsius + direction * 0.5) * 2) / 2;
            }
            return Math.min(TEMP_LIMITS_C.max, Math.max(TEMP_LIMITS_C.min, Math.round(next * 10) / 10));
        }

        collectClimateStart(form, targetC) {
            const payload = {
                command: 'start',
                temperature_c: targetC,
                save_settings: form.querySelector('.climate-save-settings').checked,
            };
            form.querySelectorAll('[data-heating-key]').forEach((input) => {
                payload[input.dataset.heatingKey] = input.checked;
            });
            const seatHeaters = {};
            form.querySelectorAll('[data-seat-key]').forEach((select) => {
                seatHeaters[select.dataset.seatKey] = select.value;
            });
            if (Object.keys(seatHeaters).length > 0) payload.seat_heaters = seatHeaters;
            return payload;
        }

        // --- Sending ---------------------------------------------------------------------------

        setButtonsDisabled(card, disabled) {
            card?.querySelectorAll('.lock-actions button, .climate-form button').forEach((btn) => {
                btn.disabled = disabled;
            });
        }

        async send(commandId, payload, placeholders = {}) {
            const spec = COMMANDS[commandId];
            const vehicleCard = this.vehicleCard;
            const vehicle = this.vehicle;
            if (!vehicle?.vin || this.inFlightVins.has(vehicle.vin)) return;
            if (this.remoteSettings().confirm_actions !== false
                && !window.confirm(t(spec.confirmKey, spec.confirmFallback, placeholders))) {
                return;
            }
            this.inFlightVins.add(vehicle.vin);
            this.setButtonsDisabled(vehicleCard, true);
            try {
                const url = `/api/vehicles/${encodeURIComponent(vehicle.vin)}/commands/${spec.path}`;
                const response = await window.apiClient.postJson(url, payload);
                window.showToast(response.message || t('dashboard.controls.command_sent', 'Command sent.'), 'success', false);
                if (response.vehicle) {
                    COMMAND_SLICES.forEach((key) => {
                        if (response.vehicle[key]) vehicle[key] = response.vehicle[key];
                    });
                    if (vehicleCard === this.vehicleCard) {
                        window.dashboardStats.updateStatusPanel(vehicleCard, vehicle.status);
                        this.render(vehicleCard, vehicle, { onReload: this.onReload });
                    }
                }
                this.scheduleReload(response.auto_refresh_seconds);
            } catch (err) {
                console.error(`Remote ${commandId} command failed:`, err);
                window.showErrorToast(err.message);
            } finally {
                this.inFlightVins.delete(vehicle.vin);
                this.setButtonsDisabled(vehicleCard, false);
            }
        }

        scheduleReload(seconds) {
            clearTimeout(this.reloadTimer);
            this.reloadTimer = null;
            if (!seconds || typeof this.onReload !== 'function') return;
            this.reloadTimer = setTimeout(() => {
                this.reloadTimer = null;
                this.onReload();
            }, (Number(seconds) + 2) * 1000);
        }
    }

    window.vehicleControls = new VehicleControls();
})();
