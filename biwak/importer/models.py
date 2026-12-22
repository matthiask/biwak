from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.db.models import Q
from django.utils import timezone


class ImportedObject(models.Model):
    """What Basecamp's recording (or person, project, attachment) became in
    Biwak: the mapping which makes a second run update instead of
    duplicating (specs/import-basecamp.md). ``basecamp_type`` is
    Basecamp's ``type`` ("Todo", "Message", ...) or one of our own labels
    for what has none ("Project", "Person", "Attachment",
    "Todolist::Group")."""

    basecamp_id = models.BigIntegerField()
    basecamp_type = models.CharField(max_length=50)
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveBigIntegerField()
    imported_at = models.DateTimeField(default=timezone.now)
    # The recording's state when it was last read completely: a later run
    # skips it when both are the same (its comments and subscribers aren't
    # fetched again). Empty for what was imported before they were stored,
    # and for what has no ``updated_at``.
    basecamp_updated_at = models.DateTimeField(null=True, blank=True)
    basecamp_comments_count = models.PositiveIntegerField(null=True, blank=True)
    # A recording's object deleted in Biwak: never imported again (decided
    # 2026-11-28, specs/import-basecamp.md); when the import noticed
    deleted_at = models.DateTimeField(null=True, blank=True)
    # Trashed in Basecamp and so trashed in Biwak, once: restoring it in
    # Biwak sticks
    trashed_at = models.DateTimeField(null=True, blank=True)
    # The Basecamp project (bucket) the recording came from: only its
    # listings decide whether it is missing there (decided 2026-11-29 by
    # the user, verification round 4: an item moved in Biwak into another
    # imported project was trashed by that one's runs). Empty for people,
    # companies, files in texts, and rows from before it was stored which
    # couldn't be told (migration 0006).
    basecamp_bucket = models.BigIntegerField(null=True, blank=True)
    # A project's: what was done once and isn't done again, so that what
    # was undone in Biwak stays undone and a run stopped in between goes
    # on: ``members`` (Basecamp's people made members, ``members_complete``
    # once all of the first import were) and ``bookmarks``
    # ("PERSON:RECORDING" of the importing person's). A to-do's, card's,
    # doc's, file's or folder's: where Basecamp had it at the last run,
    # ``place`` (the ID of its list, group, column or folder, 0 for the top
    # level of Docs & Files) and ``visible`` (``Importer._follows_place()``)
    done = models.JSONField(default=dict, blank=True)

    target = GenericForeignKey("content_type", "object_id")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["basecamp_id", "basecamp_type"],
                name="unique_imported_basecamp_object",
            )
        ]
        indexes = [models.Index(fields=["content_type", "object_id"])]

    def __str__(self):
        return f"{self.basecamp_type} {self.basecamp_id}"


# The "(internal)" twins of visible lists, card tables and folders
# (specs/import-basecamp.md): mapped as "<type>::Internal" with their
# original's Basecamp ID, "<type>::Internal::<project pk>" for one made in
# another project than the original's (``Importer._twin()``)
ORIGINALS = ("Todolist", "Kanban::Board", "Vault")
TWINS = ("Todolist::Internal", "Vault::Internal")
# Noted on the mappings of a list merged into another one in Biwak, which
# point at that one now (``list_merged()``): the list it was on first
MERGED_FROM = "merged_from"


def list_merged(source, target):
    """A list merged into another one in Biwak (``items.operations
    .LISTS_MERGED``): the mappings of the source (a list, card table or
    "(internal)" twin imported from Basecamp) go to the target, so later
    runs put what Basecamp has in the source there, as they follow a merged
    project; the source in the trash or deleted for good doesn't matter.
    Noted (``MERGED_FROM``): Basecamp's changes of the list itself don't
    change the target (``Importer._merged_list()``), nor does the target
    follow the source's original into the trash (``twins()``). Decided
    2026-12-02 by the user, verification round 12. ``MERGED_FROM`` keeps
    the list the mapping was on before its first merge: merged back there
    (restored from the trash), the mapping is that list's own again and
    forgets it, so Basecamp's renames are followed again (decided
    2026-12-02 by the user, verification round 13)."""
    from biwak.items.models import Item

    for mapped in ImportedObject.objects.filter(
        content_type=ContentType.objects.get_for_model(Item), object_id=source.pk
    ).select_for_update():
        mapped.object_id = target.pk
        own = mapped.done.get(MERGED_FROM, source.pk)
        mapped.done = {
            name: value for name, value in mapped.done.items() if name != MERGED_FROM
        }
        if own != target.pk:
            mapped.done[MERGED_FROM] = own
        mapped.save(update_fields=["object_id", "done"])


def twins(item):
    """The twins in the item's project of a list or folder imported from
    Basecamp: they follow it into the trash and back
    (``items.operations.FOLLOWERS``, decided 2026-11-28)"""
    from biwak.items.models import Item, Kind

    if item.kind not in {Kind.LIST, Kind.FOLDER} or item.parent_id is not None:
        return []
    originals = (
        ImportedObject.objects
        .filter(
            content_type=ContentType.objects.get_for_model(Item),
            object_id=item.pk,
            basecamp_type__in=ORIGINALS,
        )
        .exclude(done__has_key=MERGED_FROM)
        .values("basecamp_id")
    )
    kinds = Q()
    for twin in TWINS:
        kinds |= Q(basecamp_type=twin) | Q(basecamp_type__startswith=f"{twin}::")
    found = (
        ImportedObject.objects
        .filter(kinds, basecamp_id__in=originals, deleted_at=None)
        .exclude(done__has_key=MERGED_FROM)
        .values("object_id")
    )
    return list(
        Item.objects.filter(pk__in=found, project_id=item.project_id).exclude(
            pk=item.pk
        )
    )
