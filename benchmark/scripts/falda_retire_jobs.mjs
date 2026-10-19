#!/usr/bin/env node
// Retire a FALDA server's queued distillation jobs for given stores (2026-10-19; D137).
//
//     node scripts/falda_retire_jobs.mjs <FALDA_ROOT> <store_key> ... [--apply] [--archive]
//
// With the server STOPPED (its PGlite directory takes one process at a time). Without --apply it only lists the
// stores' jobs by status; with --apply their pending and running jobs become dead, with the reason in `error`;
// --archive also sets the stores' archived_at, which is what keeps them quiet: retiring the jobs alone lasts only
// until the server's startup sweep, which enqueues every self store with undistilled turns (it did, 2026-10-19
// 14:10), while FALDA's worker completes an archived store's job as `skipped` without calling the model and the
// sweep cannot open one to enqueue it. Archiving keeps every memory; the store is only closed.
// Why: BEAM conversations 1 and 2 were dropped because Argonne's firewall blocks their content (D133), but FALDA
// had queued passes for them on 2026-10-18; FALDA counts a 403 as the upstream being unavailable, reschedules the
// pass without spending an attempt, and stops only at FALDA_JOB_MAX_AGE_MS (7 days here, D106), so each pass hit
// the firewall about once a minute. Opens the database with FALDA's own `openPglite` (same PGlite and pgvector).
import path from "node:path";
import os from "node:os";

const args = process.argv.slice(2);
const apply = args.includes("--apply"), archive = args.includes("--archive");
const [root, ...stores] = args.filter((a) => !a.startsWith("--"));
if (!root || !stores.length) {
  console.error("usage: node scripts/falda_retire_jobs.mjs <FALDA_ROOT> <store_key> ... [--apply]");
  process.exit(2);
}
const src = process.env.FALDA_SRC || path.join(os.homedir(), "Projects/falda-hosted");
const { openPglite } = await import(path.join(src, "dist/store/pglite.js"));
const sql = await openPglite(path.join(path.resolve(root), "pg"));
const show = async (label) => {
  const rows = await sql.query(            // FALDA's wrapper returns the rows; its timestamps are ISO text
    "SELECT store_key, status, count(*)::int AS n, max(attempts)::int AS max_attempts, min(created_at) AS oldest " +
    "FROM falda.distill_jobs WHERE store_key = ANY($1) GROUP BY 1, 2 ORDER BY 1, 2", [stores]);
  console.log(label);
  for (const r of rows) console.log(`  ${r.store_key} ${r.status}: ${r.n} (max attempts ${r.max_attempts}, oldest ${r.oldest})`);
};
await show("before:");
if (apply) {
  const reason = "retired 2026-10-19: conversation dropped from the benchmark (D133), Argonne's firewall blocks its content (D137)";
  const retired = await sql.query(
    "UPDATE falda.distill_jobs SET status = 'dead', error = $2, updated_at = $3, lease_until = NULL, worker_id = NULL " +
    "WHERE store_key = ANY($1) AND status IN ('pending', 'running') RETURNING id", [stores, reason, new Date().toISOString()]);
  console.log(`retired ${retired.length} jobs`);
  if (archive) {
    const archived = await sql.query("UPDATE falda.stores SET archived_at = $2 WHERE store_key = ANY($1) AND archived_at IS NULL " +
                                     "RETURNING store_key", [stores, new Date().toISOString()]);
    console.log(`archived ${archived.map((r) => r.store_key).join(", ") || "none"}`);
  }
  await show("after:");
}
await sql.close();
