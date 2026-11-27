(function () {
    const DAY_MS = 86400000;

    class AnalyticsMetricsEngine {
        getUnitFlags() {
            if (window.unitFormatter) {
                return window.unitFormatter.getUnitFlags();
            }
            const sys = window.appConfig?.unit_system || 'metric';
            return {
                unitSystem: sys,
                isImperial: sys.startsWith('imperial'),
                isUk: sys === 'imperial_uk',
            };
        }

        getDefinitions(unitFlags = null) {
            const flags = unitFlags || this.getUnitFlags();
            const { isImperial, isUk } = flags;
            const distUnit = isImperial ? 'mi' : 'km';
            const speedUnit = isImperial ? 'mph' : 'km/h';
            const consUnit = isImperial ? (isUk ? 'UK MPG' : 'US MPG') : 'L/100km';
            const volUnit = isImperial ? (isUk ? 'UK gal' : 'US gal') : 'L';

            return {
                fuel_consumption_l_100km: {
                    key: 'fuel_consumption_l_100km',
                    label: 'Fuel Consumption',
                    category: 'Efficiency',
                    unit: consUnit,
                    weightKey: 'distance_km',
                    decimals: isImperial ? 1 : 2,
                    isConsumption: true,
                    color: '#e11d48',
                },
                fuel_liters: {
                    key: 'fuel_liters',
                    label: 'Fuel Used',
                    category: 'Efficiency',
                    unit: volUnit,
                    weightKey: null,
                    isAdditive: true,
                    decimals: 2,
                    isVolume: true,
                    color: '#f97316',
                },
                distance_km: {
                    key: 'distance_km',
                    label: 'Distance',
                    category: 'Efficiency',
                    unit: distUnit,
                    weightKey: null,
                    isAdditive: true,
                    decimals: 1,
                    isDistance: true,
                    color: '#2563eb',
                },
                ev_ratio_pct: {
                    key: 'ev_ratio_pct',
                    label: 'EV Distance Share',
                    category: 'Hybrid & EV',
                    unit: '%',
                    weightKey: 'distance_km',
                    decimals: 1,
                    color: '#16a34a',
                },
                ev_time_ratio_pct: {
                    key: 'ev_time_ratio_pct',
                    label: 'EV Time Share',
                    category: 'Hybrid & EV',
                    unit: '%',
                    weightKey: 'duration_min',
                    decimals: 1,
                    color: '#10b981',
                },
                ev_distance_km: {
                    key: 'ev_distance_km',
                    label: 'EV Distance',
                    category: 'Hybrid & EV',
                    unit: distUnit,
                    weightKey: null,
                    isAdditive: true,
                    decimals: 1,
                    isDistance: true,
                    color: '#22c55e',
                },
                ev_duration_min: {
                    key: 'ev_duration_min',
                    label: 'EV Duration',
                    category: 'Hybrid & EV',
                    unit: 'min',
                    weightKey: null,
                    isAdditive: true,
                    decimals: 1,
                    color: '#14b8a6',
                },
                eco_ratio_pct: {
                    key: 'eco_ratio_pct',
                    label: 'HDC Eco Share',
                    category: 'Hybrid & EV',
                    unit: '%',
                    weightKey: 'distance_km',
                    decimals: 1,
                    color: '#059669',
                },
                power_ratio_pct: {
                    key: 'power_ratio_pct',
                    label: 'HDC Power Share',
                    category: 'Hybrid & EV',
                    unit: '%',
                    weightKey: 'distance_km',
                    decimals: 1,
                    color: '#dc2626',
                },
                charge_ratio_pct: {
                    key: 'charge_ratio_pct',
                    label: 'HDC Charge Share',
                    category: 'Hybrid & EV',
                    unit: '%',
                    weightKey: 'distance_km',
                    decimals: 1,
                    color: '#0284c7',
                },
                average_speed_kmh: {
                    key: 'average_speed_kmh',
                    label: 'Average Speed',
                    category: 'Speed & Duration',
                    unit: speedUnit,
                    weightKey: 'duration_min',
                    decimals: 1,
                    isSpeed: true,
                    color: '#3b82f6',
                },
                max_speed_kmh: {
                    key: 'max_speed_kmh',
                    label: 'Max Speed',
                    category: 'Speed & Duration',
                    unit: speedUnit,
                    weightKey: null,
                    decimals: 0,
                    isSpeed: true,
                    color: '#8b5cf6',
                },
                duration_min: {
                    key: 'duration_min',
                    label: 'Duration',
                    category: 'Speed & Duration',
                    unit: 'min',
                    weightKey: null,
                    isAdditive: true,
                    decimals: 1,
                    color: '#64748b',
                },
                highway_ratio_pct: {
                    key: 'highway_ratio_pct',
                    label: 'Highway Share',
                    category: 'Road & Context',
                    unit: '%',
                    weightKey: 'distance_km',
                    decimals: 1,
                    color: '#d97706',
                },
                highway_distance_km: {
                    key: 'highway_distance_km',
                    label: 'Highway Distance',
                    category: 'Road & Context',
                    unit: distUnit,
                    weightKey: null,
                    isAdditive: true,
                    decimals: 1,
                    isDistance: true,
                    color: '#b45309',
                },
                overspeed_ratio_pct: {
                    key: 'overspeed_ratio_pct',
                    label: 'Overspeed Share',
                    category: 'Road & Context',
                    unit: '%',
                    weightKey: 'distance_km',
                    decimals: 1,
                    color: '#be123c',
                },
                hour_of_day: {
                    key: 'hour_of_day',
                    label: 'Start Hour of Day',
                    category: 'Road & Context',
                    unit: 'h',
                    weightKey: null,
                    decimals: 1,
                    tripOnly: true,
                    color: '#0ea5e9',
                },
                score_global: {
                    key: 'score_global',
                    label: 'Score (Global)',
                    category: 'Driving Scores',
                    unit: 'pts',
                    weightKey: 'distance_km',
                    decimals: 1,
                    color: '#06b6d4',
                },
                score_acceleration: {
                    key: 'score_acceleration',
                    label: 'Score (Acceleration)',
                    category: 'Driving Scores',
                    unit: 'pts',
                    weightKey: 'distance_km',
                    decimals: 1,
                    color: '#6366f1',
                },
                score_braking: {
                    key: 'score_braking',
                    label: 'Score (Braking)',
                    category: 'Driving Scores',
                    unit: 'pts',
                    weightKey: 'distance_km',
                    decimals: 1,
                    color: '#a855f7',
                },
                score_constant_speed: {
                    key: 'score_constant_speed',
                    label: 'Score (Constant Speed)',
                    category: 'Driving Scores',
                    unit: 'pts',
                    weightKey: 'distance_km',
                    decimals: 1,
                    color: '#ec4899',
                },
            };
        }

        convertCanonicalValue(rawVal, spec, unitFlags = null) {
            if (rawVal === null || rawVal === undefined || Number.isNaN(rawVal)) {
                return null;
            }
            const flags = unitFlags || this.getUnitFlags();
            const uf = window.unitFormatter;
            if (!flags.isImperial) {
                return rawVal;
            }
            if (spec.isConsumption) {
                if (rawVal <= 0) return null;
                return uf ? uf.l100kmToMpg(rawVal, flags.isUk) : (flags.isUk ? 282.481 : 235.214) / rawVal;
            }
            if (spec.isDistance || spec.isSpeed) {
                return uf ? uf.convertDistance(rawVal, true) : rawVal * 0.621371;
            }
            if (spec.isVolume) {
                return uf ? uf.convertVolume(rawVal, true, flags.isUk) : rawVal * (flags.isUk ? 0.219969 : 0.264172);
            }
            return rawVal;
        }

        extractDisplayValue(record, metricKey, defs = null, unitFlags = null) {
            const flags = unitFlags || this.getUnitFlags();
            const metricDefs = defs || this.getDefinitions(flags);
            const spec = metricDefs[metricKey];
            if (!spec || !record) return null;
            const rawVal = record[metricKey];
            return this.convertCanonicalValue(rawVal, spec, flags);
        }

        getRecordEpochMs(record) {
            if (record.start_timestamp) {
                return new Date(record.start_timestamp).getTime();
            }
            if (record.date) {
                return new Date(`${record.date}T12:00:00Z`).getTime();
            }
            return 0;
        }

        computeRollingSeries(records, metricKey, options = {}) {
            const {
                windowSize = 7,
                windowUnit = 'days',
                weighted = true,
                defs = null,
                unitFlags = null,
            } = options;

            const flags = unitFlags || this.getUnitFlags();
            const metricDefs = defs || this.getDefinitions(flags);
            const spec = metricDefs[metricKey];
            if (!spec || !Array.isArray(records) || records.length === 0) {
                return [];
            }

            const n = records.length;
            const epochs = records.map((r) => this.getRecordEpochMs(r));
            const distInUserUnit = records.map((r) => {
                const dKm = r.distance_km || 0;
                return flags.isImperial ? dKm * 0.621371 : dKm;
            });

            const result = new Array(n).fill(null);
            const sizeNum = Math.max(1, Number(windowSize) || 1);

            for (let i = 0; i < n; i++) {
                let startIdx = i;
                if (windowUnit === 'days') {
                    const daySpan = records[i].start_timestamp ? sizeNum : (sizeNum - 0.99);
                    const cutoff = epochs[i] - daySpan * DAY_MS;
                    while (startIdx > 0 && epochs[startIdx - 1] >= cutoff) {
                        startIdx--;
                    }
                } else if (windowUnit === 'trips') {
                    let countTrips = 0;
                    for (let j = i; j >= 0; j--) {
                        const itemTrips = records[j].trip_count !== undefined ? records[j].trip_count : 1;
                        countTrips += itemTrips;
                        startIdx = j;
                        if (countTrips >= sizeNum) break;
                    }
                } else if (windowUnit === 'distance') {
                    let cumDist = 0;
                    for (let j = i; j >= 0; j--) {
                        cumDist += distInUserUnit[j];
                        startIdx = j;
                        if (cumDist >= sizeNum) break;
                    }
                }

                let weightedSum = 0;
                let totalWeight = 0;
                let simpleSum = 0;
                let validCount = 0;

                for (let j = startIdx; j <= i; j++) {
                    const rec = records[j];
                    if (rec.trip_count === 0 && !spec.isAdditive) {
                        continue;
                    }
                    const val = rec[metricKey];
                    if (val === null || val === undefined || Number.isNaN(val)) {
                        continue;
                    }

                    simpleSum += val;
                    validCount++;

                    if (weighted && spec.weightKey) {
                        const w = rec[spec.weightKey];
                        if (w !== null && w !== undefined && w > 0) {
                            weightedSum += val * w;
                            totalWeight += w;
                        }
                    }
                }

                if (validCount === 0) {
                    result[i] = null;
                    continue;
                }

                let canonicalAvg = null;
                if (weighted && spec.weightKey && totalWeight > 0) {
                    canonicalAvg = weightedSum / totalWeight;
                } else if (validCount > 0) {
                    canonicalAvg = simpleSum / validCount;
                }

                result[i] = this.convertCanonicalValue(canonicalAvg, spec, flags);
            }

            return result;
        }

        computeOverallMetricMean(records, metricKey, weighted = true, defs = null, unitFlags = null) {
            const flags = unitFlags || this.getUnitFlags();
            const metricDefs = defs || this.getDefinitions(flags);
            const spec = metricDefs[metricKey];
            if (!spec || !records || records.length === 0) return null;

            let weightedSum = 0;
            let totalWeight = 0;
            let simpleSum = 0;
            let count = 0;

            for (const rec of records) {
                if (rec.trip_count === 0 && !spec.isAdditive) continue;
                const val = rec[metricKey];
                if (val === null || val === undefined || Number.isNaN(val)) continue;
                simpleSum += val;
                count++;
                if (weighted && spec.weightKey) {
                    const w = rec[spec.weightKey];
                    if (w !== null && w !== undefined && w > 0) {
                        weightedSum += val * w;
                        totalWeight += w;
                    }
                }
            }

            let canonical = null;
            if (weighted && spec.weightKey && totalWeight > 0) {
                canonical = weightedSum / totalWeight;
            } else if (count > 0) {
                canonical = simpleSum / count;
            }
            return this.convertCanonicalValue(canonical, spec, flags);
        }

        computeMedian(values) {
            const clean = values.filter((v) => v !== null && v !== undefined && !Number.isNaN(v)).sort((a, b) => a - b);
            if (clean.length === 0) return null;
            const mid = Math.floor(clean.length / 2);
            return clean.length % 2 !== 0 ? clean[mid] : (clean[mid - 1] + clean[mid]) / 2;
        }

        filterOutliersIQR(points) {
            if (!Array.isArray(points) || points.length < 8) return points;
            const boundsFor = (arr) => {
                const sorted = [...arr].sort((a, b) => a - b);
                const q1 = sorted[Math.floor(sorted.length * 0.25)];
                const q3 = sorted[Math.floor(sorted.length * 0.75)];
                const iqr = q3 - q1;
                return [q1 - 1.5 * iqr, q3 + 1.5 * iqr];
            };
            const [minX, maxX] = boundsFor(points.map((p) => p.x));
            const [minY, maxY] = boundsFor(points.map((p) => p.y));
            return points.filter((p) => p.x >= minX && p.x <= maxX && p.y >= minY && p.y <= maxY);
        }

        pearson(xs, ys) {
            const n = xs.length;
            if (n < 3 || ys.length !== n) return null;
            let sumX = 0;
            let sumY = 0;
            for (let i = 0; i < n; i++) {
                sumX += xs[i];
                sumY += ys[i];
            }
            const meanX = sumX / n;
            const meanY = sumY / n;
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
            if (denom === 0) return null;
            return Math.max(-1, Math.min(1, num / denom));
        }

        rankArray(values) {
            const indexed = values.map((v, idx) => ({ v, idx })).sort((a, b) => a.v - b.v);
            const ranks = new Array(values.length);
            let i = 0;
            while (i < indexed.length) {
                let j = i;
                while (j + 1 < indexed.length && indexed[j + 1].v === indexed[i].v) {
                    j++;
                }
                const avgRank = (i + j) / 2 + 1;
                for (let k = i; k <= j; k++) {
                    ranks[indexed[k].idx] = avgRank;
                }
                i = j + 1;
            }
            return ranks;
        }

        spearman(xs, ys) {
            if (xs.length < 3 || ys.length !== xs.length) return null;
            return this.pearson(this.rankArray(xs), this.rankArray(ys));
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
            const r = this.pearson(xs, ys);
            return {
                slope,
                intercept,
                r,
                r2: r !== null ? r * r : null,
                predict: (x) => slope * x + intercept,
            };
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

            for (const pt of sorted) {
                let idx = Math.floor((pt.x - minX) / step);
                if (idx >= binCount) idx = binCount - 1;
                if (idx < 0) idx = 0;
                buckets[idx].push(pt);
            }

            const curve = [];
            for (const bucket of buckets) {
                if (bucket.length < 2) continue;
                const avgX = bucket.reduce((s, p) => s + p.x, 0) / bucket.length;
                const avgY = bucket.reduce((s, p) => s + p.y, 0) / bucket.length;
                curve.push({ x: avgX, y: avgY, count: bucket.length });
            }
            return curve;
        }

        analyzeScatter(rawPoints, filterOutliers = false) {
            const filtered = filterOutliers ? this.filterOutliersIQR(rawPoints) : rawPoints;
            const outliersRemoved = rawPoints.length - filtered.length;
            if (filtered.length < 3) {
                return {
                    points: filtered,
                    outliersRemoved,
                    n: filtered.length,
                    pearsonR: null,
                    spearmanRho: null,
                    regression: null,
                    binnedCurve: [],
                };
            }

            const xs = filtered.map((p) => p.x);
            const ys = filtered.map((p) => p.y);
            const pearsonR = this.pearson(xs, ys);
            const spearmanRho = this.spearman(xs, ys);
            const regression = this.linearRegression(xs, ys);
            const binnedCurve = this.computeBinnedCurve(filtered);

            return {
                points: filtered,
                outliersRemoved,
                n: filtered.length,
                pearsonR,
                spearmanRho,
                regression,
                binnedCurve,
            };
        }

        rankCorrelations(seriesProvider, targetKey, defs, method = 'pearson') {
            const targetSeries = seriesProvider(targetKey);
            const results = [];

            for (const key of Object.keys(defs)) {
                if (key === targetKey) continue;
                const candidateSeries = seriesProvider(key);
                if (!candidateSeries || candidateSeries.length !== targetSeries.length) continue;

                const xs = [];
                const ys = [];
                for (let i = 0; i < targetSeries.length; i++) {
                    const xv = candidateSeries[i];
                    const yv = targetSeries[i];
                    if (xv !== null && xv !== undefined && !Number.isNaN(xv) && yv !== null && yv !== undefined && !Number.isNaN(yv)) {
                        xs.push(xv);
                        ys.push(yv);
                    }
                }

                if (xs.length < 3) continue;
                const coef = method === 'spearman' ? this.spearman(xs, ys) : this.pearson(xs, ys);
                if (coef === null || Number.isNaN(coef)) continue;

                results.push({
                    key,
                    label: defs[key].label,
                    category: defs[key].category,
                    coef,
                    absCoef: Math.abs(coef),
                    n: xs.length,
                });
            }

            return results.sort((a, b) => b.absCoef - a.absCoef);
        }

        computeFactorBreakdown(trips, groupBy, targetKey, defs = null, unitFlags = null) {
            const flags = unitFlags || this.getUnitFlags();
            const metricDefs = defs || this.getDefinitions(flags);
            const spec = metricDefs[targetKey];
            if (!spec || !Array.isArray(trips) || trips.length === 0) return [];

            const distUnit = flags.isImperial ? 'mi' : 'km';
            const speedUnit = flags.isImperial ? 'mph' : 'km/h';
            let bucketDefs = [];

            if (groupBy === 'distance') {
                const edges = flags.isImperial ? [0, 1.5, 3, 10, 20, 40, Infinity] : [0, 2, 5, 15, 30, 60, Infinity];
                bucketDefs = edges.slice(0, -1).map((lo, idx) => {
                    const hi = edges[idx + 1];
                    const label = hi === Infinity ? `>${lo} ${distUnit}` : `${lo}-${hi} ${distUnit}`;
                    return {
                        label,
                        match: (t) => {
                            const d = this.extractDisplayValue(t, 'distance_km', metricDefs, flags);
                            return d !== null && d >= lo && d < hi;
                        },
                    };
                });
            } else if (groupBy === 'speed') {
                const edges = flags.isImperial ? [0, 15, 25, 40, 55, 70, Infinity] : [0, 20, 40, 60, 80, 110, Infinity];
                bucketDefs = edges.slice(0, -1).map((lo, idx) => {
                    const hi = edges[idx + 1];
                    const label = hi === Infinity ? `>${lo} ${speedUnit}` : `${lo}-${hi} ${speedUnit}`;
                    return {
                        label,
                        match: (t) => {
                            const s = this.extractDisplayValue(t, 'average_speed_kmh', metricDefs, flags);
                            return s !== null && s >= lo && s < hi;
                        },
                    };
                });
            } else if (groupBy === 'ev_ratio') {
                const edges = [0, 20, 40, 60, 80, 100.01];
                bucketDefs = edges.slice(0, -1).map((lo, idx) => {
                    const hi = edges[idx + 1];
                    const label = `${lo}-${Math.round(hi === 100.01 ? 100 : hi)}%`;
                    return {
                        label,
                        match: (t) => t.ev_ratio_pct !== null && t.ev_ratio_pct !== undefined && t.ev_ratio_pct >= lo && t.ev_ratio_pct < hi,
                    };
                });
            } else if (groupBy === 'hour') {
                const ranges = [
                    [0, 6, '00-06h'],
                    [6, 9, '06-09h'],
                    [9, 12, '09-12h'],
                    [12, 15, '12-15h'],
                    [15, 18, '15-18h'],
                    [18, 21, '18-21h'],
                    [21, 24, '21-24h'],
                ];
                bucketDefs = ranges.map(([lo, hi, label]) => ({
                    label,
                    match: (t) => t.hour !== undefined && t.hour >= lo && t.hour < hi,
                }));
            } else if (groupBy === 'weekday') {
                const names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
                bucketDefs = names.map((label, dayIdx) => ({
                    label,
                    match: (t) => t.weekday === dayIdx,
                }));
            } else if (groupBy === 'month') {
                const names = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
                bucketDefs = names.map((label, idx) => ({
                    label,
                    match: (t) => t.month === idx + 1,
                }));
            } else if (groupBy === 'day_night') {
                bucketDefs = [
                    { label: 'Daytime', match: (t) => !t.night_trip },
                    { label: 'Night Trip', match: (t) => Boolean(t.night_trip) },
                ];
            }

            return bucketDefs.map((b) => {
                const matched = trips.filter(b.match);
                const valMean = this.computeOverallMetricMean(matched, targetKey, true, metricDefs, flags);
                const displayVals = matched
                    .map((t) => this.extractDisplayValue(t, targetKey, metricDefs, flags))
                    .filter((v) => v !== null);
                const median = this.computeMedian(displayVals);
                return {
                    label: b.label,
                    count: matched.length,
                    mean: valMean,
                    median,
                };
            });
        }
    }

    window.analyticsMetrics = new AnalyticsMetricsEngine();
})();
