import re
from html import escape, unescape
import markdown
from typing import List, Dict

def extract_headers(markdown_text: str) -> List[Dict]:
    """
    Extract headers from markdown text.

    Args:
        markdown_text (str): The markdown text to process.

    Returns:
        List[Dict]: A list of dictionaries representing the header structure.
    """
    if not isinstance(markdown_text, str) or not markdown_text:
        return []
    headers = []
    parsed_md = markdown.markdown(markdown_text, extensions=["fenced_code"])
    lines = parsed_md.split("\n")

    stack = []
    for line in lines:
        if line.startswith("<h") and len(line) > 2 and line[2].isdigit():
            level = int(line[2])
            raw_header = line[line.index(">") + 1 : line.rindex("<")]
            header_text = unescape(re.sub(r"<.*?>", "", raw_header)).strip()

            while stack and stack[-1]["level"] >= level:
                stack.pop()

            header = {
                "level": level,
                "text": header_text,
            }
            if stack:
                stack[-1].setdefault("children", []).append(header)
            else:
                headers.append(header)

            stack.append(header)

    return headers

def extract_sections(markdown_text: str) -> List[Dict[str, str]]:
    """
    Extract all written sections from subtopic report.

    Args:
        markdown_text (str): Subtopic report text.

    Returns:
        List[Dict[str, str]]: List of sections, each section is a dictionary containing
        'section_title' and 'written_content'.
    """
    if not isinstance(markdown_text, str) or not markdown_text:
        return []
    sections = []
    parsed_md = markdown.markdown(markdown_text, extensions=["fenced_code"])
    
    pattern = r'<h[1-6]\b[^>]*>(.*?)</h[1-6]>(.*?)(?=<h[1-6]\b|$)'
    matches = re.findall(pattern, parsed_md, re.DOTALL)
    
    for title, content in matches:
        # A <br> is a line break in the rendered text, not markup to drop:
        # stripping it would join the surrounding words ("First<br>Second"
        # became "FirstSecond"). Python-Markdown emits a newline after the
        # <br /> of a Markdown hard break, so consume one following newline
        # to keep that a single break. Literal tags in code spans are
        # escaped (&lt;br&gt;) in the HTML and do not match here.
        content = re.sub(r"<br\b[^>]*>\n?", "\n", content, flags=re.IGNORECASE)
        # Decode after stripping tags so escaped code such as &lt;tag&gt;
        # remains visible text rather than being mistaken for HTML markup.
        clean_content = unescape(re.sub(r'<.*?>', '', content)).strip()
        if clean_content:
            sections.append({
                "section_title": unescape(re.sub(r'<.*?>', '', title)).strip(),
                "written_content": clean_content
            })
    
    return sections

def _toc_label(text: str) -> str:
    """Escape Markdown markers so a renderer shows the heading text as written."""
    markers = (
        r"[\\`*\[~|]|_{2,}|\b_|_\b"  # inline markup
        r"|\.{3,}"  # Showdown turns three dots into an ellipsis
        r"|^[#+-]|^\d+(?=[.)](?:\s|$))"  # headings, rules and list markers
    )

    def escape_marker(match: re.Match) -> str:
        marker = match[0]
        # A number is escaped at its separator: "1\\. Results". :-)
        return marker + "\\" if marker.isdigit() else "".join("\\" + char for char in marker)

    single_line = " ".join(text.split())
    return re.sub(markers, escape_marker, escape(single_line, quote=False))


def table_of_contents(markdown_text: str) -> str:
    """
    Generate a table of contents for the given markdown text.

    Args:
        markdown_text (str): The markdown text to process.

    Returns:
        str: The generated table of contents.
    """
    if not isinstance(markdown_text, str):
        return ""

    def generate_table_of_contents(headers, indent_level=0):
        toc = ""
        for header in headers:
            toc += " " * (indent_level * 4) + "- " + _toc_label(header["text"]) + "\n"
            if "children" in header:
                toc += generate_table_of_contents(header["children"], indent_level + 1)
        return toc

    try:
        headers = extract_headers(markdown_text)
        toc = "## Table of Contents\n\n" + generate_table_of_contents(headers)
        return toc
    except Exception as e:
        print("table_of_contents Exception : ", e)
        return markdown_text

def _reference_destination(url: str) -> str:
    """Use an angle-bracket destination when the URL has unmatched parentheses."""
    depth = 0
    for char in url:
        if char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                return f"<{url}>"
            depth -= 1
    return f"<{url}>" if depth else url


def add_references(report_markdown: str, visited_urls: set) -> str:
    """
    Add references to the markdown report.

    Args:
        report_markdown (str): The existing markdown report.
        visited_urls (set): A set of URLs that have been visited during research.

    Returns:
        str: The updated markdown report with added references.
    """
    if not isinstance(report_markdown, str):
        report_markdown = "" if report_markdown is None else str(report_markdown)
    if visited_urls is None:
        return report_markdown
    try:
        url_markdown = "\n\n\n## References\n\n"
        # Sort so the reference list is deterministic. ``visited_urls`` is a
        # set, whose iteration order varies from run to run (and across
        # processes), which made the final report's References section
        # non-reproducible for the same inputs.
        reference_links = []
        for url in sorted(visited_urls):
            destination = _reference_destination(url)
            reference_links.append(f"- [{url}]({destination})\n")
        url_markdown += "".join(reference_links)
        updated_markdown_report = report_markdown + url_markdown
        return updated_markdown_report
    except Exception as e:
        print(f"Encountered exception in adding source urls : {e}")
        return report_markdown
