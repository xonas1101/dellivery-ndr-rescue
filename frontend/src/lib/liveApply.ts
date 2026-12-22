import type { ConversationDetail, InboxItem, InboxPage, LiveEvent, Message, TimelineItem } from "./types";

/** A loaded conversation: C6.4 detail plus its C6.5 messages and C6.6 timeline. */
export interface Bundle {
  detail: ConversationDetail;
  messages: Message[];
  timeline: TimelineItem[];
}

/**
 * Applies a C7 `conversation` snapshot to the visible queue page: the row is replaced in place.
 * Returns `found: false` when the row is not on this page (the caller refetches the page, since
 * only the server knows whether it now matches the filters and where it sorts).
 */
export function applyToPage(page: InboxPage, item: InboxItem): { page: InboxPage; found: boolean } {
  const i = page.items.findIndex((x) => x.id === item.id);
  if (i < 0) return { page, found: false };
  const items = page.items.slice();
  items[i] = item;
  return { page: { ...page, items }, found: true };
}

/**
 * Applies one live event to the open conversation. Rows are inserted in id order and never
 * twice (the feed dedupes too; this guards the race with the initial list reads). Snapshots
 * update the inbox fields of the detail and keep the detail-only ones (shipment, ops ...).
 */
export function applyToBundle(b: Bundle, e: LiveEvent): Bundle {
  switch (e.event) {
    case "message": {
      if (e.data.conversation_id !== b.detail.id || b.messages.some((m) => m.id === e.data.id)) return b;
      const { conversation_id: _c, ...m } = e.data;
      return { ...b, messages: [...b.messages, m].sort((x, y) => x.id - y.id) };
    }
    case "timeline": {
      const t = e.data;
      if (t.conversation_id !== null && t.conversation_id !== b.detail.id) return b;
      if (b.timeline.some((x) => x.id === t.id)) return b;
      return { ...b, timeline: [...b.timeline, t].sort((x, y) => x.id - y.id) };
    }
    case "conversation": {
      if (e.data.id !== b.detail.id) return b;
      return { ...b, detail: { ...b.detail, ...e.data } };
    }
    default:
      return b;
  }
}

/** Events after which the detail's server-computed parts (ops list, shipment) may have changed. */
export function needsDetailRefresh(e: LiveEvent): boolean {
  return e.event === "timeline" && (e.data.category === "writeback" || e.data.category === "retry" || e.data.type.startsWith("writeback_"));
}
