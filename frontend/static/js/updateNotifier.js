(function () {
    const TOAST_SESSION_KEY = 'updateToastShownFor';
    const I18N_WAIT_MS = 3000;
    // Shown instead of the git branch, which only builds from a clone know.
    const CHANNEL_ORIGINS = { image: 'image', addon: 'Home Assistant' };

    /** sessionStorage can throw when storage is blocked by the browser; treat that as "not stored". */
    const sessionStore = {
        get(key) {
            try {
                return window.sessionStorage.getItem(key);
            } catch (err) {
                console.warn('sessionStorage unavailable:', err);
                return null;
            }
        },
        set(key, value) {
            try {
                window.sessionStorage.setItem(key, value);
            } catch (err) {
                console.warn('sessionStorage unavailable:', err);
            }
        },
    };

    const t = (key, fallback, placeholders = {}) => {
        const text = window.i18n ? window.i18n.t(key, placeholders) : key;
        if (text !== key) return text;
        return Object.entries(placeholders).reduce((acc, [name, value]) => acc.replace(`{${name}}`, value), fallback);
    };

    /** Turns an /api/version status into user-facing text (shared by the sidebar and the settings page). */
    class UpdateStatusText {
        static installed(status) {
            const current = status?.current || {};
            const version = `v${current.version || '?'}`;
            if (!current.short_commit) return version;
            const origin = current.branch || CHANNEL_ORIGINS[current.channel] || 'HEAD';
            return `${version} · ${origin} @ ${current.short_commit}`;
        }

        /** True for the prebuilt Docker image, which is updated with a pull instead of a rebuild. */
        static isImage(status) {
            return status?.current?.channel === 'image';
        }

        /** True for the Home Assistant add-on, whose updates Home Assistant announces and installs. */
        static isAddon(status) {
            return status?.current?.channel === 'addon';
        }

        /** Installed pytoyoda version, plus the latest one from PyPI when that is newer. */
        static pytoyoda(status) {
            const info = status?.pytoyoda || {};
            if (!info.installed) return t('update.pytoyoda_unknown', 'Unknown');
            if (!info.is_newer) return info.installed;
            return `${info.installed} · ${t('update.pytoyoda_latest', 'latest: {version}', { version: info.latest })}`;
        }

        static latest(status) {
            const parts = [];
            const commit = status?.latest_commit;
            if (commit) {
                const message = commit.message ? ` – ${commit.message}` : '';
                parts.push(`${status.branch} @ ${commit.short_sha}${message}`);
            }
            const release = status?.latest_release;
            parts.push(release
                ? t('update.release_label', 'Release {version}', { version: release.tag })
                : t('update.no_release', 'No release published'));
            return parts.join(' · ');
        }

        static commitsText(count) {
            return count === 1
                ? t('update.commits_available_one', '1 new commit is available on GitHub.')
                : t('update.commits_available_other', '{count} new commits are available on GitHub.', { count });
        }

        /** One-sentence description of an available update. */
        static updateSentence(status) {
            if (status.update_kind === 'pytoyoda') {
                return t('update.pytoyoda_available', 'pytoyoda {version} is available (installed: {installed}).', {
                    version: status.pytoyoda?.latest || '',
                    installed: status.pytoyoda?.installed || '?',
                });
            }
            if (status.update_kind === 'release') {
                return t('update.release_available', 'Version {version} is available.', {
                    version: (status.latest_release?.tag || '').replace(/^v/i, ''),
                });
            }
            return UpdateStatusText.commitsText(status.behind_by);
        }

        static linkLabel(status) {
            if (status.update_kind === 'pytoyoda') return t('update.view_pypi', 'View on PyPI');
            return status.update_kind === 'release'
                ? t('update.view_release', 'View release')
                : t('update.view_changes', 'View changes');
        }

        /** How to install the available update: a pytoyoda-only update needs a rebuild without cache. */
        static howTo(status) {
            const isPytoyoda = status.update_kind === 'pytoyoda';
            if (UpdateStatusText.isImage(status)) {
                const pull = t('update.how_to_image', 'To update, run: docker compose pull && docker compose up -d');
                if (!isPytoyoda) return pull;
                return `${t('update.image_pytoyoda_delay', 'The new image is usually available within a day.')} ${pull}`;
            }
            return isPytoyoda
                ? t('update.how_to_pytoyoda', 'To install it, rebuild the container without cache: docker compose build --pull --no-cache && docker compose up -d')
                : t('update.how_to', 'To update, run git pull and rebuild the container.');
        }

        /** Status line for the settings page. */
        static summary(status) {
            if (!status) return '';
            if (UpdateStatusText.isAddon(status)) {
                return t('update.status_addon', 'Home Assistant tells you about updates and installs them, including new pytoyoda versions.');
            }
            if (status.checking) return t('update.status_checking', 'Checking…');
            const errors = status.errors || [];
            const comparison = status.comparison;
            const disabledText = t('update.status_disabled', 'Automatic update checks are disabled.');
            if (!status.last_checked) {
                return status.enabled ? t('update.status_never', 'Not checked yet.') : disabledText;
            }
            // Only claim "latest" when the signal that decides updates succeeded: the commit comparison,
            // or the release check in releases mode / for builds without a known commit.
            const releaseDecides = status.notify_on === 'releases' || !status.current?.commit;
            const signalSucceeded = Boolean(comparison) || (releaseDecides && Boolean(status.latest_release));
            let text;
            if (status.update_available) {
                text = UpdateStatusText.updateSentence(status);
                if (status.dismissed) text += ` ${t('update.status_dismissed', '(dismissed)')}`;
            } else if (comparison?.status === 'unknown_local') {
                text = t('update.status_local', 'Local build: this commit is not on GitHub.');
            } else if (comparison?.status === 'ahead') {
                text = t('update.status_ahead', 'Your build is ahead of GitHub (development build).');
            } else if (status.behind_by > 0) {
                text = t('update.status_commits_only', '{count} newer commits on GitHub, but no new release yet.', {
                    count: status.behind_by,
                });
            } else if (errors.length === 0 || signalSucceeded) {
                text = t('update.status_up_to_date', 'You are running the latest version.');
            }
            if (errors.length > 0) {
                const errorText = t('update.status_error', 'Last check had problems: {error}', { error: errors.join(' ') });
                text = text ? `${text} ${errorText}` : errorText;
            }
            // The last result may be old once automatic checks are off; say so up front.
            if (!status.enabled) text = text ? `${disabledText} ${text}` : disabledText;
            return text || '';
        }
    }

    /** Shows the running version in the sidebar and announces available updates. */
    class UpdateNotifier {
        constructor() {
            this.indicator = document.getElementById('app-version-indicator');
            this.indicatorText = this.indicator?.querySelector('.version-text');
            this.pytoyodaText = document.getElementById('pytoyoda-version-indicator');
            this.settingsLink = document.querySelector('.nav-link[href="/settings"]');
            this.mobileMenuBtn = document.getElementById('mobile-menu-toggle');
            this.status = null;
            this.toast = null;
        }

        async init() {
            window.addEventListener('i18nUpdated', () => this.renderIndicator());
            try {
                const [status] = await Promise.all([
                    window.apiClient.getJson('/api/version'),
                    UpdateNotifier.waitForTranslations(),
                ]);
                this.render(status);
            } catch (err) {
                console.error('Failed to load version status:', err);
            }
        }

        static waitForTranslations() {
            if (window.i18n && Object.keys(window.i18n.translations || {}).length > 0) return Promise.resolve();
            return new Promise((resolve) => {
                const timer = setTimeout(resolve, I18N_WAIT_MS);
                window.addEventListener('i18nUpdated', () => {
                    clearTimeout(timer);
                    resolve();
                }, { once: true });
            });
        }

        /** Applies a fresh status (also called by the settings page after "Check now" / "Dismiss"). */
        render(status) {
            this.status = status;
            this.renderIndicator();
            this.maybeShowToast();
            window.dispatchEvent(new CustomEvent('updateStatusChanged', { detail: status }));
        }

        renderIndicator() {
            const status = this.status;
            if (!this.indicator || !status) return;
            const notify = Boolean(status.notify);
            const version = `v${status.current?.version || '?'}`;

            this.indicator.classList.remove('hidden');
            this.indicator.classList.toggle('update-available', notify);
            this.indicatorText.textContent = notify
                ? `${t('update.available_short', 'Update available')} (${version})`
                : version;
            this.indicator.title = notify
                ? UpdateStatusText.updateSentence(status)
                : UpdateStatusText.installed(status);
            const pytoyodaVersion = status.pytoyoda?.installed;
            if (this.pytoyodaText) {
                this.pytoyodaText.classList.toggle('hidden', !pytoyodaVersion);
                this.pytoyodaText.textContent = pytoyodaVersion ? `pytoyoda ${pytoyodaVersion}` : '';
            }
            this.settingsLink?.classList.toggle('has-update', notify);
            this.mobileMenuBtn?.classList.toggle('has-update', notify);
            if (!notify) this.closeToast();
        }

        closeToast() {
            this.toast?.remove();
            this.toast = null;
        }

        maybeShowToast() {
            const status = this.status;
            if (!status?.notify || !window.showToast) return;
            if (sessionStore.get(TOAST_SESSION_KEY) === status.update_key) return;
            sessionStore.set(TOAST_SESSION_KEY, status.update_key);

            const actions = [];
            if (status.update_url) {
                actions.push({ label: UpdateStatusText.linkLabel(status), href: status.update_url });
            }
            // Dismissing is a server-side change, so view-only accounts only get the close button.
            if (!window.isViewOnly()) {
                actions.push({ label: t('update.dismiss', 'Dismiss'), onClick: () => this.dismiss() });
            }

            this.closeToast();
            const message = `${UpdateStatusText.updateSentence(status)} ${UpdateStatusText.howTo(status)}`;
            this.toast = window.showToast(message, 'info', true, actions);
        }

        /** Dismisses the current update server-side; returns true so the toast closes. */
        async dismiss() {
            const status = await window.apiClient.postJson('/api/version/dismiss');
            this.render(status);
            return true;
        }
    }

    window.UpdateStatusText = UpdateStatusText;
    window.waitForTranslations = UpdateNotifier.waitForTranslations;
    document.addEventListener('DOMContentLoaded', () => {
        window.updateNotifier = new UpdateNotifier();
        window.updateNotifier.init();
    });
})();
