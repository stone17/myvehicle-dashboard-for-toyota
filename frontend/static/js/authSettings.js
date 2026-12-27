(function () {
    const MIN_PASSWORD_LENGTH = 8;

    // C-struct-like role specification: role -> badge/select label i18n key, fallback and CSS modifier.
    const ROLES = {
        admin: { key: 'settings.security_role_admin', fallback: 'Full Access', css: 'role-admin' },
        viewer: { key: 'settings.security_role_viewer', fallback: 'View Only', css: 'role-viewer' },
    };

    const t = (key, fallback, placeholders) => window.translateText(key, fallback, placeholders);

    const setText = (el, key, fallback) => {
        el.dataset.i18n = key;
        el.textContent = t(key, fallback);
    };

    const usersUrl = (username) => `api/auth/users/${encodeURIComponent(username)}`;

    /** Settings section "Dashboard Access & Security": login wall state, own password and (admins) accounts. */
    class AuthSettingsPanel {
        constructor() {
            this.section = document.getElementById('auth-settings-section');
            this.unsecureCallout = document.getElementById('auth-unsecure-callout');
            this.accountPanel = document.getElementById('auth-account-panel');
            this.usernameEl = document.getElementById('auth-current-username');
            this.roleEl = document.getElementById('auth-current-role');
            this.viewerNote = document.getElementById('auth-viewer-note');
            this.passwordPanel = document.getElementById('auth-password-panel');
            this.passwordForm = document.getElementById('auth-password-form');
            this.passwordStatus = document.getElementById('auth-password-status');
            this.usersPanel = document.getElementById('auth-users-panel');
            this.usersBody = document.getElementById('auth-users-body');
            this.addUserForm = document.getElementById('auth-add-user-form');
            this.usersStatus = document.getElementById('auth-users-status');
            this.currentUser = null;
            this.isIngress = false;
        }

        load(security = {}) {
            if (!this.section) return;
            const unsecure = security.allow_unsecure === true;
            this.isIngress = security.ingress === true;
            this.unsecureCallout.classList.toggle('hidden', !unsecure);
            this.accountPanel.classList.toggle('hidden', unsecure || !security.username);
            if (unsecure || !security.username) return;

            this.currentUser = { username: security.username, role: security.role };
            const role = ROLES[security.role] || ROLES.viewer;
            this.usernameEl.textContent = security.username;
            setText(this.roleEl, role.key, role.fallback);
            this.roleEl.className = `access-badge ${role.css}`;
            const isAdmin = security.role === 'admin';
            this.viewerNote.classList.toggle('hidden', isAdmin);
            this.passwordPanel?.classList.toggle('hidden', this.isIngress);
            this.usersPanel.classList.toggle('hidden', !isAdmin);
            if (isAdmin) this.loadUsers();
        }

        isSelf(username) {
            return !this.isIngress && Boolean(this.currentUser) && username.toLowerCase() === this.currentUser.username.toLowerCase();
        }

        /** Runs an account API call, reporting errors as toasts; returns the result or null on failure. */
        async run(action, failureLabel) {
            try {
                return await action();
            } catch (err) {
                console.error(`${failureLabel}:`, err);
                window.showErrorToast(`${failureLabel}: ${err.message}`);
                return null;
            }
        }

        // --- Own password ----------------------------------------------------------------------

        async changePassword() {
            const current = document.getElementById('auth-current-password').value;
            const next = document.getElementById('auth-new-password').value;
            const confirmValue = document.getElementById('auth-confirm-password').value;
            if (next.length < MIN_PASSWORD_LENGTH) {
                window.showErrorToast(t('login.error_password_short', 'The password must be at least 8 characters long.'));
                return;
            }
            if (next !== confirmValue) {
                window.showErrorToast(t('login.error_password_mismatch', 'The passwords do not match.'));
                return;
            }
            const failure = t('settings.security_password_failed', 'Password change failed');
            const result = await this.run(
                () => window.apiClient.postJson('api/auth/password', { current_password: current, new_password: next }),
                failure
            );
            if (!result) return;
            this.passwordForm.reset();
            window.showStatusMessage(this.passwordStatus, t('settings.security_password_changed', 'Password changed.'), 'success');
        }

        // --- Account management (admin) --------------------------------------------------------

        async loadUsers() {
            const users = await this.run(
                () => window.apiClient.getJson('api/auth/users'),
                t('settings.security_users_failed', 'Failed to load accounts')
            );
            if (users) this.renderUsers(users);
        }

        renderUsers(users) {
            const adminCount = users.filter((user) => user.role === 'admin').length;
            this.usersBody.replaceChildren(...users.map((user) => this.buildUserRow(user, adminCount)));
        }

        buildUserRow(user, adminCount) {
            const soleAdmin = user.role === 'admin' && adminCount <= 1;
            const row = document.createElement('tr');

            const nameCell = document.createElement('td');
            nameCell.textContent = user.username;
            if (this.isSelf(user.username)) {
                const marker = document.createElement('span');
                marker.className = 'auth-you-marker';
                setText(marker, 'settings.security_you', '(you)');
                nameCell.appendChild(marker);
            }

            const roleCell = document.createElement('td');
            const select = document.createElement('select');
            select.setAttribute('aria-label', t('settings.security_col_role', 'Role'));
            Object.entries(ROLES).forEach(([value, spec]) => {
                const option = document.createElement('option');
                option.value = value;
                setText(option, spec.key, spec.fallback);
                select.appendChild(option);
            });
            select.value = user.role;
            select.disabled = soleAdmin;
            select.addEventListener('change', () => this.changeRole(user, select));
            roleCell.appendChild(select);

            const actionsCell = document.createElement('td');
            const actions = document.createElement('div');
            actions.className = 'settings-row-actions';
            const resetForm = this.buildInlineResetForm(user, actions);
            actions.append(
                this.buildActionButton('settings.security_reset_password', 'Reset Password', 'small-btn', () => {
                    actions.classList.add('hidden');
                    resetForm.classList.remove('hidden');
                    resetForm.querySelector('input')?.focus();
                }),
                this.buildActionButton('settings.security_delete', 'Delete', 'small-btn btn-danger', () => this.deleteUser(user), soleAdmin)
            );
            actionsCell.append(actions, resetForm);

            row.append(nameCell, roleCell, actionsCell);
            return row;
        }

        buildInlineResetForm(user, actionsContainer) {
            const form = document.createElement('form');
            form.className = 'auth-inline-reset hidden';
            const input = document.createElement('input');
            input.type = 'password';
            input.minLength = MIN_PASSWORD_LENGTH;
            input.autocomplete = 'new-password';
            input.required = true;
            input.dataset.i18nPlaceholder = 'settings.security_new_password';
            input.placeholder = t('settings.security_new_password', 'New Password');
            input.setAttribute('aria-label', input.placeholder);

            const saveBtn = document.createElement('button');
            saveBtn.type = 'submit';
            saveBtn.className = 'small-btn btn-success';
            setText(saveBtn, 'analytics.service_save', 'Save');

            const closeForm = () => {
                form.reset();
                form.classList.add('hidden');
                actionsContainer.classList.remove('hidden');
            };
            const cancelBtn = this.buildActionButton('analytics.service_cancel', 'Cancel', 'small-btn secondary-btn', closeForm);

            form.addEventListener('submit', async (event) => {
                event.preventDefault();
                if (await this.resetPassword(user, input.value)) {
                    closeForm();
                }
            });
            form.append(input, saveBtn, cancelBtn);
            return form;
        }

        buildActionButton(key, fallback, className, onClick, disabled = false) {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = className;
            button.disabled = disabled;
            setText(button, key, fallback);
            button.addEventListener('click', onClick);
            return button;
        }

        async changeRole(user, select) {
            const result = await this.run(
                () => window.apiClient.sendJson('PATCH', usersUrl(user.username), { role: select.value }),
                t('settings.security_update_failed', 'Account update failed')
            );
            if (!result) {
                select.value = user.role;
                return;
            }
            if (this.isSelf(user.username)) {
                window.location.reload();
                return;
            }
            window.showStatusMessage(this.usersStatus, t('settings.security_user_updated', 'Account updated.'), 'success');
            this.loadUsers();
        }

        async resetPassword(user, password) {
            if (password.length < MIN_PASSWORD_LENGTH) {
                window.showErrorToast(t('login.error_password_short', 'The password must be at least 8 characters long.'));
                return false;
            }
            const result = await this.run(
                () => window.apiClient.sendJson('PATCH', usersUrl(user.username), { password }),
                t('settings.security_update_failed', 'Account update failed')
            );
            if (result) {
                window.showStatusMessage(this.usersStatus, t('settings.security_user_updated', 'Account updated.'), 'success');
                return true;
            }
            return false;
        }

        async deleteUser(user) {
            if (!window.confirm(t('settings.security_delete_confirm', 'Delete the account {username}?', { username: user.username }))) return;
            const result = await this.run(
                () => window.apiClient.sendJson('DELETE', usersUrl(user.username)),
                t('settings.security_delete_failed', 'Account deletion failed')
            );
            if (!result) return;
            if (this.isSelf(user.username)) {
                window.location.href = 'login';
                return;
            }
            window.showStatusMessage(this.usersStatus, t('settings.security_user_deleted', 'Account deleted.'), 'success');
            this.loadUsers();
        }

        async addUser() {
            const usernameInput = document.getElementById('auth-add-username');
            const passwordInput = document.getElementById('auth-add-password');
            const password = passwordInput.value;
            if (password.length < MIN_PASSWORD_LENGTH) {
                window.showErrorToast(t('login.error_password_short', 'The password must be at least 8 characters long.'));
                return;
            }
            const payload = {
                username: usernameInput.value.trim(),
                password,
                role: document.getElementById('auth-add-role').value,
            };
            const result = await this.run(
                () => window.apiClient.postJson('api/auth/users', payload),
                t('settings.security_add_failed', 'Adding the account failed')
            );
            if (!result) return;
            this.addUserForm.reset();
            window.showStatusMessage(this.usersStatus, t('settings.security_user_added', 'Account added.'), 'success');
            this.loadUsers();
        }

        bind() {
            if (!this.section) return;
            const onSubmit = (form, handler) => form?.addEventListener('submit', (event) => {
                event.preventDefault();
                handler();
            });
            onSubmit(this.passwordForm, () => this.changePassword());
            onSubmit(this.addUserForm, () => this.addUser());
        }
    }

    window.AuthSettingsPanel = AuthSettingsPanel;
})();
