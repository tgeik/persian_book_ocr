from pathlib import Path
import json

from .client import get_client
from .ocr import process_directory
from .local_ocr import process_directory_local
from .cleanup import process_cleanup
from .stitcher import join_pages
from ._term import c, style, confidence_color, print_header, print_summary_table

def load_instructions(path: Path) -> str:
    """Helper to safely load prompt instructions from a text file if it exists."""
    if path.exists():
        with open(path, 'r', encoding='utf-8') as f:
            return f.read()
    return ""

def process_book(
    image_folder: str | Path,
    output_folder: str | Path,
    book_title: str = "Book",
    api_key: str = None,
    env_var: str = "GEMINI_API_KEY",
    ocr_model_primary: str = "gemini-3.1-flash-lite",
    ocr_model_fallback: str = "gemini-3.1-pro-preview",
    # ocr_model_fallback: str = "gemini-3.6-flash",
    min_confidence: str = "MEDIUM",
    cleanup_model: str = "gemini-2.5-flash",
    use_flex: bool = True,
    run_cleanup: bool = False,
    cleanup_batch_size: int = 10,
    ocr_rules_file: str | Path = None,   # defaults to persian_book_ocr/rules_ocr.txt
    cleanup_rules_file: str | Path = None,  # defaults to persian_book_ocr/rules_cleanup.txt
    use_hazm: bool = True,
    enhance_image: bool = True,
    backend: str = "local",
):
    """
    The main orchestrator for the Persian Book OCR pipeline.
    
    Executes the following phases sequentially:
    1. OCR Phase: Extracts text from images using smart routing (Flash-Lite w/ Pro fallback).
    2. Cleanup Phase (Optional): Fixes formatting via batched AI processing with context.
    3. Stitching Phase: Smartly joins the individual pages into a single text document.
    
    Args:
        image_folder (str | Path): Path containing the source `.jpg` book scans.
        output_folder (str | Path): Path where the resulting JSON and TXT should be saved.
        book_title (str): Optional label for the book.
        api_key (str): Optional. The direct API key string. Overrides env vars.
        env_var (str): The environment variable to fetch the API key from.
        ocr_model_primary (str): The lightweight model to try first for OCR.
        ocr_model_fallback (str): The heavy model to use when the primary model lacks confidence.
        min_confidence (str): Minimum acceptable confidence level ("HIGH", "MEDIUM", or "LOW").
            HIGH: fallback on MEDIUM and LOW. MEDIUM: fallback only on LOW. LOW: never fallback.
        cleanup_model (str): Model to use for the formatting cleanup pass.
        use_flex (bool): Utilizes the cheaper 'FLEX' tier for Gemini inference if True.
        run_cleanup (bool): Toggles the secondary formatting cleanup pass.
        cleanup_batch_size (int): Number of pages to process simultaneously during cleanup.
        ocr_rules_file (str | Path): Path to the OCR instructions file. Defaults to the
            bundled rules_ocr.txt inside the package.
        cleanup_rules_file (str | Path): Path to the cleanup instructions file. Defaults to
            the bundled rules_cleanup.txt inside the package.
        use_hazm (bool): Normalizes Persian unicode on extraction if the `hazm` library is installed.
        enhance_image (bool): If True, applies contrast boost and sharpening to each image before
            OCR. Helps the model detect faint diacritics like Hamza in old manuscripts.
    """
    image_dir = Path(image_folder)
    out_dir = Path(output_folder)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Resolve rule files: fall back to the bundled copies inside the package
    _pkg = Path(__file__).parent
    if ocr_rules_file is None:
        ocr_rules_file = _pkg / "rules_ocr.txt"
    if cleanup_rules_file is None:
        cleanup_rules_file = _pkg / "rules_cleanup.txt"
    
    need_gemini = (backend == "gemini") or run_cleanup
    client = get_client(api_key=api_key, env_var=env_var) if need_gemini else None
    
    ocr_instr = load_instructions(Path(ocr_rules_file))
    cleanup_instr = load_instructions(Path(cleanup_rules_file))
    
    normalizer = None
    if use_hazm:
        try:
            import hazm
            # Prevent Hazm from stripping diacritics
            normalizer = hazm.Normalizer(
                remove_diacritics=False,      # Prevents dropping Short Vowels (Fatha, Kasra, etc.)
                correct_spacing=True,         # Keeps ZWNJ (Nim-fasele) handling intact
                )
        except ImportError:
            print("Warning: hazm not installed. Proceeding without normalization.")
            
    pages_json_path = out_dir / "pages.json"
    
    # 1. OCR Phase
    print_header(f"OCR Phase  ·  {image_dir.name}")
    if backend == "local":
        print(style.info(f"Backend        : {c.BOLD}local (ketab-ocr layout + khatkhan){c.RESET}"))
        print()
        pages, stats = process_directory_local(
            image_dir=image_dir,
            output_json=pages_json_path,
            normalizer=normalizer,
            enhance_image=enhance_image,
        )
    else:
        print(style.info(f"Primary model  : {c.BOLD}{ocr_model_primary}{c.RESET}"))
        print(style.info(f"Fallback model : {c.BOLD}{ocr_model_fallback}{c.RESET}"))
        print(style.info(f"Min confidence : {confidence_color(min_confidence)}"))
        print(style.info(f"Service tier   : {c.BOLD}{'FLEX' if use_flex else 'STANDARD'}{c.RESET}"))
        print()
        
        pages, stats = process_directory(
            client=client, 
            image_dir=image_dir, 
            output_json=pages_json_path, 
            instructions=ocr_instr, 
            primary_model=ocr_model_primary,
            fallback_model=ocr_model_fallback,
            use_flex=use_flex,
            normalizer=normalizer,
            min_confidence=min_confidence,
            enhance_image=enhance_image
        )
    
    # ── OCR Summary ──────────────────────────────────────────────────────
    total       = stats.pop("__total__", 0)
    skipped     = stats.pop("__skipped__", 0)
    errors      = stats.pop("__errors__", 0)
    conf_counts = stats.pop("__conf_counts__", {})
    processed   = total - skipped

    summary_rows = [
        ("Total images found", f"{c.BOLD}{total}{c.RESET}"),
        ("Skipped (already done)", f"{c.DIM}{skipped}{c.RESET}"),
        ("Processed this run", f"{c.BOLD}{processed}{c.RESET}"),
    ]

    if conf_counts:
        conf_str = (
            f"{confidence_color('HIGH')}: {conf_counts.get('HIGH', 0)}  │  "
            f"{confidence_color('MEDIUM')}: {conf_counts.get('MEDIUM', 0)}  │  "
            f"{confidence_color('LOW')}: {conf_counts.get('LOW', 0)}"
        )
        if conf_counts.get("UNKNOWN"):
            conf_str += f"  │  {c.DIM}UNKNOWN: {conf_counts['UNKNOWN']}{c.RESET}"
        summary_rows.append(("Saved confidence status", conf_str))

    error_details = stats.pop("__error_details__", {})

    for model_name, count in stats.items():
        if count > 0:
            label = f"  ↳ {model_name}"
            summary_rows.append((label, f"{c.BOLD}{count}{c.RESET} page(s)"))
            
    if errors:
        summary_rows.append(("Errors", f"{c.BRED}{errors}{c.RESET} total error(s)"))
        for err_key, count in error_details.items():
            # Truncate very long error descriptions if needed to keep table tight
            display_err = err_key[:45] + "..." if len(err_key) > 48 else err_key
            summary_rows.append((f"  ↳ {c.BRED}{display_err}{c.RESET}", f"{c.BOLD}{count}{c.RESET} time(s)"))
    
    print_summary_table(summary_rows, title="OCR Summary")
    
    # 2. Cleanup Phase
    if run_cleanup:
        print_header("Cleanup Phase")
        print(style.info(f"Model : {c.BOLD}{cleanup_model}{c.RESET}  "
                         f"Batch size : {c.BOLD}{cleanup_batch_size}{c.RESET}  "
                         f"Tier : {c.BOLD}{'FLEX' if use_flex else 'STANDARD'}{c.RESET}"))
        print()
        cleaned_json_path = out_dir / "pages_cleaned.json"
        
        pages = process_cleanup(
            client=client,
            pages=pages,
            instructions=cleanup_instr,
            cleaned_json_path=cleaned_json_path,
            model_name=cleanup_model,
            use_flex=use_flex,
            batch_size=cleanup_batch_size
        )
            
    # 3. Stitching Phase
    print_header("Stitching Phase")
    final_text = join_pages(pages)
    text_out_path = out_dir / "booktext.txt"
    with open(text_out_path, 'w', encoding='utf-8') as f:
        f.write(final_text)
    print(style.ok(f"Stitched {c.BOLD}{len(pages)}{c.RESET} pages → {c.BOLD}{text_out_path.name}{c.RESET}"))
        
    print(f"\n{c.BGREEN}{'═' * 60}{c.RESET}")
    print(f"{c.BGREEN}{c.BOLD}  ✔ Pipeline complete!  {len(pages)} pages saved to {out_dir.name}{c.RESET}")
    print(f"  To proofread manually, run: {c.BOLD}persian-ocr-review \"{out_dir}\"{c.RESET}")
    print(f"{c.BGREEN}{'═' * 60}{c.RESET}\n")
