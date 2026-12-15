"""A4 document layout matching api/_lib/pdf.js, using standard PDF fonts."""
import functools
import io
import json
from pathlib import Path
import re
import struct
import zlib

from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, NameObject, DecodedStreamObject, DictionaryObject, FloatObject
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader

from core.security._js import js_string, js_trim, js_truthy
from .templates import field_key_for, fill_placeholders

A4 = (595.28, 841.89)
MARGIN = 56
INK, MUTED, RULE = (.1, .13, .18), (.4, .45, .52), (.85, .87, .9)


PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
# Samples per pixel for each PNG colour type (PNG spec table 11.1).
_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def _png_chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def _salvage_png(data):
    """Read a PNG the way pdf-lib's decoder (@pdf-lib/upng) does, for files Pillow refuses.

    UPNG ignores chunk CRCs, stops at IEND or at the end of the bytes, skips the two-byte
    zlib header, never checks the Adler-32 trailer, and inflates into a zero-filled buffer
    of the expected size, so a short stream leaves the remaining scanline bytes as zero.
    The same scanlines are written back as a well-formed PNG for Pillow to unfilter.
    Interlaced images are not salvaged; the caller gets the original error.
    """
    offset, header, extras, stream = 8, None, [], bytearray()
    while offset + 8 <= len(data):
        length = int.from_bytes(data[offset:offset + 4], "big")
        kind = data[offset + 4:offset + 8]
        body = data[offset + 8:offset + 8 + length]
        if kind == b"IHDR":
            header = body
        elif kind == b"IDAT":
            stream += body
        elif kind in (b"PLTE", b"tRNS"):
            extras.append(_png_chunk(kind, body))
        elif kind == b"IEND":
            break
        offset += 12 + length
    if header is None or len(header) != 13:
        raise ValueError("PNG has no readable header")
    width, height, depth, colour, _compression, _filter, interlace = struct.unpack(">IIBBBBB", header)
    if interlace or colour not in _PNG_CHANNELS or not width or not height:
        raise ValueError("PNG cannot be salvaged")
    expected = ((width * _PNG_CHANNELS[colour] * depth + 7) // 8 + 1) * height
    raw = zlib.decompressobj(-15).decompress(bytes(stream[2:]), expected)
    raw = raw.ljust(expected, b"\x00")
    rebuilt = PNG_MAGIC + _png_chunk(b"IHDR", header) + b"".join(extras) + _png_chunk(b"IDAT", zlib.compress(raw)) + _png_chunk(b"IEND", b"")
    image = Image.open(io.BytesIO(rebuilt))
    image.load()
    return image


def png_image(data):
    """An ImageReader for PNG bytes, accepting the slightly damaged files pdf-lib embeds."""
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except (OSError, SyntaxError, ValueError, zlib.error) as error:
        if not bytes(data[:8]) == PNG_MAGIC:
            raise
        try:
            image = _salvage_png(bytes(data))
        except (OSError, SyntaxError, ValueError, zlib.error):
            raise error from None
    return ImageReader(image)


@functools.lru_cache(maxsize=1)
def metrics():
    # pdf-lib's standard-font widths and kerning, exported once from @pdf-lib/standard-fonts (WinAnsi).
    return json.loads(Path(__file__).with_name("pdf-fonts.json").read_text(encoding="utf-8"))


def safe(value):
    raw = "" if value is None else js_string(value)
    substitutes = {"\u00a0": " ", "\u2011": "-", "\u2212": "-", "\t": "    "}
    return "".join(substitutes.get(char, char) if char == "\n" or char in substitutes or str(ord(char)) in metrics()["encoding"] else "?" for char in raw)


def width(text, font, size):
    names = [metrics()["encoding"][str(ord(char))][1] for char in text]
    face = metrics()["fonts"][font]
    return sum(face["widths"].get(name, 250) + face["kerning"].get(name, {}).get(names[index + 1] if index + 1 < len(names) else "", 0) for index, name in enumerate(names)) * size / 1000


class Writer:
    def __init__(self, *, letterhead=False, serif=False):
        self.regular = "Times-Roman" if serif else "Helvetica"
        self.bold = "Times-Bold" if serif else "Helvetica-Bold"
        self.italic = "Times-Italic"
        self.width = A4[0] - MARGIN * 2
        self.top = 74 if letterhead else 0
        self.bottom = MARGIN + 24 + (22 if letterhead else 0)
        self.pages, self.y = [], 0

    def new_page(self):
        self.pages.append([])
        self.y = A4[1] - MARGIN - self.top

    def ensure(self, height):
        if not self.pages or self.y - height < self.bottom:
            self.new_page()

    def draw(self, kind, **options):
        self.pages[-1].append((kind, options))

    def draw_text(self, value, x, y, *, size=10.5, font=None, color=INK):
        self.draw("text", value=value, x=x, y=y, size=size, font=font or self.regular, color=color)

    def wrap(self, value, font, size, maximum):
        lines = []
        for raw in safe(value).split("\n"):
            line = ""
            for word in re.split(r"\s+", raw):
                if not word:
                    continue
                next_line = line + " " + word if line else word
                if width(next_line, font, size) <= maximum:
                    line = next_line
                else:
                    if line:
                        lines.append(line)
                    rest = word
                    while width(rest, font, size) > maximum:
                        cut = len(rest) - 1
                        while cut > 1 and width(rest[:cut], font, size) > maximum:
                            cut -= 1
                        lines.append(rest[:cut])
                        rest = rest[cut:]
                    line = rest
            lines.append(line)
        return lines

    def text(self, value, *, font=None, size=10.5, color=INK, indent=0, gap=6, leading=1.4):
        font = font or self.regular
        for line in self.wrap(value, font, size, self.width - indent):
            self.ensure(size * leading)
            self.draw_text(line, MARGIN + indent, self.y - size, size=size, font=font, color=color)
            self.y -= size * leading
        self.y -= gap

    def title(self, value):
        self.text(value, font=self.bold, size=17, gap=10)

    def heading(self, value):
        self.ensure(40)
        self.y -= 6
        self.text(value, font=self.bold, size=12, gap=4)

    def bullet(self, value):
        self.ensure(16)
        self.draw_text("•", MARGIN + 4, self.y - 10.5)
        self.text(value, indent=16, gap=3)

    def rule(self):
        self.ensure(12)
        self.draw("line", x=MARGIN, y=self.y - 4, x2=MARGIN + self.width, y2=self.y - 4, color=RULE, thickness=.75)
        self.y -= 14

    def rows(self, entries, label_width=150):
        for label, value in entries:
            labels = self.wrap(label, self.bold, 10, label_width - 12)
            values = self.wrap(value if js_truthy(value) else "—", self.regular, 10, self.width - label_width)
            height = 14 * max(len(labels), len(values))
            self.ensure(height + 4)
            for i, line in enumerate(labels):
                self.draw_text(line, MARGIN, self.y - 10 - i * 14, font=self.bold, size=10, color=MUTED)
            for i, line in enumerate(values):
                self.draw_text(line, MARGIN + label_width, self.y - 10 - i * 14, size=10)
            self.y -= height + 5
        self.y -= 4

    def table(self, columns, rows, totals=None):
        row_height, size = 15, 9
        total = sum(column.get("share") or 1 for column in columns)
        widths = [self.width * (column.get("share") or 1) / total for column in columns]
        xs = [MARGIN + sum(widths[:i]) for i in range(len(columns))]

        def cell(value, index, font, color):
            label = safe(value)
            x = xs[index] + widths[index] - 4 - width(label, font, size) if columns[index].get("align") == "right" else xs[index] + 4
            self.draw_text(label, x, self.y - 10.5, size=size, font=font, color=color)

        def header():
            self.ensure(row_height * 2)
            self.draw("rect", x=MARGIN, y=self.y - row_height, width=self.width, height=row_height, color=(.95, .95, .97))
            for i, column in enumerate(columns):
                cell(column["label"], i, self.bold, MUTED)
            self.y -= row_height
        header()
        for row in rows:
            if self.y - row_height < self.bottom:
                self.new_page()
                header()
            for i, value in enumerate(row):
                cell(value, i, self.regular, INK)
            self.draw("line", x=MARGIN, y=self.y - row_height, x2=MARGIN + self.width, y2=self.y - row_height, color=RULE, thickness=.4)
            self.y -= row_height
        if totals:
            if self.y - row_height < self.bottom:
                self.new_page()
                header()
            for i, value in enumerate(totals):
                cell(value, i, self.bold, INK)
            self.y -= row_height
        self.y -= 8

    def signature_block(self, name, heading="Signed by the borrower"):
        self.ensure(132)
        self.y -= 8
        self.draw_text(safe(heading), MARGIN, self.y - 11, font=self.bold, size=11)
        self.y -= 24
        bottom = self.y - 64
        self.draw("rect", x=MARGIN, y=bottom, width=220, height=64, border=RULE, thickness=.75, dash=[3, 3])
        self.draw_text("Signature", MARGIN + 6, bottom + 6, size=7, color=MUTED)
        date_x = MARGIN + 260
        self.draw("line", x=date_x, y=bottom, x2=date_x + 150, y2=bottom, color=RULE, thickness=.75)
        self.draw_text("Date", date_x, bottom - 11, size=8, color=MUTED)
        self.draw_text(safe(name or ""), MARGIN, bottom - 14, font=self.bold, size=10)
        self.y = bottom - 30
        return {"pageIndex": len(self.pages) - 1, "x": MARGIN + 4, "y": bottom + 4, "width": 212, "height": 56, "date": {"x": date_x, "y": bottom + 5}}

    def image(self, data, max_width=220, max_height=80):
        image = png_image(data)
        w, h = image.getSize()
        scale = min(max_width / w, max_height / h, 1)
        self.ensure(h * scale + 8)
        self.draw("image", image=image, x=MARGIN, y=self.y - h * scale, width=w * scale, height=h * scale)
        self.y -= h * scale + 8

    def render(self, *, title="", producer="Loan Origination workspace", footer=None, letterhead=None):
        stream = io.BytesIO()
        pdf = canvas.Canvas(stream, pagesize=A4, pageCompression=1)
        pdf.setTitle(title)
        pdf.setProducer(producer)
        for index, operations in enumerate(self.pages):
            for kind, options in operations:
                self.paint(pdf, kind, options)
            if letterhead:
                self.letterhead(pdf, letterhead)
            if footer is not False:
                line = (js_string(footer) + "   ·   " if js_truthy(footer) else "") + f"Page {index + 1} of {len(self.pages)}"
                self.paint(pdf, "text", {"value": safe(line), "x": MARGIN, "y": MARGIN / 2, "size": 8, "font": self.regular, "color": MUTED})
            pdf.showPage()
        pdf.save()
        return stream.getvalue()

    @staticmethod
    def paint(pdf, kind, options):
        pdf.saveState()
        if kind == "text":
            pdf.setFillColorRGB(*options["color"])
            pdf.setFont(options["font"], options["size"])
            for index, line in enumerate(options["value"].split("\n")):
                text = pdf.beginText(options["x"], options["y"] - index * 24)
                text.setFont(options["font"], options["size"])
                # ReportLab otherwise emits bullet at 0x7f, which copies/extracts as DEL.
                # Emit pdf-lib's actual WinAnsi bytes with the same standard font.
                encoded = bytes(metrics()["encoding"][str(ord(char))][0] for char in line)
                text._code.append("<" + encoded.hex().upper() + "> Tj")
                pdf.drawText(text)
        elif kind == "line":
            pdf.setStrokeColorRGB(*options["color"])
            pdf.setLineWidth(options["thickness"])
            pdf.line(options["x"], options["y"], options["x2"], options["y2"])
        elif kind == "rect":
            border = options.get("border")
            if border:
                pdf.setStrokeColorRGB(*border)
                pdf.setLineWidth(options.get("thickness", 1))
                if options.get("dash"):
                    pdf.setDash(options["dash"])
            if options.get("color"):
                pdf.setFillColorRGB(*options["color"])
            pdf.rect(options["x"], options["y"], options["width"], options["height"], stroke=bool(border), fill=bool(options.get("color")))
        elif kind == "image":
            pdf.drawImage(options["image"], options["x"], options["y"], width=options["width"], height=options["height"], mask="auto")
        pdf.restoreState()

    def letterhead(self, pdf, head):
        color = head.get("colour") or ""
        if re.fullmatch(r"#?[0-9a-fA-F]{6}", color):
            color = color.lstrip("#")
            color = tuple(int(color[i:i + 2], 16) / 255 for i in (0, 2, 4))
        else:
            color = INK
        top, right, name_x = A4[1] - MARGIN + 18, A4[0] - MARGIN, MARGIN
        logo = head.get("logo")
        if logo and logo.get("bytes"):
            try:
                image = png_image(logo["bytes"])
                w, h = image.getSize()
                scale = min(40 / h, 120 / w)
                self.paint(pdf, "image", {"image": image, "x": MARGIN, "y": top - 40, "width": w * scale, "height": h * scale})
                name_x += w * scale + 10
            except Exception:
                pass
        self.paint(pdf, "text", {"value": safe(head.get("name") or ""), "x": name_x, "y": top - 25, "size": 14, "font": self.bold, "color": color})
        contacts = [js_trim(safe(head.get(key) or "")) for key in ("address", "contacts")]
        for index, line in enumerate(line for line in contacts if line):
            self.paint(pdf, "text", {"value": line, "x": right - width(line, self.regular, 8), "y": top - 12 - index * 11, "size": 8, "font": self.regular, "color": MUTED})
        for y, height in ((top - 52, 3), (MARGIN / 2 + 14, 1)):
            self.paint(pdf, "rect", {"x": MARGIN, "y": y, "width": self.width, "height": height, "color": color})


def render_text_template(*, title, body, values, footer=None, letterhead=None, signature=True, producer="Loan Origination workspace"):
    writer = Writer(letterhead=bool(letterhead), serif=bool(letterhead and letterhead.get("serif")))
    writer.new_page()
    filled_title = fill_placeholders(title, values)
    writer.title(filled_title)
    spots, paragraph = [], []
    signature_name = " ".join(js_string(value) for value in (values.get("customer_name"), "for " + js_string(values["company_name"]) if js_truthy(values.get("company_name")) else None) if js_truthy(value))

    def flush():
        if paragraph:
            writer.text("\n".join(paragraph), gap=8)
        paragraph.clear()
    for template_line in re.split(r"\r?\n", js_string(body) if js_truthy(body) else ""):
        if js_trim(template_line) == "{{customer_signature}}":
            flush()
            spots.append(writer.signature_block(signature_name))
            continue
        table = values.get("repayment_schedule_table")
        if js_trim(template_line) == "{{repayment_schedule}}" and table and table.get("rows"):
            flush()
            if table.get("note"):
                writer.text(table["note"], size=9.5, color=MUTED, gap=4)
            writer.table(table["columns"], table["rows"], table.get("totals"))
            continue
        line = fill_placeholders(template_line, values).rstrip()
        if not js_trim(template_line):
            flush()
        elif not js_trim(line):
            continue
        elif template_line.startswith("## "):
            flush()
            writer.heading(line[3:])
        elif re.match(r"^\s*[-*] ", template_line):
            flush()
            writer.bullet(re.sub(r"^\s*[-*] ", "", line))
        else:
            paragraph.append(js_trim(line))
    flush()
    if signature and not spots:
        spots.append(writer.signature_block(signature_name))
    return {"bytes": writer.render(title=filled_title, producer=producer, footer=footer, letterhead=letterhead), "signatureSpots": spots}


def inspect_pdf(data):
    # pdf-lib accepts a numeric PDF header with no objects, then fails at getForm().
    # Keep that existing handler message rather than substituting a different refusal.
    if re.match(rb"%PDF-[0-9]+\.[0-9]+", data) and not re.search(rb"[0-9]+\s+[0-9]+\s+obj\b", data):
        raise ValueError("Cannot read properties of undefined (reading 'getOrCreateAcroForm')")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("This PDF is password-protected. Upload a copy without a password.")
        return {"pages": len(reader.pages), "fields": list((reader.get_fields() or {}).keys())}
    except Exception as error:
        if "password-protected" in str(error):
            raise
        raise ValueError("This file couldn’t be read as a PDF.") from None


def full_field_name(field):
    parts = []
    visited = set()
    while field and id(field) not in visited:
        visited.add(id(field))
        if field.get("/T") is not None:
            parts.append(str(field["/T"]))
        field = field.get("/Parent")
        field = field.get_object() if field is not None else None
    return ".".join(reversed(parts))


def field_frame(widget):
    """pdf-lib redraws the widget's background/border around an updated text field."""
    rect = widget.get("/Rect", [0, 0, 0, 0])
    style = widget.get("/BS")
    style = style.get_object() if style is not None else {}
    thickness = float(style.get("/W", 0))
    appearance = widget.get("/MK")
    appearance = appearance.get_object() if appearance is not None else {}
    background, border = appearance.get("/BG"), appearance.get("/BC")

    def color(values, stroke=False):
        operator = {1: "G" if stroke else "g", 3: "RG" if stroke else "rg", 4: "K" if stroke else "k"}.get(len(values or []))
        return " ".join(str(float(number)) for number in values) + " " + operator if operator else ""
    fill, stroke = color(background), color(border, True) if thickness else ""
    if not fill and not stroke:
        return b""
    command = "B" if fill and stroke else "f" if fill else "S"
    return (f"q\n{fill}\n{stroke}\n{thickness} w\n{thickness / 2} {thickness / 2} {float(rect[2] - rect[0]) - thickness} {float(rect[3] - rect[1]) - thickness} re\n{command}\nQ\n").encode()


def widget_appearance(widget):
    appearance = widget.get("/AP")
    appearance = appearance.get_object() if appearance is not None else {}
    normal = appearance.get("/N")
    normal = normal.get_object() if normal is not None else None
    if normal is not None and not hasattr(normal, "get_data"):
        state = widget.get("/AS") or "/Off"
        normal = normal.get(state)
        normal = normal.get_object() if normal is not None else None
    return normal


def inherited(field, key, fallback=None):
    visited = set()
    while field and id(field) not in visited:
        visited.add(id(field))
        if key in field:
            return field[key]
        field = field.get("/Parent")
        field = field.get_object() if field is not None else None
    return fallback


def text_field_appearance(widget, value, writer):
    """pdf-lib's standard Helvetica text-field appearance, independent of the old font."""
    rectangle = widget["/Rect"]
    original_w, original_h = float(rectangle[2] - rectangle[0]), float(rectangle[3] - rectangle[1])
    mk = widget.get("/MK")
    mk = mk.get_object() if mk is not None else {}
    rotation = float(mk.get("/R", 0))
    rotation = int(rotation) if rotation in (0, 90, 180, 270) else 0
    w, h = (original_h, original_w) if rotation in (90, 270) else (original_w, original_h)
    bs = widget.get("/BS")
    border = float(bs.get_object().get("/W", 0)) if bs is not None else 0
    flags = int(inherited(widget, "/Ff", 0))
    multiline, combed = bool(flags & (1 << 12)), bool(flags & (1 << 24))
    padding = 0 if combed else 1
    bx, by = border + padding, border + padding
    bw, bh = w - bx * 2, h - by * 2
    alignment = int(inherited(widget, "/Q", 0))
    size, color, source = None, None, widget
    visited = set()
    while source and id(source) not in visited:
        visited.add(id(source))
        da = str(source.get("/DA", ""))
        font_matches = list(re.finditer(r"/[^\x00\t\n\f\r ]+[\x00\t\n\f\r ]+(\d*\.\d+|\d+)[\x00\t\n\f\r ]+Tf", da))
        color_matches = list(re.finditer(r"(?:\d*\.\d+|\d+)(?:[\x00\t\n\f\r ]+(?:\d*\.\d+|\d+)){0,3}[\x00\t\n\f\r ]+(?:rg|g|k)\b", da))
        if size is None and font_matches:
            size = float(font_matches[-1][1])
        if color is None and color_matches:
            color = color_matches[-1][0]
        source = source.get("/Parent")
        source = source.get_object() if source is not None else None
    size, color = size or 0, color or "0 0 0 rg"
    raw = safe(value)
    cleaned = re.sub(r"[\t\u0085\u2028\u2029]", "    ", raw).replace("\b", "").replace("\v", "")
    line = re.sub(r"[\n\f\r\v]", " ", cleaned)
    inputs = re.split(r"\r\n|[\n\r\f]", cleaned) if multiline else [line]
    font = metrics()["fonts"]["Helvetica"]
    ascender, full_height = font["ascender"] / 1000, (font["ascender"] - font["descender"]) / 1000
    cell_count = int(inherited(widget, "/MaxLen", 0))
    if combed and not multiline and len(line) > cell_count:
        raise ValueError(f"Failed to layout combed text as lineLength={len(line)} is greater than cellCount={cell_count}")
    if not size:
        size = 500
        for trial in range(4, 500):
            if combed and not multiline:
                cell_width = bw / cell_count if cell_count else float("inf")
                too_large = any(width(char, "Helvetica", trial) > cell_width * .75 for char in line) or ascender * trial > bh
            else:
                used = 0
                for input_line in inputs:
                    used += 1
                    remaining = bw
                    words = input_line.split(" ")
                    for index, word in enumerate(words):
                        word_width = width(word + (" " if index + 1 < len(words) else ""), "Helvetica", trial)
                        remaining -= word_width
                        if remaining <= 0:
                            used += 1
                            remaining = bw - word_width
                too_large = (not multiline and used > len(inputs)) or full_height * trial * 1.2 * used > abs(bh)
            if too_large:
                size = trial - 1
                break
    lines = []
    if multiline:
        y = by + bh
        for input_line in inputs:
            remainder = input_line
            while remainder is not None:
                cut, chunk, tail = len(remainder), remainder, None
                while cut > 0:
                    candidate = remainder[:cut]
                    if width(candidate, "Helvetica", size) < bw:
                        chunk, tail = candidate, remainder[cut:] or None
                        break
                    spaces = [i for i, char in enumerate(candidate) if char.isspace()]
                    cut = spaces[-1] if spaces else 0
                y -= full_height * size * 1.2
                text_width = width(chunk, "Helvetica", size)
                x = bx + ((bw - text_width) / 2 if alignment == 1 else bw - text_width if alignment == 2 else 0)
                lines.append((chunk, x, y))
                remainder = js_trim(tail) if tail is not None else None
    elif combed:
        cell_width = bw / cell_count if cell_count else 0
        y = by + (bh - ascender * size) / 2
        lines = [(char, bx + cell_width * (index + .5) - width(char, "Helvetica", size) / 2, y) for index, char in enumerate(line)]
    else:
        text_width = width(line, "Helvetica", size)
        x = bx + ((bw - text_width) / 2 if alignment == 1 else bw - text_width if alignment == 2 else 0)
        lines = [(line, x, by + (bh - ascender * size) / 2)]
    stream = io.BytesIO()
    pdf = canvas.Canvas(stream, pagesize=(original_w, original_h), pageCompression=0)
    pdf.saveState()
    if rotation:
        translations = {90: (original_w, 0), 180: (original_w, original_h), 270: (0, original_h)}
        pdf.translate(*translations[rotation])
        pdf.rotate(rotation)
    frame_widget = dict(widget)
    frame_widget["/Rect"] = [0, 0, w, h]
    pdf.addLiteral(field_frame(frame_widget).decode())
    path = pdf.beginPath()
    path.rect(bx, by, bw, bh)
    pdf.clipPath(path, stroke=0, fill=0)
    pdf.addLiteral(color)
    for text, x, y in lines:
        command = pdf.beginText(x, y)
        command.setFont("Helvetica", size)
        encoded = bytes(metrics()["encoding"][str(ord(char))][0] for char in text)
        command._code.append("<" + encoded.hex().upper() + "> Tj")
        pdf.drawText(command)
    pdf.restoreState()
    pdf.showPage()
    pdf.save()
    page = PdfReader(io.BytesIO(stream.getvalue())).pages[0]
    appearance = DecodedStreamObject()
    appearance.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Form"),
                       NameObject("/BBox"): ArrayObject([FloatObject(value) for value in (0, 0, original_w, original_h)]),
                       NameObject("/Resources"): page["/Resources"].clone(writer)})
    appearance.set_data(page.get_contents().get_data())
    return appearance


def fill_uploaded_pdf(data, *, values, summary=None, footer=None):
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        raise ValueError("This PDF is password-protected. Upload a copy without a password.")
    fields = reader.get_fields() or {}
    writer = PdfWriter(clone_from=reader)
    signature_spots, filled, updated = [], 0, {}
    for name, field in fields.items():
        key = field_key_for(name)
        if key == "customer_signature":
            continue
        if field.get("/FT") == "/Tx" and key in values:
            value = safe(values[key])
            source = field.indirect_reference.get_object() if getattr(field, "indirect_reference", None) is not None else field
            maximum = inherited(source, "/MaxLen")
            if maximum is not None and len(value) > int(maximum):
                raise ValueError(f"Attempted to set text with length={len(value)} for TextField with maxLength={maximum} and name={name}")
            updated[name] = value
            filled += 1
        else:
            updated[name] = field.get("/V", "/Off" if field.get("/FT") == "/Btn" else "")
    pages_by_ref = {(page.indirect_reference.idnum, page.indirect_reference.generation): index for index, page in enumerate(reader.pages)}
    for page in reader.pages:
        for reference in page.get("/Annots", []):
            widget = reference.get_object()
            if widget.get("/Subtype") != "/Widget" or field_key_for(full_field_name(widget)) != "customer_signature":
                continue
            page_ref = widget.get("/P")
            page_index = pages_by_ref.get((page_ref.idnum, page_ref.generation), 0) if page_ref is not None else 0
            rect = widget.get("/Rect", [0, 0, 0, 0])
            signature_spots.append({"pageIndex": page_index, "x": float(rect[0]), "y": float(rect[1]), "width": float(rect[2] - rect[0]), "height": float(rect[3] - rect[1])})
    originals = {}
    for page_index, page in enumerate(writer.pages):
        annotations = page.get("/Annots")
        if annotations is not None:
            page[NameObject("/Annots")] = ArrayObject([ref for ref in annotations if field_key_for(full_field_name(ref.get_object())) != "customer_signature"])
            for reference in page["/Annots"]:
                widget = reference.get_object()
                name = full_field_name(widget)
                if name in fields and widget.get("/Subtype") == "/Widget":
                    original = widget_appearance(widget)
                    if original is not None:
                        saved = DecodedStreamObject()
                        saved.update({key: value for key, value in original.items() if key not in ("/Length", "/Filter", "/DecodeParms")})
                        saved.set_data(original.get_data())
                        originals[(page_index, name)] = saved
    if fields:
        missing = set()
        for page in writer.pages:
            for reference in page.get("/Annots", []):
                widget = reference.get_object()
                name = full_field_name(widget)
                if name in fields and widget_appearance(widget) is None and not (fields[name].get("/FT") == "/Tx" and field_key_for(name) in values):
                    missing.add(name)
        if missing:
            writer.update_page_form_field_values(None, {name: value for name, value in updated.items() if name in missing}, auto_regenerate=False, flatten=False)
        for page_index, page in enumerate(writer.pages):
            kept = []
            for reference in page.get("/Annots", []):
                widget = reference.get_object()
                name = full_field_name(widget)
                if widget.get("/Subtype") != "/Widget" or name not in fields:
                    kept.append(reference)
                    continue
                is_changed = fields[name].get("/FT") == "/Tx" and field_key_for(name) in values
                normal = text_field_appearance(widget, values[field_key_for(name)], writer) if is_changed else originals.get((page_index, name)) or widget_appearance(widget)
                if normal is not None:
                    rect = widget.get("/Rect", [0, 0, 0, 0])
                    writer._add_apstream_object(page, normal, f"los_{page_index}_{len(kept)}_{reference.idnum}", float(rect[0]), float(rect[1]))
            page[NameObject("/Annots")] = ArrayObject(kept)
        writer.root_object.pop(NameObject("/AcroForm"), None)
    if not filled and summary:
        layout = Writer()
        layout.new_page()
        layout.title(summary["title"])
        layout.text(summary["intro"], color=MUTED)
        layout.rows(summary["rows"])
        if footer:
            layout.text(footer, size=8, color=MUTED)
        appendix = PdfReader(io.BytesIO(layout.render(title=summary["title"], footer=False)))
        for page in appendix.pages:
            writer.add_page(page)
    output = io.BytesIO()
    writer.write(output)
    return {"bytes": output.getvalue(), "signatureSpots": signature_spots, "filled": filled}


def sign_pdf(data, *, signature, record, signature_spots=(), signed_on=""):
    reader = PdfReader(io.BytesIO(data))
    writer = PdfWriter(clone_from=reader)
    image = png_image(signature)
    w, h = image.getSize()
    overlays = {}
    for spot in signature_spots:
        index = spot["pageIndex"]
        if index < 0 or index >= len(writer.pages):
            continue
        if index not in overlays:
            target = writer.pages[index]
            stream = io.BytesIO()
            overlays[index] = stream, canvas.Canvas(stream, pagesize=(float(target.mediabox.width), float(target.mediabox.height)))
        stream, pdf = overlays[index]
        scale = min(spot["width"] / w, spot["height"] / h)
        pdf.drawImage(image, spot["x"], spot["y"], width=w * scale, height=h * scale, mask="auto")
        if spot.get("date") and signed_on:
            Writer.paint(pdf, "text", {"value": safe(signed_on), "x": spot["date"]["x"], "y": spot["date"]["y"], "size": 10, "font": "Helvetica", "color": INK})
    if overlays:
        for index, (stream, pdf) in overlays.items():
            pdf.showPage()
            pdf.save()
            writer.pages[index].merge_page(PdfReader(io.BytesIO(stream.getvalue())).pages[0])
    else:
        layout = Writer()
        layout.new_page()
        layout.title("Signature record")
        layout.text(record["statement"], color=MUTED)
        layout.y -= 4
        layout.image(signature)
        layout.text(record["signerName"], font=layout.bold, gap=10)
        layout.rule()
        layout.rows(record["rows"], label_width=170)
        appendix = PdfReader(io.BytesIO(layout.render(title="Signature record", footer=False)))
        for page in appendix.pages:
            writer.add_page(page)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()
