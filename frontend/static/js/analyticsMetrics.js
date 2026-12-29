(function () {
    const DAY_MS = 86400000;

    // C-struct-like specification of the curated driver-focused metrics.
    // weightKey: averages are always weighted by this field (true rates); null = plain mean of values.
    // isAdditive: totals per day (idle days count as 0 instead of being skipped).
    const METRIC_SPECS = [
        { key: 'fuel_consumption_l_100km', fallback: 'Fuel Consumption', category: 'efficiency', unitType: 'consumption', weightKey: 'distance_km', color: '#e11d48' },
        { key: 'fuel_liters', fallback: 'Fuel Used', category: 'efficiency', unitType: 'volume', isAdditive: true, decimals: 2, color: '#f97316' },
        { key: 'battery_consumption_kwh_100km', fallback: 'Electric Consumption', category: 'efficiency', unitType: 'electric_consumption', weightKey: 'distance_km', dailyWeightKey: 'battery_kwh_distance_km', color: '#0d9488' },
        { key: 'battery_kwh', fallback: 'Electricity Used', category: 'efficiency', unitType: 'energy', isAdditive: true, color: '#0891b2' },
        { key: 'distance_km', fallback: 'Distance', category: 'efficiency', unitType: 'distance', isAdditive: true, color: '#2563eb' },
        { key: 'ev_ratio_pct', fallback: 'EV Distance Share', category: 'hybrid', unitType: 'percent', weightKey: 'distance_km', color: '#16a34a' },
        { key: 'ev_time_ratio_pct', fallback: 'EV Time Share', category: 'hybrid', unitType: 'percent', weightKey: 'duration_min', color: '#10b981' },
        { key: 'ev_distance_km', fallback: 'EV Distance', category: 'hybrid', unitType: 'distance', isAdditive: true, color: '#22c55e' },
        { key: 'ev_duration_min', fallback: 'EV Time', category: 'hybrid', unitType: 'minutes', isAdditive: true, color: '#14b8a6' },
        { key: 'battery_consumption_pct_100km', fallback: 'Battery Drain', category: 'hybrid', unitType: 'soc_rate', weightKey: 'distance_km', dailyWeightKey: 'battery_matched_distance_km', color: '#059669' },
        { key: 'battery_used_pct', fallback: 'Battery Used', category: 'hybrid', unitType: 'soc_used', isAdditive: true, color: '#65a30d' },
        { key: 'eco_ratio_pct', fallback: 'Eco Zone Share', category: 'hybrid', unitType: 'percent', weightKey: 'distance_km', color: '#4d7c0f' },
        { key: 'power_ratio_pct', fallback: 'Power Zone Share', category: 'hybrid', unitType: 'percent', weightKey: 'distance_km', color: '#dc2626' },
        { key: 'charge_ratio_pct', fallback: 'Regen / Charge Share', category: 'hybrid', unitType: 'percent', weightKey: 'distance_km', color: '#0284c7' },
        { key: 'average_speed_kmh', fallback: 'Average Speed', category: 'driving', unitType: 'speed', weightKey: 'duration_min', color: '#3b82f6' },
        { key: 'max_speed_kmh', fallback: 'Max Speed', category: 'driving', unitType: 'speed', decimals: 0, color: '#8b5cf6' },
        { key: 'duration_min', fallback: 'Duration', category: 'driving', unitType: 'minutes', isAdditive: true, color: '#64748b' },
        { key: 'highway_ratio_pct', fallback: 'Highway Share', category: 'driving', unitType: 'percent', weightKey: 'distance_km', color: '#d97706' },
        { key: 'overspeed_ratio_pct', fallback: 'Overspeed Share', category: 'driving', unitType: 'percent', weightKey: 'distance_km', color: '#be123c' },
        { key: 'score_global', fallback: 'Driving Score', category: 'scores', unitType: 'points', weightKey: 'distance_km', color: '#06b6d4' },
        { key: 'score_acceleration', fallback: 'Acceleration Score', category: 'scores', unitType: 'points', weightKey: 'distance_km', color: '#6366f1' },
        { key: 'score_braking', fallback: 'Braking Score', category: 'scores', unitType: 'points', weightKey: 'distance_km', color: '#a855f7' },
        { key: 'score_constant_speed', fallback: 'Constant Speed Score', category: 'scores', unitType: 'points', weightKey: 'distance_km', color: '#ec4899' },
        { key: 'outside_temp_c', fallback: 'Outdoor Temperature', category: 'environment', unitType: 'temperature', weightKey: 'duration_min', decimals: 1, color: '#0ea5e9' },
    ];

    const FUEL_METRIC = 'fuel_consumption_l_100km';

    const CATEGORY_FALLBACKS = {
        efficiency: 'Efficiency',
        hybrid: 'Hybrid & EV',
        driving: 'Speed & Road',
        scores: 'Driving Scores',
        environment: 'Environment',
    };

    const isNum = (v) => v !== null && v !== undefined && !Number.isNaN(v);

    class AnalyticsMetricsEngine {
        t(key, fallback) {
            if (!window.i18n) return fallback;
            const text = window.i18n.t(key);
            return text === key ? fallback : text;
        }

        getUnitFlags() {
            return window.unitFormatter.getUnitFlags();
        }

        getCategoryLabel(category) {
            return this.t(`analytics.categories.${category}`, CATEGORY_FALLBACKS[category] || category);
        }

        getDefinitions(unitFlags = null) {
            const flags = unitFlags || this.getUnitFlags();
            const labels = window.unitFormatter.getLabels(flags.unitSystem);
            const unitByType = {
                consumption: labels.consumption,
                volume: labels.fuel,
                distance: labels.distance,
                speed: labels.speed,
                percent: '%',
                minutes: 'min',
                points: 'pts',
                electric_consumption: labels.electricConsumption,
                energy: labels.energy,
                soc_rate: labels.socRate,
                soc_used: '%',
                temperature: labels.temperature,
            };
            const decimalsByType = { consumption: flags.isImperial ? 1 : 2, points: 0, electric_consumption: 2, energy: 2 };

            const defs = {};
            METRIC_SPECS.forEach((spec) => {
                defs[spec.key] = {
                    ...spec,
                    label: this.t(`analytics.metrics.${spec.key}`, spec.fallback),
                    unit: unitByType[spec.unitType],
                    weightKey: spec.weightKey || null,
                    decimals: spec.decimals ?? decimalsByType[spec.unitType] ?? 1,
                };
            });
            return defs;
        }

        /** Fills a select with all metrics grouped by category, keeping the current choice. */
        populateMetricSelect(selectEl, defs, includeNone = false) {
            if (!selectEl) return;
            const prev = selectEl.value;
            selectEl.replaceChildren();
            if (includeNone) selectEl.appendChild(new Option(this.t('analytics.none', 'None'), 'none'));

            const groups = {};
            Object.values(defs).forEach((spec) => {
                if (!groups[spec.category]) {
                    groups[spec.category] = document.createElement('optgroup');
                    groups[spec.category].label = this.getCategoryLabel(spec.category);
                    selectEl.appendChild(groups[spec.category]);
                }
                groups[spec.category].appendChild(new Option(`${spec.label} (${spec.unit})`, spec.key));
            });
            if (prev && Array.from(selectEl.options).some((o) => o.value === prev)) selectEl.value = prev;
        }

        convertCanonicalValue(rawVal, spec, unitFlags = null) {
            if (!isNum(rawVal) || !spec) return null;
            const flags = unitFlags || this.getUnitFlags();
            const uf = window.unitFormatter;
            // Temperature depends on the Fahrenheit flag (US only), not on the generic imperial flag.
            if (spec.unitType === 'temperature') return uf.convertTemperature(rawVal, Boolean(flags.isFahrenheit));
            if (!flags.isImperial) return rawVal;
            switch (spec.unitType) {
                case 'consumption':
                    return rawVal > 0 ? uf.l100kmToMpg(rawVal, flags.isUk) : null;
                case 'electric_consumption':
                    return rawVal > 0 ? uf.kwh100kmToMiPerKwh(rawVal) : null;
                case 'soc_rate':
                    return rawVal / uf.KM_TO_MI;
                case 'distance':
                case 'speed':
                    return uf.convertDistance(rawVal, true);
                case 'volume':
                    return uf.convertVolume(rawVal, true, flags.isUk);
                default:
                    return rawVal;
            }
        }

        extractDisplayValue(record, metricKey, defs, unitFlags) {
            const spec = defs[metricKey];
            if (!spec || !record) return null;
            return this.convertCanonicalValue(record[metricKey], spec, unitFlags);
        }

        /** Canonical-unit weighted mean (true rate); idle days are skipped for non-additive metrics. */
        canonicalWeightedMean(records, spec) {
            let weightedSum = 0;
            let totalWeight = 0;
            let plainSum = 0;
            let count = 0;
            records.forEach((rec) => {
                if (rec.trip_count === 0 && !spec.isAdditive) return;
                const val = rec[spec.key];
                if (!isNum(val)) return;
                plainSum += val;
                count++;
                const weightKey = (spec.dailyWeightKey && rec[spec.dailyWeightKey] !== undefined)
                    ? spec.dailyWeightKey
                    : spec.weightKey;
                const w = weightKey ? rec[weightKey] : null;
                if (isNum(w) && w > 0) {
                    weightedSum += val * w;
                    totalWeight += w;
                }
            });
            if (spec.weightKey && totalWeight > 0) return weightedSum / totalWeight;
            return count > 0 ? plainSum / count : null;
        }

        weightedMean(records, metricKey, defs, unitFlags) {
            const spec = defs[metricKey];
            if (!spec || !Array.isArray(records) || records.length === 0) return null;
            return this.convertCanonicalValue(this.canonicalWeightedMean(records, spec), spec, unitFlags);
        }

        recordEpochMs(record) {
            if (record.start_timestamp) return new Date(record.start_timestamp).getTime();
            if (record.date) return new Date(`${record.date}T12:00:00Z`).getTime();
            return 0;
        }

        /** Weighted rolling mean over the last `windowSize` calendar days or trips. */
        computeRollingSeries(records, metricKey, { windowSize, windowUnit }, defs, unitFlags) {
            const spec = defs[metricKey];
            if (!spec || !Array.isArray(records) || records.length === 0) return [];
            const epochs = windowUnit === 'days' ? records.map((r) => this.recordEpochMs(r)) : null;

            return records.map((_rec, i) => {
                let startIdx = i;
                if (windowUnit === 'days') {
                    const cutoff = epochs[i] - (windowSize - 0.5) * DAY_MS;
                    while (startIdx > 0 && epochs[startIdx - 1] > cutoff) startIdx--;
                } else {
                    startIdx = Math.max(0, i - windowSize + 1);
                }
                const canonical = this.canonicalWeightedMean(records.slice(startIdx, i + 1), spec);
                return this.convertCanonicalValue(canonical, spec, unitFlags);
            });
        }

        computeQuantile(sortedValues, q) {
            if (!sortedValues || sortedValues.length === 0) return null;
            const pos = (sortedValues.length - 1) * q;
            const base = Math.floor(pos);
            const rest = pos - base;
            return sortedValues[base + 1] !== undefined
                ? sortedValues[base] + rest * (sortedValues[base + 1] - sortedValues[base])
                : sortedValues[base];
        }

        computeMedian(values) {
            const clean = values.filter(isNum).sort((a, b) => a - b);
            return this.computeQuantile(clean, 0.5);
        }

        pearson(xs, ys) {
            const n = xs.length;
            if (n < 3 || ys.length !== n) return null;
            const meanX = xs.reduce((a, b) => a + b, 0) / n;
            const meanY = ys.reduce((a, b) => a + b, 0) / n;
            let num = 0;
            let denX = 0;
            let denY = 0;
            for (let i = 0; i < n; i++) {
                const dx = xs[i] - meanX;
                const dy = ys[i] - meanY;
                num += dx * dy;
                denX += dx * dx;
                denY += dy * dy;
            }
            const denom = Math.sqrt(denX * denY);
            return denom === 0 ? null : Math.max(-1, Math.min(1, num / denom));
        }

        /** 1-based ranks with ties sharing their average rank. */
        rankValues(values) {
            const order = values.map((v, i) => [v, i]).sort((a, b) => a[0] - b[0]);
            const ranks = new Array(values.length);
            let i = 0;
            while (i < order.length) {
                let j = i;
                while (j + 1 < order.length && order[j + 1][0] === order[i][0]) j++;
                const avgRank = (i + j) / 2 + 1;
                for (let k = i; k <= j; k++) ranks[order[k][1]] = avgRank;
                i = j + 1;
            }
            return ranks;
        }

        spearman(xs, ys) {
            if (!Array.isArray(xs) || !Array.isArray(ys) || xs.length !== ys.length) return null;
            return this.pearson(this.rankValues(xs), this.rankValues(ys));
        }

        /**
         * Correlates per-trip metric pairs. targetKey === 'all' yields every unique metric pair;
         * otherwise targetKey is Y against every other metric as X. Strongest |r| first, n < 3 last.
         * options.excludeOutliers fences each pair with filterPairOutliers (default off).
         */
        computeCorrelations(trips, targetKey = 'fuel_consumption_l_100km', defs, flags, options = {}) {
            const { excludeOutliers = false } = options || {};
            const keys = Object.keys(defs || {});
            if (!Array.isArray(trips) || keys.length === 0) return [];
            if (targetKey !== 'all' && !defs[targetKey]) return [];

            const columns = {};
            keys.forEach((key) => {
                columns[key] = trips.map((trip) => this.extractDisplayValue(trip, key, defs, flags));
            });

            const pairs = [];
            if (targetKey === 'all') {
                keys.forEach((xKey, i) => keys.slice(i + 1).forEach((yKey) => pairs.push([xKey, yKey])));
            } else {
                keys.filter((otherKey) => otherKey !== targetKey).forEach((xKey) => pairs.push([xKey, targetKey]));
            }

            const isFiniteNum = (v) => typeof v === 'number' && Number.isFinite(v);
            const rows = pairs.map(([xKey, yKey]) => {
                const paired = [];
                columns[xKey].forEach((x, idx) => {
                    const y = columns[yKey][idx];
                    if (isFiniteNum(x) && isFiniteNum(y)) paired.push({ x, y });
                });
                // Same per-pair fencing as Factor Comparison, so a clicked row plots identical r and n.
                const { points: active, excludedCount } = excludeOutliers
                    ? this.filterPairOutliers(paired, defs[xKey], defs[yKey])
                    : { points: paired, excludedCount: 0 };
                const xs = active.map((p) => p.x);
                const ys = active.map((p) => p.y);
                const pearsonR = this.pearson(xs, ys);
                return {
                    xKey,
                    yKey,
                    xSpec: defs[xKey],
                    ySpec: defs[yKey],
                    n: xs.length,
                    excludedCount,
                    pearsonR,
                    spearmanRho: this.spearman(xs, ys),
                    rSquared: pearsonR !== null ? pearsonR * pearsonR : null,
                    slope: this.linearRegression(xs, ys)?.slope ?? null,
                    strength: this.describeStrength(pearsonR),
                };
            });

            return rows.sort((a, b) => {
                if (a.pearsonR === null && b.pearsonR === null) return b.n - a.n;
                if (a.pearsonR === null) return 1;
                if (b.pearsonR === null) return -1;
                return Math.abs(b.pearsonR) - Math.abs(a.pearsonR) || b.n - a.n;
            });
        }

        linearRegression(xs, ys) {
            const n = xs.length;
            if (n < 2) return null;
            const meanX = xs.reduce((a, b) => a + b, 0) / n;
            const meanY = ys.reduce((a, b) => a + b, 0) / n;
            let num = 0;
            let denX = 0;
            for (let i = 0; i < n; i++) {
                const dx = xs[i] - meanX;
                num += dx * (ys[i] - meanY);
                denX += dx * dx;
            }
            if (denX === 0) return null;
            const slope = num / denX;
            const intercept = meanY - slope * meanX;
            return { slope, intercept, predict: (x) => slope * x + intercept };
        }

        computeBinnedCurve(points, targetBins = 7) {
            if (!points || points.length < 6) return [];
            const sorted = [...points].sort((a, b) => a.x - b.x);
            const minX = sorted[0].x;
            const maxX = sorted[sorted.length - 1].x;
            if (maxX === minX) return [];

            const binCount = Math.min(targetBins, Math.max(3, Math.floor(sorted.length / 4)));
            const step = (maxX - minX) / binCount;
            const buckets = Array.from({ length: binCount }, () => []);
            sorted.forEach((pt) => {
                const idx = Math.min(binCount - 1, Math.max(0, Math.floor((pt.x - minX) / step)));
                buckets[idx].push(pt);
            });

            return buckets
                .filter((bucket) => bucket.length >= 2)
                .map((bucket) => ({
                    x: bucket.reduce((s, p) => s + p.x, 0) / bucket.length,
                    y: bucket.reduce((s, p) => s + p.y, 0) / bucket.length,
                    count: bucket.length,
                }));
        }

        /** Physical value domain of a metric, used to keep axes and fences inside possible values. */
        getPhysicalBounds(spec) {
            switch (spec?.unitType) {
                case 'percent':
                case 'points':
                    return { min: 0, max: 100 };
                case 'consumption':
                case 'electric_consumption':
                case 'energy':
                case 'soc_rate':
                case 'soc_used': // Not capped at 100 %: a day or period can use more with charging in between.
                case 'volume':
                case 'distance':
                case 'speed':
                case 'minutes':
                    return { min: 0, max: Infinity };
                default:
                    return { min: -Infinity, max: Infinity };
            }
        }

        /**
         * Robust outer fence [lo, hi] for one axis. The spread is the IQR, guarded by half the
         * p10–p90 range so zero-inflated metrics (IQR = 0) still get a meaningful fence.
         * Percentages are never trimmed: their zero-inflated shape is valid data, not outliers.
         */
        computeAxisFence(values, spec) {
            const phys = this.getPhysicalBounds(spec);
            const sorted = (values || []).filter((v) => typeof v === 'number' && Number.isFinite(v))
                .sort((a, b) => a - b);
            if (sorted.length < 8) return { lo: phys.min, hi: phys.max };
            if (spec?.unitType === 'percent') return { lo: 0, hi: 100 };

            const p10 = this.computeQuantile(sorted, 0.10);
            const p25 = this.computeQuantile(sorted, 0.25);
            const p75 = this.computeQuantile(sorted, 0.75);
            const p90 = this.computeQuantile(sorted, 0.90);
            const spread = Math.max(p75 - p25, (p90 - p10) / 2.0);
            if (!(spread > 0)) return { lo: phys.min, hi: phys.max };
            return {
                lo: Math.max(phys.min, Math.min(p25 - 2.5 * spread, p10 - 1.5 * spread)),
                hi: Math.min(phys.max, Math.max(p75 + 2.5 * spread, p90 + 1.5 * spread)),
            };
        }

        /** Drops {x, y} points outside either axis fence; keeps everything if fewer than 3 survive. */
        filterPairOutliers(points, xSpec, ySpec) {
            const xFence = this.computeAxisFence(points.map((p) => p.x), xSpec);
            const yFence = this.computeAxisFence(points.map((p) => p.y), ySpec);
            const inliers = points.filter((p) => p.x >= xFence.lo && p.x <= xFence.hi
                && p.y >= yFence.lo && p.y <= yFence.hi);
            if (inliers.length < 3) return { points, excludedCount: 0 };
            return { points: inliers, excludedCount: points.length - inliers.length };
        }

        analyzeScatter(points, options = {}) {
            const { excludeOutliers = false, xSpec = null, ySpec = null } = options || {};
            const totalCount = points.length;
            const { points: active, excludedCount } = excludeOutliers
                ? this.filterPairOutliers(points, xSpec, ySpec)
                : { points, excludedCount: 0 };
            const base = { points: active, n: active.length, totalCount, excludedCount };
            if (active.length < 3) {
                return { ...base, pearsonR: null, spearmanRho: null, regression: null, binnedCurve: [] };
            }
            const xs = active.map((p) => p.x);
            const ys = active.map((p) => p.y);
            return {
                ...base,
                pearsonR: this.pearson(xs, ys),
                spearmanRho: this.spearman(xs, ys),
                regression: this.linearRegression(xs, ys),
                binnedCurve: this.computeBinnedCurve(active),
            };
        }

        /**
         * Clips the regression line over the data's X range to the data's (padded) Y box, bounded by
         * the metric's physical domain, so a steep trendline can never drag the axis into e.g. -250 %.
         * Returns [{x, y}, {x, y}] or [] when no visible segment remains.
         */
        clipTrendlineSegment(regression, points, xSpec, ySpec) {
            if (!regression || !Array.isArray(points) || points.length < 2) return [];
            let minX = Infinity;
            let maxX = -Infinity;
            let minY = Infinity;
            let maxY = -Infinity;
            for (let i = 0; i < points.length; i++) {
                const { x, y } = points[i];
                if (x < minX) minX = x;
                if (x > maxX) maxX = x;
                if (y < minY) minY = y;
                if (y > maxY) maxY = y;
            }
            if (!(maxX > minX)) return [];

            const physY = this.getPhysicalBounds(ySpec);
            const padY = (maxY - minY) > 0 ? (maxY - minY) * 0.05 : 1;
            const yLo = Math.max(physY.min, minY - padY);
            const yHi = Math.min(physY.max, maxY + padY);
            const { slope, intercept } = regression;
            if (!Number.isFinite(slope) || !Number.isFinite(intercept) || yHi < yLo) return [];

            let x0 = minX;
            let x1 = maxX;
            if (slope === 0) {
                if (intercept < yLo || intercept > yHi) return [];
            } else {
                const xAtLo = (yLo - intercept) / slope;
                const xAtHi = (yHi - intercept) / slope;
                x0 = Math.max(minX, Math.min(xAtLo, xAtHi));
                x1 = Math.min(maxX, Math.max(xAtLo, xAtHi));
                if (!(x1 > x0)) return [];
            }
            const clampY = (x) => Math.min(yHi, Math.max(yLo, slope * x + intercept));
            return [{ x: x0, y: clampY(x0) }, { x: x1, y: clampY(x1) }];
        }

        describeStrength(r) {
            if (r === null) return null;
            const abs = Math.abs(r);
            if (abs >= 0.65) return { key: 'strong', fallback: 'Strong' };
            if (abs >= 0.35) return { key: 'moderate', fallback: 'Moderate' };
            if (abs >= 0.15) return { key: 'weak', fallback: 'Weak' };
            return { key: 'none', fallback: 'Very weak' };
        }

        pickNiceStep(roughStep, integerOnly = false) {
            const candidates = [0.1, 0.2, 0.25, 0.5, 1, 2, 2.5, 5, 10, 15, 20, 25, 50, 100, 200, 250, 500, 1000];
            const minStep = integerOnly ? 1 : 0.1;
            const target = Math.max(minStep, roughStep);
            const found = candidates.find((s) => s >= target && (!integerOnly || Number.isInteger(s)));
            if (found) return found;
            const mag = Math.pow(10, Math.floor(Math.log10(target)));
            return Math.ceil(target / mag) * mag;
        }

        /** Builds a clean single-metric trip count histogram without dropping tail outliers. */
        computeHistogram(trips, targetKey, defs, flags) {
            const spec = defs[targetKey];
            if (!spec || !Array.isArray(trips) || trips.length === 0) {
                return { bins: [], total: 0, median: null, p25: null, p75: null };
            }
            const values = trips
                .map((t) => this.extractDisplayValue(t, targetKey, defs, flags))
                .filter(isNum)
                .sort((a, b) => a - b);
            const total = values.length;
            if (total === 0) {
                return { bins: [], total: 0, median: null, p25: null, p75: null };
            }

            const median = this.computeQuantile(values, 0.5);
            const p25 = this.computeQuantile(values, 0.25);
            const p75 = this.computeQuantile(values, 0.75);
            const minVal = values[0];
            const maxVal = values[total - 1];

            if (maxVal === minVal) {
                return {
                    bins: [{ label: minVal.toFixed(spec.decimals), count: total, sharePct: 100 }],
                    total,
                    median,
                    p25,
                    p75,
                };
            }

            const iqr = p75 - p25;
            const hasUpperOutliers = total >= 10 && iqr > 0 && maxVal > p75 + 2.5 * iqr;
            // Only clamp the lower fences at zero for non-negative data (sub-zero temperatures bin as-is).
            const clampLo = (v) => (minVal >= 0 ? Math.max(0, v) : v);
            const hasLowerOutliers = total >= 10 && iqr > 0 && minVal < clampLo(p25 - 2.5 * iqr);
            const rawLo = hasLowerOutliers ? clampLo(p25 - 2.0 * iqr) : minVal;
            const rawHi = hasUpperOutliers ? p75 + 2.0 * iqr : maxVal;

            const targetBins = Math.min(8, Math.max(4, Math.round(Math.sqrt(total))));
            const span = Math.max(1e-6, rawHi - rawLo);
            const step = this.pickNiceStep(span / targetBins, spec.decimals === 0);

            let gridLo = Math.floor(rawLo / step) * step;
            if (minVal >= 0 && gridLo < 0) gridLo = 0;
            let gridHi = Math.ceil(rawHi / step) * step;
            const isBounded100 = spec.unitType === 'percent' || (spec.unitType === 'points' && maxVal <= 100);
            if (isBounded100) gridHi = Math.min(100, gridHi);
            if (gridHi <= gridLo) gridHi = gridLo + step;

            const edgeDec = Number.isInteger(step) ? 0 : (Number.isInteger(step * 10) ? 1 : 2);
            const fmtEdge = (v) => v.toFixed(edgeDec);

            const bucketSpecs = [];
            if (minVal < gridLo - 1e-9) {
                bucketSpecs.push({
                    label: `<${fmtEdge(gridLo)}`,
                    match: (v) => v < gridLo - 1e-9,
                });
            }

            const regularSteps = Math.max(1, Math.round((gridHi - gridLo) / step));
            const hasOverflow = maxVal > gridHi + 1e-9;
            for (let i = 0; i < regularSteps; i++) {
                const lo = gridLo + i * step;
                const hi = i === regularSteps - 1 ? gridHi : gridLo + (i + 1) * step;
                const includeUpper = !hasOverflow && i === regularSteps - 1;
                bucketSpecs.push({
                    label: `${fmtEdge(lo)}–${fmtEdge(hi)}`,
                    match: (v) => v >= lo - 1e-9 && (includeUpper ? v <= hi + 1e-9 : v < hi - 1e-9),
                });
            }

            if (hasOverflow) {
                bucketSpecs.push({
                    label: `≥${fmtEdge(gridHi)}`,
                    match: (v) => v >= gridHi - 1e-9,
                });
            }

            const bins = bucketSpecs.map((b) => {
                const count = values.filter(b.match).length;
                return {
                    label: b.label,
                    count,
                    sharePct: (count / total) * 100,
                };
            });

            return { bins, total, median, p25, p75 };
        }

        localizedNames(count, makeDate, options) {
            const locale = window.i18n?.locale || undefined;
            try {
                const fmt = new Intl.DateTimeFormat(locale, { ...options, timeZone: 'UTC' });
                return Array.from({ length: count }, (_v, i) => fmt.format(makeDate(i)));
            } catch (err) {
                console.error('Failed to format localized calendar names:', err);
                return Array.from({ length: count }, (_v, i) => String(i + 1));
            }
        }

        buildBucketDefs(groupBy) {
            switch (groupBy) {
                case 'hour':
                    return [[0, 6], [6, 9], [9, 12], [12, 15], [15, 18], [18, 21], [21, 24]].map(([lo, hi]) => ({
                        label: `${String(lo).padStart(2, '0')}–${String(hi).padStart(2, '0')}h`,
                        match: (t) => isNum(t.hour) && t.hour >= lo && t.hour < hi,
                    }));
                case 'weekday':
                    // 2024-01-01 was a Monday, matching Python's weekday() index 0.
                    return this.localizedNames(7, (i) => new Date(Date.UTC(2024, 0, 1 + i)), { weekday: 'short' })
                        .map((label, idx) => ({ label, match: (t) => t.weekday === idx }));
                case 'month':
                    return this.localizedNames(12, (i) => new Date(Date.UTC(2024, i, 1)), { month: 'short' })
                        .map((label, idx) => ({ label, match: (t) => t.month === idx + 1 }));
                case 'day_night':
                    return [
                        { label: this.t('analytics.daytime', 'Daytime'), match: (t) => !t.night_trip },
                        { label: this.t('analytics.night', 'Night'), match: (t) => Boolean(t.night_trip) },
                    ];
                case 'direction':
                    // Only set on the trips of a route (see routes.js).
                    return [
                        { label: this.t('routes.there', 'There'), match: (t) => !t.reversed },
                        { label: this.t('routes.back', 'Back'), match: (t) => Boolean(t.reversed) },
                    ];
                default:
                    return [];
            }
        }

        /** Spread of a metric over trips in display units; mean is the weighted rate. Null without values. */
        computeSpread(trips, metricKey, defs, flags) {
            const values = (trips || [])
                .map((trip) => this.extractDisplayValue(trip, metricKey, defs, flags))
                .filter(isNum)
                .sort((a, b) => a - b);
            if (values.length === 0) return null;
            return {
                count: values.length,
                mean: this.weightedMean(trips, metricKey, defs, flags),
                median: this.computeQuantile(values, 0.5),
                p25: this.computeQuantile(values, 0.25),
                p75: this.computeQuantile(values, 0.75),
                min: values[0],
                max: values[values.length - 1],
            };
        }

        computeFactorBreakdown(trips, groupBy, targetKey, defs, flags) {
            if (!defs[targetKey] || !Array.isArray(trips) || trips.length === 0) return [];
            return this.buildBucketDefs(groupBy).map((bucket) => {
                const matched = trips.filter(bucket.match);
                const displayVals = matched.map((t) => this.extractDisplayValue(t, targetKey, defs, flags));
                return {
                    label: bucket.label,
                    count: matched.length,
                    mean: this.weightedMean(matched, targetKey, defs, flags),
                    median: this.computeMedian(displayVals),
                };
            });
        }
    }

    /**
     * Shows electric consumption instead of fuel consumption in metric selects while the selected trips
     * burned no fuel. The fuel choice comes back with the next car that burns some, and a user who picks
     * fuel consumption on an electric car keeps it.
     */
    class ElectricMetricDefaults {
        constructor(selects, kept = []) {
            this.selects = selects; // state key -> select element
            this.kept = new Set(kept); // Keys whose fuel metric was picked on purpose.
            this.replaced = new Set();
            this.isElectric = false;
        }

        /** True when the summary describes trips of a car that drives on its battery only. */
        static isElectricOnly(summary) {
            return Boolean(summary && !summary.has_fuel_data && summary.has_battery_data);
        }

        apply(isElectric, hasKwh) {
            this.isElectric = isElectric;
            Object.entries(this.selects).forEach(([key, select]) => {
                if (isElectric && (this.replaced.has(key) || (select.value === FUEL_METRIC && !this.kept.has(key)))) {
                    select.value = hasKwh ? 'battery_consumption_kwh_100km' : 'battery_consumption_pct_100km';
                    this.replaced.add(key);
                } else if (!isElectric && this.replaced.delete(key)) {
                    select.value = FUEL_METRIC;
                }
            });
        }

        /** Call when the user picks a metric. */
        onUserChoice(key) {
            if (!this.selects[key]) return;
            this.replaced.delete(key);
            if (this.isElectric && this.selects[key].value === FUEL_METRIC) this.kept.add(key);
            else this.kept.delete(key);
        }

        /** The user's own choice, which is what should be stored. */
        chosenValue(key) {
            return this.replaced.has(key) ? FUEL_METRIC : this.selects[key].value;
        }
    }

    window.ElectricMetricDefaults = ElectricMetricDefaults;
    window.analyticsMetrics = new AnalyticsMetricsEngine();
})();
