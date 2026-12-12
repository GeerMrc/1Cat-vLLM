#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Stage-1 delivery for fix/batch-pp-commit: overlay patched files onto the
official 1Cat-vLLM wheel and repackage it (minutes, no CUDA toolchain).

Inputs (all sha256-pinned in the release manifest this script emits):
  --wheel      official 1cat_vllm-<ver>+cu128-cp312-...whl
  --model-py   the branch's vllm/models/deepseek_v41/model.py
  --inputs-dir overlay-inputs/ (sitecustomize.py + patched engram_io.py)

The repackaged wheel carries version <ver>+cu128l<N> so pip and the rank-start
version assertion can never confuse it with a stock wheel. RECORD is fully
regenerated; file modes are preserved.

    python3 tools/wheel_overlay.py --wheel <official.whl> \
        --model-py vllm/models/deepseek_v41/model.py \
        --inputs-dir ../overlay-inputs --local 1 --out dist/
"""

import argparse
import base64
import hashlib
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def record_line(p: Path, root: Path):
    digest = base64.urlsafe_b64encode(
        hashlib.sha256(p.read_bytes()).digest()
    ).rstrip(b"=").decode()
    rel = p.relative_to(root).as_posix()
    return f"{rel},sha256={digest},{p.stat().st_size}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wheel", required=True, type=Path)
    ap.add_argument("--model-py", required=True, type=Path)
    ap.add_argument("--inputs-dir", required=True, type=Path)
    ap.add_argument("--local", default="1")
    ap.add_argument("--out", default="dist", type=Path)
    args = ap.parse_args()

    if not args.wheel.is_file():
        print(f"wheel not found: {args.wheel}", file=sys.stderr)
        return 2
    stem = args.wheel.name.split("-")[1]  # e.g. 1.6.1+cu128
    tag = args.wheel.name.split("-", 2)[2].removesuffix(".whl")
    new_ver = f"{stem}l{args.local}"
    out_dir: Path = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    new_name = f"1cat_vllm-{new_ver}-{tag}.whl"
    out_wheel = out_dir / new_name

    manifest = {"official_wheel": (args.wheel.name, sha256(args.wheel))}

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        with zipfile.ZipFile(args.wheel) as zf:
            for info in zf.infolist():
                target = root / info.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                # preserve the unix mode the wheel carried
                target.chmod((info.external_attr >> 16) or 0o644)

        dist_old = next(root.glob("*.dist-info"))
        dist_new = root / f"1cat_vllm-{new_ver}.dist-info"
        dist_old.rename(dist_new)
        meta = dist_new / "METADATA"
        meta.write_text(
            meta.read_text().replace(
                f"Version: {stem}", f"Version: {new_ver}", 1
            )
        )

        overlays = [
            (args.model_py, "vllm/models/deepseek_v41/model.py"),
            (
                args.inputs_dir / "vllm/model_executor/layers/deepseek_v41_engram_io.py",
                "vllm/model_executor/layers/deepseek_v41_engram_io.py",
            ),
            (args.inputs_dir / "sitecustomize.py", "sitecustomize.py"),
        ]
        for src, rel in overlays:
            if not src.is_file():
                print(f"overlay input missing: {src}", file=sys.stderr)
                return 2
            target = root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target)
            manifest[rel] = (src.name, sha256(src))

        # full RECORD regeneration (covers overlays + the renamed dist-info)
        record = dist_new / "RECORD"
        lines = [
            record_line(p, root)
            for p in sorted(root.rglob("*"))
            if p.is_file() and p != record
        ]
        lines.append(f"{record.relative_to(root).as_posix()},,")
        record.write_text("\n".join(lines) + "\n")

        with zipfile.ZipFile(out_wheel, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    zi = zipfile.ZipInfo(p.relative_to(root).as_posix())
                    zi.external_attr = (p.stat().st_mode & 0xFFFF) << 16
                    # ZipInfo defaults to STORED; the deflate above only
                    # applies to write() calls, not writestr (T7 audit P2).
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    zf.writestr(zi, p.read_bytes())

    manifest["overlay_wheel"] = (out_wheel.name, sha256(out_wheel))
    man_path = out_dir / f"{out_wheel.name}.sha256manifest"
    man_path.write_text(
        "".join(f"{sha}  {name}\n" for name, sha in manifest.values())
    )
    for name, digest in manifest.values():
        print(f"{digest}  {name}")
    print(f"wheel: {out_wheel}")
    print(f"manifest: {man_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
