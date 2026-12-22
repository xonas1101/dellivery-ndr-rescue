"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { chatHref, consoleHref, getApi, getDemoApi, type ConsoleApi, type DemoApi } from "@/lib/api";
import { fetchAllMessages, fetchAllTimeline } from "@/lib/api/http";
import { LiveFeed, type LiveStatus } from "@/lib/api/live";
import {
  cooldownFrom,
  mergeMessages,
  phoneMessages,
  remindInitial,
  runRemind,
  secondsLeft,
  withoutWait,
  sendCustomerTurn,
  settlePending,
  type Cooldown,
  type PendingBubble,
  type RemindState,
} from "@/lib/demoChat";
import { applyToBundle, type Bundle } from "@/lib/liveApply";
import type { DemoConfig, Language, SlotOption } from "@/lib/types";
import { AppHeader } from "./AppHeader";
import { LiveBadge } from "./Badges";
import { CustomerPhone } from "./CustomerPhone";
import { DemoPanel, type CreateInput } from "./DemoPanel";
import { LoadingRows } from "./StateViews";
import { TraceBody } from "./TracePane";

const errText = (e: unknown) => (e instanceof Error ? e.message : "Unknown error.");
const REFRESH_AFTER_LIVE_MS = 1_200;

/**
 * Customer chat + demo panel (F-04, CONTRACTS C8). The conversation lives in `?c=<uuid>` (a
 * uuid, never PII). Messages and the trace are read through C6.4–C6.6 and followed through C7;
 * every action goes through the C8 demo routes.
 */
export function DemoView() {
  const [apis, setApis] = useState<{ api: ConsoleApi; demo: DemoApi } | null>(null);
  useEffect(() => setApis({ api: getApi(), demo: getDemoApi() }), []);
  if (!apis) {
    return (
      <div className="app app--page">
        <AppHeader current="chat" />
        <LoadingRows label="Loading the demo" />
      </div>
    );
  }
  return <Demo api={apis.api} demo={apis.demo} />;
}

function Demo({ api, demo }: { api: ConsoleApi; demo: DemoApi }) {
  const router = useRouter();
  const params = useSearchParams();
  const id = params.get("c");

  // One clock for countdowns; it ticks only while the server has asked us to wait.
  const [now, setNow] = useState(() => Date.now());

  // ---- Config and chaos (C8.1, C8.5) --------------------------------------------------------
  const [config, setConfig] = useState<DemoConfig | null>(null);
  const [configError, setConfigError] = useState<string | null>(null);
  const [chaosRate, setChaosRate] = useState<number | null>(null);
  const [chaosBusy, setChaosBusy] = useState(false);
  const [chaosError, setChaosError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    demo.getConfig().then(
      (c) => {
        if (!live) return;
        setConfig(c);
        setChaosRate(c.chaos.lost_response_rate);
        setConfigError(null);
      },
      (e: unknown) => live && setConfigError(errText(e)),
    );
    return () => {
      live = false;
    };
  }, [demo]);

  const onChaos = useCallback(
    async (rate: number) => {
      setChaosBusy(true);
      setChaosError(null);
      try {
        const r = await demo.setChaos(rate);
        setChaosRate(r.lost_response_rate);
      } catch (e) {
        setChaosError(errText(e));
        // Show what the server has, not what was asked for.
        demo.getChaos().then((r) => setChaosRate(r.lost_response_rate), () => undefined);
      } finally {
        setChaosBusy(false);
      }
    },
    [demo],
  );

  // ---- Create (C8.2) ------------------------------------------------------------------------
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [createCooldown, setCreateCooldown] = useState<Cooldown | null>(null);

  const onCreate = useCallback(
    async (input: CreateInput) => {
      setCreating(true);
      setCreateError(null);
      try {
        const res = await demo.createNdr({
          reason_code: input.reason_code,
          language: input.language,
          ...(input.customer_name.trim() ? { customer_name: input.customer_name.trim() } : {}),
        });
        // The interval starts now on the server; show it rather than letting the next click 429.
        if (config) setCreateCooldown({ until: Date.now() + config.min_interval_s * 1000, code: "min_interval" });
        router.replace(chatHref(res.conversation_id, api.mode), { scroll: false });
      } catch (e) {
        setCreateError(errText(e));
        setCreateCooldown(cooldownFrom(e, Date.now()));
      } finally {
        setCreating(false);
      }
    },
    [demo, api.mode, router, config],
  );

  // ---- The open conversation (C6.4–C6.6, C8.4, C7) ------------------------------------------
  const [bundle, setBundle] = useState<Bundle | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [options, setOptions] = useState<SlotOption[]>([]);
  const [pending, setPending] = useState<PendingBubble[]>([]);
  const [turnBusy, setTurnBusy] = useState(false);
  const [turnError, setTurnError] = useState<string | null>(null);
  const [turnCooldown, setTurnCooldown] = useState<Cooldown | null>(null);
  const [remind, setRemind] = useState<RemindState>({ kind: "idle" });
  const [live, setLive] = useState<LiveStatus>({ mode: "off", error: false });
  const [cursor, setCursor] = useState<string | null>(null);
  const idRef = useRef(id);
  idRef.current = id;

  const refresh = useCallback(
    async (cid: string, opts: { slots?: boolean } = {}) => {
      const [detail, msgs, tl] = await Promise.all([api.getConversation(cid), fetchAllMessages(api, cid), fetchAllTimeline(api, cid)]);
      if (idRef.current !== cid) return;
      setBundle((prev) => ({
        detail,
        messages: mergeMessages(prev?.detail.id === cid ? prev.messages : [], msgs.items),
        timeline: tl.items,
      }));
      setCursor((c) => c ?? msgs.cursor);
      if (opts.slots) {
        demo.getSlotOptions(cid).then(
          (r) => idRef.current === cid && setOptions(r.options),
          () => idRef.current === cid && setOptions([]),
        );
      }
      return detail;
    },
    [api, demo],
  );

  useEffect(() => {
    setBundle(null);
    setLoadError(null);
    setOptions([]);
    setPending([]);
    setTurnError(null);
    setTurnCooldown(null);
    setCursor(null);
    setRemind({ kind: "idle" });
    if (!id) return;
    refresh(id, { slots: true }).then(
      (d) => d && setRemind(remindInitial(d.reminder_sent_at)),
      (e: unknown) => idRef.current === id && setLoadError(errText(e)),
    );
  }, [id, refresh]);

  // Pending bubbles go as soon as the stored copy is in.
  useEffect(() => {
    if (bundle) setPending((p) => settlePending(p, bundle.messages));
  }, [bundle]);

  // C7 feed for this conversation (http only; the mock has no stream).
  const refreshTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    if (!id || !cursor) return;
    const feed = new LiveFeed({
      api,
      conversationId: id,
      cursor,
      onStatus: setLive,
      onEvent: (e) => {
        setBundle((b) => (b && b.detail.id === id ? applyToBundle(b, e) : b));
        if (e.event === "timeline" || e.event === "conversation") {
          if (refreshTimer.current) return;
          refreshTimer.current = setTimeout(() => {
            refreshTimer.current = null;
            void refresh(id).catch(() => undefined);
          }, REFRESH_AFTER_LIVE_MS);
        }
      },
    });
    feed.start();
    return () => {
      feed.stop();
      if (refreshTimer.current) clearTimeout(refreshTimer.current);
      refreshTimer.current = null;
    };
  }, [api, id, cursor, refresh]);

  // ---- The one send path (chips, typed text; F-06 voice reuses it) --------------------------
  const localSeq = useRef(0);
  const send = useCallback(
    async (text: string): Promise<boolean> => {
      if (!id || turnBusy || secondsLeft(turnCooldown, Date.now()) > 0) return false;
      const afterId = Math.max(0, ...(bundle?.messages.map((m) => m.id) ?? [0]));
      const localId = ++localSeq.current;
      setPending((p) => [...p.filter((x) => x.status !== "failed"), { localId, text, afterId, status: "sending" }]);
      setTurnBusy(true);
      setTurnError(null);
      const res = await sendCustomerTurn(demo, id, text);
      setTurnBusy(false);
      if (res.kind === "empty") {
        setPending((p) => p.filter((x) => x.localId !== localId));
        return false;
      }
      if (res.kind === "error") {
        setPending((p) => p.map((x) => (x.localId === localId ? { ...x, status: "failed" } : x)));
        setTurnError(res.error.message);
        setTurnCooldown(cooldownFrom(res.error, Date.now()));
        return false;
      }
      setBundle((b) => (b && b.detail.id === id ? { ...b, messages: mergeMessages(b.messages, res.messages) } : b));
      await refresh(id, { slots: true }).catch(() => undefined);
      return true;
    },
    [id, turnBusy, turnCooldown, bundle, demo, refresh],
  );

  // ---- Non-responder follow-up (C8.6) -------------------------------------------------------
  const onRemind = useCallback(async () => {
    if (!id) return;
    setRemind({ kind: "sending" });
    const run = await runRemind(demo, id, () => Date.now());
    setRemind(run.state);
    if (run.messages.length) setBundle((b) => (b && b.detail.id === id ? { ...b, messages: mergeMessages(b.messages, run.messages) } : b));
    await refresh(id).catch(() => undefined);
  }, [demo, id, refresh]);

  // ---- Countdown clock ----------------------------------------------------------------------
  const remindCooldown = remind.kind === "retry" ? remind.cooldown : null;
  const waiting = [createCooldown, turnCooldown, remindCooldown].some((c) => c && c.until > now);
  useEffect(() => {
    setNow(Date.now());
  }, [createCooldown, turnCooldown, remindCooldown]);
  useEffect(() => {
    if (!waiting) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [waiting]);

  const detail = bundle?.detail ?? null;
  const language: Language = detail?.language ?? "en";
  const closed = detail ? detail.state === "RESOLVED" || detail.state === "CLOSED" : true;
  const turnWait = secondsLeft(turnCooldown, now);
  const canSend = !!detail && !turnBusy && turnWait === 0 && detail.state !== "CLOSED";
  const blockedNote = !detail
    ? null
    : turnWait > 0
      ? `${withoutWait(turnError) ?? "The server asked us to wait."} Sending opens in ${turnWait} s.`
      : turnError
        ? turnError
        : detail.agent_paused
          ? `${detail.taken_over_by ?? "The desk"} holds this conversation. The agent will not reply; desk messages arrive here.`
          : detail.state === "CLOSED"
            ? "This conversation is closed."
            : null;

  const empty = !id
    ? "No conversation yet. Create a sandbox NDR in the panel to start."
    : loadError
      ? loadError
      : !detail
        ? "Loading the conversation…"
        : undefined;

  return (
    <div className="app app--page">
      <AppHeader current="chat">{id && api.mode === "http" ? <LiveBadge status={live} /> : null}</AppHeader>
      <main className="demo">
        <DemoPanel
          mode={api.mode}
          config={config}
          configError={configError}
          now={now}
          creating={creating}
          createCooldown={createCooldown}
          createError={createError}
          onCreate={onCreate}
          chaosRate={chaosRate}
          chaosBusy={chaosBusy}
          chaosError={chaosError}
          onChaos={onChaos}
          hasConversation={!!detail}
          awb={detail?.awb ?? null}
          consoleLink={id ? consoleHref(id, api.mode) : null}
          control={detail ? { paused: detail.agent_paused, by: detail.taken_over_by, state: detail.state } : null}
          remind={remind}
          onRemind={onRemind}
          turnCooldown={turnCooldown}
        />
        <div className="demo__phone">
          <CustomerPhone
            language={language}
            messages={bundle ? phoneMessages(bundle.messages) : []}
            pending={pending}
            options={closed ? [] : options}
            canSend={canSend}
            blockedNote={blockedNote}
            onSend={send}
            empty={empty}
          />
        </div>
        <section className="demo__trace" aria-labelledby="demo-trace-title">
          <h2 id="demo-trace-title" className="demo__traceh">
            Shipment and decision trace
          </h2>
          {bundle ? (
            <TraceBody
              bundle={bundle}
              hrefFor={(cid) => consoleHref(cid, api.mode)}
              onShowMessage={(mid) => document.getElementById(`pm-${mid}`)?.scrollIntoView({ block: "center", behavior: "smooth" })}
            />
          ) : (
            <p className="pane__placeholder">The trace of the open conversation appears here: NDR, messages, confirm-back and every write-back.</p>
          )}
        </section>
      </main>
    </div>
  );
}
