/**
 * AI Assistant page: ties the chat, saved conversations, portfolio context and settings together.
 *
 * The server owns each conversation and keeps generating an answer when this page closes, so
 * this file only follows along: open a conversation, send a question, or rejoin an answer.
 */

import { csrfFetch } from './csrf.js';
import { describeStep } from './chat_format.js';
import type { ChatStep, Conversation } from './chat_format.js';
import { ChatHistory } from './chat_history.js';
import { errorMessage, readEvents } from './chat_stream.js';
import type { ChatEvent } from './chat_stream.js';
import { ChatView } from './chat_view.js';
import type { ChatMessage } from './chat_view.js';
import { usablePromptTokenBudget } from './ollama_ctx_budget.js';
import { showToast } from './toast.js';

interface AIAssistantConfig {
    defaultModel: string;
    availableFunds?: string[];
    ollamaModels: string[];
    ollamaAvailable: boolean;
    searxngAvailable: boolean;
    webaiModels: string[];
    hasWebai: boolean;
    modelConfig: any;
}

interface ModelsResponse {
    models?: Array<{ id: string; name: string }>;
    default_model?: string;
}

interface SearchResponse {
    results?: any[];
    [key: string]: any;
}

interface RepositoryResponse {
    articles?: any[];
}

interface SendOptions {
    /** Short text to show instead of a long prepared prompt. */
    label?: string | null;
    /** Id of an earlier question this one replaces. */
    replaceFrom?: string;
}

/** An answer being followed. `runId` is set once the server has accepted the question. */
interface Following {
    runId: string | null;
    abort: AbortController;
    stopped: boolean;
}

const API = '/api/v2/ai';
const CONTEXT_TIMEOUT_MS = 30_000;
const REJOIN_DELAYS_MS = [1000, 2000, 4000, 8000, 15000];

/** Settings switches, the request flag each one controls, and the preference it saves. */
const TOGGLES: Array<{ id: string; flag: string; saved?: boolean; inContext: boolean }> = [
    { id: 'toggle-thesis', flag: 'include_thesis', inContext: true },
    { id: 'toggle-trades', flag: 'include_trades', inContext: true },
    { id: 'toggle-price-volume', flag: 'include_price_volume', inContext: true },
    { id: 'toggle-fundamentals', flag: 'include_fundamentals', inContext: true },
    { id: 'toggle-insider-trades', flag: 'include_insider_trades', saved: true, inContext: true },
    { id: 'toggle-congress-trades', flag: 'include_congress_trades', saved: true, inContext: true },
    { id: 'toggle-etf-trades', flag: 'include_etf_trades', saved: true, inContext: true },
    { id: 'toggle-intelligence-pulse', flag: 'include_intelligence_pulse', saved: true, inContext: true },
    { id: 'toggle-search', flag: 'include_search', saved: true, inContext: false },
    { id: 'toggle-repository', flag: 'include_repository', inContext: false },
];

const sleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

function byId<T extends HTMLElement>(id: string): T | null {
    return document.getElementById(id) as T | null;
}

function isOn(id: string): boolean {
    return byId<HTMLInputElement>(id)?.checked ?? false;
}

export class AIAssistant {
    private config: AIAssistantConfig;
    private selectedModel: string;
    private selectedFund: string | null;
    private messages: ChatMessage[] = [];
    private conversation: Conversation | null = null;
    private view: ChatView | null = null;
    private history: ChatHistory | null = null;

    /** The answer being followed. A new object each time, so late events of an old one are ignored. */
    private following: Following | null = null;
    /** Question being edited; sending replaces it and everything after it. */
    private editing: ChatMessage | null = null;

    private contextString: string | null = null;
    private contextLoad: Promise<void> = Promise.resolve();
    private contextLoads = 0;
    // In memory only: saved to the browser, it would serve stale holdings.
    private contextCache: Map<string, string> = new Map();

    constructor(config: AIAssistantConfig) {
        this.config = config;
        this.selectedModel = config.defaultModel || 'glm-5.4';
        this.selectedFund = config.availableFunds?.[0] || null;
    }

    static autoInit(): AIAssistant | null {
        const element = byId('ai-assistant-config');
        if (!element) return null;
        const assistant = new AIAssistant(JSON.parse(element.textContent || '{}'));
        void assistant.init();
        return assistant;
    }

    async init(): Promise<void> {
        // Read first: drawing the empty chat clears it from the address.
        const wanted = new URLSearchParams(window.location.search).get('chat');
        this.view = new ChatView(byId('chat-messages')!, byId('chat-container')!, byId('chat-jump-btn'), {
            retry: () => this.retry(),
            edit: (message) => this.startEdit(message),
        });
        this.history = new ChatHistory(byId('chat-history-list')!, byId<HTMLInputElement>('chat-history-search'), {
            open: (id) => void this.openConversation(id),
            deleted: (id) => {
                if (id === this.conversation?.id) this.newChat();
            },
        });
        this.setupEventListeners();
        this.setupDrawerToggle();
        this.setupDrawerTabs();
        this.drawChat();

        void this.loadPortfolioTickers();
        void this.loadAvailableModels();
        void this.history.load(this.selectedFund);
        const opening = wanted ? this.openConversation(wanted) : Promise.resolve();
        await this.loadUserPreferences();
        this.loadContext();
        await opening;
    }

    private setupEventListeners(): void {
        byId('send-btn')?.addEventListener('click', () => this.submit());
        byId('stop-btn')?.addEventListener('click', () => void this.stop());
        byId('new-chat-btn')?.addEventListener('click', () => this.newChat());
        byId('cancel-edit-btn')?.addEventListener('click', () => this.cancelEdit());
        byId('context-copy-btn')?.addEventListener('click', () => void this.copyContextPreview());
        byId('context-retry-btn')?.addEventListener('click', () => this.loadContext());
        byId('clear-context-btn')?.addEventListener('click', () => this.clearContext());
        byId('chat-history-toggle')?.addEventListener('click', () => this.toggleHistory());
        byId('chat-history-backdrop')?.addEventListener('click', () => this.toggleHistory(false));

        const input = byId<HTMLTextAreaElement>('chat-input');
        input?.addEventListener('keydown', (e) => {
            // isComposing: Enter accepts a suggestion in Japanese, Chinese and similar keyboards
            if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
                e.preventDefault();
                this.submit();
            } else if (e.key === 'Escape') {
                if (this.editing) this.cancelEdit();
                else if (this.following) void this.stop();
            }
        });
        input?.addEventListener('input', () => {
            this.fitInput();
            this.calculateContextUsage();
        });

        byId<HTMLSelectElement>('chat-model-select')?.addEventListener('change', (e) => {
            this.selectedModel = (e.target as HTMLSelectElement).value || this.selectedModel;
            this.updateModelDisplay();
            this.calculateContextUsage();
        });

        const fund = byId<HTMLSelectElement>('global-fund-select');
        if (fund?.value) this.selectedFund = fund.value;
        fund?.addEventListener('change', () => {
            this.newChat();
            this.switchFund(fund.value);
        });

        for (const toggle of TOGGLES) {
            byId<HTMLInputElement>(toggle.id)?.addEventListener('change', () => {
                if (toggle.saved) void this.savePreference(toggle.flag, isOn(toggle.id));
                if (toggle.inContext) this.loadContext();
                this.updateContextUI();
            });
        }

        document.querySelectorAll<HTMLElement>('[data-quick-action]').forEach((button) => {
            button.addEventListener('click', () => this.quickResearch(button.dataset.quickAction!));
        });
        byId('ticker-select')?.addEventListener('change', () => this.updateTickerActions());
        byId('custom-ticker')?.addEventListener('input', () => this.updateTickerActions());
    }

    // --- conversations ----------------------------------------------------------------

    /** Leave the current conversation. An answer in progress carries on at the server. */
    private leave(): void {
        this.following?.abort.abort();
        this.following = null;
        this.cancelEdit(false);
        this.setBusy(false);
    }

    newChat(): void {
        this.leave();
        this.conversation = null;
        this.messages = [];
        this.drawChat();
        this.toggleHistory(false);
        byId<HTMLTextAreaElement>('chat-input')?.focus();
    }

    async openConversation(id: string): Promise<void> {
        this.leave();
        const following = this.follow();
        const response = await fetch(`${API}/conversations/${encodeURIComponent(id)}`).catch(() => null);
        if (!this.isCurrent(following)) return; // something else was opened meanwhile
        this.following = null;
        if (!response?.ok) {
            showToast(response ? await errorMessage(response) : 'Could not reach the server.', 'error');
            if (response?.status === 404) this.newChat();
            return;
        }
        const data = await response.json();
        this.conversation = data.conversation as Conversation;
        this.messages = (data.messages as ChatMessage[]).map((m) => ({ ...m, steps: m.steps ?? [] }));
        this.useModel(this.conversation.model);
        if (this.conversation.fund !== this.selectedFund) this.switchFund(this.conversation.fund);
        this.drawChat();
        this.toggleHistory(false);
        if (data.run_id) {
            const answer = this.messages[this.messages.length - 1];
            this.view?.startProgress('Catching up…');
            this.setBusy(true);
            const running = this.follow(data.run_id);
            if (!(await this.rejoin(data.run_id, answer, running))) {
                await this.connectionLost(answer, running);
            }
        }
    }

    private switchFund(fund: string): void {
        this.selectedFund = fund;
        const select = byId<HTMLSelectElement>('global-fund-select');
        if (select) select.value = fund;
        void this.history?.load(fund);
        void this.loadPortfolioTickers();
        this.loadContext();
    }

    /** Draw the open conversation, or the start screen, and keep the address in step. */
    private drawChat(): void {
        const empty = this.messages.length === 0;
        byId('chat-start')?.classList.toggle('hidden', !empty);
        this.view?.show(this.messages);
        const title = byId('chat-title');
        if (title) title.textContent = this.conversation?.title ?? 'New chat';
        this.history?.select(this.conversation?.id ?? null);
        const url = new URL(window.location.href);
        if (this.conversation) url.searchParams.set('chat', this.conversation.id);
        else url.searchParams.delete('chat');
        window.history.replaceState(window.history.state, '', url);
        this.calculateContextUsage();
    }

    private useModel(model: string | null): void {
        const select = byId<HTMLSelectElement>('chat-model-select');
        if (!model || !select || !Array.from(select.options).some((o) => o.value === model)) return;
        this.selectedModel = model;
        this.updateModelDisplay();
    }

    private toggleHistory(open?: boolean): void {
        const panel = byId('chat-history');
        if (!panel) return;
        const show = open ?? panel.classList.contains('hidden');
        panel.classList.toggle('hidden', !show);
        byId('chat-history-backdrop')?.classList.toggle('hidden', !show);
        byId('chat-history-toggle')?.setAttribute('aria-expanded', String(show));
    }

    // --- asking -----------------------------------------------------------------------

    private submit(): void {
        const input = byId<HTMLTextAreaElement>('chat-input');
        const text = input?.value.trim() ?? '';
        if (!text) return;
        if (this.following) {
            showToast('Wait for this answer, or stop it first.', 'info');
            return;
        }
        const replaceFrom = this.editing?.id;
        this.cancelEdit(false);
        this.setInput('');
        void this.send(text, { replaceFrom });
    }

    retry(): void {
        const question = [...this.messages].reverse().find((m) => m.role === 'user');
        if (!question || this.following) return;
        void this.send(question.content, { label: question.label, replaceFrom: question.id });
    }

    private startEdit(message: ChatMessage): void {
        if (this.following) {
            showToast('Wait for this answer, or stop it first.', 'info');
            return;
        }
        this.editing = message;
        byId('edit-banner')?.classList.remove('hidden');
        this.setInput(message.content);
        byId<HTMLTextAreaElement>('chat-input')?.focus();
    }

    private cancelEdit(clear: boolean = true): void {
        if (!this.editing) return;
        this.editing = null;
        byId('edit-banner')?.classList.add('hidden');
        if (clear) this.setInput('');
    }

    async send(query: string, options: SendOptions = {}): Promise<void> {
        if (this.following) return;
        if (!this.selectedFund) {
            showToast('Pick a fund first.', 'warning');
            this.setInput(query);
            return;
        }
        const before = this.messages;
        const replaced = before.findIndex((m) => m.id === options.replaceFrom);
        const question: ChatMessage = {
            id: 'new-question', role: 'user', content: query, label: options.label, status: 'complete', steps: [],
        };
        const answer: ChatMessage = {
            id: 'new-answer', role: 'assistant', content: '', status: 'running', steps: [],
        };
        this.messages = [...(replaced >= 0 ? before.slice(0, replaced) : before), question, answer];
        const following = this.follow();
        this.setBusy(true);
        this.view?.startProgress('Getting your portfolio data…');
        byId('chat-start')?.classList.add('hidden');
        this.view?.show(this.messages);

        /** The question never reached the model: put everything back so nothing is lost. */
        const undo = (message: string | null): void => {
            if (!this.isCurrent(following)) return;
            this.following = null;
            this.messages = before;
            this.setBusy(false);
            this.drawChat();
            if (!options.label) this.setInput(query);
            if (message) showToast(message, 'error');
        };

        try {
            await this.contextLoad;
            const found = await this.lookUpFirst(query, following);
            if (!this.isCurrent(following)) return;
            if (following.stopped) return undo(null);
            this.view?.setPhase('Thinking…');
            const response = await csrfFetch(`${API}/conversations/send`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    conversation_id: this.conversation?.id,
                    replace_from: replaced >= 0 ? options.replaceFrom : undefined,
                    fund: this.selectedFund,
                    model: this.selectedModel,
                    query,
                    label: options.label,
                    context_string: this.contextString ?? '',
                    include_search: isOn('toggle-search'),
                    ...found,
                }),
                signal: following.abort.signal,
            });
            if (!response.ok) return undo(await errorMessage(response));
            const ended = await readEvents(response, (event) => this.handle(event, answer, following));
            if (!ended) await this.connectionLost(answer, following);
        } catch (err) {
            if (!this.isCurrent(following)) return;
            if (following.runId) await this.connectionLost(answer, following);
            else undo(following.stopped ? null : 'Could not reach the server. Your question is still here.');
        }
    }

    /** Models without tools get search results up front; the others look things up themselves. */
    private async lookUpFirst(
        query: string,
        following: Following,
    ): Promise<{ search_results?: any; repository_articles?: any[] }> {
        if (this.selectedModel.toLowerCase().startsWith('glm-')) return {};
        const found: { search_results?: any; repository_articles?: any[] } = {};
        if (isOn('toggle-search') && this.config.searxngAvailable) {
            this.view?.setPhase('Searching the web…');
            found.search_results = await this.performSearch(query).catch(() => undefined);
        }
        if (!following.stopped && isOn('toggle-repository') && this.config.ollamaAvailable) {
            this.view?.setPhase('Searching the research library…');
            found.repository_articles = await this.performRepositorySearch(query).catch(() => undefined);
        }
        return found;
    }

    // --- following an answer ----------------------------------------------------------

    private follow(runId: string | null = null): Following {
        const following: Following = { runId, abort: new AbortController(), stopped: false };
        this.following = following;
        return following;
    }

    /** False once the reader has moved on to another chat or question. */
    private isCurrent(following: Following): boolean {
        return this.following === following;
    }

    private handle(
        event: ChatEvent,
        answer: ChatMessage,
        following: Following,
    ): void {
        if (!this.isCurrent(following)) return;
        if (event.status === 'started') {
            following.runId = event.run_id ?? null;
            const question = this.messages[this.messages.length - 2];
            for (const [message, id] of [[question, event.question_id], [answer, event.answer_id]] as const) {
                if (!id) continue;
                this.view?.rename(message.id, id);
                message.id = id;
            }
            answer.steps = event.steps ?? [];
            this.conversation = event.conversation ?? this.conversation;
            const title = byId('chat-title');
            if (title) title.textContent = this.conversation?.title ?? 'New chat';
            const url = new URL(window.location.href);
            if (this.conversation) url.searchParams.set('chat', this.conversation.id);
            window.history.replaceState(window.history.state, '', url);
            void this.history?.load(this.selectedFund);
            this.history?.select(this.conversation?.id ?? null);
            if (following.stopped) void this.stop();
        } else if (event.status === 'rejoined') {
            // The stream starts over from the first word.
            answer.content = '';
            answer.steps = event.steps ?? [];
        } else if (event.status === 'tool' && event.name) {
            const step: ChatStep = { name: event.name, detail: event.detail ?? '' };
            answer.steps = [...answer.steps, step];
            this.view?.setPhase(`${describeStep(step)}…`);
        } else if (event.status === 'thinking') {
            this.view?.setPhase(event.phase === 'synthesizing' ? 'Writing the answer…' : 'Thinking…');
        } else if (event.chunk) {
            if (!answer.content) this.view?.setPhase('Writing…');
            answer.content += event.chunk;
        }
        if (event.done) {
            answer.status = event.result ?? 'complete';
            answer.error = event.error;
            this.following = null;
            this.setBusy(false);
            this.view?.finish(answer);
            this.calculateContextUsage();
            void this.history?.load(this.selectedFund);
        } else {
            this.view?.stream(answer);
        }
    }

    /** The connection dropped but the server is still answering, so pick it up again. */
    private async connectionLost(
        answer: ChatMessage,
        following: Following,
    ): Promise<void> {
        for (const delay of REJOIN_DELAYS_MS) {
            if (!this.isCurrent(following)) return;
            this.view?.setPhase('Reconnecting…');
            await sleep(delay);
            if (!this.isCurrent(following) || !following.runId) return;
            if (await this.rejoin(following.runId, answer, following)) return;
        }
        if (!this.isCurrent(following)) return;
        this.following = null;
        this.setBusy(false);
        answer.status = 'interrupted';
        answer.error = 'The connection was lost. Open this chat again to see the rest.';
        this.view?.finish(answer);
    }

    /** Follow a running answer from its start. Returns false if the connection failed. */
    private async rejoin(
        runId: string,
        answer: ChatMessage,
        following: Following,
    ): Promise<boolean> {
        try {
            const response = await fetch(`${API}/runs/${runId}/events`, { signal: following.abort.signal });
            if (!this.isCurrent(following)) return true;
            if (response.status === 404 && this.conversation) {
                // It ended while we were away; the saved conversation has the result.
                await this.openConversation(this.conversation.id);
                return true;
            }
            if (!response.ok) return false;
            return await readEvents(response, (event) => this.handle(event, answer, following));
        } catch {
            return !this.isCurrent(following);
        }
    }

    async stop(): Promise<void> {
        const following = this.following;
        if (!following) return;
        following.stopped = true;
        this.view?.setPhase('Stopping…');
        // Without a run id the question has not been sent yet; send() sees the flag.
        if (!following.runId) return;
        const response = await csrfFetch(`${API}/runs/${following.runId}/stop`, { method: 'POST' }).catch(() => null);
        if (!response?.ok && response?.status !== 404) showToast('Could not stop the answer. Try again.', 'error');
    }

    private setBusy(busy: boolean): void {
        byId('send-btn')?.classList.toggle('hidden', busy);
        byId('stop-btn')?.classList.toggle('hidden', !busy);
        byId('chat-messages')?.setAttribute('aria-busy', String(busy));
        const model = byId<HTMLSelectElement>('chat-model-select');
        if (model) model.disabled = busy;
    }

    private setInput(text: string): void {
        const input = byId<HTMLTextAreaElement>('chat-input');
        if (!input) return;
        input.value = text;
        this.fitInput();
        this.calculateContextUsage();
    }

    /** Grow the box with its text, up to about eight lines. */
    private fitInput(): void {
        const input = byId<HTMLTextAreaElement>('chat-input');
        if (!input) return;
        input.style.height = 'auto';
        input.style.height = `${Math.min(input.scrollHeight, 200)}px`;
    }

    // --- portfolio context ------------------------------------------------------------

    /** Load the portfolio data sent with each question. `send` waits for the latest load. */
    loadContext(): void {
        this.contextLoad = this.fetchContext(++this.contextLoads);
    }

    private async fetchContext(load: number): Promise<void> {
        const preview = byId('context-preview-content');
        const badge = byId('context-char-badge');
        const show = (text: string, note: string, failed = false): void => {
            // Plain text: it contains scraped news, which must never be parsed as HTML.
            if (preview) preview.textContent = text;
            if (badge) badge.textContent = `(${note})`;
            byId('context-retry-btn')?.classList.toggle('hidden', !failed);
            this.calculateContextUsage();
        };

        this.contextString = null;
        if (!this.selectedFund) return show('Pick a fund to see its data.', 'no fund');

        const flags = Object.fromEntries(TOGGLES.filter((t) => t.inContext).map((t) => [t.flag, isOn(t.id)]));
        const key = JSON.stringify([this.selectedFund, flags]);
        const cached = this.contextCache.get(key);
        if (cached !== undefined) {
            this.contextString = cached;
            return show(cached, `${cached.length.toLocaleString()} characters`);
        }

        show('Loading…', 'loading');
        const controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), CONTEXT_TIMEOUT_MS);
        try {
            const response = await csrfFetch(`${API}/preview_context`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ fund: this.selectedFund, ...flags }),
                signal: controller.signal,
            });
            if (!response.ok) throw new Error(await errorMessage(response));
            const data = await response.json();
            if (load !== this.contextLoads) return; // the fund or a switch changed meanwhile
            if (!data.success) throw new Error(data.error || 'Unknown error');
            const context = String(data.context || '');
            this.contextCache.set(key, context);
            this.contextString = context;
            show(context, `${context.length.toLocaleString()} characters`);
        } catch (err) {
            if (load !== this.contextLoads) return;
            const reason = controller.signal.aborted
                ? 'It took too long.'
                : err instanceof Error ? err.message : '';
            show(`Could not load your portfolio data. ${reason}`, 'not loaded', true);
            showToast('Your portfolio data did not load, so answers will not include it.', 'warning');
        } finally {
            clearTimeout(timeout);
        }
    }

    async copyContextPreview(): Promise<void> {
        const contentArea = document.getElementById('context-preview-content');
        const copyBtn = document.getElementById('context-copy-btn') as HTMLButtonElement | null;
        const previewText = contentArea?.textContent?.trim() || '';

        if (!copyBtn) return;

        const originalLabel = copyBtn.innerHTML;
        const setButtonLabel = (html: string): void => {
            copyBtn.innerHTML = html;
        };

        if (!previewText || previewText.toLowerCase().includes('loading context')) {
            setButtonLabel('<i class="fas fa-exclamation-circle mr-1"></i>No text');
            setTimeout(() => setButtonLabel(originalLabel), 1400);
            return;
        }

        try {
            await navigator.clipboard.writeText(previewText);
            setButtonLabel('<i class="fas fa-check mr-1"></i>Copied');
        } catch (err) {
            console.warn('[AIAssistant] Clipboard API failed, trying fallback:', err);
            try {
                const tempTextarea = document.createElement('textarea');
                tempTextarea.value = previewText;
                tempTextarea.setAttribute('readonly', '');
                tempTextarea.classList.add('sr-only');
                document.body.appendChild(tempTextarea);
                tempTextarea.select();
                const copied = document.execCommand('copy');
                document.body.removeChild(tempTextarea);
                if (!copied) {
                    throw new Error('document.execCommand(copy) returned false');
                }
                setButtonLabel('<i class="fas fa-check mr-1"></i>Copied');
            } catch (fallbackErr) {
                console.error('[AIAssistant] Failed to copy context preview:', fallbackErr);
                setButtonLabel('<i class="fas fa-times mr-1"></i>Failed');
            }
        }

        setTimeout(() => setButtonLabel(originalLabel), 1400);
    }

    private clearContext(): void {
        for (const { id } of TOGGLES) {
            const box = byId<HTMLInputElement>(id);
            if (box) box.checked = false;
        }
        this.updateContextUI();
        this.loadContext();
    }

    /** Estimate how much of the model's window the next question uses (about 4 characters a token). */
    calculateContextUsage(): void {
        const usageElement = document.getElementById('context-usage');
        if (!usageElement) return;

        // Estimate tokens (roughly 4 chars per token)
        // Includes: Context items, Conversation history, System prompt, and Current user input
        const contextLen = this.contextString ? this.contextString.length : 0;
        const historyLen = this.messages.reduce((sum, m) => sum + m.content.length, 0);
        const systemPromptEst = 1000;

        // Get current input if available
        const inputElement = document.getElementById('chat-input') as HTMLTextAreaElement | null;
        const inputLen = inputElement ? inputElement.value.length : 0;

        const totalChars = contextLen + historyLen + systemPromptEst + inputLen;
        const usedTokens = Math.round(totalChars / 4);

        // Get model limit
        const currentModel = this.selectedModel || this.config.defaultModel;

        let configuredCtx = 4096; // Default safe fallback
        let labelSuffix = '';

        // Check WebAI limits first (full usable window — not Ollama half-split)
        if (this.config.hasWebai && this.config.webaiModels && this.config.webaiModels.includes(currentModel)) {
            if (currentModel.toLowerCase().includes('flash')) {
                configuredCtx = 1000000; // ~1M for Flash models
            } else if (currentModel.toLowerCase().includes('pro')) {
                configuredCtx = 2000000; // ~2M for Pro models
            } else {
                configuredCtx = 128000; // Conservative default for other WebAI
            }
        }
        // Check Ollama / model_config
        else if (this.config.modelConfig && this.config.modelConfig.models) {
            const modelSettings = this.config.modelConfig.models[currentModel];
            if (modelSettings && modelSettings.num_ctx) {
                configuredCtx = modelSettings.num_ctx;
            } else if (this.config.modelConfig.default_config && this.config.modelConfig.default_config.num_ctx) {
                configuredCtx = this.config.modelConfig.default_config.num_ctx;
            }
        }

        // Ollama: usable prompt ≈ num_ctx/2 (Qwen3.8 soft-cap 28k). Do not show full num_ctx.
        const maxTokens = usablePromptTokenBudget(configuredCtx, currentModel);
        if (
            maxTokens > 0 &&
            maxTokens < configuredCtx &&
            !(this.config.hasWebai && this.config.webaiModels?.includes(currentModel))
        ) {
            labelSuffix = ` <span class="text-text-secondary text-[0.7rem]">(prompt budget; num_ctx ${configuredCtx.toLocaleString()})</span>`;
        }

        const percentage = maxTokens > 0
            ? Math.min(100, Math.round((usedTokens / maxTokens) * 100))
            : 0;

        // Color coding against usable prompt budget (not full num_ctx)
        let colorClass = 'text-green-600 dark:text-green-400';
        if (percentage > 80) colorClass = 'text-red-600 dark:text-red-400';
        else if (percentage > 50) colorClass = 'text-yellow-600 dark:text-yellow-400';

        usageElement.innerHTML =
            `Context: <span class="${colorClass}">${usedTokens.toLocaleString()} / ${maxTokens.toLocaleString()} tokens (${percentage}%)</span>${labelSuffix}`;
    }

    private updateContextUI(): void {
        const count = TOGGLES.filter((t) => isOn(t.id)).length;
        const summary = byId('context-summary');
        if (summary) {
            summary.textContent = count ? `${count} data source${count === 1 ? '' : 's'} on` : 'No data sources on';
        }
        this.calculateContextUsage();
    }

    // --- models, search and preferences ----------------------------------------------

    updateModelDisplay(): void {
        const modelSelect = document.getElementById('chat-model-select') as HTMLSelectElement | null;
        if (modelSelect && this.selectedModel) {
            const hasOpt = Array.from(modelSelect.options).some(o => o.value === this.selectedModel);
            if (hasOpt) {
                modelSelect.value = this.selectedModel;
            }
        }
    }

    async loadAvailableModels(): Promise<void> {
        const modelSelect = document.getElementById('chat-model-select') as HTMLSelectElement | null;
        if (!modelSelect) return;

        let models: Array<{ id: string; name: string }> = [];
        try {
            const res = await fetch('/api/v2/ai/models');
            if (res.ok) {
                const data: ModelsResponse = await res.json();
                if (Array.isArray(data.models) && data.models.length > 0) {
                    models = data.models;
                }
                if (data.default_model && !this.selectedModel) {
                    this.selectedModel = data.default_model;
                }
            }
        } catch (err) {
            console.warn('[AIAssistant] Failed to fetch /api/v2/ai/models, using config fallback:', err);
        }

        if (models.length === 0) {
            const fallbackIds = new Set<string>();
            if (this.selectedModel) fallbackIds.add(this.selectedModel);
            for (const m of this.config.ollamaModels || []) fallbackIds.add(m);
            for (const m of this.config.webaiModels || []) fallbackIds.add(m);
            models = Array.from(fallbackIds).map(id => ({ id, name: id }));
        }

        if (this.selectedModel && !models.some(m => m.id === this.selectedModel)) {
            models.unshift({ id: this.selectedModel, name: this.selectedModel });
        }

        modelSelect.innerHTML = '';
        for (const m of models) {
            const opt = document.createElement('option');
            opt.value = m.id;
            opt.textContent = m.name || m.id;
            modelSelect.appendChild(opt);
        }
        if (this.selectedModel) {
            modelSelect.value = this.selectedModel;
        }
        this.updateModelDisplay();
        this.calculateContextUsage();
    }

    async performSearch(query: string): Promise<any> {
        // Extract tickers from query (simple implementation)
        const tickers = this.extractTickers(query);

        const response = await csrfFetch('/api/v2/ai/search', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                query: query,
                tickers: tickers,
                time_range: 'day',
                min_relevance_score: 0.3
            })
        });

        if (!response.ok) {
            throw new Error('Search failed');
        }

        const data: SearchResponse = await response.json();
        return data;
    }

    async performRepositorySearch(query: string): Promise<any[]> {
        const response = await csrfFetch('/api/v2/ai/repository', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                query: query,
                max_results: 3,
                min_similarity: 0.6
            })
        });

        if (!response.ok) {
            throw new Error('Repository search failed');
        }

        const data: RepositoryResponse = await response.json();
        return data.articles || [];
    }

    /** Words written in capitals, like NVDA or BRK.B, but not "I" or "A". */
    extractTickers(query: string): string[] {
        return [...new Set(query.match(/\b[A-Z]{2,5}(?:\.[A-Z]{1,2})?\b/g) ?? [])];
    }

    async loadPortfolioTickers(): Promise<void> {
        const select = byId<HTMLSelectElement>('ticker-select');
        const fund = this.selectedFund;
        if (!fund || !select) return;
        const response = await fetch(`/api/portfolio?fund=${encodeURIComponent(fund)}`).catch(() => null);
        if (!response?.ok || fund !== this.selectedFund) return;
        const data = await response.json();
        const tickers = new Set<string>(
            (data.positions ?? []).map((p: { ticker?: string }) => p.ticker?.trim()).filter(Boolean),
        );
        select.replaceChildren(...[...tickers].sort().map((ticker) => new Option(ticker, ticker)));
        this.updateTickerActions();
    }

    private async loadUserPreferences(): Promise<void> {
        const response = await fetch('/api/settings/preferences').catch(() => null);
        const preferences = response?.ok ? (await response.json()).preferences ?? {} : {};
        for (const { id, flag, saved } of TOGGLES) {
            const box = byId<HTMLInputElement>(id);
            const value = preferences[`ai_${flag}`];
            if (saved && box && typeof value === 'boolean') box.checked = value;
        }
        this.updateContextUI();
    }

    private async savePreference(flag: string, value: boolean): Promise<void> {
        const response = await csrfFetch(`/api/settings/ai_${flag}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ [flag]: value }),
        }).catch(() => null);
        if (!response?.ok) showToast('That setting was not saved for next time.', 'warning');
    }

    // --- quick research ---------------------------------------------------------------

    updateTickerActions(): void {
        const select = document.getElementById('ticker-select') as HTMLSelectElement | null;
        const custom = document.getElementById('custom-ticker') as HTMLInputElement | null;
        if (!select) return;

        const customValue = custom ? custom.value.trim().toUpperCase() : '';
        const selected = Array.from(select.selectedOptions).map(opt => opt.value);
        const activeTickers = customValue ? [...selected, customValue] : selected;

        const actionsDiv = document.getElementById('ticker-actions');
        if (actionsDiv) {
            if (activeTickers.length > 0) {
                actionsDiv.classList.remove('hidden');
                const compareBtn = document.getElementById('compare-tickers-btn');
                if (compareBtn) {
                    compareBtn.classList.toggle('hidden', activeTickers.length < 2);
                }
            } else {
                actionsDiv.classList.add('hidden');
            }
        }
    }

    /** Start a new chat with one of the prepared research prompts. */
    quickResearch(action: string): void {
        const select = document.getElementById('ticker-select') as HTMLSelectElement | null;
        const custom = document.getElementById('custom-ticker') as HTMLInputElement | null;
        if (!select) return;

        const customValue = custom ? custom.value.trim().toUpperCase() : '';
        const selected = Array.from(select.selectedOptions).map(opt => opt.value);
        const activeTickers = customValue ? [...selected, customValue] : selected;

        let prompt = '';

        const one = activeTickers.length === 1 ? activeTickers[0] : '';
        const list = activeTickers.join(', ');
        const fundNote = this.selectedFund ? ` (fund: ${this.selectedFund})` : '';

        switch (action) {
            case 'research':
                prompt = one
                    ? `Deep dive on ${one}. 1) get_ticker_setup for our stored stance, entry zone, target and stop. ` +
                      `2) get_price_history (90d) for the trend and biggest moves. 3) search_web for news from the last month, ` +
                      `then read_page the 2-3 most substantive articles. 4) Give the bull case and the bear case, each with evidence and sources. ` +
                      `5) Verdict: buy / wait for a price / avoid, with the level that would change your mind. Say if there is no stored setup.`
                    : `Deep dive on each of: ${list}. For each: stored setup (get_ticker_setup), 90d price action, ` +
                      `the most important recent news (read the best source), and a one-line verdict (buy / wait / avoid) with the key level. ` +
                      `Finish with a ranked list.`;
                break;
            case 'analyze':
                prompt = `Why did ${one || list} move? Use get_price_history (90d) to find the biggest single-day moves and the trend, ` +
                    `then search_web around those dates (read_page the best source) to find the actual cause. ` +
                    `Separate company news from market/sector moves (compare with get_market_snapshot). ` +
                    `Then: is the move likely to continue or reverse, and why?`;
                break;
            case 'compare':
                prompt = `Compare ${list} as investments right now. For each: stored setup (get_ticker_setup), 90d price action, ` +
                    `the key recent news (read the best source), valuation/quality points you can source, and the main risk. ` +
                    `If I could only buy one today, which one and why? Say "none" if none is worth buying at current prices.`;
                break;
            case 'earnings':
                prompt = `Earnings for ${one || list}: get_earnings_calendar for the next report date. ` +
                    `Then search_web and read_page coverage of the most recent report: beats/misses, guidance, and how the stock reacted (get_price_history). ` +
                    `What does the market expect next time, and is holding through the report a good or bad risk?`;
                break;
            case 'portfolio':
                prompt = `Check my holdings${fundNote}. 1) get_holdings_snapshot. 2) Which positions moved most recently, and why ` +
                    `(get_price_history + search_web/read_page for the big movers only)? 3) Any SELL or RISK setups on held names ` +
                    `(list_entry_candidates held_only)? 4) Any holdings reporting earnings in the next 14 days (get_earnings_calendar)? ` +
                    `End with a short action list: what to look at first and why. Skip anything with nothing new.`;
                break;
            case 'market':
                prompt = `How is the market today? Call get_market_snapshot and get_market_brief first. ` +
                    `Explain the 2-3 real drivers behind today's moves (search_web, then read_page the best sources; cite site and date). ` +
                    `Note which sectors lead and lag, and what rates, the dollar, oil and VIX are saying. ` +
                    `Finish with what it means for my holdings${fundNote}, using get_holdings_snapshot.`;
                break;
            case 'movers':
                prompt = `Find today's movers worth a closer look. Use get_market_movers for day_gainers and day_losers ` +
                    `(and most_actives if useful). Ignore illiquid names: market cap under $2B or volume under 1M. ` +
                    `For the 5 most interesting, find why they moved (search_web + read_page). ` +
                    `Then pick 2-3 worth a closer look: the catalyst, whether the move looks overdone or the start of a trend, ` +
                    `what would prove it wrong, and the main risk. Say if one has a stored setup (get_ticker_setup).`;
                break;
            case 'setups':
                prompt = `What are the best setups right now? Call list_entry_candidates for BUY setups, then get_ticker_setup ` +
                    `for the top ones and compare each current price (get_price_history, short window) with its entry zone. ` +
                    `Keep only names at or near their entry zone. For those, check today's news (search_web; read the best source) ` +
                    `for anything that breaks the thesis. Rank the top 3 with entry, stop, target and why now.`;
                break;
        }

        const labels: Record<string, string> = {
            research: `Deep dive: ${list}`,
            analyze: `Why did ${list} move?`,
            compare: `Compare: ${list}`,
            earnings: `Earnings: ${list}`,
            portfolio: 'Check my holdings',
            market: 'Market today',
            movers: 'Movers worth a look',
            setups: 'Best setups now',
        };
        if (!prompt) return;
        this.newChat();
        if (window.innerWidth < 768) this.setDrawerOpen(false, false);
        void this.send(prompt, { label: labels[action] });
    }

    // --- drawer -----------------------------------------------------------------------

    /** Open and close the research and settings drawer; it remembers its state. */
    setupDrawerToggle(): void {
        const toggleBtn = document.getElementById('ai-drawer-toggle');
        const closeBtn = document.getElementById('ai-drawer-close');
        const drawer = document.getElementById('ai-drawer');
        const backdrop = document.getElementById('ai-drawer-backdrop');

        if (toggleBtn?.dataset.bound === 'true') {
            return;
        }

        if (toggleBtn) {
            toggleBtn.dataset.bound = 'true';
        }

        // Closed until asked for; the start screen already offers the common actions.
        const isMobile = window.innerWidth < 768;
        const shouldBeOpen = !isMobile && localStorage.getItem('ai-assistant-drawer-open') === 'true';

        // Initialize drawer state immediately
        this.updateDrawerClasses(shouldBeOpen, isMobile);
        this.updateDrawerToggleIcon(shouldBeOpen);

        if (toggleBtn) {
            toggleBtn.addEventListener('click', () => {
                const isOpen = drawer?.classList.contains('drawer-open') || false;
                this.setDrawerOpen(!isOpen, true);
            });
        }

        if (closeBtn) {
            closeBtn.addEventListener('click', () => {
                this.setDrawerOpen(false, true);
            });
        }

        // Close drawer when clicking backdrop (mobile only)
        if (backdrop) {
            backdrop.addEventListener('click', () => {
                if (window.innerWidth < 768) {
                    this.setDrawerOpen(false, true);
                }
            });
        }

        // Handle window resize to adjust drawer behavior
        let resizeTimeout: number | null = null;
        window.addEventListener('resize', () => {
            if (resizeTimeout) clearTimeout(resizeTimeout);
            resizeTimeout = window.setTimeout(() => {
                const isMobileNow = window.innerWidth < 768;
                const isOpen = drawer?.classList.contains('drawer-open') || false;

                if (isMobileNow && isOpen) {
                    this.updateDrawerClasses(true, true);
                } else if (!isMobileNow && !isOpen) {
                    this.updateDrawerClasses(false, false);
                } else if (!isMobileNow && isOpen) {
                    this.updateDrawerClasses(true, false);
                }
            }, 150);
        });
    }

    updateDrawerToggleIcon(isOpen: boolean): void {
        document.getElementById('ai-drawer-toggle')?.setAttribute('aria-expanded', String(isOpen));
    }

    setDrawerOpen(isOpen: boolean, saveToStorage: boolean): void {
        const isMobile = window.innerWidth < 768;
        const drawer = document.getElementById('ai-drawer');

        if (!drawer) return;

        const currentlyOpen = drawer.classList.contains('drawer-open');
        if (currentlyOpen === isOpen) {
            return;
        }

        if (saveToStorage) {
            localStorage.setItem('ai-assistant-drawer-open', isOpen.toString());
        }

        this.updateDrawerClasses(isOpen, isMobile);
        this.updateDrawerToggleIcon(isOpen);
    }

    /** On phones the drawer slides over the chat, on wider screens it sits beside it. */
    updateDrawerClasses(isOpen: boolean, isMobile: boolean): void {
        const drawer = document.getElementById('ai-drawer');
        const backdrop = document.getElementById('ai-drawer-backdrop');

        if (!drawer) return;

        // Toggle unified state classes (Responsive prefixes handle mobile/desktop differences)
        // Mobile Closed: translate-x-full (hidden off-screen)
        // Desktop Closed: md:w-0 md:opacity-0 (collapsed)
        const closedClasses = ['translate-x-full', 'md:w-0', 'md:opacity-0', 'md:pl-0', 'md:border-none', 'md:overflow-hidden'];

        // Mobile Open: translate-x-0 (slide in)
        // Desktop Open: md:w-80 md:opacity-100 (expanded)
        const openClasses = ['translate-x-0', 'md:w-80', 'md:opacity-100', 'md:pl-4', 'md:border-l', 'md:border-border'];

        if (isOpen) {
            drawer.classList.remove(...closedClasses);
            drawer.classList.add(...openClasses);
            drawer.classList.add('drawer-open'); // Add state tracking class
            if (backdrop) backdrop.classList.remove('hidden');
        } else {
            drawer.classList.remove(...openClasses);
            drawer.classList.add(...closedClasses);
            drawer.classList.remove('drawer-open'); // Remove state tracking class
            if (backdrop) backdrop.classList.add('hidden');
        }
    }

    setupDrawerTabs(): void {
        const tabButtons = Array.from(document.querySelectorAll('[data-drawer-tab]')) as HTMLButtonElement[];
        const panels = Array.from(document.querySelectorAll('[data-drawer-panel]')) as HTMLElement[];
        const drawer = document.getElementById('ai-drawer');

        if (drawer?.dataset.tabsBound === 'true') {
            return;
        }

        if (drawer) {
            drawer.dataset.tabsBound = 'true';
        }

        if (tabButtons.length === 0 || panels.length === 0) return;

        const activeClasses = [
            "text-accent",
            "border-accent"
        ];
        const inactiveClasses = [
            "border-transparent",
            "text-text-secondary",
            "hover:text-text-primary",
            "hover:border-border"
        ];

        const setActive = (tabId: string): void => {
            tabButtons.forEach((btn) => {
                const isActive = btn.dataset.drawerTab === tabId;
                btn.setAttribute('aria-selected', isActive.toString());
                activeClasses.forEach((cls) => btn.classList.toggle(cls, isActive));
                inactiveClasses.forEach((cls) => btn.classList.toggle(cls, !isActive));
            });

            panels.forEach((panel) => {
                panel.classList.toggle('hidden', panel.dataset.drawerPanel !== tabId);
            });

            localStorage.setItem('ai-assistant-drawer-tab', tabId);
        };

        const savedTab = localStorage.getItem('ai-assistant-drawer-tab');
        const defaultTab = savedTab && tabButtons.some((btn) => btn.dataset.drawerTab === savedTab)
            ? savedTab
            : 'quick';
        setActive(defaultTab);

        tabButtons.forEach((btn) => {
            btn.addEventListener('click', () => {
                setActive(btn.dataset.drawerTab || 'quick');
            });
        });
    }
}

document.addEventListener('DOMContentLoaded', () => {
    AIAssistant.autoInit();
});
