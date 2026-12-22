"use client";

import { useRef, type KeyboardEvent } from "react";
import { LANGUAGE_LABEL, REASON_LABEL } from "@/lib/format";
import type { ConversationSummary, InboxFilters, Language } from "@/lib/types";
import { LANGUAGES } from "@/lib/types";
import { Checkbox, Select } from "./Field";
import { InboxRow } from "./InboxRow";
import { EmptyState, ErrorState, LoadingRows } from "./StateViews";

const GROUPS: { value: NonNullable<InboxFilters["state"]> | "all"; label: string }[] = [
  { value: "all", label: "All" },
  { value: "needs_human", label: "Needs human" },
  { value: "AWAITING_CONFIRMATION", label: "Awaiting yes" },
  { value: "RESOLVED", label: "Resolved" },
];

export function InboxPane({
  items,
  loading,
  error,
  onRetry,
  filters,
  onFilters,
  brands,
  selectedId,
  now,
  hrefFor,
}: {
  items: ConversationSummary[] | null;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  filters: InboxFilters;
  onFilters: (f: InboxFilters) => void;
  brands: string[];
  selectedId: string | null;
  now: number;
  hrefFor: (id: string) => string;
}) {
  const listRef = useRef<HTMLOListElement>(null);

  // Arrow keys (and j/k, as desk tools usually allow) move between rows; Enter opens one.
  function onKeyDown(e: KeyboardEvent<HTMLOListElement>) {
    const keys = ["ArrowDown", "ArrowUp", "j", "k", "Home", "End"];
    if (!keys.includes(e.key)) return;
    const links = Array.from(listRef.current?.querySelectorAll<HTMLAnchorElement>("a.row__link") ?? []);
    if (!links.length) return;
    const i = links.indexOf(document.activeElement as HTMLAnchorElement);
    let next = i;
    if (e.key === "ArrowDown" || e.key === "j") next = Math.min(links.length - 1, i + 1);
    if (e.key === "ArrowUp" || e.key === "k") next = Math.max(0, i - 1);
    if (e.key === "Home") next = 0;
    if (e.key === "End") next = links.length - 1;
    e.preventDefault();
    links[next]?.focus();
  }

  const group = filters.state ?? "all";
  const set = (patch: Partial<InboxFilters>) => onFilters({ ...filters, ...patch });

  return (
    <section className="pane pane--inbox" aria-labelledby="inbox-title">
      <header className="pane__head">
        <h2 id="inbox-title" className="pane__title">
          Queue
        </h2>
        <span className="pane__count" aria-live="polite">
          {items ? `${items.length} shown` : ""}
        </span>
      </header>

      <div className="filters">
        <fieldset className="tabs" aria-label="Show">
          <legend className="sr-only">Show</legend>
          {GROUPS.map((g) => (
            <label key={g.value} className={`tabs__item ${group === g.value ? "is-on" : ""}`}>
              <input
                type="radio"
                name="group"
                className="sr-only"
                checked={group === g.value}
                onChange={() => set({ state: g.value === "all" ? undefined : g.value })}
              />
              {g.label}
            </label>
          ))}
        </fieldset>
        <div className="filters__grid">
          <Select
            label="Reason"
            value={filters.reason ?? ""}
            onChange={(e) => set({ reason: e.target.value || undefined })}
            options={[{ value: "", label: "Any reason" }, ...Object.entries(REASON_LABEL).map(([value, label]) => ({ value, label }))]}
          />
          <Select
            label="Language"
            value={filters.language ?? ""}
            onChange={(e) => set({ language: (e.target.value || undefined) as Language | undefined })}
            options={[{ value: "", label: "Any" }, ...LANGUAGES.map((l) => ({ value: l, label: LANGUAGE_LABEL[l] }))]}
          />
          <Select
            label="Brand"
            value={filters.brand ?? ""}
            onChange={(e) => set({ brand: e.target.value || undefined })}
            options={[{ value: "", label: "Any brand" }, ...brands.map((b) => ({ value: b, label: b }))]}
          />
          <Checkbox label="SLA breached" checked={!!filters.slaBreach} onChange={(e) => set({ slaBreach: e.target.checked || undefined })} />
        </div>
      </div>

      <div className="pane__body">
        {error ? (
          <ErrorState title="The queue did not load." onRetry={onRetry}>
            {error} Conversations are unchanged on the server.
          </ErrorState>
        ) : loading && !items ? (
          <LoadingRows label="Loading the queue" />
        ) : items && items.length === 0 ? (
          <EmptyState title="Nothing matches these filters." action={<button type="button" className="linkish" onClick={() => onFilters({})}>Clear filters</button>}>
            The agent is working every other conversation.
          </EmptyState>
        ) : (
          <ol className="rows" ref={listRef} onKeyDown={onKeyDown} aria-label="Conversations, highest priority first">
            {items?.map((c) => (
              <InboxRow key={c.id} c={c} now={now} selected={c.id === selectedId} href={hrefFor(c.id)} />
            ))}
          </ol>
        )}
      </div>
    </section>
  );
}
