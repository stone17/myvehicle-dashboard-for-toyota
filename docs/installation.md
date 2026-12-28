[← Back to the README](../README.md)

# Installation

## Home Assistant App

The easiest way if you use Home Assistant OS. The app (formerly called add-on) runs the same Docker image as described below, and Home Assistant starts it, offers updates and can include it in backups. If you run Home Assistant itself as a plain Docker container, it has no app store; use the [Docker image](#docker-image) instead.

1.  **Add the app repository** to Home Assistant:

    [![Add this repository to your Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fstone17%2Fmyvehicle-dashboard-ha-app)

    Or open the app store, choose **Repositories** in the menu at the top right and enter `https://github.com/stone17/myvehicle-dashboard-ha-app`.

2.  **Install** *Dashboard for Toyota Vehicles* and start it.

3.  **Click** **Open Web UI** (or turn on **Show in sidebar**) and follow the [First-Time Setup](#first-time-setup).

Home Assistant opens the dashboard through Ingress and handles the login automatically, without opening an extra port on the host. If you also want to reach the dashboard directly on its own port, assign one under **Network** on the app's **Configuration** tab; the switches there let you turn the direct-port login off or [reset the dashboard accounts](access-control.md#changing-or-resetting-a-password). Everything is explained on its **Documentation** tab. To see the car in Home Assistant itself, [connect the dashboard to your MQTT broker](home-assistant.md#requirements).

**Switching from Docker:** the app starts with an empty database. To keep your trips and readings, [export the database](#backup--moving-to-another-installation) in the old dashboard and import it in the app (both need version 0.8.0 or later). Settings, passwords and accounts are not included, so set them up again. Then stop the old container, because two dashboards would overwrite each other's MQTT messages.

## Docker Image

The ready-made image is the easiest way to run the application without Home Assistant OS. It is available for `amd64` and `arm64` (e.g. a Raspberry Pi 4 or 5 with a 64-bit system). You only need Docker with Docker Compose.

1.  **Create a folder** for the dashboard with this `compose.yaml` in it:
    ```yaml
    services:
      mytoyota_dashboard:
        image: ghcr.io/stone17/myvehicle-dashboard-for-toyota:latest
        container_name: mytoyota_dashboard
        ports:
          - "8000:8000"
        volumes:
          - ./data:/app/data
        environment:
          # Set to false to enable the login wall & user accounts (required for remote vehicle control)
          - ALLOW_UNSECURE=true
        restart: unless-stopped
    ```

2.  **Start it:**
    ```bash
    docker compose up -d
    ```

3.  **Open** `http://localhost:8000` and follow the [First-Time Setup](#first-time-setup).

**Updating the image:**
```bash
docker compose pull
docker compose up -d
```

The image is published with every release. It is also rebuilt, usually within a day, when a new [pytoyoda](https://pypi.org/project/pytoyoda/) comes out, because Toyota changes its API often and pytoyoda follows quickly. The tag of the latest version (e.g. `:0.7.1`) gets the new pytoyoda as well. Each of these rebuilds also has its own tag with a fourth number (e.g. `:0.7.1.1`), in case you need to return to a specific one.

**Switching from a self-built container:** replace `build: .` in your compose file with the `image:` line above and run the two update commands. Your `data` folder stays as it is.

## Build the Docker Image Yourself

Use this to run the newest commit instead of the latest release, or to change the code.

**Prerequisites:**
*   Docker
*   Docker Compose
*   Git

**Steps:**

1.  **Clone the repository:** 
    ```bash
    git clone https://github.com/stone17/myvehicle-dashboard-for-toyota.git
    cd myvehicle-dashboard-for-toyota
    ```

2.  **Build and run the container:** 
    ```bash
    docker-compose up -d --build
    ```
    or with docker version >2
    ```bash
    docker compose up -d --build
    ```

3.  **Open** `http://localhost:8000` and follow the [First-Time Setup](#first-time-setup).

**Updating the Application:**

To update to the latest version, simply run: 
```bash
git pull
docker-compose up -d --build
```
or with docker version >2
```bash
git pull
docker compose up -d --build
```

Every rebuild that includes new code also installs the newest [pytoyoda](https://pypi.org/project/pytoyoda/). pytoyoda is intentionally not pinned, because Toyota changes its API often and pytoyoda follows quickly. When only a new pytoyoda is out (the dashboard tells you, see [Update Check](configuration.md#update-check)), rebuild without the build cache:
```bash
docker compose build --pull --no-cache
docker compose up -d
```
For a manual installation, run `pip install --upgrade pytoyoda` and restart the app.

## Without Docker (Manual/Development)

**Prerequisites:**
*   Python 3.11+
*   Git

**Steps:**

1.  **Clone the repository** and navigate into the project directory.

2.  **Create and activate a virtual environment:**
    ```bash
    python -m venv venv
    # On Windows
    .\venv\Scripts\activate
    # On macOS/Linux
    source venv/bin/activate
    ```

3.  **Install dependencies:**
    ```bash
    pip install -r requirements.txt
    ```

4.  **Run the application:**
    ```bash
    uvicorn backend.main:app --reload
    ```

5.  **Open** `http://localhost:8000` and follow the [First-Time Setup](#first-time-setup).

## First-Time Setup

1.  Go to the **Settings** page.
2.  Enter your connected services credentials in the "Credentials Management" section and click "Save Credentials". The application can now fetch your vehicle data.
3.  Configure the polling interval.
4.  Optionally, configure the MQTT integration on the Settings page to connect to [Home Assistant](home-assistant.md) or [Domoticz](domoticz.md).
5.  Optionally, set your timezone, unit system and language, and review the **Location & GPS Settings** and **Weather & Outdoor Temperature** sections.
6.  Go to the **Trip History** page and click *Fetch All* under *Backfill Trip History* to retrieve your full trip history.
7.  Once the trips are imported, click *Fetch Missing Temperatures* in the **Weather & Outdoor Temperature** settings to add outdoor temperatures to existing trips. New trips get them automatically.

## Backup & Moving to Another Installation

Trips can only be fetched again as long as Toyota still has them, and the readings (odometer, fuel level, range, battery level) exist only in the dashboard's database. So keep a copy of it.

**Export and import the database:** Go to **Settings → Database**. *Export Database* downloads all trips, readings and service records as one SQLite file, also while the dashboard is in use. *Import Database* replaces the stored data with such a file. This is also the way to move between Docker and the Home Assistant app. Files from older versions work too.

*   The file contains no settings, passwords or accounts, so set these up again in a new installation.
*   It shows where and when you drove. Keep it in a safe place.
*   Before every import, the dashboard saves a copy of the current database. *Saved Copies* lists them with their size: *Restore* goes back to one, and *Delete* frees the space. The newest 3 are kept, which you can change to 1 to 10. They are stored in `data/database_copies`.
*   A copy needs about as much space as the database itself. If you download backups regularly, you can keep fewer.
*   With the login wall active, only Full Access accounts can export and import.

**Back up everything:** Stop the container and copy the whole `data` folder. It includes your settings and your Toyota login together with the key to decrypt it. Don't copy the folder while the dashboard is running, because the copy of the database can be damaged. In Home Assistant, include the app in your Home Assistant backups instead. They contain everything except the *Saved Copies*, which would only make them larger.
