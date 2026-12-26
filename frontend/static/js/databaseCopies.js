(function () {
    const t = (key, fallback, placeholders) => window.translateText(key, fallback, placeholders);
    const COPIES_TO_KEEP = { min: 1, max: 10, fallback: 3 };
    const SIZE_UNITS = ['B', 'KB', 'MB', 'GB'];

    const formatSize = (bytes) => {
        let value = bytes;
        let unit = 0;
        while (value >= 1000 && unit < SIZE_UNITS.length - 1) {
            value /= 1000;
            unit += 1;
        }
        return `${value.toLocaleString(undefined, { maximumFractionDigits: value < 10 && unit > 1 ? 1 : 0 })} ${SIZE_UNITS[unit]}`;
    };

    const formatDate = (iso) => window.safeLocaleString(iso, undefined, { timeZone: window.appConfig?.timezone || 'UTC' });

    /** The copies saved before imports: list with restore and delete, and how many are kept. */
    class DatabaseCopiesPanel {
        /** 'run' executes an action with locked buttons and shows its result or error. */
        constructor(run) {
            this.run = run;
            this.sizeEl = document.getElementById('database-size');
            this.table = document.getElementById('database-copies-table');
            this.body = document.getElementById('database-copies-body');
            this.emptyEl = document.getElementById('database-copies-none');
            this.keepForm = document.getElementById('database-copies-form');
            this.keepInput = document.getElementById('database-copies-keep');
            this.keepStatus = document.getElementById('database-copies-status');
            this.data = null;
        }

        load(databaseConfig) {
            this.keepInput.value = databaseConfig.copies_to_keep ?? COPIES_TO_KEEP.fallback;
            return this.refresh();
        }

        async refresh() {
            try {
                this.data = await window.apiClient.getJson('/api/database/copies');
                this.render();
            } catch (err) {
                console.error('Failed to load the database copies:', err);
                window.showErrorToast(`${t('settings.database_copies_failed', 'Failed to load the saved copies')}: ${err.message}`);
            }
        }

        render() {
            if (!this.data) return;
            const { size_bytes: size, copies } = this.data;
            this.sizeEl.textContent = t('settings.database_size', 'Size of the database: {size}. Saved copies: {copies_size}.', {
                size: formatSize(size),
                copies_size: formatSize(copies.reduce((sum, copy) => sum + copy.size_bytes, 0)),
            });
            this.table.classList.toggle('hidden', copies.length === 0);
            this.emptyEl.classList.toggle('hidden', copies.length > 0);
            this.body.replaceChildren(...copies.map((copy) => this.buildRow(copy)));
        }

        buildRow(copy) {
            const row = document.createElement('tr');
            [formatDate(copy.saved_at), copy.trips?.toLocaleString() ?? '–', formatSize(copy.size_bytes)].forEach((text) => {
                const cell = document.createElement('td');
                cell.textContent = text;
                row.appendChild(cell);
            });
            const actions = document.createElement('div');
            actions.className = 'settings-row-actions';
            actions.append(
                this.buildButton(t('settings.database_copies_restore', 'Restore'), 'small-btn', () => this.restore(copy)),
                this.buildButton(t('settings.security_delete', 'Delete'), 'small-btn btn-danger', () => this.remove(copy))
            );
            const cell = document.createElement('td');
            cell.appendChild(actions);
            row.appendChild(cell);
            return row;
        }

        buildButton(text, className, onClick) {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = className;
            button.textContent = text;
            button.addEventListener('click', onClick);
            return button;
        }

        async restore(copy) {
            const question = t(
                'settings.database_copies_restore_confirm',
                'Go back to the database from {date}? The current database takes its place in the list, so you can undo this.',
                { date: formatDate(copy.saved_at) }
            );
            if (!window.confirm(question)) return;
            await this.run(t('settings.database_copies_restoring', 'Restoring the database…'), async () => {
                const url = `/api/database/copies/${encodeURIComponent(copy.name)}/restore`;
                const result = await window.apiClient.sendJson('PUT', url);
                window.dispatchEvent(new Event('databaseReplaced'));
                return t('settings.database_copies_restored', 'Restored the database with {trips} trips.', result);
            });
        }

        async remove(copy) {
            const question = t(
                'settings.database_copies_delete_confirm',
                'Delete the copy from {date}? This cannot be undone.',
                { date: formatDate(copy.saved_at) }
            );
            if (!window.confirm(question)) return;
            await this.run(t('settings.database_copies_deleting', 'Deleting the copy…'), async () => {
                await window.apiClient.sendJson('DELETE', `/api/database/copies/${encodeURIComponent(copy.name)}`);
                return t('settings.database_copies_deleted', 'Copy deleted.');
            });
        }

        async saveKeep() {
            const count = Number(this.keepInput.value);
            if (!Number.isInteger(count) || count < COPIES_TO_KEEP.min || count > COPIES_TO_KEEP.max) {
                window.showErrorToast(t('settings.database_copies_keep_invalid', 'Please enter a whole number from {min} to {max}.', COPIES_TO_KEEP));
                return;
            }
            try {
                await window.apiClient.saveConfig({ database: { copies_to_keep: count } }, this.keepStatus);
            } catch (err) {
                // saveConfig already surfaced the error; only log here.
                console.error('Failed to save the number of database copies:', err);
            }
        }

        bind() {
            this.keepForm.addEventListener('submit', (event) => {
                event.preventDefault();
                this.saveKeep();
            });
            window.addEventListener('i18nUpdated', () => this.render());
        }
    }

    window.DatabaseCopiesPanel = DatabaseCopiesPanel;
})();
