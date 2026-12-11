import re

from allauth.account import views as account_views
from allauth.mfa.base import views as mfa_views
from allauth.mfa.webauthn import views as webauthn_views
from django.conf import settings
from django.contrib import admin
from django.contrib.auth.decorators import login_not_required
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.templatetags.static import static
from django.urls import include, path, re_path

from biwak import help as help_pages
from biwak.accounts import signin
from biwak.api import api
from biwak.richtext import paste
from biwak.schedules.forms import describe


@login_not_required
def favicon(request):
    """Browsers ask for /favicon.ico without looking at the page"""
    return redirect(static("biwak/favicon.svg"), permanent=True)


@login_not_required
def manifest(request):
    """Makes Biwak installable as an app (specs/pwa.md); public, holds
    nothing secret"""
    icon = lambda name, size, purpose: {  # noqa: E731
        "src": static(f"biwak/{name}"),
        "sizes": f"{size}x{size}",
        "type": "image/png",
        "purpose": purpose,
    }
    response = JsonResponse(
        {
            "name": "Biwak",
            "short_name": "Biwak",
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "background_color": "#eeebe4",
            "theme_color": "#5b37b0",
            "icons": [
                icon("icon-192.png", 192, "any"),
                icon("icon-512.png", 512, "any"),
                icon("icon-maskable-512.png", 512, "maskable"),
            ],
        },
        json_dumps_params={"indent": 2},
    )
    response["Content-Type"] = "application/manifest+json"
    return response


@login_not_required
def service_worker(request):
    """The service worker showing push notifications (specs/web-push.md),
    at the root for the whole site as its scope; public like the manifest,
    always checked for a new version"""
    response = HttpResponse(
        (settings.BASE_DIR / "frontend" / "sw.js").read_bytes(),
        content_type="text/javascript; charset=utf-8",
    )
    response["Cache-Control"] = "no-cache"
    return response


@login_not_required
def no_passwords(request, *args, **kwargs):
    """Login is by code and passkeys (specs/access.md): allauth's password
    pages (set, change, reset) don't exist, nor its pages changing one's
    address, nor renaming a passkey"""
    raise Http404


urlpatterns = [
    path("favicon.ico", favicon),
    path("manifest.webmanifest", manifest),
    path("sw.js", service_worker),
    path("", include("biwak.projects.urls")),
    path("", include("biwak.organizations.urls")),
    path("", include("biwak.teams.urls")),
    path("", include("biwak.items.urls")),
    path("", include("biwak.files.urls")),
    path("", include("biwak.activity.urls")),
    path("", include("biwak.bookmarks.urls")),
    path("", include("biwak.public_links.urls")),
    path("", include("biwak.reactions.urls")),
    path("", include("biwak.checkins.urls")),
    path("", include("biwak.search.urls")),
    path("", include("biwak.palette.urls")),
    path("", include("biwak.inbound.urls")),
    path("", include("biwak.importer.urls")),
    path("", include("biwak.forwarding.urls")),
    path("help/", help_pages.help_page, name="help"),
    path("help/<slug:page>/", help_pages.help_page, name="help"),
    path("paste/markdown/", paste.html_to_markdown, name="paste_markdown"),
    path("schedules/describe/", describe, name="schedules_describe"),
    path("api/v1/", api.urls),
    path("accounts/", include("biwak.accounts.urls")),
    re_path(r"^accounts/password/", no_passwords),
    # Only admins change addresses (specs/mail-sending.md, specs/sso.md):
    # an address added here could sign in elsewhere (a Gmail address with
    # Google) after leaving a company requiring single sign-on
    re_path(r"^accounts/email/", no_passwords),
    re_path(r"^accounts/confirm-email/", no_passwords),
    # Reauthenticating goes through the identity provider for people whose
    # organization requires it, not by code or passkey (specs/sso.md)
    path(
        "accounts/reauthenticate/", signin.reauthenticate(account_views.reauthenticate)
    ),
    path(
        "accounts/reauthenticate/code/",
        signin.reauthenticate(
            account_views.request_reauthentication_code, by_code=True
        ),
    ),
    path(
        "accounts/reauthenticate/code/confirm/",
        signin.reauthenticate(
            account_views.confirm_reauthentication_code, by_code=True
        ),
    ),
    path(
        "accounts/2fa/reauthenticate/", signin.reauthenticate(mfa_views.reauthenticate)
    ),
    path(
        "accounts/2fa/webauthn/reauthenticate/",
        signin.reauthenticate(webauthn_views.reauthenticate_webauthn),
    ),
    # The two-factor step asks for the authenticator app's code only
    # (specs/two-factor.md)
    path("accounts/2fa/authenticate/", signin.two_factor),
    # Passkeys and sessions are on the settings page
    path("accounts/2fa/", signin.passkeys_page),
    path("accounts/2fa/webauthn/", signin.passkeys_page),
    path("accounts/2fa/webauthn/add/", signin.add_passkey),
    # Renaming a passkey isn't offered: allauth's page took no lock and put
    # a passkey a reset deleted back (decided 2026-12-11 by the user,
    # verification round 26, specs/two-factor.md)
    path("accounts/2fa/webauthn/keys/<int:pk>/edit/", no_passwords),
    path("accounts/2fa/totp/activate/", signin.activate_app),
    path("accounts/2fa/totp/deactivate/", signin.deactivate_app),
    path("accounts/sessions/", signin.sessions_page),
    path("accounts/3rdparty/", signin.connections_page),
    # People whose organization requires single sign-on go there instead
    # of asking for a code (specs/sso.md)
    path("accounts/login/", signin.login),
    path("accounts/login/code/", signin.request_login_code),
    path("accounts/login/code/confirm/", signin.confirm_login_code),
    path("accounts/", include("allauth.urls")),
    # Passwords are never checked: the normal sign-in (specs/access.md)
    path("admin/login/", signin.admin_login),
    path("admin/", admin.site.urls),
]

if settings.DEBUG:
    # Files on disk at their storage's URL, as a bucket's presigned URLs
    # when deployed (specs/files.md, "Downloads")
    from biwak.files.views import media

    urlpatterns += [
        re_path(
            rf"^{re.escape(settings.MEDIA_URL.lstrip('/'))}(?P<path>.*)$",
            media,
            name="media",
        )
    ]

if settings.DEBUG_TOOLBAR:  # pragma: no cover
    from debug_toolbar.toolbar import debug_toolbar_urls

    urlpatterns += debug_toolbar_urls()
