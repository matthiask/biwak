"""Previews of images and PDFs (specs/files.md, stage 2)

A WebP thumbnail 400 pixels wide, at most 4000 high (images smaller than
that keep their size), made on the first request and stored next to the file
(``files/<project>/<key>/preview/preview.webp``). PDFs show their first page
(pypdfium2, no system packages). Like downloads, previews are only served
after the visibility check.
"""

import io
import logging
import threading

from django.core.files.base import ContentFile
from PIL import Image, ImageOps

from biwak.files import attachments
from biwak.files.models import failed_preview_name, preview_name


logger = logging.getLogger(__name__)

WIDTH = 400
# At most ten times as high as wide: a tall, thin PDF page at 400 pixels
# wide was a bitmap of gigabytes (found 2026-11-29, verification round 6)
HEIGHT = 4000
# Images with more pixels (after a JPEG's smaller scale) aren't decoded:
# about 200 MB in memory (chosen 2026-11-29, verification round 6)
MAX_PIXELS = 50_000_000

# pdfium isn't thread safe
_pdfium = threading.Lock()


class TooLarge(Exception):
    """An image with more than ``MAX_PIXELS``: no preview"""


def _scale(width, height):
    """The factor fitting ``width`` x ``height`` into ``WIDTH`` x ``HEIGHT``"""
    return min(WIDTH / max(width, 1), HEIGHT / max(height, 1))


def _image(data):
    """The image, its size checked before decoding it; JPEGs decoded at the
    smallest scale still at least ``WIDTH`` wide (``draft()``; both sides,
    the orientation may turn it)"""
    image = Image.open(io.BytesIO(data))
    image.draft("RGB", (WIDTH, WIDTH))
    if image.width * image.height > MAX_PIXELS:
        raise TooLarge(image.size)
    image.load()
    return ImageOps.exif_transpose(image)


def _pdf_page(data):
    import pypdfium2

    with _pdfium:
        pdf = pypdfium2.PdfDocument(data)
        try:
            page = pdf[0]
            scale = _scale(page.get_width(), page.get_height())
            return page.render(scale=scale).to_pil()
        finally:
            pdf.close()


def _webp(image):
    if (scale := _scale(image.width, image.height)) < 1:
        image = image.resize((
            max(1, round(image.width * scale)),
            max(1, round(image.height * scale)),
        ))
    if image.mode not in {"RGB", "RGBA"}:
        image = image.convert("RGBA" if "transparency" in image.info else "RGB")
    out = io.BytesIO()
    image.save(out, "WEBP", quality=80)
    return out.getvalue()


def render(version):
    """The preview's WebP bytes, or None if the file can't be shown. Reading
    the file isn't in the ``try``: a storage error is an error (a 500), not
    a file without a preview, remembered for good (found 2026-11-28,
    verification of the risks)"""
    load = _pdf_page if version.content_type == "application/pdf" else _image
    with version.file.storage.open(version.file.name, "rb") as file:
        data = file.read()
    try:
        return _webp(load(data))
    except Exception:  # broken or exotic files: no preview, not an error
        logger.warning("No preview for file version %s", version.pk, exc_info=True)
        return None


def preview_for(version):
    """The storage name of the version's preview, made if it doesn't exist
    yet; None for files without one, or when making it failed once"""
    if not version.has_preview:
        return None
    storage = version.file.storage
    name = preview_name(version.file.name)
    if storage.exists(name):
        return name
    failed = failed_preview_name(version.file.name)
    if storage.exists(failed):
        return None
    data = render(version)
    if data is None:
        # Remember it: rendering reads and parses the whole file
        storage.save(failed, ContentFile(b""))
        return None
    saved = storage.save(name, ContentFile(data))
    if saved != name:
        # A request at the same time was faster: keep its preview only
        storage.delete(saved)
    return name


def serve(version):
    """The preview as a response (a redirect with a bucket), or None"""
    if (name := preview_for(version)) is None:
        return None
    return attachments.respond(
        version.file.storage,
        name,
        content_type="image/webp",
        filename="preview.webp",
        as_attachment=False,
    )
