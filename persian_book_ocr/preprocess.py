import argparse
from pathlib import Path

import numpy as np
import PIL.Image
import PIL.ImageEnhance
import PIL.ImageFilter
from scipy.ndimage import gaussian_filter


def _remove_dark_borders(gray: np.ndarray, max_border_frac: float = 0.06) -> tuple[np.ndarray, bool]:
    """
    Detect and whiten near-black scanner borders along the outer margins.
    A border strip is whitened only from the outer edge inward while rows/cols
    remain near-black (median < 45), so dark paper shadows are left for
    background division instead of creating a hard step.
    """
    h, w = gray.shape
    out = gray.copy()
    changed = False

    max_y = max(2, int(h * max_border_frac))
    max_x = max(2, int(w * max_border_frac))

    # Top & bottom
    top_end = 0
    for y in range(max_y):
        if np.median(out[y, :]) < 45:
            top_end = y + 1
        else:
            break
    if top_end > 0:
        out[:top_end, :] = 255
        changed = True

    bot_start = h
    for y in range(h - 1, h - 1 - max_y, -1):
        if np.median(out[y, :]) < 45:
            bot_start = y
        else:
            break
    if bot_start < h:
        out[bot_start:, :] = 255
        changed = True

    # Left & right
    left_end = 0
    for x in range(max_x):
        if np.median(out[:, x]) < 45:
            left_end = x + 1
        else:
            break
    if left_end > 0:
        out[:, :left_end] = 255
        changed = True

    right_start = w
    for x in range(w - 1, w - 1 - max_x, -1):
        if np.median(out[:, x]) < 45:
            right_start = x
        else:
            break
    if right_start < w:
        out[:, right_start:] = 255
        changed = True

    return out, changed


def _clean_bleedthrough_auto(gray: np.ndarray) -> tuple[np.ndarray, bool]:
    """
    Automatically detect thin-paper bleed-through or uneven lighting and apply
    scaled background division + soft white-point clipping only when needed.
    """
    h, w = gray.shape
    sigma = max(12.0, min(w, h) * 0.025)
    bg = gaussian_filter(gray.astype(np.float32), sigma=sigma)
    bg = np.maximum(bg, 1.0)

    norm = np.clip((gray.astype(np.float32) / bg) * 255.0, 0, 255)
    p85 = float(np.percentile(gray, 85))
    bg_std = float(np.std(bg))

    ink_count = int(np.sum(norm < 115))
    shadow_count = int(np.sum((norm >= 145) & (norm <= 220)))
    shadow_ratio = shadow_count / max(ink_count, 1)

    needs_clean = (p85 < 235.0) or (bg_std > 12.0) or (shadow_ratio > 0.35)
    if not needs_clean:
        return gray, False

    white_clip = 205.0 if shadow_ratio > 0.35 else 225.0
    cleaned = np.clip(norm * (255.0 / white_clip), 0, 255).astype(np.uint8)
    return cleaned, True


def _estimate_skew_angle(gray: np.ndarray, max_angle: float = 5.0) -> float:
    """Estimate page skew angle in degrees using horizontal projection variance."""
    h, w = gray.shape
    scale = min(1.0, 700.0 / max(w, h))
    if scale < 1.0:
        small_img = PIL.Image.fromarray(gray).resize(
            (max(1, int(w * scale)), max(1, int(h * scale))),
            PIL.Image.Resampling.BILINEAR,
        )
        small = np.asarray(small_img, dtype=np.float32)
    else:
        small = gray.astype(np.float32)

    # Ink mask (1 for dark pixels, 0 for paper)
    thresh = min(180.0, float(np.percentile(small, 25)) + 30.0)
    ink = (small < thresh).astype(np.float32)
    if float(np.sum(ink)) < 50.0:
        return 0.0

    pil_ink = PIL.Image.fromarray((ink * 255.0).astype(np.uint8))

    def score(angle: float) -> float:
        rot = np.asarray(
            pil_ink.rotate(angle, resample=PIL.Image.Resampling.BILINEAR, fillcolor=0),
            dtype=np.float32,
        )
        row_sums = rot.sum(axis=1)
        return float(np.var(row_sums))

    coarse_angles = np.arange(-max_angle, max_angle + 0.01, 0.5)
    best_angle = max(coarse_angles, key=score)

    fine_angles = np.arange(best_angle - 0.4, best_angle + 0.41, 0.1)
    best_angle = max(fine_angles, key=score)
    return float(best_angle)


def _deskew(gray: np.ndarray, min_angle: float = 0.3) -> tuple[np.ndarray, float]:
    """Deskew grayscale image if detected skew exceeds min_angle degrees."""
    angle = _estimate_skew_angle(gray)
    if abs(angle) < min_angle:
        return gray, 0.0
    rotated = PIL.Image.fromarray(gray).rotate(
        angle,
        resample=PIL.Image.Resampling.BICUBIC,
        fillcolor=255,
    )
    return np.asarray(rotated, dtype=np.uint8), round(angle, 2)


def preprocess_image(
    image: PIL.Image.Image,
    *,
    auto_clean: bool = True,
    enhance: bool = True,
) -> PIL.Image.Image:
    """
    Preprocess a scanned book page for OCR:
    1. Auto-clean (when auto_clean=True):
       - Remove dark scanner borders on outer margins.
       - Auto-detect & suppress thin-paper bleed-through / uneven lighting.
       - Auto-deskew tilted pages (>= 0.3 degrees).
    2. Mild contrast boost & unsharp mask (when enhance=True) applied *after*
       bleed-through cleanup so shadows are not amplified.
    """
    if auto_clean:
        gray = np.asarray(image.convert("L"), dtype=np.uint8)
        gray, _ = _remove_dark_borders(gray)
        gray, _ = _clean_bleedthrough_auto(gray)
        gray, _ = _deskew(gray)
        out = PIL.Image.fromarray(gray, mode="L").convert("RGB")
    else:
        out = image.convert("RGB") if image.mode != "RGB" else image

    if enhance:
        out = PIL.ImageEnhance.Contrast(out).enhance(1.3)
        out = out.filter(PIL.ImageFilter.UnsharpMask(radius=1.5, percent=110, threshold=3))

    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Auto-preprocess scanned book images for OCR.")
    parser.add_argument("inputs", nargs="+", help="Input image path(s) or folder.")
    parser.add_argument("-o", "--out", required=True, help="Output directory.")
    parser.add_argument("--no-enhance", action="store_true", help="Skip contrast/sharpen step.")
    args = parser.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    paths: list[Path] = []
    for inp in args.inputs:
        p = Path(inp)
        if p.is_dir():
            paths.extend(sorted(f for f in p.iterdir() if f.suffix.lower() in {".jpg", ".jpeg", ".png"}))
        elif p.is_file():
            paths.append(p)

    for p in paths:
        img = PIL.Image.open(p)
        cleaned = preprocess_image(img, auto_clean=True, enhance=not args.no_enhance)
        out_path = out_dir / f"{p.stem}_clean.png"
        cleaned.save(out_path)
        print(f"Saved: {out_path}")


if __name__ == "__main__":
    main()
