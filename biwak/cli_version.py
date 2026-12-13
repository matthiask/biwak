"""Telling users of the biwak command line interface (cli/) to upgrade:
versioned with the server, it warns when they don't match
(specs/api-cli.md)"""

import tomllib

from django.conf import settings
from django.http import JsonResponse
from django.utils.translation import gettext as _


# Raise this when the API changes in ways older CLIs can't handle
# (0.20.0: docs without locks, specs/collaboration.md; older CLIs take a
# lock that isn't there anymore and fail; 0.30.0: links on projects only,
# the links list has no ``item_id`` anymore, specs/feed.md; 0.46.0: check-in
# questions have no ``time_zone`` anymore, specs/checkins.md; 0.60.0: the
# commands renamed in the style of gov and wb, specs/cli-style.md, and
# search without templates; 0.66.0: new domains of an organization ask
# whether people without one at them move along, specs/organizations.md;
# 0.83.0: ``people rename`` without ``--short-name`` keeps the short name,
# 0.81 and 0.82 reset it, specs/people.md; 0.87.0: ``projects --discover``,
# older CLIs and their skills don't find the all-access projects one isn't
# in, specs/api-cli.md; 0.94.0: ``projects merge --confirm KEY``, the plan's
# key, older CLIs send ``--confirm`` without and are refused over and
# over, specs/merging-projects.md)
MINIMUM = (0, 94, 0)
INSTALL = "git+https://github.com/matthiask/biwak#subdirectory=cli"
_PROJECT = tomllib.loads((settings.BASE_DIR / "cli" / "pyproject.toml").read_text())[
    "project"
]
LATEST = _PROJECT["version"]
UPGRADE = f"uv tool install --upgrade '{INSTALL}'"
HEADER = "X-Biwak-CLI"
# Revoking its own token (``biwak logout``) works for every CLI, so an old
# one can still log out (decided 2026-11-29 by the user, verification
# round 5: a 426 left the token valid)
REVOKING = ("DELETE", "/api/v1/tokens/current/")


def _parse(version):
    try:
        return tuple(int(part) for part in version.split("."))
    except ValueError:
        return ()


def cli_version_middleware(get_response):
    """Reject CLIs which are too old, tell outdated ones about the latest
    version; name the installation's time zone and whether the person is a
    client"""

    def middleware(request):
        if not (version := request.headers.get(HEADER)):
            return get_response(request)
        if _parse(version) < MINIMUM and (request.method, request.path) != REVOKING:
            return JsonResponse(
                {
                    "detail": _("Your biwak is too old, please upgrade it: %(command)s")
                    % {"command": UPGRADE}
                },
                status=426,
            )
        response = get_response(request)
        response[f"{HEADER}-Latest"] = LATEST
        response[f"{HEADER}-Upgrade"] = UPGRADE
        # The CLI shows the API's timestamps in it (decided 2026-11-28 by
        # the user, verification round 2)
        response["X-Biwak-Time-Zone"] = settings.TIME_ZONE
        # Clients' CLI doesn't mark what they see "[clients]" (decided
        # 2026-12-13 by the user, verification round 27): everything they
        # see is visible to them. The token's authentication sets the user.
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            response["X-Biwak-Client"] = "1" if user.is_client else "0"
        return response

    return middleware
