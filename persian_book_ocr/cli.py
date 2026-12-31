import argparse
import sys
from pathlib import Path

from .pipeline import process_book


def str2bool(v: str) -> bool:
    """Helper to parse explicit true/false string inputs from command line arguments."""
    if isinstance(v, bool):
        return v
    if v.lower() in ('yes', 'true', 't', 'y', '1'):
        return True
    elif v.lower() in ('no', 'false', 'f', 'n', '0'):
        return False
    else:
        raise argparse.ArgumentTypeError(f"Boolean value expected, got '{v}'. Use 'true' or 'false'.")


def main():
    parser = argparse.ArgumentParser(
        description="Persian Book OCR: Process scanned Persian book pages into structured text using Gemini API."
    )

    # Positional or mandatory arguments
    parser.add_argument("image_folder", type=str, help="Path to the directory containing scanned book image files.")
    
    # Optional arguments
    parser.add_argument("-o", "--output-folder", type=str, default=None,
                        help="Path to save output files. Defaults to image_folder.")
    parser.add_argument("-t", "--title", type=str, default="Book",
                        help="Browser tab title for the review.html interface. Default: 'Book'")
    parser.add_argument("--api-key", type=str, default=None,
                        help="Direct Gemini API key string.")
    parser.add_argument("--env-var", type=str, default="GEMINI_API_KEY",
                        help="Environment variable name for the API key. Default: 'GEMINI_API_KEY'")
    
    # Model configuration
    parser.add_argument("--backend", type=str, default="local", choices=["local", "gemini"],
                        help="OCR backend: 'local' (offline ketab-ocr layout + khatkhan) or 'gemini'. Default: 'local'")
    parser.add_argument("--primary-model", type=str, default="gemini-3.1-flash-lite",
                        help="Primary OCR model. Default: 'gemini-3.1-flash-lite'")
    parser.add_argument("--fallback-model", type=str, default="gemini-3.1-pro-preview",
                        help="Fallback OCR model. Default: 'gemini-3.1-pro-preview'")
    parser.add_argument("--min-confidence", type=str, default="MEDIUM", choices=["HIGH", "MEDIUM", "LOW"],
                        help="Minimum acceptable confidence level before escalating to fallback model. Default: 'MEDIUM'")
    parser.add_argument("--cleanup-model", type=str, default="gemini-2.5-flash",
                        help="Model used for the cleanup pass. Default: 'gemini-2.5-flash'")

    # Boolean flags taking explicit true/false
    parser.add_argument("--use-flex", type=str2bool, default=True,
                        help="Use Gemini FLEX service tier (true/false). Default: true")
    parser.add_argument("--run-cleanup", type=str2bool, default=False,
                        help="Run secondary formatting cleanup pass (true/false). Default: false")
    parser.add_argument("--cleanup-batch-size", type=int, default=10,
                        help="Batch size for cleanup pass. Default: 10")
    parser.add_argument("--use-hazm", type=str2bool, default=True,
                        help="Normalize Persian unicode using hazm (true/false). Default: true")
    parser.add_argument("--enhance-image", type=str2bool, default=True,
                        help="Apply contrast boost & sharpening before OCR to improve diacritic/Hamza detection (true/false). Default: true")

    # Custom rules files
    parser.add_argument("--ocr-rules", type=str, default=None,
                        help="Custom path to OCR rules file. Defaults to bundled rules_ocr.txt.")
    parser.add_argument("--cleanup-rules", type=str, default=None,
                        help="Custom path to cleanup rules file. Defaults to bundled rules_cleanup.txt.")

    args = parser.parse_args()

    image_folder = Path(args.image_folder)
    output_folder = Path(args.output_folder) if args.output_folder else image_folder

    process_book(
        image_folder=image_folder,
        output_folder=output_folder,
        book_title=args.title,
        api_key=args.api_key,
        env_var=args.env_var,
        ocr_model_primary=args.primary_model,
        ocr_model_fallback=args.fallback_model,
        min_confidence=args.min_confidence,
        cleanup_model=args.cleanup_model,
        use_flex=args.use_flex,
        run_cleanup=args.run_cleanup,
        cleanup_batch_size=args.cleanup_batch_size,
        ocr_rules_file=args.ocr_rules,
        cleanup_rules_file=args.cleanup_rules,
        use_hazm=args.use_hazm,
        enhance_image=args.enhance_image,
        backend=args.backend,
    )


if __name__ == "__main__":
    main()
