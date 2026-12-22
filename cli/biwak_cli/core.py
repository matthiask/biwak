"""Configuration, logging in, talking to the API and what the commands
share"""

import datetime as dt
import json
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
import tomllib
import webbrowser
from functools import cache
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib.metadata import version
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import click
import requests
import tomli_w
from rich.console import Console
from rich.style import Style
from rich.table import Table
from rich.text import Text


CONFIG = Path.home() / ".config" / "biwak.toml"
LOGIN_TIMEOUT = 300


def _version():
    """The checkout's version for editable installs"""
    pyproject = Path(__file__).parent.parent / "pyproject.toml"
    if pyproject.exists():
        return tomllib.loads(pyproject.read_text())["project"]["version"]
    return version("biwak-cli")


VERSION = _version()


def terminate(msg):
    click.echo(msg, file=sys.stderr)
    sys.exit(1)


def base_url(url):
    """Scheme and host; URLs may be pasted from the browser"""
    if not url:
        return url
    if "://" not in url:
        url = f"https://{url}"
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc.lower()}"


def read_config():
    return tomllib.loads(CONFIG.read_text()) if CONFIG.exists() else {}


def write_config(config):
    """Readable by the owner only (mkstemp), replaced in one go"""
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    fd, path = tempfile.mkstemp(dir=CONFIG.parent, prefix=f".{CONFIG.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(tomli_w.dumps({k: v for k, v in config.items() if v}))
        os.replace(path, CONFIG)
    except BaseException:
        Path(path).unlink(missing_ok=True)
        raise


def current():
    """URL and token: the environment first, then the stored login"""
    config = read_config()
    url = base_url(os.environ.get("BIWAK_URL") or config.get("url"))
    token = os.environ.get("BIWAK_TOKEN") or config.get("token")
    if not url or not token:
        terminate("Not logged in. Run `biwak login URL --read` or `--write`.")
    return url, token


def browser_login(url, access):
    """Biwak posts a new token to a server on a local port; the state
    protects against tokens posted by others"""
    state = secrets.token_urlsafe(24)
    result = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("content-length", 0))
            data = parse_qs(self.rfile.read(length).decode())
            if data.get("state") != [state] or not data.get("token"):
                self.send_error(400)
                return
            result["token"] = data["token"][0]
            body = b"biwak is authorized. You can close this window."
            self.send_response(200)
            self.send_header("content-type", "text/plain; charset=utf-8")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.timeout = 1
    login_url = (
        urljoin(url, "/accounts/cli-login/")
        + "?"
        + urlencode({
            "port": server.server_address[1],
            "state": state,
            "name": socket.gethostname(),
            "access": access,
        })
    )
    click.echo(f"Authorize biwak in your browser: {login_url}", err=True)
    threading.Thread(target=webbrowser.open, args=[login_url], daemon=True).start()
    deadline = time.monotonic() + LOGIN_TIMEOUT
    with server:
        while "token" not in result and time.monotonic() < deadline:
            server.handle_request()
    if "token" not in result:
        terminate("Timed out waiting for the browser.")
    save_login(url, result["token"], access)
    return result["token"]


def save_login(url, token, access=None):
    write_config({"url": url, "token": token, "access": access})
    click.echo(f"Saved {CONFIG}", err=True)


def _parse_version(value):
    try:
        return tuple(int(part) for part in value.split("."))
    except ValueError:
        return ()


@cache
def _check_version(latest, upgrade):
    """Once per run: a newer CLI exists, or the server is older"""
    if not latest:
        return
    if _parse_version(latest) > _parse_version(VERSION):
        click.secho(
            f"biwak {latest} is available (you have {VERSION}): {upgrade}",
            fg="yellow",
            err=True,
        )
    elif _parse_version(latest) < _parse_version(VERSION):
        click.secho(
            f"This Biwak is older than your biwak ({latest} < {VERSION}),"
            " some commands may fail until it's updated.",
            fg="yellow",
            err=True,
        )


def _send(method, url, path, token, **kwargs):
    try:
        return requests.request(
            method,
            urljoin(url, f"/api/v1/{path}"),
            headers={"authorization": f"Bearer {token}", "x-biwak-cli": VERSION},
            **{"timeout": 30} | kwargs,
        )
    except requests.RequestException as exc:
        terminate(str(exc))


def add(option, to="move"):
    """How to go ahead anyway, for ``request(options=)``"""
    return f"Add {option} to {to} anyway."


def add_value(option, to="move"):
    """How to go ahead anyway with the value the API asks for (a merge's
    plan key), for ``request(options=)``"""
    return lambda value: f"Add {option} {value} to {to}."


def _instruction(instruction, value):
    return instruction(value) if callable(instruction) else instruction


def leave_out(option):
    """What not to send, for ``request(options=)``"""
    return f"Leave out {option}."


# A project without clients refuses what's visible to clients
VISIBLE = {"visible_to_clients": leave_out("--visible")}
CLIENTS = {"visible_to_clients": leave_out("--clients")}


def _names(fields):
    """The running command's options and arguments by the API's fields:
    a parameter's name (``time_of_day`` is ``--time``), also without
    ``_id`` or ``_on`` (``due_on`` is ``--due``), ``fields`` where the
    command calls it something else (``{"content": "TEXT"}``)"""
    names = {}
    context = click.get_current_context(silent=True)
    for param in context.command.params if context else []:
        if isinstance(param, click.Option):
            names[param.name] = max(param.opts, key=len)
        else:
            names[param.name] = param.human_readable_name
    for name, shown in list(names.items()):
        for suffix in ("_id", "_on"):
            names.setdefault(f"{name}{suffix}", shown)
    return names | (fields or {})


def _invalid(error, names):
    """One of the 422's errors: what the command calls the field, and why"""
    loc = [str(part) for part in error["loc"]]
    # body and form: the location, the view's parameter, the field
    path = loc[2:] if loc[:1] in (["body"], ["form"]) else loc[1:]
    # The whole path, without a list's indexes (``people.email``), the field
    keys = [".".join(path), ".".join(p for p in path if not p.isdecimal()), *path[:1]]
    field = next((names[key] for key in keys if key in names), ".".join(path))
    return f"{field}: {error['msg']}".lstrip(": ")


def _renewing(method, path, **kwargs):
    """The answer, sent again with a token renewed through the browser
    (the same access, in a terminal) when the token expired"""
    url, token = current()
    response = _send(method, url, path, token, **kwargs)
    access = read_config().get("access")
    if response.status_code == 401 and access and sys.stdin.isatty():
        click.secho("Your access has expired.", fg="yellow", err=True)
        token = browser_login(url, access)
        # The files were read to their end by the first try
        for _name, file in (kwargs.get("files") or {}).values():
            file.seek(0)
        response = _send(method, url, path, token, **kwargs)
    return response


def peek(path):
    """The API's JSON for a ``GET`` of ``path``, or ``None`` when it refuses
    (nothing said): what's there before a change that names the refusal
    itself. An expired token is renewed as ``request()`` does (found
    2026-11-29, verification round 9: the 401 read as a refusal)."""
    response = _renewing("GET", path)
    _remember_client(response.headers.get("x-biwak-client"))
    return response.json() if response.ok else None


def request(method, path, *, options=None, fields=None, **kwargs):
    """The API's JSON (``None`` for an answer without content), or terminate
    with its error. An expired token is replaced through the browser with
    the same access, in a terminal. ``options`` maps the fields an error
    asks to send (its ``send``) to the command's own instruction (``add()``,
    ``leave_out()``, ``add_value()`` naming the value asked for), said instead of the API's (decided 2026-11-28 by the
    user, verification round 2). What the schema refuses (422) names the
    command's options and arguments (``_names()``, ``fields`` where it
    calls them something else; decided 2026-11-28 by the user,
    verification round 3)."""
    response = _renewing(method, path, **kwargs)
    _remember_client(response.headers.get("x-biwak-client"))
    _check_version(
        response.headers.get("x-biwak-cli-latest"),
        response.headers.get("x-biwak-cli-upgrade"),
    )
    _remember_zone(response.headers.get("x-biwak-time-zone"))
    if response.status_code == 401:
        terminate("Not authorized (anymore). Run `biwak login` again.")
    if response.status_code == 422:
        names = _names(fields)
        terminate("\n".join(_invalid(e, names) for e in response.json()["detail"]))
    if not response.ok:
        try:
            error = response.json()
        except ValueError:
            error = {}
        detail = error.get("detail") if isinstance(error, dict) else None
        send = error.get("send") if isinstance(error, dict) else None
        if send and options and all(s["field"] in options for s in send):
            detail = " ".join(
                f"{s['reason']} {_instruction(options[s['field']], s['value'])}"
                for s in send
            )
        terminate(
            f"{response.status_code}: {detail or ' '.join(response.text.split())[:200]}"
        )
    if response.status_code == 204:
        return None
    return response.json()


# The installation's time zone, as the last answer named it
_zone = None


def _remember_zone(name):
    global _zone  # ruff: ignore[global-statement]
    if name and (_zone is None or _zone.key != name):
        try:
            _zone = ZoneInfo(name)
        except ZoneInfoNotFoundError, ValueError:
            _zone = None


def when(value, *, date=False):
    """An API timestamp (ISO 8601 with its offset, UTC) as "YYYY-MM-DD
    HH:MM" (or the date alone) in the installation's time zone, which the
    API names (``X-Biwak-Time-Zone``): the pages show times there, and so
    do the CLI's times of day (check-ins, working hours) and dates. The
    machine's zone where the server didn't say or the zone is unknown
    here. Decided 2026-11-28 by the user, verification round 2 (the CLI
    cut the UTC timestamps)."""
    if not value:
        return ""
    moment = dt.datetime.fromisoformat(value)
    moment = moment.astimezone(_zone) if _zone else moment.astimezone()
    return moment.strftime("%Y-%m-%d" if date else "%Y-%m-%d %H:%M")


def echo_comments(comments, reactions=None):
    """Comments as ``show --comments`` and ``comments --item`` print them:
    who wrote it when (with "edited" and its ID, for ``comments update``),
    then the text, or "(deleted)" (GitHub issue #12); ``reactions`` shows
    a comment's reactions"""
    for comment in comments:
        edited = ", edited" if comment.get("edited_at") else ""
        click.echo(
            f"\n{name(comment['author'])}, {when(comment['created_at'])}{edited}"
            f" (comment {comment['id']}):"
        )
        click.echo("(deleted)" if comment.get("deleted") else comment["content"])
        if reactions and comment.get("reactions"):
            click.echo(f"Reactions: {reactions(comment['reactions'])}")


# The API's largest page (biwak/api_conventions.py)
MAX_PAGE_SIZE = 200


def paginate(path, params=None, *, limit=None):
    """The results of a list with cursor pagination, following ``next``
    page by page: all of them, or the first ``limit``"""
    params = dict(params or {})
    params["page_size"] = min(limit or MAX_PAGE_SIZE, MAX_PAGE_SIZE)
    results = []
    while limit is None or len(results) < limit:
        data = request("GET", path, params=params)
        results += data["results"]
        if not data["next"]:
            break
        # "next" is the URL of the next page, with all it was read with
        # (the board's order, decided 2026-12-09)
        params = parse_qs(urlsplit(data["next"]).query, keep_blank_values=True)
    return results[:limit]


def download(path, target):
    """Saves the API's file download (``path``, following the redirect to
    a presigned URL with a bucket) to ``target``"""
    url, token = current()
    response = _send("GET", url, path, token, stream=True, timeout=300)
    _check_version(
        response.headers.get("x-biwak-cli-latest"),
        response.headers.get("x-biwak-cli-upgrade"),
    )
    if not response.ok:
        terminate(f"{response.status_code}: couldn't download the file.")
    with open(target, "wb") as file:
        file.writelines(response.iter_content(64 * 1024))


def echo_json(data):
    click.echo(json.dumps(data, indent=2, ensure_ascii=False))


@click.group()
@click.version_option(VERSION, prog_name="biwak")
def cli():
    """Biwak from the command line: projects, lists and to-dos

    Items visible to clients are marked [clients] for staff. Every command
    takes --json for scripts and agents."""


# Shared by the commands -----------------------------------------------------


console = Console(markup=False, highlight=False)


def link(text, url):
    """Text linking to the URL in terminals which show links (OSC 8, as gov
    and wb do); plain text elsewhere and without a URL"""
    return Text(str(text), style=Style(link=url)) if url else str(text)


def title_of(item, prefix=""):
    """An item's title as the reader reads it (``shown_title``: mentions as
    "@Ada"), the stored one from servers without it; ``prefix``: another
    item's in the answer (``list_``)"""
    return item.get(f"{prefix}shown_title", item.get(f"{prefix}title", ""))


def echo_linked(*parts):
    """A line of strings and ``link()``s, through rich so the links stay"""
    console.print(Text.assemble(*parts), soft_wrap=True)


json_option = click.option("--json", "as_json", is_flag=True, help="Output JSON.")


# Whether the person is a client, as the API's last answer said
# (``X-Biwak-Client``)
_client = False


def _remember_client(value):
    global _client  # ruff: ignore[global-statement]
    if value is not None:
        _client = value == "1"


def clients(item):
    """The marker on everything clients can see (specs/access.md), not for
    clients: everything they see is visible to them (decided 2026-12-13 by
    the user, verification round 27); ``--json`` keeps
    ``visible_to_clients``"""
    return "[clients]" if item.get("visible_to_clients") and not _client else ""


def warn_clients(visible, text):
    """Warns staff on stderr that clients can see what they change; not
    clients (found 2026-12-13, verification round 28): call it after a
    request, which says whether the person is a client"""
    if visible and not _client:
        click.secho(text, fg="yellow", err=True)


def client_marker(item):
    """``clients()`` after a space, for the end of a line"""
    return f" {shown}" if (shown := clients(item)) else ""


def name(person, *, short=False):
    """A person's name (``short``: the short name), "(inactive)" after
    people who left, wherever the CLI names somebody (specs/handover.md;
    decided 2026-12-21 by the user, verification round 38)"""
    shown = person["short_name" if short else "name"]
    return shown if person.get("is_active", True) else f"{shown} (inactive)"


def actor(event):
    """Who did it: an event's ``actor`` is null when Biwak itself acted
    (stale to-dos marked obsolete, the importer), named as the pages do"""
    return name(event["actor"], short=True) if event["actor"] else "Biwak"


def names(people, *, away=False, notes=False):
    """Short names, "(inactive)" after people who left; with ``away``
    "(away until 2026-12-03)" after people away, with ``notes`` their note
    too"""

    def one(p):
        if away and p.get("is_active", True) and p.get("away_until"):
            note = f": {p['away_note']}" if notes and p.get("away_note") else ""
            return f"{p['short_name']} (away until {p['away_until']}{note})"
        return name(p, short=True)

    return ", ".join(one(p) for p in people)


def kind_of(person):
    """ "integration", "client" or "staff" (specs/integrations.md)"""
    if person.get("is_integration"):
        return "integration"
    return "client" if person["is_client"] else "staff"


def with_away(person):
    """The name, "(inactive)" after people who left, "(away until
    2026-12-03)" after people away, "(integration)" after integrations"""
    if person.get("is_integration"):
        return f"{person['name']} (integration)"
    if person.get("is_active", True) and person.get("away_until"):
        return f"{person['name']} (away until {person['away_until']})"
    return name(person)


attach_option = click.option(
    "--attach",
    "attach",
    multiple=True,
    type=click.Path(exists=True, dir_okay=False),
    help="A file to attach (at most 100 MB), repeatable; appended to the text.",
)


def need(value, option):
    """An option a group needs for listing but its commands don't"""
    if value is None:
        raise click.UsageError(f"Missing option '{option}'.")


def with_attachments(project_id, text, paths):
    """Uploads the files to the project and appends their Markdown to the
    text; saving the text links them to the item"""
    if not paths:
        return text
    inserted = []
    for path in paths:
        with click.open_file(path, "rb") as file:
            data = request(
                "POST",
                f"projects/{project_id}/attachments/",
                files={"file": (os.path.basename(path), file)},
            )
        inserted.append(data["markdown"])
    return "\n\n".join(part for part in [closed(text.rstrip()), *inserted] if part)


def closed(text):
    """``text`` with a fence it leaves open closed, so the files added
    below it aren't code (decided 2026-12-08 by the user, verification
    round 20: their references were code, the files deleted the next
    day); the server's ``files.references.closed()`` for mails' texts"""
    if not text or not _code_after(text):
        return text
    fences = [t for t in _markdown().parse(text) if t.type == "fence"]
    if fences:
        candidate = f"{text}\n{fences[-1].markup}"
        if not _code_after(candidate):
            return candidate
    return text


def _code_after(text):
    """Whether a line after ``text`` and a blank line is code: only a
    fence keeps what follows a blank line in code"""
    line = text.count("\n") + 2
    return any(
        token.type in {"fence", "code_block"}
        and token.map is not None
        and token.map[0] <= line < token.map[1]
        for token in _markdown().parse(f"{text}\n\nx")
    )


@cache
def _markdown():
    from markdown_it import MarkdownIt

    return MarkdownIt("commonmark", {"html": False})


# The palette (biwak.accounts.models.Color; a test keeps both in step)
PALETTE = [
    "heather", "lake", "forest", "glacier", "ember",
    "alpenglow", "moss", "slate", "bark", "berry",
]  # fmt: skip


def table(*columns):
    t = Table(box=None, pad_edge=False, header_style="bold")
    for column in columns:
        t.add_column(column)
    return t


notify_option = click.option(
    "--notify-about-everything",
    is_flag=True,
    help="Notify them of everything (default: only what concerns them).",
)


# The personal message of an invite round (GitHub issue #5)
message_option = click.option(
    "--message",
    default="",
    help="A personal message, plain text (at most 2,000 characters), quoted"
    " with your name in the mail.",
)


also_option = click.option(
    "--also",
    default="",
    metavar="IDS",
    help="People's IDs separated by commas to tell too, besides those who"
    " want to hear (the folder's subscribers, people notified of everything).",
)


visible_option = click.option(
    "--visible", is_flag=True, help="Visible to clients (staff; clients always are)."
)


def people_ids(value):
    """The IDs of ``--also`` as a list"""
    try:
        return [int(part) for part in value.split(",") if part.strip()]
    except ValueError:
        terminate("--also is people's IDs separated by commas.")


def name_given(person, given):
    """What happened to the name sent for somebody with an account
    (``name_given`` of ``invitations/`` and ``members/invite/``)"""
    if given == "kept":
        click.echo(f"Kept {person['name']}'s name.")
    elif given == "refused":
        click.echo(
            f"Only admins name your own staff: {person['name']} stays without a name."
        )
