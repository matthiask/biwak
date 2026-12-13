# Installable as an app

Biwak can be installed as an app (home screen, dock), a progressive web
app.

**Status:** built (2026-11-21).

- **The manifest** at `/manifest.webmanifest` (a view in `biwak/urls.py`,
  public: it holds nothing secret): "Biwak", `start_url` and `scope`
  `/`, `standalone`, icons 192 and 512 px and a maskable one
  (`biwak/static/biwak/`: the logo on the bar's blue `#1c589c`,
  made once from `favicon.svg`; decided 2026-12-13 by the user, UI
  review, instead of the old stone). `theme_color` and the `theme-color` tags are
  the default accent's bar, Lake's (`#1c589c` light, `#1c3b5f` dark;
  the bar is in the accent again, white text, no amber rule, decided
  2026-12-13 by the user: the neutral bar was too plain, `ui.md`): the
  manifest is static, a person's accent isn't reflected.
  `background_color` is the page's `#f3f4f6`.
- **Apple:** `apple-touch-icon` and the `apple-mobile-web-app-*` tags.
- **No service worker and no offline caching** (decided 2026-11-21):
  cached pages would show stale data, maybe what somebody may not see
  anymore. Offline, the connection banner says so (`connection.md`).
  The one service worker shows push notifications only (`web-push.md`,
  built 2026-11-22), without a `fetch` handler.
- Links to other sites open in the browser (`target="_blank"`); the
  brand leads Home, so the app works without a back button.
