class LogStreamController {
    constructor(logContainerId = 'log-content', maxLogLines = 1000) {
        this.logContent = document.getElementById(logContainerId);
        this.maxLogLines = maxLogLines;
        this.eventSource = null;
        this.isConnectingPlaceholder = true;
        this.pendingLogs = [];
        this.rafScheduled = false;
    }

    createLogLineElement(logData) {
        const logLine = document.createElement('div');
        logLine.className = `log-line ${logData.level || 'INFO'}`;
        logLine.textContent = logData.message;
        return logLine;
    }

    isNearBottom() {
        if (!this.logContent) return true;
        const threshold = 40;
        return (
            this.logContent.scrollHeight -
            this.logContent.scrollTop -
            this.logContent.clientHeight
        ) <= threshold;
    }

    flushPendingLogs() {
        this.rafScheduled = false;
        if (!this.logContent || this.pendingLogs.length === 0) return;

        const shouldAutoScroll = this.isConnectingPlaceholder || this.isNearBottom();

        if (this.isConnectingPlaceholder) {
            this.logContent.innerHTML = '';
            this.isConnectingPlaceholder = false;
        }

        const batch = this.pendingLogs;
        this.pendingLogs = [];

        const startIdx = Math.max(0, batch.length - this.maxLogLines);
        const fragment = document.createDocumentFragment();
        for (let i = startIdx; i < batch.length; i++) {
            fragment.appendChild(this.createLogLineElement(batch[i]));
        }
        this.logContent.appendChild(fragment);

        while (this.logContent.childElementCount > this.maxLogLines) {
            this.logContent.removeChild(this.logContent.firstElementChild);
        }

        if (shouldAutoScroll) {
            this.logContent.scrollTop = this.logContent.scrollHeight;
        }
    }

    scheduleFlush() {
        if (!this.rafScheduled) {
            this.rafScheduled = true;
            requestAnimationFrame(() => this.flushPendingLogs());
        }
    }

    connect() {
        if (!this.logContent) {
            console.error('Log container element not found.');
            return;
        }

        this.logContent.textContent = 'Connecting to log stream...';
        this.isConnectingPlaceholder = true;
        this.pendingLogs = [];

        this.eventSource = new EventSource('/api/logs');

        this.eventSource.addEventListener('history', (event) => {
            try {
                const history = JSON.parse(event.data);
                this.logContent.innerHTML = '';
                this.isConnectingPlaceholder = false;
                this.pendingLogs = [];

                const startIdx = Math.max(0, history.length - this.maxLogLines);
                const fragment = document.createDocumentFragment();
                for (let i = startIdx; i < history.length; i++) {
                    fragment.appendChild(this.createLogLineElement(history[i]));
                }

                this.logContent.appendChild(fragment);
                this.logContent.scrollTop = this.logContent.scrollHeight;
            } catch (err) {
                console.error('Failed to parse log history:', event.data, err);
                this.logContent.textContent = 'Error loading log history.';
            }
        });

        this.eventSource.addEventListener('message', (event) => {
            try {
                const logData = JSON.parse(event.data);
                this.pendingLogs.push(logData);
                this.scheduleFlush();
            } catch (err) {
                console.error('Failed to parse log message:', event.data, err);
            }
        });

        this.eventSource.onerror = (err) => {
            console.warn('Log stream connection error, reconnecting:', err);
            this.pendingLogs.push({
                level: 'WARNING',
                message: '--- Connection to log stream lost. Reconnecting... ---',
            });
            this.scheduleFlush();
        };

        const closeHandler = () => this.disconnect();
        window.addEventListener('pagehide', closeHandler);
        window.addEventListener('beforeunload', closeHandler);
    }

    disconnect() {
        if (this.eventSource) {
            this.eventSource.close();
            this.eventSource = null;
        }
    }
}

window.LogStreamController = LogStreamController;
