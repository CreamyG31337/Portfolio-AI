/**
 * Formatting for the AI Assistant chat: safe Markdown, labels for tool steps, date groups.
 */

export interface ChatStep {
    name: string;
    detail: string;
    url?: string;
}

export interface Conversation {
    id: string;
    fund: string;
    title: string;
    pinned: boolean;
    model: string | null;
    updated_at: string;
    running?: boolean;
}

export function escapeHtml(text: unknown): string {
    return String(text ?? '').replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
}

export function safeHttpUrl(raw: unknown): string {
    try {
        const url = new URL(String(raw ?? ''));
        return url.protocol === 'https:' || url.protocol === 'http:' ? url.href : '';
    } catch {
        return '';
    }
}

const ALLOWED_TAGS = [
    'p', 'br', 'strong', 'em', 'u', 'del', 'hr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'ul', 'ol', 'li',
    'blockquote', 'code', 'pre', 'a', 'table', 'thead', 'tbody', 'tr', 'th', 'td',
];

/** Markdown to sanitized HTML. Model output is untrusted: it quotes scraped pages. */
export function renderMarkdown(text: string): string {
    const { marked, DOMPurify } = window as any;
    if (!marked || !DOMPurify) return escapeHtml(text).replace(/\n/g, '<br>');

    const root = document.createElement('div');
    root.innerHTML = DOMPurify.sanitize(marked.parse(text), {
        ALLOWED_TAGS,
        ALLOWED_ATTR: ['href', 'title', 'align', 'start'],
    });
    root.querySelectorAll('a').forEach((link) => {
        // In place, a link would replace the chat.
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
    });
    root.querySelectorAll('table').forEach((table) => {
        const scroller = document.createElement('div');
        scroller.className = 'overflow-x-auto';
        table.replaceWith(scroller);
        scroller.appendChild(table);
    });
    return root.innerHTML;
}

const TOOL_NAMES: Record<string, string> = {
    get_holdings_snapshot: 'your holdings',
    get_trade_history: 'trade history',
    get_track_record: 'track record',
    get_theses_attention: 'theses needing attention',
    get_confluence: 'confluence signals',
    get_ideas_triage: 'the ideas queue',
    get_earnings_calendar: 'the earnings calendar',
    get_market_snapshot: 'the market snapshot',
    get_market_brief: 'the market brief',
    get_market_movers: 'market movers',
    get_ticker_snapshot: 'the ticker snapshot',
    get_ticker_setup: 'the stored setup',
    get_price_history: 'price history',
    get_portfolio_performance: 'portfolio performance',
    list_entry_candidates: 'entry candidates',
    search_research: 'the research library',
};

/** What the assistant is doing, e.g. "Searching the web: AMD earnings". */
export function describeStep(step: ChatStep): string {
    const detail = step.detail.trim();
    if (step.name === 'source') return detail;
    if (step.name === 'search_web') return detail ? `Searching the web: ${detail}` : 'Searching the web';
    if (step.name === 'read_page') return `Reading ${detail || 'an article'}`;
    const what = TOOL_NAMES[step.name] ?? step.name.replace(/^get_/, '').replace(/_/g, ' ');
    return `Checking ${what}${detail ? ` (${detail})` : ''}`;
}

export function formatElapsed(ms: number): string {
    const seconds = Math.floor(ms / 1000);
    return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

/** Split conversations into dated groups, keeping their order. Empty groups are left out. */
export function groupByDate(
    conversations: Conversation[],
    now: Date = new Date(),
): Array<{ name: string; items: Conversation[] }> {
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    const day = 24 * 60 * 60 * 1000;
    const groups = ['Pinned', 'Today', 'Yesterday', 'Last 7 days', 'Older'].map((name) => ({
        name,
        items: [] as Conversation[],
    }));
    for (const c of conversations) {
        const updated = new Date(c.updated_at).getTime();
        const index = c.pinned
            ? 0
            : updated >= today
              ? 1
              : updated >= today - day
                ? 2
                : updated >= today - 6 * day
                  ? 3
                  : 4;
        groups[index].items.push(c);
    }
    return groups.filter((g) => g.items.length > 0);
}
