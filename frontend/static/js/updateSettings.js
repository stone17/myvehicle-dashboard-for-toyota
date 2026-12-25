(function () {
    // While a check is running (or the first automatic check is pending) the status is re-read.
    const POLL_INTERVAL_MS = 1500;
    const MAX_POLLS = 20;

    /** Settings page section for the GitHub update check: toggle, status details, check now and dismiss. */
    class UpdateSettingsPanel {
        constructor() {
            this.form = document.getElementById('update-settings-form');
            this.enabledInput = document.getElementById('update-check-enabled');
            this.notifySelect = document.getElementById('update-notify-on');
            this.notifyGroup = document.getElementById('update-notify-group');
            this.selfCheckEls = document.querySelectorAll('[data-self-check]');
            this.installedEl = document.getElementById('update-installed');
            this.pytoyodaEl = document.getElementById('update-pytoyoda');
            this.latestEl = document.getElementById('update-latest');
            this.statusTextEl = document.getElementById('update-status-text');
            this.lastCheckedEl = document.getElementById('update-last-checked');
            this.checkBtn = document.getElementById('update-check-now-btn');
            this.linkEl = document.getElementById('update-link');
            this.dismissBtn = document.getElementById('update-dismiss-btn');
            this.statusEl = document.getElementById('update-status-message');
            this.status = null;
            this.pollTimer = null;
            this.pollCount = 0;
        }

        load(updateCfg) {
            if (!this.form) return;
            this.enabledInput.checked = updateCfg.enabled !== false;
            this.notifySelect.value = updateCfg.notify_on === 'releases' ? 'releases' : 'commits';
            this.refresh();
        }

        async refresh(syncSidebar = false) {
            try {
                this.render(await window.apiClient.getJson('/api/version'), syncSidebar);
            } catch (err) {
                console.error('Failed to load update status:', err);
                window.showStatusMessage(this.statusEl, `Error: ${err.message}`, 'error');
            }
        }

        /** Renders a status; syncSidebar also updates the sidebar indicator after user actions. */
        render(status, syncSidebar = false) {
            this.status = status;
            const text = window.UpdateStatusText;
            if (!status || !text) return;

            // Home Assistant looks for updates of the add-on, so everything about the own check is hidden.
            const isAddon = text.isAddon(status);
            this.selfCheckEls.forEach((el) => el.classList.toggle('hidden', isAddon));
            // Images are only published for releases, so there is nothing to choose.
            this.notifyGroup?.classList.toggle('hidden', isAddon || text.isImage(status));
            this.installedEl.textContent = text.installed(status);
            this.pytoyodaEl.textContent = text.pytoyoda(status);
            this.latestEl.textContent = status.last_checked ? text.latest(status) : '-';
            this.statusTextEl.textContent = text.summary(status);
            this.lastCheckedEl.textContent = status.last_checked
                ? window.safeLocaleString(status.last_checked, undefined, { timeZone: window.appConfig?.timezone || 'UTC' })
                : '-';

            const hasLink = Boolean(!isAddon && status.update_available && status.update_url);
            this.linkEl.classList.toggle('hidden', !hasLink);
            if (hasLink) {
                this.linkEl.href = status.update_url;
                this.linkEl.textContent = text.linkLabel(status);
            }
            this.dismissBtn.classList.toggle('hidden', !status.notify);
            if (syncSidebar) window.updateNotifier?.render(status);
            this.schedulePoll(status);
        }

        /** Re-reads the status until a running or pending check has finished (bounded). */
        schedulePoll(status) {
            clearTimeout(this.pollTimer);
            const pending = status.checking || (status.enabled && !status.last_checked);
            if (!pending) {
                this.pollCount = 0;
                return;
            }
            if (this.pollCount >= MAX_POLLS) return;
            this.pollCount += 1;
            this.pollTimer = setTimeout(() => this.refresh(true), POLL_INTERVAL_MS);
        }

        /** Disables a button while an async action runs; errors are shown in the section's status line. */
        async runAction(button, action) {
            if (button) button.disabled = true;
            try {
                await action();
            } catch (err) {
                console.error('Update settings action failed:', err);
                window.showStatusMessage(this.statusEl, `Error: ${err.message}`, 'error');
            } finally {
                if (button) button.disabled = false;
            }
        }

        async save() {
            const settings = {
                update_check: {
                    enabled: Boolean(this.enabledInput.checked),
                    notify_on: this.notifySelect.value,
                },
            };
            try {
                await window.apiClient.saveConfig(settings, this.statusEl);
            } catch (err) {
                // saveConfig already surfaced the error toast/status; only log here.
                console.error('Failed to save update settings:', err);
                return;
            }
            await this.refresh(true);
        }

        async checkNow() {
            this.statusTextEl.textContent = window.UpdateStatusText.summary({ checking: true });
            this.render(await window.apiClient.postJson('/api/version/check'), true);
        }

        async dismiss() {
            this.render(await window.apiClient.postJson('/api/version/dismiss'), true);
        }

        bind() {
            if (!this.form) return;
            this.form.addEventListener('submit', (event) => {
                event.preventDefault();
                const submitBtn = this.form.querySelector('button[type="submit"]');
                this.runAction(submitBtn, () => this.save());
            });
            this.checkBtn?.addEventListener('click', () => this.runAction(this.checkBtn, () => this.checkNow()));
            this.dismissBtn?.addEventListener('click', () => this.runAction(this.dismissBtn, () => this.dismiss()));
            window.addEventListener('i18nUpdated', () => this.render(this.status));
            // Keeps the tile in sync when the toast's Dismiss button is used on this page.
            window.addEventListener('updateStatusChanged', (event) => {
                if (event.detail !== this.status) this.render(event.detail);
            });
        }
    }

    window.UpdateSettingsPanel = UpdateSettingsPanel;
})();
