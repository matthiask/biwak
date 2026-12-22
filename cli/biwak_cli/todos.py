"""Lists and to-dos, with handover's bulk commands, and reactions"""

import click

from biwak_cli.core import (
    PALETTE,
    VISIBLE,
    add,
    add_value,
    attach_option,
    cli,
    client_marker,
    clients,
    console,
    echo_comments,
    echo_json,
    echo_linked,
    json_option,
    link,
    names,
    need,
    paginate,
    peek,
    request,
    table,
    terminate,
    title_of,
    warn_clients,
    when,
    with_attachments,
)


# Lists and to-dos -----------------------------------------------------------


@cli.group(invoke_without_command=True)
@click.option("--project", type=int, help="The project's ID.")
@click.option("--archived", is_flag=True, help="Archived lists instead.")
@json_option
@click.pass_context
def lists(ctx, project, archived, as_json):
    """To-do lists; without a command those of --project. Create, copy,
    archive and unarchive lists, add to-dos from text."""
    if ctx.invoked_subcommand is not None:
        return None
    need(project, "--project")
    data = request("GET", f"projects/{project}/lists/", params={"archived": archived})
    if as_json:
        return echo_json(data)
    t = table("ID", "List", "")
    for item in data:
        t.add_row(str(item["id"]), link(title_of(item), item.get("url")), clients(item))
    console.print(t)
    return None


@lists.command("create")
@click.argument("project", type=int)
@click.argument("title")
@click.option("--description", default="", help="Markdown.")
@click.option("--visible", is_flag=True, help="Visible to clients.")
@json_option
def list_create(project, title, description, visible, as_json):
    """Create a to-do list titled TITLE in PROJECT (staff)

    @Ada or @ada@example.org in TITLE mentions them, as in the text."""
    data = request(
        "POST",
        f"projects/{project}/lists/",
        json={
            "title": title,
            "description": description,
            "visible_to_clients": visible,
        },
        options=VISIBLE,
    )
    if as_json:
        return echo_json(data)
    shown = client_marker(data)
    click.echo(f"Created #{data['id']} {title_of(data)}: {data['url']}{shown}")
    return None


# Groups ---------------------------------------------------------------------


COLOR_OPTION = click.option(
    "--color",
    type=click.Choice([*PALETTE, "none"]),
    help="A name of the palette, or 'none'.",
)


def show_group(group):
    color = group["color_name"] or "no color"
    kept = (
        ", untouched to-dos kept for a year" if group.get("stale_after") == 365 else ""
    )
    click.echo(f"#{group['id']} {group['title']} ({color}{kept})")


# How long a group keeps its untouched to-dos (specs/stale-todos.md)
KEEP_OPTION = click.option(
    "--keep-for-a-year/--no-keep-for-a-year",
    "keep",
    default=None,
    help="Untouched to-dos are marked obsolete after a year instead of 90"
    " days, after a warning (staff only).",
)


@cli.group(invoke_without_command=True)
@click.option("--list", "list_id", type=int, help="The list's ID.")
@json_option
@click.pass_context
def groups(ctx, list_id, as_json):
    """Groups of a list (headings, the board's columns); without a command
    those of --list. Create, update and delete them like their list."""
    if ctx.invoked_subcommand is not None:
        return None
    need(list_id, "--list")
    data = request("GET", f"lists/{list_id}/")["groups"]
    if as_json:
        return echo_json(data)
    t = table("ID", "Group", "Color")
    for group in data:
        t.add_row(str(group["id"]), group["title"], group["color_name"])
    console.print(t)
    return None


@groups.command("create")
@click.argument("list_id", metavar="LIST", type=int)
@click.argument("title")
@COLOR_OPTION
@KEEP_OPTION
@json_option
def group_create(list_id, title, color, keep, as_json):
    """Add a group titled TITLE at the end of LIST"""
    body = {"title": title}
    if color not in (None, "none"):
        body["color"] = color
    if keep is not None:
        body["stale_after"] = 365 if keep else 90
    data = request("POST", f"lists/{list_id}/groups/", json=body)
    if as_json:
        return echo_json(data)
    show_group(data)
    return None


@groups.command("update")
@click.argument("group_id", metavar="GROUP", type=int)
@click.option("--title", help="The new name.")
@COLOR_OPTION
@click.option("--index", type=int, help="Move it there (0: first), with its to-dos.")
@KEEP_OPTION
@json_option
def group_update(group_id, title, color, index, keep, as_json):
    """Rename GROUP, give it a color, move it or keep its untouched to-dos
    for a year"""
    body = {}
    if title is not None:
        body["title"] = title
    if color is not None:
        body["color"] = "" if color == "none" else color
    if index is not None:
        body["index"] = index
    if keep is not None:
        body["stale_after"] = 365 if keep else 90
    if not body:
        raise click.UsageError(
            "Give --title, --color, --index or --keep-for-a-year/--no-keep-for-a-year."
        )
    data = request("PATCH", f"groups/{group_id}/", json=body)
    if as_json:
        return echo_json(data)
    show_group(data)
    return None


@groups.command("delete")
@click.argument("group_id", metavar="GROUP", type=int)
def group_delete(group_id):
    """Remove GROUP; its to-dos stay, ungrouped at the end"""
    request("DELETE", f"groups/{group_id}/")
    click.echo(f"Removed group #{group_id}.")


@lists.command("copy")
@click.argument("list_id", metavar="LIST", type=int)
@click.option("--to", "project", type=int, required=True, help="The project's ID.")
@click.option(
    "--title",
    help="The copy's title; the list's own by default. @Ada or"
    " @ada@example.org mentions them, told unless the list's title has them.",
)
@click.option(
    "--shift", type=int, help="Move the due dates by DAYS (negative: earlier)."
)
@click.option("--no-dates", is_flag=True, help="Remove the due dates.")
@click.option("--visible", is_flag=True, help="Visible to clients (staff).")
@click.option(
    "--confirm",
    is_flag=True,
    help="Copy even though people are added to the project or left unassigned.",
)
@json_option
def list_copy(list_id, project, title, shift, no_dates, visible, confirm, as_json):
    """Copy the open work of LIST into a project (the same or another):
    groups, open to-dos with notes, the assignees who see it there (staff
    and externals added as members, clients left out). The title gets " (copy)" if the project has a list
    of that name. Adding people or leaving them unassigned is refused
    first: the error says who, --confirm copies anyway."""
    if shift is not None and no_dates:
        raise click.UsageError("--shift and --no-dates don't go together.")
    body = {"project_id": project, "visible_to_clients": visible, "confirm": confirm}
    if title:
        body["title"] = title
    if shift is not None:
        body |= {"dates": "shift", "days": shift}
    elif no_dates:
        body["dates"] = "remove"
    data = request(
        "POST",
        f"lists/{list_id}/copy/",
        json=body,
        options=VISIBLE | {"confirm": add("--confirm", "copy")},
        fields={"days": "--shift"},
    )
    if as_json:
        return echo_json(data)
    shown = client_marker(data)
    click.echo(f"Copied to #{data['id']} {title_of(data)}: {data['url']}{shown}")
    return None


@lists.command("merge")
@click.argument("list_id", metavar="LIST", type=int)
@click.option(
    "--into",
    "into",
    metavar="TARGET",
    type=int,
    required=True,
    help="The list of the same project to merge it into.",
)
@click.option(
    "--confirm",
    "confirm",
    metavar="KEY",
    default="",
    help="Merge as the command said without it (the KEY it names); refused"
    " when the plan changed since.",
)
@json_option
def list_merge(list_id, into, confirm, as_json):
    """Merge LIST into TARGET, another list of its project (staff): its
    groups and to-dos move there, completed ones and the trash too, and
    LIST goes to the trash, empty. A list of another project: move LIST
    there first (`biwak items move`)."""
    data = request(
        "POST",
        f"lists/{list_id}/merge/",
        json={"into_id": into, "confirm": confirm},
        options={"confirm": add_value("--confirm", "merge")},
    )
    if as_json:
        return echo_json(data)
    click.echo(f"Merged #{list_id} into #{data['id']} {title_of(data)}.")
    return None


@lists.command("archive")
@click.argument("list_id", metavar="LIST", type=int)
@json_option
def list_archive(list_id, as_json):
    """Archive LIST: readable, but out of the way (it stays out of your to-dos)"""
    data = request("PATCH", f"lists/{list_id}/", json={"archived": True})
    if as_json:
        return echo_json(data)
    click.echo(f"Archived {title_of(data)} ({data['id']}).")
    return None


@lists.command("unarchive")
@click.argument("list_id", metavar="LIST", type=int)
@json_option
def list_unarchive(list_id, as_json):
    """Bring LIST back from the archive"""
    data = request("PATCH", f"lists/{list_id}/", json={"archived": False})
    if as_json:
        return echo_json(data)
    click.echo(f"Brought {title_of(data)} ({data['id']}) back from the archive.")
    return None


@cli.group(invoke_without_command=True)
@click.option("--list", "list_id", type=int, help="Only this list's ID, by group.")
@click.option("--completed", is_flag=True, help="Completed to-dos, latest first.")
@click.option("--mine", is_flag=True, help="Only to-dos assigned to you.")
@click.option(
    "--assignee",
    type=int,
    help="Only to-dos assigned to this person's ID (people who left too).",
)
@click.option(
    "--team",
    type=int,
    help="Only to-dos assigned to one of the members of this team's ID (staff).",
)
@click.option(
    "--group",
    help="With --list: only the to-dos in this group's ID, or 'none' for"
    " those outside groups.",
)
@click.option(
    "--assigned-by-me",
    is_flag=True,
    help="Only to-dos you assigned (to somebody else, or to you with --mine"
    " or to --assignee).",
)
@click.option("--project", "project_id", type=int, help="Only this project's ID.")
@click.option(
    "--due",
    type=click.Choice(["overdue", "today", "this_week", "next_week", "later", "none"]),
    help="Only to-dos in this group by due date.",
)
@click.option(
    "--by-due",
    is_flag=True,
    help="Order by due date instead of by project, list and group.",
)
@click.option(
    "--started/--not-started",
    default=None,
    help="Only to-dos which have started (or have no start date), or only"
    " those starting later; default: all.",
)
@json_option
@click.pass_context
def todos(
    ctx,
    list_id,
    completed,
    mine,
    assignee,
    team,
    group,
    assigned_by_me,
    project_id,
    due,
    by_due,
    started,
    as_json,
):
    """To-dos; without a command the open ones of --list, by group, or
    across all projects, by project or by due date (--mine, --assignee,
    --team, --group with --list, --assigned-by-me, --project, --due, --by-due)"""
    if ctx.invoked_subcommand is not None:
        return None
    if list_id and (
        assigned_by_me or project_id or due or by_due or started is not None
    ):
        terminate(
            "--assigned-by-me, --project, --due, --by-due"
            " and --started/--not-started go without --list."
        )
    params = filter_params(mine, assignee, group, list_id=list_id, team=team)
    if list_id and completed:
        data = paginate(f"lists/{list_id}/todos/completed/", params)
    elif list_id:
        data = request("GET", f"lists/{list_id}/todos/", params=params)
    else:
        params |= {"completed": completed, "grouping": "due" if by_due else "project"}
        if assigned_by_me:
            params["assigned_by"] = "me"
        if project_id:
            params["project_id"] = project_id
        if due:
            params["due_group"] = due
        if started is not None:
            params["started"] = "true" if started else "false"
        data = paginate("todos/", params)
    if as_json:
        return echo_json(data)
    if not list_id and not completed and not by_due:
        show_todos_by_project(data)
        return None
    t = table(
        "ID", "To-do", "Project" if not list_id else "Group", "Assignees", "Due", ""
    )
    for todo in data:
        t.add_row(
            str(todo["id"]),
            link(title_of(todo), todo.get("url"))
            + (" (obsolete)" if todo.get("obsolete") else ""),
            f"{todo['project_name']} / {title_of(todo, 'list_')}"
            if "project_name" in todo
            else (todo["group"] or {}).get("title", ""),
            names(todo["assignees"], away=True),
            dates(todo),
            clients(todo),
        )
    console.print(t)
    return None


def filter_params(mine, assignee, group, *, list_id, team=None):
    """The query of --mine, --assignee, --team and --group (with --list)"""
    if mine and assignee:
        terminate("--mine or --assignee, not both.")
    if group and not list_id:
        terminate("--group goes with --list.")
    params = {}
    if mine:
        params["assignee"] = "me"
    if assignee:
        params["assignee"] = assignee
    if team:
        params["team_id"] = team
    if group:
        params["group"] = group
    return params


def dates(todo):
    """The due date, from the start date if there's one"""
    if todo.get("starts_on"):
        return f"{todo['starts_on']} – {todo['due_on']}"
    return todo["due_on"] or ""


def show_todos_by_project(data):
    """Headings for projects, lists and groups, as the page has them, a
    blank line above each but the first"""
    seen = None
    t = None
    for todo in data:
        heading = (
            todo["project_id"],
            todo["list_id"],
            (todo["group"] or {}).get("id"),
        )
        if heading != seen:
            if t is not None:
                console.print(t)
                console.print()
            if seen is None or heading[0] != seen[0]:
                console.print(todo["project_name"], style="bold")
            if seen is None or heading[:2] != seen[:2]:
                console.print(f"  {title_of(todo, 'list_')}")
            if todo["group"]:
                console.print(f"    {todo['group']['title']}", style="dim")
            t = table("ID", "To-do", "Assignees", "Due", "")
            seen = heading
        t.add_row(
            str(todo["id"]),
            link(title_of(todo), todo.get("url")),
            names(todo["assignees"], away=True),
            dates(todo),
            clients(todo),
        )
    if t is not None:
        console.print(t)


# One to-do ------------------------------------------------------------------


repeat_option = click.option(
    "--repeat",
    metavar="RULE",
    help=(
        "Repeat when completed: weekdays, weekly, biweekly, monthly, "
        "monthly-first, monthly-last, quarterly, yearly (counting from the "
        "due date) or an RRULE like FREQ=WEEKLY;BYDAY=MO,TH; 'none' removes it."
    ),
)


def show_reactions(reactions):
    """``👍 2 (Ada, Bob), Thanks! 1 (Cleo)``, yours marked with *"""
    return ", ".join(
        f"{r['content']} {r['count']}{'*' if r['mine'] else ''} ({names(r['people'])})"
        for r in reactions
    )


def show_todo(data):
    marker = client_marker(data)
    done = (
        " (obsolete)"
        if data.get("obsolete")
        else " (completed)"
        if data["completed_at"]
        else ""
    )
    echo_linked(f"#{data['id']} ", link(title_of(data), data.get("url")), done, marker)
    for label, value in [
        ("Group", (data["group"] or {}).get("title")),
        # Who is away, with the note, while it's open (specs/quiet-hours.md)
        ("Assignees", names(data["assignees"], away=not done, notes=True)),
        ("Due", data["due_on"]),
        ("Starts", data.get("starts_on")),
        ("Repeats", data.get("recurrence_description")),
        ("Repeats until", data.get("recurrence_ends_on")),
        (
            "Checklist",
            f"{data['checklist_done']}/{data['checklist_total']}"
            if data.get("checklist_total")
            else None,
        ),
        ("Reactions", show_reactions(data.get("reactions", []))),
        ("URL", data["url"]),
    ]:
        if value:
            click.echo(f"{label}: {value}")
    # Each completing, with its ID to react to it (``reactions create
    # --event``); only ``todos show`` has them
    for completion in data.get("completions", []):
        reactions = show_reactions(completion["reactions"]) or "no reactions"
        by = completion["completed_by"]
        click.echo(
            f"Completed by {names([by]) if by else 'Biwak'},"
            f" {when(completion['completed_at'])} (event {completion['id']}):"
            f" {reactions}"
        )
    if data["notes"]:
        click.echo(f"\n{data['notes']}")


@todos.command("show")
@click.argument("todo_id", metavar="TODO", type=int)
@click.option("--comments", is_flag=True, help="With the comments.")
@json_option
def todo_show(todo_id, comments, as_json):
    """Show TODO"""
    data = request("GET", f"todos/{todo_id}/")
    if comments:
        data["comments"] = paginate(f"items/{todo_id}/comments/")
    if as_json:
        return echo_json(data)
    show_todo(data)
    echo_comments(data.get("comments", []), show_reactions)
    return None


@todos.command("create")
@click.argument("list_id", metavar="LIST", type=int)
@click.argument("title")
@click.option("--notes", default="", help="Markdown.")
@click.option("--due", help="YYYY-MM-DD.")
@click.option("--starts", help="YYYY-MM-DD, with --due and not after it.")
@click.option("--assign", multiple=True, type=int, help="A person's ID, repeatable.")
@click.option("--group", type=int, help="The group's ID.")
@attach_option
@repeat_option
@json_option
def todo_add(
    list_id, title, notes, due, starts, assign, group, attach, repeat, as_json
):
    """Add a to-do titled TITLE to LIST

    @Ada or @ada@example.org in TITLE mentions them, as in the text."""
    if attach:
        project_id = request("GET", f"lists/{list_id}/")["project_id"]
        notes = with_attachments(project_id, notes, attach)
    data = request(
        "POST",
        f"lists/{list_id}/todos/",
        json={
            "title": title,
            "notes": notes,
            "due_on": due,
            "starts_on": starts,
            "assignees": list(assign),
            "group_id": group,
            **({"recurrence": repeat} if repeat else {}),
        },
    )
    if as_json:
        return echo_json(data)
    show_todo(data)
    return None


@lists.command("add-from-text")
@click.argument("list_id", metavar="LIST", type=int)
@click.argument("file", type=click.File(encoding="utf-8-sig"), required=False)
@click.option("--preview", is_flag=True, help="Show what would be added, add nothing.")
@json_option
def list_add_from_text(list_id, file, preview, as_json):
    """Add the to-dos of FILE (Markdown or plain text) or standard input to
    LIST: headings become groups (existing ones of that name are used),
    list items to-dos, what's indented under them their notes, ticked
    items completed to-dos; a text without list items gives a to-do per
    line"""
    text = (file or click.get_text_stream("stdin")).read()
    data = request(
        "POST",
        f"lists/{list_id}/todos/from-text/",
        json={"text": text, "preview": preview},
    )
    if as_json:
        return echo_json(data)
    if data["problem"]:
        terminate(data["problem"])
    lst = request("GET", f"lists/{list_id}/")
    marker = client_marker(lst)
    for group in data["groups"]:
        if group["title"] is not None:
            state = "new" if group["new"] else "existing"
            click.echo(f"{group['title']} ({state})")
        for todo in group["todos"]:
            box = "[x]" if todo["completed"] else "[ ]"
            checklist = (
                f" ({todo['checklist_done']}/{todo['checklist_total']})"
                if todo["checklist_total"]
                else ""
            )
            number = f"#{todo['id']} " if todo["id"] else ""
            click.echo(f"  {box} {number}{title_of(todo)}{checklist}")
    if data["left_out"]:
        click.echo(f"{data['left_out']} paragraph(s) left out: not list items.")
    count = data["count"]
    if data["added"]:
        click.echo(f"Added {count} to-do(s) to {title_of(lst)}{marker}.")
    else:
        click.echo(f"Would add {count} to-do(s) to {title_of(lst)}{marker}.")
    return None


@todos.command("update")
@click.argument("todo_id", metavar="TODO", type=int)
@click.option(
    "--title", help="@Ada or @ada@example.org mentions them, as in the notes."
)
@click.option("--notes", help="Markdown, replaces the notes.")
@click.option("--due", help="YYYY-MM-DD, or 'none' to remove it (and the start date).")
@click.option(
    "--starts", help="YYYY-MM-DD, not after the due date, or 'none' to remove it."
)
@click.option(
    "--assign",
    multiple=True,
    type=int,
    help="Replaces the assignees, repeatable; --assign 0 removes all.",
)
@attach_option
@repeat_option
@json_option
def todo_edit(todo_id, title, notes, due, starts, assign, attach, repeat, as_json):
    """Change TODO; --attach appends to the notes (or to --notes)"""
    changes = {}
    if title is not None:
        changes["title"] = title
    if notes is not None:
        changes["notes"] = notes
    if attach:
        current = request("GET", f"todos/{todo_id}/")
        changes["notes"] = with_attachments(
            current["project_id"],
            current["notes"] if notes is None else notes,
            attach,
        )
    if due is not None:
        changes["due_on"] = None if due == "none" else due
    if starts is not None:
        changes["starts_on"] = None if starts == "none" else starts
    if assign:
        changes["assignees"] = [pk for pk in assign if pk]
    if repeat is not None:
        changes["recurrence"] = "" if repeat == "none" else repeat
    if not changes:
        terminate("Nothing to change.")
    data = request("PATCH", f"todos/{todo_id}/", json=changes)
    if as_json:
        return echo_json(data)
    show_todo(data)
    return None


@todos.command("move")
@click.argument("todo_ids", metavar="[TODO]...", type=int, nargs=-1)
@click.option(
    "--todos",
    "several",
    help="Several to-dos' IDs, comma separated, instead of TODO.",
)
@click.option(
    "--list", "list_id", type=int, required=True, help="The list's ID (any project)."
)
@click.option("--group", type=int, help="The group's ID (default: ungrouped).")
@click.option(
    "--confirm",
    "confirm",
    metavar="KEY",
    default="",
    help="Into another project: move although people are added or dropped,"
    " as the command said without it (the KEY it names); refused when that"
    " changed since.",
)
@click.option(
    "--show-to-clients",
    is_flag=True,
    help="Into a list clients see: move internal to-dos although clients"
    " will see them and their comments.",
)
@json_option
def todo_move(todo_ids, several, list_id, group, confirm, show_to_clients, as_json):
    """Move TODO (or several, next to each other in this order) to the end
    of a list, into a group or ungrouped: all or nothing. Into another
    project (staff) people who don't see them there are added or dropped:
    the error says who, --confirm KEY moves anyway. Internal to-dos into a list
    clients see: the error says what clients will see, --show-to-clients
    moves anyway."""
    if bool(todo_ids) == bool(several):
        terminate("Give either TODO or --todos.")
    if several:
        try:
            todo_ids = [int(part) for part in several.split(",")]
        except ValueError:
            terminate("--todos takes IDs separated by commas.")
    data = request(
        "POST",
        "todos/move/",
        json={
            "ids": list(todo_ids),
            "list_id": list_id,
            "group_id": group,
            "confirm": confirm,
            "show_to_clients": show_to_clients,
        },
        options={
            "confirm": add_value("--confirm"),
            "show_to_clients": add("--show-to-clients"),
        },
    )
    if as_json:
        return echo_json(data[0] if len(data) == 1 and not several else data)
    for moved in data:
        click.echo(f"Moved #{moved['id']} {title_of(moved)}.")
    return None


@todos.command("dates")
@click.argument("todo_ids", metavar="TODO...", type=int, nargs=-1, required=True)
@click.option("--due", help="YYYY-MM-DD: one due date for all (start dates stay).")
@click.option(
    "--shift",
    type=int,
    help="Move due and start dates by this many days (negative: earlier).",
)
@click.option("--remove", is_flag=True, help="Remove the due and start dates.")
@json_option
def todo_dates(todo_ids, due, shift, remove, as_json):
    """Set, move or remove the due dates of every TODO at once: all or
    nothing"""
    if sum([due is not None, shift is not None, remove]) != 1:
        terminate("Give one of --due, --shift and --remove.")
    if due is not None:
        changes = {"dates": "set", "due_on": due}
    elif shift is not None:
        changes = {"dates": "shift", "days": shift}
    else:
        changes = {"dates": "remove"}
    data = request(
        "POST",
        "todos/dates/",
        json={"ids": list(todo_ids), **changes},
        fields={"days": "--shift"},
    )
    if as_json:
        return echo_json(data)
    for dated in data:
        click.echo(f"#{dated['id']} {title_of(dated)}: {dates(dated) or '-'}")
    return None


@todos.command("assign")
@click.argument("todo_ids", metavar="TODO...", type=int, nargs=-1, required=True)
@click.option(
    "--to",
    "people",
    multiple=True,
    type=int,
    required=True,
    help="A person's ID, repeatable.",
)
@click.option(
    "--replace",
    is_flag=True,
    help="Instead of the current assignees (default: added to them).",
)
@json_option
def todo_assign(todo_ids, people, replace, as_json):
    """Assign the people --to to every TODO at once: all or nothing; each new
    assignee is told once"""
    data = request(
        "POST",
        "todos/assign/",
        json={"ids": list(todo_ids), "people": list(people), "replace": replace},
    )
    if as_json:
        return echo_json(data)
    for assigned in data:
        marker = f" {clients(assigned)}" if clients(assigned) else ""
        click.echo(
            f"#{assigned['id']} {title_of(assigned)}{marker}:"
            f" {names(assigned['assignees'], away=True, notes=True)}"
        )
    return None


@todos.command("complete")
@click.argument("todo_id", metavar="TODO", type=int)
@json_option
def todo_done(todo_id, as_json):
    """Complete TODO"""
    data = request("POST", f"todos/{todo_id}/complete/")
    if as_json:
        return echo_json(data)
    click.echo(f"Completed #{data['id']} {title_of(data)}.")
    return None


def _at_once(action, todo_ids):
    """The to-dos after the action: one with its own endpoint, several in
    one request, all or nothing (decided 2026-11-28 by the user,
    verification round 3)"""
    if len(todo_ids) == 1:
        return [request("POST", f"todos/{todo_ids[0]}/{action}/")]
    return request("POST", f"todos/{action}/", json={"ids": list(todo_ids)})


@todos.command("obsolete")
@click.argument("todo_ids", metavar="TODO...", type=int, nargs=-1, required=True)
@json_option
def todo_obsolete(todo_ids, as_json):
    """Mark TODOs as obsolete: completed, but not done; reopen undoes it.
    Completed ones stay as they are. Several at once: all or nothing"""
    # What they were, to say only what changed (verification round 5)
    before = {
        todo_id: (peek(f"todos/{todo_id}/") or {}).get("completed_at")
        for todo_id in dict.fromkeys(todo_ids)
    }
    done = _at_once("obsolete", todo_ids)
    if as_json:
        return echo_json(done)
    for data in done:
        if before.get(data["id"]) is None:
            click.echo(f"Marked #{data['id']} {title_of(data)} as obsolete.")
        elif data["obsolete"]:
            click.echo(f"#{data['id']} {title_of(data)} was obsolete already.")
        else:
            click.echo(f"#{data['id']} {title_of(data)} was completed already.")
    return None


@todos.command("keep")
@click.argument("todo_ids", metavar="TODO...", type=int, nargs=-1, required=True)
@json_option
def todo_keep(todo_ids, as_json):
    """Keep TODOs open: a stale to-do isn't marked obsolete (any activity
    does the same). Several at once: all or nothing (staff)"""
    kept = _at_once("keep", todo_ids)
    if as_json:
        return echo_json(kept)
    for data in kept:
        click.echo(f"Kept #{data['id']} {title_of(data)} open.")
    return None


@todos.command("reopen")
@click.argument("todo_id", metavar="TODO", type=int)
@json_option
def todo_reopen(todo_id, as_json):
    """Reopen TODO"""
    data = request("POST", f"todos/{todo_id}/reopen/")
    if as_json:
        return echo_json(data)
    click.echo(f"Reopened #{data['id']} {title_of(data)}.")
    return None


@todos.command("comment")
@click.argument("todo_id", metavar="TODO", type=int)
@click.argument("text", required=False)
@attach_option
@json_option
def todo_comment(todo_id, text, attach, as_json):
    """Comment on TODO; TEXT (Markdown) or standard input"""
    if text is None:
        text = click.get_text_stream("stdin").read()
    item = request("GET", f"todos/{todo_id}/")
    warn_clients(item["visible_to_clients"], "Clients can see this comment.")
    text = with_attachments(item["project_id"], text, attach)
    data = request("POST", f"items/{todo_id}/comments/", json={"content": text})
    if as_json:
        return echo_json(data)
    click.echo(f"Commented on #{todo_id}.")
    return None


@cli.group(invoke_without_command=True)
@click.option("--item", "item_id", type=int, help="The item's ID.")
@click.option("--comment", "comment_id", type=int, help="This comment's boxes.")
@json_option
@click.pass_context
def checklists(ctx, item_id, comment_id, as_json):
    """Checkboxes of texts (to-dos' notes, messages, docs, files, check-in
    answers); without a command those of --item, numbered from 0, and the
    text's version"""
    if ctx.invoked_subcommand is not None:
        return None
    need(item_id, "--item")
    params = {"comment_id": comment_id} if comment_id else {}
    data = request("GET", f"items/{item_id}/checklist/", params=params)
    if as_json:
        return echo_json(data)
    for box in data["boxes"]:
        click.echo(f"{box['index']} [{'x' if box['checked'] else ' '}] {box['text']}")
    click.echo(f"Version: {data['version']}")
    return None


@checklists.command("tick")
@click.argument("item_id", metavar="ITEM", type=int)
@click.argument("index", type=int)
@click.option("--uncheck", is_flag=True, help="Untick it instead.")
@click.option("--comment", "comment_id", type=int, help="A box of this comment.")
@click.option(
    "--version",
    help="The version listed with the boxes: refused if the text changed"
    " since (default: the text as it is now).",
)
@json_option
def checklists_tick(item_id, index, uncheck, comment_id, version, as_json):
    """Tick box INDEX (from `biwak checklists --item ITEM`) of ITEM's text
    or of a comment, without editing the rest: an edit like any other"""
    if version is None:
        params = {"comment_id": comment_id} if comment_id else {}
        version = request("GET", f"items/{item_id}/checklist/", params=params)[
            "version"
        ]
    data = request(
        "POST",
        f"items/{item_id}/tick/",
        json={
            "index": index,
            "checked": not uncheck,
            "version": version,
            "comment_id": comment_id,
        },
    )
    if as_json:
        return echo_json(data)
    done = "Unticked" if uncheck else "Ticked"
    click.echo(
        f"{done} {index} of #{item_id}: {data['checklist_done']} of"
        f" {data['checklist_total']} done."
    )
    return None


@cli.group(invoke_without_command=True)
@click.option("--item", "item_id", type=int, help="The item's ID.")
@json_option
@click.pass_context
def comments(ctx, item_id, as_json):
    """Comments; without a command those of --item, oldest first. Comment
    on any item, edit and delete your own."""
    if ctx.invoked_subcommand is not None:
        return None
    need(item_id, "--item")
    data = paginate(f"items/{item_id}/comments/")
    if as_json:
        return echo_json(data)
    if data and clients(data[0]):
        click.echo(clients(data[0]))
    echo_comments(data, show_reactions)
    return None


@comments.command("create")
@click.option("--item", "item_id", type=int, required=True, help="The item's ID.")
@click.argument("text", required=False)
@attach_option
@json_option
def comment_create(item_id, text, attach, as_json):
    """Comment on --item (a to-do, message, doc, file or check-in answer);
    TEXT (Markdown) or standard input"""
    if text is None:
        text = click.get_text_stream("stdin").read()
    item = request("GET", f"items/{item_id}/")
    warn_clients(item["visible_to_clients"], "Clients can see this comment.")
    text = with_attachments(item["project_id"], text, attach)
    data = request("POST", f"items/{item_id}/comments/", json={"content": text})
    if as_json:
        return echo_json(data)
    click.echo(f"Commented on #{item_id}.")
    return None


@comments.command("update")
@click.argument("comment_id", metavar="COMMENT", type=int)
@click.argument("text", required=False)
@click.option(
    "--version",
    help="The comment's version as you read it (`version` in --json):"
    " refused if it changed since, a box ticked (default: not checked).",
)
@json_option
def comment_update(comment_id, text, version, as_json):
    """Edit your COMMENT: its new TEXT (Markdown) or standard input. It
    shows "edited"; only people it newly mentions are told."""
    if text is None:
        text = click.get_text_stream("stdin").read()
    data = request(
        "PATCH",
        f"comments/{comment_id}/",
        json={"content": text, "base_version": version},
    )
    if as_json:
        return echo_json(data)
    click.echo(f"Edited comment {comment_id}.")
    return None


@comments.command("delete")
@click.argument("comment_id", metavar="COMMENT", type=int)
@json_option
def comment_delete(comment_id, as_json):
    """Delete your COMMENT: its text, reactions and attached files go, it
    stays as "Deleted comment" with its author and date"""
    data = request("DELETE", f"comments/{comment_id}/")
    if as_json:
        return echo_json(data)
    click.echo(f"Deleted comment {comment_id}.")
    return None


@cli.group()
def reactions():
    """Reactions on to-dos, comments and to-dos getting completed"""


@reactions.command("create")
@click.argument("todo_id", metavar="TODO", type=int)
@click.argument("content")
@click.option(
    "--comment", "comment_id", type=int, help="React to this comment ID instead."
)
@click.option(
    "--event",
    "event_id",
    type=int,
    help=(
        "React to the to-do getting completed instead: the ID of its"
        " 'completed' event (biwak feed --action completed --json)."
    ),
)
@json_option
def reactions_create(todo_id, content, comment_id, event_id, as_json):
    """React to TODO (or a comment, or its completing) with CONTENT: an
    emoji or at most 40 characters. The same again removes your reaction."""
    if comment_id and event_id:
        raise click.UsageError("--comment or --event, not both.")
    if comment_id:
        path, where = f"comments/{comment_id}/reactions/", f" on comment {comment_id}"
    elif event_id:
        path = f"events/{event_id}/reactions/"
        where = f" on completing #{todo_id}"
    else:
        path, where = f"items/{todo_id}/reactions/", f" on #{todo_id}"
    # As the API stores it (``clean_content()``), to compare it (found
    # 2026-12-21, verification round 38: "nice  work" was never removed)
    content = " ".join(content.split())
    mine = any(r["mine"] and r["content"] == content for r in request("GET", path))
    method = "DELETE" if mine else "POST"
    reactions = request(method, path, json={"content": content})
    if as_json:
        return echo_json(reactions)
    click.echo(f"{'Removed your' if mine else 'Reacted with'} {content}{where}.")
    return None
