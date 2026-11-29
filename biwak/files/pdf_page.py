"""Renders a PDF's first page for its preview (``biwak.files.previews``), in
a child process of its own: ``python -m biwak.files.pdf_page`` reads the PDF
on stdin and writes the page as a PNG on stdout, exits with ``REFUSED`` for
a file pdfium refuses. Killed when it takes too long (decided 2026-11-29 by
the user, after verification round 6: one slow first page held up every
other PDF preview of the process, pdfium being one per process and not
thread safe). Only pypdfium2 and Pillow, no Django: the child starts fast.
"""

import io
import sys


WIDTH = 400
# At most ten times as high as wide: a tall, thin PDF page at 400 pixels
# wide was a bitmap of gigabytes (found 2026-11-29, verification round 6)
HEIGHT = 4000
# The exit code for a file pdfium refuses: no preview for good. Anything
# else failing (killed for memory, crashing) is tried again at night like
# a timeout (found 2026-11-29, verification round 7)
REFUSED = 3


def scale(width, height):
    """The factor fitting ``width`` x ``height`` into ``WIDTH`` x ``HEIGHT``"""
    return min(WIDTH / max(width, 1), HEIGHT / max(height, 1))


def render(data):
    """The first page as a PNG"""
    import pypdfium2

    pdf = pypdfium2.PdfDocument(data)
    try:
        page = pdf[0]
        image = page.render(scale=scale(page.get_width(), page.get_height())).to_pil()
    finally:
        pdf.close()
    out = io.BytesIO()
    image.save(out, "PNG", compress_level=1)
    return out.getvalue()


if __name__ == "__main__":
    import pypdfium2

    try:
        page = render(sys.stdin.buffer.read())
    except (pypdfium2.PdfiumError, IndexError) as exc:
        # Refused, or no first page
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(REFUSED)
    sys.stdout.buffer.write(page)
