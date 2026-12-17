(function () {
    /**
     * Timezone-safe calendar math on ISO 'YYYY-MM-DD' strings.
     * All arithmetic runs on UTC-midnight Date objects so DST shifts never move a day.
     */
    class CalendarDate {
        static todayIso(timeZone = window.appConfig?.timezone || 'UTC') {
            const fmt = (tz) => new Intl.DateTimeFormat('en-CA', {
                timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit',
            }).format(new Date());
            try {
                return fmt(timeZone);
            } catch (err) {
                console.error(`Invalid timezone '${timeZone}' for time range picker, using UTC:`, err);
                return fmt('UTC');
            }
        }

        static toDate(iso) {
            const [y, m, d] = iso.split('-').map(Number);
            return new Date(Date.UTC(y, m - 1, d));
        }

        static toIso(date) {
            return date.toISOString().slice(0, 10);
        }

        static isValid(iso) {
            return typeof iso === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(iso)
                && !Number.isNaN(CalendarDate.toDate(iso).getTime());
        }

        static addDays(iso, days) {
            const d = CalendarDate.toDate(iso);
            d.setUTCDate(d.getUTCDate() + days);
            return CalendarDate.toIso(d);
        }

        static addMonths(iso, months) {
            const d = CalendarDate.toDate(iso);
            const day = d.getUTCDate();
            d.setUTCDate(1);
            d.setUTCMonth(d.getUTCMonth() + months);
            d.setUTCDate(Math.min(day, CalendarDate.daysInMonth(d.getUTCFullYear(), d.getUTCMonth())));
            return CalendarDate.toIso(d);
        }

        static daysInMonth(year, monthIndex) {
            return new Date(Date.UTC(year, monthIndex + 1, 0)).getUTCDate();
        }

        static startOfMonth(iso) {
            return `${iso.slice(0, 7)}-01`;
        }

        static endOfMonth(iso) {
            const d = CalendarDate.toDate(iso);
            const last = CalendarDate.daysInMonth(d.getUTCFullYear(), d.getUTCMonth());
            return `${iso.slice(0, 7)}-${String(last).padStart(2, '0')}`;
        }

        static diffDays(fromIso, toIso) {
            return Math.round((CalendarDate.toDate(toIso) - CalendarDate.toDate(fromIso)) / 86400000);
        }

        static monthIndex(iso) {
            return Number(iso.slice(0, 4)) * 12 + Number(iso.slice(5, 7)) - 1;
        }
    }

    // C-struct-like preset specification: inclusive day counts ending today.
    const PRESET_SPECS = {
        '7d': { days: 7 },
        '30d': { days: 30 },
        '90d': { days: 90 },
        ytd: { yearToDate: true },
        '1y': { days: 365 },
        all: { unbounded: true },
    };
    const DEFAULT_PRESET = '30d';

    class TimeRangePicker {
        constructor(root, options = {}) {
            this.root = root;
            this.onChange = options.onChange || (() => {});
            this.state = { preset: options.defaultPreset || DEFAULT_PRESET, startDate: null, endDate: null };
            this.stepUnit = null;
            this.dataBounds = { min: null, max: null };
            if (!root) {
                console.error('TimeRangePicker root element not found.');
                return;
            }
            this.el = {
                presets: root.querySelectorAll('.trp-preset'),
                prevBtn: root.querySelector('.trp-step[data-step="-1"]'),
                nextBtn: root.querySelector('.trp-step[data-step="1"]'),
                rangeBtn: root.querySelector('.trp-range-btn'),
                rangeText: root.querySelector('.trp-range-text'),
                popover: root.querySelector('.trp-popover'),
                fromInput: root.querySelector('.trp-from'),
                toInput: root.querySelector('.trp-to'),
                applyBtn: root.querySelector('.trp-apply'),
                cancelBtn: root.querySelector('.trp-cancel'),
            };
            this.applyPreset(this.state.preset, false);
            this.bindEvents();
        }

        static presetRange(preset, today = CalendarDate.todayIso()) {
            const spec = PRESET_SPECS[preset];
            if (!spec || spec.unbounded) return { startDate: null, endDate: null };
            if (spec.yearToDate) return { startDate: `${today.slice(0, 4)}-01-01`, endDate: today };
            return { startDate: CalendarDate.addDays(today, -(spec.days - 1)), endDate: today };
        }

        /** Converts legacy `{ period: '30', fromDate, toDate }` page state into picker state. */
        static fromLegacy(legacy = {}) {
            const period = String(legacy.period ?? '');
            const today = CalendarDate.todayIso();
            const legacyMap = { 7: '7d', 30: '30d', 90: '90d', 365: '1y', all: 'all' };
            if (legacyMap[period]) return { preset: legacyMap[period] };
            if (/^\d+$/.test(period)) {
                return { preset: 'custom', startDate: CalendarDate.addDays(today, -(Number(period) - 1)), endDate: today };
            }
            if (period === 'custom') {
                const startDate = CalendarDate.isValid(legacy.fromDate) ? legacy.fromDate : null;
                const endDate = CalendarDate.isValid(legacy.toDate) ? legacy.toDate : today;
                return startDate ? { preset: 'custom', startDate, endDate } : { preset: DEFAULT_PRESET };
            }
            return { preset: DEFAULT_PRESET };
        }

        getRange() {
            return { startDate: this.state.startDate, endDate: this.state.endDate };
        }

        getState() {
            return { ...this.state };
        }

        /** Restores persisted state without emitting a change event. */
        setState(saved) {
            if (!saved || !saved.preset) return;
            if (saved.preset === 'custom') {
                if (CalendarDate.isValid(saved.startDate) && CalendarDate.isValid(saved.endDate)) {
                    this.commitRange(saved.startDate, saved.endDate, false);
                    return;
                }
                this.applyPreset(DEFAULT_PRESET, false);
                return;
            }
            this.applyPreset(PRESET_SPECS[saved.preset] ? saved.preset : DEFAULT_PRESET, false);
        }

        /** Step span for a range: presets step by their own length, custom ranges by calendar alignment. */
        static deriveStepUnit(preset, startDate, endDate) {
            const spec = PRESET_SPECS[preset];
            if (spec?.days) return { unit: 'days', count: spec.days };
            if (spec?.yearToDate) return { unit: 'years', count: 1 };
            if (!startDate || !endDate) return null;

            const today = CalendarDate.todayIso();
            const endsPeriod = (periodEnd) => endDate === periodEnd || endDate === today;
            if (startDate.slice(5) === '01-01' && endsPeriod(`${endDate.slice(0, 4)}-12-31`)) {
                return { unit: 'years', count: Number(endDate.slice(0, 4)) - Number(startDate.slice(0, 4)) + 1 };
            }
            if (startDate.endsWith('-01') && endsPeriod(CalendarDate.endOfMonth(endDate))) {
                return { unit: 'months', count: CalendarDate.monthIndex(endDate) - CalendarDate.monthIndex(startDate) + 1 };
            }
            return { unit: 'days', count: CalendarDate.diffDays(startDate, endDate) + 1 };
        }

        /** Data extent used to prefill the custom popover while "All" is active. */
        setDataBounds(minIso, maxIso) {
            this.dataBounds = {
                min: CalendarDate.isValid(minIso) ? minIso : null,
                max: CalendarDate.isValid(maxIso) ? maxIso : null,
            };
        }

        applyPreset(preset, emit = true) {
            const range = TimeRangePicker.presetRange(preset);
            this.state = { preset, ...range };
            this.stepUnit = TimeRangePicker.deriveStepUnit(preset, range.startDate, range.endDate);
            this.render();
            if (emit) this.emitChange();
        }

        commitRange(startIso, endIso, emit = true, stepUnit = null) {
            let startDate = startIso;
            let endDate = endIso;
            if (startDate > endDate) [startDate, endDate] = [endDate, startDate];
            const matched = Object.keys(PRESET_SPECS).find((key) => {
                const r = TimeRangePicker.presetRange(key);
                return r.startDate === startDate && r.endDate === endDate;
            });
            const preset = matched || 'custom';
            this.state = { preset, startDate, endDate };
            this.stepUnit = matched || !stepUnit
                ? TimeRangePicker.deriveStepUnit(preset, startDate, endDate)
                : stepUnit;
            this.render();
            if (emit) this.emitChange();
        }

        emitChange() {
            try {
                this.onChange(this.getRange(), this.getState());
            } catch (err) {
                console.error('Time range change handler failed:', err);
            }
        }

        /** Steps backward/forward by the active span (days, whole months or whole years). */
        step(direction) {
            const { startDate, endDate } = this.state;
            if (!startDate || !endDate || !this.stepUnit) return;
            const today = CalendarDate.todayIso();
            if (direction > 0 && endDate >= today) return;

            const { unit, count } = this.stepUnit;
            let newStart;
            let newEnd;
            if (unit === 'years') {
                newStart = `${Number(startDate.slice(0, 4)) + count * direction}-01-01`;
                newEnd = `${Number(newStart.slice(0, 4)) + count - 1}-12-31`;
            } else if (unit === 'months') {
                newStart = CalendarDate.addMonths(CalendarDate.startOfMonth(startDate), count * direction);
                newEnd = CalendarDate.endOfMonth(CalendarDate.addMonths(newStart, count - 1));
            } else {
                newStart = CalendarDate.addDays(startDate, count * direction);
                newEnd = CalendarDate.addDays(endDate, count * direction);
            }
            if (newEnd > today) newEnd = today;
            if (newStart > newEnd) return;
            this.commitRange(newStart, newEnd, true, this.stepUnit);
        }

        shortcutRange(name) {
            const today = CalendarDate.todayIso();
            const year = Number(today.slice(0, 4));
            const lastMonth = CalendarDate.addMonths(CalendarDate.startOfMonth(today), -1);
            const ranges = {
                this_month: [CalendarDate.startOfMonth(today), today],
                last_month: [lastMonth, CalendarDate.endOfMonth(lastMonth)],
                this_year: [`${year}-01-01`, today],
                last_year: [`${year - 1}-01-01`, `${year - 1}-12-31`],
            };
            return ranges[name] || null;
        }

        effectiveRangeForPopover() {
            const today = CalendarDate.todayIso();
            if (this.state.startDate && this.state.endDate) {
                return [this.state.startDate, this.state.endDate];
            }
            const fallback = TimeRangePicker.presetRange(DEFAULT_PRESET, today);
            return [this.dataBounds.min || fallback.startDate, this.dataBounds.max || today];
        }

        isPopoverOpen() {
            return Boolean(this.el.popover) && !this.el.popover.classList.contains('hidden');
        }

        openPopover() {
            const [from, to] = this.effectiveRangeForPopover();
            const today = CalendarDate.todayIso();
            this.el.fromInput.value = from;
            this.el.toInput.value = to;
            this.el.fromInput.max = today;
            this.el.toInput.max = today;
            this.el.popover.style.transform = '';
            this.el.popover.classList.remove('hidden');
            this.el.rangeBtn.setAttribute('aria-expanded', 'true');

            const rect = this.el.popover.getBoundingClientRect();
            const overflowRight = rect.right - (window.innerWidth - 12);
            const shift = overflowRight > 0 ? Math.min(overflowRight, rect.left - 12) : 0;
            if (shift > 0) this.el.popover.style.transform = `translateX(-${shift}px)`;
        }

        closePopover() {
            if (!this.el.popover) return;
            this.el.popover.classList.add('hidden');
            this.el.rangeBtn.setAttribute('aria-expanded', 'false');
        }

        applyPopover() {
            const from = this.el.fromInput.value;
            const to = this.el.toInput.value;
            if (!CalendarDate.isValid(from) || !CalendarDate.isValid(to)) {
                window.showErrorToast?.(this.t('time_range.invalid_range', 'Please choose both a start and an end date.'));
                return;
            }
            this.closePopover();
            this.commitRange(from, to);
        }

        bindEvents() {
            this.el.presets.forEach((btn) => {
                btn.addEventListener('click', () => {
                    this.closePopover();
                    this.applyPreset(btn.dataset.preset);
                });
            });
            this.el.prevBtn?.addEventListener('click', () => this.step(-1));
            this.el.nextBtn?.addEventListener('click', () => this.step(1));
            this.el.rangeBtn?.addEventListener('click', () => {
                if (this.isPopoverOpen()) this.closePopover();
                else this.openPopover();
            });
            this.el.applyBtn?.addEventListener('click', () => this.applyPopover());
            this.el.cancelBtn?.addEventListener('click', () => this.closePopover());
            this.root.querySelectorAll('.trp-shortcut').forEach((btn) => {
                btn.addEventListener('click', () => {
                    const range = this.shortcutRange(btn.dataset.shortcut);
                    if (!range) return;
                    this.closePopover();
                    this.commitRange(range[0], range[1]);
                });
            });

            document.addEventListener('mousedown', (event) => {
                if (this.isPopoverOpen() && !this.root.contains(event.target)) this.closePopover();
            });
            document.addEventListener('keydown', (event) => {
                if (event.key === 'Escape' && this.isPopoverOpen()) this.closePopover();
            });
            ['languageChanged', 'i18nUpdated'].forEach((evt) => window.addEventListener(evt, () => this.render()));
        }

        t(key, fallback) {
            if (!window.i18n) return fallback;
            const text = window.i18n.t(key);
            return text === key ? fallback : text;
        }

        formatRange(startIso, endIso) {
            const locale = window.i18n?.locale || undefined;
            const opts = { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' };
            const start = CalendarDate.toDate(startIso);
            const end = CalendarDate.toDate(endIso);
            try {
                const fmt = new Intl.DateTimeFormat(locale, opts);
                if (startIso === endIso) return fmt.format(start);
                if (typeof fmt.formatRange === 'function') return fmt.formatRange(start, end);
                return `${fmt.format(start)} – ${fmt.format(end)}`;
            } catch (err) {
                console.error('Failed to format time range label:', err);
                return `${startIso} – ${endIso}`;
            }
        }

        render() {
            if (!this.el) return;
            const { preset, startDate, endDate } = this.state;
            const isAll = preset === 'all';
            const today = CalendarDate.todayIso();

            this.el.presets.forEach((btn) => {
                const active = btn.dataset.preset === preset;
                btn.classList.toggle('active', active);
                btn.setAttribute('aria-pressed', String(active));
            });
            this.el.rangeText.textContent = isAll || !startDate
                ? this.t('time_range.all_time', 'All Time')
                : this.formatRange(startDate, endDate);
            if (this.el.prevBtn) this.el.prevBtn.disabled = isAll;
            if (this.el.nextBtn) this.el.nextBtn.disabled = isAll || !endDate || endDate >= today;
        }
    }

    window.CalendarDate = CalendarDate;
    window.TimeRangePicker = TimeRangePicker;
})();
