# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright contributors to the vLLM project
"""VLLM_V41_BATCH multi-request PP commit protocol (CPU only).

Drives DeepseekV41Model's batch commit path (commit / pp_after_forward /
pp_before_forward / v41_release, extracted from model.py by source with
_BATCH=True) over seeded synthetic multi-request streams and asserts the
protocol of docs/development/batch-commit-protocol.md against per-slot device
protocol models (the same armed-flag semantics _hash_request /
_commit_history enforce):

 1. a decode row absent from a step keeps its obligation (no trap when it
    reappears and its delta is observable then)
 2. sampled counts (async) consume the exact-seq armed head exactly once;
    a stale head is a counted tombstone, never a double commit
 3. v41_release purges a finished request's rows: no deadlock, and no commit
    ever lands on a recycled slot
 4. a negative delta (deferred correction) retains the row for a later step
 5. slot reuse after release with rows still armed drops them safely

Set V41_MODEL_PY to point at another model.py (e.g. upstream v1.6.1) to check
the red side of the red/green pair.

    python tests/models/test_deepseek_v41_pp_batch_commit.py
"""

import ast
import os
import random
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import torch

ROOT = Path(__file__).resolve().parents[2]
MODEL_PY = Path(os.environ.get("V41_MODEL_PY", ROOT / "vllm/models/deepseek_v41/model.py"))


def _model_methods():
    tree = ast.parse(MODEL_PY.read_text())
    names = {
        "commit",
        "pp_after_forward",
        "pp_before_forward",
        "v41_release",
    }
    nodes = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name in names
    ]
    found = {n.name for n in nodes}
    # commit/pp_* exist twice (model + wrapper); keep the DeepseekV41Model ones
    picked = {}
    for n in nodes:
        picked.setdefault(n.name, []).append(n)
    out = {}
    for name, cands in picked.items():
        out[name] = max(cands, key=lambda c: c.body[0].lineno if c.body else 0)
        # the model-level ones have the longer bodies
        out[name] = max(cands, key=lambda c: len(ast.dump(c)))
    assert set(out) == names

    class _Cuda:
        class Event:
            def record(self, stream=None):
                pass

        @staticmethod
        def current_stream():
            return SimpleNamespace(wait_event=lambda e: None)

    class _TorchShim:
        def __getattr__(self, attr):
            return getattr(torch, attr)

        cuda = _Cuda

    ns = {"torch": _TorchShim(), "_BATCH": True, "deque": deque}
    for name, node in out.items():
        module = ast.Module(body=[node], type_ignores=[])
        exec(compile(module, str(MODEL_PY), "exec"), ns)
    return ns


class SlotProtocol:
    """Per-slot armed-flag protocol (what the Triton kernels enforce)."""

    def __init__(self):
        self.position, self.pending = 0, False
        self.commits = []

    def forward(self, start, n):
        if start != 0 and (start != self.position or self.pending):
            raise AssertionError(
                f"device trap: forward at {start}, committed {self.position},"
                f" pending {self.pending}"
            )
        self.pending = True

    def commit(self, count):
        assert self.pending, "device trap: commit without forward"
        assert count >= 0
        self.position += count
        self.pending = False
        self.commits.append(count)


class BatchHarness:
    """A DeepseekV41Model stand-in around the extracted batch methods."""

    SLOTS = 16

    def __init__(self):
        ns = _model_methods()
        self.commit = ns["commit"]
        self.pp_after_forward = ns["pp_after_forward"]
        self.pp_before_forward = ns["pp_before_forward"]
        self.v41_release = ns["v41_release"]
        self.owns_state = True
        self.stage_commit = object()  # truthy: the non-last-stage batch path
        self.slots = [SlotProtocol() for _ in range(self.SLOTS)]
        self._slot_of: dict[str, int] = {}
        self._free_slots = list(range(self.SLOTS - 1, -1, -1))
        self._slot_done: dict[int, object] = {}
        s = self.SLOTS
        self.batch_slots = torch.zeros(s, dtype=torch.int32)
        self.batch_prefill = torch.zeros(s, dtype=torch.bool)
        self.batch_lengths = torch.zeros(s, dtype=torch.int64)
        self.batch_positions = torch.zeros(s, dtype=torch.int64)
        self.batch_reqs = 0
        self._snapshots = [
            (
                torch.zeros(s, dtype=torch.int32),
                torch.zeros(s, dtype=torch.bool),
                torch.zeros(s, dtype=torch.int64),
                torch.zeros(s, dtype=torch.int64),
            )
            for _ in range(64)
        ]
        self._snapshot_done: list = [None] * 64
        self._snapshot_turn = 0
        self._live_turns: set = set()
        self._deferred = None
        self._armed_rows_queue = deque()
        self._pp_round = 0
        self._batch_req_ids: list = []
        self._tombstone_drops = 0
        self.commit_log: list = []

    # -- runner-side helpers the test drives like gpu_model_runner does ------
    def set_batch(self, req_ids):
        for r in req_ids:
            if r not in self._slot_of:
                slot = self._free_slots.pop()
                self._slot_of[r] = slot
                # mirrors v41_set_batch's _reset_slot on a recycled slot
                proto = self.slots[slot]
                proto.position, proto.pending = 0, False
        self.batch_reqs = len(req_ids)
        self._batch_req_ids = list(req_ids)
        self.batch_slots[:] = self.SLOTS - 1
        for row, r in enumerate(req_ids):
            self.batch_slots[row] = self._slot_of[r]

    def _commit_batch(self, selector, reqs, slots=None):
        sel = selector.tolist()
        sl = (self.batch_slots if slots is None else slots).tolist()
        for row, count in enumerate(sel):
            if count < 0:
                continue
            slot = sl[row]
            self.slots[slot].commit(count)
            self.commit_log.append((slot, count))

    # batch_prefill/lengths are set by the step driver before after_forward
    def forward_rows(self, req_ids, starts, ns_, prefills):
        """The hash side of a forward: every row hashes (the device guard
        skips its position check only for start == 0)."""
        for row, r in enumerate(req_ids):
            self.slots[self._slot_of[r]].forward(starts[row], ns_[row])

    def release(self, req_ids):
        self.v41_release(self, req_ids)

    def all_clear(self):
        # Only slots of live (unreleased) requests and the armed queue must
        # be clean: a released slot's stale pending is reset on reuse
        # (v41_set_batch -> _reset_slot), exactly as the engine does.
        return not self._armed_rows_queue and all(
            not self.slots[s].pending for s in self._slot_of.values()
        )


def drive(steps, async_counts: bool):
    """steps: list of dicts(req_ids, num_computed, num_prompt, starts,
    token_ns, prefills, counts (async only), release_after)."""
    h = BatchHarness()
    for step in steps:
        h.set_batch(step["req_ids"])
        prefill_t = torch.tensor(step["prefills"], dtype=torch.bool)
        h.batch_prefill[: len(step["req_ids"])] = prefill_t
        h.batch_lengths[: len(step["req_ids"])] = torch.tensor(
            step["token_ns"], dtype=torch.int64
        )
        h.pp_before_forward(h, step["req_ids"], step["num_computed"])
        h.forward_rows(step["req_ids"], step["starts"], step["token_ns"], step["prefills"])
        h.pp_after_forward(h, step["req_ids"], step["num_computed"], step["num_prompt"])
        if async_counts and step.get("counts") is not None:
            h.commit(h, torch.tensor(step["counts"], dtype=torch.int64))
        for r in step.get("release_after", ()):
            h.release([r])
    # Final flush: the last decode round's obligations resolve with one more
    # drain (no forward), as the next step's pp_before_forward would do.
    last = steps[-1]
    counts = last.get("counts")
    flush_nc = []
    for i in range(len(last["req_ids"])):
        add = counts[i] if counts else 0
        if last["prefills"][i]:
            add = 0
        flush_nc.append(last["num_computed"][i] + add)
    h.pp_before_forward(h, last["req_ids"], flush_nc)
    return h


def test_absent_row_keeps_obligation_sync():
    """Case 1: R1 decode armed, absent next step (prefill hogs), returns."""
    steps = [
        {  # round 1: both prefill (R1 whole, R2 chunk 1 of 2)
            "req_ids": ["R1", "R2"],
            "num_computed": [0, 0],
            "num_prompt": [33, 40],
            "starts": [0, 0],
            "token_ns": [33, 20],
            "prefills": [True, True],
            "counts": [-1, -1],
        },
        {  # round 2: R1 first decode (accept 4, armed), R2 prefill chunk 2
            "req_ids": ["R1", "R2"],
            "num_computed": [33, 20],
            "num_prompt": [33, 40],
            "starts": [33, 20],
            "token_ns": [6, 20],
            "prefills": [False, True],
            "counts": [4, -1],
        },
        {  # round 3: R2 decode only — R1 ABSENT (its pending persists)
            "req_ids": ["R2"],
            "num_computed": [40],
            "num_prompt": [40],
            "starts": [40],
            "token_ns": [6],
            "prefills": [False],
            "counts": [2],
        },
        {  # round 4: R1 returns at 37 — drain resolves its round-2 delta
            "req_ids": ["R1", "R2"],
            "num_computed": [37, 42],
            "num_prompt": [33, 40],
            "starts": [37, 42],
            "token_ns": [6, 6],
            "prefills": [False, False],
            "counts": [4, 2],
        },
    ]
    h = drive(steps, async_counts=False)
    assert h.all_clear(), "pending obligation survived: absent row lost"
    s1 = h.slots[h._slot_of["R1"]]
    assert s1.position == 41, s1.position


def test_async_counts_exact_seq_and_tombstone():
    """Case 2: counts consume the exact-seq head; a skipped receive
    (round 2) leaves the head stale -> tombstone, drain covers it."""
    steps = [
        {  # round 1: prefill both
            "req_ids": ["A", "B"],
            "num_computed": [0, 0],
            "num_prompt": [10, 10],
            "starts": [0, 0],
            "token_ns": [10, 10],
            "prefills": [True, True],
            "counts": [-1, -1],
        },
        {  # round 2: both decode; counts SKIPPED (chunked-prefill receive
            # skip) -> E2 stays armed with both rows
            "req_ids": ["A", "B"],
            "num_computed": [10, 10],
            "num_prompt": [10, 10],
            "starts": [10, 10],
            "token_ns": [6, 6],
            "prefills": [False, False],
            "counts": None,
        },
        {  # round 3: B absent -> its E2 row retained; A's counts arrive and
            # hit the stale head (E2, seq 2 < round 3) -> tombstone drop
            "req_ids": ["A"],
            "num_computed": [12],
            "num_prompt": [10],
            "starts": [12],
            "token_ns": [6],
            "prefills": [False],
            "counts": [2],
        },
        {  # round 4: both back (B still at 11); drain resolves E2.B (delta 1)
            # and E3.A; counts consume the exact-seq head E4
            "req_ids": ["A", "B"],
            "num_computed": [14, 11],
            "num_prompt": [10, 10],
            "starts": [14, 11],
            "token_ns": [6, 6],
            "prefills": [False, False],
            "counts": [2, 2],
        },
    ]
    h = drive(steps, async_counts=True)
    assert h.all_clear()
    assert h.slots[h._slot_of["A"]].position == 16
    assert h.slots[h._slot_of["B"]].position == 13
    assert h._tombstone_drops >= 1


def test_release_purges_and_slot_reuse():
    """Cases 3+5: finished request's armed rows dropped; slot reused safely."""
    steps = [
        {  # R1 prefill
            "req_ids": ["R1"],
            "num_computed": [0],
            "num_prompt": [18],
            "starts": [0],
            "token_ns": [18],
            "prefills": [True],
            "counts": [-1],
        },
        {  # R1 final decode (armed), then finished -> release purges
            "req_ids": ["R1"],
            "num_computed": [18],
            "num_prompt": [18],
            "starts": [18],
            "token_ns": [6],
            "prefills": [False],
            "counts": [2],
            "release_after": ["R1"],
        },
        {  # R2 takes R1's recycled slot
            "req_ids": ["R2"],
            "num_computed": [0],
            "num_prompt": [12],
            "starts": [0],
            "token_ns": [12],
            "prefills": [True],
            "counts": [-1],
        },
        {  # R2 decodes twice
            "req_ids": ["R2"],
            "num_computed": [12],
            "num_prompt": [12],
            "starts": [12],
            "token_ns": [6],
            "prefills": [False],
            "counts": [3],
        },
        {
            "req_ids": ["R2"],
            "num_computed": [15],
            "num_prompt": [12],
            "starts": [15],
            "token_ns": [6],
            "prefills": [False],
            "counts": [2],
        },
    ]
    h = drive(steps, async_counts=True)
    assert h.all_clear()
    assert not h._armed_rows_queue, "release left armed rows behind"
    assert h.slots[h._slot_of["R2"]].position == 17


def test_negative_delta_retains():
    """Case 4 (white-box): a corrected num_computed below the armed before
    must retain the row (no bogus commit); it resolves once nc recovers."""
    steps = [
        {  # C prefill
            "req_ids": ["C"],
            "num_computed": [0],
            "num_prompt": [10],
            "starts": [0],
            "token_ns": [10],
            "prefills": [True],
            "counts": [-1],
        },
        {  # C decode round armed at 10 (accept 2 -> true 12)
            "req_ids": ["C"],
            "num_computed": [10],
            "num_prompt": [10],
            "starts": [10],
            "token_ns": [6],
            "prefills": [False],
            "counts": [2],
        },
        {  # recovery: nc back above the armed before (correction resolved)
            "req_ids": ["C"],
            "num_computed": [12],
            "num_prompt": [10],
            "starts": [12],
            "token_ns": [6],
            "prefills": [False],
            "counts": [1],
        },
    ]
    h = BatchHarness()
    for step in steps[:2]:
        h.set_batch(step["req_ids"])
        h.batch_prefill[:1] = torch.tensor(step["prefills"], dtype=torch.bool)
        h.batch_lengths[:1] = torch.tensor(step["token_ns"], dtype=torch.int64)
        h.pp_before_forward(h, step["req_ids"], step["num_computed"])
        h.forward_rows(step["req_ids"], step["starts"], step["token_ns"], step["prefills"])
        h.pp_after_forward(h, step["req_ids"], step["num_computed"], step["num_prompt"])
    slot = h._slot_of["C"]
    # the correction observation (white-box, no forward follows): nc = 9
    # is below the armed before (10): the row must be retained, uncommitted
    h.pp_before_forward(h, ["C"], [9])
    assert h._armed_rows_queue, "negative delta dropped the armed row"
    assert h.slots[slot].pending, "negative delta committed (bogus)"
    assert h.slots[slot].position == 10
    # recovery: the same drain call with nc >= before resolves it
    step = steps[2]
    h.set_batch(step["req_ids"])
    h.batch_prefill[:1] = torch.tensor(step["prefills"], dtype=torch.bool)
    h.batch_lengths[:1] = torch.tensor(step["token_ns"], dtype=torch.int64)
    h.pp_before_forward(h, step["req_ids"], step["num_computed"])
    assert h.slots[slot].position == 12 and not h.slots[slot].pending
    h.forward_rows(step["req_ids"], step["starts"], step["token_ns"], step["prefills"])
    h.pp_after_forward(h, step["req_ids"], step["num_computed"], step["num_prompt"])
    h.pp_before_forward(h, step["req_ids"], [13])
    assert h.all_clear()
    assert h.slots[slot].position == 13


def test_random_streams_soak():
    """Seeded random interleavings: invariant holds, positions reconcile."""
    rng = random.Random(20261212)
    for trial in range(50):
        state = {
            f"r{i}": {"pos": 0, "prompt": rng.randint(8, 24)} for i in range(4)
        }
        steps = []
        for _ in range(40):
            live = [r for r in state if not state[r].get("done")]
            if not live:
                break
            picked = live[: rng.randint(1, len(live))]
            accept = {r: rng.randint(1, 6) for r in picked}
            rows = []
            for r in picked:
                rows.append(
                    (
                        r,
                        state[r]["pos"],
                        state[r]["prompt"],
                        state[r]["pos"],
                        6,
                        state[r]["pos"] < state[r]["prompt"],
                    )
                )
            step = {
                "req_ids": [x[0] for x in rows],
                "num_computed": [x[1] for x in rows],
                "num_prompt": [x[2] for x in rows],
                "starts": [x[3] for x in rows],
                "token_ns": [x[4] for x in rows],
                "prefills": [x[5] for x in rows],
                "counts": [
                    -1 if x[5] else accept[x[0]] for x in rows
                ],
            }
            for r in picked:
                # prefill rows advance by their chunk length (token_ns),
                # decode rows by the accepted count.
                if state[r]["pos"] < state[r]["prompt"]:
                    state[r]["pos"] += 6
                else:
                    state[r]["pos"] += accept[r]
            fin = [r for r in picked if state[r]["pos"] > 60]
            if fin:
                step["release_after"] = fin
                for r in fin:
                    state[r]["done"] = True
            steps.append(step)
        h = drive(steps, async_counts=rng.random() < 0.5)
        # The 40-step cap can cut requests off mid-flight: keep draining with
        # their final positions until every obligation resolves (the engine
        # equivalent: the requests would simply be scheduled again).
        live = [r for r in state if not state[r].get("done")]
        for _ in range(4):
            if h.all_clear() or not live:
                break
            h.set_batch(live)
            h.pp_before_forward(
                h, live, [state[r]["pos"] for r in live]
            )
        assert h.all_clear(), f"trial {trial}: pending survived"
        for r, st in state.items():
            if st.get("done"):
                continue
            got = h.slots[h._slot_of[r]].position
            assert got == st["pos"], f"trial {trial}: {r} {got} != {st['pos']}"


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("ok", fn.__name__)
    print(f"{len(fns)} tests passed")
