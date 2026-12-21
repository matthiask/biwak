"""Integrations, the accounts of tools, and their tokens (admins,
specs/integrations.md)"""

import os

import click

from biwak_cli.core import (
    cli,
    console,
    echo_json,
    echo_linked,
    json_option,
    link,
    name,
    request,
    table,
    terminate,
    when,
)


def token_line(token):
    used = token["last_used_on"] or "never used"
    by = f" by {name(token['created_by'])}" if token.get("created_by") else ""
    return (
        f"{token['title']} ({token['id']}, {token['access']}, made"
        f" {when(token['created_at'], date=True)}{by}, last used: {used})"
    )


def show_integration(data):
    inactive = ", inactive" if not data["is_active"] else ""
    echo_linked(link(data["name"], data.get("url")), f" ({data['id']}{inactive})")
    projects = ", ".join(f"{p['name']} ({p['id']})" for p in data["projects"])
    click.echo(f"  Projects: {projects or 'none'}")
    for token in data["tokens"]:
        click.echo(f"  Token: {token_line(token)}")


@cli.group(invoke_without_command=True)
@click.option("--inactive", is_flag=True, help="The deactivated ones.")
@json_option
@click.pass_context
def integrations(ctx, inactive, as_json):
    """Integrations, the accounts of tools working with Biwak unattended
    (admins): without a command, the active ones. Their tokens are `biwak
    integration-tokens`; add one to a project with `biwak members add`."""
    if ctx.invoked_subcommand is not None:
        return None
    data = request("GET", "integrations/", params={"inactive": inactive})
    if as_json:
        return echo_json(data)
    t = table("ID", "Integration", "Projects", "Tokens")
    for integration in data:
        t.add_row(
            str(integration["id"]),
            link(integration["name"], integration.get("url")),
            ", ".join(p["name"] for p in integration["projects"]),
            str(len(integration["tokens"])),
        )
    console.print(t)
    return None


@integrations.command("show")
@click.argument("integration", type=int)
@json_option
def integrations_show(integration, as_json):
    """The integration with ID INTEGRATION, its projects and tokens"""
    data = request("GET", f"integrations/{integration}/")
    if as_json:
        return echo_json(data)
    show_integration(data)
    return None


@integrations.command("create")
@click.argument("name")
@json_option
def integrations_create(name, as_json):
    """Add an integration named NAME (e.g. "Newsletter outreach"); it can't
    sign in, make a token with `biwak integration-tokens create`"""
    data = request("POST", "integrations/", json={"name": name})
    if as_json:
        return echo_json(data)
    click.echo("Created: ", nl=False)
    show_integration(data)
    return None


@integrations.command("update")
@click.argument("integration", type=int)
@click.option("--name", required=True, help="The new name.")
@json_option
def integrations_update(integration, name, as_json):
    """Rename the integration with ID INTEGRATION"""
    data = request("PATCH", f"integrations/{integration}/", json={"name": name})
    if as_json:
        return echo_json(data)
    show_integration(data)
    return None


@integrations.command("image")
@click.argument("integration", type=int)
@click.argument("path", required=False, type=click.Path(exists=True, dir_okay=False))
@click.option("--remove", is_flag=True, help="Back to the plug.")
@json_option
def integrations_image(integration, path, remove, as_json):
    """Set the image of the integration with ID INTEGRATION to the JPEG, PNG
    or WebP at PATH (at most 5 MB), or remove it"""
    if remove == bool(path):
        terminate("Give a file, or --remove.")
    if remove:
        data = request("DELETE", f"integrations/{integration}/image/")
    else:
        with click.open_file(path, "rb") as file:
            data = request(
                "PUT",
                f"integrations/{integration}/image/",
                files={"image": (os.path.basename(path), file)},
            )
    if as_json:
        return echo_json(data)
    show_integration(data)
    return None


@integrations.command("deactivate")
@click.argument("integration", type=int)
@json_option
def integrations_deactivate(integration, as_json):
    """Deactivate the integration with ID INTEGRATION: its tokens are revoked"""
    data = request("POST", f"integrations/{integration}/deactivate/")
    if as_json:
        return echo_json(data)
    click.echo(f"Deactivated {data['name']}, its tokens revoked.")
    return None


@integrations.command("activate")
@click.argument("integration", type=int)
@json_option
def integrations_activate(integration, as_json):
    """Activate the integration with ID INTEGRATION again (no token comes
    back: make a new one)"""
    data = request("POST", f"integrations/{integration}/activate/")
    if as_json:
        return echo_json(data)
    click.echo(f"Activated {data['name']}.")
    return None


@cli.group("integration-tokens", invoke_without_command=True)
@click.option("--integration", type=int, help="The integration's ID.")
@json_option
@click.pass_context
def integration_tokens(ctx, integration, as_json):
    """The API tokens of an integration (admins): without a command, those
    of --integration. They never expire; the admins get a mail when one
    wasn't used for 30 days."""
    if ctx.invoked_subcommand is not None:
        return None
    if integration is None:
        raise click.UsageError("Missing option '--integration'.")
    data = request("GET", f"integrations/{integration}/tokens/")
    if as_json:
        return echo_json(data)
    t = table("ID", "Title", "Access", "Made", "By", "Last used")
    for token in data:
        t.add_row(
            str(token["id"]),
            token["title"],
            token["access"],
            when(token["created_at"], date=True),
            name(token["created_by"]) if token.get("created_by") else "",
            token["last_used_on"] or "never",
        )
    console.print(t)
    return None


@integration_tokens.command("create")
@click.argument("integration", type=int)
@click.argument("title")
@click.option(
    "--access",
    type=click.Choice(["read", "write"]),
    required=True,
    help="Read only, or read and write.",
)
@json_option
def integration_tokens_create(integration, title, access, as_json):
    """Make a token for the integration with ID INTEGRATION; prints its
    secret, which is shown only now"""
    data = request(
        "POST",
        f"integrations/{integration}/tokens/",
        json={"title": title, "access": access},
    )
    if as_json:
        return echo_json(data)
    click.echo(f"Created: {token_line(data)}")
    click.echo("The token, shown only now:", err=True)
    click.echo(data["secret"])
    return None


@integration_tokens.command("delete")
@click.argument("token", type=int)
@json_option
def integration_tokens_delete(token, as_json):
    """Revoke the token with ID TOKEN: whatever uses it is refused"""
    # Deactivated integrations have no tokens: the active ones' are all
    found = [
        integration["id"]
        for integration in request("GET", "integrations/")
        if any(t["id"] == token for t in integration["tokens"])
    ]
    if not found:
        terminate(f"No integration has the token {token}.")
    data = request("DELETE", f"integrations/{found[0]}/tokens/{token}/")
    if as_json:
        return echo_json(data)
    click.echo(f"Revoked: {data['title']}")
    return None
