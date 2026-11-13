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

    window.showToast = (message, type = 'error', persistent = null) => {
        if (!message) return;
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

        toast.appendChild(textSpan);
        toast.appendChild(closeBtn);
        container.appendChild(toast);

        if (!isPersistent) {
            setTimeout(() => {
                if (toast.parentNode) {
                    toast.remove();
                }
            }, 5000);
        }
    };

    window.showErrorToast = (message) => {
        window.showToast(message, 'error', true);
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
            element.timeoutId = setTimeout(() => {
                element.textContent = '';
                element.className = 'status-message';
                element.timeoutId = null;
            }, duration);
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

    function initSidebarNavigation() {
        const sidebar = document.getElementById('app-sidebar');
        const sidebarToggle = document.getElementById('sidebar-toggle');
        if (!sidebar || !sidebarToggle) return;

        const isExpanded = localStorage.getItem('sidebarExpanded') !== 'false';
        if (!isExpanded) {
            sidebar.classList.add('collapsed');
        }

        sidebarToggle.addEventListener('click', () => {
            sidebar.classList.toggle('collapsed');
            const expandedNow = !sidebar.classList.contains('collapsed');
            localStorage.setItem('sidebarExpanded', String(expandedNow));
            window.dispatchEvent(new Event('resize'));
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
        initSidebarNavigation();
        initCollapsiblePanels();
    });
})();
