import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createElement, createRef } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import Home from "@/app/page";
import { ApiError } from "@/lib/api/client";
import { INITIAL_DESK, describeDeskError, deskView } from "@/lib/desk";
import type { PendingBubble } from "@/lib/demoChat";
import type { Message } from "@/lib/types";
import { CustomerPhone } from "./CustomerPhone";
import { DeskPanel } from "./DeskPanel";
import { WaitText } from "./WaitText";

const css = readFileSync(fileURLToPath(new URL("../app/components.css", import.meta.url)), "utf8").replace(/\r/g, "");
/** Every body of `selector` inside a media block with this condition, joined. */
function inMedia(condition: string, selector: string): string {
  const blocks = css.split(/\n(?=@media)/).filter((b) => b.startsWith(`@media ${condition} {`)).map((b) => b.slice(0, b.indexOf("\n}")));
  return blocks.flatMap((b) => [...b.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter((m) => m[1]!.split(",").some((s) => s.trim() === selector)).map((m) => m[2]!)).join("");
}

const message = (text: string): Message => ({ id: 1, role: "customer", text, language: "en", created_at: "2026-12-23T05:00:00Z", author: null, delivered: true });
const phone = (over: { messages?: Message[]; pending?: PendingBubble[] }) =>
  renderToStaticMarkup(
    createElement(CustomerPhone, { language: "en", messages: [], pending: [], options: [], canSend: true, note: null, onSend: async () => true, voiceOn: false, onVoice: () => undefined, ...over }),
  );
const MASK_LINE = "Addresses are masked in this view; the customer sees the full text.";

describe("customer phone markup", () => {
  it("shows mask tokens as labels and explains them once, only when there are any", () => {
    const html = phone({ messages: [message("Flat [HOUSE_1], [ADDR_1]")] });
    expect(html).toContain("house no. hidden");
    expect(html.split(MASK_LINE)).toHaveLength(2);
    expect(phone({ messages: [message("Flat 12")] })).not.toContain(MASK_LINE);
  });
  it("labels an uncertain send Not confirmed", () => {
    const html = phone({ pending: [{ localId: 1, text: "yes", afterId: 0, status: "unconfirmed" }] });
    expect(html).toContain("Not confirmed");
    expect(html).not.toContain("Not sent");
  });
});

describe("countdowns stay out of live regions", () => {
  it("WaitText announces the text only", () => {
    expect(renderToStaticMarkup(createElement(WaitText, { note: { text: "Paused.", tick: "Opens in 9 s." } }))).toBe(
      '<span role="status">Paused.</span> <span>Opens in 9 s.</span>',
    );
  });
  it("the desk alert announces the error, not its retry countdown", () => {
    const info = describeDeskError("takeover", new ApiError("x", 503, "conversation_busy", {}, 5));
    const html = renderToStaticMarkup(
      createElement(DeskPanel, {
        view: deskView({ channel: "web", state: "HANDOFF", agent_paused: false, taken_over_by: null, opted_out: false }, null),
        desk: { ...INITIAL_DESK, error: { action: "takeover", info, retryAt: Date.now() + 5_000 } },
        onAsk: () => undefined,
        onSend: async () => true,
        onRetry: () => undefined,
        onDismiss: () => undefined,
        composerRef: createRef<HTMLTextAreaElement>(),
        actionRef: createRef<HTMLButtonElement>(),
      }),
    );
    expect(html).toMatch(/<div role="alert">(?:(?!<\/?div).)*<\/div><div class="deskalert__actions">/);
  });
});

describe("page frame", () => {
  it("home links to the metrics page", () => {
    expect(renderToStaticMarkup(createElement(Home)).split("<main")[1]).toMatch(/href="\/metrics\/?"/);
  });
  it("small screens keep a scrollable main nav", () => {
    const nav = inMedia("(max-width: 820px)", ".appbar__nav");
    expect(nav).not.toMatch(/display:\s*none/);
    expect(nav).toMatch(/overflow-x:\s*auto/);
  });
  it("the phone stays sticky in the two-column layout, unless the window is too short for it", () => {
    expect(inMedia("(max-width: 1180px)", ".demo__phone")).not.toMatch(/position:\s*static/);
    expect(inMedia("(max-width: 820px)", ".demo__phone")).toMatch(/position:\s*static/);
    expect(inMedia("(max-height: 34rem)", ".demo__phone")).toMatch(/position:\s*static/);
  });
  it("has an app icon, so browsers do not ask for favicon.ico", () => {
    expect(existsSync(fileURLToPath(new URL("../app/icon.svg", import.meta.url)))).toBe(true);
  });
});
