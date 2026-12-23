(function () {
    /**
     * Table sorted by clicking its headers; missing values always sort last. Column spec:
     * { key, label, value(row) -> sort value, text(row) -> shown text, title(row)?, numeric? }
     */
    class SortableTable {
        constructor(container, { sortKey, sortDir = 'desc', onRowClick = null, isSelected = null }) {
            this.container = container;
            this.sort = { key: sortKey, dir: sortDir };
            this.onRowClick = onRowClick;
            this.isSelected = isSelected;
            this.columns = [];
            this.rows = [];
        }

        static sortRows(rows, column, dir) {
            const factor = dir === 'asc' ? 1 : -1;
            const isMissing = (v) => v === null || v === undefined;
            return [...rows].sort((a, b) => {
                const [va, vb] = [column.value(a), column.value(b)];
                if (isMissing(va) || isMissing(vb)) return Number(isMissing(va)) - Number(isMissing(vb));
                return (typeof va === 'string' ? va.localeCompare(vb) : va - vb) * factor;
            });
        }

        onHeaderClick(column) {
            const flipped = this.sort.dir === 'asc' ? 'desc' : 'asc';
            this.sort = { key: column.key, dir: this.sort.key === column.key ? flipped : (column.numeric ? 'desc' : 'asc') };
            this.render(this.columns, this.rows);
        }

        buildHeader() {
            const row = document.createElement('tr');
            this.columns.forEach((column) => {
                const th = document.createElement('th');
                th.scope = 'col';
                th.textContent = column.label;
                if (this.sort.key === column.key) th.classList.add(`sorted-${this.sort.dir}`);
                th.addEventListener('click', () => this.onHeaderClick(column));
                row.appendChild(th);
            });
            const thead = document.createElement('thead');
            thead.appendChild(row);
            return thead;
        }

        buildRow(row) {
            const tr = document.createElement('tr');
            this.columns.forEach((column) => {
                const td = document.createElement('td');
                td.textContent = column.text(row);
                if (column.numeric) td.classList.add('num');
                if (column.className) td.classList.add(column.className);
                if (column.title) td.title = column.title(row);
                tr.appendChild(td);
            });
            if (this.onRowClick) {
                tr.classList.add('clickable');
                tr.classList.toggle('selected', Boolean(this.isSelected?.(row)));
                tr.tabIndex = 0;
                tr.addEventListener('click', () => this.onRowClick(row));
                tr.addEventListener('keydown', (event) => {
                    if (event.key === 'Enter') this.onRowClick(row);
                });
            }
            return tr;
        }

        render(columns, rows) {
            this.columns = columns;
            this.rows = rows;
            const sortColumn = columns.find((c) => c.key === this.sort.key);
            const sorted = sortColumn ? SortableTable.sortRows(rows, sortColumn, this.sort.dir) : rows;
            const body = document.createElement('tbody');
            sorted.forEach((row) => body.appendChild(this.buildRow(row)));
            const table = document.createElement('table');
            table.className = 'correlations-table';
            table.append(this.buildHeader(), body);
            const { scrollTop } = this.container;
            this.container.replaceChildren(table);
            this.container.scrollTop = scrollTop;
        }
    }

    window.SortableTable = SortableTable;
})();
