"use client";

import { useEffect, useRef, useState } from "react";
import type { ConsoleApi } from "@/lib/api";
import { formatDateTimeIST, formatTimeIST } from "@/lib/format";
import { KEY_ROLE_LABEL, TMS_HEALTH_POLL_MS, createVisiblePoller, lastFailedRequest, pausedUntil, type Poller } from "@/lib/tmsHealth";
import type { TmsHealthResponse, TmsHealthTenant } from "@/lib/types";
import { Button } from "./Button";
import { Icon } from "./Icon";
import { ErrorState, LoadingRows } from "./StateViews";

/** Requests from this server to the TMS, per key (C6.9). Loads and fails apart from the pilot metrics. */
export function TmsHealthPanel({ api }: { api: ConsoleApi }) {
  const [data, setData] = useState<TmsHealthResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const poller = useRef<Poller | null>(null);

  useEffect(() => {
    const p = createVisiblePoller({
      load: () => api.getTmsHealth(),
      onData: (r) => {
        setData(r);
        setError(null);
      },
      onError: (e) => setError(e instanceof Error ? e.message : "Unknown error."),
      everyMs: api.mode === "http" ? TMS_HEALTH_POLL_MS : null,
      doc: document,
    });
    poller.current = p;
    p.start();
    return () => p.stop();
  }, [api]);

  const refresh = () => poller.current?.refresh();

  return (
    <section className="mcard tms" aria-labelledby="tms-title">
      <div className="tms__bar">
        <h2 id="tms-title" className="mcard__title">
          TMS requests from this server
        </h2>
        {data ? (
          <span className="metrics__stamp">
            Read at <time dateTime={data.generated_at}>{formatTimeIST(data.generated_at)}</time> IST
            {api.mode === "http" ? `, refreshes every ${TMS_HEALTH_POLL_MS / 1000} s` : ""}
          </span>
        ) : null}
        {data ? (
          <Button variant="quiet" size="sm" onClick={refresh} aria-label="Refresh TMS requests">
            <Icon name="retry" /> Refresh
          </Button>
        ) : null}
      </div>
      {data ? (
        <>
          {error ? (
            <p className="metrics__stale" role="alert">
              The last refresh failed ({error}). Showing the previous read. This is about our own server, not the TMS.
            </p>
          ) : null}
          <TmsHealthTable data={data} />
        </>
      ) : error ? (
        <ErrorState title="TMS request counts did not load." onRetry={refresh}>
          {error} This is about our own server and says nothing about the TMS.
        </ErrorState>
      ) : (
        <LoadingRows rows={2} label="Loading TMS request counts" />
      )}
    </section>
  );
}

const n = (v: number) => v.toLocaleString("en-IN");

export function TmsHealthTable({ data }: { data: TmsHealthResponse }) {
  return (
    <>
      {data.tenants.length === 0 ? (
        <p className="tms__empty">No TMS request since the server started, so there is nothing to report yet.</p>
      ) : (
        <table className="tms__table" role="table">
          <thead role="rowgroup">
            <tr role="row">
              <th scope="col" role="columnheader">TMS key</th>
              <th scope="col" role="columnheader" className="num" title="Every retry included">Requests</th>
              <th scope="col" role="columnheader" className="num" title="Requests repeated after a lost, 408, 429 or 5xx answer">Retries</th>
              <th scope="col" role="columnheader" className="num" title="Rate-limited answers">429</th>
              <th scope="col" role="columnheader" className="num" title="Server-error answers">5xx</th>
              <th scope="col" role="columnheader" className="num" title="Timeouts and dropped connections">Network</th>
              <th scope="col" role="columnheader">Last failed request</th>
              <th scope="col" role="columnheader">Our own limit, per 60 s</th>
            </tr>
          </thead>
          <tbody role="rowgroup">
            {data.tenants.map((t) => (
              <TenantRow key={t.tenant} t={t} generatedAt={data.generated_at} />
            ))}
          </tbody>
        </table>
      )}
      <p className="mcard__foot">
        Counted since {formatDateTimeIST(data.since)} IST, when this server process started. A restart or deploy sets every number back to 0.
        {data.tenants.length ? " A failed request may have worked on a retry, so the last one does not tell you whether the TMS is working now." : ""}
      </p>
    </>
  );
}

function TenantRow({ t, generatedAt }: { t: TmsHealthTenant; generatedAt: string }) {
  const failed = lastFailedRequest(t);
  const paused = pausedUntil(t, generatedAt);
  return (
    <tr role="row">
      <th scope="row" role="rowheader">
        <span className="tms__role">{KEY_ROLE_LABEL[t.role] ?? t.role}</span>{" "}
        <span className="ident tms__id" title="Fingerprint of the key, not the key">
          {t.tenant}
        </span>
        <span className="tms__also">
          Repeat writes the TMS answered without running again: {n(t.replays)}. Optional reads skipped to leave room for writes: {n(t.budget_skips)}. Pincode checks from our cache:{" "}
          {n(t.pincode_cache_hits)}.
        </span>
      </th>
      <td role="cell" className="num" data-label="Requests">{n(t.requests)}</td>
      <td role="cell" className="num" data-label="Retries">{n(t.retries)}</td>
      <td role="cell" className="num" data-label="429">{n(t.rate_limited)}</td>
      <td role="cell" className="num" data-label="5xx">{n(t.server_errors)}</td>
      <td role="cell" className="num" data-label="Network">{n(t.network_errors)}</td>
      <td role="cell" className="tms__wide" data-label="Last failed request">
        {failed ? (
          <>
            <time dateTime={failed.at}>{formatDateTimeIST(failed.at)}</time>
            <span className="tms__what">{failed.what}</span>
          </>
        ) : (
          "None since start"
        )}
      </td>
      <td role="cell" className="tms__wide" data-label="Our own limit, per 60 s">
        {n(t.limiter.free)} of {n(t.limiter.capacity)} free
        {paused ? <span className="tms__what">Paused by a 429 until {formatTimeIST(paused)} IST</span> : null}
        {t.limiter.write_waiters > 0 ? <span className="tms__what">Writes waiting: {n(t.limiter.write_waiters)}</span> : null}
      </td>
    </tr>
  );
}
