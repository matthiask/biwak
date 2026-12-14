import datetime as dt
import os
import shlex
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.core.management import BaseCommand, CommandError

from biwak.accounts.middleware import set_user_name
from biwak.accounts.models import User
from biwak.audit.models import IMPORT_USER_NAME
from biwak.importer import client as api
from biwak.importer.importer import PROJECT, Importer, ImportRefused
from biwak.importer.models import ImportedObject
from biwak.projects.models import Project


def make_client(account, token, *, cache_dir=None, answers_max_age=0, renew_token=None):
    """``cache_dir``: where downloads are cached, None for no cache; the
    API's answers are cached in its ``answers/`` for ``answers_max_age``
    seconds (0: not). ``renew_token``: called for a new token after a 401"""
    if cache_dir is None:
        return api.BasecampClient(account, token, renew_token=renew_token)
    answers = None
    if answers_max_age > 0:
        answers = api.AnswerCache(Path(cache_dir) / "answers", answers_max_age)
    return api.BasecampClient(
        account,
        token,
        cache=api.FileCache(cache_dir),
        answers=answers,
        renew_token=renew_token,
    )


def token_from(command):
    """The token a command prints (``basecamp auth token``), run
    without ``BASECAMP_TOKEN``, which the Basecamp CLI would just echo"""
    env = {k: v for k, v in os.environ.items() if k != "BASECAMP_TOKEN"}
    try:
        result = subprocess.run(
            shlex.split(command),
            capture_output=True,
            text=True,
            check=True,
            env=env,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise CommandError(f"--token-command {command!r} failed: {exc}") from exc
    return result.stdout.strip()


def _connect(account, *, token_command, cache_dir, answers_max_age, user):
    """The client, asked whose the token is, and the staff member the
    import runs as"""
    renew_token = token_command and (lambda: token_from(token_command))
    token = os.environ.get("BASECAMP_TOKEN") or (renew_token and renew_token())
    if not token:
        raise CommandError(
            "Set BASECAMP_TOKEN to an OAuth token, or give --token-command."
        )
    client = make_client(
        account,
        token,
        cache_dir=cache_dir,
        answers_max_age=answers_max_age * 3600,
        renew_token=renew_token,
    )
    try:
        profile = client.identify()
    except api.Unauthorized as exc:
        raise CommandError(_refused(token_command)) from exc
    email = user or profile.get("email_address")
    actor = User.objects.filter(email__iexact=email or "", is_active=True).first()
    if actor is None or actor.is_client:
        raise CommandError(
            f"No active staff member {email!r} to run the import as: give"
            " --user with the email address of a Biwak staff member."
        )
    return client, actor


def run_project(args):
    """Runs one project's import in its own process (``--imported``), its
    progress and report going to this one's terminal; the exit status"""
    return subprocess.run(args, check=False).returncode


def _project_mappings(*, marked_deleted=False):
    """``[(Basecamp ID, Biwak project ID)]`` of the projects' mappings, not
    deleted (also those marked deleted with ``marked_deleted``)"""
    mappings = ImportedObject.objects.filter(
        basecamp_type=PROJECT,
        content_type=ContentType.objects.get_for_model(Project),
    )
    if not marked_deleted:
        mappings = mappings.filter(deleted_at=None)
    return mappings.values_list("basecamp_id", "object_id")


def _mapped_projects():
    """``{Basecamp ID: Biwak project}`` of the projects imported before: a
    project's mapping, not deleted, of a Biwak project which isn't a
    template (none are imported while Basecamp and Biwak run in
    parallel)"""
    mappings = _project_mappings()
    projects = Project.objects.filter(
        is_template=False, pk__in=[pk for _id, pk in mappings]
    ).in_bulk()
    return {basecamp_id: projects[pk] for basecamp_id, pk in mappings if pk in projects}


def imported_projects(listed):
    """``(Basecamp ID, name)`` of the active Basecamp projects ``listed``
    (``/projects.json``) imported before (``_mapped_projects()``), in the
    listing's order"""
    mapped = _mapped_projects()
    return [(rec["id"], rec["name"]) for rec in listed if rec["id"] in mapped]


def _by_name(projects):
    return sorted(projects, key=lambda pair: (pair[1].casefold(), pair[0]))


def not_listed(listed):
    """``(Basecamp ID, Biwak name)`` of the projects imported before which
    Basecamp doesn't list (archived or trashed there, or the token's owner
    isn't on them), by name (decided 2026-12-14 by the user, verification
    round 30); a merged one by the merge's target (``merged_end()``), as
    ``archived_in_biwak()`` (decided 2026-12-14 by the user, verification
    round 32)"""
    from biwak.projects.operations import merged_end

    ids = {rec["id"] for rec in listed}
    return _by_name(
        (basecamp_id, merged_end(project).name)
        for basecamp_id, project in _mapped_projects().items()
        if basecamp_id not in ids
    )


def archived_in_biwak(listed):
    """``(Basecamp ID, Biwak name)`` of the projects ``listed`` imported
    before which are archived in Biwak, updated all the same: the project
    the updates go to (``merged_end()``, a merged one's target), by name
    (decided 2026-12-14 by the user, verification round 31)"""
    from biwak.projects.operations import merged_end

    mapped = _mapped_projects()
    ends = (
        (rec["id"], merged_end(mapped[rec["id"]]))
        for rec in listed
        if rec["id"] in mapped
    )
    return _by_name(
        (basecamp_id, end.name) for basecamp_id, end in ends if end.archived_at
    )


def deleted_in_biwak(listed):
    """``(Basecamp ID, Basecamp name)`` of the projects ``listed`` whose
    mapping's project was deleted in Biwak, which aren't imported again
    (``Importer.run()``), by name (decided 2026-12-14 by the user,
    verification round 31); also those a ``--project`` run marked deleted
    (``deleted_at``), while their project is gone (decided 2026-12-14 by
    the user, verification round 32)"""
    mappings = dict(_project_mappings(marked_deleted=True))
    existing = set(
        Project.objects.filter(pk__in=mappings.values()).values_list("pk", flat=True)
    )
    return _by_name(
        (rec["id"], rec["name"])
        for rec in listed
        if rec["id"] in mappings and mappings[rec["id"]] not in existing
    )


def _line(projects, what):
    """``projects`` named after "N imported project(s) <what>", or ``""``;
    ``what`` is ``(one, several)``"""
    if not projects:
        return ""
    if len(projects) == 1:
        head = f"1 imported project {what[0]}"
    else:
        head = f"{len(projects)} imported projects {what[1]}"
    return head + ": " + ", ".join(f"{name} ({pk})" for pk, name in projects)


def not_listed_line(projects):
    """The line naming them, or ``""``"""
    return _line(
        projects,
        (
            "not listed by Basecamp (archived or trashed, or you aren't on it)",
            "not listed by Basecamp (archived or trashed, or you aren't on them)",
        ),
    )


def archived_line(projects):
    return _line(projects, ("archived in Biwak, still updated",) * 2)


def deleted_line(projects):
    return _line(projects, ("deleted in Biwak, not imported again",) * 2)


class Command(BaseCommand):
    help = (
        "Imports Basecamp 4 projects (specs/import-basecamp.md). The OAuth"
        " token of an administrator of the account is read from the"
        " environment (BASECAMP_TOKEN); Basecamp only gives administrators"
        " the people's email addresses. A second run updates what was"
        " imported."
    )

    def add_arguments(self, parser):
        parser.add_argument("--account", required=True, help="The account's ID")
        parser.add_argument(
            "--project",
            action="append",
            default=[],
            type=int,
            help="A project's ID; repeat for several",
        )
        parser.add_argument(
            "--imported",
            action="store_true",
            help=(
                "Update every project imported before which is still active"
                " in Basecamp, each in its own process; the run goes on after"
                " a project that fails"
            ),
        )
        parser.add_argument(
            "--templates",
            action="store_true",
            help=(
                "Import the account's project templates and its to-do list"
                " library as templates (once per import is enough)"
            ),
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Count, list the people to create and the problems; write nothing",
        )
        parser.add_argument(
            "--since",
            type=dt.date.fromisoformat,
            help="Only what was changed on or after this date (YYYY-MM-DD)",
        )
        parser.add_argument(
            "--full",
            action="store_true",
            help=(
                "Read everything again, also what didn't change since the last"
                " run (changed subscriptions only come along this way)"
            ),
        )
        parser.add_argument(
            "--include-disabled",
            action="store_true",
            help="Import the tools switched off in Basecamp too",
        )
        parser.add_argument(
            "--archive",
            action="store_true",
            help=(
                "Archive each project in Basecamp once it was imported (not"
                " in a dry run); the token's person must be allowed to"
            ),
        )
        parser.add_argument(
            "--cache-dir",
            help=(
                "Where downloaded files are cached, by their storage location"
                " (default: $XDG_CACHE_HOME/biwak/basecamp or"
                " ~/.cache/biwak/basecamp); never cleaned up"
            ),
        )
        parser.add_argument(
            "--no-cache",
            action="store_true",
            help=(
                "Download every file and ask Basecamp everything, without"
                " reading or writing the cache"
            ),
        )
        parser.add_argument(
            "--answers-max-age",
            type=float,
            default=1,
            metavar="HOURS",
            help=(
                "How long the API's answers are reused from the cache, so a"
                " dry run and the run after it read Basecamp once (default:"
                " 1; 0: always ask)"
            ),
        )
        parser.add_argument(
            "--user",
            help=(
                "The email address of the Biwak person running the import"
                " (staff); default: the person the token belongs to"
            ),
        )
        parser.add_argument(
            "--token-command",
            help=(
                "A command printing an OAuth token, run for the token without"
                " BASECAMP_TOKEN and again whenever Basecamp refuses it (401;"
                ' the Basecamp CLI\'s last an hour), e.g. "basecamp auth token"'
            ),
        )

    def handle(
        self,
        *,
        account,
        project,
        dry_run,
        since,
        user,
        archive,
        full,
        include_disabled,
        templates,
        cache_dir,
        no_cache,
        answers_max_age,
        token_command,
        imported,
        **options,
    ):
        if imported and (project or templates):
            raise CommandError(
                "Give --imported alone, without --project or --templates."
            )
        if not project and not templates and not imported:
            raise CommandError("Give --project, --templates or both, or --imported.")
        if no_cache and cache_dir:
            raise CommandError("Give --cache-dir or --no-cache, not both.")
        if not no_cache:
            cache_dir = cache_dir or api.default_cache_dir()
        client, actor = _connect(
            account,
            token_command=token_command,
            cache_dir=None if no_cache else cache_dir,
            answers_max_age=answers_max_age,
            user=user,
        )

        # Progress on stderr while it runs (-v 0: none), the report at the end
        def progress(line):
            if options["verbosity"] > 0:
                self.stderr.write(line)
                self.stderr.flush()

        if imported:
            try:
                listed = list(client.paginate("/projects.json", fresh=True))
            except api.Unauthorized as exc:
                raise CommandError(_refused(token_command)) from exc
            self._before_imported(listed)
            self._run_imported(
                imported_projects(listed),
                progress,
                account=account,
                dry_run=dry_run,
                since=since,
                user=user,
                archive=archive,
                full=full,
                include_disabled=include_disabled,
                cache_dir=cache_dir,
                no_cache=no_cache,
                answers_max_age=answers_max_age,
                token_command=token_command,
                options=options,
            )
            return
        set_user_name(IMPORT_USER_NAME)
        since = since and dt.datetime.combine(since, dt.time(), tzinfo=dt.UTC)

        def waiting(seconds, why):
            progress(f"    waiting {seconds:.0f} s ({why})")

        client.on_wait = waiting
        client.on_renew = lambda: progress("    token renewed")
        importer = Importer(
            client,
            actor=actor,
            dry_run=dry_run,
            since=since,
            full=full,
            include_disabled=include_disabled,
            archive=archive,
            progress=progress,
        )
        try:
            for number, project_id in enumerate(project, 1):
                progress(f"[{number}/{len(project)}] Basecamp project {project_id}")
                importer.run(project_id)
            if templates:
                progress("Templates")
                importer.run_templates()
        except ImportRefused as exc:
            raise CommandError(str(exc)) from exc
        except api.Unauthorized as exc:
            raise CommandError(_refused(token_command)) from exc
        self.stdout.write(importer.report.as_text())

    def _before_imported(self, listed):
        """Before the run, also with -v 0: the projects left out (decided
        2026-12-14 by the user, verification round 30), those archived in
        Biwak it still updates and those deleted in Biwak (round 31)"""
        for line in [
            not_listed_line(not_listed(listed)),
            archived_line(archived_in_biwak(listed)),
            deleted_line(deleted_in_biwak(listed)),
        ]:
            if line:
                self.stderr.write(line)
                self.stderr.flush()

    def _run_imported(self, projects, progress, *, account, options, **passed):
        """Each project in its own process (``manage.py import_basecamp
        --project N`` with the options passed on), so memory stays bounded
        and a project that fails doesn't stop the others (decided 2026-12-13
        by the user). The token isn't put on a command line: the processes
        inherit ``BASECAMP_TOKEN`` from the environment, or run
        ``--token-command`` themselves."""
        common = _passed_on(account=account, options=options, **passed)
        failed = []
        for number, (project_id, name) in enumerate(projects, 1):
            progress(f"[{number}/{len(projects)}] {name} ({project_id})")
            self.stdout.flush()
            args = [
                sys.executable,
                str(Path(settings.BASE_DIR) / "manage.py"),
                "import_basecamp",
                "--project",
                str(project_id),
                *common,
            ]
            try:
                status = run_project(args)
            except OSError as exc:
                status = str(exc)
            if status != 0:
                failed.append((project_id, name, status))
                progress(f"    failed ({_status(status)})")
        self.stdout.write(
            f"{len(projects) - len(failed)} of {len(projects)} projects updated"
            + (" (dry run)" if passed["dry_run"] else "")
        )
        if failed:
            raise CommandError(
                "Failed: "
                + ", ".join(
                    f"{name} ({project_id}, {_status(status)})"
                    for project_id, name, status in failed
                )
                + ". A rerun continues where they stopped."
            )


def _status(status):
    return f"exit status {status}" if isinstance(status, int) else status


def _passed_on(
    *,
    account,
    dry_run,
    since,
    user,
    archive,
    full,
    include_disabled,
    cache_dir,
    no_cache,
    answers_max_age,
    token_command,
    options,
):
    """The options ``--imported`` passes on to each project's process"""
    args = ["--account", str(account)]
    flags = {
        "--dry-run": dry_run,
        "--archive": archive,
        "--full": full,
        "--include-disabled": include_disabled,
        "--no-cache": no_cache,
        "--traceback": options.get("traceback"),
        "--no-color": options.get("no_color"),
        "--force-color": options.get("force_color"),
    }
    args += [flag for flag, given in flags.items() if given]
    values = {
        "--since": since and since.isoformat(),
        "--user": user,
        "--cache-dir": None if no_cache else cache_dir,
        "--answers-max-age": answers_max_age,
        "--token-command": token_command,
        "--verbosity": options["verbosity"],
    }
    for option, value in values.items():
        if value is not None:
            args += [option, str(value)]
    return args


def _refused(token_command):
    if token_command:
        return (
            f"Basecamp refused the token, also the one {token_command!r} gave"
            " (401). Log in again; a rerun continues where this one stopped."
        )
    return (
        "Basecamp refused the token (401), it probably expired: give"
        ' --token-command "basecamp auth token" to renew it while'
        " running. A rerun continues where this one stopped."
    )
