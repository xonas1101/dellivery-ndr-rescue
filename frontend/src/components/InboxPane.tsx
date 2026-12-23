"use client";

import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { LANGUAGE_LABEL, REASON_LABEL } from "@/lib/format";
import { DEFAULT_VIEW, GROUPS, SORTS, cleanAwb, isFiltered, queueBody, type InboxView } from "@/lib/inbox";
import type { Channel, InboxItem, InboxPage, Language, SortKey } from "@/lib/types";
import { LANGUAGES } from "@/lib/types";
import { Checkbox, Select } from "./Field";
import { InboxRow } from "./InboxRow";
import { EmptyState, ErrorState, LoadingRows } from "./StateViews";

export function InboxPane({
  page,
  pageView,
  loading,
  error,
  onRetry,
  view,
  onView,
  brands,
  selectedId,
  now,
  hrefFor,
}: {
  page: InboxPage | null;
  /** The view `page` was loaded for. */
  pageView: InboxView | null;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
  view: InboxView;
  onView: (v: InboxView) => void;
  brands: string[];
  selectedId: string | null;
  now: number;
  hrefFor: (id: string) => string;
}) {
  const listRef = useRef<HTMLOListElement>(null);
  const [awbDraft, setAwbDraft] = useState(view.awb);
  useEffect(() => setAwbDraft(view.awb), [view.awb]);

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

  // Any filter or sort change goes back to page 1.
  const set = (patch: Partial<InboxView>) => onView({ ...view, page: 1, ...patch });
  const items: InboxItem[] | null = page?.items ?? null;
  const body = queueBody({ hasPage: !!page, sameView: pageView === view, loading, error });
  const awbInvalid = awbDraft.trim() !== "" && !cleanAwb(awbDraft);
  const from = page && page.total ? (page.page - 1) * page.per_page + 1 : 0;
  const to = page ? from + page.items.length - 1 : 0;

  return (
    <section className="pane pane--inbox" aria-labelledby="inbox-title">
      <header className="pane__head">
        <h2 id="inbox-title" className="pane__title">
          Queue
        </h2>
        <span className="pane__count" aria-live="polite">
          {page ? (page.total ? `${from}–${to} of ${page.total}` : "0 shown") : ""}
        </span>
      </header>

      <div className="filters">
        <fieldset className="tabs tabs--wrap">
          <legend className="sr-only">Show</legend>
          {GROUPS.map((g) => (
            <label key={g.value} className={`tabs__item ${view.group === g.value ? "is-on" : ""}`}>
              <input type="radio" name="group" className="sr-only" checked={view.group === g.value} onChange={() => set({ group: g.value })} />
              {g.label}
            </label>
          ))}
        </fieldset>
        <form
          className="filters__search"
          role="search"
          onSubmit={(e) => {
            e.preventDefault();
            if (!awbInvalid) set({ awb: awbDraft.trim() });
          }}
        >
          <label htmlFor="awb-search" className="sr-only">
            Find by AWB prefix
          </label>
          <input
            id="awb-search"
            className="input"
            placeholder="AWB starts with"
            value={awbDraft}
            autoComplete="off"
            spellCheck={false}
            maxLength={64}
            aria-invalid={awbInvalid || undefined}
            aria-describedby={awbInvalid ? "awb-error" : undefined}
            onChange={(e) => setAwbDraft(e.target.value)}
          />
          <button type="submit" className="btn btn--secondary btn--sm" disabled={awbInvalid}>
            Find
          </button>
          {awbInvalid ? (
            <p id="awb-error" className="field__error filters__error">
              Letters, digits, - and _ only.
            </p>
          ) : null}
        </form>
        <div className="filters__grid">
          <Select
            label="Reason"
            value={view.reason}
            onChange={(e) => set({ reason: e.target.value })}
            options={[{ value: "", label: "Any reason" }, ...Object.entries(REASON_LABEL).map(([value, label]) => ({ value, label }))]}
          />
          <Select
            label="Language"
            value={view.language}
            onChange={(e) => set({ language: e.target.value as Language | "" })}
            options={[{ value: "", label: "Any" }, ...LANGUAGES.map((l) => ({ value: l, label: LANGUAGE_LABEL[l] }))]}
          />
          <Select
            label="Brand"
            value={view.brand}
            onChange={(e) => set({ brand: e.target.value })}
            options={[{ value: "", label: "Any brand" }, ...brands.map((b) => ({ value: b, label: b }))]}
          />
          <Select
            label="Source"
            value={view.channel}
            onChange={(e) => set({ channel: e.target.value as Channel | "" })}
            options={[
              { value: "", label: "All" },
              { value: "web", label: "Customers (web)" },
              { value: "eval", label: "Organiser tests" },
            ]}
          />
          <Select
            label="Sort"
            value={view.sort}
            onChange={(e) => {
              const s = SORTS.find((x) => x.value === e.target.value)!;
              set({ sort: e.target.value as SortKey, order: s.order });
            }}
            options={SORTS.map((s) => ({ value: s.value, label: s.label }))}
          />
          <Checkbox label="SLA breached" checked={view.slaBreach} onChange={(e) => set({ slaBreach: e.target.checked })} />
        </div>
      </div>

      <div className="pane__body">
        {body === "stale" ? (
          <div className="pane__notice">
            <span role="status">The queue did not refresh. These are the last loaded rows. {error}</span>
            <button type="button" className="btn btn--secondary btn--sm" onClick={onRetry}>
              Try again
            </button>
          </div>
        ) : null}
        {body === "error" ? (
          <ErrorState title="The queue did not load." onRetry={onRetry}>
            {error}
          </ErrorState>
        ) : body === "loading" ? (
          <LoadingRows label="Loading the queue" />
        ) : items && items.length === 0 ? (
          <EmptyState
            title={isFiltered(view) ? "Nothing matches these filters." : "The queue is empty."}
            action={
              isFiltered(view) ? (
                <button type="button" className="linkish" onClick={() => onView({ ...DEFAULT_VIEW, sort: view.sort, order: view.order })}>
                  Clear filters
                </button>
              ) : undefined
            }
          >
            {isFiltered(view) ? "Conversations outside these filters are still being worked." : "New NDR conversations appear here as they start."}
          </EmptyState>
        ) : (
          <ol className="rows" ref={listRef} onKeyDown={onKeyDown} aria-label="Conversations" aria-busy={loading || undefined}>
            {items?.map((c) => (
              <InboxRow key={c.id} c={c} now={now} selected={c.id === selectedId} href={hrefFor(c.id)} />
            ))}
          </ol>
        )}
      </div>
      {page && (page.page > 1 || page.next_page != null) ? (
        <nav className="pager" aria-label="Queue pages">
          <button type="button" className="btn btn--quiet btn--sm" disabled={page.page <= 1} onClick={() => onView({ ...view, page: view.page - 1 })}>
            Previous
          </button>
          <span className="pager__where">Page {page.page}</span>
          <button type="button" className="btn btn--quiet btn--sm" disabled={page.next_page == null} onClick={() => onView({ ...view, page: page.next_page ?? view.page })}>
            Next
          </button>
        </nav>
      ) : null}
    </section>
  );
}
