# V4.1 PP batch commit protocol (spec for fix/batch-pp-commit)

Status: normative for this branch. Extends PR #1746 from the serial case to
multi-request concurrency. Root cause context: issue #1745 (`_armed_rows` dead
code), the #1572 FIFO drain, and the drain's own failure modes.

## Invariant (unchanged, from pp_commit.py)

Every forward that hashes is committed exactly once, **before the next forward
that hashes the same slot**, with the count of inputs the runner accepted from
that forward. The device guard (`V4.1 batch debug`, engram.py) is the last-line
detector and MUST stay enabled: an un-committed round's candidates buffer is
overwritten by the next round, i.e. a missed commit is silent hash corruption,
not just a crash.

## Identity and ledger

- Row identity is the **request id**, never a row index or slot index. Slot
  numbers are only valid inside one slot generation (between `v41_release`
  recycles).
- Each armed round is an entry in `_armed_rows_queue`:
  `[turn, seq, n, rows]` with rows = list of `(req, before, row_index)`
  decode rows of that round's batch.
- `seq` is a per-rank monotonically increasing **round sequence number**,
  incremented once per executed forward in `pp_after_forward`. All PP ranks of
  a stage execute the same rounds, so `seq` is consistent per stage.
- Exactly-once ledger: an entry is consumed by at most one of the two commit
  channels (sampled counts via `commit()`, or delta drain via
  `pp_before_forward()`). Consumption is recorded by setting the snapshot
  turn's `_snapshot_done` event and removing the entry. A late arrival for an
  already-consumed round is a **tombstone hit**: dropped silently and counted
  (`_tombstone_drops`), never re-committed, never an error.

## Channel A — sampled counts (async scheduling, `commit()`)

- The wire broadcast and `_update_states_after_model_execute` deliver counts
  whose row order equals the receiving rank's `input_batch.req_ids` for that
  round (same-step lockstep; alignment holds by construction).
- `commit()` is invoked once per executed round, armed or not. It consumes the
  queue head **iff `head.seq == self._pp_round`** (the round this rank last
  executed). No matching head (prefill-only round never armed, queue empty) →
  counts are skipped, which is correct.
- Head with `seq < current` (stale head) is indistinguishable at this level
  between a legitimately skipped receive (chunked-prefill rounds skip it) and
  a real miss, so it is treated as a **tombstone**: the counts are dropped and
  counted, never re-committed, and the entry's remaining rows resolve through
  the delta drain. Real misses are caught by the acceptance gates (cross-stage
  log equality, per-request total reconciliation), not by a host raise.
- On consumption: rows are matched by req id against the stashed
  `_batch_req_ids`; `selector = where(snap_prefill, -1, counts)`; commit;
  record `_snapshot_done[turn]`; pop. One armed entry per round plus one
  receive per round imply the consumed head was the only live entry; commit()
  asserts this (a violation means a missed receive). Older entries in front
  of the head route to the tombstone path instead, so cross-entry
  double-counting is structurally impossible (T7 audit).
- Requests finished at the last rank still carry their final counts in that
  round's matrix (padded rows are skipped), so their last commit lands before
  the scheduler-side `v41_release` of the next step reaches this rank.

## Channel B — delta drain (sync scheduling, `pp_before_forward()`)

Sync mode has no counts channel (by design upstream). The drain is
**per-row, oldest-entry-first**:

- Lemma (absent rows): a row absent from a step was not hashed in it, so its
  commit obligation persists unchanged; when it reappears, the scheduler has
  already credited its accepted tokens, and `now[req] - entry.before` is
  observable then. Absent-but-alive rows therefore stay in their entry.
- For each current-batch req, walk entries oldest-first; the first entry
  holding the req commits `now[req] - before` for it and the row is marked
  consumed (per-entry deltas telescope across consecutive entries).
- Negative delta (deferred corrections): retain the row, retry next step.
- An entry pops when all rows are consumed or dropped; `_snapshot_done[turn]`
  is recorded only at pop (partial consumption keeps the snapshot alive).

## Termination and cleanup (`v41_release`)

- Release removes the req's rows from every queued entry and clears
  `_deferred` references. The slot is reset by the existing recycle path, so
  an un-flushed final delta is discarded with the slot — safe because the
  guard only trips on a *reused* slot whose reset already cleared pending.
- Client aborts travel the same path.

## Capacity

- Queue depth limit `len(self._snapshots) - 8` (56): exceed → RuntimeError.
  Under async, hitting the limit means the head stopped matching (bug), not
  load; under sync it means a retained row never reappeared nor finished
  (bug). Both are fail-loud signals.

## Consumers of the commit state (enumerated)

`_commit_batch` fans one selector to `hash_batch.commit` AND every
`state_batch.commit` (C2) — the entry ledger is upstream of both, so the two
channels cannot diverge. `_selectors()`/`_deferred` read snapshots for the
side-stream (MICRO) path and take their turn from the entry being consumed.
`_snapshot_done` guards snapshot-ring reuse only. `restore_prefix` applies at
admission time to fresh slots and never touches live entries.

## Out of scope

- Bitwise cross-batch-size equality (reduction order varies with batch shape
  by design); the acceptance gates are guard=0 + cross-stage (req, seq, count)
  log equality + per-request total-count reconciliation + chain replay.
- `VLLM_V41_PP_MICRO` full enablement: fixed here (turn-keyed `_deferred`)
  but gated to a smoke-level check in validation.
