const outcomes = ["success", "failure", "timeout", "rejected", "rate_limited", "cancelled"] as const;
type Outcome = typeof outcomes[number];
export const services = {
  api: "API", database_checkout: "Database checkout", groq: "Groq", brevo: "Brevo", gmail: "Gmail",
};
type Service = keyof typeof services;
const thresholds: Record<Service, number> = {
  api: 2000, database_checkout: 250, groq: 5000, brevo: 5000, gmail: 5000,
};

export interface Series {
  total: number;
  counts: Record<Outcome, number>;
  rates: { failure: number | null };
  samples: number;
  latency_ms: Record<"p50" | "p95" | "p99", number | null>;
  last_outcome: Outcome | null;
  last_observation_age_s: number | null;
}

export type Snapshot = Record<Service, Series> & {
  scope: "worker";
  uptime_s: number;
  window: number;
  pool: null | Record<"size" | "capacity" | "available" | "unavailable" | "waiting" | "utilization", number>;
};

const numeric = (n: unknown): n is number => typeof n === "number" && Number.isFinite(n) && n >= 0;
const count = (n: unknown) => numeric(n) && Number.isSafeInteger(n);

export function isSnapshot(input: unknown): input is Snapshot {
  const data = input as Snapshot;
  if (data?.scope !== "worker" || !numeric(data.uptime_s) || !count(data.window) || !data.window) return false;
  const pool = data.pool;
  if (pool !== null && (!pool || !numeric(pool.utilization) || pool.utilization > 1 || !pool.capacity ||
      ![pool.capacity, pool.size, pool.available, pool.unavailable, pool.waiting].every(count) ||
      pool.size > pool.capacity || pool.available + pool.unavailable !== pool.size ||
      Math.abs(pool.utilization - pool.unavailable / pool.capacity) > 0.000050001)) return false;
  return (Object.keys(services) as Service[]).every(key => {
    const item = data[key];
    if (!item || !count(item.total) || item.samples !== Math.min(data.window, item.total) ||
        !outcomes.every(o => count(item.counts?.[o])) ||
        outcomes.reduce((sum, o) => sum + item.counts[o], 0) !== item.total) return false;
    const latency = item.latency_ms;
    const values = [latency?.p50, latency?.p95, latency?.p99];
    if (!item.total) return values.every(v => v === null) && item.rates?.failure === null &&
      item.last_outcome === null && item.last_observation_age_s === null;
    const expected = (item.counts.failure + item.counts.timeout) / item.total;
    return values.every(numeric) && values[0] <= values[1] && values[1] <= values[2] &&
      numeric(item.rates?.failure) && item.rates.failure <= 1 &&
      Math.abs(item.rates.failure - expected) <= 0.000000501 &&
      item.last_outcome !== null && outcomes.includes(item.last_outcome) &&
      item.counts[item.last_outcome] > 0 && numeric(item.last_observation_age_s);
  });
}

export function advisories(data: Snapshot) {
  const messages: string[] = [];
  if (!data.pool) messages.push("Connection pool statistics unavailable.");
  else {
    if (data.pool.waiting) messages.push("Requests are waiting for a database connection.");
    if (data.pool.utilization >= 0.9) messages.push("Database pool usage reached 90% or more.");
  }
  for (const key of Object.keys(services) as Service[]) {
    const item = data[key];
    if (item.last_observation_age_s === null || item.last_observation_age_s > 300) continue;
    const outcome = item.last_outcome;
    if (outcome && outcome !== "success" && outcome !== "cancelled") {
      messages.push(services[key] + " last outcome was " + outcome.replace("_", " ") + ".");
    }
    if (item.samples >= 20 && (item.latency_ms.p95 ?? 0) >= thresholds[key]) {
      messages.push(services[key] + " P95 reached the " + thresholds[key] + " ms threshold.");
    }
  }
  return messages;
}
