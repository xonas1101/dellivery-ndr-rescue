"use client";

import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { consoleHref, getApi, type ConsoleApi } from "@/lib/api";
import { fetchAllMessages, fetchAllTimeline } from "@/lib/api/http";
import { LiveFeed, type LiveStatus } from "@/lib/api/live";
import { formatTimeIST } from "@/lib/format";
import { DEFAULT_VIEW, toQuery, type InboxView } from "@/lib/inbox";
import { applyToBundle, applyToPage, needsDetailRefresh, type Bundle } from "@/lib/liveApply";
import {
  INITIAL_DESK,
  addSentMessage,
  applyControl,
  confirmCopy,
  deskReducer,
  deskView,
  describeDeskError,
  applyRead,
  createReadOrder,
  mergeRefresh,
  type DeskAction,
} from "@/lib/desk";
import type { InboxPage } from "@/lib/types";
import { ConfirmDialog } from "./ConfirmDialog";
import { DeskPanel } from "./DeskPanel";
import { AppHeader } from "./AppHeader";
import { LiveBadge } from "./Badges";
import { InboxPane } from "./InboxPane";
import { ThreadPane } from "./ThreadPane";
import { LoadingRows } from "./StateViews";
import { TracePane } from "./TracePane";

const errText = (e: unknown) => (e instanceof Error ? e.message : "Unknown error.");
const LIST_REFRESH_MS = 2_500;
const DETAIL_REFRESH_MS = 1_500;

/**
 * Three-pane console: queue, conversation, shipment + decision trace.
 * The selected conversation lives in `?c=<uuid>` (static export: no dynamic segments).
 * Conversation ids are uuid4, never PII; filters stay in memory, never in the URL.
 * Live updates: one C7 feed for the queue, one for the open conversation.
 */
export function ConsoleShell() {
  // The client is picked in the browser only (it reads ?mock=1 from location), after mount,
  // so a server render in `next dev` and the first client render agree.
  const [api, setApi] = useState<ConsoleApi | null>(null);
  useEffect(() => setApi(getApi()), []);
  if (!api) return <LoadingRows label="Loading the console" />;
  return <Console api={api} />;
}

function Console({ api }: { api: ConsoleApi }) {
  const params = useSearchParams();
  const selectedId = params.get("c");
  const hrefFor = useCallback((id: string) => consoleHref(id, api.mode), [api.mode]);

  const [now, setNow] = useState(() => api.now());
  useEffect(() => {
    if (api.mode === "mock") return;
    const t = setInterval(() => setNow(api.now()), 30_000);
    return () => clearInterval(t);
  }, [api]);

  // ---- Queue ---------------------------------------------------------------------------------
  const [view, setView] = useState<InboxView>(DEFAULT_VIEW);
  const [page, setPage] = useState<InboxPage | null>(null);
  const [pageView, setPageView] = useState<InboxView | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [listLoading, setListLoading] = useState(true);
  const [listNonce, setListNonce] = useState(0);
  const [brands, setBrands] = useState<string[]>([]);
  const [inboxLive, setInboxLive] = useState<LiveStatus>({ mode: "off", error: false });

  useEffect(() => {
    let live = true;
    setListLoading(true);
    api.listConversations(toQuery(view)).then(
      (r) => {
        if (!live) return;
        setPage(r);
        setPageView(view);
        setListError(null);
        setListLoading(false);
        setBrands((prev) => {
          const next = new Set(prev);
          for (const c of r.items) next.add(c.brand);
          return next.size === prev.length ? prev : [...next].sort();
        });
      },
      (e: unknown) => {
        if (!live) return;
        setListError(errText(e));
        setListLoading(false);
      },
    );
    return () => {
      live = false;
    };
  }, [api, view, listNonce]);

  // Debounced refetch after live changes: counts, sort position and filter membership are the server's.
  const listTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const scheduleListRefresh = useCallback(() => {
    if (listTimer.current) return;
    listTimer.current = setTimeout(() => {
      listTimer.current = null;
      setListNonce((n) => n + 1);
    }, LIST_REFRESH_MS);
  }, []);
  useEffect(() => () => void (listTimer.current && clearTimeout(listTimer.current)), []);

  // One queue feed for the session, started from the first list cursor. Later list reads do
  // not restart it: the feed carries its own cursor forward.
  const pageRef = useRef<InboxPage | null>(null);
  pageRef.current = page;
  const hasPage = page != null;
  useEffect(() => {
    const first = pageRef.current;
    if (!hasPage || !first) return;
    const feed = new LiveFeed({
      api,
      cursor: first.cursor,
      onStatus: setInboxLive,
      onEvent: (e) => {
        if (e.event !== "conversation") return;
        setPage((p) => (p ? applyToPage(p, e.data).page : p));
        scheduleListRefresh();
      },
    });
    feed.start();
    return () => feed.stop();
  }, [api, hasPage, scheduleListRefresh]);

  // ---- Open conversation ---------------------------------------------------------------------
  const [bundle, setBundle] = useState<Bundle | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailNonce, setDetailNonce] = useState(0);
  const [detailLive, setDetailLive] = useState<LiveStatus>({ mode: "off", error: false });
  const [traceOpen, setTraceOpen] = useState(false);
  const [highlightId, setHighlightId] = useState<number | null>(null);
  // Reads of the open conversation overlap (load, write-back events, desk actions): an older
  // answer that lands last must not undo a newer one.
  const [reads] = useState(createReadOrder);
  const bundleRef = useRef<Bundle | null>(null);
  bundleRef.current = bundle;

  useEffect(() => {
    if (!selectedId) {
      setBundle(null);
      setDetailError(null);
      return;
    }
    let live = true;
    setDetailLoading(true);
    setDetailError(null);
    setHighlightId(null);
    setBundle((b) => (b && b.detail.id === selectedId ? b : null));
    const seq = reads.begin();
    Promise.all([api.getConversation(selectedId), fetchAllMessages(api, selectedId), fetchAllTimeline(api, selectedId)]).then(
      ([detail, m, t]) => {
        if (!live) return;
        const outdated = reads.land(seq);
        setBundle((cur) => mergeRefresh(cur, { detail, messages: m.items, timeline: t.items }, outdated));
        setDetailLoading(false);
      },
      (e: unknown) => {
        if (!live) return;
        setDetailError(errText(e));
        setDetailLoading(false);
      },
    );
    return () => {
      live = false;
    };
  }, [api, reads, selectedId, detailNonce]);

  // A quiet re-read of the detail only (ops list, shipment) after write-back events.
  const detailTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const refreshDetail = useCallback(
    (id: string) => {
      if (detailTimer.current) return;
      detailTimer.current = setTimeout(() => {
        detailTimer.current = null;
        const seq = reads.begin();
        api.getConversation(id).then(
          (detail) => {
            if (bundleRef.current?.detail.id !== id) return;
            const outdated = reads.land(seq);
            setBundle((cur) => applyRead(cur, { detail }, outdated));
          },
          () => undefined,
        );
      }, DETAIL_REFRESH_MS);
    },
    [api, reads],
  );
  useEffect(() => () => void (detailTimer.current && clearTimeout(detailTimer.current)), []);

  // One feed per open conversation, from the detail's cursor (C6.1). Rows already loaded are
  // primed into the dedupe set, so the stream's look-back re-sends are dropped.
  const bundleId = bundle?.detail.id ?? null;
  useEffect(() => {
    const b = bundleRef.current;
    if (!bundleId || !b || b.detail.id !== bundleId) return;
    const feed = new LiveFeed({
      api,
      conversationId: bundleId,
      cursor: b.detail.cursor,
      onStatus: setDetailLive,
      onEvent: (e) => {
        setBundle((cur) => (cur && cur.detail.id === bundleId ? applyToBundle(cur, e) : cur));
        if (needsDetailRefresh(e)) refreshDetail(bundleId);
      },
    });
    feed.deduper.prime("message", b.messages.map((m) => m.id));
    feed.deduper.prime("timeline", b.timeline.map((t) => t.id));
    feed.start();
    return () => {
      feed.stop();
      setDetailLive({ mode: "off", error: false });
    };
  }, [api, bundleId, refreshDetail]);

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

  // ---- Desk actions: takeover, hand-back, ops send (F-03) ----------------------------------
  const [desk, dispatch] = useReducer(deskReducer, INITIAL_DESK);
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  const actionRef = useRef<HTMLButtonElement | null>(null);
  useEffect(() => dispatch({ type: "switch", conversationId: selectedId }), [selectedId]);

  // After every action (and every error that says the row changed) the open conversation is
  // re-read from the server and merged with what the stream delivered meanwhile.
  const reconcile = useCallback(
    (id: string) => {
      const seq = reads.begin();
      Promise.all([api.getConversation(id), fetchAllMessages(api, id), fetchAllTimeline(api, id)]).then(
        ([detail, m, t]) => {
          if (bundleRef.current?.detail.id !== id) return;
          const outdated = reads.land(seq);
          setBundle((cur) => applyRead(cur, { detail, messages: m.items, timeline: t.items }, outdated));
        },
        () => undefined,
      );
      scheduleListRefresh();
    },
    [api, reads, scheduleListRefresh],
  );

  const runDesk = useCallback(
    async (action: DeskAction, text?: string): Promise<boolean> => {
      const id = bundleRef.current?.detail.id;
      if (!id) return false;
      dispatch({ type: "start", conversationId: id, action });
      try {
        if (action === "send") {
          const r = await api.sendOpsMessage(id, text ?? "");
          setBundle((cur) => (cur && cur.detail.id === id ? addSentMessage(cur, r.message) : cur));
          dispatch({ type: "send_ok", conversationId: id, message: r.message, delivered: r.delivered, warnings: r.warnings });
          reconcile(id);
          return true;
        }
        const r = action === "takeover" ? await api.takeover(id) : await api.handBack(id);
        if (bundleRef.current?.detail.id === id) reads.supersede();
        setBundle((cur) => (cur && cur.detail.id === id ? { ...cur, detail: applyControl(cur.detail, r) } : cur));
        dispatch({ type: "control_ok", conversationId: id, action, response: r });
        reconcile(id);
        // Keyboard flow: land in the composer after taking over, on the button after handing back.
        // Not when another conversation was opened meanwhile: that would focus its controls.
        requestAnimationFrame(() => {
          if (bundleRef.current?.detail.id === id) (action === "takeover" ? composerRef.current : actionRef.current)?.focus();
        });
        return false;
      } catch (e) {
        const info = describeDeskError(action, e);
        dispatch({ type: "fail", conversationId: id, action, info, now: Date.now() });
        if (info.reload) reconcile(id);
        return false;
      }
    },
    [api, reads, reconcile],
  );

  const dview = bundle ? deskView(bundle.detail, desk.deskUser, desk.notMe) : null;
  const confirm = desk.confirming && bundle ? confirmCopy(desk.confirming, bundle.detail.awb) : null;

  // The header shows the worse of the two feeds.
  const liveStatus = useMemo<LiveStatus>(() => {
    const rank = (s: LiveStatus) => (s.error ? 5 : { polling: 4, reconnecting: 3, connecting: 2, live: 1, off: 0 }[s.mode]);
    if (detailLive.mode === "off") return inboxLive;
    return rank(detailLive) > rank(inboxLive) ? detailLive : inboxLive;
  }, [inboxLive, detailLive]);

  const counts = page?.counts;
  const nowIso = new Date(now).toISOString();

  return (
    <div className="app" data-view={selectedId ? "thread" : "list"}>
      <a href="#thread" className="skip-link">
        Skip to conversation
      </a>
      <AppHeader current="console">
        <dl className="counts">
          {counts ? (
            <>
              <div className={counts.needs_human ? "counts__item is-human" : "counts__item"}>
                <dt>Needs human</dt>
                <dd>{counts.needs_human}</dd>
              </div>
              <div className={counts.sla_breached ? "counts__item is-breach" : "counts__item"}>
                <dt>SLA breached</dt>
                <dd>{counts.sla_breached}</dd>
              </div>
              <div className="counts__item">
                <dt>Taken over</dt>
                <dd>{counts.taken_over}</dd>
              </div>
              <div className="counts__item">
                <dt>Open</dt>
                <dd>{counts.open}</dd>
              </div>
            </>
          ) : null}
          <div className="counts__item counts__clock">
            <dt>IST</dt>
            <dd>
              <time dateTime={nowIso}>{formatTimeIST(nowIso)}</time>
            </dd>
          </div>
        </dl>
        {api.mode === "http" ? <LiveBadge status={liveStatus} /> : null}
      </AppHeader>
      {api.mode === "mock" ? (
        <p className="mockbar" role="note">
          Sample data. Takeover, replies and hand-back are simulated in this tab only and reset on reload. Times are frozen at Tue 22 Dec, 15:40 IST. Remove <span className="ident">mock=1</span> from the address to use the live console.
        </p>
      ) : null}
      <main className="panes">
        <InboxPane
          page={page}
          pageView={pageView}
          loading={listLoading}
          error={listError}
          onRetry={() => setListNonce((n) => n + 1)}
          view={view}
          onView={setView}
          brands={brands}
          selectedId={selectedId}
          now={now}
          hrefFor={hrefFor}
        />
        <ThreadPane
          bundle={bundle}
          loading={detailLoading}
          error={detailError}
          onRetry={() => setDetailNonce((n) => n + 1)}
          highlightId={highlightId}
          backHref={consoleHref(null, api.mode)}
          traceOpen={traceOpen}
          onToggleTrace={() => setTraceOpen((o) => !o)}
          desk={
            dview ? (
              <DeskPanel
                key={bundle?.detail.id}
                view={dview}
                desk={desk}
                onAsk={(action) => dispatch({ type: "ask", action })}
                onSend={(text) => runDesk("send", text)}
                onRetry={() => desk.error && void runDesk(desk.error.action)}
                onDismiss={() => dispatch({ type: "dismiss" })}
                composerRef={composerRef}
                actionRef={actionRef}
              />
            ) : null
          }
        />
        <TracePane bundle={bundle} open={traceOpen} onClose={() => setTraceOpen(false)} onShowMessage={showMessage} hrefFor={hrefFor} />
        {traceOpen ? <button type="button" className="scrim" aria-label="Close decision trace" onClick={() => setTraceOpen(false)} /> : null}
      </main>
      <ConfirmDialog
        open={!!confirm}
        title={confirm?.title ?? ""}
        body={confirm?.body ?? ""}
        confirmLabel={confirm?.confirm ?? ""}
        tone={desk.confirming === "hand_back" ? "secondary" : "ops"}
        onCancel={() => dispatch({ type: "cancel" })}
        onConfirm={() => desk.confirming && void runDesk(desk.confirming)}
      />
    </div>
  );
}
