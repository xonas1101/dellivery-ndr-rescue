"use client";

import { useCallback, useEffect, useState } from "react";
import { getApi, type ConsoleApi } from "@/lib/api";
import { formatDateTimeIST, formatTimeIST } from "@/lib/format";
import { formatPct, funnelSteps, targetRows, type TargetRow, type TargetStatus } from "@/lib/metrics";
import { OUTCOME_LABEL } from "@/lib/sla";
import type { Channel, MetricsResponse, Outcome } from "@/lib/types";
import { AppHeader } from "./AppHeader";
import { Button } from "./Button";
import { Icon } from "./Icon";
import { ErrorState, LoadingRows } from "./StateViews";
import { TmsHealthPanel } from "./TmsHealthPanel";

const REFRESH_MS = 30_000;

const STATUS: Record<TargetStatus, { word: string; tone: string }> = {
  met: { word: "On target", tone: "done" },
  missed: { word: "Off target", tone: "breach" },
  unmeasured: { word: "Not measured", tone: "quiet" },
};

const CHANNELS: { value: Channel | ""; label: string }[] = [
  { value: "", label: "All" },
  { value: "web", label: "Customer chats" },
  { value: "eval", label: "Organiser tests" },
];

/** Pilot scorecard (targets vs actuals), funnel, outcomes and write-back integrity (C6.8). */
export function MetricsView() {
  const [api, setApi] = useState<ConsoleApi | null>(null);
  useEffect(() => setApi(getApi()), []);
  return (
    <div className="app app--page">
      <AppHeader current="metrics" />
      {api?.mode === "mock" ? (
        <p className="mockbar" role="note">
          Sample data: the CONTRACTS C6.8 and C6.9 example responses.
        </p>
      ) : null}
      {api ? <Metrics api={api} /> : <LoadingRows label="Loading metrics" />}
    </div>
  );
}

function Metrics({ api }: { api: ConsoleApi }) {
  const [channel, setChannel] = useState<Channel | "">("");
  const [data, setData] = useState<MetricsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [nonce, setNonce] = useState(0);
  const [readAt, setReadAt] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    setLoading(true);
    api.getMetrics(channel ? { channel } : {}).then(
      (r) => {
        if (!live) return;
        setData(r);
        setError(null);
        setLoading(false);
        setReadAt(new Date(api.now()).toISOString());
      },
      (e: unknown) => {
        if (!live) return;
        setError(e instanceof Error ? e.message : "Unknown error.");
        setLoading(false);
      },
    );
    return () => {
      live = false;
    };
  }, [api, channel, nonce]);

  useEffect(() => {
    if (api.mode === "mock") return;
    const t = setInterval(() => setNonce((n) => n + 1), REFRESH_MS);
    return () => clearInterval(t);
  }, [api]);

  const refresh = useCallback(() => setNonce((n) => n + 1), []);

  return (
    <main className="metrics" aria-busy={loading || undefined}>
      <div className="metrics__bar">
        <h1 className="metrics__title">Pilot metrics</h1>
        <fieldset className="segmented" aria-label="Conversations counted">
          {CHANNELS.map((c) => (
            <label key={c.value || "all"} className={`segmented__item ${channel === c.value ? "is-on" : ""}`}>
              <input type="radio" name="metrics-channel" className="sr-only" checked={channel === c.value} onChange={() => setChannel(c.value)} />
              {c.label}
            </label>
          ))}
        </fieldset>
        <span className="metrics__stamp">
          {readAt ? (
            <>
              Read at <time dateTime={readAt}>{formatTimeIST(readAt)}</time> IST{api.mode === "http" ? ", refreshes every 30 s" : ""}
            </>
          ) : null}
        </span>
        <Button variant="quiet" size="sm" onClick={refresh} disabled={loading}>
          <Icon name="retry" /> Refresh
        </Button>
      </div>

      {error && !data ? (
        <ErrorState title="Metrics did not load." onRetry={refresh}>
          {error}
        </ErrorState>
      ) : !data ? (
        <LoadingRows label="Loading metrics" />
      ) : (
        <>
          {error ? (
            <p className="metrics__stale" role="alert">
              The last refresh failed ({error}). Showing the previous read.
            </p>
          ) : null}
          <div className="metrics__grid">
            <Scorecard rows={targetRows(data)} />
            <div className="metrics__side">
              <Funnel data={data} />
              <Outcomes data={data} />
            </div>
          </div>
          <Assumptions data={data} />
        </>
      )}
      <TmsHealthPanel api={api} />
    </main>
  );
}

function Scorecard({ rows }: { rows: TargetRow[] }) {
  return (
    <section className="mcard" aria-labelledby="score-title">
      <h2 id="score-title" className="mcard__title">
        Targets for the 4-week pilot
      </h2>
      <table className="score">
        <thead>
          <tr>
            <th scope="col">Measure</th>
            <th scope="col" className="num">
              Target
            </th>
            <th scope="col" className="num">
              Now
            </th>
            <th scope="col">Status</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const st = STATUS[r.status];
            return (
              <tr key={r.key} className={`score__row score__row--${r.status}`}>
                <th scope="row">
                  <span className="score__label">{r.label}</span>
                  {r.bar ? <Bullet bar={r.bar} label={`${r.actual} against a target of ${r.target}`} /> : null}
                  <span className="score__note">{r.note}</span>
                </th>
                <td className="num score__target">{r.target}</td>
                <td className="num score__actual">{r.actual}</td>
                <td>
                  <span className={`status status--${st.tone}`}>
                    <span className={`glyph glyph--${st.tone === "breach" ? "human" : st.tone}`} aria-hidden="true" />
                    {st.word}
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

/** Actual as a thin bar, target as a tick, on one scale. Values are in the row's text too. */
function Bullet({ bar, label }: { bar: NonNullable<TargetRow["bar"]>; label: string }) {
  return (
    <span className="bullet" role="img" aria-label={label} title={label}>
      <span className="bullet__fill" style={{ width: `${(bar.actual * 100).toFixed(1)}%` }} />
      <span className="bullet__target" style={{ left: `${(bar.target * 100).toFixed(1)}%` }} />
    </span>
  );
}

function Funnel({ data }: { data: MetricsResponse }) {
  const steps = funnelSteps(data);
  return (
    <section className="mcard" aria-labelledby="funnel-title">
      <h2 id="funnel-title" className="mcard__title">
        From NDR to rescue
      </h2>
      <table className="funnel">
        <thead className="sr-only">
          <tr>
            <th scope="col">Step</th>
            <th scope="col">Count</th>
            <th scope="col">Share of the step before</th>
          </tr>
        </thead>
        <tbody>
          {steps.map((s) => (
            <tr key={s.key} title={`${s.label}: ${s.value}${s.ofPrev != null ? `, ${formatPct(s.ofPrev)} of the step before` : ""}`}>
              <th scope="row" className="funnel__label">
                {s.label}
                <span className="funnel__track" aria-hidden="true">
                  <span className="funnel__fill" style={{ width: `${(s.ofTop * 100).toFixed(1)}%` }} />
                </span>
              </th>
              <td className="num funnel__value">{s.value.toLocaleString("en-IN")}</td>
              <td className="num funnel__share">{s.ofPrev != null ? formatPct(s.ofPrev) : ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="mcard__foot">
        Percentages are the share of the step before. Reply rate {data.reply_rate != null ? formatPct(data.reply_rate) : "–"} of contacted. Rescued: a re-attempt, address fix or prepaid switch written to the TMS.
      </p>
    </section>
  );
}

function Outcomes({ data }: { data: MetricsResponse }) {
  const outcomes = Object.entries(data.outcomes).filter(([, n]) => n > 0);
  const ops = Object.entries(data.writeback.ops);
  const reasons = Object.entries(data.handoff_reasons).sort((a, b) => b[1] - a[1]);
  return (
    <section className="mcard" aria-labelledby="outcomes-title">
      <h2 id="outcomes-title" className="mcard__title">
        Outcomes and write-backs
      </h2>
      <div className="mlists">
        <dl className="mlist">
          {outcomes.map(([k, n]) => (
            <div key={k}>
              <dt>{k === "none" ? "In progress" : (OUTCOME_LABEL[k as Outcome] ?? k.replace(/_/g, " "))}</dt>
              <dd>{n}</dd>
            </div>
          ))}
        </dl>
        <dl className="mlist">
          {ops.map(([k, n]) => (
            <div key={k}>
              <dt>Write-backs {k === "succeeded" ? "written" : k}</dt>
              <dd>{n}</dd>
            </div>
          ))}
          <div>
            <dt>Handed to the desk</dt>
            <dd>{data.handoffs}</dd>
          </div>
          {reasons.map(([k, n]) => (
            <div key={k} className="mlist__sub">
              <dt>{k.replace(/_/g, " ")}</dt>
              <dd>{n}</dd>
            </div>
          ))}
        </dl>
      </div>
    </section>
  );
}

function Assumptions({ data }: { data: MetricsResponse }) {
  const w = data.window;
  return (
    <footer className="metrics__foot">
      <p>
        Window: {w.since ? `from ${formatDateTimeIST(w.since)} IST` : "all time"} {w.until ? `to ${formatDateTimeIST(w.until)} IST` : ""}
        {w.channel ? `, ${w.channel} only` : ""}. RTO cost assumed ₹{String(data.assumptions.rto_cost_inr ?? "–")} per return; messaging ₹
        {String(data.assumptions.message_cost_inr ?? "–")} per agent message.
      </p>
      <p>No RTO reduction or money saved is claimed: those need the TMS final status per AWB.</p>
    </footer>
  );
}
