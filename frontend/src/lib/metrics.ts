// C6.8 metrics turned into rows the ops head reads: target, actual, and whether it is met.
// Labels follow the C6.8 key names; nothing here claims an RTO reduction or money saved.

import type { MetricsResponse } from "./types";

export type TargetStatus = "met" | "missed" | "unmeasured";

export interface TargetRow {
  /** C6.8 key (also the `targets` key where one exists). */
  key: string;
  label: string;
  target: string;
  actual: string;
  status: TargetStatus;
  /** Why it reads as it does: the definition, or why it cannot be measured here. */
  note: string;
  /** 0..1 position of the actual and the target on a shared scale, for the bullet bar; null hides it. */
  bar: { actual: number; target: number; better: "higher" | "lower" } | null;
}

const pct = (v: number) => `${(v * 100).toFixed(1).replace(/\.0$/, "")}%`;

/** Seconds as "5m 12s", "1h 04m", "2h". */
export function formatSeconds(s: number): string {
  const t = Math.round(s);
  if (t < 60) return `${t}s`;
  const m = Math.floor(t / 60);
  if (m < 60) return t % 60 ? `${m}m ${String(t % 60).padStart(2, "0")}s` : `${m}m`;
  const h = Math.floor(m / 60);
  return m % 60 ? `${h}h ${String(m % 60).padStart(2, "0")}m` : `${h}h`;
}

/** ₹ with paise when under ₹100 (cost per rescue is usually a few rupees or less). */
export function formatRupees(v: number): string {
  if (v < 100) return `₹${v.toFixed(2)}`;
  return `₹${Math.round(v).toLocaleString("en-IN")}`;
}

function higher(actual: number | null, target: number | undefined, fmt: (n: number) => string, base: Omit<TargetRow, "actual" | "status" | "bar" | "target">, strict = false): TargetRow {
  const t = target ?? null;
  if (actual == null || t == null) return { ...base, target: t == null ? "–" : `${strict ? ">" : "≥"} ${fmt(t)}`, actual: "No data yet", status: "unmeasured", bar: null };
  const met = strict ? actual > t : actual >= t;
  return { ...base, target: `${strict ? ">" : "≥"} ${fmt(t)}`, actual: fmt(actual), status: met ? "met" : "missed", bar: { actual: clamp01(actual), target: clamp01(t), better: "higher" } };
}

function lower(actual: number | null, target: number | undefined, fmt: (n: number) => string, base: Omit<TargetRow, "actual" | "status" | "bar" | "target">, scaleMax: (t: number) => number, strict = true): TargetRow {
  const t = target ?? null;
  const sign = strict ? "<" : "≤";
  if (actual == null || t == null) return { ...base, target: t == null ? "–" : `${sign} ${fmt(t)}`, actual: "No data yet", status: "unmeasured", bar: null };
  const met = strict ? actual < t : actual <= t;
  const max = Math.max(scaleMax(t), actual);
  return { ...base, target: `${sign} ${fmt(t)}`, actual: fmt(actual), status: met ? "met" : "missed", bar: { actual: actual / max, target: t / max, better: "lower" } };
}

const clamp01 = (n: number) => Math.min(1, Math.max(0, n));

/** The pilot scorecard (HANDOFF §1, discovery §4), in the order the ops head asks. */
export function targetRows(m: MetricsResponse): TargetRow[] {
  const T = m.targets;
  return [
    {
      key: "rto_requested_rate",
      label: "RTO rate (pilot: 31% → under 24%)",
      target: "< 24%",
      actual: m.rto_requested_rate == null ? "Not measurable here" : `${pct(m.rto_requested_rate)} asked for RTO`,
      status: "unmeasured",
      note:
        "The real RTO rate needs the TMS final status per AWB against a holdout of brands. Shown instead: customers who chose a return ÷ conversations started. It is not compared with the 31% baseline.",
      bar: null,
    },
    m.reattempt_success == null
      ? {
          key: "reattempt_success",
          label: "Re-attempt success",
          target: T.reattempt_success != null ? `> ${pct(T.reattempt_success)}` : "> 70%",
          actual: "Not measurable here",
          status: "unmeasured",
          note: m.reattempt_success_note ?? "Needs delivery results from the TMS.",
          bar: null,
        }
      : higher(m.reattempt_success, T.reattempt_success, pct, { key: "reattempt_success", label: "Re-attempt success", note: "Delivered on the booked re-attempt ÷ re-attempts booked." }, true),
    lower(
      m.median_time_to_resolve_s,
      T.median_time_to_resolve_s,
      formatSeconds,
      { key: "median_time_to_resolve_s", label: "Median time to resolve", note: "First message to the customer → outcome written to the TMS, over conversations with an outcome." },
      (t) => t * 1.5,
    ),
    higher(m.first_contact_within_30m, T.first_contact_within_30m, pct, {
      key: "first_contact_within_30m",
      label: "First contact within 30 min of the failed attempt",
      note: "Measured from the courier's attempt, so it includes the time before the NDR reached us. Old sandbox attempts count as late.",
    }),
    higher(m.first_contact_from_ingest_within_30m, T.first_contact_from_ingest_within_30m, pct, {
      key: "first_contact_from_ingest_within_30m",
      label: "First contact within 30 min of receiving the NDR",
      note: "The part of the delay this system controls.",
    }),
    lower(
      m.cost.inr_per_rescue,
      T.inr_per_rescue,
      formatRupees,
      {
        key: "inr_per_rescue",
        label: "Cost per rescued shipment",
        note: `LLM ${formatRupees(m.cost.llm_inr)} + messaging ${formatRupees(m.cost.messaging_inr)}, ÷ ${m.funnel.rescued} rescued.`,
      },
      (t) => t * 1.5,
      false,
    ),
    {
      key: "duplicate_reattempt_ndrs",
      label: "Double-booked re-attempts",
      target: "0",
      actual: String(m.writeback.duplicate_reattempt_ndrs),
      status: m.writeback.duplicate_reattempt_ndrs === (T.duplicate_reattempt_ndrs ?? 0) ? "met" : "missed",
      note: `NDRs with more than one confirmed re-attempt. ${m.writeback.blocked_duplicates} duplicate ${m.writeback.blocked_duplicates === 1 ? "write was" : "writes were"} blocked; ${m.writeback.resumed_ok} resumed by the retry job.`,
      bar: null,
    },
  ];
}

export interface FunnelStep {
  key: keyof MetricsResponse["funnel"];
  label: string;
  value: number;
  /** Share of the first step (bar length), 0..1. */
  ofTop: number;
  /** Share of the previous step, or null for the first. */
  ofPrev: number | null;
}

const FUNNEL: [FunnelStep["key"], string][] = [
  ["ndrs_ingested", "NDRs received"],
  ["conversations", "Conversations started"],
  ["contacted", "Customer contacted"],
  ["replied", "Customer replied"],
  ["outcome_collected", "Outcome written to the TMS"],
  ["rescued", "Rescued"],
];

export function funnelSteps(m: MetricsResponse): FunnelStep[] {
  const top = Math.max(1, ...FUNNEL.map(([k]) => m.funnel[k]));
  return FUNNEL.map(([key, label], i) => {
    const value = m.funnel[key];
    const prev = i === 0 ? null : m.funnel[FUNNEL[i - 1]![0]];
    return { key, label, value, ofTop: value / top, ofPrev: prev == null ? null : prev === 0 ? null : value / prev };
  });
}

export { pct as formatPct };
