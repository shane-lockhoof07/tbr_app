"""Check and shrink images before they reach a model.

Images come from an upload or from Immich, which will hand over whatever is in
the album: a 48-megapixel photo, a file that only claims to be an image, or a crafted
"decompression bomb" that is small on disk and enormous in memory. Every
image is therefore decoded once, here, with hard limits, and re-encoded at a
size vision models actually use (they downscale anything over ~1568 px on
the long side anyway, so larger uploads cost bandwidth for nothing).
"""

from __future__ import annotations

import io
import threading

import pillow_heif
from PIL import Image, ImageOps, UnidentifiedImageError

pillow_heif.register_heif_opener()  # iPhone photos

MAX_BYTES = 30 * 1024 * 1024  # refuse to even try past this
MAX_PIXELS = 50_000_000  # decompression-bomb ceiling (~7000 x 7000)
MAX_EDGE = 1568  # what vision models resize to anyway
# Pass the original through untouched when it is already small enough. As
# base64 in a JSON body it must stay under model-hub's 4 MiB request limit.
PASSTHROUGH_BYTES = 2_500_000
ORIENTATION = 0x0112  # EXIF tag
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "GIF", "HEIF", "MPO"}

Image.MAX_IMAGE_PIXELS = MAX_PIXELS


# Decoding a large photo takes a lot of memory: one at a time.
_decoding = threading.Lock()


class BadImage(ValueError):
    pass


def prepare(data: bytes, *, reencode: bool = False) -> tuple[bytes, str]:
    """Return (bytes, media type) safe to send to a model, or raise BadImage.

    Takes up to a second or more on a small computer: call it in a thread.

    `reencode` never passes the original through, so what comes back is always
    a JPEG without the photo's metadata (where it was taken, for one).
    """
    if not data:
        raise BadImage("empty file")
    if len(data) > MAX_BYTES:
        raise BadImage(f"image is {len(data) // 1_000_000} MB; the limit is {MAX_BYTES // 1_000_000} MB")
    with _decoding:
        return _prepare(data, reencode)


def _prepare(data: bytes, reencode: bool) -> tuple[bytes, str]:
    try:
        with Image.open(io.BytesIO(data)) as probe:
            fmt = probe.format
            probe.verify()  # structure check without decoding pixels
        if fmt not in ALLOWED_FORMATS:
            raise BadImage(f"unsupported image format {fmt}")
        img = Image.open(io.BytesIO(data))
        width, height = img.size
        if width * height > MAX_PIXELS:
            raise BadImage("image dimensions are too large")
        if (
            not reencode
            and fmt in {"JPEG", "PNG", "WEBP"}
            and len(data) <= PASSTHROUGH_BYTES
            and max(width, height) <= MAX_EDGE
            and img.getexif().get(ORIENTATION, 1) == 1
        ):
            return data, f"image/{fmt.lower()}"
        # Lets a JPEG decode straight to a smaller size: a fraction of the memory.
        img.draft("RGB", (MAX_EDGE, MAX_EDGE))
        img.load()
        # Phones store photos sideways and note which way is up. Re-encoding
        # drops the note, so turn the pixels.
        img = ImageOps.exif_transpose(img)
    except BadImage:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError) as exc:
        raise BadImage(f"not a readable image ({type(exc).__name__})") from exc

    img = img.convert("RGB")
    img.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=88, optimize=True)
    return out.getvalue(), "image/jpeg"
