"""
image_providers/pollinations.py — free Pollinations.ai image provider.

No API key required (free tier: 1 image per 45s per network/IP).
Uses GET https://image.pollinations.ai/prompt/<encoded>?width=...&height=...&nologo=true
"""

import io
import os
import time
import urllib.parse
import uuid
from datetime import datetime
from pathlib import Path

import requests
from PIL import Image

import config
from net import HttpError, with_retry

from .base import ImageProvider, ImageRequest, ImageResult

BASE_URL = "https://image.pollinations.ai/prompt/"
MAX_PROMPT_CHARS = 1000
MIN_IMAGE_BYTES = 10 * 1024
TIMEOUT_SECONDS = 90


def _safe_error(exc: Exception) -> str:
    message = str(exc).split("?", 1)[0]
    return f"{type(exc).__name__}: {message[:200]}"


def _extension(data: bytes) -> str:
    return ".png" if data.startswith(b"\x89PNG\r\n\x1a\n") else ".jpg"


def _atomic_save(data: bytes) -> str:
    images_dir = Path(config.IMAGES_DIR)
    tmp_dir = Path(config.TMP_DIR)
    images_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    name = f"pollinations_{stamp}_{uuid.uuid4().hex[:6]}{_extension(data)}"
    tmp_path = tmp_dir / f".{name}.part"
    final_path = images_dir / name

    tmp_path.write_bytes(data)
    os.replace(tmp_path, final_path)
    return str(final_path)


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, HttpError):
        return exc.status in (429, 502, 503, 504)
    return isinstance(exc, (TimeoutError, ConnectionError, OSError))


class PollinationsProvider(ImageProvider):
    name = "pollinations"

    def generate(self, request: ImageRequest) -> ImageResult:
        started = time.monotonic()
        prompt_text = (request.prompt or "").strip()
        if not prompt_text:
            return ImageResult(
                ok=False,
                provider=self.name,
                model="pollinations-default",
                seed=request.seed,
                error="prompt must be a non-empty string",
                status="failed",
            )

        # Keep URL safely within HTTP proxy/CDN limits without altering the character wording.
        clipped = prompt_text[:MAX_PROMPT_CHARS]
        encoded = urllib.parse.quote(clipped, safe="")
        params = {
            "width": request.width or 768,
            "height": request.height or 1024,
            "nologo": "true",
        }
        if request.seed not in (None, ""):
            params["seed"] = str(request.seed)
        url = f"{BASE_URL}{encoded}?{urllib.parse.urlencode(params)}"
        headers = {"User-Agent": "Mozilla/5.0"}

        metadata = {
            "prompt": clipped,
            "prompt_truncated": len(prompt_text) > MAX_PROMPT_CHARS,
            "width": params["width"],
            "height": params["height"],
            "reference_images_supported": False,
        }

        def failed(error: str) -> ImageResult:
            metadata["duration"] = round(time.monotonic() - started, 3)
            return ImageResult(
                ok=False,
                provider=self.name,
                model="pollinations-default",
                seed=request.seed,
                metadata=metadata,
                error=error,
                status="failed",
            )

        def do_call() -> bytes:
            resp = requests.get(url, headers=headers, timeout=TIMEOUT_SECONDS)
            if resp.status_code != 200:
                raise HttpError(resp.status_code, getattr(resp, "text", ""), BASE_URL)
            return resp.content

        try:
            data = with_retry(
                do_call,
                attempts=2,
                base_ms=2000,
                label="pollinations.generate",
                is_retryable=_is_retryable,
            )
        except Exception as exc:  # noqa: BLE001
            return failed(_safe_error(exc))

        if len(data) < MIN_IMAGE_BYTES:
            return failed(f"image too small ({len(data)} bytes)")

        try:
            img = Image.open(io.BytesIO(data))
            img.verify()
        except Exception as exc:  # noqa: BLE001
            return failed(f"invalid image data: {_safe_error(exc)}")

        path = _atomic_save(data)
        metadata.update({
            "duration": round(time.monotonic() - started, 3),
            "bytes": len(data),
        })
        return ImageResult(
            ok=True,
            path=path,
            provider=self.name,
            model="pollinations-default",
            seed=request.seed,
            metadata=metadata,
            status="generated",
        )
