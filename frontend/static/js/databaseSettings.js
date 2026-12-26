(function () {
    const t = (key, fallback, placeholders) => window.translateText(key, fallback, placeholders);

    /** Settings section "Database": download the whole database or replace it with a downloaded one. */
    class DatabaseSettingsPanel {
        constructor() {
            this.exportBtn = document.getElementById('database-export-btn');
            this.importBtn = document.getElementById('database-import-btn');
            this.fileInput = document.getElementById('database-import-file');
            this.statusEl = document.getElementById('database-status-message');
            this.section = document.getElementById('database-settings-section');
            this.copies = new window.DatabaseCopiesPanel((busyText, action) => this.run(busyText, action));
        }

        load(databaseConfig) {
            return this.copies.load(databaseConfig);
        }

        /** Runs an action with the buttons locked and a permanent status text; errors are shown as a toast. */
        async run(busyText, action) {
            const setLocked = (locked) => this.section.querySelectorAll('button').forEach((button) => { button.disabled = locked; });
            setLocked(true);
            window.showStatusMessage(this.statusEl, busyText, 'info', 0);
            try {
                window.showStatusMessage(this.statusEl, await action(), 'success', 0);
            } catch (err) {
                console.error('Database transfer failed:', err);
                window.showStatusMessage(this.statusEl, `Error: ${err.message}`, 'error');
            } finally {
                await this.copies.refresh();
                setLocked(false);
            }
        }

        exportDatabase() {
            return this.run(t('settings.database_exporting', 'Preparing the download…'), async () => {
                await window.apiClient.downloadFile('/api/database/export', 'toyota_dashboard.db');
                return t('settings.database_exported', 'Database downloaded.');
            });
        }

        async importDatabase(file) {
            const question = t(
                'settings.database_import_confirm',
                'Replace all trips and readings in this dashboard with those in {file}? The current database is saved as a copy first.',
                { file: file.name }
            );
            if (!window.confirm(question)) return;
            await this.run(t('settings.database_importing', 'Importing the database…'), async () => {
                const result = await window.apiClient.postFile('/api/database/import', file);
                window.dispatchEvent(new Event('databaseReplaced'));
                return t(
                    'settings.database_imported',
                    'Imported {trips} trips, {readings} readings and {service_records} service records.',
                    result
                );
            });
        }

        bind() {
            this.copies.bind();
            this.exportBtn?.addEventListener('click', () => this.exportDatabase());
            this.importBtn?.addEventListener('click', () => this.fileInput.click());
            this.fileInput?.addEventListener('change', async () => {
                const [file] = this.fileInput.files;
                if (file) await this.importDatabase(file);
                this.fileInput.value = ''; // Lets the same file be chosen again.
            });
        }
    }

    window.DatabaseSettingsPanel = DatabaseSettingsPanel;
})();
