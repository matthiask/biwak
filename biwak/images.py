"""Opening images with Pillow, their size checked before decoding: the
previews (specs/files.md), profile images (specs/people.md) and Basecamp's
profile images in the importer (specs/import-basecamp.md). A small file can
decode to a huge bitmap (a "decompression bomb")."""

import io

from PIL import Image


# Images with more pixels (after a JPEG's smaller scale) aren't decoded:
# about 200 MB in memory (chosen 2026-11-29, verification round 6)
MAX_PIXELS = 50_000_000


class TooLarge(ValueError):
    """An image with more than ``MAX_PIXELS``"""

    def __init__(self, size=None):
        self.size = size
        limit = f"more than {MAX_PIXELS // 1_000_000} megapixels"
        super().__init__(f"{size[0]} x {size[1]} pixels, {limit}" if size else limit)


def open_image(data, *, draft=None):
    """The image in ``data`` (bytes), opened but not decoded yet, its size
    checked; with ``draft`` (width, height) JPEGs are decoded at the
    smallest scale still at least that large (``Image.draft()``). Raises
    ``TooLarge``, and Pillow's errors for what isn't an image."""
    try:
        image = Image.open(io.BytesIO(data))
    except Image.DecompressionBombError as exc:
        # Pillow's own, higher limit, checked on opening (without the size)
        raise TooLarge from exc
    if draft is not None:
        image.draft("RGB", draft)
    if image.width * image.height > MAX_PIXELS:
        raise TooLarge(image.size)
    return image
