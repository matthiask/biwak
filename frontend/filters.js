// Filters remembered (specs/ui.md, "Filters and view choices"): a filter page (its
// form or page has data-remember; view choices like the grouping and the
// order are query parameters too) stores its query in the browser, per
// path, whenever it loads: going back to the defaults (the empty choices, an
// empty query) forgets the stored one, and filters it refused, has no
// field for or has no such choice for aren't stored. The links marked data-restore-filters (the top bar's, the
// project page's "All to-dos") and the palette's links (through
// withFilters()) go to such a page with the stored query. "Reset filters"
// (data-reset-filters) forgets it. Other links keep their own query.
const PREFIX = "filters:"
// Where the page is, not what it filters
const NOT_FILTERS = ["page", "before", "archived"]

function read(path) {
  try {
    return localStorage.getItem(PREFIX + path) || ""
  } catch {
    return ""
  }
}

function write(path, query) {
  try {
    if (query) localStorage.setItem(PREFIX + path, query)
    else localStorage.removeItem(PREFIX + path)
  } catch {
    // Storage may be blocked: filters are just not remembered
  }
}

export function withFilters(href) {
  const url = new URL(href, window.location.href)
  if (url.origin !== window.location.origin) return href
  const stored = read(url.pathname)
  return stored ? `${url.pathname}?${stored}` : href
}

// Filters the page refused (Django marks their fields aria-invalid: a
// project gone, a person no longer to choose) aren't remembered, so they
// aren't restored again (decided 2026-11-29 by the user, verification
// round 4: the remembered link showed an empty page for good)
function invalid(name) {
  return [...document.getElementsByName(name)].some(
    (field) => field.getAttribute("aria-invalid") === "true",
  )
}

// Nor are parameters the page has no field for: the page ignored them (a
// client's team, a field they don't have; decided 2026-12-02, verification
// round 12)
function hasField(forms, name) {
  return forms.some((form) =>
    [...form.querySelectorAll("[name]")].some((field) => field.name === name),
  )
}

// Nor are values that aren't among their select's options: the page
// ignored them too (the to-dos page's unknown ?grouping=, dropped before
// the form; decided 2026-12-17 by the user, verification round 34)
function unknown(name, value) {
  const selects = [...document.getElementsByName(name)].filter(
    (field) => field instanceof HTMLSelectElement,
  )
  return (
    selects.length > 0 &&
    !selects.some((select) =>
      [...select.options].some((option) => option.value === value),
    )
  )
}

function filtersOf(search, forms) {
  const params = new URLSearchParams(search)
  for (const name of NOT_FILTERS) params.delete(name)
  for (const name of new Set(params.keys())) {
    if (invalid(name) || !hasField(forms, name)) params.delete(name)
  }
  for (const [name, value] of [...params]) {
    if (unknown(name, value)) params.delete(name, value)
  }
  return params.toString()
}

const remembering = [...document.querySelectorAll("[data-remember]")]
if (remembering.length) {
  write(
    window.location.pathname,
    filtersOf(window.location.search, remembering),
  )
}

document.addEventListener("click", (event) => {
  const link = event.target.closest?.("[data-reset-filters]")
  if (link) write(new URL(link.href, window.location.href).pathname, "")
})

for (const link of document.querySelectorAll("a[data-restore-filters][href]")) {
  link.setAttribute("href", withFilters(link.getAttribute("href")))
}
