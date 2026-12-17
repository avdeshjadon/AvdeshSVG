"""Offline-first baidu/Unlimited-SVG converter with CUDA / MPS / CPU support."""

from __future__ import annotations

import contextlib
import math
import re
import sys
import threading
import time
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Iterator

import torch
from PIL import Image, ImageOps
from safetensors import safe_open
from safetensors.torch import load_file
from transformers import AutoModel, AutoTokenizer, TextIteratorStreamer

from setup_weights import DEFAULT_TARGET_DIR, REQUIRED_CONFIG_FILES

# PyTorch >=2.16 removed torch.jit.script, which deepencoder.py uses as a decorator.
if not hasattr(torch.jit, "script"):
    torch.jit.script = lambda fn, *args, **kwargs: fn  # type: ignore[attr-defined]

SVG_PATTERN = re.compile(r"<svg\b.*?</svg>", re.DOTALL | re.IGNORECASE)
IMAGE_TOKEN = "<image>"
IMAGE_TOKEN_ID = 128815
BOS_TOKEN_ID = 0
STOP_STR = "<｜end▁of▁sentence｜>"


def detect_device_and_dtype() -> tuple[torch.device, torch.dtype]:
    """Select best available device and matching floating-point dtype."""
    if torch.cuda.is_available():
        return torch.device("cuda"), torch.bfloat16
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return torch.device("mps"), torch.float16
    return torch.device("cpu"), torch.float32


def flatten_alpha(image: Image.Image) -> Image.Image:
    """Composite transparent images onto a solid white RGB background."""
    if image.mode not in ("RGBA", "LA", "PA") and "transparency" not in image.info:
        return image.convert("RGB")
    rgba = image.convert("RGBA")
    white = Image.new("RGB", rgba.size, (255, 255, 255))
    white.paste(rgba, mask=rgba.getchannel("A"))
    return white


def prepare_image(image_bytes: bytes, target_size: int = 2048) -> Image.Image:
    """Normalize orientation, flatten alpha onto white, and pad to 2048x2048."""
    with Image.open(BytesIO(image_bytes)) as img:
        transposed = ImageOps.exif_transpose(img)
        rgb = flatten_alpha(transposed)
        return ImageOps.pad(
            rgb,
            (target_size, target_size),
            method=Image.Resampling.BICUBIC,
            color=(127, 127, 127),
        )


def extract_svg(raw_output: str) -> str:
    """Extract the <svg>...</svg> block from raw model output."""
    match = SVG_PATTERN.search(raw_output)
    if match:
        return match.group(0).strip()
    # Handle truncated output that starts with <svg but didn't emit </svg>
    start = raw_output.lower().find("<svg")
    if start != -1:
        return raw_output[start:].strip() + "\n</svg>"
    raise ValueError("Model output did not contain a valid <svg>...</svg> block.")


def build_partial_svg(raw_text: str) -> tuple[str | None, int]:
    """Build a renderable partial SVG from streamed tokens and count completed elements."""
    start = raw_text.lower().find("<svg")
    if start == -1:
        return None, 0

    sub = raw_text[start:]
    open_end = sub.find(">")
    if open_end == -1:
        return None, 0

    last_gt = sub.rfind(">")
    safe = sub[: last_gt + 1]
    lower_safe = safe.lower()
    end_idx = lower_safe.rfind("</svg>")
    if end_idx != -1:
        safe = safe[: end_idx + 6]
    else:
        open_g = sum(
            1
            for m in re.finditer(r"<g(?:\s+[^>]*)?>", safe, re.IGNORECASE)
            if not m.group(0).endswith("/>")
        )
        close_g = len(re.findall(r"</g>", safe, re.IGNORECASE))
        safe = safe + ("</g>" * max(0, open_g - close_g)) + "\n</svg>"

    elem_count = len(re.findall(r"<(path|circle|rect|ellipse|polygon|polyline|line|text)\b", safe, re.IGNORECASE))
    return safe, elem_count


@contextlib.contextmanager
def _non_cuda_shim(device: torch.device):
    """Redirect hardcoded .cuda() calls inside modeling_unlimitedsvg.py on MPS/CPU."""
    if device.type == "cuda":
        yield
        return

    original_cuda = torch.Tensor.cuda

    def _to_target_device(self: torch.Tensor, *args: Any, **kwargs: Any) -> torch.Tensor:
        return self.to(device)

    torch.Tensor.cuda = _to_target_device  # type: ignore[method-assign]
    try:
        yield
    finally:
        torch.Tensor.cuda = original_cuda  # type: ignore[method-assign]


class UnlimitedSVGConverter:
    """Lazy-loading, strictly offline wrapper around baidu/Unlimited-SVG."""

    def __init__(self, model_dir: str | Path = DEFAULT_TARGET_DIR) -> None:
        self.model_dir = Path(model_dir).expanduser().resolve()
        self.device, self.dtype = detect_device_and_dtype()
        self._lock = threading.Lock()
        self._tokenizer: Any = None
        self._model: Any = None
        self._model_module: Any = None

    @property
    def is_loaded(self) -> bool:
        return self._model is not None and self._tokenizer is not None

    def validate_local_files(self) -> list[str]:
        """Return a list of missing required local files (empty if complete)."""
        missing: list[str] = []
        if not list(self.model_dir.glob("model*.safetensors")):
            missing.append("model*.safetensors")
        for name in (*REQUIRED_CONFIG_FILES, "modeling_unlimitedsvg.py"):
            if not (self.model_dir / name).is_file():
                missing.append(name)
        return missing

    def load(self) -> None:
        """Load tokenizer and model strictly from local files (no network)."""
        if self.is_loaded:
            return

        with self._lock:
            if self.is_loaded:
                return

            missing = self.validate_local_files()
            if missing:
                raise FileNotFoundError(
                    f"Cannot load Unlimited-SVG from {self.model_dir}; "
                    f"missing required local file(s): {', '.join(missing)}"
                )

            model_path_str = str(self.model_dir)
            tokenizer = AutoTokenizer.from_pretrained(
                model_path_str,
                trust_remote_code=True,
                local_files_only=True,
            )

            options: dict[str, Any] = {"low_cpu_mem_usage": True}
            weights = sorted(self.model_dir.glob("model*.safetensors"))
            if len(weights) == 1:
                with safe_open(str(weights[0]), framework="pt", device="cpu") as shard:
                    if shard.metadata() is None:
                        options = {
                            "low_cpu_mem_usage": False,
                            "state_dict": load_file(str(weights[0])),
                        }

            model = AutoModel.from_pretrained(
                model_path_str,
                trust_remote_code=True,
                local_files_only=True,
                use_safetensors=True,
                torch_dtype=self.dtype,
                attn_implementation="eager",
                **options,
            )
            model = model.eval().to(self.device)

            self._tokenizer = tokenizer
            self._model = model
            self._model_module = sys.modules[model.__class__.__module__]

    def _prepare_inputs(
        self, prepared_path: Path
    ) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
        """Tokenize prompt and preprocess image tensors for the active device/dtype."""
        mod = self._model_module
        tokenizer = self._tokenizer

        conversation = [
            {
                "role": "<|User|>",
                "content": "<image> SVG:",
                "images": [str(prepared_path)],
            },
            {"role": "<|Assistant|>", "content": ""},
        ]
        prompt = mod.format_messages(
            conversations=conversation,
            sft_format="plain",
            system_prompt="",
        )

        patch_size = 16
        downsample_ratio = 4
        base_size = 2048
        image_size = 2048

        images = mod.load_pil_images(conversation)
        image_transform = mod.BasicImageTransform(
            mean=(0.5, 0.5, 0.5),
            std=(0.5, 0.5, 0.5),
            normalize=True,
        )

        text_splits = prompt.split(IMAGE_TOKEN)
        images_list: list[torch.Tensor] = []
        images_seq_mask: list[bool] = []
        tokenized_str: list[int] = []
        images_spatial_crop: list[list[int]] = []

        for text_sep, image in zip(text_splits, images):
            tokenized_sep = mod.text_encode(tokenizer, text_sep, bos=False, eos=False)
            tokenized_str += tokenized_sep
            images_seq_mask += [False] * len(tokenized_sep)

            global_view = ImageOps.pad(
                image,
                (image_size, image_size),
                color=tuple(int(x * 255) for x in image_transform.mean),
            )
            images_list.append(image_transform(global_view).to(self.dtype))
            images_spatial_crop.append([1, 1])

            num_queries = math.ceil((image_size // patch_size) / downsample_ratio)
            tokenized_image = ([IMAGE_TOKEN_ID] * num_queries + [IMAGE_TOKEN_ID]) * num_queries
            tokenized_image += [IMAGE_TOKEN_ID]
            tokenized_str += tokenized_image
            images_seq_mask += [True] * len(tokenized_image)

        tokenized_sep = mod.text_encode(tokenizer, text_splits[-1], bos=False, eos=False)
        tokenized_str += tokenized_sep
        images_seq_mask += [False] * len(tokenized_sep)

        tokenized_str = [BOS_TOKEN_ID] + tokenized_str
        images_seq_mask = [False] + images_seq_mask

        input_ids = torch.LongTensor(tokenized_str).unsqueeze(0).to(self.device)
        seq_mask_tensor = torch.tensor(images_seq_mask, dtype=torch.bool).unsqueeze(0).to(self.device)
        images_ori = torch.stack(images_list, dim=0).to(self.device)
        images_crop = torch.zeros((1, 3, base_size, base_size), dtype=self.dtype, device=self.device)
        spatial_crop_tensor = torch.tensor(images_spatial_crop, dtype=torch.long)
        return input_ids, seq_mask_tensor, images_ori, images_crop, spatial_crop_tensor

    def _run_device_aware_infer(self, prepared_path: Path) -> str:
        """Run Unlimited-SVG generation using the active device and dtype."""
        tokenizer = self._tokenizer
        model = self._model
        input_ids, seq_mask_tensor, images_ori, images_crop, spatial_crop_tensor = (
            self._prepare_inputs(prepared_path)
        )

        autocast_ctx = (
            torch.autocast("cuda", dtype=torch.bfloat16)
            if self.device.type == "cuda"
            else contextlib.nullcontext()
        )

        with _non_cuda_shim(self.device), torch.inference_mode(), autocast_ctx:
            output_ids = model.generate(
                input_ids,
                images=[(images_crop, images_ori)],
                images_seq_mask=seq_mask_tensor,
                images_spatial_crop=spatial_crop_tensor,
                eos_token_id=tokenizer.eos_token_id,
                max_new_tokens=30000,
                no_repeat_ngram_size=0,
                do_sample=False,
                repetition_penalty=1,
                use_cache=True,
            )

        raw = tokenizer.decode(output_ids[0, input_ids.shape[1] :])
        if raw.endswith(STOP_STR):
            raw = raw[: -len(STOP_STR)]
        return raw.strip()

    def convert(self, image_bytes: bytes) -> dict[str, Any]:
        """Convert raster image bytes (PNG/JPG/WebP) into clean SVG text."""
        t0 = time.perf_counter()
        self.load()

        padded = prepare_image(image_bytes, target_size=2048)
        with TemporaryDirectory() as tmp_dir:
            prepared_path = Path(tmp_dir) / "input.png"
            padded.save(prepared_path, format="PNG")
            raw_output = self._run_device_aware_infer(prepared_path)

        svg = extract_svg(raw_output)
        elapsed = round(time.perf_counter() - t0, 2)
        return {
            "svg": svg,
            "elapsed_seconds": elapsed,
            "device": str(self.device),
            "dtype": str(self.dtype).replace("torch.", ""),
        }

    def convert_stream(self, image_bytes: bytes) -> Iterator[dict[str, Any]]:
        """Stream live partial SVGs as the model generates elements."""
        t0 = time.perf_counter()
        if not self.is_loaded:
            yield {
                "type": "status",
                "stage": "loading",
                "message": "Loading local model weights (~1 min first time)…",
            }
            self.load()

        yield {
            "type": "status",
            "stage": "preparing",
            "message": "Preprocessing image (2048×2048)…",
        }
        padded = prepare_image(image_bytes, target_size=2048)

        with TemporaryDirectory() as tmp_dir:
            prepared_path = Path(tmp_dir) / "input.png"
            padded.save(prepared_path, format="PNG")
            input_ids, seq_mask_tensor, images_ori, images_crop, spatial_crop_tensor = (
                self._prepare_inputs(prepared_path)
            )

            streamer = TextIteratorStreamer(
                self._tokenizer,
                skip_prompt=True,
                skip_special_tokens=False,
            )
            gen_error: list[BaseException] = []

            def _worker() -> None:
                autocast_ctx = (
                    torch.autocast("cuda", dtype=torch.bfloat16)
                    if self.device.type == "cuda"
                    else contextlib.nullcontext()
                )
                try:
                    with _non_cuda_shim(self.device), torch.inference_mode(), autocast_ctx:
                        self._model.generate(
                            input_ids,
                            images=[(images_crop, images_ori)],
                            images_seq_mask=seq_mask_tensor,
                            images_spatial_crop=spatial_crop_tensor,
                            eos_token_id=self._tokenizer.eos_token_id,
                            streamer=streamer,
                            max_new_tokens=30000,
                            no_repeat_ngram_size=0,
                            do_sample=False,
                            repetition_penalty=1,
                            use_cache=True,
                        )
                except BaseException as exc:  # pragma: no cover - surfaced to caller
                    gen_error.append(exc)

            yield {
                "type": "status",
                "stage": "generating",
                "message": "Generating SVG shapes live…",
            }

            thread = threading.Thread(target=_worker, daemon=True)
            thread.start()

            accumulated = ""
            last_emit = 0.0
            last_elem_count = -1

            for chunk in streamer:
                accumulated += chunk
                if accumulated.endswith(STOP_STR):
                    accumulated = accumulated[: -len(STOP_STR)]

                now = time.perf_counter()
                partial_svg, elem_count = build_partial_svg(accumulated)
                if partial_svg and (elem_count > last_elem_count or now - last_emit >= 0.35):
                    last_emit = now
                    last_elem_count = elem_count
                    yield {
                        "type": "progress",
                        "svg": partial_svg,
                        "elements": elem_count,
                        "elapsed_seconds": round(now - t0, 1),
                    }

            thread.join()
            if gen_error:
                raise gen_error[0]

        svg = extract_svg(accumulated.strip())
        elapsed = round(time.perf_counter() - t0, 2)
        yield {
            "type": "done",
            "svg": svg,
            "elapsed_seconds": elapsed,
            "device": str(self.device),
            "dtype": str(self.dtype).replace("torch.", ""),
        }
