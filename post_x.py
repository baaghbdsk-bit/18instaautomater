"""
post_x.py — Daily character-consistent X (Twitter) poster.

Uses ``character/profile.py`` + ``character/variations.py`` to pick a fresh
outfit/expression/setting, generates a reference-conditioned image via
``fal_kontext`` (falling back to configured ``IMAGE_PROVIDER``), and posts
directly to X via Playwright + ``x_session/cookies.json``.

Usage:
    python post_x.py --dry-run
    python post_x.py
"""

import argparse
import base64
import json
import os
import random
import sys
from pathlib import Path
from typing import Optional

from character.profile import MASTER_PROFILE
from character.variations import build_prompt, select_variation
from image_providers import ImageRequest, get_provider

ROOT = Path(__file__).resolve().parent
X_SESSION_DIR = ROOT / "x_session"
X_COOKIES_FILE = X_SESSION_DIR / "cookies.json"
X_HISTORY_FILE = ROOT / "data" / "x_history.json"

CAPTIONS = [
    "VIP booth energy tonight 🥂 Rate the fit 1-10 👇",
    "Out past 2am again—who's still awake? 👀",
    "Dressed for trouble, staying for the music 🔥",
    "Be honest—would you buy me a drink or just stare?",
    "Too much energy to stay home tonight ✨",
    "Afterparty mood. Yes or no on this dress? 😉",
    "Caught the right flash before hitting the club.",
    "Late night, loud music, zero regrets.",
]


def _load_used_keys() -> list:
    try:
        if X_HISTORY_FILE.exists():
            data = json.loads(X_HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data[-10:]
    except Exception:
        pass
    return []


def _record_used_key(key: str) -> None:
    try:
        X_HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
        keys = _load_used_keys()
        keys.append(key)
        X_HISTORY_FILE.write_text(json.dumps(keys[-20:], indent=2), encoding="utf-8")
    except Exception:
        pass


def restore_x_cookies() -> bool:
    """Decode X_COOKIES_BASE64 env var into x_session/cookies.json if present."""
    b64 = os.getenv("X_COOKIES_BASE64", "").strip()
    if b64:
        X_SESSION_DIR.mkdir(parents=True, exist_ok=True)
        X_COOKIES_FILE.write_bytes(base64.b64decode(b64))
    return X_COOKIES_FILE.exists()


def _pick_caption() -> str:
    return random.choice(CAPTIONS)


def _is_blank_or_black(path: Path) -> bool:
    """Detect solid-black (safety-filtered) or flat images using pixel std deviation."""
    try:
        from PIL import Image, ImageStat
        with Image.open(path) as im:
            stat = ImageStat.Stat(im.convert("RGB"))
            return max(stat.stddev) < 8.0
    except Exception:
        return True


EDITORIAL_OUTFITS = [
    ("fitted emerald satin slip dress", "warm golden hour rooftop terrace", "relaxed over-the-shoulder glance with a playful smile"),
    ("burgundy off-shoulder midi dress", "dimly lit upscale lounge", "leaning slightly forward with a confident smirk"),
    ("sleek black ribbed top and high-waisted tailored trousers", "sunlit minimalist apartment window", "hand resting lightly near collarbone, warm eye contact"),
    ("soft cream cashmere cardigan over a fitted camisole", "cozy cafe corner with warm bokeh", "candid laugh looking toward the camera"),
    ("cobalt blue fitted sundress with delicate gold jewelry", "Mediterranean coastal balcony at sunset", "chin tilted slightly up, breezy natural hair"),
]


def _editorial_glamour_prompt(variation, idx: int = 0) -> str:
    """Clean editorial fashion/glamour prompt that passes NVIDIA NIM without black-out."""
    outfit, env, pose = EDITORIAL_OUTFITS[idx % len(EDITORIAL_OUTFITS)]
    return (
        "Candid editorial portrait photograph of a 25-year-old South Asian woman, "
        "light hazel-green eyes, soft freckles across nose and cheeks, small silver nose ring, "
        "long wavy dark brown hair, natural skin texture with visible pores, "
        "curvy hourglass figure, confident warm expression. "
        f"Wearing {outfit}, {pose}, in a {env}, "
        "shot on 50mm f/1.8 lens, natural depth of field, realistic fashion photography."
    )


def generate_character_image(provider_name: Optional[str] = None, idx: int = 0) -> Path:
    variation = select_variation(_load_used_keys())
    default_chain = ["pollinations", "perchance", "nvidia"] if os.getenv("NVIDIA_API_KEY") else ["pollinations", "perchance"]
    candidates = [provider_name] if provider_name else default_chain
    errors = []
    for name in candidates:
        prompt = _editorial_glamour_prompt(variation, idx=idx) if name == "nvidia" else build_prompt(MASTER_PROFILE, variation)
        req = ImageRequest(
            prompt=prompt,
            negative_prompt=MASTER_PROFILE.negative_prompt_text(),
            aspect_ratio="3:4",
            width=832,
            height=1152,
            reference_images=list(MASTER_PROFILE.reference_images),
        )
        provider = get_provider(name)
        res = provider.generate(req)
        if res.ok and res.path:
            out = Path(res.path)
            if _is_blank_or_black(out):
                out.unlink(missing_ok=True)
                errors.append(f"{provider.name}: returned solid black/blank frame (safety filtered)")
                continue
            _record_used_key(variation.key)
            return out
        errors.append(f"{provider.name}: {res.error}")
    raise RuntimeError("All free image providers failed -> " + " | ".join(errors))


def post_to_x(text: str, media_path: Path, dry_run: bool = False) -> bool:
    if dry_run:
        print(f"[DRY RUN] Would post to X:\n  Caption: {text}\n  Media:   {media_path}")
        return True

    if not restore_x_cookies():
        raise RuntimeError("X session cookies missing (set X_COOKIES_BASE64 or x_session/cookies.json)")

    from playwright.sync_api import sync_playwright

    raw_state = json.loads(X_COOKIES_FILE.read_text(encoding="utf-8"))
    args = [
        "--disable-blink-features=AutomationControlled",
        "--no-sandbox",
        "--disable-infobars",
    ]
    user_agent = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=args)
        if isinstance(raw_state, dict) and "cookies" in raw_state:
            ctx = browser.new_context(
                storage_state=str(X_COOKIES_FILE),
                viewport={"width": 1280, "height": 850},
                user_agent=user_agent,
            )
        else:
            ctx = browser.new_context(viewport={"width": 1280, "height": 850}, user_agent=user_agent)
            ctx.add_cookies(raw_state)
        page = ctx.new_page()
        page.goto("https://x.com/compose/post", timeout=35000, wait_until="domcontentloaded")
        try:
            page.wait_for_selector('[data-testid="tweetTextarea_0"], div[role="textbox"]', timeout=20000)
        except Exception:
            if "login" in page.url.lower() or "i/flow" in page.url.lower():
                browser.close()
                raise RuntimeError(f"X session expired or redirected to login ({page.url}). Re-run x_login.py and update X_COOKIES_BASE64.")
            print(f"[!] Compose box not found at {page.url} ({page.title()}); retrying via x.com/home...")
            page.goto("https://x.com/home", timeout=25000, wait_until="domcontentloaded")
            try:
                page.wait_for_selector('[data-testid="tweetTextarea_0"], div[role="textbox"]', timeout=15000)
            except Exception as exc:
                url_now, title_now = page.url, page.title()
                browser.close()
                raise RuntimeError(f"X compose editor unavailable at {url_now} ({title_now}): {exc}") from exc

        textbox = page.locator('[data-testid="tweetTextarea_0"], div[role="textbox"]').first
        textbox.click()
        textbox.fill(text)
        page.wait_for_timeout(1000)

        file_input = page.locator('input[type="file"][data-testid="fileInput"], input[type="file"]').first
        file_input.set_input_files(str(media_path.resolve()))
        page.wait_for_timeout(4000)

        post_btn = page.locator('[data-testid="tweetButton"], [data-testid="tweetButtonInline"]').first
        post_btn.click(force=True, timeout=8000)
        page.wait_for_timeout(5000)
        browser.close()
    print(f"[+] Posted to X: {text} ({media_path.name})")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Daily character-consistent X poster")
    parser.add_argument("--dry-run", action="store_true", help="Generate image without posting to X")
    parser.add_argument("--provider", default=None, help="Override image provider (e.g. fal_kontext)")
    parser.add_argument("--caption", default=None, help="Optional custom X caption")
    parser.add_argument("--count", type=int, default=1, help="Number of variations to generate (dry-run review)")
    args = parser.parse_args()

    total = max(1, min(args.count, 5)) if args.dry_run else 1
    for i in range(total):
        img_path = generate_character_image(provider_name=args.provider, idx=i)
        caption = args.caption or _pick_caption()
        post_to_x(caption, img_path, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
