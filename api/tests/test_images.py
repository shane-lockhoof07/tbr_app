"""Image checks before anything reaches a model."""

import io

import pytest
from PIL import Image

from app.services import images


def png(w, h, color=(200, 30, 30)):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def test_small_screenshot_passes_through_unchanged():
    data = png(700, 1500)
    out, media = images.prepare(data)
    assert out == data and media == "image/png"


def test_large_image_is_downscaled_to_jpeg():
    out, media = images.prepare(png(3000, 4000))
    assert media == "image/jpeg"
    assert max(Image.open(io.BytesIO(out)).size) == images.MAX_EDGE


@pytest.mark.parametrize("data", [b"", b"not an image at all", b"\x89PNG\r\n\x1a\n" + b"\x00" * 50])
def test_garbage_is_refused(data):
    with pytest.raises(images.BadImage):
        images.prepare(data)


def test_decompression_bomb_is_refused(monkeypatch):
    monkeypatch.setattr(images, "MAX_PIXELS", 1000)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    with pytest.raises(images.BadImage):
        images.prepare(png(200, 200))


def test_oversized_file_is_refused_before_decoding(monkeypatch):
    monkeypatch.setattr(images, "MAX_BYTES", 10)
    with pytest.raises(images.BadImage):
        images.prepare(png(10, 10))
