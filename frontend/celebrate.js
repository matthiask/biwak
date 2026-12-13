// Completing a to-do, a little celebrated (specs/celebrations.md): the
// check pops and the title is struck through. A row stays where it is,
// checked and struck through, for a few seconds, its check reopening it in
// place, then collapses; the page isn't loaded again (decided 2026-12-13 by
// the user, UI review: it collapsed at once and the page reloaded). Live
// updates leave a row alone while its request is on the way (is-toggled);
// once the server answered, a reopened row is a row as any other, and a
// completed one is no live region any more (no id: the completed section
// may bring its own row) until it collapses (decided 2026-12-13 by the
// user, verification round 27). A completed row has no grip and can't be
// selected. When the last open to-do of a list is done, the list says
// "All done.". CSS does the moving
// (frontend/styles/main.css), this only toggles classes. On the to-do's
// own page the page follows the answer once the animation is there; with
// reduced motion only rows are handled, without animations.

import { csrfToken } from "./http.js"
import { hooks, update } from "./select-rows.js"
import { leaving } from "./shortcuts.js"

const reduced = matchMedia("(prefers-reduced-motion: reduce)")
// Animations that don't run (a hidden tab, a row not shown) end anyway
const FALLBACK = 2000

// Resolves when ``element``'s own animation ``name`` ends
function ended(element, name) {
  return new Promise((resolve) => {
    const done = () => {
      element.removeEventListener("animationend", onEnd)
      clearTimeout(timer)
      resolve()
    }
    const onEnd = (event) => {
      if (event.target === element && event.animationName === name) done()
    }
    const timer = setTimeout(done, FALLBACK)
    element.addEventListener("animationend", onEnd)
  })
}

function openRows(container, except) {
  return [...container.querySelectorAll(".wb-todo")].filter(
    (row) => row !== except && !row.querySelector(".wb-check.is-done"),
  )
}

async function send(form, body = new FormData(form), headers = {}) {
  const response = await fetch(form.action, {
    method: "POST",
    body,
    credentials: "same-origin",
    headers: { "X-CSRFToken": csrfToken(), ...headers },
  })
  if (!response.ok) throw new Error(String(response.status))
  return response
}

// The page after the action: where the form's redirect led
function follow(url) {
  if (url === location.href) location.reload()
  else location.assign(url)
}

// A completed row can't be dragged (todos.js drags [data-todo] by its
// grip, hidden without it, main.css) or selected (select-rows.js), and
// drags place by the open rows only (verification round 27: a row
// completed a moment ago counted as a neighbour, and dragging it was
// refused). Reopened, each attribute gets its own value back: the rows of
// the to-dos page and Home have no data-todo (verification round 28: their
// data-select-row became "undefined")
function movable(row, on) {
  row.wbMovable ??= {
    todo: row.dataset.todo,
    selectRow: row.dataset.selectRow,
  }
  if (on) {
    for (const [key, value] of Object.entries(row.wbMovable))
      if (value !== undefined) row.dataset[key] = value
    return
  }
  if (row.classList.contains("is-selected")) {
    hooks.deselect?.(row)
    row.classList.remove("is-selected")
    update()
  }
  delete row.dataset.todo
  delete row.dataset.selectRow
}

// Answered: live updates take the row over again (live.js leaves one with
// is-toggled alone). A completed one stays until it collapses, without its
// id, so the completed section's row of it is the only one with it, and
// live updates neither remove nor replace it (data-staying names it: an
// open row of it coming live takes its place, live.js); reopened in
// place, it's the to-do's row again
function answered(row, done) {
  row.classList.remove("is-toggled")
  if (done) {
    row.wbId ??= row.id
    row.dataset.staying = row.wbId
    row.removeAttribute("id")
    row.removeAttribute("data-live")
  } else if (row.wbId) {
    document.getElementById(row.wbId)?.remove()
    row.id = row.wbId
    row.dataset.live = ""
    delete row.dataset.staying
    delete row.wbId
  }
}

// The row in its new state, the form toggling back (live.js leaves a row
// with is-toggled alone until the server answered)
function settle(form, row, done) {
  const button = form.querySelector(".wb-check")
  form.dataset.celebrate = done ? "reopen" : "complete"
  form.querySelector("[name=done]").value = done ? "0" : "1"
  button.title = done
    ? button.dataset.titleReopen
    : button.dataset.titleComplete
  button.classList.toggle("is-done", done)
  const title = row.querySelector(".wb-todo-title")
  title?.classList.toggle("is-striking", done)
  if (!done)
    title?.classList.remove(
      "text-decoration-line-through",
      "text-body-secondary",
    )
  row.classList.add("is-toggled")
  movable(row, !done)
}

// What names a row or a group's heading on pages without live updates
// (no ids there): its to-do, its group
const key = (el) =>
  el.dataset.selectRow
    ? `row:${el.dataset.selectRow}`
    : el.dataset.group
      ? `group:${el.dataset.group}`
      : null

// A page without live updates (the to-dos page, Home): its rows around the
// reopened one in the order of the page fetched now; what isn't there (a
// row completed a moment ago, staying) stays after the row before it
async function placeAsServed(row) {
  const pk = row.dataset.selectRow
  if (!pk) return
  let fresh
  try {
    const response = await fetch(location.href, { credentials: "same-origin" })
    if (!response.ok || response.redirected) return
    fresh = new DOMParser().parseFromString(await response.text(), "text/html")
  } catch {
    return
  }
  const there = fresh.querySelector(`[data-select-row="${CSS.escape(pk)}"]`)
  const parent = row.parentElement
  if (!there || !parent || !row.isConnected) return
  const order = new Map(
    [...there.parentElement.children]
      .map((el, index) => [key(el), index])
      .filter(([name]) => name),
  )
  const leading = []
  const placed = []
  for (const el of parent.children) {
    if (order.has(key(el))) placed.push([el])
    else (placed.at(-1) ?? leading).push(el)
  }
  placed.sort((a, b) => order.get(key(a[0])) - order.get(key(b[0])))
  const wanted = [...leading, ...placed.flat()]
  wanted.forEach((el, index) => {
    if (parent.children[index] !== el)
      parent.insertBefore(el, parent.children[index])
  })
}

async function collapse(row) {
  // Taken over by its open row meanwhile (someone else reopened it)
  if (!row.isConnected) return
  if (reduced.matches) {
    leaving(row)
    row.remove()
    return
  }
  row.classList.add("is-completing")
  await ended(row, "wb-collapse")
  leaving(row)
  row.remove()
}

async function row(form, row) {
  clearTimeout(row.wbCollapse)
  const completing = form.dataset.celebrate === "complete"
  const check = form.querySelector(".wb-check")
  // Rows reopened in the completed section are open too, as the server
  // counts them (verification round 29: "All done." with one of them open)
  const place = document.getElementById("live-completed")
  const list =
    row.closest(".wb-todolist") ??
    (place?.contains(row) ? document.querySelector(".wb-todolist") : null)
  const lastOfList =
    completing &&
    list &&
    [list, place].every((rows) => !rows || openRows(rows, row).length === 0)
  // What the form says now, before it's turned around
  const body = new FormData(form)
  settle(form, row, completing)
  check.classList.toggle("is-popping", completing)
  let response
  try {
    response = await send(form, body, { "X-Biwak-In-Place": "1" })
  } catch {
    // Offline or refused: the normal way, with the page's answer
    settle(form, row, !completing)
    form.submit()
    return
  }
  if (lastOfList && place && !place.querySelector(".wb-all-done")) {
    const note = document.createElement("p")
    note.className = "text-body-secondary wb-all-done is-new"
    note.textContent = list.dataset.allDone
    place.prepend(note)
  }
  // Reopened: the list isn't done anymore, whoever said so (verification
  // round 28: the server's "All done." stayed)
  if (!completing) place?.querySelector(".wb-all-done")?.remove()
  answered(row, completing)
  delete form.dataset.busy
  // Its position was taken: the server put it at the end, and so does the
  // page, fetched by live.js (decided 2026-12-13 by the user, verification
  // round 28), or, without live updates (the to-dos page, Home), fetched
  // here (decided 2026-12-13 by the user, verification round 29)
  if (
    response.headers.get("X-Biwak-Moved") === "end" &&
    document.dispatchEvent(
      new CustomEvent("biwak:live-refresh", { cancelable: true }),
    )
  )
    placeAsServed(row)
  if (completing) row.wbCollapse = setTimeout(() => collapse(row), KEEP)
}

// How long a completed row stays, checked, before it collapses
const KEEP = 5000

// Shows the end state a moment before the page follows
const HOLD = 400
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

// The to-do's page: the button's check fills and pops like a row's, the
// heading gets the same moment (a check pops in before the title, the
// title is struck through), then the page follows
async function page(form) {
  const check = form.querySelector(".wb-check")
  const completing = form.dataset.celebrate === "complete"
  const animations = []
  if (!completing) check?.classList.remove("is-done")
  if (completing) {
    if (check) {
      check.classList.add("is-done", "is-popping")
      animations.push(ended(check, "wb-pop"))
    }
    const title = document.querySelector("[data-celebrate-title]")
    if (title) {
      const mark = document.createElement("span")
      mark.className = "text-body-secondary"
      mark.innerHTML =
        '<i class="bi bi-check-circle is-popping" aria-hidden="true"></i> '
      title.before(mark)
      title.classList.add("is-striking")
      animations.push(
        ended(mark.firstChild, "wb-pop"),
        ended(title, "wb-strike"),
      )
    }
  }
  let response
  try {
    ;[response] = await Promise.all([
      send(form),
      Promise.all(animations).then(() => completing && pause(HOLD)),
    ])
  } catch {
    form.submit()
    return
  }
  follow(response.url)
}

document.addEventListener("submit", (event) => {
  const form = event.target
  if (!form.matches?.("[data-celebrate]")) return
  const el = form.closest(".wb-todo")
  if (!el && reduced.matches) return
  event.preventDefault()
  // Collapsing already (Shift+x on it): it's gone in a moment
  if (form.dataset.busy || el?.classList.contains("is-completing")) return
  form.dataset.busy = "1"
  if (el) row(form, el)
  else page(form)
})
