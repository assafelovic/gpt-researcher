import aiofiles
import urllib
import mistune
import os

async def write_to_file(filename: str, text: str) -> None:
    """Asynchronously write text to a file in UTF-8 encoding.

    Args:
        filename (str): The filename to write to.
        text (str): The text to write.
    """
    # Ensure text is a string
    if not isinstance(text, str):
        text = str(text)

    # Convert text to UTF-8, replacing any problematic characters
    text_utf8 = text.encode('utf-8', errors='replace').decode('utf-8')

    async with aiofiles.open(filename, "w", encoding='utf-8') as file:
        await file.write(text_utf8)

async def write_text_to_md(text: str, filename: str = "") -> str:
    """Writes text to a Markdown file and returns the file path.

    Args:
        text (str): Text to write to the Markdown file.

    Returns:
        str: The file path of the generated Markdown file.
    """
    import uuid

    safe_name = (filename or "").strip()[:60] or f"report-{uuid.uuid4().hex[:12]}"
    safe_name = safe_name.replace("/", "-").replace("\\", "-")
    os.makedirs("outputs", exist_ok=True)
    file_path = f"outputs/{safe_name}.md"
    await write_to_file(file_path, text)
    return urllib.parse.quote(file_path)

def _preprocess_images_for_pdf(text: str) -> str:
    """Convert web image URLs to absolute file paths for PDF generation.
    
    Transforms /outputs/images/... URLs to absolute file:// paths that
    weasyprint can resolve.
    """
    import re
    
    base_path = os.path.abspath(".")
    
    # Pattern to find markdown images with /outputs/ URLs
    def replace_image_url(match):
        alt_text = match.group(1)
        url = match.group(2)
        
        # Convert /outputs/... to absolute path
        if url.startswith("/outputs/"):
            abs_path = os.path.join(base_path, url.lstrip("/"))
            return f"![{alt_text}]({abs_path})"
        return match.group(0)
    
    # Match ![alt text](/outputs/images/...)
    pattern = r'!\[([^\]]*)\]\((/outputs/[^)]+)\)'

    # Image syntax shown as a code example (fenced, indented, inline or
    # HTML <pre>/<code>) is literal text for the reader, not an image to
    # embed, so its path must survive unchanged (#2472). Only rewrite
    # outside those regions.
    fence_re = re.compile(r'^[ ]{0,3}(`{3,}|~{3,})')
    code_span_re = re.compile(
        r'(`+)(?:(?!\1).)*?\1' r'|<(pre|code)\b[^>]*>.*?</\2>',
        re.IGNORECASE,
    )
    html_code_open_re = re.compile(r'<(pre|code)\b[^>]*>', re.IGNORECASE)

    def rewrite_outside_code_spans(line):
        parts = []
        pos = 0
        for span in code_span_re.finditer(line):
            parts.append(re.sub(pattern, replace_image_url, line[pos:span.start()]))
            parts.append(span.group(0))
            pos = span.end()
        parts.append(re.sub(pattern, replace_image_url, line[pos:]))
        return "".join(parts)

    out_lines = []
    fence = None  # (marker char, marker length) while inside a fenced block
    html_code_tag = None  # "pre"/"code" while inside a multi-line HTML block
    prev_blank_or_indented = True
    for line in text.split("\n"):
        if fence is not None:
            out_lines.append(line)
            closing = fence_re.match(line)
            if (closing and closing.group(1)[0] == fence[0]
                    and len(closing.group(1)) >= fence[1]):
                fence = None
            prev_blank_or_indented = False
            continue
        if html_code_tag is not None:
            close = re.search(rf'</{html_code_tag}\s*>', line, re.IGNORECASE)
            if close is None:
                out_lines.append(line)
                prev_blank_or_indented = False
                continue
            html_code_tag = None
            out_lines.append(
                line[:close.end()]
                + rewrite_outside_code_spans(line[close.end():])
            )
            prev_blank_or_indented = False
            continue
        opening = fence_re.match(line)
        if opening:
            fence = (opening.group(1)[0], len(opening.group(1)))
            out_lines.append(line)
            prev_blank_or_indented = False
            continue
        if prev_blank_or_indented and re.match(r'(?: {4}|\t)', line):
            # Indented code block (cannot interrupt a paragraph).
            out_lines.append(line)
            prev_blank_or_indented = True
            continue
        rewritten = rewrite_outside_code_spans(line)
        # An unclosed <pre>/<code> protects the following lines too.
        for tag_match in html_code_open_re.finditer(rewritten):
            tag = tag_match.group(1).lower()
            if not re.search(rf'</{tag}\s*>', rewritten[tag_match.end():],
                             re.IGNORECASE):
                html_code_tag = tag
        out_lines.append(rewritten)
        prev_blank_or_indented = not line.strip()
    return "\n".join(out_lines)


async def write_md_to_pdf(text: str, filename: str = "") -> str:
    """Converts Markdown text to a PDF file and returns the file path.

    Args:
        text (str): Markdown text to convert.

    Returns:
        str: The encoded file path of the generated PDF.
    """
    import uuid

    # Empty / whitespace-only filename previously wrote "outputs/.pdf" which
    # confuses download UIs (#1718). Prefer a stable non-empty basename.
    safe_name = (filename or "").strip()[:60] or f"report-{uuid.uuid4().hex[:12]}"
    # Replace path separators to keep the PDF under outputs/.
    safe_name = safe_name.replace("/", "-").replace("\\", "-")
    os.makedirs("outputs", exist_ok=True)
    file_path = f"outputs/{safe_name}.pdf"

    try:
        # Resolve css path relative to this backend module to avoid
        # dependency on the current working directory.
        current_dir = os.path.dirname(os.path.abspath(__file__))
        css_path = os.path.join(current_dir, "styles", "pdf_styles.css")
        
        # Preprocess image URLs for PDF compatibility
        processed_text = _preprocess_images_for_pdf(text)
        
        # Set base_url to current directory for resolving any remaining relative paths
        base_url = os.path.abspath(".")
        from md2pdf.core import md2pdf
        md2pdf(
               file_path,
               raw=processed_text,
               css=css_path,
               base_url=base_url,
            )
        print(f"Report written to {file_path}")
    except Exception as e:
        print(f"Error in converting Markdown to PDF: {e}")
        return ""

    encoded_file_path = urllib.parse.quote(file_path)
    return encoded_file_path

async def write_md_to_word(text: str, filename: str = "") -> str:
    """Converts Markdown text to a DOCX file and returns the file path.

    Args:
        text (str): Markdown text to convert.

    Returns:
        str: The encoded file path of the generated DOCX.
    """
    import uuid

    safe_name = (filename or "").strip()[:60] or f"report-{uuid.uuid4().hex[:12]}"
    safe_name = safe_name.replace("/", "-").replace("\\", "-")
    os.makedirs("outputs", exist_ok=True)
    file_path = f"outputs/{safe_name}.docx"

    try:
        from docx import Document
        from htmldocx import HtmlToDocx
        # Convert report markdown to HTML
        html = mistune.html(text)
        # Create a document object
        doc = Document()
        # Convert the html generated from the report to document format
        HtmlToDocx().add_html_to_document(html, doc)

        # Saving the docx document to file_path
        doc.save(file_path)

        print(f"Report written to {file_path}")

        encoded_file_path = urllib.parse.quote(file_path)
        return encoded_file_path

    except Exception as e:
        print(f"Error in converting Markdown to DOCX: {e}")
        return ""