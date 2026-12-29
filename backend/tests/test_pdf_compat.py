"""PDF content, wrapping, pagination, fields and signature coordinates against Node."""
import base64
import io
import json
from pathlib import Path
import struct
import subprocess
import zlib

import pytest
from pypdf import PdfReader

from configuration.pdf import fill_uploaded_pdf, inspect_pdf, png_image, render_text_template, safe, sign_pdf, width
from tests import golden
from tests.node_env import offline_env

MODULE = "test_pdf_compat"


def run_node(script, payload):
    result = subprocess.run([golden.node_executable(), "--input-type=module", "-e", script], cwd=Path(__file__).resolve().parents[2], input=json.dumps(payload),
                            env=offline_env(), capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def text_pages(data):
    return [[line.strip() for line in page.extract_text().splitlines() if line.strip()] for page in PdfReader(io.BytesIO(data)).pages]


def pdf_view(value):
    """Node's PDF output with each base64 PDF read as its text pages: pdf-lib stamps every file
    with the time it was made, so two Node runs differ in bytes, never in this view."""
    if isinstance(value, list):
        return [pdf_view(item) for item in value]
    if isinstance(value, dict):
        return {key: (text_pages(base64.b64decode(item)) if key in ("data", "original") else pdf_view(item)) for key, item in value.items()}
    return value


def test_pdf_standard_font_metrics_match_node():
    samples = ["AV To Wa", "a café — € 20", "Unknown 中文 😀", "NRC\t100/2\nsecond line", "x" * 150]
    script = """
import fs from 'node:fs';import {PDFDocument,StandardFonts} from 'pdf-lib';
const source=fs.readFileSync('api/_lib/pdf.js','utf8');
const snippet=source.slice(source.indexOf('const SUBSTITUTES ='),source.indexOf('// Room kept'));
const safeFor=new Function(snippet+';return safeFor;')();
let input='';for await(const c of process.stdin)input+=c;const texts=JSON.parse(input);
const doc=await PDFDocument.create();const font=await doc.embedFont(StandardFonts.Helvetica);
console.log(JSON.stringify(texts.map(t=>{const s=safeFor(font)(t);return {safe:s,width:s.split('\\n').map(l=>font.widthOfTextAtSize(l,10.5))}})));
"""
    for source, _, expected in golden.expectations(MODULE, "font-metrics", samples, lambda: run_node(script, samples)):
        for value, answer in zip(samples, expected, strict=True):
            assert safe(value) == answer["safe"], source
            assert [width(line, "Helvetica", 10.5) for line in safe(value).split("\n")] == pytest.approx(answer["width"]), source


def rendering_samples():
    values = {"customer_name": "Ada Banda", "company_name": "", "amount": "K5,000.00", "conditions": "One\nTwo"}
    head = {"name": "Parity Lender", "address": "Plot 12, Lusaka", "contacts": "0971234567   ·   contact@example.test", "colour": "#1b4f72"}
    table = {"columns": [{"label": "No.", "share": 1}, {"label": "Amount", "share": 2, "align": "right"}],
             "rows": [[str(i), "K1,000.00"] for i in range(1, 75)], "totals": ["Total", "K74,000.00"]}
    return [
        {"title": "Loan offer", "body": "Dear {{customer_name}},\n\n## The loan\n- Amount: {{amount}}\n- Conditions: {{conditions}}\n\nPlease sign.\n{{customer_signature}}", "values": values, "footer": "Test reference"},
        {"title": "Facility letter", "body": "\n".join(["A paragraph about the loan and the customer's obligations."] * 60), "values": values, "footer": "Ref 123", "letterhead": {**head, "serif": True}},
        {"title": "Repayment schedule", "body": "The repayment schedule follows.\n{{repayment_schedule}}", "values": {**values, "repayment_schedule_table": table}, "footer": "Schedule", "letterhead": head},
        {"title": "Characters café — test", "body": "Unicode: 中文 😀\nTabs\there; non-breaking\u2011hyphen, minus \u2212, NBSP\u00a0space.\n" + "W" * 180, "values": values, "signature": False},
    ]


def test_text_pdf_layout_and_signature_spots_match_node(tmp_path):
    script = """
import {renderTextTemplate} from './api/_lib/pdf.js';
let input='';for await(const c of process.stdin)input+=c;
console.log(JSON.stringify(await Promise.all(JSON.parse(input).map(async s=>{const r=await renderTextTemplate(s);return {data:Buffer.from(r.bytes).toString('base64'),spots:r.signatureSpots}}))));
"""
    samples = rendering_samples()
    found = golden.expectations(MODULE, "text-layout", samples, lambda: run_node(script, samples), drift=pdf_view)
    rendered = [render_text_template(**sample) for sample in samples]
    for number, (source, _, answers) in enumerate(found):
        for index, (actual, expected) in enumerate(zip(rendered, answers, strict=True)):
            node_bytes = base64.b64decode(expected["data"])
            (tmp_path / f"node-{number}-{index}.pdf").write_bytes(node_bytes)
            (tmp_path / f"django-{index}.pdf").write_bytes(actual["bytes"])
            assert text_pages(actual["bytes"]) == text_pages(node_bytes), (source, index)
            assert len(actual["signatureSpots"]) == len(expected["spots"]), source
            for own, other in zip(actual["signatureSpots"], expected["spots"], strict=True):
                assert own["date"] == pytest.approx(other["date"]), source
                assert {key: value for key, value in own.items() if key != "date"} == pytest.approx({key: value for key, value in other.items() if key != "date"}), source
            assert len(PdfReader(io.BytesIO(actual["bytes"])).pages) == len(PdfReader(io.BytesIO(node_bytes)).pages), source


def test_uploaded_pdf_fields_flattening_and_inspection_match_node(tmp_path):
    script = """
import {PDFDocument} from 'pdf-lib';import {fillUploadedPdf,inspectPdf} from './api/_lib/pdf.js';
const doc=await PDFDocument.create(), page=doc.addPage([595.28,841.89]), form=doc.getForm();
for(const [name,text,y] of [['Customer Name','Old name',650],['staff_note','Keep this note',600],['customer_signature','',500]]){
 const f=form.createTextField(name);f.setText(text);f.addToPage(page,{x:60,y,width:230,height:30});}
const bytes=await doc.save();const values={customer_name:'Ada Banda'};
const result=await fillUploadedPdf(bytes,{values});
console.log(JSON.stringify({original:Buffer.from(bytes).toString('base64'),data:Buffer.from(result.bytes).toString('base64'),spots:result.signatureSpots,filled:result.filled,inspection:await inspectPdf(bytes)}));
"""
    # Node makes the input form as well as the answer: both are recorded.
    for number, (source, _, expected) in enumerate(golden.expectations(MODULE, "uploaded-fields", {}, lambda: run_node(script, {}), drift=pdf_view)):
        original = base64.b64decode(expected["original"])
        actual = fill_uploaded_pdf(original, values={"customer_name": "Ada Banda"})
        node_bytes = base64.b64decode(expected["data"])
        (tmp_path / f"filled-node-{number}.pdf").write_bytes(node_bytes)
        (tmp_path / f"filled-django-{number}.pdf").write_bytes(actual["bytes"])
        assert inspect_pdf(original) == expected["inspection"], source
        assert actual["filled"] == expected["filled"] == 1, source
        assert actual["signatureSpots"] == expected["spots"], source
        assert text_pages(actual["bytes"]) == text_pages(node_bytes), source
        reader = PdfReader(io.BytesIO(actual["bytes"]))
        assert not reader.get_fields(), source
        assert all(ref.get_object().get("/Subtype") != "/Widget" for page in reader.pages for ref in page.get("/Annots", [])), source


def test_unreadable_pdf_messages_match_node():
    samples = [b"not a PDF", b"%PDF-1.4\nthis is not really a pdf at all", b"%PDF-1.7\n%%EOF", b"%PDF-x.y\ninvalid"]
    script = """
import {inspectPdf} from './api/_lib/pdf.js';let input='';for await(const c of process.stdin)input+=c;
console.log(JSON.stringify(await Promise.all(JSON.parse(input).map(async s=>{try{return {value:await inspectPdf(Buffer.from(s,'base64'))}}catch(e){return {error:e.message}}}))));
"""
    payload = [base64.b64encode(data).decode() for data in samples]
    found = golden.expectations(MODULE, "unreadable-pdfs", payload, lambda: run_node(script, payload))
    actual = []
    for data in samples:
        try:
            actual.append({"value": inspect_pdf(data)})
        except Exception as error:
            actual.append({"error": str(error)})
    for source, _, expected in found:
        assert actual == expected, source


@pytest.mark.parametrize("mode", ["auto", "multiline", "combed", "too-long", "rotated", "inherited"])
def test_form_field_styles_and_limits_match_node(mode, tmp_path):
    script = """
import {PDFDocument,degrees,PDFName,PDFString} from 'pdf-lib';import {fillUploadedPdf} from './api/_lib/pdf.js';
let input='';for await(const c of process.stdin)input+=c;const mode=JSON.parse(input);
const doc=await PDFDocument.create(), page=doc.addPage([595.28,841.89]), field=doc.getForm().createTextField('customer_name');
field.setText('Old');field.addToPage(page,{x:60,y:500,width:220,height:80,rotate:degrees(mode==='rotated'?90:0)});
if(mode==='multiline')field.enableMultiline();if(mode==='combed'){field.setMaxLength(12);field.enableCombing();}if(mode==='too-long')field.setMaxLength(4);
field.acroField.setDefaultAppearance('0.2 0.3 0.4 rg\\n/OldFont 0 Tf');
if(mode==='inherited')field.acroField.getWidgets()[0].dict.set(PDFName.of('DA'),PDFString.of('/OldFont 12 Tf'));
const original=await doc.save({updateFieldAppearances:false});
const values={customer_name:mode==='multiline'?'First line of the customer\\nSecond line here':'Ada Banda'};
try{const result=await fillUploadedPdf(original,{values});console.log(JSON.stringify({original:Buffer.from(original).toString('base64'),data:Buffer.from(result.bytes).toString('base64'),values,filled:result.filled}));}
catch(e){console.log(JSON.stringify({original:Buffer.from(original).toString('base64'),values,error:e.message}));}
"""
    # Node makes the input form as well as the answer: both are recorded.
    for number, (source, _, expected) in enumerate(golden.expectations(MODULE, f"form-field:{mode}", mode, lambda: run_node(script, mode), drift=pdf_view)):
        original = base64.b64decode(expected["original"])
        if "error" in expected:
            with pytest.raises(ValueError) as caught:
                fill_uploaded_pdf(original, values=expected["values"])
            assert str(caught.value) == expected["error"], source
        else:
            actual = fill_uploaded_pdf(original, values=expected["values"])
            node_bytes = base64.b64decode(expected["data"])
            (tmp_path / f"{mode}-node-{number}.pdf").write_bytes(node_bytes)
            (tmp_path / f"{mode}-django.pdf").write_bytes(actual["bytes"])
            assert text_pages(actual["bytes"]) == text_pages(node_bytes), source
            assert actual["filled"] == expected["filled"], source
            def positions(data):
                result = []
                def visit(text, cm, tm, font, size):
                    if text.strip():
                        result.append((text.strip(), tm[4] * cm[0] + tm[5] * cm[2] + cm[4], tm[4] * cm[1] + tm[5] * cm[3] + cm[5], size))
                PdfReader(io.BytesIO(data)).pages[0].extract_text(visitor_text=visit)
                return result
            own, other = positions(actual["bytes"]), positions(node_bytes)
            if mode == "combed":
                # PDF libraries group the cells into text objects differently; their copied
                # text, baseline and font size still have to match.
                assert {entry[2:] for entry in own} == {entry[2:] for entry in other}, source
            else:
                assert [entry[0] for entry in own] == [entry[0] for entry in other], source
                for a, b in zip(own, other, strict=True):
                    assert a[1:] == pytest.approx(b[1:], abs=.001), source
            frame_counts = []
            for data in (actual["bytes"], node_bytes):
                colors = []
                sizes = []
                strokes = []
                def color_op(operator, operands, *_):
                    if operator == b"rg":
                        colors.append(tuple(float(value) for value in operands))
                    if operator in (b"B", b"B*", b"S", b"s", b"b", b"b*"):
                        strokes.append(operator)
                PdfReader(io.BytesIO(data)).pages[0].extract_text(visitor_operand_before=color_op, visitor_text=lambda text, cm, tm, font, size: sizes.append(size) if text.strip() else None)
                assert (.2, .3, .4) in colors
                frame_counts.append(len(strokes))
                if mode == "inherited":
                    assert sizes == [12]
            assert frame_counts == [1, 1], source


@pytest.mark.parametrize("placed", [True, False])
def test_signature_placement_and_record_page_match_node(placed, tmp_path):
    png = (Path(__file__).resolve().parents[1] / "accounts/assets/Icon.png").read_bytes()
    record = {"statement": "The customer confirmed this document.", "signerName": "Ada Banda", "rows": [["Email", "ada@example.test"], ["Confirmed", "7 December 2026"]]}
    script = """
import {renderTextTemplate,signPdf} from './api/_lib/pdf.js';
let input='';for await(const c of process.stdin)input+=c;const {signature,record,placed}=JSON.parse(input);
const document=await renderTextTemplate({title:'Test offer',body:'The loan terms shown to the borrower.',values:{customer_name:'Ada Banda'},signature:placed});
const result=await signPdf(document.bytes,{signature:Buffer.from(signature,'base64'),record,signatureSpots:placed?document.signatureSpots:[],signedOn:'7 December 2026'});
console.log(JSON.stringify({original:Buffer.from(document.bytes).toString('base64'),data:Buffer.from(result).toString('base64'),spots:document.signatureSpots}));
"""
    payload = {"signature": base64.b64encode(png).decode(), "record": record, "placed": placed}
    # The input carries accounts/assets/Icon.png (108 KB), so the fixture keeps its digest.
    found = golden.expectations(MODULE, f"signature-placement:{placed}", payload, lambda: run_node(script, payload), drift=pdf_view, input_digest=True)
    for number, (source, _, expected) in enumerate(found):
        actual = sign_pdf(base64.b64decode(expected["original"]), signature=png, record=record, signature_spots=expected["spots"] if placed else [], signed_on="7 December 2026")
        node_bytes = base64.b64decode(expected["data"])
        (tmp_path / f"signed-node-{number}.pdf").write_bytes(node_bytes)
        (tmp_path / f"signed-django-{number}.pdf").write_bytes(actual)
        assert text_pages(actual) == text_pages(node_bytes), source
        assert len(PdfReader(io.BytesIO(actual)).pages) == (1 if placed else 2), source


def test_password_protected_pdf_is_refused_like_node():
    writer = __import__("pypdf").PdfWriter()
    writer.add_blank_page(width=595.28, height=841.89)
    writer.encrypt("test-only-password")
    output = io.BytesIO()
    writer.write(output)
    data = output.getvalue()
    script = """
import {inspectPdf} from './api/_lib/pdf.js';let input='';for await(const c of process.stdin)input+=c;
try{await inspectPdf(Buffer.from(JSON.parse(input),'base64'));console.log(JSON.stringify({ok:true}));}catch(e){console.log(JSON.stringify({error:e.message}));}
"""
    # pypdf encrypts with a fresh random file ID each run: the fixture half uses the recorded file.
    payload = base64.b64encode(data).decode()
    for source, sent, expected in golden.expectations(MODULE, "password-protected", payload, lambda: run_node(script, payload), generated=True):
        with pytest.raises(ValueError) as caught:
            inspect_pdf(base64.b64decode(sent))
        assert str(caught.value) == expected["error"], source


# The 1x1 signature the workflow parity tests sign with (parity/tests/_workflow_helpers.py:PNG).
# Its IDAT CRC is zero, its Adler-32 is wrong and its IEND chunk is cut short, yet pdf-lib
# embeds it; Pillow alone refuses it.
PARITY_SIGNATURE_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


def png_bytes(width_px, height_px, colour, scanlines, *, crc=True, adler=True, stream=None):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) if crc else 0)
    compressed = stream if stream is not None else zlib.compress(scanlines)
    if not adler:
        compressed = compressed[:-4] + b"\x00\x00\x00\x00"
    header = struct.pack(">IIBBBBB", width_px, height_px, 8, colour, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", compressed) + chunk(b"IEND", b"")


def damaged_png_samples():
    rgba_rows = b"\x00" + bytes([10, 20, 30, 255, 40, 50, 60, 128]) + b"\x02" + bytes([1, 2, 3, 4, 5, 6, 7, 8])
    rgb_row = b"\x01" + bytes([200, 100, 50, 5, 5, 5, 250, 250, 250])
    first_row_only = zlib.compressobj(9, zlib.DEFLATED, -15)
    short_stream = b"\x78\x9c" + first_row_only.compress(b"\x00" + bytes([9, 8, 7, 6])) + first_row_only.flush()
    return {
        "parity-signature": PARITY_SIGNATURE_PNG,
        "valid-icon": (Path(__file__).resolve().parents[1] / "accounts/assets/Icon.png").read_bytes(),
        "zero-crcs": png_bytes(2, 2, 6, rgba_rows, crc=False),
        "bad-adler": png_bytes(3, 1, 2, rgb_row, adler=False),
        "short-stream": png_bytes(1, 2, 6, b"", stream=short_stream),
    }


def test_damaged_png_pixels_match_pdf_lib():
    samples = damaged_png_samples()
    script = """
import {createRequire} from 'node:module';const require=createRequire(process.cwd()+'/');
const UPNG=require('@pdf-lib/upng').default;
let input='';for await(const c of process.stdin)input+=c;const samples=JSON.parse(input);const out={};
for(const [name,data] of Object.entries(samples)){const img=UPNG.decode(Buffer.from(data,'base64'));
out[name]={width:img.width,height:img.height,rgba:Buffer.from(UPNG.toRGBA8(img)[0]).toString('hex')};}
console.log(JSON.stringify(out));
"""
    payload = {name: base64.b64encode(data).decode() for name, data in samples.items()}

    def kept(entry):
        # The icon decodes to 6.4 MB of RGBA hex: the fixture keeps Node's pixels as a SHA-256.
        return {**entry, "rgba": golden.digest(entry["rgba"])} if len(entry["rgba"]) > 4096 else entry

    # The input carries accounts/assets/Icon.png (108 KB), so the fixture keeps its digest.
    found = golden.expectations(MODULE, "damaged-pngs", payload, lambda: run_node(script, payload), input_digest=True,
                                stored=lambda output: {name: kept(entry) for name, entry in output.items()})
    pixels = {}
    for name, data in samples.items():
        image = png_image(data)._image.convert("RGBA")
        pixels[name] = {"width": image.width, "height": image.height, "rgba": image.tobytes().hex()}
    for source, _, expected in found:
        assert expected["parity-signature"]["rgba"] == "00000000", source
        for name in samples:
            own = pixels[name] if isinstance(expected[name]["rgba"], str) else kept(pixels[name])
            assert own == expected[name], (source, name)


def test_unreadable_png_still_fails():
    with pytest.raises(Exception):
        png_image(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20)
    with pytest.raises(Exception):
        png_image(b"not an image at all")


@pytest.mark.parametrize("placed", [True, False])
def test_signing_with_the_parity_signature_matches_node(placed):
    record = {"statement": "The customer confirmed this document.", "signerName": "Chipo Customer", "rows": [["Confirmed", "8 December 2026"]]}
    script = """
import {renderTextTemplate,signPdf} from './api/_lib/pdf.js';
let input='';for await(const c of process.stdin)input+=c;const {signature,record,placed}=JSON.parse(input);
const document=await renderTextTemplate({title:'Test offer',body:'The loan terms shown to the borrower.',values:{customer_name:'Chipo Customer'},signature:placed});
const result=await signPdf(document.bytes,{signature:Buffer.from(signature,'base64'),record,signatureSpots:placed?document.signatureSpots:[],signedOn:'8 December 2026'});
console.log(JSON.stringify({original:Buffer.from(document.bytes).toString('base64'),data:Buffer.from(result).toString('base64'),spots:document.signatureSpots}));
"""
    payload = {"signature": base64.b64encode(PARITY_SIGNATURE_PNG).decode(), "record": record, "placed": placed}
    for source, _, expected in golden.expectations(MODULE, f"parity-signature:{placed}", payload, lambda: run_node(script, payload), drift=pdf_view):
        actual = sign_pdf(base64.b64decode(expected["original"]), signature=PARITY_SIGNATURE_PNG, record=record,
                          signature_spots=expected["spots"] if placed else [], signed_on="8 December 2026")
        node_bytes = base64.b64decode(expected["data"])
        assert text_pages(actual) == text_pages(node_bytes), source
        assert len(PdfReader(io.BytesIO(actual)).pages) == len(PdfReader(io.BytesIO(node_bytes)).pages), source
