// The feed's older pages in place (specs/feed.md, "Paging", decided
// 2026-12-14 by the user): when "Older" ([data-feed-older]) comes into
// view, or is activated (a click, Enter), the next page's entries are
// fetched (its address with the HX-Feed-Page header: the entries and the
// next "Older" only, activity/_feed_page.html) and appended in its place.
// A day already shown goes on in its section, no second heading; entries
// a page's edge split stay two. The address follows the page whose entries
// are in view, so reloading and Back land on it (at its top). Without
// JavaScript, with a modifier key or the middle button, "Older" is the next
// page.

// Fetched a little before it's in view, so reading goes on
const AHEAD = "600px"

let loading = false
// "Older" activated (a click, Enter), also while a scroll's fetch of its
// page runs: applied when that ends
let activated = false
// The pages appended, in order: their address and first entry
const pages = []
// The address the page was opened at, and the one shown now
const opened = location.href
let shown = opened
const observer =
  "IntersectionObserver" in window
    ? new IntersectionObserver(
        (entries) => {
          for (const entry of entries)
            if (entry.isIntersecting) load(entry.target)
        },
        { rootMargin: `0px 0px ${AHEAD} 0px` },
      )
    : null

function watch() {
  observer?.disconnect()
  const link = document.querySelector("[data-feed-pages] [data-feed-older]")
  if (link) observer?.observe(link)
}

// The fetched page after the entries shown: its first day joins the last
// one shown when it's the same day
function append(more, fragment) {
  const shown = [
    ...document.querySelectorAll("[data-feed-pages] [data-feed-day]"),
  ]
  const last = shown.at(-1)
  const first = fragment.querySelector("[data-feed-day]")
  if (last && first && last.dataset.feedDay === first.dataset.feedDay) {
    last
      .querySelector("[data-feed-entries]")
      .append(...first.querySelector("[data-feed-entries]").children)
    first.remove()
  }
  more.replaceWith(fragment)
}

// The focus after an activated page: its first entry, or, without one
// (trashed meanwhile), the next "Older" or the last entry
function focusAfter(next) {
  const target =
    next ??
    document.querySelector("[data-feed-pages] [data-feed-older]") ??
    [...document.querySelectorAll("[data-feed-pages] [data-kb-open]")].at(-1)
  target?.focus()
}

async function load(link, { focus = false } = {}) {
  if (!link.isConnected) return
  // Activated while its page loads: not lost (found 2026-12-16 in
  // verification round 33)
  if (focus) activated = true
  if (loading) return
  loading = true
  link.setAttribute("aria-busy", "true")
  const url = link.href
  try {
    const response = await fetch(url, {
      credentials: "same-origin",
      headers: { "HX-Feed-Page": "true" },
    })
    // Signed out (or sent to set up a second factor) meanwhile: the
    // redirect was followed, its page isn't entries (found 2026-12-16 in
    // verification round 33; as live.js)
    if (!response.ok || response.redirected)
      throw new Error(`${response.status}`)
    const template = document.createElement("template")
    template.innerHTML = await response.text()
    const fragment = template.content
    // Activated from the keyboard (or a click): on to the first new entry
    const next = fragment.querySelector("[data-kb-open]")
    const entry = fragment.querySelector("[data-feed-entries] > *")
    if (entry) pages.push({ url, entry })
    append(link.closest("[data-feed-more]"), fragment)
    if (activated) focusAfter(next)
  } catch {
    link.removeAttribute("aria-busy")
    // Offline, refused or signed out: activated, it's the page (the form's
    // error, the sign-in); scrolled to, the link stays for that
    if (activated) window.location.assign(url)
    return
  } finally {
    loading = false
    activated = false
  }
  watch()
}

// The address follows the page whose entries are in view: an appended
// page's once its first entry reaches the top, the earlier one's again
// above it; only as the reader scrolls (decided 2026-12-16 by the user,
// verification round 33: it followed the page fetched, 600 px ahead)
function follow() {
  let url = opened
  for (const page of pages) {
    if (page.entry.getBoundingClientRect().top > 0) break
    url = page.url
  }
  if (url === shown) return
  shown = url
  // Reloading and Back show an appended page from its top, not somewhere
  // down the shorter page; the page opened where it was left
  history.scrollRestoration = url === opened ? "auto" : "manual"
  history.replaceState(history.state, "", url)
}

let following = false
window.addEventListener(
  "scroll",
  () => {
    if (following || !pages.length) return
    following = true
    requestAnimationFrame(() => {
      following = false
      follow()
    })
  },
  { passive: true },
)

document.addEventListener("click", (event) => {
  const link = event.target.closest?.("[data-feed-pages] [data-feed-older]")
  if (
    !link ||
    event.button !== 0 ||
    event.ctrlKey ||
    event.metaKey ||
    event.shiftKey ||
    event.altKey
  )
    return
  event.preventDefault()
  load(link, { focus: true })
})

watch()
