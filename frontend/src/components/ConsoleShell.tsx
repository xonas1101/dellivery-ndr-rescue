"use client";

import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import { getApi } from "@/lib/api";
import { queueCounts } from "@/lib/filters";
import { formatTimeIST } from "@/lib/format";
import type { ConversationDetail, ConversationSummary, InboxFilters } from "@/lib/types";
import { AppHeader } from "./AppHeader";
import { InboxPane } from "./InboxPane";
import { ThreadPane } from "./ThreadPane";
import { TracePane } from "./TracePane";

const hrefFor = (id: string) => `/console/?c=${encodeURIComponent(id)}`;

/**
 * Three-pane console: queue, conversation, shipment + decision trace.
 * The selected conversation lives in `?c=<uuid>` (static export: no dynamic segments).
 * Conversation ids are uuid4, never PII; filters stay in memory.
 */
export function ConsoleShell() {
  const api = getApi();
  const params = useSearchParams();
  const selectedId = params.get("c");
  const now = api.now();

  const [filters, setFilters] = useState<InboxFilters>({});
  const [all, setAll] = useState<ConversationSummary[] | null>(null);
  const [items, setItems] = useState<ConversationSummary[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [listLoading, setListLoading] = useState(true);
  const [listNonce, setListNonce] = useState(0);

  const [detail, setDetail] = useState<ConversationDetail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailNonce, setDetailNonce] = useState(0);

  const [traceOpen, setTraceOpen] = useState(false);
  const [highlightId, setHighlightId] = useState<number | null>(null);

  // Unfiltered list for header counts and the brand filter options.
  useEffect(() => {
    let live = true;
    api.listConversations().then(
      (r) => live && setAll(r),
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [api, listNonce]);

  useEffect(() => {
    let live = true;
    setListLoading(true);
    setListError(null);
    api.listConversations(filters).then(
      (r) => {
        if (!live) return;
        setItems(r);
        setListLoading(false);
      },
      (e: unknown) => {
        if (!live) return;
        setListError(e instanceof Error ? e.message : "Unknown error.");
        setListLoading(false);
      },
    );
    return () => {
      live = false;
    };
  }, [api, filters, listNonce]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    let live = true;
    setDetailLoading(true);
    setDetailError(null);
    setHighlightId(null);
    api.getConversation(selectedId).then(
      (d) => {
        if (!live) return;
        setDetail(d);
        setDetailLoading(false);
        if (!d) setDetailError("No conversation has this id. It may belong to another deployment.");
      },
      (e: unknown) => {
        if (!live) return;
        setDetailError(e instanceof Error ? e.message : "Unknown error.");
        setDetailLoading(false);
      },
    );
    return () => {
      live = false;
    };
  }, [api, selectedId, detailNonce]);

  // Escape closes the trace drawer on narrow screens.
  useEffect(() => {
    if (!traceOpen) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setTraceOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [traceOpen]);

  const showMessage = useCallback((id: number) => {
    setHighlightId(id);
    setTraceOpen(false); // in drawer mode the message is underneath the drawer
    const el = document.getElementById(`m-${id}`);
    el?.scrollIntoView({ block: "center", behavior: "smooth" });
    el?.focus({ preventScroll: true });
  }, []);

  const counts = useMemo(() => (all ? queueCounts(all, now) : null), [all, now]);
  const brands = useMemo(() => [...new Set((all ?? []).map((c) => c.brand))].sort(), [all]);

  return (
    <div className="app" data-view={selectedId ? "thread" : "list"}>
      <a href="#thread" className="skip-link">
        Skip to conversation
      </a>
      <AppHeader current="console">
        {counts ? (
          <dl className="counts">
            <div className={counts.needsHuman ? "counts__item is-human" : "counts__item"}>
              <dt>Needs human</dt>
              <dd>{counts.needsHuman}</dd>
            </div>
            <div className={counts.breaching ? "counts__item is-breach" : "counts__item"}>
              <dt>SLA breached</dt>
              <dd>{counts.breaching}</dd>
            </div>
            <div className="counts__item">
              <dt>Awaiting yes</dt>
              <dd>{counts.awaitingYes}</dd>
            </div>
            <div className="counts__item">
              <dt>Open</dt>
              <dd>{counts.open}</dd>
            </div>
            <div className="counts__item counts__clock">
              <dt>IST</dt>
              <dd>
                <time dateTime={new Date(now).toISOString()}>{formatTimeIST(new Date(now).toISOString())}</time>
              </dd>
            </div>
          </dl>
        ) : null}
      </AppHeader>
      <p className="mockbar" role="note">
        Sample data. The console API (C6) is not connected yet; times are frozen at Tue 22 Dec, 15:40 IST.
      </p>
      <main className="panes">
        <InboxPane
          items={items}
          loading={listLoading}
          error={listError}
          onRetry={() => setListNonce((n) => n + 1)}
          filters={filters}
          onFilters={setFilters}
          brands={brands}
          selectedId={selectedId}
          now={now}
          hrefFor={hrefFor}
        />
        <ThreadPane
          detail={detail}
          loading={detailLoading}
          error={detailError}
          onRetry={() => setDetailNonce((n) => n + 1)}
          highlightId={highlightId}
          backHref="/console/"
          traceOpen={traceOpen}
          onToggleTrace={() => setTraceOpen((o) => !o)}
        />
        <TracePane detail={detail} open={traceOpen} onClose={() => setTraceOpen(false)} onShowMessage={showMessage} />
        {traceOpen ? <button type="button" className="scrim" aria-label="Close decision trace" onClick={() => setTraceOpen(false)} /> : null}
      </main>
    </div>
  );
}
