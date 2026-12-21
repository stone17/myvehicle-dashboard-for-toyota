class NotificationsPage {
    constructor() {
        this.notificationsContainer = document.getElementById('notifications-container');
        this.serviceHistoryTbody = document.getElementById('service-history-tbody');
        this.serviceHistoryPlaceholder = document.getElementById('service-history-placeholder');
        this.vinSelect = document.getElementById('global-vehicle-select');
    }

    async init() {
        await window.apiClient.loadAppConfig();
        await this.loadPageData();
    }

    renderServiceHistory(history, unit = 'km') {
        if (!this.serviceHistoryTbody || !this.serviceHistoryPlaceholder) return;

        this.serviceHistoryTbody.innerHTML = '';
        this.serviceHistoryPlaceholder.classList.remove('error-text');

        if (history && history.length > 0) {
            this.serviceHistoryPlaceholder.classList.add('hidden');
            history.forEach((item) => {
                const row = this.serviceHistoryTbody.insertRow();
                const dateTd = row.insertCell();
                dateTd.textContent = item.service_date || 'N/A';

                const mileageTd = row.insertCell();
                mileageTd.textContent = `${item.mileage || 'N/A'} ${item.unit || unit}`;

                const categoryTd = row.insertCell();
                categoryTd.textContent = item.service_category || 'N/A';
            });
        } else {
            this.serviceHistoryPlaceholder.classList.remove('hidden');
            this.serviceHistoryPlaceholder.textContent = 'No service history found for this vehicle.';
        }
    }

    renderVehicleData(vehicle) {
        if (!vehicle || !this.notificationsContainer) return;

        const vin = vehicle.vin;
        this.notificationsContainer.innerHTML = '';

        if (vehicle.notifications && vehicle.notifications.length > 0) {
            const notificationsList = document.createElement('ul');
            notificationsList.className = 'notifications-list';

            vehicle.notifications.forEach((notification) => {
                const listItem = document.createElement('li');
                const contentDiv = document.createElement('div');

                const messageDiv = document.createElement('div');
                messageDiv.className = 'notification-message';
                messageDiv.textContent = notification.message;
                contentDiv.appendChild(messageDiv);

                if (notification.date) {
                    const timeDiv = document.createElement('div');
                    timeDiv.className = 'notification-time';
                    timeDiv.textContent = window.safeLocaleString(
                        notification.date,
                        undefined,
                        { timeZone: window.appConfig?.timezone || 'UTC' }
                    );
                    contentDiv.appendChild(timeDiv);
                }

                listItem.appendChild(contentDiv);

                if (notification.read === null) {
                    const badge = document.createElement('span');
                    badge.className = 'notification-badge';
                    badge.textContent = 'New';
                    listItem.appendChild(badge);
                }

                notificationsList.appendChild(listItem);
            });

            this.notificationsContainer.appendChild(notificationsList);
        } else {
            const emptyMsg = window.i18n ? window.i18n.t('notifications.no_notifications') : 'No notifications found.';
            this.notificationsContainer.innerHTML = `<p class="message-box info">${emptyMsg}</p>`;
        }

        if (vehicle.service_history) {
            this.renderServiceHistory(vehicle.service_history);
        } else {
            this.renderServiceHistory([]);
        }

        const fetchBtn = document.getElementById('fetch-service-history-btn');
        if (fetchBtn && !window.isViewOnly()) {
            fetchBtn.onclick = async () => {
                if (vin === 'all') {
                    window.showErrorToast('Please select a specific vehicle to fetch service history.');
                    return;
                }
                fetchBtn.disabled = true;
                fetchBtn.textContent = 'Fetching...';

                try {
                    const historyData = await window.apiClient.postJson(`/api/vehicles/${encodeURIComponent(vin)}/service_history`);
                    this.renderServiceHistory(historyData.service_histories);
                } catch (err) {
                    console.error('Service history fetch failed:', err);
                    if (this.serviceHistoryPlaceholder) {
                        this.serviceHistoryPlaceholder.textContent = `Error: ${err.message}`;
                        this.serviceHistoryPlaceholder.classList.remove('hidden');
                        this.serviceHistoryPlaceholder.classList.add('error-text');
                    }
                    if (this.serviceHistoryTbody) {
                        this.serviceHistoryTbody.innerHTML = '';
                    }
                    window.showErrorToast(`Service history fetch failed: ${err.message}`);
                } finally {
                    fetchBtn.disabled = false;
                    fetchBtn.textContent = 'Fetch History';
                }
            };
        }
    }

    async loadPageData() {
        if (!this.notificationsContainer) return;

        try {
            const vehicles = await window.apiClient.getJson('/api/vehicles');
            this.notificationsContainer.innerHTML = '';

            if (!vehicles || vehicles.length === 0) {
                const warnMsg = window.i18n ? window.i18n.t('notifications.no_vehicles') : 'No vehicle data found.';
                this.notificationsContainer.innerHTML = `<p class="message-box warning">${warnMsg}</p>`;
                return;
            }

            if (this.vinSelect) {
                window.vehicleSelector.populateSelect(this.vinSelect, vehicles, {
                    allCarsFirst: true,
                    onChange: (_chosenVin, selectedVehicle) => {
                        this.renderVehicleData(selectedVehicle);
                    },
                });
            }

            const vehicleToRender = window.vehicleSelector.resolveSelectedVehicle(vehicles);
            this.renderVehicleData(vehicleToRender);
        } catch (err) {
            console.error('Error loading notifications page data:', err);
            window.showErrorToast(`Failed to load notifications data: ${err.message}`);
            const errMsg = window.i18n ? window.i18n.t('notifications.error_loading') : 'Failed to load page data.';
            this.notificationsContainer.innerHTML = `<p class="message-box error">${errMsg}</p>`;
        }
    }
}

document.addEventListener('DOMContentLoaded', () => {
    const page = new NotificationsPage();
    page.init();
});
