# Installable as an app

Biwak can be installed as an app (home screen, dock), a progressive web
app.

**Status:** built (2026-11-21).

- **The manifest** at `/manifest.webmanifest` (a view in `biwak/urls.py`,
  public: it holds nothing secret): "Biwak", `start_url` and `scope`
  `/`, `standalone`, icons 192 and 512 px and a maskable one
  (`biwak/static/biwak/`: the logo on the light stone `#eeebe4` of
  then, made once from `favicon.svg`). `theme_color` and the `theme-color` tags are
  the neutral bar's surface (`#ffffff` light, `#1c1c1f` dark; decided
  2026-12-13 by the user, UI review: the bar isn't the accent anymore,
  `ui.md`), `background_color` the page's `#f3f4f6`.
- **Apple:** `apple-touch-icon` and the `apple-mobile-web-app-*` tags.
- **No service worker and no offline caching** (decided 2026-11-21):
  cached pages would show stale data, maybe what somebody may not see
  anymore. Offline, the connection banner says so (`connection.md`).
  The one service worker shows push notifications only (`web-push.md`,
  built 2026-11-22), without a `fetch` handler.
- Links to other sites open in the browser (`target="_blank"`); the
  brand leads Home, so the app works without a back button.
