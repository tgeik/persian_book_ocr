import json
from pathlib import Path

def join_pages(pages: list, sentence_enders: tuple = ('.', '!', '؟', ':', '"', '»')) -> str:
    """
    Joins pages together, intelligently handling paragraphs vs line breaks based on Persian punctuation.
    
    If a page ends with a typical sentence-ending character (like a period or a question mark), 
    the next page starts on a new paragraph (separated by two newlines).
    If a page ends mid-sentence, the next page continues on the same line with a space.
    
    Args:
        pages (list): A list of dictionaries, where each dict has a "content" key.
        sentence_enders (tuple): Characters that signify the clean end of a sentence/paragraph.
        
    Returns:
        str: The cleanly stitched final text of the entire document.
    """
    if not pages:
        return ""
    
    page_texts = [p["content"].replace("\\*", "*") for p in pages]
    final_text = page_texts[0].strip()
    
    for i in range(1, len(page_texts)):
        prev_page = page_texts[i-1].strip()
        curr_page = page_texts[i].strip()
        
        if not curr_page:
            continue
            
        if prev_page.endswith(sentence_enders):
            final_text += "\n\n" + curr_page
        else:
            final_text += " " + curr_page
            
    return final_text

def stitch_json_file(input_json: str | Path, output_txt: str | Path, sentence_enders: tuple = ('.', '!', '؟', ':', '"', '»')):
    """
    Reads a saved JSON pages file and stitches it into a single text document.
    
    This is exposed as a standalone utility for users who want to bypass the OCR/Cleanup phases 
    and simply generate the final `.txt` document after manually proofreading the JSON via the HTML UI.
    
    Args:
        input_json (str | Path): Path to the `pages_cleaned.json` (or similar) file.
        output_txt (str | Path): Destination path for the final `booktext.txt`.
        sentence_enders (tuple): Punctuation to use for paragraph breaks.
        
    Raises:
        FileNotFoundError: If the input JSON does not exist.
    """
    input_json = Path(input_json)
    output_txt = Path(output_txt)
    
    if not input_json.exists():
        raise FileNotFoundError(f"Could not find {input_json}")
        
    with open(input_json, 'r', encoding='utf-8') as f:
        pages = json.load(f)
    
    pages.sort(key=lambda p: p["id"])
    final_text = join_pages(pages, sentence_enders)
    
    with open(output_txt, 'w', encoding='utf-8') as f:
        f.write(final_text)
        
    print(f"Successfully stitched {len(pages)} pages into {output_txt.name}")
