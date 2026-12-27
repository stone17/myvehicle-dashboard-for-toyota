class ApiClient {
    /** Normalizes an app-relative URL so subpath and Home Assistant Ingress prefixes are preserved. */
    static resolveUrl(url) {
        const text = String(url);
        if (/^[a-zA-Z][a-zA-Z\d+\-.]*:/.test(text) || text.startsWith('//')) {
            return text;
        }
        return text.replace(/^\/+/, '');
    }

    static isLoginPage() {
        return /(?:^|\/)login\/?$/.test(window.location.pathname);
    }

    /** Sends the browser to the sign-in page (keeping the current page as the post-login target). */
    static redirectToLogin() {
        const next = `${window.location.pathname}${window.location.search}`;
        window.location.href = `login?next=${encodeURIComponent(next)}`;
    }

    /** fetch() that sends the browser to the sign-in page when the session has ended. */
    async request(url, options = {}) {
        const resolved = ApiClient.resolveUrl(url);
        const response = await fetch(resolved, options);
        if (response.status === 401 && !resolved.startsWith('api/auth/') && !ApiClient.isLoginPage()) {
            ApiClient.redirectToLogin();
        }
        return response;
    }

    async requestJson(url, options = {}) {
        return ApiClient.parseJson(await this.request(url, options), url);
    }

    /** The response's JSON; throws an Error with the server's message for a failed request. */
    static async parseJson(response, url) {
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

    /** Sends a file as the request body. */
    async postFile(url, file) {
        return this.requestJson(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/octet-stream' },
            body: file,
        });
    }

    /** Saves a file from the server in the browser's downloads; unlike a link, failures throw an Error. */
    async downloadFile(url, fallbackName) {
        const response = await this.request(url);
        if (!response.ok) await ApiClient.parseJson(response, url);
        const name = /filename="?([^";]+)"?/.exec(response.headers.get('Content-Disposition') || '')?.[1];
        const objectUrl = URL.createObjectURL(await response.blob());
        const link = document.createElement('a');
        link.href = objectUrl;
        link.download = name || fallbackName;
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(objectUrl), 60000);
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
            const config = await this.getJson('api/config');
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
            const result = await this.postJson('api/config', newSettings);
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
