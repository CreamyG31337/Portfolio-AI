/**
 * @vitest-environment jsdom
 */

import { afterEach, describe, expect, it } from "vitest";
import { describeStep, groupByDate, renderMarkdown, safeHttpUrl, type Conversation } from "./chat_format";

const w = window as any;

afterEach(() => {
    delete w.marked;
    delete w.DOMPurify;
});

function chat(id: string, updated_at: string, pinned = false): Conversation {
    return { id, updated_at, pinned, title: id, fund: "F", model: null };
}

describe("renderMarkdown", () => {
    it("lets tables through and opens links in a new tab", () => {
        let allowed: string[] = [];
        w.marked = { parse: () => '<table><tbody><tr><td>1</td></tr></tbody></table><a href="https://x.test">x</a>' };
        w.DOMPurify = {
            sanitize: (html: string, options: { ALLOWED_TAGS: string[] }) => {
                allowed = options.ALLOWED_TAGS;
                return html;
            },
        };
        const root = document.createElement("div");
        root.innerHTML = renderMarkdown("ignored");
        expect(allowed).toEqual(expect.arrayContaining(["table", "tr", "th", "td"]));
        expect(allowed).not.toContain("script");
        expect(root.querySelector("div.overflow-x-auto > table")).not.toBeNull();
        expect(root.querySelector("a")!.target).toBe("_blank");
        expect(root.querySelector("a")!.rel).toContain("noopener");
    });

    it("escapes everything when the libraries did not load", () => {
        expect(renderMarkdown("<img src=x>\nhi")).toBe("&#60;img src=x&#62;<br>hi");
    });
});

describe("describeStep", () => {
    it.each([
        ["search_web", "AMD news", "Searching the web: AMD news"],
        ["read_page", "reuters.com", "Reading reuters.com"],
        ["get_price_history", "AMD", "Checking price history (AMD)"],
        ["get_new_thing", "", "Checking new thing"],
        ["source", "AMD beats", "AMD beats"],
    ])("%s", (name, detail, expected) => {
        expect(describeStep({ name, detail })).toBe(expected);
    });
});

describe("safeHttpUrl", () => {
    it("only accepts web addresses", () => {
        expect(safeHttpUrl("https://x.test/a")).toBe("https://x.test/a");
        expect(safeHttpUrl("javascript:alert(1)")).toBe("");
        expect(safeHttpUrl(undefined)).toBe("");
    });
});

describe("groupByDate", () => {
    it("groups by calendar day and puts pinned chats first", () => {
        const now = new Date(2026, 11, 22, 9, 0);
        const at = (d: number, h: number): string => new Date(2026, 11, d, h).toISOString();
        const groups = groupByDate(
            [chat("pin", at(1, 9), true), chat("a", at(22, 1)), chat("b", at(21, 23)), chat("c", at(16, 1)), chat("d", at(15, 23))],
            now,
        );
        expect(groups.map((g) => [g.name, g.items.map((c) => c.id)])).toEqual([
            ["Pinned", ["pin"]],
            ["Today", ["a"]],
            ["Yesterday", ["b"]],
            ["Last 7 days", ["c"]],
            ["Older", ["d"]],
        ]);
    });
});
