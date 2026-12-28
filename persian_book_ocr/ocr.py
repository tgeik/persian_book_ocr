import json
import math
from enum import Enum
from pathlib import Path
import PIL.Image
import PIL.ImageEnhance
import PIL.ImageFilter
from pydantic import BaseModel
from google import genai
from google.genai import types
from ._term import c, style, confidence_color


def preprocess_image(image: PIL.Image.Image) -> PIL.Image.Image:
    """
    Applies a lightweight enhancement pipeline to improve OCR accuracy,
    particularly for small diacritics like Hamza marks in old Persian manuscripts.

    Steps:
        1. Normalize to RGB — ensures consistent colour depth for the API.
        2. Contrast boost — increases ink-to-background separation so faint
           marks are more visually distinct.
        3. Unsharp mask — sharpens stroke edges without introducing noise,
           helping the model distinguish small diacritic marks from background.

    Args:
        image (PIL.Image.Image): The raw image loaded from disk.

    Returns:
        PIL.Image.Image: The enhanced image, ready to be sent to the OCR model.
    """
    # 1. Normalise colour mode
    if image.mode != "RGB":
        image = image.convert("RGB")

    # 2. Mild contrast boost (1.0 = original, 1.4 = 40% more contrast)
    image = PIL.ImageEnhance.Contrast(image).enhance(1.4)

    # 3. Unsharp mask to accentuate fine stroke edges (radius, percent, threshold)
    image = image.filter(PIL.ImageFilter.UnsharpMask(radius=1.5, percent=120, threshold=3))

    return image

class ConfidenceLevel(str, Enum):
    """Discrete confidence levels returned by the model's self-assessment."""
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"

# Ordered ranking for comparison: HIGH > MEDIUM > LOW
_CONFIDENCE_RANK = {
    ConfidenceLevel.HIGH: 3,
    ConfidenceLevel.MEDIUM: 2,
    ConfidenceLevel.LOW: 1
}

class OcrResult(BaseModel):
    """
    Structured output schema for the OCR response.
    
    The model is forced to populate both fields to complete the JSON object,
    which means it must evaluate the visual quality of the page before finalizing.
    """
    text: str
    confidence: ConfidenceLevel

def get_ocr_config(instructions: str, use_flex: bool = True) -> types.GenerateContentConfig:
    """
    Constructs the GenerateContentConfig for the initial OCR phase.
    
    Uses structured JSON output (via a Pydantic schema) to force the model to return
    both the transcribed text and a self-assessed confidence classification.
    
    Args:
        instructions (str): The system prompt instructions detailing how the OCR should format the text.
        use_flex (bool): If True, routes the request to the 'FLEX' service tier for cost savings.
        
    Returns:
        types.GenerateContentConfig: The configured payload for the Gemini API.
    """
    tier = "FLEX" if use_flex else "STANDARD"
    return types.GenerateContentConfig(
        system_instruction=instructions,
        temperature=0.1,
        service_tier=tier,
        response_mime_type="application/json",
        response_schema=OcrResult,
        safety_settings=[      
            { 'category': 'HARM_CATEGORY_HATE_SPEECH', 'threshold': 'BLOCK_NONE' },
            { 'category': 'HARM_CATEGORY_SEXUALLY_EXPLICIT', 'threshold': 'BLOCK_NONE' },
            { 'category': 'HARM_CATEGORY_HARASSMENT', 'threshold': 'BLOCK_NONE' },
            { 'category': 'HARM_CATEGORY_DANGEROUS_CONTENT', 'threshold': 'BLOCK_NONE' }
        ],
    )

def ocr_page(client: genai.Client, config: types.GenerateContentConfig, image: PIL.Image.Image, model_name: str) -> tuple[str, ConfidenceLevel]:
    """
    Extracts text from a single image using the specified Gemini model.
    
    The model returns structured JSON containing the transcribed text and a self-assessed
    confidence level (HIGH, MEDIUM, or LOW).
    
    Args:
        client (genai.Client): The initialized Google GenAI client.
        config (types.GenerateContentConfig): The configuration including instructions and safety settings.
        image (PIL.Image.Image): The opened image file to transcribe.
        model_name (str): The name of the Gemini model to invoke.
        
    Returns:
        tuple[str, ConfidenceLevel]: The transcribed text and the model's self-assessed confidence.
    """
    prompt = (
        "Transcribe this Persian page. "
        "IMPORTANT: 1. Merge physical lines into paragraphs based on right-side indentation. "
        "2. Detect and apply Markdown formatting for **bold** and *italic* text. "
        "3. Assess your confidence in the transcription accuracy based on the image quality, "
        "text clarity, and any ambiguous characters. Use HIGH if the text is clearly legible, "
        "MEDIUM if some parts are uncertain, and LOW if significant portions are hard to read."
    )
    response = client.models.generate_content(
        model=model_name,
        config=config,
        contents=[prompt, image]
    )
    
    if not response.text:
        print(f" {c.BYELLOW}[Warning: API returned empty response — safety filter or block]{c.RESET}", end="")
        return "", ConfidenceLevel.LOW
    
    try:
        result = OcrResult.model_validate_json(response.text)
        if not result.text and result.confidence == ConfidenceLevel.LOW:
            print(f" {c.BYELLOW}[Warning: Model explicitly returned empty text with LOW confidence]{c.RESET}", end="")
        return result.text, result.confidence
    except Exception as parse_err:
        print(f" {c.BYELLOW}[Warning: JSON parse error '{parse_err}']{c.RESET}", end="")
        return "", ConfidenceLevel.LOW

def process_directory(client: genai.Client, image_dir: Path, output_json: Path, instructions: str, 
                      primary_model: str = "gemini-3.1-flash-lite", 
                      fallback_model: str = "gemini-3.1-pro-preview", 
                      use_flex: bool = True, normalizer=None,
                      min_confidence: str = "MEDIUM",
                      enhance_image: bool = True) -> tuple[list, dict]:
    """
    Iterates through a directory of images, performs OCR with intelligent model routing, 
    and saves progress incrementally.
    
    This function implements a cost-saving routing strategy: it attempts OCR using the cheaper 
    `primary_model` first. If the model's self-assessed confidence is below `min_confidence`, 
    it will save the low-confidence text and then retry the page using the more capable 
    `fallback_model`.
    
    The confidence ranking is: HIGH > MEDIUM > LOW.
    - min_confidence="HIGH": fallback on MEDIUM and LOW
    - min_confidence="MEDIUM": fallback only on LOW
    - min_confidence="LOW": never fallback (accept everything)
    
    Args:
        client (genai.Client): The initialized Google GenAI client.
        image_dir (Path): Directory containing the source .jpg files.
        output_json (Path): Destination for the progressive JSON save state.
        instructions (str): The system prompt for the OCR task.
        primary_model (str): The initial, usually cheaper, model to attempt OCR with.
        fallback_model (str): The more powerful model used strictly for hard-to-read pages.
        use_flex (bool): Whether to utilize the FLEX service tier.
        normalizer (hazm.Normalizer, optional): A normalizer object to clean up Persian unicode before saving.
        min_confidence (str): The minimum acceptable confidence level ("HIGH", "MEDIUM", or "LOW").
        enhance_image (bool): If True, applies contrast and sharpening to each image before OCR to
            improve detection of faint diacritics like Hamza marks.
        
    Returns:
        tuple[list, dict]: A list of page dictionaries, and a usage statistics dictionary mapping models to call counts.
    """
    config = get_ocr_config(instructions, use_flex)
    min_rank = _CONFIDENCE_RANK[ConfidenceLevel(min_confidence)]
    
    pages = []
    # State Resumption: Load existing pages to avoid redundant API calls
    if output_json.exists():
        with open(output_json, 'r', encoding='utf-8') as f:
            pages = json.load(f)
        pages.sort(key=lambda p: p["id"])
        print(style.info(f"Resumed from save state — {c.BOLD}{len(pages)}{c.RESET} pages already processed."))
        
    pages_by_id = {page["id"]: page for page in pages}
    stats = {primary_model: 0, fallback_model: 0}
    skipped_count = 0
    error_details = {}  # Map error type/description to count

    
    supported_extensions = {".jpg", ".jpeg", ".png"}
    image_files = sorted(
        [f for f in image_dir.iterdir() if f.is_file() and f.suffix.lower() in supported_extensions],
        key=lambda f: f.name
    )
    total = len(image_files)
    
    for idx, file in enumerate(image_files, start=1):
        page_id = file.stem
        progress = f"{c.DIM}[{idx}/{total}]{c.RESET}"
        
        # Check if we already have this page in the saved state
        existing_page = pages_by_id.get(page_id)
        if existing_page is not None:
            has_confidence = "confidence" in existing_page
            has_model = "model" in existing_page
            
            # Backwards compatibility: populate missing fields for existing loaded pages
            if not has_confidence:
                existing_page["confidence"] = ConfidenceLevel.LOW.value
            if not has_model:
                existing_page["model"] = primary_model
            if "image_filename" not in existing_page:
                existing_page["image_filename"] = file.name
                
            conf_val = existing_page["confidence"]
            try:
                conf_enum = ConfidenceLevel(conf_val)
                conf_rank = _CONFIDENCE_RANK[conf_enum]
            except (ValueError, KeyError):
                conf_rank = 0
                
            model_used = existing_page["model"]
            
            # If it already met the confidence threshold OR has already run the fallback model, we skip it
            if conf_rank >= min_rank or model_used == fallback_model:
                print(f"{progress} {c.DIM}✔  SKIPPED {c.RESET} {c.BOLD}{page_id}{c.RESET} "
                      f"— {confidence_color(conf_val)} via {c.DIM}{model_used}{c.RESET}")
                skipped_count += 1
                continue
                
        try:
            imfile = PIL.Image.open(file)
            if enhance_image:
                imfile = preprocess_image(imfile)
            
            # Step 1: Check if we need to run the primary model
            need_primary = True
            raw_text = ""
            confidence = ConfidenceLevel.LOW
            
            if existing_page is not None and existing_page.get("model") != fallback_model:
                raw_text = existing_page.get("content", "")
                conf_val = existing_page.get("confidence", ConfidenceLevel.LOW.value)
                try:
                    confidence = ConfidenceLevel(conf_val)
                except ValueError:
                    confidence = ConfidenceLevel.LOW
                need_primary = False
                print(f"{progress} {c.BYELLOW}⚡  ESCALATE{c.RESET} {c.BOLD}{page_id}{c.RESET} "
                      f"— previous attempt was {confidence_color(confidence.value)} ({c.DIM}{existing_page.get('model', primary_model)}{c.RESET}), skipping primary and invoking fallback.")
                
            if need_primary:
                print(f"{progress} {c.BBLUE}⟳  PRIMARY{c.RESET} {c.BOLD}{page_id}{c.RESET} "
                      f"— {c.DIM}{primary_model}{c.RESET}", end="", flush=True)
                raw_text, confidence = ocr_page(client, config, imfile, primary_model)
                stats[primary_model] += 1
                print(f"  {confidence_color(confidence.value)}")
                
                page_text = raw_text
                if normalizer and raw_text:
                    page_text = normalizer.normalize(raw_text)
                    
                if existing_page is None:
                    existing_page = {
                        "id": page_id,
                        "content": page_text,
                        "isChecked": False,
                        "confidence": confidence.value,
                        "model": primary_model,
                        "image_filename": file.name
                    }
                    pages.append(existing_page)
                    pages_by_id[page_id] = existing_page
                else:
                    existing_page["content"] = page_text
                    existing_page["confidence"] = confidence.value
                    existing_page["model"] = primary_model
                    existing_page["image_filename"] = file.name
                    
                # Save the primary model's result immediately (even if it's low confidence)
                pages.sort(key=lambda p: p["id"])
                with open(output_json, 'w', encoding='utf-8') as f:
                    json.dump(pages, f, ensure_ascii=False, indent=4)
                    
            # Step 2: Fallback Route
            current_model = existing_page.get("model", primary_model)
            if _CONFIDENCE_RANK[confidence] < min_rank and current_model != fallback_model:
                print(f"     {c.BYELLOW}⚡  FALLBACK{c.RESET} — escalating to "
                      f"{c.BOLD}{fallback_model}{c.RESET}", end="", flush=True)
                try:
                    fb_raw_text, fb_confidence = ocr_page(client, config, imfile, fallback_model)
                    stats[fallback_model] += 1
                    print(f"  {confidence_color(fb_confidence.value)}")
                    
                    fb_page_text = fb_raw_text
                    if normalizer and fb_raw_text:
                        fb_page_text = normalizer.normalize(fb_raw_text)
                        
                    # Overwrite with fallback output
                    existing_page["content"] = fb_page_text
                    existing_page["confidence"] = fb_confidence.value
                    existing_page["model"] = fallback_model
                    
                    # Save the overwritten result
                    pages.sort(key=lambda p: p["id"])
                    with open(output_json, 'w', encoding='utf-8') as f:
                        json.dump(pages, f, ensure_ascii=False, indent=4)
                except Exception as fb_e:
                    print()  # newline after the dangling print
                    err_type = type(fb_e).__name__
                    err_msg = str(fb_e)
                    err_key = f"{err_type}: {err_msg[:60]}" if err_msg else err_type
                    error_details[err_key] = error_details.get(err_key, 0) + 1
                    print(style.err(f"Fallback failed for {page_id}: {fb_e}"))
                    # Low-confidence primary output is already safely saved.
                    
        except Exception as e:
            err_type = type(e).__name__
            err_msg = str(e)
            err_key = f"{err_type}: {err_msg[:60]}" if err_msg else err_type
            error_details[err_key] = error_details.get(err_key, 0) + 1
            print(style.err(f"Error processing {file.name}: {e}"))

    # Calculate final confidence distribution across all saved pages
    conf_counts = {"HIGH": 0, "MEDIUM": 0, "LOW": 0, "UNKNOWN": 0}
    for page in pages:
        conf = page.get("confidence", "UNKNOWN")
        if conf in conf_counts:
            conf_counts[conf] += 1
        else:
            conf_counts["UNKNOWN"] += 1

    # ── Per-run stats (returned to caller for the final summary) ──────────
    stats["__skipped__"]       = skipped_count
    stats["__errors__"]        = sum(error_details.values())
    stats["__error_details__"] = error_details
    stats["__total__"]         = total
    stats["__conf_counts__"]   = conf_counts
            
    return pages, stats
