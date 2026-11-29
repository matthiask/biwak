from django import forms
from django.contrib.auth.decorators import login_not_required
from django.core.files.storage import default_storage
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.http import content_disposition_header
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST
from django.views.static import serve as static_serve

from biwak.files import attachments
from biwak.files.models import INLINE_TYPES, Attachment, content_type_for
from biwak.items.models import Item
from biwak.projects.views import project_for


def attachment_json(attachment):
    return {
        "key": attachment.key,
        "name": attachment.name,
        "size": attachment.size,
        "content_type": attachment.content_type,
        "url": attachment.get_absolute_url(),
        "markdown": attachment.markdown,
    }


def _live_doc(request):
    """``?item=``: the doc of the live editor the file is attached in,
    which the person may write in (404 else), linked at once so the other
    open editors load it before the save links it (decided 2026-11-29 by
    the user, verification round 5). Whatever project it's in now: an
    editor left open across a move keeps uploading (found 2026-11-29,
    verification round 6: a 404)."""
    from biwak.collab import live

    if not (pk := request.GET.get("item")):
        return None
    try:
        pk = int(pk)
    except ValueError as error:
        raise Http404("Bad item") from error
    if live.access(request.user, pk) != live.WRITE:
        raise Http404("No doc to write in")
    return get_object_or_404(Item.objects.select_related("project"), pk=pk)


@require_POST
def attachment_upload(request, pk):
    """Dropping, pasting or attaching a file in a text field
    (frontend/attachments.js): the attachment and the Markdown to insert"""
    # A doc's attachments are in its project (``link()`` moves them along)
    item = _live_doc(request)
    project = item.project if item else project_for(request, pk)
    if not (file := request.FILES.get("file")):
        return JsonResponse({"detail": _("No file.")}, status=400)
    if not file.size:
        # As the forms and the API refuse them (specs/files.md, "API and
        # CLI"; found 2026-11-28, verification round 3: they were stored)
        return JsonResponse(
            {"detail": str(forms.FileField.default_error_messages["empty"])},
            status=400,
        )
    try:
        attachment = attachments.upload(
            project=project, file=file, uploaded_by=request.user, item=item
        )
    except attachments.UploadError as exc:
        return JsonResponse({"detail": str(exc)}, status=413)
    return JsonResponse(attachment_json(attachment), status=201)


@require_GET
def attachment(request, key, name):
    """The download, if the person sees the attachment's item (or uploaded
    it and it has none yet), else 404; the name is only for people"""
    return attachments.serve(
        get_object_or_404(Attachment.objects.visible_to(request.user), key=key)
    )


@login_not_required
@require_GET
def media(request, path):
    """Files on disk at ``MEDIA_URL`` (development, ``DEBUG`` only,
    ``biwak/urls.py``): what a bucket's presigned URL is when deployed
    (``file_urls``), so unguessable but not checked; with the headers the
    presigned URLs ask for: images and PDFs inline, everything else (SVG
    and HTML above all) a download, never sniffed"""
    response = static_serve(request, path, document_root=default_storage.location)
    name = path.rsplit("/", 1)[-1]
    content_type = content_type_for(name)
    response["Content-Type"] = content_type
    response["Content-Disposition"] = content_disposition_header(
        content_type not in INLINE_TYPES, name
    )
    response["X-Content-Type-Options"] = "nosniff"
    return response
