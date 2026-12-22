/**
 * @vitest-environment jsdom
 */

import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AIAssistant } from "./ai_assistant";

const TEMPLATE = readFileSync(resolve(__dirname, "../../templates/ai_assistant.html"), "utf8");
const CONVERSATION = { id: "c1", fund: "Fund A", title: "How is AMD?", pinned: false, model: "glm-x", updated_at: "2026-12-22T09:00:00Z" };
const STARTED = { status: "started", conversation: CONVERSATION, run_id: "r1", question_id: "q1", answer_id: "a1", steps: [] };

type Handler = (url: string, init?: RequestInit) => Response | Promise<Response>;

const json = (body: unknown, status = 200): Response =>
    new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

/** An event stream. Leaving out the final event looks like a dropped connection. */
function stream(...events: unknown[]): Response {
    return new Response(events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(""), {
        headers: { "content-type": "text/event-stream" },
    });
}

let routes: Record<string, Handler>;
let calls: Array<{ url: string; method: string; body: any }>;

const $ = (selector: string): HTMLElement => document.querySelector(selector) as HTMLElement;
const answerText = (): string => $("#chat-messages").textContent ?? "";
const sent = () => calls.filter((c) => c.url.endsWith("/conversations/send"));

async function open(search = ""): Promise<AIAssistant> {
    window.history.replaceState(null, "", `/ai_assistant${search}`);
    const assistant = new AIAssistant({
        defaultModel: "glm-x", availableFunds: ["Fund A"], ollamaModels: [], ollamaAvailable: true,
        searxngAvailable: true, webaiModels: [], hasWebai: false, modelConfig: {},
    });
    await assistant.init();
    return assistant;
}

function type(text: string): void {
    ($("#chat-input") as HTMLTextAreaElement).value = text;
    $("#send-btn").click();
}

beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const saved = new Map<string, string>(); // Node's own localStorage shadows jsdom's
    vi.stubGlobal("localStorage", {
        getItem: (key: string) => saved.get(key) ?? null,
        setItem: (key: string, value: string) => void saved.set(key, value),
    });
    // The real page, minus its Jinja tags and scripts.
    document.body.innerHTML = TEMPLATE.replace(/<script[\s\S]*?<\/script>/g, "").replace(/\{[%{][\s\S]*?[%}]\}/g, "");
    calls = [];
    routes = {
        "/api/v2/ai/conversations?": () => json({ conversations: [CONVERSATION] }),
        "/api/v2/ai/models": () => json({ models: [{ id: "glm-x", name: "GLM" }] }),
        "/api/v2/ai/preview_context": () => json({ success: true, context: "HOLDINGS" }),
        "/api/settings/": () => json({ preferences: {} }),
        "/api/portfolio": () => json({ positions: [{ ticker: "AMD" }] }),
    };
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
        calls.push({ url, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : null });
        const key = Object.keys(routes).sort((a, b) => b.length - a.length).find((k) => url.startsWith(k));
        if (!key) throw new Error(`unexpected request: ${url}`);
        return routes[key](url, init);
    });
});

afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
});

describe("asking a question", () => {
    it("streams the answer, remembers the chat in the address, and sends portfolio data", async () => {
        routes["/api/v2/ai/conversations/send"] = () =>
            stream(STARTED, { status: "tool", name: "search_web", detail: "AMD" }, { chunk: "Up " }, { chunk: "2%" },
                { done: true, result: "complete", error: null });
        await open();
        type("How is AMD?");
        await vi.waitFor(() => expect(answerText()).toContain("Up 2%"));

        expect(sent()[0].body).toMatchObject({ query: "How is AMD?", fund: "Fund A", context_string: "HOLDINGS" });
        expect(window.location.search).toBe("?chat=c1");
        expect($("#chat-title").textContent).toBe("How is AMD?");
        expect(answerText()).toContain("Searching the web: AMD");
        expect($("#send-btn").classList.contains("hidden")).toBe(false);
        expect($("#chat-start").classList.contains("hidden")).toBe(true);
    });

    it("does not mistake the word error in an answer for a failure", async () => {
        routes["/api/v2/ai/conversations/send"] = () =>
            stream(STARTED, { chunk: "Tracking error: 2%" }, { done: true, result: "complete" });
        await open();
        type("q");
        await vi.waitFor(() => expect(answerText()).toContain("Tracking error: 2%"));
        expect($("#chat-messages").innerHTML).not.toContain("theme-error");
    });

    it("gives the question back when the server refuses it", async () => {
        routes["/api/v2/ai/conversations/send"] = () => json({ error: "Model offline" }, 503);
        await open();
        type("My long question");
        await vi.waitFor(() => expect(($("#chat-input") as HTMLTextAreaElement).value).toBe("My long question"));
        expect(answerText()).toBe("");
        expect($("#toast-container").textContent).toContain("Model offline");
    });

    it("still works when the portfolio data does not load", async () => {
        routes["/api/v2/ai/preview_context"] = () => json({ error: "db down" }, 500);
        routes["/api/v2/ai/conversations/send"] = () => stream(STARTED, { chunk: "Hi" }, { done: true, result: "complete" });
        await open();
        type("Hello");
        await vi.waitFor(() => expect(answerText()).toContain("Hi"));
        expect($("#toast-container").textContent).toContain("did not load");
    });

    it("retries by replacing the last question", async () => {
        routes["/api/v2/ai/conversations/send"] = () => stream(STARTED, { chunk: "One" }, { done: true, result: "complete" });
        await open();
        type("Q");
        await vi.waitFor(() => expect($('[aria-label="Try again"]')).not.toBeNull());
        $('[aria-label="Try again"]').click();
        await vi.waitFor(() => expect(sent().length).toBe(2));
        expect(sent()[1].body).toMatchObject({ query: "Q", conversation_id: "c1", replace_from: "q1" });
        await vi.waitFor(() => expect(document.querySelectorAll("#chat-messages article").length).toBe(2));
    });

    it("quick research starts a new chat and keeps the open one", async () => {
        routes["/api/v2/ai/conversations/c1"] = () =>
            json({ conversation: CONVERSATION, run_id: null, messages: [{ id: "q", role: "user", content: "old", status: "complete" }] });
        routes["/api/v2/ai/conversations/send"] = () => stream(STARTED, { chunk: "x" }, { done: true, result: "complete" });
        await open("?chat=c1");
        expect(answerText()).toContain("old");
        $("#market-news-btn").click();
        await vi.waitFor(() => expect(sent().length).toBe(1));
        expect(sent()[0].body.label).toBe("Market today");
        expect(sent()[0].body.conversation_id).toBeUndefined();
        expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    });
});

describe("coming back", () => {
    it("reopens a saved chat and shows how an answer ended", async () => {
        routes["/api/v2/ai/conversations/c1"] = () =>
            json({
                conversation: CONVERSATION, run_id: null,
                messages: [
                    { id: "q", role: "user", content: "Long prompt", label: "Deep dive: AMD", status: "complete", steps: [] },
                    { id: "a", role: "assistant", content: "Half", status: "interrupted", steps: [] },
                ],
            });
        await open("?chat=c1");
        expect(answerText()).toContain("Deep dive: AMD");
        expect(answerText()).toContain("Half");
        expect(answerText()).toContain("This answer was cut off.");
    });

    it("rejoins an answer that is still being written", async () => {
        routes["/api/v2/ai/conversations/c1"] = () =>
            json({
                conversation: CONVERSATION, run_id: "r9",
                messages: [
                    { id: "q", role: "user", content: "Q", status: "complete", steps: [] },
                    { id: "a", role: "assistant", content: "Hel", status: "running", steps: [] },
                ],
            });
        routes["/api/v2/ai/runs/r9/events"] = () =>
            stream({ status: "rejoined", steps: [] }, { chunk: "Hello" }, { chunk: " world" }, { done: true, result: "complete" });
        await open("?chat=c1");
        await vi.waitFor(() => expect(answerText()).toContain("Hello world"));
        expect(answerText()).not.toContain("HelHello");
    });

    it("reconnects when the connection drops mid-answer", async () => {
        routes["/api/v2/ai/conversations/send"] = () => stream(STARTED, { chunk: "Par" });
        routes["/api/v2/ai/runs/r1/events"] = () =>
            stream({ status: "rejoined", steps: [] }, { chunk: "Partial, now whole" }, { done: true, result: "complete" });
        await open();
        type("Q");
        await vi.waitFor(() => expect(answerText()).toContain("Partial, now whole"), { timeout: 4000 });
        expect(sent().length).toBe(1);
    });

    it("ignores a finished answer from a chat you have left", async () => {
        let finish: (r: Response) => void = () => undefined;
        routes["/api/v2/ai/conversations/send"] = () => new Promise<Response>((r) => (finish = r));
        await open();
        type("Q");
        await vi.waitFor(() => expect(sent().length).toBe(1));
        $("#new-chat-btn").click();
        finish(stream(STARTED, { chunk: "late" }, { done: true, result: "complete" }));
        await vi.advanceTimersByTimeAsync(50);
        expect(answerText()).toBe("");
        expect(window.location.search).toBe("");
    });
});

describe("the chat list", () => {
    it("asks before deleting", async () => {
        routes["/api/v2/ai/conversations/c1"] = () => json({ ok: true });
        await open();
        await vi.waitFor(() => expect($("#chat-history-list").textContent).toContain("How is AMD?"));
        $('#chat-history-list [aria-label="Delete"]').click();
        expect(calls.some((c) => c.method === "DELETE")).toBe(false);
        expect($("#chat-history-list").textContent).toContain("Delete this chat?");
        $('#chat-history-list [aria-label="Delete"]').click();
        await vi.waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
        await vi.waitFor(() => expect($("#chat-history-list").textContent).toContain("Your chats will show up here."));
    });
});

it("only treats words in capitals as tickers", async () => {
    const assistant = await open();
    expect(assistant.extractTickers("What is NVDA vs BRK.B? I like AMD, AMD")).toEqual(["NVDA", "BRK.B", "AMD"]);
});
