"""The web app manifest (specs/pwa.md): what makes Biwak installable, and
its address with a version from its content, so browsers read it again
when it changes (the icons, the colors) instead of keeping an old copy
(decided 2026-12-13 by the user: an app on Android kept the old color,
Firefox showed a robot for the icon)"""

import hashlib
import json
from functools import cache

from django.templatetags.static import static


def manifest_data():
    icon = lambda name, size, purpose: {  # noqa: E731
        "src": static(f"biwak/{name}"),
        "sizes": f"{size}x{size}",
        "type": "image/png",
        "purpose": purpose,
    }
    return {
        # The installed app's identity, which the versioned address mustn't
        # change: browsers derived it from start_url so far
        "id": "/",
        "name": "Biwak",
        "short_name": "Biwak",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#f3f4f6",
        "theme_color": "#1c589c",
        "icons": [
            icon("icon-192.png", 192, "any"),
            icon("icon-512.png", 512, "any"),
            icon("icon-maskable-512.png", 512, "maskable"),
        ],
    }


@cache
def manifest_url():
    """``/manifest.webmanifest?v=…``: the version changes with the content
    (the icons' static names carry their own hashes)"""
    content = json.dumps(manifest_data(), sort_keys=True).encode()
    return f"/manifest.webmanifest?v={hashlib.sha256(content).hexdigest()[:10]}"
