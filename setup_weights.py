"""Local weight discovery and auto-placement helper for baidu/Unlimited-SVG."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_TARGET_DIR = PROJECT_ROOT / "models" / "Unlimited-SVG"

REQUIRED_CONFIG_FILES = (
    "config.json",
    "tokenizer.json",
    "tokenizer_config.json",
)

OPTIONAL_SUPPORT_FILES = (
    "configuration.json",
    "configuration_deepseek_v2.py",
    "conversation.py",
    "deepencoder.py",
    "model.safetensors.index.json",
    "modeling_deepseekv2.py",
    "modeling_unlimitedsvg.py",
    "processor_config.json",
    "special_tokens_map.json",
)

RELEVANT_FILENAMES = set(REQUIRED_CONFIG_FILES) | set(OPTIONAL_SUPPORT_FILES)


@dataclass
class WeightsReport:
    status: str  # "ready" | "moved_and_ready" | "missing_files"
    target_dir: str
    weight_files: list[str] = field(default_factory=list)
    moved_files: list[str] = field(default_factory=list)
    existing_files: list[str] = field(default_factory=list)
    missing_files: list[str] = field(default_factory=list)
    scanned_dirs: list[str] = field(default_factory=list)
    message: str = ""

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "target_dir": self.target_dir,
            "weight_files": self.weight_files,
            "moved_files": self.moved_files,
            "existing_files": self.existing_files,
            "missing_files": self.missing_files,
            "scanned_dirs": self.scanned_dirs,
            "message": self.message,
        }


def _sha256(path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def _is_relevant_file(path: Path) -> bool:
    name = path.name
    if name.startswith("model") and name.endswith(".safetensors"):
        return True
    return name in RELEVANT_FILENAMES


def _iter_candidate_files(search_dirs: Iterable[Path], max_depth: int = 4) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()
    for base in search_dirs:
        if not base.exists() or not base.is_dir():
            continue
        base_depth = len(base.resolve().parts)
        for root, dirs, files in os.walk(base):
            root_path = Path(root)
            depth = len(root_path.resolve().parts) - base_depth
            if depth >= max_depth:
                dirs[:] = []
            # Skip hidden/system folders except .cache/huggingface
            dirs[:] = [
                d for d in dirs
                if not d.startswith(".") or d in {".cache", "huggingface", "hub"}
            ]
            for filename in files:
                candidate = root_path / filename
                if _is_relevant_file(candidate):
                    resolved = candidate.resolve()
                    if resolved not in seen:
                        seen.add(resolved)
                        found.append(resolved)
    return found


def _safe_place_file(src: Path, dst: Path, log_prefix: str = "[setup_weights]") -> str:
    """Move src into dst safely. Returns 'moved', 'already_present', or 'skipped'."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    src_resolved = src.resolve()
    dst_resolved = dst.resolve()

    if src_resolved == dst_resolved:
        return "already_present"

    if dst_resolved.exists():
        if src_resolved.stat().st_size == dst_resolved.stat().st_size:
            print(
                f"{log_prefix} Target already has {dst.name} with matching size "
                f"({dst_resolved.stat().st_size:,} bytes). Keeping existing target and leaving source untouched: {src}"
            )
            return "already_present"
        print(
            f"{log_prefix} Skipping {src} because {dst} already exists with a different size."
        )
        return "skipped"

    same_fs = src_resolved.stat().st_dev == dst_resolved.parent.stat().st_dev
    if same_fs:
        shutil.move(str(src_resolved), str(dst_resolved))
        print(f"{log_prefix} Moved {src_resolved} -> {dst_resolved}")
        return "moved"

    # Cross-device move: copy, verify size + SHA-256, then remove source
    tmp_dst = dst_resolved.with_suffix(dst_resolved.suffix + ".part")
    shutil.copy2(str(src_resolved), str(tmp_dst))
    if tmp_dst.stat().st_size != src_resolved.stat().st_size:
        tmp_dst.unlink(missing_ok=True)
        raise RuntimeError(f"Size mismatch while copying {src_resolved} to {dst_resolved}")
    if _sha256(tmp_dst) != _sha256(src_resolved):
        tmp_dst.unlink(missing_ok=True)
        raise RuntimeError(f"SHA-256 mismatch while copying {src_resolved} to {dst_resolved}")
    os.replace(tmp_dst, dst_resolved)
    print(f"{log_prefix} Verified SHA-256 copy {src_resolved} -> {dst_resolved}; removing source duplicate.")
    src_resolved.unlink()
    return "moved"


def discover_and_organize_weights(
    weights_dir: str | Path | None = None,
    target_dir: str | Path | None = None,
) -> WeightsReport:
    """Scan local folders for baidu/Unlimited-SVG weights & files and organize into target_dir."""
    target = Path(target_dir or DEFAULT_TARGET_DIR).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)

    search_dirs: list[Path] = []
    env_dir = os.environ.get("UNLIMITED_SVG_DIR")
    for candidate in (weights_dir, env_dir):
        if candidate:
            search_dirs.append(Path(candidate).expanduser())

    downloads_dir = Path.home() / "Downloads"
    if downloads_dir.exists():
        search_dirs.append(downloads_dir)

    hf_cache_dir = Path.home() / ".cache" / "huggingface" / "hub" / "models--baidu--Unlimited-SVG"
    if hf_cache_dir.exists():
        search_dirs.append(hf_cache_dir)

    # Deduplicate search_dirs while preserving order
    unique_dirs: list[Path] = []
    for d in search_dirs:
        resolved = d.resolve() if d.exists() else d
        if resolved not in unique_dirs:
            unique_dirs.append(resolved)

    moved_files: list[str] = []
    candidates = _iter_candidate_files(unique_dirs)

    for src in candidates:
        # Avoid moving random unrelated files from Downloads unless it's a safetensors shard
        # or inside an Unlimited-SVG / huggingface folder
        in_unlimited_folder = "unlimited" in str(src.parent).lower() or "huggingface" in str(src.parent).lower()
        is_weight_shard = src.name.startswith("model") and src.name.endswith(".safetensors")
        if not (is_weight_shard or in_unlimited_folder):
            continue

        dst = target / src.name
        outcome = _safe_place_file(src, dst)
        if outcome == "moved":
            moved_files.append(src.name)

    existing_files = sorted(p.name for p in target.iterdir() if p.is_file())
    weight_files = sorted(
        p.name for p in target.glob("model*.safetensors") if p.is_file()
    )

    missing_files: list[str] = []
    if not weight_files:
        missing_files.append("model*.safetensors")

    for req in REQUIRED_CONFIG_FILES:
        if not (target / req).is_file():
            missing_files.append(req)

    # Also check custom modeling code referenced by config.json
    if not (target / "modeling_unlimitedsvg.py").is_file():
        missing_files.append("modeling_unlimitedsvg.py")

    if missing_files:
        status = "missing_files"
        message = f"Missing required files in {target}: {', '.join(missing_files)}"
    elif moved_files:
        status = "moved_and_ready"
        message = f"Moved {len(moved_files)} file(s) into {target}; model files ready."
    else:
        status = "ready"
        message = f"All model weights and config/tokenizer files present in {target}."

    return WeightsReport(
        status=status,
        target_dir=str(target),
        weight_files=weight_files,
        moved_files=sorted(moved_files),
        existing_files=existing_files,
        missing_files=missing_files,
        scanned_dirs=[str(d) for d in unique_dirs],
        message=message,
    )


def print_report(report: WeightsReport) -> None:
    print("\n=== Unlimited-SVG Local Weights Report ===")
    print(f"Status       : {report.status}")
    print(f"Target Dir   : {report.target_dir}")
    print(f"Scanned Dirs : {', '.join(report.scanned_dirs) or '(none)'}")
    print(f"Weights      : {', '.join(report.weight_files) or '(none found)'}")
    if report.moved_files:
        print(f"Moved Files  : {', '.join(report.moved_files)}")
    if report.missing_files:
        print(f"Missing Files: {', '.join(report.missing_files)}")
    print(f"Summary      : {report.message}")
    print("==========================================\n")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Discover local baidu/Unlimited-SVG weights and organize into ./models/Unlimited-SVG/."
    )
    parser.add_argument(
        "--weights-dir",
        type=str,
        default=None,
        help="Optional extra directory to scan for downloaded model files.",
    )
    parser.add_argument(
        "--target-dir",
        type=str,
        default=str(DEFAULT_TARGET_DIR),
        help="Target model directory (default: ./models/Unlimited-SVG/).",
    )
    args = parser.parse_args()

    report = discover_and_organize_weights(
        weights_dir=args.weights_dir,
        target_dir=args.target_dir,
    )
    print_report(report)
    return 0 if report.status != "missing_files" else 1


if __name__ == "__main__":
    raise SystemExit(main())
