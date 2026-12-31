# Persian Book OCR (with Gemini API)

A robust, resumable, and cost-efficient Python package for converting scanned Persian books (images) into clean, structured text using the new `google.genai` SDK.

## Features
- **Local CPU OCR by Default (`ketab-ocr` Layout + `khatkhan` Reader)**: Runs 100% offline on CPU at $0 API cost, combining `ketab-ocr` RT-DETRv2 layout detection (`heading`, `page_header`, `page_footer`, `footnote`) with `khatkhan` Persian line recognition, word-level uncertainty spans, and coordinate-based paragraph reconstruction.
- **Optional Gemini Vision & Smart Routing (`--backend gemini`)**: Uses `gemini-3.1-flash-lite` with `gemini-3.1-pro-preview` fallback for ultra-noisy scans or `*italic*`/`**bold**` styling.
- **Auto Image Preprocessing**: Automatically detects and fixes dark scanner borders, thin-paper bleed-through / uneven lighting, and tilted pages (`deskew`) before OCR, plus contrast & edge sharpening.
- **Self-Contained Rule Bundling**: System instructions (`rules_ocr.txt` and `rules_cleanup.txt`) are now packaged inside `persian_book_ocr`, requiring no external path setups out-of-the-box while still allowing custom rule overrides.
- **Resumable State**: Saves intermediate outputs (`pages.json`). If the script is interrupted on page 300 of 500, restarting it will instantly resume from page 301.
- **Context-Aware Batched Cleanup**: Runs a secondary pass using `gemini-2.5-flash` in batches of 10 pages at a time to fix OCR formatting errors. It uses the tail of the previous batch as context to ensure seamless flow across page breaks.
- **Persian Punctuation Stitching**: Intelligently joins pages into a single text document (`booktext.txt`), applying newlines (`\n\n`) for sentence ends (`.`, `؟`, `!`) and spaces for mid-sentence page breaks.
- **Built-in Proofreading Server**: Run `persian-ocr-review <output_folder>` to launch a local Python review UI—no XAMPP, PHP, or per-book asset copying required.
- **Non-OCR PDF Extraction**: Run `persian-pdf-extract <pdf_path>` (or `python -m persian_book_ocr.pdf_extract`) to extract text-based Persian PDFs directly without OCR, preserving ZWNJs and reconstructing paragraphs from blank-line and margin layout.
- **Flex Tier API**: Operates on the Gemini API `FLEX` service tier to heavily reduce generation costs.

## Installation
You can use this package in two ways:

**Option 1: Global Installation (Recommended)**
Open your terminal in the root directory (where `pyproject.toml` is located) and run:
```bash
pip install -e .
```
This automatically installs all requirements and allows you to `import persian_book_ocr` from anywhere on your computer. The `-e` flag means any edits you make to the package code will apply instantly.

**Option 2: Portable Copy**
Simply copy the `persian_book_ocr` folder into your working project directory next to your script. Make sure you have installed the requirements manually:
```bash
pip install google-genai Pillow hazm airium pymupdf
```

## Quick Start

### 1. Setup API Key
The package will automatically look for the standard `GEMINI_API_KEY` in your environment variables. You can also pass it manually to the `process_book` function using the `api_key` argument, or specify a different environment variable using `env_var`.

### 2. Run the Pipeline
Create a Python script anywhere on your system and call the orchestrator:

```python
from persian_book_ocr import process_book

# 1. Point to your scanned jpg images
image_directory = "C:/path/to/book_images"

# 2. Point to an output folder (optional, defaults to image_directory)
output_directory = "C:/path/to/output_folder"

process_book(
    image_folder=image_directory,
    output_folder=output_directory,
    book_title="My Persian Book",        # Optional label for the book
    
    # Advanced Options (Defaults shown below)
    min_confidence="MEDIUM",            # Fallback to Pro on LOW confidence (options: HIGH, MEDIUM, LOW)
    use_flex=True,                      # Use cheaper FLEX inference tier
    enhance_image=True,                 # Boost contrast & sharpening for faint diacritics/Hamza
    use_hazm=True,                      # Normalize Persian unicode (keeps diacritics intact)
    run_cleanup=False,                  # Run the batched 2.5-flash cleanup pass
    cleanup_batch_size=10,              # Number of pages to clean per API call
    ocr_rules_file=None,                # Path to custom OCR rules (defaults to bundled rules_ocr.txt)
    cleanup_rules_file=None             # Path to custom cleanup rules (defaults to bundled rules_cleanup.txt)
)
```

## Command Line Interface (CLI)

Once installed (`pip install -e .`), you can run the OCR pipeline directly from your terminal using the `persian-ocr` command.

### Basic Usage
```bash
persian-ocr "C:/path/to/book_images"
```

### With Options
Boolean parameters accept explicit `true` or `false` values:

```bash
persian-ocr "C:/path/to/book_images" \
  --output-folder "C:/path/to/output_folder" \
  --title "My Persian Book" \
  --run-cleanup false \
  --use-hazm false \
  --enhance-image true \
  --min-confidence MEDIUM
```

### CLI Arguments Reference
- `image_folder` (Required positional): Path to directory containing images.
- `-o, --output-folder`: Output folder path. (Default: same as `image_folder`)
- `-t, --title`: Optional book label. (Default: `"Book"`)
- `--api-key`: Direct Gemini API key string.
- `--env-var`: Environment variable name for API key. (Default: `"GEMINI_API_KEY"`)
- `--backend`: OCR backend: `local` (offline `ketab-ocr` layout + `khatkhan` reader, $0 cost) or `gemini` (Gemini Vision). (Default: `"local"`)
- `--primary-model`: Primary Gemini OCR model (when `--backend gemini`). (Default: `"gemini-3.1-flash-lite"`)
- `--fallback-model`: Fallback OCR model. (Default: `"gemini-3.1-pro-preview"`)
- `--min-confidence`: Confidence threshold to trigger fallback (`HIGH`, `MEDIUM`, `LOW`). (Default: `"MEDIUM"`)
- `--cleanup-model`: Model used for cleanup pass. (Default: `"gemini-2.5-flash"`)
- `--use-flex`: Use Gemini FLEX tier (`true`/`false`). (Default: `true`)
- `--run-cleanup`: Run secondary formatting cleanup (`true`/`false`). (Default: `false`)
- `--cleanup-batch-size`: Number of pages per cleanup API call. (Default: `10`)
- `--use-hazm`: Normalize Persian unicode using hazm (`true`/`false`). (Default: `true`)
- `--enhance-image`: Contrast boost & sharpening before OCR (`true`/`false`). (Default: `true`)
- `--ocr-rules`: Custom path to OCR rules file. (Default: bundled `rules_ocr.txt`)
- `--cleanup-rules`: Custom path to cleanup rules file. (Default: bundled `rules_cleanup.txt`)


## Manual Review & Standalone Stitching
To proofread an OCR'd book side-by-side with its scanned images, run the built-in review server:

```bash
persian-ocr-review "C:/path/to/output_folder"
```

If your images are in a different folder than the JSON output, pass `--images`:

```bash
persian-ocr-review "C:/path/to/output_folder" --images "C:/path/to/book_images"
```

This opens a local browser UI where you can edit text, mark pages as proofread, **hover/click highlighted uncertain words to see their bounding box on the scan**, save directly back to `pages_cleaned.json` (or `pages.json`), and click **Stitch to TXT** to regenerate `booktext.txt` without re-running OCR.

### Review CLI Arguments Reference
- `book_folder` (Required positional): Path to the book output folder containing `pages_cleaned.json` or `pages.json`.
- `-i, --images`: Path to scanned images folder. (Default: same as `book_folder`)
- `-j, --json`: Specific JSON filename/path to edit. (Default: auto-detects `pages_cleaned.json`, then `pages.json`, then `data.json`)
- `-t, --title`: Browser tab title. (Default: folder name)
- `-p, --port`: Local port to bind. (Default: `8000`)
- `--no-browser`: Do not automatically open the browser.

You can also run the standalone stitcher from Python:

```python
from persian_book_ocr import stitch_json_file

stitch_json_file(
    input_json="C:/path/to/output_folder/pages_cleaned.json", # Or wherever your UI saves the manual edits
    output_txt="C:/path/to/output_folder/FINAL_BOOK.txt"
)
```

## Non-OCR PDF Extraction
For text-based Persian PDFs (embedded Unicode/presentation-form fonts rather than scanned images), you can extract `pages.json` and `booktext.txt` directly without using the Gemini API:

```bash
persian-pdf-extract "C:/path/to/book.pdf"
```

Or without global installation:

```bash
python -m persian_book_ocr.pdf_extract "C:/path/to/book.pdf"
```

By default, `auto` mode uses Calibre's `ebook-convert` (if installed) for clean BiDi/kerning text combined with `pymupdf` layout analysis for page boundaries and blank-line paragraph breaks, and restores ZWNJs from disconnected Arabic presentation forms before `NFKC` + `hazm` normalization. If Calibre is not installed, it automatically falls back to pure-Python `pymupdf` extraction.

### PDF Extract CLI Arguments Reference
- `pdf_path` (Required positional): Path to the input `.pdf` file.
- `-o, --output-folder`: Output folder for `pages.json` and `booktext.txt`. (Default: `<pdf_stem>_extracted` next to the PDF)
- `--backend`: Extraction backend (`auto`, `calibre`, `pymupdf`). (Default: `auto`)
- `--no-hazm`: Disable `hazm` normalization (still restores ZWNJs and applies `NFKC`).
- `--render-images`: Also render page PNGs so you can proofread side-by-side in `persian-ocr-review`.
- `--dpi`: DPI used when `--render-images` is enabled. (Default: `150`)
