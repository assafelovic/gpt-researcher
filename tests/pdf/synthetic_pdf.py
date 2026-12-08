"""Builds small PDFs in code, with chosen fonts, shapes, images and form fields.

Used by the classifier tests, and to generate fixtures at test time so that a fresh
clone can test the classifier without any downloaded PDF. Only the standard 14 PDF
fonts are used (nothing embedded), so each page is a few hundred bytes. A picture
of text (a scan) is drawn with Pillow and embedded as a compressed image.
"""

import zlib
from dataclasses import dataclass, field

PROSE = "Language model pretraining has led to significant performance gains across many tasks."


@dataclass
class Page:
    lines: list[tuple[str, str, float]] = field(default_factory=list)  # (font, text, size): Helvetica, Courier, Symbol...
    width: float = 595
    height: float = 842
    rectangles: list[tuple[float, float, float, float]] = field(default_factory=list)  # filled boxes (x, y, w, h)
    image: tuple[float, float, float, float] | None = None  # (x, y, w, h) of a picture, e.g. a whole-page scan
    image_text: tuple[str, ...] = ()  # lines drawn in that picture (a scan with words to read); none: plain grey
    form_fields: int = 0


def build_pdf(lines=(), **page) -> bytes:
    """A one-page PDF; the other keyword arguments are those of Page."""
    return build_document([Page(lines=list[tuple[str, str, float]](lines), **page)])


def build_document(pages: list[Page]) -> bytes:
    fonts = sorted({font for page in pages for font, _, _ in page.lines})
    objects: dict[int, bytes] = {}
    next_id = iter(range(1, 10_000))
    catalog_id, pages_id, grey_id = next(next_id), next(next_id), next(next_id)
    font_ids = {font: next(next_id) for font in fonts}
    font_resources = " ".join(f"/F{i} {font_ids[f]} 0 R" for i, f in enumerate[str](fonts))
    font_names = {f: f"F{i}" for i, f in enumerate[str](fonts)}

    objects[grey_id] = b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceGray /BitsPerComponent 8 /Length 1 >>\nstream\n\x80\nendstream"
    for font, object_id in font_ids.items():
        objects[object_id] = f"<< /Type /Font /Subtype /Type1 /BaseFont /{font} >>".encode()

    page_ids, all_fields = [], []
    for page in pages:
        page_id, content_id = next(next_id), next(next_id)
        page_ids.append(page_id)
        content = []
        y = page.height - 72
        for font, text, size in page.lines:
            escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            content.append(f"BT /{font_names[font]} {size} Tf 72 {y:.1f} Td ({escaped}) Tj ET")
            y -= size * 1.4
        for x, ry, w, h in page.rectangles:
            content.append(f"0.5 g {x} {ry} {w} {h} re f")
        image_id = grey_id
        if page.image:
            x, iy, w, h = page.image
            if page.image_text:
                image_id = next(next_id)
                objects[image_id] = _picture_of_text(page.image_text, w, h)
            content.append(f"q {w} 0 0 {h} {x} {iy} cm /Im0 Do Q")
        stream = "\n".join(content).encode("latin-1")
        objects[content_id] = b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"

        field_ids = [next(next_id) for _ in range(page.form_fields)]
        for i, field_id in enumerate[int](field_ids):
            objects[field_id] = (
                f"<< /Type /Annot /Subtype /Widget /FT /Tx /T (field{field_id}) /V (value {i}) "
                f"/Rect [72 {100 + 30 * i} 300 {120 + 30 * i}] /P {page_id} 0 R >>"
            ).encode()
        all_fields += field_ids
        xobjects = f" /XObject << /Im0 {image_id} 0 R >>" if page.image else ""  # only on pages that draw it
        annots = f" /Annots [{' '.join(f'{f} 0 R' for f in field_ids)}]" if field_ids else ""
        objects[page_id] = (
            f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {page.width} {page.height}] "
            f"/Resources << /Font << {font_resources} >>{xobjects} >> "
            f"/Contents {content_id} 0 R{annots} >>"
        ).encode()

    acroform = f" /AcroForm << /Fields [{' '.join(f'{f} 0 R' for f in all_fields)}] >>" if all_fields else ""
    objects[catalog_id] = f"<< /Type /Catalog /Pages {pages_id} 0 R{acroform} >>".encode()
    objects[pages_id] = f"<< /Type /Pages /Kids [{' '.join(f'{p} 0 R' for p in page_ids)}] /Count {len(page_ids)} >>".encode()

    out = bytearray(b"%PDF-1.7\n")
    offsets = {}
    for object_id in sorted(objects):
        offsets[object_id] = len(out)
        out += f"{object_id} 0 obj\n".encode() + objects[object_id] + b"\nendobj\n"
    size = max(objects) + 1
    xref = len(out)
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    out += "".join(f"{offsets[i]:010d} 00000 n \n" if i in offsets else "0000000000 65535 f \n" for i in range(1, size)).encode()
    out += f"trailer\n<< /Size {size} /Root {catalog_id} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def _picture_of_text(lines: tuple[str, ...], width_pt: float, height_pt: float) -> bytes:
    """A greyscale image XObject of black lines of text on white, like a scanned page, at 150 DPI."""
    from PIL import Image, ImageDraw, ImageFont

    scale = 150 / 72
    w, h = int(width_pt * scale), int(height_pt * scale)
    picture = Image.new("L", (w, h), 255)
    draw = ImageDraw.Draw(picture)
    font = ImageFont.load_default(size=int(14 * scale))
    for i, line in enumerate(lines):
        draw.text((int(24 * scale), int((24 + i * 26) * scale)), line, fill=0, font=font)
    data = zlib.compress(picture.tobytes())
    return (
        f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace /DeviceGray "
        f"/BitsPerComponent 8 /Filter /FlateDecode /Length {len(data)} >>\nstream\n"
    ).encode() + data + b"\nendstream"


SCANNED_TEXT = ("Quarterly revenue grew by 12 percent", "Operating costs fell in every region")

# One page of each page type, in this order. Used as a generated fixture (see cases.py).
_BODY = [("Helvetica", PROSE, 10)] * 30
ALL_TYPES_PAGES: list[tuple[str, Page]] = [
    ("text", Page(lines=_BODY)),
    ("table", Page(lines=_BODY[:10] + [("Helvetica", "BERT 84.1 90.9 79.0 81.8", 10)] * 5)),
    ("figure", Page(lines=_BODY[:8], rectangles=[(72, 100, 450, 400)])),
    ("math", Page(lines=_BODY[:20] + [("Symbol", "a b g d e q l m s S P W", 11)] * 12)),
    ("code", Page(lines=[("Helvetica", "Listing 1: training loop", 10)] + [("Courier", "for step in range(num_steps):  loss = model(batch)", 9)] * 25)),
    ("form", Page(lines=[("Helvetica", "Application form", 12)], form_fields=3)),
    ("slide", Page(lines=[("Helvetica", "Results on GLUE", 36), ("Helvetica", "BERT improves every task", 24)], width=842, height=595)),
    ("blank", Page()),
    # A small page keeps OCR fast in the tests (it renders fewer pixels than a full A4 scan).
    ("scanned", Page(width=420, height=110, image=(0, 0, 420, 110), image_text=SCANNED_TEXT)),
]
