/** Reading the AI Assistant's event stream. */

import type { ChatStep, Conversation } from './chat_format.js';

export type AnswerStatus = 'running' | 'complete' | 'stopped' | 'interrupted' | 'failed';

export interface ChatEvent {
    status?: 'started' | 'rejoined' | 'thinking' | 'tool' | 'tool_done';
    phase?: string;
    name?: string;
    detail?: string;
    chunk?: string;
    done?: boolean;
    result?: AnswerStatus;
    error?: string | null;
    conversation?: Conversation;
    run_id?: string;
    question_id?: string;
    answer_id?: string;
    steps?: ChatStep[];
}

/**
 * Call `onEvent` for each event. Resolves to true once the answer is done, or false if the
 * connection closed first (the server keeps going, so the caller can rejoin).
 */
export async function readEvents(
    response: Response,
    onEvent: (event: ChatEvent) => void,
): Promise<boolean> {
    if (!response.body) return false;
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    for (;;) {
        const { done, value } = await reader.read();
        if (done) return false;
        buffer += decoder.decode(value, { stream: true });
        const blocks = buffer.split('\n\n');
        buffer = blocks.pop() ?? '';
        for (const block of blocks) {
            if (!block.startsWith('data: ')) continue; // ": waiting" keeps the connection open
            const event = JSON.parse(block.slice(6)) as ChatEvent;
            onEvent(event);
            if (event.done) return true;
        }
    }
}

/** The server's own explanation of a failed request, or a plain fallback. */
export async function errorMessage(response: Response): Promise<string> {
    if (response.headers.get('content-type')?.includes('application/json')) {
        const body = await response.json().catch(() => null);
        if (body?.error) return String(body.error);
    }
    if (response.status === 401) return 'You have been signed out. Reload the page to sign in.';
    return `The server could not answer (error ${response.status}). Try again in a moment.`;
}
