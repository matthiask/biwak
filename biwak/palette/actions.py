"""The actions of the command palette and the shortcuts of a page
(specs/keyboard.md).

The server decides what a person may do and renders the actions of every
page as JSON (``{% palette %}`` in ``base.html``); ``frontend/palette.js``
and ``frontend/shortcuts.js`` only run them, they never decide permissions.
The same rules as the buttons of the pages: ``ops.can_create()``,
``ops.can_change()``, staff only where the views are.

An action is a dict with ``label``, ``type`` and what the type needs, and
optionally a ``shortcut`` ("e", "Shift+x", or "g p" for two keys):

- ``link``: go to ``url``;
- ``modal``: open the form at ``url`` in a modal (``frontend/modal.js``);
  the form's own page where JavaScript isn't there to run it;
- ``post``: POST ``data`` to ``url``, then follow the answer;
- ``focus``: focus the first element matching ``selector`` (opening the
  ``<details>`` around it); on another page ``url`` has the page of the
  element, which gets focused when it loads (``#id`` of a field);
- ``copy``: copy ``text`` to the clipboard;
- ``theme``: cycle the theme.
"""

from django.urls import reverse
from django.utils.translation import gettext as _

from biwak.activity.operations import is_assigned, is_subscribed
from biwak.bookmarks.operations import can_manage_links, is_bookmarked
from biwak.forwarding import operations as forwarding
from biwak.integrations import operations as integration_ops
from biwak.items import operations as ops, stale
from biwak.items.models import Item, Kind, Status
from biwak.organizations import operations as org_ops
from biwak.organizations.models import Organization
from biwak.projects import operations as project_ops
from biwak.projects.models import MessagesOrder, Project
from biwak.projects.template_views import offers_template_lists


# Pages of a project, which show its actions
PROJECT_PAGES = {
    "project",
    "project_messages",
    "project_files",
    "project_checkins",
    "project_feed",
    "project_people",
    "project_todos",
    "folder",
}
# Pages of an item, with the kind they show
ITEM_PAGES = {
    "todo": Kind.TODO,
    "list": Kind.LIST,
    "message": Kind.MESSAGE,
    "doc": Kind.DOC,
    "file": Kind.FILE,
    "question": Kind.QUESTION,
    "folder": Kind.FOLDER,
}

COMMENT_FORM = 'form:has(> input[name="form"][value="comment"]) textarea'
EDIT_OPEN = "[data-edit-open]"
ADD_TODO = ".wb-add-todo-form [name=title]"

# Kinds with an edit page (to-dos, messages and files edit on their page)
EDIT_URLS = {
    Kind.LIST: "list_edit",
    Kind.MESSAGE: "message_edit",
    Kind.DOC: "doc_edit",
    Kind.FILE: "file_edit",
}


def link(label, url, shortcut="", *, exact=False):
    """``exact``: the URL's own query, not the one remembered for the page
    (frontend/filters.js)"""
    action = {"label": label, "type": "link", "url": url, "shortcut": shortcut}
    if exact:
        action["exact"] = True
    return action


def modal(label, url, shortcut=""):
    return {"label": label, "type": "modal", "url": url, "shortcut": shortcut}


def post(label, url, data=None, shortcut=""):
    return {
        "label": label,
        "type": "post",
        "url": url,
        "data": data or {},
        "shortcut": shortcut,
    }


def focus(label, selector, url="", shortcut=""):
    return {
        "label": label,
        "type": "focus",
        "selector": selector,
        "url": url,
        "shortcut": shortcut,
    }


def click(label, selector, url, shortcut=""):
    """Clicks the page's element (the "Edit" link, which swaps in the form
    in place, frontend/view-edit.js) or, without one, opens ``url``"""
    return {
        "label": label,
        "type": "click",
        "selector": selector,
        "url": url,
        "shortcut": shortcut,
    }


def everywhere(user):
    """What every page offers"""
    actions = [
        link(_("Go home"), reverse("dashboard"), "g h"),
        link(_("Go to projects"), reverse("projects"), "g p"),
        link(_("Go to the activity"), reverse("feed"), "g f"),
        link(_("Go to to-dos"), reverse("todos"), "g t"),
        link(
            _("To-dos I assigned"),
            reverse("todos") + "?assigned_by=me",
            exact=True,
        ),
        link(_("Go to bookmarks"), reverse("bookmarks"), "g b"),
        link(_("Go to people"), reverse("people")),
        link(_("Settings"), reverse("settings")),
        link(_("Search"), reverse("search")),
        link(_("Help"), reverse("help")),
        link(_("Keyboard shortcuts"), reverse("help", args=["keyboard"])),
        {"label": _("Switch the theme"), "type": "theme", "shortcut": ""},
    ]
    if project_ops.can_create_project(user):
        actions.append(modal(_("New project"), reverse("project_create")))
    if user.sees_all_access:
        # Like the projects page's link (specs/projects-overview.md)
        actions.append(
            link(
                _("Discover projects"),
                reverse("projects") + "?discover=1",
                exact=True,
            )
        )
    if project_ops.can_use_templates(user):
        # Own staff (specs/templates.md), like the projects page's link
        actions.append(link(_("Go to templates"), reverse("templates")))
    if org_ops.can_manage(user):
        actions.append(link(_("Go to organizations"), reverse("organizations")))
    if integration_ops.can_manage(user):
        # Admins (specs/integrations.md), like the People page's link
        actions.append(link(_("Go to integrations"), reverse("integrations")))
    if not user.is_client:
        # Staff only (specs/public-links.md), like the account menu
        actions.append(link(_("Public links"), reverse("public_links")))
    if forwarding.enabled() and forwarding.can_forward(user):
        # Staff only (specs/forwarding.md), like the account menu
        actions.append(link(_("Forwarded"), reverse("forwarded")))
    if user.is_admin:
        # Every project, for admins (specs/handover.md)
        actions.append(link(_("All projects"), reverse("all_projects")))
    return actions


def in_project(user, project, folder=None):
    """What a project's pages offer"""
    actions = []
    if project.is_template and project.archived_at is None:
        actions.append(
            modal(
                _("New project from this…"),
                reverse("project_create") + f"?template={project.pk}",
            )
        )
    # Nothing new in an archived project (decided 2026-11-29 by the user,
    # specs/archiving.md)
    new = ops.takes_new(project)
    if new and ops.can_create(user, Kind.LIST):
        actions.append(modal(_("New list"), reverse("list_new", args=[project.pk])))
    if offers_template_lists(user, project):
        actions.append(
            modal(
                _("New list from a template…"),
                reverse("list_from_template", args=[project.pk]),
            )
        )
    if ops.can_create(user, Kind.MESSAGE) and ops.takes_messages(project):
        actions.append(
            link(_("New message"), reverse("message_new", args=[project.pk]))
        )
    where = f"?folder={folder.pk}" if folder else ""
    if new and ops.can_create(user, Kind.FOLDER):
        actions.append(
            modal(_("New folder"), reverse("folder_new", args=[project.pk]) + where)
        )
    if new and ops.can_create(user, Kind.DOC):
        actions.append(
            link(_("New doc"), reverse("doc_new", args=[project.pk]) + where)
        )
    if new and ops.can_create(user, Kind.FILE):
        actions.append(
            modal(_("Upload files"), reverse("file_new", args=[project.pk]) + where)
        )
    if new and not user.is_client:
        actions.append(
            link(_("New check-in"), reverse("question_new", args=[project.pk]))
        )
    if new and can_manage_links(user):
        actions.append(
            modal(_("Add a link"), reverse("project_link_new", args=[project.pk]))
        )
    actions += [
        link(_("The project's activity"), reverse("project_feed", args=[project.pk])),
        link(_("People"), reverse("project_people", args=[project.pk])),
        link(_("Docs and files"), reverse("project_files", args=[project.pk])),
        link(_("All to-dos"), reverse("project_todos", args=[project.pk])),
    ]
    return actions


def _editing(user, item):
    """ "Edit" for who may change the item, or a doc's "Watch live", as the
    page's button (verification round 39)"""
    if item.kind == Kind.TODO:
        edit_url = reverse("todo_edit", args=[item.pk])
        return [click(_("Edit"), EDIT_OPEN, edit_url, "e")]
    if item.kind == Kind.QUESTION and not user.is_client:
        edit_url = reverse("question_edit", args=[item.pk])
        return [link(_("Edit"), edit_url, "e")]
    if item.kind not in EDIT_URLS:
        return []
    edit_url = reverse(EDIT_URLS[item.kind], args=[item.pk])
    may = ops.can_change(user, item)
    if item.kind == Kind.DOC and (item.doc.read_only or not may):
        # Without "e", which edits
        return [link(_("Watch live"), edit_url)]
    if not may:
        return []
    if item.kind in {Kind.MESSAGE, Kind.FILE}:
        return [click(_("Edit"), EDIT_OPEN, edit_url, "e")]
    if item.kind == Kind.LIST:
        # Like the "More" menu (specs/ui.md, "Menus")
        return [modal(_("Edit list…"), edit_url, "e")]
    return [link(_("Edit"), edit_url, "e")]


def on_item(request, item, context):
    """What an item's page offers; ``context`` is the page's"""
    user = request.user
    url = item.get_absolute_url()
    actions = []
    if item.kind == Kind.TODO:
        # Everybody who sees a to-do completes it (specs/access.md)
        completed = item.todo.is_completed
        actions.append(
            post(
                _("Reopen") if completed else _("Complete"),
                reverse("todo_toggle", args=[item.pk]),
                {"next": url, "done": "0" if completed else "1"},
                # x selects rows (decided 2026-11-22, specs/handover.md)
                "Shift+x",
            )
        )
        if not user.is_client and stale.is_warned(item):
            # While warned (specs/stale-todos.md)
            actions.append(
                post(
                    _("Keep open"),
                    reverse("todo_keep", args=[item.pk]),
                    {"next": url},
                )
            )
        if not completed:
            # Whoever completes it (specs/stale-todos.md)
            actions.append(
                post(
                    _("Mark as obsolete"),
                    reverse("todo_obsolete", args=[item.pk]),
                    {"next": url},
                )
            )
    if item.kind == Kind.LIST:
        actions += _on_list(user, item, context, url)
    if item.kind == Kind.FOLDER and ops.can_change(user, item):
        actions.append(modal(_("Edit folder…"), reverse("folder_edit", args=[item.pk])))
    if item.kind == Kind.FOLDER and not user.is_client:
        actions.append(modal(_("Order…"), reverse("folder_order", args=[item.pk])))
    if item.is_commentable:
        actions.append(focus(_("Comment"), COMMENT_FORM, shortcut="c"))
        # One's latest comment, as its "…" menu offers it (GitHub issue
        # #12): only the author edits a comment, not once it's deleted
        latest = (
            item.comments
            .filter(author=user, deleted_at__isnull=True)
            .order_by("-created_at", "-pk")
            .first()
        )
        if latest is not None:
            actions.append(
                modal(
                    _("Edit my latest comment…"),
                    reverse("comment_edit", args=[latest.pk]),
                )
            )
    actions += _editing(user, item)
    bookmarked = is_bookmarked(user, item=item)
    actions.append(
        post(
            _("Remove the bookmark") if bookmarked else _("Bookmark"),
            reverse("item_bookmark", args=[item.pk]),
            {} if bookmarked else {"bookmark": "1"},
            "b",
        )
    )
    subscribed = is_subscribed(user, item)
    if is_assigned(user, item):
        # Assigned means subscribed: the way out is unassigning
        actions.append(
            post(
                _("Unassign me"),
                reverse("subscription", args=[item.pk]),
                {"unassign": "1"},
                "s",
            )
        )
    else:
        actions.append(
            post(
                _("Unsubscribe") if subscribed else _("Subscribe"),
                reverse("subscription", args=[item.pk]),
                {} if subscribed else {"subscribe": "1"},
                "s",
            )
        )
    actions.append(
        modal(_("Subscribers…"), reverse("item_subscribers", args=[item.pk]))
    )
    actions += _for_staff(user, item)
    actions.append({
        "label": _("Copy the link"),
        "type": "copy",
        "text": request.build_absolute_uri(url),
        "shortcut": "",
    })
    return actions


def _on_list(user, item, context, url):
    """What a list's page offers besides an item's"""
    actions = []
    view = context.get("view")
    if ops.may_add_to(user, item):
        # The inline form isn't there otherwise (specs/archiving.md)
        actions.append(focus(_("New to-do"), ADD_TODO))
    if view == "board":
        actions.append(link(_("List view"), f"{url}?view=list"))
    else:
        actions.append(link(_("Board view"), f"{url}?view=board"))
    if ops.can_create(user, Kind.LIST):
        # Staff, like the "More" menu (specs/lists-across-projects.md)
        actions.append(modal(_("Copy…"), reverse("list_copy", args=[item.pk])))
    if ops.list_merge_targets(user, item).exists():
        # Like the "More" menu (specs/merging-lists.md)
        actions.append(
            modal(
                _("Merge into another list…"),
                reverse("list_merge", args=[item.pk]),
            )
        )
    if ops.may_add_to(user, item):
        # Like the "More" menu (specs/todos-from-text.md)
        actions.append(
            modal(_("Add from text…"), reverse("list_from_text", args=[item.pk]))
        )
    if ops.can_change(user, item):
        archived = item.status == Status.ARCHIVED
        actions.append(
            post(
                _("Unarchive") if archived else _("Archive"),
                reverse("list_archive", args=[item.pk]),
                {"unarchive": "1", "next": url} if archived else {"next": url},
            )
        )
    return actions


def _for_staff(user, item):
    """The item's history, and Share… on leaves (specs/public-links.md, like
    the "More" menu)"""
    if user.is_client:
        return []
    actions = [link(_("History"), reverse("item_history", args=[item.pk]))]
    if item.is_shareable:
        actions.append(modal(_("Share…"), reverse("item_share", args=[item.pk])))
    return actions


def on_organizations(user, name, organization):
    """The organizations' pages (staff, as their buttons)"""
    if name not in {"organizations", "organization"} or not org_ops.can_manage(user):
        return []
    actions = [modal(_("New organization"), reverse("organization_create"))]
    if name == "organization" and isinstance(organization, Organization):
        actions.append(
            modal(_("Edit"), reverse("organization_edit", args=[organization.pk]), "e")
        )
        if org_ops.can_touch(user, organization):
            actions.append(
                modal(
                    _("Merge…"), reverse("organization_merge", args=[organization.pk])
                )
            )
    return actions


def on_people(user, name):
    """The People page: inviting, for the staff who manage members
    (specs/activation.md, "Inviting")"""
    if name != "people" or not project_ops.can_manage_members(user):
        return []
    return [modal(_("Invite people"), reverse("invite_people"))]


def on_teams(user, name, team):
    """The People page and a team's page (specs/teams.md): own staff add,
    edit and delete teams, as the buttons"""
    from biwak.teams import operations as team_ops
    from biwak.teams.models import Team

    if name not in {"people", "team"} or not team_ops.can_manage(user):
        return []
    if name == "people":
        return [modal(_("New team"), reverse("team_create"))]
    if not isinstance(team, Team):
        return []
    return [
        modal(_("Edit"), reverse("team_edit", args=[team.pk]), "e"),
        modal(_("Delete"), reverse("team_delete", args=[team.pk])),
    ]


def on_integrations(user, name, integration):
    """The integrations' pages (specs/integrations.md): admins add one, and
    on an integration's page edit it, make a token and deactivate or
    activate it, as the buttons"""
    if not integration_ops.can_manage(user):
        return []
    if name == "integrations":
        return [modal(_("New integration"), reverse("integration_create"))]
    if name != "integration" or not getattr(integration, "is_integration", False):
        return []
    pk = integration.pk
    actions = []
    if integration.is_active:
        actions.append(
            modal(_("New token…"), reverse("integration_token_create", args=[pk]))
        )
    actions.append(modal(_("Edit"), reverse("integration_edit", args=[pk]), "e"))
    if integration.is_active:
        actions.append(
            modal(_("Deactivate…"), reverse("integration_deactivate", args=[pk]))
        )
    else:
        actions.append(
            modal(_("Activate…"), reverse("integration_activate", args=[pk]))
        )
    return actions


def on_person(user, name, person, *, activity=False):
    """A person's page: All activity when the page shows their last
    entries (``activity``, specs/people.md), Activate… or Deactivate… for
    those who may (specs/activation.md), Edit the name… (specs/people.md),
    Reset sign-in… for somebody with an authenticator app, passkeys or API
    tokens (specs/two-factor.md)"""
    from biwak.organizations import activation

    if name != "person" or not hasattr(person, "is_active"):
        return []
    actions = []
    if activity:
        actions.append(
            link(
                _("All activity"),
                f"{reverse('feed')}?person={person.pk}",
                exact=True,
            )
        )
    if person.is_integration:
        # Managed on its own page (specs/integrations.md)
        if integration_ops.can_manage(user):
            actions.append(
                link(
                    _("Manage the integration"),
                    reverse("integration", args=[person.pk]),
                )
            )
        return actions
    if not person.is_active and activation.can_change(user, person):
        actions.append(
            modal(_("Activate…"), reverse("person_activate", args=[person.pk]))
        )
    # The button's check (``people.decorate()``): not oneself, the split
    if person.pk != user.pk and activation.can_change(user, person):
        actions.append(
            modal(_("Edit the name…"), reverse("person_name", args=[person.pk]))
        )
    if activation.deactivatable(person) and activation.can_deactivate(user, person):
        actions.append(
            modal(_("Deactivate…"), reverse("person_deactivate", args=[person.pk]))
        )
    if activation.can_reset_sign_in(user, person) and activation.sign_in(person):
        actions.append(
            modal(
                _("Reset sign-in…"),
                reverse("person_reset_sign_in", args=[person.pk]),
            )
        )
    return actions


def for_page(request, context):
    """The actions of the page: ``[{..., "group": "page"|"everywhere"}]``,
    those of the page first. ``context`` is the template's: the page's
    project or item (only of the pages listed above, not of forms) decide."""
    user = request.user
    name = request.resolver_match.url_name if request.resolver_match else None
    page = []
    item = context.get("item")
    project = context.get("project")
    if name in ITEM_PAGES and isinstance(item, Item) and item.kind == ITEM_PAGES[name]:
        project = item.project
    else:
        item = None
    if name in PROJECT_PAGES and isinstance(project, Project):
        page += in_project(user, project, folder=item if name == "folder" else None)
    if (
        name == "project"
        and isinstance(project, Project)
        and project_ops.merge_targets(user, project).exists()
    ):
        # Where the project's "More" menu has it (specs/merging-projects.md)
        page.append(
            modal(
                _("Merge into another project…"),
                reverse("project_merge", args=[project.pk]),
            )
        )
    if name == "project_files" and isinstance(project, Project) and not user.is_client:
        # The top level's order, the project's (specs/files.md, "Folders")
        page.append(
            modal(_("Order…"), reverse("project_files_order", args=[project.pk]))
        )
    if name == "project_messages" and isinstance(project, Project):
        # Looking the other way, like a list's view (specs/files.md)
        url = reverse("project_messages", args=[project.pk])
        if context.get("order") == MessagesOrder.NEWEST:
            page.append(link(_("Latest update first"), f"{url}?order=latest"))
        else:
            page.append(link(_("Newest posts first"), f"{url}?order=newest"))
    if item is not None:
        page += on_item(request, item, context)
    page += on_organizations(user, name, context.get("organization"))
    page += on_people(user, name)
    page += on_person(
        user, name, context.get("person"), activity=bool(context.get("days"))
    )
    page += on_teams(user, name, context.get("team"))
    page += on_integrations(user, name, context.get("integration"))
    if name == "templates" and project_ops.can_use_templates(user):
        page.append(modal(_("New template"), reverse("template_create")))
    return [{**a, "group": "page"} for a in page] + [
        {**a, "group": "everywhere"} for a in everywhere(user)
    ]
