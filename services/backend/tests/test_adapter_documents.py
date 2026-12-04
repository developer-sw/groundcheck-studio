import io
import shutil
import sys
from pathlib import Path

import pytest
from PIL import Image

from services.backend.app.adapters import documents

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "imports" / "documents"


def sample(name, kind):
    return documents.parse((FIXTURES / name).read_bytes(), kind)


def test_native_text_table_clip_and_rotated_page(monkeypatch):
    def unexpected_ocr(*args):
        raise AssertionError("Native text pages must not be raster OCR results")

    monkeypatch.setattr(documents, "_ocr", unexpected_ocr)
    result = sample("garden-notes.pdf", "pdf")
    assert (result["unit"], result["metres_per_unit"], result["axis"]) == (
        "pt",
        None,
        "y_down",
    )
    outlines = [i for i in result["items"] if i["geometry"]]
    assert [i["attributes"]["bbox"] for i in outlines] == [
        [0, 0, 408, 300],
        [0, 0, 300, 450],
    ]
    assert outlines[1]["geometry"]["rings"][0] == [
        [0, 0],
        [300, 0],
        [300, 450],
        [0, 450],
        [0, 0],
    ]
    title = next(i for i in result["items"] if i["quote"] == "COURTYARD B")
    assert title["page"] == 2 and title["geometry"] is None
    # Independently from the generator's 90-degree content transform, crop
    # origin (20,15), 1.25 pt user unit and Helvetica glyph metrics.
    assert title["attributes"]["bbox"] == pytest.approx(
        [34.7, 50.4, 180.5, 65.2], abs=0.5
    )
    table = next(
        i for i in result["items"] if i["attributes"]["method"] == "table_candidate"
    )
    assert table["attributes"]["rows"] == [["ZONE", "TREES"], ["North", "3"]]
    assert table["attributes"]["review_required"] and table["geometry"] is None
    clipped = next(i for i in result["items"] if i["attributes"].get("clipped"))
    assert clipped["quote"] == "EDGE"
    assert clipped["attributes"]["bbox"][2] == 408
    assert any("TEXT_CLIPPED" in w for w in result["warnings"])


@pytest.mark.parametrize(
    "name,kind,size",
    [("garden-plan.png", "image", [720, 360]), ("scanned-plan.pdf", "pdf", [360, 180])],
)
@pytest.mark.skipif(
    sys.platform == "win32" and not shutil.which("tesseract"),
    reason="Use Compose's Tesseract installation for this test",
)
def test_actual_raster_ocr(name, kind, size):
    result = sample(name, kind)
    assert result["metres_per_unit"] is None
    assert result["warnings"] == []
    words = {
        i["quote"]: i for i in result["items"] if i["attributes"]["method"] == "ocr"
    }
    assert {"NORTH", "WALK"} <= words.keys()
    box = words["NORTH"]["attributes"]
    assert [box["page_width"], box["page_height"]] == size
    x0, y0, x1, y1 = box["bbox"]
    assert 0.05 < x0 / size[0] < x1 / size[0] < 0.38
    assert 0.31 < y0 / size[1] < y1 / size[1] < 0.49
    assert words["NORTH"]["geometry"] is None


@pytest.mark.parametrize(
    "data,kind,code",
    [
        ((FIXTURES / "locked-notes.pdf").read_bytes(), "pdf", "PDF_ENCRYPTED"),
        (b"%PDF-1.7\nmissing xref", "pdf", "PDF_CORRUPT"),
        (b"not an image", "image", "IMAGE_CORRUPT"),
    ],
)
def test_invalid_inputs(data, kind, code):
    with pytest.raises(ValueError, match=f"^{code}$"):
        documents.parse(data, kind)


def test_ocr_failure_and_exif_orientation(monkeypatch):
    monkeypatch.setenv("PATH", "")
    raw = Image.new("RGB", (120, 60), "white")
    exif = raw.getexif()
    exif[274] = 6
    encoded = io.BytesIO()
    raw.save(encoded, format="JPEG", exif=exif)
    result = documents.parse(encoded.getvalue(), "image")
    assert (
        result["warnings"] == ["p1: OCR_UNAVAILABLE"]
        and result["unsupported_count"] == 1
    )
    assert len(result["items"]) == 1
    assert result["items"][0]["attributes"]["bbox"] == [0, 0, 60, 120]
