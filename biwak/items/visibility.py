"""The stored effective visibility (specs/access.md)

An item is visible to clients when the switch of its top-level ancestor
(or its own, at the top level) is on. Stored on every item so that
``Item.objects.visible_to()`` is a plain filter; recomputed here for whole
subtrees whenever a switch changes, an item moves or is created, in the
same transaction. ``check()`` compares the stored values with the tree,
``check_projects()`` the items' projects with their parents'.
"""

from django.db.models import F

from biwak.items.models import Comment, Item, Status
from biwak.projects.locks import lock_projects_of


def expected(item):
    """The effective visibility computed from the tree"""
    if item.parent_id is None:
        return item.visible_to_clients and item.has_switch
    root = locked_root(item)
    return root.visible_to_clients and root.has_switch


def locked_root(item):
    """The item's top-level ancestor (or the item at the top level) read
    again, its row locked until the end of the transaction: a create or
    move racing a switch reads the switch's result, or the switch waits for
    it and recomputes what it added (found 2026-11-28, verification). The
    root before what's in it, as a switch locks them; its project's lock
    first (``lock_projects_of()``, held already by the operation)."""
    lock_projects_of(item)
    pk = item.pk
    if item.parent_id is not None:
        pk = root_pk(item)
    return Item.objects.select_for_update().get(pk=pk)


def root_pk(item):
    """The pk of the item's top-level ancestor (or its own) in the tree as
    stored"""
    root = Item.objects.ancestors(item, include_self=True).filter(parent=None)
    return root.values_list("pk", flat=True).get()


def lock_roots(*items):
    """Locks the roots of the items (None: the top level, nothing), for a
    move: the root it leaves and the one it goes into, so a switch of
    either waits for it or is seen (found 2026-11-29, verification: a
    switch of the folder a doc just left stored it visible). Their
    projects' locks first (``lock_projects_of()``): every move holds them,
    so the roots read under them stay theirs (verification round 9 read
    them again in a loop, before the project lock: a folder moved into
    another one while a file moved out of it)."""
    items = [item for item in items if item is not None]
    lock_projects_of(*items)
    pks = sorted({root_pk(item) for item in items})
    list(Item.objects.select_for_update().filter(pk__in=pks).order_by("pk"))


def recompute(item):
    """Stores the effective visibility of the item and its descendants"""
    from biwak.live import announce

    value = expected(item)
    pks = Item.objects.descendants(item, include_self=True).values_list("pk", flat=True)
    changing = list(
        Item.objects
        .filter(pk__in=list(pks))
        .exclude(is_client_visible=value)
        .values_list("pk", flat=True)
    )
    if changing:
        # Hidden from clients: their lantern loses it; shown again: it
        # comes back; pinged
        if value:
            announce.lantern_found(changing)
        else:
            announce.lantern_lost(changing)
        Item.objects.filter(pk__in=changing).update(is_client_visible=value)
    item.is_client_visible = value


def set_switch(item, *, visible):
    """Turns the switch of a top-level item on or off"""
    if not item.has_switch:
        raise ValueError(f"{item!r} has no visibility switch")
    item.visible_to_clients = visible
    item.save(update_fields=["visible_to_clients"])
    recompute(item)


def clients_of(project):
    """How many clients the "visible to N clients" of the questions counts:
    those who haven't left (``Project.client_members()``)"""
    return project.client_members().count()


def affected(item):
    """What turning the switch on would show, for the switch's question:
    the item's descendants, their comments and its own, and the clients
    among the project's members who would see them (``clients_of()``).
    Not drafts (only their creators see them) and not what's in the
    trash."""

    pks = list(
        Item.objects
        .descendants(item)
        .filter(is_draft=False)
        .exclude(status=Status.TRASHED)
        .values_list("pk", flat=True)
    )
    return {
        "items": len(pks),
        "comments": Comment.objects.filter(
            item__in=[item.pk, *pks], deleted_at=None
        ).count(),
        "clients": clients_of(item.project),
    }


def shown_by_moving_into(todos, project, *, visible):
    """What moving the to-dos into a list of ``project`` (``visible`` to
    clients or not; a new one too) shows clients,
    for asking first like the switch (decided 2026-11-28): the internal
    ones going into a list clients see, shown to the clients of the
    list's project (``clients_of()``), and visible ones from other
    projects whose clients there didn't see them (as
    ``operations.new_clients()``); their comments, and how many clients
    see something new. None if it shows nothing."""
    if not visible:
        return None
    # Those waiting to be activated count, as in clients_of() (found
    # 2026-11-28, verification round 2: only active ones did, so imported
    # projects asked about "0 clients" or didn't ask)
    clients = project.client_members()
    shown = [todo.pk for todo in todos if not todo.is_client_visible]
    new = set(clients.values_list("pk", flat=True)) if shown else set()
    sources = {
        todo.project_id
        for todo in todos
        if todo.is_client_visible and todo.project_id != project.pk
    }
    for source in sources:
        if newly := set(
            clients.exclude(memberships__project=source).values_list("pk", flat=True)
        ):
            new |= newly
            shown += [
                todo.pk
                for todo in todos
                if todo.is_client_visible and todo.project_id == source
            ]
    if not shown:
        return None
    return {
        "items": len(shown),
        "comments": Comment.objects.filter(item__in=shown, deleted_at=None).count(),
        "clients": len(new),
    }


def shown_by_moving_items(items, folder):
    """What moving folders, docs and files into ``folder`` (None: the top
    level) shows clients, asking like the switch (decided 2026-11-28):
    the internal ones going into a folder clients see and what's in them
    (``affected()``: not drafts, not the trash), their comments, and the
    clients of the project (``clients_of()``); None if it shows nothing"""
    if folder is None or not folder.is_client_visible:
        return None
    shown = [item for item in items if not item.is_client_visible and not item.is_draft]
    if not shown:
        return None
    pks = {item.pk for item in shown}
    for item in shown:
        pks.update(
            Item.objects
            .descendants(item)
            .filter(is_draft=False)
            .exclude(status=Status.TRASHED)
            .values_list("pk", flat=True)
        )
    return {
        "items": len(pks),
        "comments": Comment.objects.filter(item__in=pks, deleted_at=None).count(),
        "clients": clients_of(folder.project),
    }


def shown_by_restoring(item):
    """What restoring the trashed item shows clients, asking like moving
    (decided 2026-11-28 by the user, verification rounds 2 and 3): when it
    comes back visible to clients who didn't see it when it was trashed
    (``clients_then()``), the item and what comes back with it (not
    drafts), their comments, and how many clients see something new;
    None if it shows nothing new"""
    if item.status != Status.TRASHED or not item.is_client_visible:
        return None
    clients = item.project.client_members()
    if then := clients_then(item):
        clients = clients.exclude(pk__in=then)
    count = clients.count()
    if not count:
        return None
    pks = {item.pk} if not item.is_draft else set()
    pks.update(
        Item.objects
        .descendants(item)
        .filter(is_draft=False, trashed_at=item.trashed_at)
        .values_list("pk", flat=True)
    )
    return {
        "items": len(pks),
        "comments": Comment.objects.filter(item__in=pks, deleted_at=None).count(),
        "clients": count,
    }


def clients_then(item):
    """The pks of the clients who saw the trashed item when it was trashed:
    none when its ``trashed`` event was internal (none counts as
    internal), else the clients of the project it was in then (the first
    ``moved`` event of it or what it's in after trashing names it; the
    members it has now, as ``operations.new_clients()``)"""
    from biwak.activity.models import Action, Event
    from biwak.projects.models import Project

    trashed = (
        Event.objects.filter(item=item, action=Action.TRASHED).order_by("-pk").first()
    )
    if trashed is None or not trashed.is_client_visible:
        return set()
    moved = (
        Event.objects
        .filter(
            item__in=Item.objects.ancestors(item, include_self=True),
            action=Action.MOVED,
            pk__gt=trashed.pk,
            data__has_key="from_project_id",
        )
        .order_by("pk")
        .first()
    )
    project = (
        Project.objects.filter(pk=moved.data["from_project_id"]).first()
        if moved
        else item.project
    )
    if project is None:
        return set()
    return set(project.client_members().values_list("pk", flat=True))


def check():
    """Items whose stored visibility differs from the tree's, as a list of
    (item, stored, expected)"""
    roots = {
        root.pk: root.visible_to_clients and root.has_switch
        for root in Item.objects.filter(parent=None)
    }
    differences = []
    for item in Item.objects.with_tree_fields().select_related(None):
        value = roots[item.tree_path[0]]
        if item.is_client_visible != value:
            differences.append((item, item.is_client_visible, value))
    return differences


def check_projects():
    """Items in another project than their parent, as a list of (item,
    the parent's project ID): what a move to another project racing a
    create left behind (found 2026-11-29, verification round 6), shown
    to the clients of the old project"""
    wrong = (
        Item.objects
        .filter(parent__isnull=False)
        .exclude(project_id=F("parent__project_id"))
        .select_related(None)
        .annotate(parent_project_id=F("parent__project_id"))
        .order_by("pk")
    )
    return [(item, item.parent_project_id) for item in wrong]
