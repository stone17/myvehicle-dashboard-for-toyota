(function initSharedUtils() {
    const savedTheme = localStorage.getItem('theme') || 'light';
    document.documentElement.setAttribute('data-theme', savedTheme);

    window.safeLocaleDateString = (date, locales, options) => {
        const d = new Date(date);
        try {
            return d.toLocaleDateString(locales, options);
        } catch (err) {
            console.warn('Invalid timezone/options in safeLocaleDateString, falling back to default timezone:', err);
            const fallback = { ...options };
            delete fallback.timeZone;
            return d.toLocaleDateString(locales, fallback);
        }
    };

    window.safeLocaleString = (date, locales, options) => {
        const d = new Date(date);
        try {
            return d.toLocaleString(locales, options);
        } catch (err) {
            console.warn('Invalid timezone/options in safeLocaleString, falling back to default timezone:', err);
            const fallback = { ...options };
            delete fallback.timeZone;
            return d.toLocaleString(locales, fallback);
        }
    };

    window.safeLocaleTimeString = (date, locales, options) => {
        const d = new Date(date);
        try {
            return d.toLocaleTimeString(locales, options);
        } catch (err) {
            console.warn('Invalid timezone/options in safeLocaleTimeString, falling back to default timezone:', err);
            const fallback = { ...options };
            delete fallback.timeZone;
            return d.toLocaleTimeString(locales, fallback);
        }
    };

    /** Translates a key, falling back to the given text (with {placeholders}) while locales are loading. */
    window.translateText = (key, fallback, placeholders = {}) => {
        const text = window.i18n ? window.i18n.t(key, placeholders) : key;
        if (text !== key) return text;
        return Object.entries(placeholders).reduce((acc, [name, value]) => acc.replace(`{${name}}`, value), fallback);
    };

    /** True when a view-only account is signed in (the server renders body.view-only). */
    window.isViewOnly = () => document.body.classList.contains('view-only');

    window.hasCoordinates = (lat, lon) => {
        const isValid = (v) => v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v));
        return isValid(lat) && isValid(lon);
    };

    function getToastContainer() {
        let container = document.getElementById('toast-notification-container');
        if (!container) {
            container = document.createElement('div');
            container.id = 'toast-notification-container';
            container.className = 'toast-container';
            document.body.appendChild(container);
        }
        return container;
    }

    function createToastAction(action, toast) {
        if (action.href) {
            const link = document.createElement('a');
            link.className = 'toast-action';
            link.href = action.href;
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
            link.textContent = action.label;
            return link;
        }
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'toast-action';
        button.textContent = action.label;
        button.addEventListener('click', async () => {
            button.disabled = true;
            try {
                if (await action.onClick?.()) toast.remove();
            } catch (err) {
                console.error(`Toast action '${action.label}' failed:`, err);
                window.showErrorToast(`${action.label}: ${err.message}`);
            } finally {
                button.disabled = false;
            }
        });
        return button;
    }

    /**
     * Shows a toast. Optional actions render as buttons/links next to the message:
     * [{ label, href }] opens a link in a new tab, [{ label, onClick }] runs a callback
     * (return true from onClick to close the toast).
     */
    window.showToast = (message, type = 'error', persistent = null, actions = []) => {
        if (!message) return null;
        const isPersistent = persistent !== null ? persistent : (type === 'error');
        const container = getToastContainer();

        const toast = document.createElement('div');
        toast.className = `toast-notification toast-${type}`;
        toast.setAttribute('role', 'alert');

        const textSpan = document.createElement('span');
        textSpan.className = 'toast-message';
        textSpan.textContent = message;

        const closeBtn = document.createElement('button');
        closeBtn.type = 'button';
        closeBtn.className = 'toast-close-btn';
        closeBtn.setAttribute('aria-label', 'Close notification');
        closeBtn.innerHTML = '&times;';
        closeBtn.addEventListener('click', () => {
            toast.remove();
        });

        const body = document.createElement('div');
        body.className = 'toast-body';
        body.appendChild(textSpan);
        if (actions.length > 0) {
            const actionsEl = document.createElement('div');
            actionsEl.className = 'toast-actions';
            actions.forEach((action) => actionsEl.appendChild(createToastAction(action, toast)));
            body.appendChild(actionsEl);
        }

        toast.appendChild(body);
        toast.appendChild(closeBtn);
        container.appendChild(toast);

        if (!isPersistent) {
            setTimeout(() => {
                if (toast.parentNode) {
                    toast.remove();
                }
            }, 5000);
        }
        return toast;
    };

    window.showErrorToast = (message) => {
        window.showToast(message, 'error', true);
    };

    window.clearStatusMessage = (element) => {
        if (!element) return;
        if (element.timeoutId) {
            clearTimeout(element.timeoutId);
            element.timeoutId = null;
        }
        element.textContent = '';
        element.className = 'status-message';
    };

    window.showStatusMessage = (element, message, type = 'info', duration = 5000) => {
        if (type === 'error') {
            window.showErrorToast(message);
        }
        if (!element) return;
        if (element.timeoutId) {
            clearTimeout(element.timeoutId);
            element.timeoutId = null;
        }
        element.textContent = message;
        element.className = `status-message ${type} visible`;

        if (type !== 'error' && duration > 0) {
            element.timeoutId = setTimeout(() => window.clearStatusMessage(element), duration);
        }
    };

    function initThemeToggle() {
        const toggleBtn = document.getElementById('theme-toggle');
        const iconLight = document.getElementById('theme-icon-light');
        const iconDark = document.getElementById('theme-icon-dark');

        if (!toggleBtn || !iconLight || !iconDark) return;

        function updateIcon(theme) {
            if (theme === 'dark' || theme === 'dim') {
                iconLight.classList.remove('hidden');
                iconDark.classList.add('hidden');
            } else {
                iconLight.classList.add('hidden');
                iconDark.classList.remove('hidden');
            }
        }

        const initialTheme = document.documentElement.getAttribute('data-theme') || 'light';
        updateIcon(initialTheme);

        toggleBtn.addEventListener('click', () => {
            const currentTheme = document.documentElement.getAttribute('data-theme') || 'light';
            const themes = ['light', 'dark', 'dim'];
            const nextIndex = (themes.indexOf(currentTheme) + 1) % themes.length;
            const newTheme = themes[nextIndex];

            document.documentElement.setAttribute('data-theme', newTheme);
            localStorage.setItem('theme', newTheme);
            updateIcon(newTheme);

            window.dispatchEvent(new Event('themeChanged'));
        });
    }

    class SidebarNavigation {
        constructor() {
            this.sidebar = document.getElementById('app-sidebar');
            this.desktopToggle = document.getElementById('sidebar-toggle');
            this.mobileToggle = document.getElementById('mobile-menu-toggle');
            this.backdrop = document.getElementById('sidebar-backdrop');
            this.mobileQuery = window.matchMedia('(max-width: 768px)');
        }

        init() {
            if (!this.sidebar) return;

            if (localStorage.getItem('sidebarExpanded') === 'false') {
                this.sidebar.classList.add('collapsed');
            }

            this.desktopToggle?.addEventListener('click', () => {
                if (this.mobileQuery.matches) {
                    this.setMobileOpen(false);
                } else {
                    this.toggleDesktop();
                }
            });
            this.mobileToggle?.addEventListener('click', () => this.setMobileOpen(!this.isMobileOpen()));
            this.backdrop?.addEventListener('click', () => this.setMobileOpen(false));
            this.sidebar.querySelectorAll('.nav-link, .version-indicator').forEach((link) => {
                link.addEventListener('click', () => this.setMobileOpen(false));
            });
            document.addEventListener('keydown', (event) => {
                if (event.key === 'Escape' && this.isMobileOpen()) this.setMobileOpen(false);
            });
            this.mobileQuery.addEventListener('change', (event) => {
                if (!event.matches) this.setMobileOpen(false);
            });
        }

        isMobileOpen() {
            return this.sidebar.classList.contains('mobile-open');
        }

        toggleDesktop() {
            this.sidebar.classList.toggle('collapsed');
            localStorage.setItem('sidebarExpanded', String(!this.sidebar.classList.contains('collapsed')));
            window.dispatchEvent(new Event('resize'));
        }

        setMobileOpen(open) {
            this.sidebar.classList.toggle('mobile-open', open);
            this.backdrop?.classList.toggle('visible', open);
            document.body.classList.toggle('mobile-nav-open', open);
            this.mobileToggle?.setAttribute('aria-expanded', String(open));
        }
    }

    /** Sidebar sign-out button (only rendered while signed in behind the login wall). */
    function initLogoutButton() {
        const logoutBtn = document.getElementById('logout-btn');
        if (!logoutBtn) return;
        logoutBtn.addEventListener('click', async () => {
            logoutBtn.disabled = true;
            try {
                await window.apiClient.postJson('/api/auth/logout');
                window.location.href = '/login';
            } catch (err) {
                console.error('Sign-out failed:', err);
                window.showErrorToast(`${window.translateText('nav.logout', 'Sign out')}: ${err.message}`);
                logoutBtn.disabled = false;
            }
        });
    }

    function initCollapsiblePanels() {
        const collapsibleHeaders = document.querySelectorAll('.collapsible-header');
        collapsibleHeaders.forEach((header) => {
            header.addEventListener('click', function onHeaderClick() {
                const content = this.nextElementSibling;
                const indicator = this.querySelector('.toggle-indicator');
                if (!content) return;
                const isOpen = content.classList.toggle('open');
                if (indicator) {
                    indicator.innerHTML = isOpen ? '&#9650;' : '&#9660;';
                }
            });
        });
    }

    document.addEventListener('DOMContentLoaded', () => {
        initThemeToggle();
        new SidebarNavigation().init();
        initCollapsiblePanels();
        initLogoutButton();
    });
})();
