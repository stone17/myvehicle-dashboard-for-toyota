class I18n {
    constructor() {
        this.locale = localStorage.getItem('language') || 'en';
        this.translations = {};
    }

    async init() {
        try {
            const response = await fetch(`/static/locales/${this.locale}.json`);
            if (!response.ok) {
                throw new Error(`Locale '${this.locale}' not found (HTTP ${response.status})`);
            }
            this.translations = await response.json();
        } catch (err) {
            console.error(`Failed to load locale '${this.locale}':`, err);
            if (this.locale !== 'en') {
                try {
                    const fallback = await fetch('/static/locales/en.json');
                    if (fallback.ok) {
                        this.translations = await fallback.json();
                    }
                } catch (fallbackErr) {
                    console.error('Failed to load fallback English locale:', fallbackErr);
                }
            }
        }
        document.documentElement.lang = this.locale;
        this.translateDOM();
        window.dispatchEvent(new Event('i18nUpdated'));
    }

    t(key, placeholders = {}) {
        let text = key.split('.').reduce((obj, part) => (obj ? obj[part] : null), this.translations) || key;
        for (const p of Object.keys(placeholders)) {
            text = text.replace(`{${p}}`, placeholders[p]);
        }
        return text;
    }

    translateDOM(root = document) {
        root.querySelectorAll('[data-i18n]').forEach((el) => {
            const key = el.getAttribute('data-i18n');
            const text = this.t(key);
            const isTextInput = (el.tagName === 'INPUT' && el.type !== 'submit' && el.type !== 'button') || el.tagName === 'TEXTAREA';
            if (!isTextInput && text !== key) {
                el.textContent = text;
            }
        });

        root.querySelectorAll('[data-i18n-placeholder]').forEach((el) => {
            const key = el.getAttribute('data-i18n-placeholder');
            const text = this.t(key);
            if (text !== key) {
                el.setAttribute('placeholder', text);
            }
        });

        root.querySelectorAll('[data-i18n-title]').forEach((el) => {
            const key = el.getAttribute('data-i18n-title');
            const text = this.t(key);
            if (text !== key) {
                el.setAttribute('title', text);
            }
        });
    }
}

window.i18n = new I18n();

document.addEventListener('DOMContentLoaded', async () => {
    await window.i18n.init();
    window.addEventListener('languageChanged', async () => {
        await window.i18n.init();
    });
});
