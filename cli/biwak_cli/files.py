"""Files, folders and docs, and what works on any item (moving, the history)"""

import os

import click

from biwak_cli.core import (
    PALETTE,
    VISIBLE,
    add,
    add_value,
    also_option,
    attach_option,
    cli,
    client_marker,
    clients,
    console,
    download,
    echo_comments,
    echo_json,
    echo_linked,
    json_option,
    link,
    name,
    names,
    need,
    paginate,
    people_ids,
    request,
    table,
    terminate,
    title_of,
    visible_option,
    warn_clients,
    when,
    with_attachments,
)


@cli.group(invoke_without_command=True)
@click.option("--project", type=int, help="The project's ID.")
@click.option("--folder", type=int, help="This folder's contents.")
@json_option
@click.pass_context
def files(ctx, project, folder, as_json):
    """Files; without a command the docs and files of --project's root, or
    of --folder. Upload, replace and download files."""
    if ctx.invoked_subcommand is not None:
        return None
    need(project, "--project")
    data = request(
        "GET",
        f"projects/{project}/files/",
        params={"folder_id": folder} if folder else None,
    )
    if as_json:
        return echo_json(data)
    if data["breadcrumbs"]:
        click.echo("/ " + " / ".join(title_of(c) for c in data["breadcrumbs"]))
    click.echo(f"Order: {data['ordering']}")
    t = table("ID", "Kind", "Name", "Size", "")
    for entry in data["entries"]:
        t.add_row(
            str(entry["id"]),
            entry["kind"],
            link(title_of(entry), entry.get("url")),
            f"{entry['size']:,} B" if entry["size"] is not None else "",
            clients(entry),
        )
    console.print(t)
    return None


@cli.group()
def folders():
    """Create, change and order folders, move docs and files into them"""


@folders.command("create")
@click.argument("project", type=int)
@click.argument("title")
@click.option("--folder", "parent", type=int, help="Inside this folder.")
@visible_option
@click.option(
    "--color",
    type=click.Choice([*PALETTE, "none"]),
    help="The folder's color; without, it has none.",
)
@json_option
def folder_new(project, title, parent, visible, color, as_json):
    """Create a folder titled TITLE in PROJECT"""
    body = {"title": title, "parent_id": parent, "visible_to_clients": visible}
    if color not in (None, "none"):
        body["color"] = color
    data = request("POST", f"projects/{project}/folders/", json=body, options=VISIBLE)
    if as_json:
        return echo_json(data)
    click.echo(f"Created #{data['id']}: {data['url']}")
    return None


@folders.command("move")
@click.argument("item", type=int)
@click.argument("folder", type=int, required=False)
@click.option(
    "--show-to-clients",
    is_flag=True,
    help="Into a folder clients see: move an internal ITEM although clients"
    " will see it, what's in it and the comments.",
)
@json_option
def folder_move(item, folder, show_to_clients, as_json):
    """Move a folder, doc or file ITEM into FOLDER, or to the root. An
    internal one into a folder clients see: the error says what clients
    will see, --show-to-clients moves anyway."""
    data = request(
        "POST",
        f"items/{item}/move/",
        json={"parent_id": folder, "show_to_clients": show_to_clients},
        options={"show_to_clients": add("--show-to-clients")},
    )
    if as_json:
        return echo_json(data)
    click.echo(f"Moved #{item}.{client_marker(data)}")
    return None


@cli.group()
def items():
    """What works on any kind of item"""


@items.command("move")
@click.argument("item", type=int)
@click.option("--to", "project", type=int, required=True, help="The project's ID.")
@click.option(
    "--confirm",
    "confirm",
    metavar="KEY",
    default="",
    help="Move it although people are added or dropped or clients there will"
    " see it, as the command said without it (the KEY it names); refused"
    " when that changed since.",
)
@json_option
def items_move(item, project, confirm, as_json):
    """Move the list, message, check-in, folder, doc or file ITEM at the
    top of its project to the top of another project, with everything in
    it.
    Assignees and subscribers who aren't members there are dropped
    (staff)."""
    data = request(
        "POST",
        f"items/{item}/move/",
        json={"project_id": project, "confirm": confirm},
        options={"confirm": add_value("--confirm")},
    )
    if as_json:
        return echo_json(data)
    shown = client_marker(data)
    click.echo(f"Moved #{item} to project {data['project_id']}.{shown}")
    return None


@items.command("trash")
@click.argument("item", type=int)
@json_option
def items_trash(item, as_json):
    """Move ITEM (with what's in it) to the trash, for 30 days; clients
    only what they created"""
    data = request("DELETE", f"items/{item}/")
    if as_json:
        return echo_json(data)
    click.echo(f"Moved #{data['id']} {title_of(data)} to the trash.")
    return None


@items.command("restore")
@click.argument("item", type=int)
@click.option(
    "--show-to-clients",
    is_flag=True,
    help="Restore it although clients will see what they didn't see before.",
)
@json_option
def items_restore(item, show_to_clients, as_json):
    """Restore ITEM from the trash (staff). Into a place clients see, what
    they didn't see when it was trashed: the error says what,
    --show-to-clients restores it anyway."""
    data = request(
        "POST",
        f"items/{item}/restore/",
        json={"show_to_clients": show_to_clients},
        options={"show_to_clients": add("--show-to-clients", "restore it")},
    )
    if as_json:
        return echo_json(data)
    shown = client_marker(data)
    click.echo(f"Restored #{data['id']} {title_of(data)}.{shown}")
    return None


@cli.command("trash")
@click.option("--project", type=int, help="The project's ID.")
@json_option
def trash(project, as_json):
    """What's in --project's trash, kept for 30 days (staff); `biwak items
    restore ITEM` brings it back. What went with its list or folder isn't
    listed, it comes back with it."""
    need(project, "--project")
    data = request("GET", f"projects/{project}/trash/")
    if as_json:
        return echo_json(data)
    if not data:
        click.echo("The trash is empty.")
        return None
    t = table("ID", "Kind", "Title", "Created by", "")
    for item in data:
        t.add_row(
            str(item["id"]),
            item["kind"],
            link(title_of(item), item["url"]),
            name(item["creator"], short=True),
            clients(item),
        )
    console.print(t)
    return None


@items.command("history")
@click.argument("item", type=int)
@json_option
def items_history(item, as_json):
    """Who changed what of ITEM, newest first, from the audit log: old and
    new values, texts as the changed lines (staff)"""
    data = request("GET", f"items/{item}/history/")
    if as_json:
        return echo_json(data)
    if not data:
        click.echo("Nothing recorded yet.")
    for index, change in enumerate(data):
        person = change["person"]
        who = name(person, short=True) if person else change["person_name"]
        if index:
            click.echo()
        click.echo(f"{when(change['when'])} · {who}")
        if change["diff"]:
            click.echo(f"  {change['label']}:")
            for line in change["diff"]:
                op = line["op"]
                click.echo("    …" if op == "…" else f"    {op} {line['text']}")
        elif change["kind"] == "changed":
            old, new = change["old"] or "(none)", change["new"] or "(none)"
            click.echo(f"  {change['label']}: {old} → {new}")
        elif change["new"]:
            click.echo(f"  {change['label']}: {change['new']}")
        else:
            click.echo(f"  {change['label']}")
    return None


def switch(item, *, visible, show_to_clients=False):
    """The item's visibility switch (staff), as "Show to clients…" and
    "Hide from clients" in its "More" menu; showing asks first as there"""
    return request(
        "PUT",
        f"items/{item}/visibility/",
        json={"visible_to_clients": visible, "show_to_clients": show_to_clients},
        options={"show_to_clients": add("--show-to-clients", "show it")},
    )


@items.command("show-to-clients")
@click.argument("item", type=int)
@click.option(
    "--show-to-clients",
    is_flag=True,
    help="Show an internal ITEM although clients will see it, what's in it"
    " and the comments.",
)
@json_option
def items_show(item, show_to_clients, as_json):
    """Show the list, message, folder, doc, file or check-in ITEM at the top
    of its project to clients, with everything in it and the comments. An
    internal one: the error says what clients will see, --show-to-clients
    shows it."""
    data = switch(item, visible=True, show_to_clients=show_to_clients)
    if as_json:
        return echo_json(data)
    click.echo(f"#{data['id']} {title_of(data)} is visible to clients. [clients]")
    return None


@items.command("hide-from-clients")
@click.argument("item", type=int)
@json_option
def items_hide(item, as_json):
    """Make ITEM internal again, with everything in it"""
    data = switch(item, visible=False)
    if as_json:
        return echo_json(data)
    click.echo(f"#{data['id']} {title_of(data)} is internal.")
    return None


@folders.command("update")
@click.argument("folder_id", metavar="FOLDER", type=int)
@click.option("--title", help="The new name.")
@click.option(
    "--color",
    type=click.Choice([*PALETTE, "none"]),
    help="A name of the palette, or 'none'.",
)
@json_option
def folder_update(folder_id, title, color, as_json):
    """Rename FOLDER or give it a color"""
    body = {}
    if title is not None:
        body["title"] = title
    if color is not None:
        body["color"] = "" if color == "none" else color
    if not body:
        raise click.UsageError("Give --title or --color.")
    data = request("PATCH", f"folders/{folder_id}/", json=body)
    if as_json:
        return echo_json(data)
    click.echo(
        f"#{folder_id}: {title_of(data['folder'])}, {data['color_name'] or 'no color'}"
    )
    return None


ORDERINGS = ["alphabetical", "reverse", "newest", "oldest"]


@folders.command("order")
@click.argument("project", type=int)
@click.argument("ordering", type=click.Choice(ORDERINGS))
@click.option("--folder", "folder_id", type=int, help="This folder's contents.")
@json_option
def folder_order(project, ordering, folder_id, as_json):
    """Order the docs and files of PROJECT's top level, or of a folder, for
    everybody; folders come first (staff)"""
    if folder_id:
        data = request("PATCH", f"folders/{folder_id}/", json={"ordering": ordering})
    else:
        data = request(
            "PATCH", f"projects/{project}/files/", json={"ordering": ordering}
        )
    if as_json:
        return echo_json(data)
    click.echo(f"Order: {data['ordering']}")
    return None


@files.command("upload")
@click.argument("project", type=int)
@click.argument("path", type=click.Path(exists=True, dir_okay=False))
@click.option("--folder", "parent", type=int, help="Into this folder.")
@click.option("--description", default="", help="Markdown.")
@also_option
@visible_option
@json_option
def file_upload(project, path, parent, description, also, visible, as_json):
    """Upload the file at PATH to PROJECT's root or a folder"""
    with click.open_file(path, "rb") as file:
        data = request(
            "POST",
            f"projects/{project}/files/",
            files={"file": (os.path.basename(path), file)},
            data={
                "description": description,
                "visible_to_clients": "true" if visible else "false",
                "also": ",".join(map(str, people_ids(also))),
                **({"parent_id": parent} if parent else {}),
            },
            options=VISIBLE,
        )
    warn_clients(visible, "Clients can see this file.")
    if as_json:
        return echo_json(data)
    click.echo(f"Uploaded #{data['id']} {data['name']}: {data['url']}")
    return None


@files.command("replace")
@click.argument("file_id", metavar="FILE", type=int)
@click.argument("path", type=click.Path(exists=True, dir_okay=False))
@json_option
def file_replace(file_id, path, as_json):
    """Upload the file at PATH as a new version of FILE"""
    with click.open_file(path, "rb") as file:
        data = request(
            "POST",
            f"files/{file_id}/versions/",
            files={"file": (os.path.basename(path), file)},
        )
    if as_json:
        return echo_json(data)
    click.echo(f"Replaced #{file_id}: {len(data['versions'])} versions.")
    return None


@files.command("move")
@click.argument("item_ids", metavar="ITEM...", type=int, nargs=-1, required=True)
@click.option("--project", type=int, required=True, help="The items' project.")
@click.option("--folder", type=int, help="Into this folder (default: the top).")
@click.option(
    "--show-to-clients",
    is_flag=True,
    help="Into a folder clients see: move internal ones although clients"
    " will see them, what's in them and the comments.",
)
@json_option
def files_move(item_ids, project, folder, show_to_clients, as_json):
    """Move several folders, docs and files of PROJECT into a folder or to
    the top, as the files page's selection: all or nothing"""
    data = request(
        "POST",
        f"projects/{project}/files/move/",
        json={
            "ids": list(item_ids),
            "parent_id": folder,
            "show_to_clients": show_to_clients,
        },
        options={"show_to_clients": add("--show-to-clients")},
    )
    if as_json:
        return echo_json(data)
    for item in data:
        marker = client_marker(item)
        click.echo(f"Moved #{item['id']} {title_of(item)}.{marker}")
    return None


@files.command("trash")
@click.argument("item_ids", metavar="ITEM...", type=int, nargs=-1, required=True)
@click.option("--project", type=int, required=True, help="The items' project.")
@json_option
def files_trash(item_ids, project, as_json):
    """Move several folders, docs and files of PROJECT to the trash (what's
    in a folder follows it): all or nothing"""
    data = request(
        "POST", f"projects/{project}/files/trash/", json={"ids": list(item_ids)}
    )
    if as_json:
        return echo_json(data)
    click.echo(f"Moved {len(data)} to the trash.")
    return None


@files.command("download")
@click.argument("file_id", metavar="FILE", type=int)
@click.option(
    "--output",
    "-o",
    type=click.Path(dir_okay=False, writable=True),
    help="Save as; the file's name by default.",
)
@click.option("--version", type=int, help="An older version's ID (staff).")
@click.option("--force", is_flag=True, help="Overwrite a file of the same name.")
def file_download(file_id, output, version, force):
    """Download FILE, the current version unless --version says otherwise;
    a file of the same name is kept unless --force"""
    data = request("GET", f"files/{file_id}/")
    chosen = (
        next((v for v in data["versions"] if v["id"] == version), None)
        if version
        else data["versions"][0]
    )
    if chosen is None:
        terminate(f"File #{file_id} has no version #{version} for you.")
    target = output or chosen["name"]
    if not force and os.path.lexists(target):
        terminate(f"{target} already exists: --force overwrites it.")
    path = (
        f"files/{file_id}/download/"
        if chosen["is_current"]
        else f"files/{file_id}/versions/{chosen['id']}/download/"
    )
    download(path, target)
    click.echo(f"Saved {target} ({chosen['size']:,} B).")


@cli.group()
def docs():
    """Show, create and edit docs"""


@docs.command("show")
@click.argument("doc_id", metavar="DOC", type=int)
@click.option("--comments", is_flag=True, help="With the comments.")
@click.option("--version", type=int, help="An older version's ID (staff).")
@json_option
def doc_show(doc_id, comments, version, as_json):
    """Show DOC"""
    data = request("GET", f"docs/{doc_id}/")
    if version:
        old = request("GET", f"docs/{doc_id}/versions/{version}/")
        data |= {
            "title": old["title"],
            "shown_title": title_of(old),
            "content": old["content"],
            "version_id": version,
        }
    if comments:
        data["comments"] = paginate(f"items/{doc_id}/comments/")
    if as_json:
        return echo_json(data)
    marker = client_marker(data)
    echo_linked(f"#{data['id']} ", link(title_of(data), data.get("url")), marker)
    if data["read_only"]:
        click.echo("Read-only.")
    if data.get("ask_to_tell"):
        click.echo(
            "Nobody has heard of it yet: `biwak docs tell` tells those who"
            " want to hear, and others."
        )
    click.echo(f"URL: {data['url']}")
    if data["content"]:
        click.echo(f"\n{data['content']}")
    echo_comments(data.get("comments", []))
    return None


@docs.command("create")
@click.argument("project", type=int)
@click.argument("title")
@click.argument("text", required=False)
@click.option("--folder", "parent", type=int, help="Inside this folder.")
@also_option
@visible_option
@attach_option
@json_option
def doc_new(project, title, text, parent, also, visible, attach, as_json):
    """Create a doc titled TITLE in PROJECT; TEXT (Markdown) or standard input

    TITLE becomes the first line of the doc, a heading before TEXT.
    @Ada or @ada@example.org in TITLE mentions them, as in the text."""
    if text is None:
        text = click.get_text_stream("stdin").read()
    data = request(
        "POST",
        f"projects/{project}/docs/",
        json={
            "title": title,
            "content": with_attachments(project, text, attach),
            "parent_id": parent,
            "visible_to_clients": visible,
            "also": people_ids(also),
        },
        options=VISIBLE,
    )
    warn_clients(visible, "Clients can see this doc.")
    if as_json:
        return echo_json(data)
    click.echo(f"Created #{data['id']}: {data['url']}")
    return None


@docs.command("update")
@click.argument("doc_id", metavar="DOC", type=int)
@click.option(
    "--new-version", is_flag=True, help="Make a version now, not only after 10 minutes."
)
@json_option
def doc_edit(doc_id, new_version, as_json):
    """Edit DOC in $EDITOR and save when you quit

    The doc's title is the first line of its text: change the heading to
    rename it.

    People editing the doc in the browser meanwhile see your changes
    arrive; saving over a newer version somebody else made meanwhile is
    refused."""
    doc = request("GET", f"docs/{doc_id}/")
    if doc["read_only"]:
        raise click.ClickException("The doc is read-only.")
    warn_clients(doc["visible_to_clients"], "Clients can see this doc.")
    text = click.edit(doc["content"], extension=".md")
    unchanged = text is None or text == doc["content"]
    if unchanged and not new_version:
        click.echo("No changes.")
        return None
    changes = {"new_version": new_version}
    if not unchanged:
        changes |= {"content": text, "base_version": doc["version_id"]}
    # Without changes, --new-version keeps the newest version, as the
    # page's "Save as a version" does (verification round 5), sending
    # ``new_version`` alone: never refused (verification round 6)
    data = request("PATCH", f"docs/{doc_id}/", json=changes)
    if as_json:
        return echo_json(data)
    if unchanged:
        click.echo(f"Kept the newest version of #{doc_id}.")
    else:
        click.echo(f"Saved #{doc_id}.")
    return None


@docs.command("versions")
@click.argument("doc_id", metavar="DOC", type=int)
@json_option
def docs_versions(doc_id, as_json):
    """DOC's versions, newest first (staff)."""
    data = request("GET", f"docs/{doc_id}/versions/")
    if as_json:
        return echo_json(data)
    t = table("ID", "Title", "Started", "By", "")
    for version in data:
        t.add_row(
            str(version["id"]),
            title_of(version),
            when(version["created_at"]),
            name(version["created_by"], short=True),
            "current" if version["is_current"] else "",
        )
    console.print(t)
    return None


@docs.command("restore-version")
@click.argument("doc_id", metavar="DOC", type=int)
@click.argument("version_id", metavar="VERSION", type=int)
@json_option
def docs_restore_version(doc_id, version_id, as_json):
    """Restore VERSION of DOC: its text saved as a new version, exactly as
    it was (staff). What's typed in the doc and not saved yet is saved
    first, in the version before."""
    data = request("POST", f"docs/{doc_id}/versions/{version_id}/restore/")
    if as_json:
        return echo_json(data)
    shown = client_marker(data)
    click.echo(f"Restored version #{version_id} of #{doc_id} {title_of(data)}.{shown}")
    return None


@docs.command("tell")
@click.argument("doc_id", metavar="DOC", type=int)
@also_option
@click.option("--note", default="", help="One line sent with it.")
@json_option
def doc_tell(doc_id, also, note, as_json):
    """Answer "Tell people about it?" of DOC, which you began as a draft:
    asked once, those who want to hear are told, and --also (without it:
    nobody else)"""
    data = request(
        "POST",
        f"docs/{doc_id}/tell/",
        json={"also": people_ids(also), "note": note},
    )
    if as_json:
        return echo_json(data)
    click.echo(f"Told about #{doc_id}.")
    if left_out := data.get("left_out"):
        click.echo(f"Not told, they can't see it anymore: {names(left_out)}.")
    return None


@docs.command("read-only")
@click.argument("doc_id", metavar="DOC", type=int)
@click.option("--off", is_flag=True, help="Make it editable again.")
@json_option
def doc_read_only(doc_id, off, as_json):
    """Make DOC read-only for everybody, or editable again (staff)"""
    data = request("PATCH", f"docs/{doc_id}/", json={"read_only": not off})
    if as_json:
        return echo_json(data)
    click.echo(f"#{doc_id} is {'read-only' if data['read_only'] else 'editable'}.")
    return None
