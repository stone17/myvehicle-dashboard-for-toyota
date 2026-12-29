class UnitFormatter {
    constructor() {
        this.KM_TO_MI = 0.621371;
        this.L_TO_GAL_US = 0.264172;
        this.L_TO_GAL_UK = 0.219969;
    }

    getUnitFlags(unitSystem = null) {
        const sys = unitSystem || window.appConfig?.unit_system || 'metric';
        return {
            unitSystem: sys,
            isImperial: sys.startsWith('imperial'),
            isUk: sys === 'imperial_uk',
            isFahrenheit: sys === 'imperial_us',
        };
    }

    getUnitSystemInfo(unitSystem = null) {
        return this.getUnitFlags(unitSystem);
    }

    getDistanceUnit(unitSystem = null) {
        return this.getLabels(unitSystem).distance;
    }

    getConsumptionUnit(unitSystem = null) {
        return this.getLabels(unitSystem).consumption;
    }

    getVolumeUnit(unitSystem = null) {
        return this.getLabels(unitSystem).fuel;
    }

    getSpeedUnit(unitSystem = null) {
        return this.getLabels(unitSystem).speed;
    }

    l100kmToMpg(l100km, isUk = false) {
        if (!l100km || l100km <= 0) return 0;
        const factor = isUk ? 282.481 : 235.214;
        return factor / l100km;
    }

    kwh100kmToMiPerKwh(kwh100km) {
        if (!kwh100km || kwh100km <= 0) return 0;
        return (100 * this.KM_TO_MI) / kwh100km;
    }

    convertDistance(km, isImperial = false) {
        if (km === null || km === undefined) return null;
        return isImperial ? km * this.KM_TO_MI : km;
    }

    convertSpeed(kmh, isImperial = false) {
        if (kmh === null || kmh === undefined) return null;
        return isImperial ? kmh * this.KM_TO_MI : kmh;
    }

    convertVolume(liters, isImperial = false, isUk = false) {
        if (liters === null || liters === undefined) return null;
        if (!isImperial) return liters;
        return liters * (isUk ? this.L_TO_GAL_UK : this.L_TO_GAL_US);
    }

    convertTemperature(celsius, isFahrenheit = false) {
        if (celsius === null || celsius === undefined || Number.isNaN(Number(celsius))) return null;
        const value = Number(celsius);
        return isFahrenheit ? value * 9.0 / 5.0 + 32.0 : value;
    }

    getLabels(unitSystem = null) {
        const { isImperial, isUk, isFahrenheit } = this.getUnitFlags(unitSystem);
        return {
            isImperial,
            isUk,
            distance: isImperial ? 'mi' : 'km',
            speed: isImperial ? 'mph' : 'km/h',
            consumption: isImperial ? (isUk ? 'UK MPG' : 'US MPG') : 'L/100km',
            consumptionShort: isImperial ? (isUk ? 'mpg (UK)' : 'mpg (US)') : 'L/100km',
            fuel: isImperial ? (isUk ? 'UK gal' : 'US gal') : 'L',
            electricConsumption: isImperial ? 'mi/kWh' : 'kWh/100km',
            energy: 'kWh',
            socRate: isImperial ? '%/100mi' : '%/100km',
            temperature: isFahrenheit ? '°F' : '°C',
        };
    }

    /** Minutes as "42 min" or "1h 25m". */
    formatMinutes(minutes) {
        if (minutes === null || minutes === undefined) return 'N/A';
        const total = Math.round(minutes);
        return total < 60 ? `${total} min` : `${Math.floor(total / 60)}h ${total % 60}m`;
    }

    formatDurationHms(seconds) {
        if (seconds === null || seconds === undefined) return 'N/A';
        const hours = Math.floor(seconds / 3600);
        const minutes = Math.floor((seconds % 3600) / 60);
        const secs = Math.floor(seconds % 60);
        return `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
    }
}

window.unitFormatter = new UnitFormatter();
