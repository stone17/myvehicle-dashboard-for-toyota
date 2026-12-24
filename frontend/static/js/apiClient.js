class ApiClient {
    /** Sends the browser to the sign-in page (keeping the current page as the post-login target). */
    static redirectToLogin() {
        const next = `${window.location.pathname}${window.location.search}`;
        window.location.href = `/login?next=${encodeURIComponent(next)}`;
    }

    async requestJson(url, options = {}) {
        const response = await fetch(url, options);
        if (response.status === 401 && !String(url).startsWith('/api/auth/') && window.location.pathname !== '/login') {
            ApiClient.redirectToLogin();
        }
        let data = null;
        try {
            data = await response.json();
        } catch (err) {
            if (response.ok) {
                console.warn(`Non-JSON response from ${url}:`, err);
            }
        }
        if (!response.ok) {
            const detail = data && data.detail ? data.detail : `HTTP ${response.status}`;
            throw new Error(detail);
        }
        return data;
    }

    async getJson(url) {
        return this.requestJson(url);
    }

    /** Sends a JSON body (optional) with any HTTP method. */
    async sendJson(method, url, payload = undefined) {
        const options = { method };
        if (payload !== undefined) {
            options.headers = { 'Content-Type': 'application/json' };
            options.body = JSON.stringify(payload);
        }
        return this.requestJson(url, options);
    }

    async postJson(url, payload = undefined) {
        return this.sendJson('POST', url, payload);
    }

    async loadAppConfig(defaults = {}) {
        window.appConfig = Object.assign(
            { unit_system: 'metric', timezone: 'UTC', dashboard_sensors: {} },
            defaults,
            window.appConfig || {}
        );
        try {
            const config = await this.getJson('/api/config');
            Object.assign(window.appConfig, config);
            if (!window.appConfig.dashboard_sensors) {
                window.appConfig.dashboard_sensors = {};
            }
        } catch (err) {
            console.error('Failed to load application config, using defaults:', err);
        }
        return window.appConfig;
    }

    async saveConfig(newSettings, statusElement = null) {
        try {
            const result = await this.postJson('/api/config', newSettings);
            if (window.appConfig) {
                Object.assign(window.appConfig, newSettings);
            }
            if (statusElement && window.showStatusMessage) {
                window.showStatusMessage(statusElement, result.message || 'Configuration saved.', 'success');
            }
            return result;
        } catch (err) {
            console.error('Error saving configuration:', err);
            if (statusElement && window.showStatusMessage) {
                window.showStatusMessage(statusElement, `Error: ${err.message}`, 'error');
            } else if (window.showErrorToast) {
                window.showErrorToast(`Error saving configuration: ${err.message}`);
            }
            throw err;
        }
    }
}

window.apiClient = new ApiClient();
