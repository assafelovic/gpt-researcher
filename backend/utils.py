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

    Image syntax inside literal code (fenced blocks, indented blocks and
    inline code spans) is left untouched: it is example text the reader
    may copy, not an image to embed, and rewriting it would leak the
    generating machine's absolute paths into the exported report.
    """
    import re

    base_path = os.path.abspath(".")

    def replace_image_url(match):
        alt_text = match.group(1)
        url = match.group(2)
        abs_path = os.path.join(base_path, url.lstrip("/"))
        return f"![{alt_text}]({abs_path})"

    # Match ![alt text](/outputs/images/...)
    pattern = r'!\[([^\]]*)\]\((/outputs/[^)]+)\)'

    def rewrite(segment: str) -> str:
        """Rewrite image URLs outside inline code spans in *segment*."""
        out = []
        pos = 0
        while pos < len(segment):
            start = segment.find("`", pos)
            if start == -1:
                out.append(re.sub(pattern, replace_image_url, segment[pos:]))
                break
            end = start
            while end < len(segment) and segment[end] == "`":
                end += 1
            ticks = segment[start:end]
            # A code span closes with a backtick run of exactly the same
            # length; longer/shorter runs are literal content.
            close = None
            scan = end
            while True:
                nxt = segment.find("`", scan)
                if nxt == -1:
                    break
                run_end = nxt
                while run_end < len(segment) and segment[run_end] == "`":
                    run_end += 1
                if run_end - nxt == len(ticks):
                    close = run_end
                    break
                scan = run_end
            if close is None:
                # Unmatched backticks are literal text, not a code span.
                out.append(re.sub(pattern, replace_image_url, segment[pos:end]))
                pos = end
                continue
            out.append(re.sub(pattern, replace_image_url, segment[pos:start]))
            out.append(segment[start:close])
            pos = close
        return "".join(out)

    fence_re = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
    parts = []
    normal = []

    def flush_normal():
        if normal:
            parts.append(rewrite("".join(normal)))
            normal.clear()

    fence = None  # (char, length) while inside a fenced code block
    prev_blank_or_code = True  # indented code cannot interrupt a paragraph
    for line in text.splitlines(keepends=True):
        stripped = line.rstrip("\r\n")
        if fence is not None:
            parts.append(line)
            m = fence_re.match(stripped)
            if (
                m
                and m.group(1)[0] == fence[0]
                and len(m.group(1)) >= fence[1]
                and not m.group(2).strip()
            ):
                fence = None
                prev_blank_or_code = True
            continue
        m = fence_re.match(stripped)
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            flush_normal()
            parts.append(line)
            fence = (m.group(1)[0], len(m.group(1)))
            prev_blank_or_code = True
            continue
        if not stripped.strip():
            normal.append(line)
            prev_blank_or_code = True
            continue
        if prev_blank_or_code and (line.startswith("    ") or line.startswith("\t")):
            flush_normal()
            parts.append(line)
            prev_blank_or_code = True
            continue
        normal.append(line)
        prev_blank_or_code = False
    flush_normal()
    return "".join(parts)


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