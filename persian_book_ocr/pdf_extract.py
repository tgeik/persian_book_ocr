import argparse
import html as html_mod
import json
import re
import shutil
import statistics
import subprocess
import tempfile
import unicodedata
import zipfile
from collections import Counter
from pathlib import Path

import pymupdf

from ._term import c, style
from .stitcher import stitch_json_file

# Final and isolated Arabic Presentation Forms-B of dual-joining letters.
# When one of these appears immediately before another Arabic/Persian letter,
# the PDF rendered them disconnected, indicating a ZWNJ (U+200C).
_FINAL_OR_ISOLATED_JOINERS = set(
    "ﺏﺐ" "ﭖﭗ" "ﺕﺖ" "ﺙﺚ" "ﺝﺞ" "ﭺﭻ" "ﺡﺢ" "ﺥﺦ"
    "ﺱﺲ" "ﺵﺶ" "ﺹﺺ" "ﺽﺾ" "ﻁﻂ" "ﻅﻆ" "ﻉﻊ" "ﻍﻎ"
    "ﻑﻒ" "ﻕﻖ" "ﻙﻚ" "ﮎﮏ" "ﮒﮓ" "ﻝﻞ" "ﻡﻢ" "ﻥﻦ"
    "ﻩﻪ" "ﻱﻲ" "ﻯﻰ" "ﺉﺊ" "ﯼﯽ"
)

_SENTENCE_ENDERS = (".", "؟", "!", "»", ":")


def _is_arabic_letter(ch: str) -> bool:
    code = ord(ch)
    return (
        0x0621 <= code <= 0x064A
        or 0x0671 <= code <= 0x06D3
        or 0xFB50 <= code <= 0xFDFF
        or 0xFE70 <= code <= 0xFEFF
    )


def restore_zwnj_before_nfkc(text: str) -> str:
    """Restore ZWNJ (U+200C) between disconnected presentation-form letters before NFKC."""
    out: list[str] = []
    n = len(text)
    for i, ch in enumerate(text):
        out.append(ch)
        if ch in _FINAL_OR_ISOLATED_JOINERS and i + 1 < n and _is_arabic_letter(text[i + 1]):
            out.append("\u200c")
    return "".join(out)


def _get_hazm_normalizer(use_hazm: bool = True):
    if not use_hazm:
        return None
    try:
        import hazm
        return hazm.Normalizer(remove_diacritics=False, correct_spacing=True)
    except ImportError:
        print(style.warn("hazm not installed; normalizing with NFKC only."))
        return None


def normalize_persian(text: str, normalizer=None) -> str:
    """Restore ZWNJs, apply NFKC, optionally run hazm, and fix spaced diacritics / heh-hamza."""
    restored = restore_zwnj_before_nfkc(text)
    nfkc = unicodedata.normalize("NFKC", restored)
    if normalizer is not None:
        nfkc = normalizer.normalize(nfkc)
    # Attach combining diacritics that had a stray space/ZWNJ before them
    nfkc = re.sub(r"[ \t\u200c]+([\u064B-\u065F\u0670]+)", r"\1", nfkc)
    # Convert Arabic Heh-with-Yeh-above (U+06C0, from U+FBA4/U+FBA5) to standard Persian هٔ
    nfkc = re.sub(r"[ \t\u200c]*\u06c0", "\u0647\u0654", nfkc)
    return nfkc.strip()


def _line_match_key(text: str) -> str:
    """Return a whitespace/ZWNJ-insensitive key for matching lines across extractors."""
    return re.sub(r"[\s\u200c]+", "", text)[-24:]


def _extract_pymupdf_visual_lines(
    page: pymupdf.Page,
    normalizer=None,
    watermarks: set[str] | None = None,
    repeated_hf: set[tuple[int, str]] | None = None,
) -> list[dict]:
    """Group non-rotated PyMuPDF text spans on a page into visual lines ordered top-to-bottom."""
    d = page.get_text("dict")
    raw_lines = []
    for block in d["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            dir_v = line.get("dir", (1.0, 0.0))
            if abs(dir_v[1]) > 0.05 or dir_v[0] < 0.99:
                continue  # Skip rotated/diagonal/vertical watermarks
            txt = "".join(s["text"] for s in line["spans"])
            if not txt.strip():
                continue
            x0, y0, x1, y1 = line["bbox"]
            is_bold = all("Bold" in s["font"] for s in line["spans"] if s["text"].strip())
            max_size = max((s["size"] for s in line["spans"] if s["text"].strip()), default=10.0)
            raw_lines.append((y0, y1, x0, x1, txt, is_bold, max_size))

    raw_lines.sort(key=lambda item: (round(item[0] / 3.0), -item[3]))
    visual_lines: list[dict] = []
    for y0, y1, x0, x1, txt, is_bold, max_size in raw_lines:
        if visual_lines and abs(visual_lines[-1]["y0"] - y0) <= 3.0:
            cur = visual_lines[-1]
            cur["segments"].append((x0, x1, txt))
            cur["x0"] = min(cur["x0"], x0)
            cur["x1"] = max(cur["x1"], x1)
            cur["y0"] = min(cur["y0"], y0)
            cur["y1"] = max(cur["y1"], y1)
            cur["is_bold"] = cur["is_bold"] and is_bold
            cur["size"] = max(cur["size"], max_size)
        else:
            visual_lines.append({
                "y0": y0,
                "y1": y1,
                "x0": x0,
                "x1": x1,
                "segments": [(x0, x1, txt)],
                "is_bold": is_bold,
                "size": max_size,
            })

    cleaned: list[dict] = []
    for vl in visual_lines:
        vl["segments"].sort(key=lambda s: -s[1])
        text = normalize_persian("".join(s[2] for s in vl["segments"]), normalizer)
        if not text:
            continue
        if watermarks and text in watermarks:
            continue
        if repeated_hf:
            y_bucket = round(vl["y0"] / 5.0) * 5
            hf_key = (y_bucket, "<NUM>" if text.isdigit() else text)
            if hf_key in repeated_hf:
                continue
        vl["text"] = text
        cleaned.append(vl)
    return cleaned


def _detect_watermarks_and_headers(
    doc: pymupdf.Document, normalizer=None
) -> tuple[set[str], set[tuple[int, str]]]:
    """
    Detect rotated/vertical watermark strings and repeated running headers/footers/page numbers.
    """
    watermarks: set[str] = set()
    y_text_counts: Counter[tuple[int, str]] = Counter()
    sample_pages = min(40, len(doc))

    for pno in range(sample_pages):
        page = doc[pno]
        d = page.get_text("dict")
        # Collect rotated watermarks directly
        for block in d["blocks"]:
            if block.get("type") != 0:
                continue
            for line in block["lines"]:
                dir_v = line.get("dir", (1.0, 0.0))
                if abs(dir_v[1]) > 0.05 or dir_v[0] < 0.99:
                    raw = "".join(s["text"] for s in line["spans"]).strip()
                    t = normalize_persian(raw, normalizer)
                    if t:
                        watermarks.add(t)

        # Count visual lines by (y_bucket, text) for running headers/footers
        vlines = _extract_pymupdf_visual_lines(page, normalizer)
        seen_on_page: set[tuple[int, str]] = set()
        for vl in vlines:
            y_bucket = round(vl["y0"] / 5.0) * 5
            t = vl["text"]
            key = (y_bucket, "<NUM>" if t.isdigit() else t)
            if key not in seen_on_page:
                seen_on_page.add(key)
                y_text_counts[key] += 1

    min_repeats = max(3, int(sample_pages * 0.25))
    repeated_hf = {k for k, cnt in y_text_counts.items() if cnt >= min_repeats}
    return watermarks, repeated_hf


def _detect_pymupdf_layout_breaks(
    pdf_path: Path, normalizer=None
) -> tuple[list[set[str]], list[int], list[str], float, float, set[str], set[str], float]:
    """
    Use PyMuPDF line coordinates to detect watermarks, repeated headers/footers,
    median line spacing, and paragraph-ending lines per page.
    """
    doc = pymupdf.open(pdf_path)
    watermarks, repeated_hf = _detect_watermarks_and_headers(doc, normalizer)
    repeated_hf_texts = {t for _, t in repeated_hf if t != "<NUM>"}

    all_x0, all_x1, y_steps = [], [], []
    per_page_lines: list[list[dict]] = []

    for page in doc:
        vlines = _extract_pymupdf_visual_lines(page, normalizer, watermarks, repeated_hf)
        per_page_lines.append(vlines)
        for vl in vlines:
            if vl["x1"] - vl["x0"] > 250:
                all_x0.append(vl["x0"])
                all_x1.append(vl["x1"])
        for i in range(len(vlines) - 1):
            dy = vlines[i + 1]["y0"] - vlines[i]["y0"]
            if 5.0 < dy < 40.0:
                y_steps.append(dy)

    left_margin = min(all_x0) if all_x0 else 90.0
    right_margin = max(all_x1) if all_x1 else 522.0
    median_step = statistics.median(y_steps) if y_steps else 14.0

    page_break_keys: list[set[str]] = []
    page_line_counts: list[int] = []
    page_last_keys: list[str] = []

    for vlines in per_page_lines:
        keys: set[str] = set()
        for i, vl in enumerate(vlines):
            if i + 1 >= len(vlines):
                continue
            nxt = vlines[i + 1]
            y_gap = nxt["y0"] - vl["y0"]
            if y_gap > median_step * 1.45 or nxt["x1"] < right_margin - 12.0:
                key = _line_match_key(vl["text"])
                if key:
                    keys.add(key)
        page_break_keys.append(keys)
        page_line_counts.append(len(vlines))
        page_last_keys.append(_line_match_key(vlines[-1]["text"]) if vlines else "")

    return (
        page_break_keys,
        page_line_counts,
        page_last_keys,
        left_margin,
        right_margin,
        watermarks,
        repeated_hf_texts,
        median_step,
    )


def _find_ebook_convert() -> str | None:
    found = shutil.which("ebook-convert")
    if found:
        return found
    default_win = Path(r"C:\Program Files\Calibre2\ebook-convert.exe")
    if default_win.exists():
        return str(default_win)
    return None


def _parse_calibre_css(css: str) -> tuple[str, set[str], set[str]]:
    """Return (page_break_class, short_line_classes, center_right_classes)."""
    page_break_cls = "calibre5"
    short_classes: set[str] = set()
    align_classes: set[str] = set()

    for cls, body in re.findall(r"\.(calibre\d+)\s*\{([^}]+)\}", css):
        if "page-break-after: always" in body or "page-break-before: always" in body:
            page_break_cls = cls
        if "margin-left:" in body and "margin-left: 0" not in body:
            short_classes.add(cls)
        if "text-align: center" in body:
            align_classes.add(cls)

    return page_break_cls, short_classes, align_classes


def _ends_with_sentence_punct(text: str) -> bool:
    stripped = text.rstrip(" \u200c«»\"'")
    return stripped.endswith(_SENTENCE_ENDERS)


def _strip_watermarks(text: str, watermarks: set[str]) -> str:
    for wm in watermarks:
        if wm in text:
            text = text.replace(wm, " ")
    return re.sub(r"\s{2,}", " ", text).strip()


def _extract_via_calibre_htmlz(
    pdf_path: Path,
    ebook_convert: str,
    normalizer=None,
) -> list[dict]:
    """
    Extract clean BiDi text from Calibre HTMLZ and align PyMuPDF page boundaries
    and blank-line breaks for accurate paragraph reconstruction.
    """
    (
        blank_break_keys,
        page_line_counts,
        page_last_keys,
        _,
        _,
        watermarks,
        repeated_hf_texts,
        _,
    ) = _detect_pymupdf_layout_breaks(pdf_path, normalizer)

    with tempfile.TemporaryDirectory() as tmpdir:
        htmlz_path = Path(tmpdir) / "book.htmlz"
        subprocess.run(
            [ebook_convert, str(pdf_path), str(htmlz_path)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        with zipfile.ZipFile(htmlz_path) as zf:
            html_str = zf.read("index.html").decode("utf-8", errors="replace")
            css_str = zf.read("style.css").decode("utf-8", errors="replace")

    _, short_classes, align_classes = _parse_calibre_css(css_str)
    num_pdf_pages = len(page_line_counts)

    pages: list[dict] = []
    paras: list[str] = []
    buf: list[str] = []
    cur_page_idx = 0
    lines_on_page = 0

    def _flush_page():
        nonlocal paras, buf, cur_page_idx, lines_on_page
        if buf:
            paras.append(" ".join(buf))
            buf = []
        page_id = f"page_{len(pages) + 1:04d}"
        pages.append({
            "id": page_id,
            "image_filename": f"{page_id}.png",
            "content": "\n\n".join(paras),
            "confidence": "HIGH",
            "model": "pdf-extract-calibre",
        })
        paras = []
        lines_on_page = 0
        if cur_page_idx + 1 < num_pdf_pages:
            cur_page_idx += 1
            while cur_page_idx < num_pdf_pages - 1 and page_line_counts[cur_page_idx] == 0:
                cur_page_idx += 1

    for m in re.finditer(r'<p[^>]*class="(calibre\d+)"[^>]*>(.*?)</p>', html_str, re.S):
        cls, inner = m.group(1), m.group(2)
        non_bold_text = html_mod.unescape(
            re.sub(r"<[^>]+>", "", re.sub(r"<b\b[^>]*>.*?</b>", "", inner, flags=re.S))
        ).strip()
        is_all_bold = bool(re.search(r"<b\b", inner)) and not non_bold_text
        txt = html_mod.unescape(re.sub(r"<[^>]+>", "", inner)).strip()
        if not txt or txt == "\xa0":
            continue

        txt = normalize_persian(txt, normalizer)
        if watermarks:
            txt = _strip_watermarks(txt, watermarks)
        if not txt or (cur_page_idx > 0 and txt in repeated_hf_texts) or txt.isdigit():
            continue

        lines_on_page += 1
        is_heading_or_centered = (
            (cls in align_classes and len(txt) < 60)
            or (is_all_bold and len(txt) < 60)
        )
        if is_heading_or_centered and buf and _ends_with_sentence_punct(buf[-1]):
            paras.append(" ".join(buf))
            buf = []

        buf.append(txt)

        key = _line_match_key(txt)
        cur_breaks = blank_break_keys[cur_page_idx] if cur_page_idx < num_pdf_pages else set()
        next_breaks = blank_break_keys[cur_page_idx + 1] if cur_page_idx + 1 < num_pdf_pages else set()
        is_short_sentence_end = (cls in short_classes) and _ends_with_sentence_punct(txt)
        is_blank_gap_after = key in cur_breaks or key in next_breaks

        if is_heading_or_centered or is_short_sentence_end or is_blank_gap_after:
            paras.append(" ".join(buf))
            buf = []

        if cur_page_idx < num_pdf_pages - 1:
            expected_lines = page_line_counts[cur_page_idx]
            last_key = page_last_keys[cur_page_idx]
            if (lines_on_page >= max(1, expected_lines - 2) and key == last_key) or (
                expected_lines > 0 and lines_on_page >= expected_lines + 1
            ):
                _flush_page()

    if paras or buf:
        _flush_page()

    return pages


def _extract_via_pymupdf(pdf_path: Path, normalizer=None) -> list[dict]:
    """Pure-Python fallback extractor using PyMuPDF coordinates and blocks."""
    doc = pymupdf.open(pdf_path)
    watermarks, repeated_hf = _detect_watermarks_and_headers(doc, normalizer)
    _, _, _, left_margin, right_margin, _, _, median_step = _detect_pymupdf_layout_breaks(
        pdf_path, normalizer
    )

    pages: list[dict] = []
    for idx, page in enumerate(doc, start=1):
        vlines = _extract_pymupdf_visual_lines(page, normalizer, watermarks, repeated_hf)
        paras: list[str] = []
        buf: list[str] = []

        for i, vl in enumerate(vlines):
            txt = vl["text"]
            buf.append(txt)

            is_end = False
            if i + 1 >= len(vlines):
                is_end = True
            else:
                nxt = vlines[i + 1]
                y_gap = nxt["y0"] - vl["y0"]
                if y_gap > median_step * 1.45:
                    is_end = True
                elif vl["x0"] > left_margin + 25.0 and _ends_with_sentence_punct(txt):
                    is_end = True
                elif nxt["x1"] < right_margin - 12.0:
                    is_end = True
                elif vl["is_bold"] != nxt["is_bold"] or abs(vl["size"] - nxt["size"]) > 1.0:
                    is_end = True

            if is_end:
                paras.append(" ".join(buf))
                buf = []

        if buf:
            paras.append(" ".join(buf))

        page_id = f"page_{idx:04d}"
        pages.append({
            "id": page_id,
            "image_filename": f"{page_id}.png",
            "content": "\n\n".join(paras),
            "confidence": "HIGH",
            "model": "pdf-extract-pymupdf",
        })

    return pages


def render_pdf_pages(pdf_path: Path, output_dir: Path, dpi: int = 150) -> None:
    """Render PDF pages as PNGs for side-by-side proofreading in persian-ocr-review."""
    output_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(pdf_path)
    zoom = dpi / 72.0
    mat = pymupdf.Matrix(zoom, zoom)
    for idx, page in enumerate(doc, start=1):
        out_img = output_dir / f"page_{idx:04d}.png"
        if not out_img.exists():
            pix = page.get_pixmap(matrix=mat)
            pix.save(str(out_img))


def extract_pdf_book(
    pdf_path: str | Path,
    output_folder: str | Path,
    *,
    backend: str = "auto",
    use_hazm: bool = True,
    render_images: bool = False,
    dpi: int = 150,
) -> tuple[Path, Path]:
    """
    Extract text from a text-based Persian PDF into pages.json and booktext.txt.

    Args:
        pdf_path: Path to the source `.pdf` file.
        output_folder: Directory where `pages.json` and `booktext.txt` will be saved.
        backend: `"auto"` (prefers Calibre HTMLZ + PyMuPDF layout, falls back to PyMuPDF),
            `"calibre"`, or `"pymupdf"`.
        use_hazm: Apply `hazm.Normalizer` after ZWNJ restoration and NFKC.
        render_images: If True, also render page PNGs for `persian-ocr-review`.
        dpi: Resolution used when `render_images=True`.

    Returns:
        Tuple of `(pages_json_path, booktext_txt_path)`.
    """
    pdf_file = Path(pdf_path).resolve()
    out_dir = Path(output_folder).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    normalizer = _get_hazm_normalizer(use_hazm)
    ebook_convert = _find_ebook_convert()

    if backend == "calibre" and not ebook_convert:
        raise FileNotFoundError("Calibre 'ebook-convert' was requested but not found.")

    use_calibre = backend == "calibre" or (backend == "auto" and ebook_convert is not None)
    if use_calibre:
        print(style.info(f"Extracting PDF via {c.BOLD}Calibre HTMLZ + PyMuPDF layout{c.RESET}..."))
        pages = _extract_via_calibre_htmlz(pdf_file, ebook_convert, normalizer)
    else:
        print(style.info(f"Extracting PDF via {c.BOLD}PyMuPDF{c.RESET}..."))
        pages = _extract_via_pymupdf(pdf_file, normalizer)

    if render_images:
        print(style.info(f"Rendering {len(pages)} page PNGs at {dpi} DPI..."))
        render_pdf_pages(pdf_file, out_dir, dpi=dpi)

    pages_json_path = out_dir / "pages.json"
    with open(pages_json_path, "w", encoding="utf-8") as f:
        json.dump(pages, f, ensure_ascii=False, indent=4)

    booktext_path = out_dir / "booktext.txt"
    stitch_json_file(pages_json_path, booktext_path)

    print(style.ok(f"Extracted {len(pages)} pages -> {pages_json_path}"))
    print(style.ok(f"Stitched book text -> {booktext_path}"))
    return pages_json_path, booktext_path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extract clean Persian Unicode text from a text-based PDF without OCR."
    )
    parser.add_argument("pdf_path", type=str, help="Path to the input PDF file.")
    parser.add_argument(
        "-o",
        "--output-folder",
        type=str,
        default=None,
        help="Output directory for pages.json and booktext.txt (defaults to <pdf_stem>_extracted).",
    )
    parser.add_argument(
        "--backend",
        choices=["auto", "calibre", "pymupdf"],
        default="auto",
        help="Extraction backend (default: auto).",
    )
    parser.add_argument(
        "--no-hazm",
        action="store_true",
        help="Disable hazm normalization (still restores ZWNJs and applies NFKC).",
    )
    parser.add_argument(
        "--render-images",
        action="store_true",
        help="Render page PNGs for side-by-side proofreading with persian-ocr-review.",
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=150,
        help="DPI for --render-images (default: 150).",
    )
    args = parser.parse_args()

    pdf_file = Path(args.pdf_path).resolve()
    out_dir = Path(args.output_folder) if args.output_folder else pdf_file.parent / f"{pdf_file.stem}_extracted"

    extract_pdf_book(
        pdf_path=pdf_file,
        output_folder=out_dir,
        backend=args.backend,
        use_hazm=not args.no_hazm,
        render_images=args.render_images,
        dpi=args.dpi,
    )


if __name__ == "__main__":
    main()
