# GeerMrc/1Cat-vLLM — fix/batch-pp-commit

Fork of [1CatAI/1Cat-vLLM](https://github.com/1CatAI/1Cat-vLLM) carrying the
V4.1 PP batch commit fix (upstream issue #1745; extends the unmerged PR #1746
from the serial to the concurrent case).

- Protocol spec: `docs/development/batch-commit-protocol.md`
- Tests (red/green vs pristine v1.6.1): `tests/models/test_deepseek_v41_pp_batch_commit.py`
- Stage-1 delivery: `tools/wheel_overlay.py` overlays the patched
  `model.py` (+ two production-proven topology patches, vendored in
  `tools/overlay-inputs/`) onto an official wheel; see the emitted
  sha256 manifest per build.

## Deployment lineage (T7 audit P2-3)

The GPU-validated stack is **1cat_vllm-1.6.0+cu128l1** (official 1.6.0 wheel
+ this branch's `model.py`, byte-identical between v1.6.0 and v1.6.1 +
`engram_io` 2-stage/node device patch + `sitecustomize` memfd backport),
deployed as venv `llm160p` on the v100-01/02 pair. The 1.6.1-based variant
(`1.6.1+cu128l1`, venv `llm161p`) passed the same gates at V0/V1; its
warm-benchmark closure is recorded as tech debt.

Measured on v100-01/02 (16×V100-SXM2-32G, PP4×TP4, 175W/-lgc 1450):
guard violations 0 at N=1..64; GSM8K 28-29/30 @16 concurrency; C=1
179.6 tok/s (+0.8% vs stock golden); C=8 309.7 tok/s (1.73×); 2h mixed
soak 4,004 requests, 0 failures, 0 Xid.

## Rebase procedure on a new upstream release

1. `git fetch upstream --tags && git rebase <new-tag>` (conflicts expected
   only in `vllm/models/deepseek_v41/model.py` around the commit machinery).
2. Red/green self-check both ways:
   `V41_MODEL_PY=<pristine model.py of the new tag> python3 tests/models/...`
   (must fail with the guard signature) and without it (must pass).
3. Rebuild the overlay wheel with `tools/wheel_overlay.py`, verify the
   manifest, deploy to a fresh venv, rerun the V0-V3 gates.

Deployment evidence and host-side docs: `docs/deployment-v100/`.
