/** The list of saved conversations next to the AI Assistant chat. */

import { csrfFetch } from './csrf.js';
import { escapeHtml, groupByDate } from './chat_format.js';
import type { Conversation } from './chat_format.js';
import { errorMessage } from './chat_stream.js';
import { showToast } from './toast.js';

export interface ChatHistoryActions {
    open(id: string): void;
    deleted(id: string): void;
}

const URL_BASE = '/api/v2/ai/conversations';

export class ChatHistory {
    private conversations: Conversation[] = [];
    private currentId: string | null = null;
    private confirming: string | null = null;
    private loads = 0;

    constructor(
        private readonly list: HTMLElement,
        private readonly search: HTMLInputElement | null,
        private readonly actions: ChatHistoryActions,
    ) {
        search?.addEventListener('input', () => this.draw());
    }

    async load(fund: string | null): Promise<void> {
        const load = ++this.loads;
        if (!fund) {
            this.conversations = [];
            this.draw();
            return;
        }
        try {
            const response = await fetch(`${URL_BASE}?fund=${encodeURIComponent(fund)}`);
            if (!response.ok) throw new Error(await errorMessage(response));
            const data = await response.json();
            if (load !== this.loads) return; // the fund changed meanwhile
            this.conversations = data.conversations;
            this.draw();
        } catch (err) {
            if (load !== this.loads) return;
            this.list.innerHTML = `<p class="px-2 py-3 text-sm text-text-secondary">Could not load your chats. ${escapeHtml(
                err instanceof Error ? err.message : '',
            )}</p>`;
        }
    }

    select(id: string | null): void {
        this.currentId = id;
        this.draw();
    }

    private draw(): void {
        const wanted = this.search?.value.trim().toLowerCase() ?? '';
        const shown = this.conversations.filter((c) => c.title.toLowerCase().includes(wanted));
        this.list.replaceChildren();
        if (!shown.length) {
            const empty = document.createElement('p');
            empty.className = 'px-2 py-3 text-sm text-text-secondary';
            empty.textContent = wanted ? 'No chats match.' : 'Your chats will show up here.';
            this.list.appendChild(empty);
            return;
        }
        for (const group of groupByDate(shown)) {
            const heading = document.createElement('h3');
            heading.className = 'px-2 pt-3 pb-1 text-xs font-semibold text-text-secondary';
            heading.textContent = group.name;
            const items = document.createElement('ul');
            group.items.forEach((c) => items.appendChild(this.row(c)));
            this.list.append(heading, items);
        }
    }

    private row(c: Conversation): HTMLElement {
        const row = document.createElement('li');
        const current = c.id === this.currentId;
        row.className = `group flex items-center rounded-lg ${
            current ? 'bg-accent/10' : 'hover:bg-dashboard-surface-alt'
        }`;

        if (this.confirming === c.id) {
            const text = document.createElement('span');
            text.className = 'min-w-0 flex-1 truncate px-2 py-2 text-sm text-text-primary';
            text.textContent = 'Delete this chat?';
            row.append(
                text,
                this.iconButton('Delete', 'fa-check', () => void this.remove(c), true),
                this.iconButton('Keep it', 'fa-times', () => this.confirm(null), true),
            );
            return row;
        }

        const open = document.createElement('button');
        open.type = 'button';
        open.className =
            'min-w-0 flex-1 truncate rounded-lg px-2 py-2 text-left text-sm text-text-primary focus:ring-2 focus:ring-accent/30 focus:outline-hidden';
        open.title = c.title;
        if (current) open.setAttribute('aria-current', 'true');
        open.textContent = c.title;
        open.addEventListener('click', () => this.actions.open(c.id));
        if (c.running) {
            open.insertAdjacentHTML(
                'afterbegin',
                '<span class="mr-1.5 inline-block h-2 w-2 animate-pulse rounded-full bg-accent" title="Answering"></span>',
            );
        }
        row.append(
            open,
            this.iconButton(c.pinned ? 'Unpin' : 'Pin', 'fa-thumbtack', () =>
                void this.change(c, { pinned: !c.pinned }),
            ),
            this.iconButton('Rename', 'fa-pen', () => this.rename(row, c)),
            this.iconButton('Delete', 'fa-trash', () => this.confirm(c.id)),
        );
        return row;
    }

    private iconButton(label: string, icon: string, run: () => void, visible = false): HTMLElement {
        const button = document.createElement('button');
        button.type = 'button';
        button.title = label;
        button.setAttribute('aria-label', label);
        button.className = `shrink-0 rounded px-1.5 py-1 text-xs text-text-secondary hover:text-text-primary focus:ring-2 focus:ring-accent/30 focus:outline-hidden ${
            visible ? '' : 'md:hidden md:group-hover:block md:group-focus-within:block'
        }`;
        button.innerHTML = `<i class="fas ${icon}" aria-hidden="true"></i>`;
        button.addEventListener('click', run);
        return button;
    }

    private confirm(id: string | null): void {
        this.confirming = id;
        this.draw();
    }

    private rename(row: HTMLElement, c: Conversation): void {
        const input = document.createElement('input');
        input.value = c.title;
        input.maxLength = 120;
        input.setAttribute('aria-label', 'Chat title');
        input.className =
            'm-1 min-w-0 flex-1 rounded border border-accent bg-dashboard-surface px-2 py-1 text-sm text-text-primary focus:outline-hidden';
        let finished = false;
        const finish = (save: boolean): void => {
            if (finished) return;
            finished = true;
            const title = input.value.trim();
            if (save && title && title !== c.title) void this.change(c, { title });
            else this.draw();
        };
        input.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') finish(true);
            if (e.key === 'Escape') finish(false);
        });
        input.addEventListener('blur', () => finish(true));
        row.replaceChildren(input);
        input.focus();
        input.select();
    }

    private async change(c: Conversation, changes: Partial<Conversation>): Promise<void> {
        const response = await csrfFetch(`${URL_BASE}/${c.id}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(changes),
        });
        if (response.ok) Object.assign(c, changes);
        else showToast(await errorMessage(response), 'error');
        this.draw();
    }

    private async remove(c: Conversation): Promise<void> {
        this.confirming = null;
        const response = await csrfFetch(`${URL_BASE}/${c.id}`, { method: 'DELETE' });
        // Already gone counts as deleted.
        if (!response.ok && response.status !== 404) {
            showToast(await errorMessage(response), 'error');
            this.draw();
            return;
        }
        this.conversations = this.conversations.filter((other) => other.id !== c.id);
        this.draw();
        this.actions.deleted(c.id);
    }
}
