(function () {
    const MIN_PASSWORD_LENGTH = 8;

    // C-struct-like page modes: endpoint plus the i18n keys/fallbacks of the heading and submit button.
    const MODES = {
        signin: {
            endpoint: 'api/auth/login',
            heading: { key: 'login.sign_in_title', fallback: 'Sign In' },
            submit: { key: 'login.sign_in', fallback: 'Sign In' },
            passwordAutocomplete: 'current-password',
        },
        setup: {
            endpoint: 'api/auth/setup',
            heading: { key: 'login.setup_title', fallback: 'Create Admin Account' },
            submit: { key: 'login.create_account', fallback: 'Create Account' },
            passwordAutocomplete: 'new-password',
        },
    };

    const t = (key, fallback, placeholders) => window.translateText(key, fallback, placeholders);

    /** Sign-in page, or the one-time initial admin setup while no account exists. */
    class LoginPage {
        constructor() {
            this.form = document.getElementById('login-form');
            this.heading = document.getElementById('login-heading');
            this.intro = document.getElementById('login-setup-intro');
            this.usernameInput = document.getElementById('login-username');
            this.passwordInput = document.getElementById('login-password');
            this.confirmGroup = document.getElementById('login-confirm-group');
            this.confirmInput = document.getElementById('login-password-confirm');
            this.submitBtn = document.getElementById('login-submit');
            this.langSelect = document.getElementById('login-language-select');
            this.mode = 'signin';
        }

        /** Post-login target from ?next=, limited to same-site paths (mirrors the server-side check). */
        static safeNextPath() {
            const next = new URLSearchParams(window.location.search).get('next') || '';
            const unsafe = !next.startsWith('/') || next.startsWith('//') || next.startsWith('/\\') || /(?:^|\/)login(?:$|[/?#])/.test(next);
            return unsafe ? './' : next;
        }

        setText(el, spec) {
            el.dataset.i18n = spec.key;
            el.textContent = t(spec.key, spec.fallback);
        }

        applyMode(mode) {
            this.mode = mode;
            const spec = MODES[mode];
            const isSetup = mode === 'setup';
            this.setText(this.heading, spec.heading);
            this.setText(this.submitBtn, spec.submit);
            this.intro.classList.toggle('hidden', !isSetup);
            this.confirmGroup.classList.toggle('hidden', !isSetup);
            this.passwordInput.autocomplete = spec.passwordAutocomplete;
        }

        async loadStatus() {
            try {
                const status = await window.apiClient.getJson('api/auth/status');
                if (status.allow_unsecure || status.authenticated) {
                    window.location.replace(LoginPage.safeNextPath());
                    return;
                }
                this.applyMode(status.configured ? 'signin' : 'setup');
            } catch (err) {
                console.error('Failed to load sign-in status:', err);
                window.showErrorToast(err.message);
            }
        }

        /** Returns an error message for invalid input, or null. */
        validate(username, password) {
            if (!username || !password) return t('login.error_required', 'Enter a username and password.');
            if (this.mode !== 'setup') return null;
            if (password.length < MIN_PASSWORD_LENGTH) {
                return t('login.error_password_short', 'The password must be at least 8 characters long.');
            }
            if (password !== this.confirmInput.value) return t('login.error_password_mismatch', 'The passwords do not match.');
            return null;
        }

        async submit() {
            const username = this.usernameInput.value.trim();
            const password = this.passwordInput.value;
            const error = this.validate(username, password);
            if (error) {
                window.showErrorToast(error);
                return;
            }
            this.submitBtn.disabled = true;
            try {
                await window.apiClient.postJson(MODES[this.mode].endpoint, { username, password });
                window.location.replace(LoginPage.safeNextPath());
            } catch (err) {
                console.error(`Dashboard ${this.mode} failed:`, err);
                window.showErrorToast(err.message);
                this.passwordInput.value = '';
                this.submitBtn.disabled = false;
            }
        }

        bindLanguage() {
            this.langSelect.value = localStorage.getItem('language') || 'en';
            this.langSelect.addEventListener('change', () => {
                localStorage.setItem('language', this.langSelect.value);
                window.i18n.locale = this.langSelect.value;
                window.dispatchEvent(new Event('languageChanged'));
            });
        }

        init() {
            if (!this.form) return;
            this.bindLanguage();
            this.form.addEventListener('submit', (event) => {
                event.preventDefault();
                this.submit();
            });
            window.addEventListener('i18nUpdated', () => this.applyMode(this.mode));
            this.loadStatus();
        }
    }

    document.addEventListener('DOMContentLoaded', () => new LoginPage().init());
})();
