"""Previews of images and PDFs (specs/files.md, stage 2)

A WebP thumbnail 400 pixels wide, at most 4000 high (images smaller than
that keep their size), made on the first request and stored next to the file
(``files/<project>/<key>/preview/preview.webp``). PDFs show their first page
(pypdfium2, no system packages), rendered in a child process with a time
limit (``biwak.files.pdf_page``). Like downloads, previews are only served
after the visibility check.
"""

import io
import logging
import subprocess
import sys
import threading
import weakref

from django.conf import settings
from django.core.files.base import ContentFile
from PIL import Image, ImageOps

from biwak.files import attachments
from biwak.files.models import FileVersion, failed_preview_name, preview_name
from biwak.files.pdf_page import HEIGHT, REFUSED, WIDTH, scale as _scale
from biwak.images import open_image


__all__ = ["HEIGHT", "WIDTH"]

logger = logging.getLogger(__name__)

# A PDF's first page on a request, in seconds; at night, the tries left
# (``retry()``, in ``fairy_tasks``) and their limit (decided 2026-11-29 by
# the user, after verification round 6)
PDF_TIMEOUT = 10
NIGHT_TIMEOUT = 60
NIGHT_TRIES = 3
# The child rendering a PDF's first page: its own pdfium (one per process,
# not thread safe), killed after the limit. Started with ``exec``, not a
# fork of the server's threads.
PDF_RENDERER = [sys.executable, "-m", "biwak.files.pdf_page"]
# One request of the process makes a preview, the others for the same file
# wait for it (``_making()``)
_previews = weakref.WeakValueDictionary()
_previews_lock = threading.Lock()


def _making(name):
    """The process's lock for making the preview ``name``, gone with its
    last user"""
    with _previews_lock:
        if (lock := _previews.get(name)) is None:
            lock = _previews[name] = threading.Lock()
        return lock


class TimedOut(Exception):
    """Rendering took longer than its limit"""


class ChildFailed(TimedOut):
    """The child failed without pdfium refusing the file (killed for
    memory, crashing, not starting): tried again at night like a timeout
    (found 2026-11-29, verification round 7: counted as broken)"""


def _image(data):
    """The image, its size checked before decoding it (``TooLarge``: no
    preview, ``biwak.images.MAX_PIXELS``); JPEGs decoded at the
    smallest scale still at least ``WIDTH`` wide (``draft()``; both sides,
    the orientation may turn it)"""
    image = open_image(data, draft=(WIDTH, WIDTH))
    image.load()
    return ImageOps.exif_transpose(image)


def _pdf_page(data, *, timeout=None):
    """The first page, rendered by ``PDF_RENDERER`` within ``timeout``
    seconds (``PDF_TIMEOUT``), ``TimedOut`` otherwise; an error when
    pdfium refuses the file (``pdf_page.REFUSED``), ``ChildFailed`` when
    the child fails otherwise"""
    try:
        done = subprocess.run(
            PDF_RENDERER,
            input=data,
            capture_output=True,
            timeout=PDF_TIMEOUT if timeout is None else timeout,
            cwd=settings.BASE_DIR,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise TimedOut from None
    except OSError as exc:
        raise ChildFailed(str(exc)) from exc
    stderr = done.stderr.decode(errors="replace")[-1000:]
    if done.returncode == REFUSED:
        raise ValueError(stderr)
    if done.returncode:
        raise ChildFailed(f"Exit code {done.returncode}: {stderr}")
    image = Image.open(io.BytesIO(done.stdout))
    image.load()
    return image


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


def render(version, *, timeout=None):
    """The preview's WebP bytes, or None if the file can't be shown (pdfium
    or Pillow refuse it). Reading the file isn't in the ``try``: a storage
    error is an error (a 500), not a file without a preview, remembered for
    good (found 2026-11-28, verification of the risks); a PDF taking longer
    than ``timeout`` seconds neither (``TimedOut``, ``_make()``)."""
    with version.file.storage.open(version.file.name, "rb") as file:
        data = file.read()
    try:
        if version.content_type == "application/pdf":
            return _webp(_pdf_page(data, timeout=timeout))
        return _webp(_image(data))
    except TimedOut:
        raise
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
    with _making(name):
        return _make(version, storage, name)


def _make(version, storage, name):
    """``preview_for()`` under the lock for ``name``: checked again, a
    request before this one may have made it meanwhile (a slow PDF's
    requests rendered it again one after the other; found 2026-11-29 after
    verification round 6). A PDF taking too long has none, remembered, and
    is tried again at night (``retry()``)."""
    if storage.exists(name):
        return name
    failed = failed_preview_name(version.file.name)
    if storage.exists(failed):
        return None
    try:
        data = render(version)
    except TimedOut as exc:
        if isinstance(exc, ChildFailed):
            logger.warning("The preview of file version %s failed: %s", version.pk, exc)
        else:
            logger.warning("The preview of file version %s took too long", version.pk)
        storage.save(failed, ContentFile(b""))
        FileVersion.objects.filter(pk=version.pk).update(preview_tries=NIGHT_TRIES)
        return None
    if data is None:
        # Remember it: rendering reads and parses the whole file
        storage.save(failed, ContentFile(b""))
        return None
    _store(storage, name, data)
    return name


def _store(storage, name, data):
    saved = storage.save(name, ContentFile(data))
    if saved != name:
        # A request at the same time was faster: keep its preview only
        storage.delete(saved)


def retry():
    """The previews which took too long on a request, tried again, one try
    a night (``fairy_tasks``) within ``NIGHT_TIMEOUT``, up to
    ``NIGHT_TRIES`` times; also reading the file failing (the storage, the
    network) uses up a try. A file pdfium refuses has none for good at
    once, as on a request (decided 2026-11-29 by the user, after
    verification round 6). Only current versions: an older one's preview
    isn't shown."""
    for version in FileVersion.objects.filter(preview_tries__gt=0).order_by("pk"):
        tries = version.preview_tries - 1
        if version.upload.versions.values_list("pk", flat=True)[0] != version.pk:
            tries = 0
        else:
            storage = version.file.storage
            try:
                data = render(version, timeout=NIGHT_TIMEOUT)
            except Exception:
                logger.warning(
                    "The preview of file version %s failed again",
                    version.pk,
                    exc_info=True,
                )
            else:
                tries = 0
                if data is not None:
                    _store(storage, preview_name(version.file.name), data)
                    storage.delete(failed_preview_name(version.file.name))
        FileVersion.objects.filter(pk=version.pk).update(preview_tries=tries)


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
