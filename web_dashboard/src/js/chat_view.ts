/** The message list of the AI Assistant: draws messages and keeps the newest in view. */

import { describeStep, escapeHtml, formatElapsed, renderMarkdown, safeHttpUrl } from './chat_format.js';
import type { ChatStep } from './chat_format.js';
import type { AnswerStatus } from './chat_stream.js';
import { showToast } from './toast.js';

export interface ChatMessage {
    id: string;
    role: 'user' | 'assistant';
    content: string;
    /** Shown instead of a long generated prompt. */
    label?: string | null;
    status: AnswerStatus;
    error?: string | null;
    steps: ChatStep[];
}

export interface ChatViewActions {
    retry(message: ChatMessage): void;
    edit(message: ChatMessage): void;
}

const NEAR_BOTTOM_PX = 120;

const NOTICES: Partial<Record<AnswerStatus, string>> = {
    stopped: 'You stopped this answer.',
    interrupted: 'This answer was cut off.',
    failed: 'No answer this time.',
};

export class ChatView {
    private readonly nodes = new Map<string, HTMLElement>();
    private phase = '';
    private startedAt = 0;
    private timer: ReturnType<typeof setInterval> | null = null;
    private drawQueued = false;

    constructor(
        private readonly list: HTMLElement,
        private readonly scroller: HTMLElement,
        private readonly jumpButton: HTMLElement | null,
        private readonly actions: ChatViewActions,
    ) {
        scroller.addEventListener('scroll', () => this.updateJumpButton());
        jumpButton?.addEventListener('click', () => this.scrollToEnd());
    }

    /** Replace everything shown. */
    show(messages: ChatMessage[]): void {
        this.list.replaceChildren();
        this.nodes.clear();
        this.stopTimer();
        messages.forEach((message, i) => this.add(message, i === messages.length - 1));
        this.scrollToEnd();
    }

    private add(message: ChatMessage, isLast: boolean): void {
        const node = document.createElement('article');
        node.className = message.role === 'user' ? 'group flex flex-col items-end' : 'group';
        node.setAttribute('aria-label', message.role === 'user' ? 'You' : 'Assistant');
        this.nodes.set(message.id, node);
        this.list.appendChild(node);
        if (message.role === 'user') this.drawQuestion(node, message);
        else this.drawAnswer(message, isLast);
    }

    /** Give a message the id the server saved it under. */
    rename(oldId: string, newId: string): void {
        const node = this.nodes.get(oldId);
        if (!node) return;
        this.nodes.delete(oldId);
        this.nodes.set(newId, node);
    }

    private drawQuestion(node: HTMLElement, message: ChatMessage): void {
        const bubble = document.createElement('div');
        bubble.className =
            'max-w-[85%] rounded-2xl rounded-br-sm border border-border bg-dashboard-surface px-4 py-2.5 text-text-primary whitespace-pre-wrap break-words';
        bubble.textContent = message.label || message.content;
        if (message.label) {
            const details = document.createElement('details');
            details.className = 'mt-1 text-xs text-text-secondary';
            details.innerHTML = `<summary class="cursor-pointer">Full request</summary><p class="mt-1">${escapeHtml(message.content)}</p>`;
            bubble.appendChild(details);
        }
        node.replaceChildren(
            bubble,
            this.toolbar([
                ['Copy', 'fa-copy', () => void this.copy(message.content)],
                ['Edit and ask again', 'fa-pen', () => this.actions.edit(message)],
            ]),
        );
    }

    /** Draw an answer. While it is running, only the text and progress line change. */
    private drawAnswer(message: ChatMessage, isLast: boolean): void {
        const node = this.nodes.get(message.id);
        if (!node) return;
        const running = message.status === 'running';
        const parts: HTMLElement[] = [];

        const steps = this.stepList(message.steps);
        if (steps) parts.push(steps);

        if (message.content.trim()) {
            const text = document.createElement('div');
            text.className = 'chat-prose';
            text.innerHTML = renderMarkdown(message.content);
            parts.push(text);
        }
        if (running) {
            parts.push(this.progressLine());
        } else {
            const notice = NOTICES[message.status];
            if (notice) {
                const line = document.createElement('p');
                line.className =
                    message.status === 'failed'
                        ? 'mt-2 rounded-lg border border-theme-error-text/30 bg-theme-error-bg/20 px-3 py-2 text-sm text-theme-error-text'
                        : 'mt-2 text-sm text-text-secondary';
                line.textContent = message.error ? `${notice} ${message.error}` : notice;
                parts.push(line);
            }
            const buttons: Array<[string, string, () => void]> = [];
            if (message.content.trim()) {
                buttons.push(['Copy', 'fa-copy', () => void this.copy(message.content)]);
            }
            if (isLast) {
                buttons.push(['Try again', 'fa-rotate-right', () => this.actions.retry(message)]);
            }
            parts.push(this.toolbar(buttons, isLast));
        }
        // Keep the step list open if the reader opened it.
        const wasOpen = node.querySelector<HTMLDetailsElement>('details[data-steps]')?.open;
        node.replaceChildren(...parts);
        const redrawn = node.querySelector<HTMLDetailsElement>('details[data-steps]');
        if (redrawn && wasOpen) redrawn.open = true;
    }

    private stepList(steps: ChatStep[]): HTMLElement | null {
        if (!steps.length) return null;
        const details = document.createElement('details');
        details.dataset.steps = 'true';
        details.className = 'mb-2 text-sm text-text-secondary';
        const count = steps.length === 1 ? '1 lookup' : `${steps.length} lookups`;
        details.innerHTML = `<summary class="cursor-pointer select-none">${count}</summary>`;
        const list = document.createElement('ul');
        list.className = 'mt-1 ml-4 list-disc space-y-0.5';
        for (const step of steps) {
            const item = document.createElement('li');
            const url = safeHttpUrl(step.url);
            if (url) {
                const link = document.createElement('a');
                link.href = url;
                link.target = '_blank';
                link.rel = 'noopener noreferrer';
                link.className = 'text-accent hover:underline';
                link.textContent = describeStep(step);
                item.appendChild(link);
            } else {
                item.textContent = describeStep(step);
            }
            list.appendChild(item);
        }
        details.appendChild(list);
        return details;
    }

    private toolbar(buttons: Array<[string, string, () => void]>, alwaysVisible = false): HTMLElement {
        const bar = document.createElement('div');
        // Always shown on touch screens, where there is no hover.
        bar.className = `mt-1 flex gap-1 transition-opacity ${
            alwaysVisible ? '' : 'md:opacity-0 md:group-hover:opacity-100 md:group-focus-within:opacity-100'
        }`;
        for (const [label, icon, run] of buttons) {
            const button = document.createElement('button');
            button.type = 'button';
            button.title = label;
            button.setAttribute('aria-label', label);
            button.className =
                'rounded-md px-2 py-1 text-xs text-text-secondary hover:bg-dashboard-surface hover:text-text-primary focus:ring-2 focus:ring-accent/30 focus:outline-hidden';
            button.innerHTML = `<i class="fas ${icon}" aria-hidden="true"></i>`;
            button.addEventListener('click', run);
            bar.appendChild(button);
        }
        return bar;
    }

    private async copy(text: string): Promise<void> {
        try {
            await navigator.clipboard.writeText(text);
            showToast('Copied');
        } catch {
            showToast('Your browser blocked copying. Select the text instead.', 'error');
        }
    }

    // --- progress ---------------------------------------------------------------------

    startProgress(phase: string): void {
        this.stopTimer();
        this.phase = phase;
        this.startedAt = Date.now();
        this.timer = setInterval(() => this.tick(), 1000);
    }

    setPhase(phase: string): void {
        this.phase = phase;
        this.tick();
    }

    private stopTimer(): void {
        if (this.timer) clearInterval(this.timer);
        this.timer = null;
    }

    private progressLine(): HTMLElement {
        const line = document.createElement('div');
        line.dataset.progress = 'true';
        line.className = 'mt-2 flex items-center gap-2 text-sm text-text-secondary';
        line.innerHTML =
            '<span class="h-3.5 w-3.5 animate-spin rounded-full border-2 border-border border-t-accent" aria-hidden="true"></span>' +
            `<span data-phase>${escapeHtml(this.phase)}</span>` +
            `<span data-elapsed class="tabular-nums text-xs">${formatElapsed(Date.now() - this.startedAt)}</span>`;
        return line;
    }

    private tick(): void {
        const line = this.list.querySelector('[data-progress]');
        const phase = line?.querySelector('[data-phase]');
        const elapsed = line?.querySelector('[data-elapsed]');
        if (phase) phase.textContent = this.phase;
        if (elapsed) elapsed.textContent = formatElapsed(Date.now() - this.startedAt);
    }

    // --- updates ----------------------------------------------------------------------

    /** Redraw a running answer, at most once per frame. */
    stream(message: ChatMessage): void {
        if (this.drawQueued) return;
        this.drawQueued = true;
        requestAnimationFrame(() => {
            this.drawQueued = false;
            if (message.status !== 'running') return;
            this.keepAtEnd(() => this.drawAnswer(message, true));
        });
    }

    /** Draw an answer that has ended. */
    finish(message: ChatMessage): void {
        this.stopTimer();
        this.keepAtEnd(() => this.drawAnswer(message, true));
    }

    // --- scrolling --------------------------------------------------------------------

    private nearEnd(): boolean {
        const { scrollHeight, scrollTop, clientHeight } = this.scroller;
        return scrollHeight - scrollTop - clientHeight <= NEAR_BOTTOM_PX;
    }

    /** Follow new text only if the reader is already at the end. */
    private keepAtEnd(change: () => void): void {
        const follow = this.nearEnd();
        change();
        if (follow) this.scrollToEnd();
        else this.updateJumpButton();
    }

    scrollToEnd(): void {
        this.scroller.scrollTop = this.scroller.scrollHeight;
        this.updateJumpButton();
    }

    private updateJumpButton(): void {
        this.jumpButton?.classList.toggle('hidden', this.nearEnd());
    }
}
