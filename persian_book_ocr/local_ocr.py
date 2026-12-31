import json
import statistics
from pathlib import Path

import cv2
import numpy as np
import PIL.Image

from ._term import c, style
from ._norm import safe_hazm_normalize
from .preprocess import preprocess_image

_SENTENCE_ENDERS = (".", "؟", "!", "»", ":", "…")


def _overlap_fraction(line_box: tuple[int, int, int, int], reg_box: tuple[float, float, float, float]) -> float:
    """Fraction of line_box area covered by reg_box."""
    lx0, ly0, lx1, ly1 = line_box
    rx0, ry0, rx1, ry1 = reg_box
    ix0, iy0 = max(lx0, rx0), max(ly0, ry0)
    ix1, iy1 = min(lx1, rx1), min(ly1, ry1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area = max(1.0, float((lx1 - lx0) * (ly1 - ly0)))
    return inter / area


def _init_local_models():
    """Load ketab-ocr LayoutDetector and khatkhan Reader (auto-fetching weights on first run)."""
    from huggingface_hub import hf_hub_download
    from huggingface_hub.errors import LocalEntryNotFoundError
    from ketab_ocr.book.models.layout_detector import LayoutDetector
    from khatkhan import models as khatkhan_models
    from khatkhan.reader import Reader

    try:
        layout_onnx = hf_hub_download(
            "iw4p/ketab-ocr", "book/layout.onnx", revision="v1.8.1", local_files_only=True
        )
    except LocalEntryNotFoundError:
        layout_onnx = hf_hub_download("iw4p/ketab-ocr", "book/layout.onnx", revision="v1.8.1")

    try:
        khatkhan_models.folder()
    except Exception:
        print(style.info("Fetching khatkhan model weights (first run)..."))
        khatkhan_models.fetch()

    layout_det = LayoutDetector(layout_onnx, threshold=0.35)
    reader = Reader(notes=True, page_numbers=True)
    return layout_det, reader


def _reconstruct_page(
    enriched: list[dict],
    img_w: int,
    img_h: int,
    normalizer=None,
) -> tuple[str, list[dict]]:
    """
    Reconstruct flowing paragraphs, headings, and footnotes from layout-tagged lines.
    Returns (content_text, filtered_lines).
    """
    body_x0s, body_x1s, body_hs = [], [], []
    for it in enriched:
        x0, y0, x1, y1 = it["box"]
        if it["role"] in ("text", "list-item", "list_item") and (x1 - x0) > img_w * 0.35:
            body_x0s.append(x0)
            body_x1s.append(x1)
            body_hs.append(y1 - y0)

    left_margin = min(body_x0s) if body_x0s else img_w * 0.12
    right_margin = max(body_x1s) if body_x1s else img_w * 0.88
    med_h = statistics.median(body_hs) if body_hs else 35.0
    y_steps = [
        enriched[i + 1]["box"][1] - enriched[i]["box"][1]
        for i in range(len(enriched) - 1)
        if 0.3 * med_h < (enriched[i + 1]["box"][1] - enriched[i]["box"][1]) < 3.0 * med_h
    ]
    med_step = statistics.median(y_steps) if y_steps else med_h * 1.35

    paras: list[str] = []
    footnotes: list[str] = []
    buf: list[str] = []
    kept_lines: list[dict] = []

    active_indices = [
        i
        for i, it in enumerate(enriched)
        if it["role"] not in ("page_header", "page_footer", "page-header", "page-footer", "picture")
    ]

    for pos, idx in enumerate(active_indices):
        it = enriched[idx]
        role = it["role"]
        txt = it["text"]
        x0, y0, x1, y1 = it["box"]

        if (txt.isdigit() or "www." in txt.lower()) and (y0 < img_h * 0.10 or y1 > img_h * 0.88):
            continue

        kept_lines.append(it)

        if "footnote" in role or (y0 > img_h * 0.78 and (txt.startswith("*") or "=" in txt[:60])):
            if buf:
                paras.append(" ".join(buf))
                buf = []
            it["role"] = "footnote"
            footnotes.append(txt)
            continue

        if role in ("section_header", "title", "heading") or "heading" in role:
            if buf:
                paras.append(" ".join(buf))
                buf = []
            paras.append(f"## {txt}")
            continue

        if "poetry" in role:
            if buf:
                paras.append(" ".join(buf))
                buf = []
            paras.append(txt)
            continue

        buf.append(txt)

        is_end = False
        if pos + 1 >= len(active_indices):
            is_end = True
        else:
            nxt = enriched[active_indices[pos + 1]]
            if nxt["role"] != role and "text" not in nxt["role"]:
                is_end = True
            else:
                nx0, ny0, nx1, ny1 = nxt["box"]
                y_gap = ny0 - y0
                if y_gap > med_step * 1.45:
                    is_end = True
                elif nx1 < right_margin - max(18, int(img_w * 0.025)):
                    is_end = True
                elif (
                    x0 > left_margin + max(25, int(img_w * 0.035))
                    and txt.rstrip(" «»\"'").endswith(_SENTENCE_ENDERS)
                ):
                    is_end = True

        if is_end:
            paras.append(" ".join(buf))
            buf = []

    if buf:
        paras.append(" ".join(buf))
    if footnotes:
        paras.append("---\n[پانویس:]\n" + "\n".join(footnotes))

    content = "\n\n".join(paras)
    if normalizer is not None and content:
        content = safe_hazm_normalize(content, normalizer)
    return content, kept_lines


def process_directory_local(
    image_dir: Path,
    output_json: Path,
    *,
    normalizer=None,
    enhance_image: bool = True,
) -> tuple[list[dict], dict]:
    """
    Extract text, structure, and word-level uncertainty from a directory of scanned
    book images using local ONNX models (ketab-ocr LayoutDetector + khatkhan Reader).
    Supports progressive resumption via `pages.json`.
    """
    pages: list[dict] = []
    if output_json.exists():
        with open(output_json, "r", encoding="utf-8") as f:
            pages = json.load(f)
        pages.sort(key=lambda p: p["id"])
        print(style.info(f"Resumed from save state — {c.BOLD}{len(pages)}{c.RESET} pages already processed."))

    pages_by_id = {page["id"]: page for page in pages}
    supported_extensions = {".jpg", ".jpeg", ".png"}
    image_files = sorted(
        [f for f in image_dir.iterdir() if f.is_file() and f.suffix.lower() in supported_extensions],
        key=lambda f: f.name,
    )
    total = len(image_files)

    layout_det = None
    reader = None
    model_name = "local-ketab-khatkhan"
    stats: dict[str, int | dict] = {model_name: 0}
    skipped_count = 0
    error_details: dict[str, int] = {}

    for idx, file in enumerate(image_files, start=1):
        page_id = file.stem
        progress = f"{c.DIM}[{idx}/{total}]{c.RESET}"

        if page_id in pages_by_id:
            print(f"{progress} {c.DIM}✔  SKIPPED {c.RESET} {c.BOLD}{page_id}{c.RESET}")
            skipped_count += 1
            continue

        if layout_det is None:
            layout_det, reader = _init_local_models()

        try:
            pil_img = PIL.Image.open(file).convert("RGB")
            if enhance_image:
                pil_img = preprocess_image(pil_img, auto_clean=True, enhance=True)
            img_w, img_h = pil_img.size

            regions = layout_det.detect(pil_img)
            bgr = cv2.cvtColor(np.asarray(pil_img), cv2.COLOR_RGB2BGR)
            k_lines = reader.read_page(bgr)

            enriched: list[dict] = []
            for ln in k_lines:
                lx0, ly0, lx1, ly1 = ln.box
                best_label = "text"
                best_ov = 0.0
                for reg in regions:
                    ov = _overlap_fraction(ln.box, reg.box)
                    if ov > best_ov and ov >= 0.35:
                        best_ov = ov
                        best_label = reg.label.lower()

                txt = ln.text.strip()
                if not txt:
                    continue

                enriched.append({
                    "box": [int(lx0), int(ly0), int(lx1), int(ly1)],
                    "text": txt,
                    "role": best_label,
                    "conf": round(float(ln.conf), 4),
                    "unsure": [list(u) if not isinstance(u, list) else u for u in (ln.unsure or [])],
                })

            content, kept_lines = _reconstruct_page(enriched, img_w, img_h, normalizer=normalizer)
            confs = [it["conf"] for it in kept_lines]
            avg_conf = sum(confs) / len(confs) if confs else 1.0
            conf_label = "HIGH" if avg_conf >= 0.85 else ("MEDIUM" if avg_conf >= 0.70 else "LOW")

            page_record = {
                "id": page_id,
                "image_filename": file.name,
                "image_size": [img_w, img_h],
                "content": content,
                "confidence": conf_label,
                "model": model_name,
                "lines": kept_lines,
                "isChecked": False,
            }
            pages.append(page_record)
            pages_by_id[page_id] = page_record
            pages.sort(key=lambda p: p["id"])
            with open(output_json, "w", encoding="utf-8") as f:
                json.dump(pages, f, ensure_ascii=False, indent=4)

            stats[model_name] += 1
            unsure_cnt = sum(len(it.get("unsure", [])) for it in kept_lines)
            print(
                f"{progress} {c.BBLUE}✔  LOCAL{c.RESET} {c.BOLD}{page_id}{c.RESET} "
                f"— lines={len(kept_lines)} avg_conf={avg_conf:.3f} unsure_spans={unsure_cnt}"
            )
        except Exception as e:
            err_msg = f"{type(e).__name__}: {e}"
            error_details[err_msg] = error_details.get(err_msg, 0) + 1
            print(f"{progress} {c.RED}✘  ERROR{c.RESET} {c.BOLD}{page_id}{c.RESET} — {e}")

    stats["__total__"] = total
    stats["__skipped__"] = skipped_count
    stats["__errors__"] = sum(error_details.values())
    stats["__error_details__"] = error_details
    return pages, stats
