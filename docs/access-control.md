[← Back to the README](../README.md)

# Login Wall & User Accounts

The login wall is controlled by the `ALLOW_UNSECURE` environment variable (`ALLOW_INSECURE` works too):

*   `ALLOW_UNSECURE=true` (the default in `compose.yaml` / `docker-compose.yml`): no login prompt, so only use it on a trusted network. **Remote vehicle control (write-back) is refused** in this mode: the Settings page explains why, the API answers `403`, and MQTT vehicle commands are ignored.
*   `ALLOW_UNSECURE=false` (also the default when the variable is unset): the login wall is active. There is **no hardcoded default username or password**—on your first visit, `/login` opens a one-time **Create Admin Account** screen where you choose your initial **Full Access** (`admin`) username and password (at least 8 characters). Once that account exists, the setup screen closes permanently.

In the [Home Assistant app](installation.md#home-assistant-app) (add-on), **Open Web UI** and the sidebar entry use Home Assistant Ingress: Home Assistant handles the login itself and no separate dashboard account or open host port is needed. If you assign a host port under **Network** on the app's **Configuration** tab to open the dashboard directly outside Home Assistant, the dashboard's login wall protects that port. Keep the **Require login** switch on (the default); turning it off works like `ALLOW_UNSECURE=true` and disables remote vehicle control.

## Account Roles

Roles are managed under **Settings → Dashboard Access & Security**:

*   **Full Access (`admin`)**: Full access to all pages, polling/backfills, system settings, logs, user account management, and (when enabled in Settings) remote vehicle control. The last remaining `admin` account cannot be deleted or demoted.
*   **View Only (`viewer`)**: Can view the Dashboard, Trip History (including CSV export), Driving Statistics, and Notifications, and can change the display language, theme, and their own password—but cannot change system settings, view logs/raw responses, trigger Toyota API fetches, or send remote vehicle commands.

## Optional Environment Variables

*   `DASHBOARD_ADMIN_USER` + `DASHBOARD_ADMIN_PASSWORD` (at least 8 characters): automatically bootstrap the first `admin` account on startup when no accounts exist yet in `data/dashboard_users.json`.
*   `SESSION_TTL_HOURS`: how long a sign-in session lasts in hours (default `168` / 7 days, clamped `1`–`8760`).

Accounts are stored in `data/dashboard_users.json` with salted PBKDF2-HMAC-SHA256 password hashes (`0600` permissions on Linux/macOS). Behind an HTTPS reverse proxy, forward `X-Forwarded-Proto` so the session cookie is marked `Secure`, and preserve the original `Host` (or send `X-Forwarded-Host`).

## Changing or Resetting a Password

1.  **While signed in (any user):** Go to **Settings → Dashboard Access & Security → Change My Password** (also signs out any other open sessions for your account).
2.  **Reset by another admin:** A Full Access user can go to **Settings → Dashboard Access & Security → User Accounts**, click **Reset Password** next to the account, enter a new password, and click **Save**.
3.  **Locked out of the only admin account (host recovery):** Delete `./data/dashboard_users.json` from the mounted `data` folder on the host and reload `/login` (no container restart required). `/login` will re-open the **Create Admin Account** setup screen while keeping your trip database, `user_config.yaml`, and encrypted Toyota `credentials.json` untouched.
4.  **Locked out in the Home Assistant app:** Turn on **Reset accounts** on the app's **Configuration** tab and restart the app. This deletes all dashboard accounts but keeps your trips and settings. Open the dashboard and create a new admin account right away, then turn the switch off again. It only acts once each time you turn it on.
