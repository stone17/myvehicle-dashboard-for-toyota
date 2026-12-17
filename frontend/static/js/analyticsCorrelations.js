(function () {
    const ALL_PAIRS = 'all';

    // C-struct-like column specification: sort accessor (nulls always last) + i18n header.
    const COLUMN_SPECS = [
        { key: 'factor', i18n: 'analytics.corr_col_factor', fallback: 'Factor', defaultDir: 'asc' },
        { key: 'r', i18n: 'analytics.corr_col_linear', fallback: 'Linear (r)', defaultDir: 'desc', numeric: true },
        { key: 'rho', i18n: 'analytics.corr_col_rank', fallback: 'Rank (ρ)', defaultDir: 'desc', numeric: true },
        { key: 'r2', i18n: 'analytics.corr_col_r2', fallback: 'R²', defaultDir: 'desc', numeric: true },
        { key: 'strength', i18n: 'analytics.corr_col_strength', fallback: 'Strength', defaultDir: 'desc' },
        { key: 'n', i18n: 'analytics.corr_col_trips', fallback: 'Trips (n)', defaultDir: 'desc', numeric: true },
    ];

    const signed = (v) => (v === null || v === undefined ? '—' : `${v >= 0 ? '+' : ''}${v.toFixed(2)}`);

    /** On-demand parameter correlation table for the Driving Statistics page. */
    class CorrelationPanel {
        constructor({
            engine, translate, targetSelect, excludeOutliersCheckbox, computeBtn, resultsWrap, scopeEl, getTrips, onRowSelect,
        }) {
            this.engine = engine;
            this.t = translate;
            this.targetSelect = targetSelect;
            this.excludeOutliersCheckbox = excludeOutliersCheckbox;
            this.computeBtn = computeBtn;
            this.resultsWrap = resultsWrap;
            this.scopeEl = scopeEl;
            this.getTrips = getTrips;
            this.onRowSelect = onRowSelect;
            this.result = null; // { rows, target, tripCount }
            this.stale = false;
            this.sort = { key: null, dir: 'desc' };
        }

        static get ALL_PAIRS() {
            return ALL_PAIRS;
        }

        bind(onTargetChange) {
            this.computeBtn?.addEventListener('click', () => this.compute());
            [this.targetSelect, this.excludeOutliersCheckbox].forEach((ctrl) => {
                ctrl?.addEventListener('change', () => {
                    onTargetChange?.();
                    this.markStale();
                });
            });
        }

        /** Adds the "All Combinations" option on top of the grouped metric options. */
        addAllPairsOption() {
            if (!this.targetSelect || this.targetSelect.querySelector(`option[value="${ALL_PAIRS}"]`)) return;
            const opt = new Option(this.t('analytics.correlations_all', 'All Combinations (Every Pair)'), ALL_PAIRS);
            this.targetSelect.insertBefore(opt, this.targetSelect.firstChild);
        }

        markStale() {
            if (!this.result || this.stale) return;
            this.stale = true;
            this.render();
        }

        compute() {
            try {
                const flags = this.engine.getUnitFlags();
                const defs = this.engine.getDefinitions(flags);
                const trips = this.getTrips() || [];
                const target = this.targetSelect?.value || 'fuel_consumption_l_100km';
                this.result = {
                    rows: this.engine.computeCorrelations(trips, target, defs, flags, {
                        excludeOutliers: Boolean(this.excludeOutliersCheckbox?.checked),
                    }),
                    target,
                    tripCount: trips.length,
                };
                this.stale = false;
                this.sort = { key: 'strength', dir: 'desc' };
                this.render();
            } catch (err) {
                console.error('Failed to compute parameter correlations:', err);
                window.showErrorToast?.(`Failed to compute correlations: ${err.message}`);
            }
        }

        factorLabel(row, defs) {
            const xSpec = defs[row.xKey] || row.xSpec;
            const ySpec = defs[row.yKey] || row.ySpec;
            if (this.result.target === ALL_PAIRS) return `${xSpec.label} × ${ySpec.label}`;
            return `${xSpec.label} (${xSpec.unit})`;
        }

        strengthText(row) {
            if (!row.strength) return this.t('analytics.correlations_insufficient', 'Not enough data');
            const base = this.t(`analytics.strength_${row.strength.key}`, row.strength.fallback);
            if (row.strength.key === 'none') return base;
            const dir = row.pearsonR >= 0
                ? this.t('analytics.direction_positive', 'positive')
                : this.t('analytics.direction_negative', 'negative');
            return `${base} ${dir}`;
        }

        sortValue(row, key, defs) {
            switch (key) {
                case 'factor': return this.factorLabel(row, defs).toLowerCase();
                case 'r': return row.pearsonR;
                case 'rho': return row.spearmanRho;
                case 'r2': return row.rSquared;
                case 'strength': return row.pearsonR === null ? null : Math.abs(row.pearsonR);
                case 'n': return row.n;
                default: return null;
            }
        }

        sortedRows(defs) {
            const rows = [...this.result.rows];
            const { key, dir } = this.sort;
            if (!key) return rows;
            const factor = dir === 'asc' ? 1 : -1;
            return rows.sort((a, b) => {
                const va = this.sortValue(a, key, defs);
                const vb = this.sortValue(b, key, defs);
                if (va === null && vb === null) return b.n - a.n;
                if (va === null) return 1;
                if (vb === null) return -1;
                if (typeof va === 'string') return va.localeCompare(vb) * factor;
                return (va - vb) * factor || (b.n - a.n);
            });
        }

        onHeaderClick(colKey) {
            if (this.sort.key === colKey) {
                this.sort.dir = this.sort.dir === 'asc' ? 'desc' : 'asc';
            } else {
                const spec = COLUMN_SPECS.find((c) => c.key === colKey);
                this.sort = { key: colKey, dir: spec?.defaultDir || 'desc' };
            }
            this.render();
        }

        buildHeader() {
            const thead = document.createElement('thead');
            const tr = document.createElement('tr');
            COLUMN_SPECS.forEach((col) => {
                const th = document.createElement('th');
                th.scope = 'col';
                const fallback = col.key === 'factor' && this.result.target === ALL_PAIRS
                    ? ['analytics.corr_col_combination', 'Combination']
                    : [col.i18n, col.fallback];
                th.textContent = this.t(...fallback);
                if (this.sort.key === col.key) th.classList.add(`sorted-${this.sort.dir}`);
                th.addEventListener('click', () => this.onHeaderClick(col.key));
                tr.appendChild(th);
            });
            thead.appendChild(tr);
            return thead;
        }

        buildRCell(r) {
            const td = document.createElement('td');
            td.className = 'num';
            const wrap = document.createElement('span');
            wrap.className = 'corr-r-cell';
            const text = document.createElement('span');
            text.textContent = signed(r);
            wrap.appendChild(text);
            if (r !== null) {
                const bar = document.createElement('span');
                bar.className = 'corr-bar';
                const fill = document.createElement('span');
                fill.className = `corr-bar-fill ${r >= 0 ? 'positive' : 'negative'}`;
                const halfPct = Math.abs(r) * 50;
                fill.style.width = `${halfPct}%`;
                if (r < 0) fill.style.left = `${50 - halfPct}%`;
                bar.appendChild(fill);
                wrap.appendChild(bar);
            }
            td.appendChild(wrap);
            return td;
        }

        buildRow(row, defs) {
            const tr = document.createElement('tr');
            const cell = (text, cls = '') => {
                const td = document.createElement('td');
                if (cls) td.className = cls;
                td.textContent = text;
                return td;
            };
            tr.appendChild(cell(this.factorLabel(row, defs)));
            tr.appendChild(this.buildRCell(row.pearsonR));
            tr.appendChild(cell(signed(row.spearmanRho), 'num'));
            tr.appendChild(cell(row.rSquared !== null ? `${(row.rSquared * 100).toFixed(0)}%` : '—', 'num'));

            const strengthTd = document.createElement('td');
            const badge = document.createElement('span');
            badge.className = `strength-badge strength-${row.strength ? row.strength.key : 'na'}`;
            badge.textContent = this.strengthText(row);
            strengthTd.appendChild(badge);
            tr.appendChild(strengthTd);
            const nTd = cell(String(row.n), 'num');
            if (row.excludedCount > 0) {
                nTd.title = this.t('analytics.outliers_hidden', '{count} outliers hidden')
                    .replace('{count}', String(row.excludedCount));
            }
            tr.appendChild(nTd);

            if (row.n >= 3) {
                tr.classList.add('clickable');
                tr.title = this.t('analytics.correlations_row_tip', 'Click to plot this pair in Factor Comparison');
                tr.addEventListener('click', () => this.onRowSelect?.(row));
            } else {
                tr.classList.add('insufficient');
            }
            return tr;
        }

        render() {
            if (!this.resultsWrap) return;
            this.resultsWrap.replaceChildren();
            if (!this.result) {
                const hint = document.createElement('p');
                hint.className = 'correlations-hint';
                hint.textContent = this.t('analytics.correlations_hint',
                    'Choose a parameter and click Compute Correlations to rank how strongly other parameters relate to it.');
                this.resultsWrap.appendChild(hint);
                if (this.scopeEl) this.scopeEl.textContent = '';
                return;
            }

            const defs = this.engine.getDefinitions();
            if (this.scopeEl) {
                this.scopeEl.textContent = this.t('analytics.correlations_scope', '{trips} trips · {pairs} pairs')
                    .replace('{trips}', String(this.result.tripCount))
                    .replace('{pairs}', String(this.result.rows.length));
            }
            if (this.stale) {
                const note = document.createElement('p');
                note.className = 'correlations-stale-note';
                note.textContent = this.t('analytics.correlations_stale',
                    'Selection changed — click Compute Correlations to refresh.');
                this.resultsWrap.appendChild(note);
            }
            if (this.result.rows.length === 0) {
                const empty = document.createElement('p');
                empty.className = 'correlations-hint';
                empty.textContent = this.t('analytics.no_data', 'No trip data matches the current filters.');
                this.resultsWrap.appendChild(empty);
                return;
            }

            const wrap = document.createElement('div');
            wrap.className = 'correlations-table-wrap';
            const table = document.createElement('table');
            table.className = 'correlations-table';
            table.appendChild(this.buildHeader());
            const tbody = document.createElement('tbody');
            this.sortedRows(defs).forEach((row) => tbody.appendChild(this.buildRow(row, defs)));
            table.appendChild(tbody);
            wrap.appendChild(table);
            this.resultsWrap.appendChild(wrap);
        }
    }

    window.CorrelationPanel = CorrelationPanel;
})();
