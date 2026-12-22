/** Politicians ranked by the conflict scores of their trades. Every column sorts. */

export interface RankedPolitician {
    politician: string;
    party: string;
    state: string;
    chamber: string;
    rating: number;
    high_trades: number;
    high_pct: number;
    high_dollars: number;
    scored: number;
    trades: number;
    last_trade: string;
    top_tickers: string[];
}

export type SortKey = 'politician' | 'rating' | 'high_trades' | 'high_pct' | 'high_dollars' | 'scored' | 'last_trade';

const SHOWN_AT_FIRST = 15;

export function sortPoliticians(rows: RankedPolitician[], key: SortKey, descending: boolean): RankedPolitician[] {
    const direction = descending ? -1 : 1;
    return [...rows].sort((a, b) => {
        const x = a[key];
        const y = b[key];
        const order = typeof x === 'number' ? x - (y as number) : String(x).localeCompare(String(y));
        return order * direction || b.rating - a.rating;
    });
}

export function formatDollars(value: number): string {
    if (!value) return '-';
    if (value >= 999_500) return `$${(value / 1_000_000).toFixed(1)}M`;
    return `$${Math.round(value / 1_000)}K`;
}

function cell(text: string, classes = ''): HTMLTableCellElement {
    const td = document.createElement('td');
    td.className = `py-2 pr-4 ${classes}`;
    td.textContent = text;
    return td;
}

function ratingClass(rating: number): string {
    if (rating >= 50) return 'text-theme-error-text';
    return rating >= 35 ? 'text-theme-warning-text' : 'text-text-primary';
}

function buildRow(row: RankedPolitician, position: number): HTMLTableRowElement {
    const tr = document.createElement('tr');
    tr.className = 'border-b border-border hover:bg-dashboard-surface-alt';
    tr.append(cell(String(position), 'text-text-secondary'));

    const name = cell('');
    const link = document.createElement('a');
    link.href = `/congress_trades?${new URLSearchParams({ politician: row.politician, sort: 'Score' })}`;
    link.className = 'font-medium text-accent hover:underline';
    link.textContent = row.politician;
    const detail = document.createElement('div');
    detail.className = 'text-xs text-text-secondary';
    detail.textContent = [row.party, row.state, row.chamber].filter(Boolean).join(', ');
    name.append(link, detail);
    tr.append(name);

    const number = 'text-right tabular-nums';
    tr.append(
        cell(String(row.rating), `${number} font-semibold ${ratingClass(row.rating)}`),
        cell(row.high_trades.toLocaleString(), number),
        cell(`${row.high_pct}%`, number),
        cell(formatDollars(row.high_dollars), number),
        cell(`${row.scored.toLocaleString()} of ${row.trades.toLocaleString()}`, `${number} text-text-secondary`),
        cell(row.last_trade, 'whitespace-nowrap text-text-secondary')
    );

    const tickers = cell('', 'whitespace-nowrap');
    row.top_tickers.forEach((ticker, i) => {
        const a = document.createElement('a');
        a.href = `/ticker?ticker=${encodeURIComponent(ticker)}`;
        a.className = 'text-accent hover:underline';
        a.textContent = ticker;
        tickers.append(...(i ? [', ', a] : [a]));
    });
    tr.append(tickers);
    return tr;
}

export function setupRanking(root: HTMLElement): void {
    const body = root.querySelector('tbody') as HTMLElement;
    const status = root.querySelector('[data-status]') as HTMLElement;
    const table = root.querySelector('table') as HTMLElement;
    const more = root.querySelector('[data-more]') as HTMLButtonElement;
    const chamber = root.querySelector('[name=ranking-chamber]') as HTMLSelectElement;
    const period = root.querySelector('[name=ranking-period]') as HTMLSelectElement;
    const minimum = root.querySelector('[name=ranking-minimum]') as HTMLSelectElement;
    const headers = Array.from(root.querySelectorAll<HTMLElement>('th[data-sort]'));

    let rows: RankedPolitician[] = [];
    let key: SortKey = 'rating';
    let descending = true;
    let showAll = false;
    let request = 0;

    const render = (): void => {
        const matching = rows.filter(r => !chamber.value || r.chamber === chamber.value);
        const sorted = sortPoliticians(matching, key, descending);
        const shown = showAll ? sorted : sorted.slice(0, SHOWN_AT_FIRST);
        body.replaceChildren(...shown.map((row, i) => buildRow(row, i + 1)));
        table.hidden = !matching.length;
        status.hidden = matching.length > 0;
        status.textContent = 'No politicians match.';
        more.hidden = matching.length <= SHOWN_AT_FIRST;
        more.textContent = showAll ? 'Show fewer' : `Show all ${matching.length}`;
        headers.forEach(th => {
            const active = th.dataset.sort === key;
            th.setAttribute('aria-sort', active ? (descending ? 'descending' : 'ascending') : 'none');
            (th.querySelector('[data-arrow]') as HTMLElement).textContent = active ? (descending ? '▼' : '▲') : '';
        });
    };

    const load = async (): Promise<void> => {
        const mine = ++request;
        table.hidden = more.hidden = true;
        status.hidden = false;
        status.textContent = 'Loading the ranking. The first time in an hour takes about 15 seconds.';
        try {
            const query = new URLSearchParams({ period: period.value, min_scored: minimum.value });
            const response = await fetch(`/api/congress_trades/politicians?${query}`);
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
            if (mine !== request) return;
            rows = data.politicians;
            render();
        } catch (error) {
            if (mine === request) status.textContent = `Could not load the ranking: ${(error as Error).message}`;
        }
    };

    headers.forEach(th =>
        th.querySelector('button')?.addEventListener('click', () => {
            const next = th.dataset.sort as SortKey;
            descending = next === key ? !descending : next !== 'politician';
            key = next;
            render();
        })
    );
    chamber.addEventListener('change', render);
    period.addEventListener('change', () => void load());
    minimum.addEventListener('change', () => void load());
    more.addEventListener('click', () => {
        showAll = !showAll;
        render();
    });
    void load();
}

const root = document.getElementById('politician-ranking');
if (root) setupRanking(root);
