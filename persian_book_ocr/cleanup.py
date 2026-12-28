import re
import json
from pathlib import Path
from google import genai
from google.genai import types
from ._term import c, style

def get_cleanup_config(instructions: str, use_flex: bool = True) -> types.GenerateContentConfig:
    """
    Constructs the GenerateContentConfig for the batched cleanup phase.
    
    Augments the user's instructions with strict rules preventing the AI from stripping
    out the <PAGE> delimiters necessary for reconstructing the JSON after batched inference.
    
    Args:
        instructions (str): The base system instructions for formatting fixes.
        use_flex (bool): If True, routes the request to the 'FLEX' service tier.
        
    Returns:
        types.GenerateContentConfig: The configured payload.
    """
    tier = "FLEX" if use_flex else "STANDARD"
    # Append the strict XML instructions to the user's base instructions
    augmented_instructions = (
        instructions + 
        "\n\nCRITICAL INSTRUCTION: You are receiving a batch of pages wrapped in <PAGE id=\"...\">...</PAGE> tags. "
        "You MUST preserve these tags exactly as they appear in the input. Do not alter the IDs. "
        "Return the cleaned text wrapped in the identical tags so the boundaries are maintained."
    )
    
    return types.GenerateContentConfig(
        system_instruction=augmented_instructions,
        temperature=0.1,
        top_p=0.95,
        top_k=0,
        max_output_tokens=8192,
        service_tier=tier,
        safety_settings=[      
            { 'category': 'HARM_CATEGORY_HATE_SPEECH', 'threshold': 'BLOCK_NONE' },
            { 'category': 'HARM_CATEGORY_SEXUALLY_EXPLICIT', 'threshold': 'BLOCK_NONE' },
            { 'category': 'HARM_CATEGORY_HARASSMENT', 'threshold': 'BLOCK_NONE' },
            { 'category': 'HARM_CATEGORY_DANGEROUS_CONTENT', 'threshold': 'BLOCK_NONE' }
        ],
    )

def clean_batch(client: genai.Client, config: types.GenerateContentConfig, batch: list, previous_tail: str, model_name: str) -> dict:
    """
    Sends a batch of pages to the Gemini model for context-aware text cleanup.
    
    Wraps the text of each page in <PAGE id="..."> tags and extracts them using RegEx 
    when the model replies.
    
    Args:
        client (genai.Client): The initialized Google GenAI client.
        config (types.GenerateContentConfig): The config containing the augmented instructions.
        batch (list): A list of page dictionaries to process simultaneously.
        previous_tail (str): The last N characters of the preceding batch, passed to provide context across boundaries.
        model_name (str): The name of the model to use for cleanup (e.g., 'gemini-2.5-flash').
        
    Returns:
        dict: A mapping of page IDs to their freshly cleaned string content.
    """
    # Construct the payload
    payload = ""
    if previous_tail:
        payload += f"CONTEXT FROM PREVIOUS BATCH (For reference only):\n{previous_tail}\n\n---\nTARGET TEXT TO CLEAN (Process this text):\n"
    
    for page in batch:
        payload += f'<PAGE id="{page["id"]}">\n{page["content"]}\n</PAGE>\n'
        
    try:
        response = client.models.generate_content(
            model=model_name,
            config=config,
            contents=payload,
        )
        if not response.text:
            return {}
            
        # Parse the XML-like output back into a dictionary
        pattern = re.compile(r'<PAGE\s+id=["\']([^"\']+)["\']>\s*(.*?)\s*</PAGE>', re.DOTALL)
        matches = pattern.findall(response.text)
        
        cleaned_dict = {}
        for page_id, content in matches:
            cleaned_dict[page_id] = content.strip()
            
        return cleaned_dict
    except Exception as e:
        print(f"Error during batch cleanup: {e}")
        return {}

def process_cleanup(client: genai.Client, pages: list, instructions: str, cleaned_json_path: Path, model_name: str = "gemini-2.5-flash", use_flex: bool = True, batch_size: int = 10, context_chars: int = 400) -> list:
    """
    Iterates through OCR'd pages in batches and runs them through a cleanup model to fix formatting.
    
    Includes built-in state resumption and automatically retries batches if the model hallucinates 
    and drops page boundary tags.
    
    Args:
        client (genai.Client): The initialized Google GenAI client.
        pages (list): The complete list of page dictionaries from the OCR phase.
        instructions (str): The cleanup instructions.
        cleaned_json_path (Path): Path to persist the cleaned state.
        model_name (str): The model used for the cleanup pass.
        use_flex (bool): Whether to utilize the FLEX service tier.
        batch_size (int): Number of pages to process per API request.
        context_chars (int): The number of characters to retain from the previous batch to provide context.
        
    Returns:
        list: The fully processed, stitched list of page dictionaries.
    """
    config = get_cleanup_config(instructions, use_flex)
    
    # Load existing cleaned pages if resuming
    cleaned_pages = []
    existing_ids = set()
    if cleaned_json_path.exists():
        try:
            with open(cleaned_json_path, 'r', encoding='utf-8') as f:
                cleaned_pages = json.load(f)
            existing_ids = {p["id"] for p in cleaned_pages}
            print(style.info(f"Resumed cleanup — {c.BOLD}{len(cleaned_pages)}{c.RESET} pages already cleaned."))
        except Exception:
            pass

    # Find the last previous_tail if resuming
    previous_tail = ""
    if cleaned_pages:
        previous_tail = cleaned_pages[-1]["content"][-context_chars:]
        
    # We only want to process pages that haven't been cleaned yet
    pages_to_process = [p for p in pages if p["id"] not in existing_ids]
    
    if not pages_to_process:
        print(style.ok("All pages are already cleaned!"))
        cleaned_dict_final = {p["id"]: p for p in cleaned_pages}
        return [cleaned_dict_final.get(p["id"], p) for p in pages]

    # Group into batches
    batches = [pages_to_process[i:i + batch_size] for i in range(0, len(pages_to_process), batch_size)]
    
    for b_idx, batch in enumerate(batches):
        print(f"{c.DIM}[batch {b_idx + 1}/{len(batches)}]{c.RESET} "
              f"Cleaning {c.BOLD}{batch[0]['id']}{c.RESET} — {c.BOLD}{batch[-1]['id']}{c.RESET} "
              f"({c.BOLD}{len(batch)}{c.RESET} pages)", end="", flush=True)
        
        max_retries = 2
        success = False
        
        for attempt in range(max_retries):
            cleaned_dict = clean_batch(client, config, batch, previous_tail, model_name)
            
            # Verify we got all pages back (catch hallucinations dropping tags)
            missing_pages = [p["id"] for p in batch if p["id"] not in cleaned_dict]
            
            if not missing_pages:
                success = True
                print(f"  {c.BGREEN}✔{c.RESET}")
                break
            else:
                print(f"\n  {c.BYELLOW}⚠{c.RESET}  Model missed {c.BOLD}{len(missing_pages)}{c.RESET} page(s). Retry {attempt+1}/{max_retries}…", end="", flush=True)
        
        if not success:
            print()  # close dangling line
        
        # Apply the cleaned text, or fallback to original if it completely failed
        for page in batch:
            cleaned_page = page.copy()
            if success and page["id"] in cleaned_dict:
                cleaned_page["content"] = cleaned_dict[page["id"]]
            else:
                print(style.warn(f"Failed to clean page {page['id']}, keeping original OCR text."))
            
            cleaned_pages.append(cleaned_page)
            
        # Update tail for the next batch to maintain context
        if cleaned_pages:
            last_text = cleaned_pages[-1]["content"]
            previous_tail = last_text[-context_chars:] if len(last_text) > context_chars else last_text
            
        # Save progress immediately after the batch
        cleaned_pages.sort(key=lambda p: p["id"])
        with open(cleaned_json_path, 'w', encoding='utf-8') as f:
            json.dump(cleaned_pages, f, ensure_ascii=False, indent=4)
            
    # Return the full list of cleaned pages safely in the original correct order
    cleaned_dict_final = {p["id"]: p for p in cleaned_pages}
    final_ordered_pages = [cleaned_dict_final.get(p["id"], p) for p in pages]
    
    return final_ordered_pages
