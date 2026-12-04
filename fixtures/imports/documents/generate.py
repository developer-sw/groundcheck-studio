"""Rebuild synthetic import samples. Uses ReportLab, Pillow and pypdf, no external drawings."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter
from pypdf.generic import FloatObject, NameObject
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

DEST = Path(__file__).resolve().parent


def main():
    # All positions, labels and dimensions below are invented for import testing.
    native = BytesIO()
    c = Canvas(native, pagesize=(420, 300), invariant=True)
    c.setTitle("Synthetic garden notes")
    c.setFont("Helvetica-Bold", 18)
    c.drawString(42, 239, "SYNTHETIC GARDEN")
    c.setFont("Helvetica", 12)
    c.drawString(42, 195, "NORTH WALK 12 m")
    c.drawString(42, 164, "Tree beds require review.")
    for x in (42, 165, 238):
        c.line(x, 54, x, 114)
    for y in (54, 84, 114):
        c.line(42, y, 238, y)
    for x, y, word in [
        (50, 96, "ZONE"),
        (173, 96, "TREES"),
        (50, 66, "North"),
        (173, 66, "3"),
    ]:
        c.drawString(x, y, word)
    c.drawString(376, 155, "EDGE NOTE CROPPED")
    c.showPage()
    # The clip origin is offset and the intrinsic rotation is applied by PDF
    # viewers. Draw the second sheet in its final reading orientation.
    c.translate(72, 42)
    c.rotate(90)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(0, 0, "COURTYARD B")
    c.setFont("Helvetica", 12)
    c.drawString(0, -42, "REVIEW DRAINAGE")
    c.showPage()
    c.save()
    parsed = PdfReader(native)
    out = PdfWriter()
    for page in parsed.pages:
        out.add_page(page)
    out.pages[0].cropbox.upper_right = (408, 300)
    rotated = out.pages[1]
    rotated.cropbox.lower_left = (20, 15)
    rotated.cropbox.upper_right = (380, 255)
    rotated.rotate(90)
    rotated[NameObject("/UserUnit")] = FloatObject(1.25)
    out.write(DEST / "garden-notes.pdf")
    locked = PdfWriter()
    locked.add_page(out.pages[0])
    locked.encrypt("synthetic-test", algorithm="RC4-40")
    locked.write(DEST / "locked-notes.pdf")
    image = Image.new("RGB", (720, 360), "white")
    draw = ImageDraw.Draw(image)
    for y, line in [(40, "SYNTHETIC GARDEN"), (120, "NORTH WALK"), (210, "GATE 12 M")]:
        draw.text((52, y), line, fill="#121c14", font=ImageFont.load_default(size=42))
    draw.line((510, 85, 650, 85, 650, 265, 510, 265, 510, 85), fill="#435748", width=4)
    image.save(DEST / "garden-plan.png")
    scan = Canvas(str(DEST / "scanned-plan.pdf"), pagesize=(360, 180), invariant=True)
    scan.setTitle("Synthetic scanned garden plan")
    scan.drawImage(ImageReader(image), 0, 0, width=360, height=180)
    scan.showPage()
    scan.save()


if __name__ == "__main__":
    main()
