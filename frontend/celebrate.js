// Completing a to-do, a little celebrated (specs/celebrations.md): the
// check pops and the title is struck through. A row stays where it is,
// checked and struck through, for a few seconds, its check reopening it in
// place, then collapses; the page isn't loaded again (decided 2026-12-13 by
// the user, UI review: it collapsed at once and the page reloaded). A row
// reopened stays as it is until the page is loaded again. When the last open to-do of a
// list is done, the list says "All done.". CSS does the moving
// (frontend/styles/main.css), this only toggles classes. On the to-do's
// own page the page follows the answer once the animation is there; with
// reduced motion only rows are handled, without animations.

import { csrfToken } from "./http.js"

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

async function send(form, body = new FormData(form)) {
  const response = await fetch(form.action, {
    method: "POST",
    body,
    credentials: "same-origin",
    headers: { "X-CSRFToken": csrfToken() },
  })
  if (!response.ok) throw new Error(String(response.status))
  return response.url
}

// The page after the action: where the form's redirect led
function follow(url) {
  if (url === location.href) location.reload()
  else location.assign(url)
}

// The row in its new state, the form toggling back (live.js leaves a row
// with is-toggled alone until the page is loaded again)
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
}

async function collapse(row) {
  if (reduced.matches) {
    row.remove()
    return
  }
  row.classList.add("is-completing")
  await ended(row, "wb-collapse")
  row.remove()
}

async function row(form, row) {
  clearTimeout(row.wbCollapse)
  const completing = form.dataset.celebrate === "complete"
  const check = form.querySelector(".wb-check")
  const list = row.closest(".wb-todolist")
  const lastOfList = completing && list && openRows(list, row).length === 0
  // What the form says now, before it's turned around
  const body = new FormData(form)
  settle(form, row, completing)
  check.classList.toggle("is-popping", completing)
  try {
    await send(form, body)
  } catch {
    // Offline or refused: the normal way, with the page's answer
    settle(form, row, !completing)
    form.submit()
    return
  }
  const place = document.getElementById("live-completed")
  if (lastOfList && place && !place.querySelector(".wb-all-done")) {
    const note = document.createElement("p")
    note.className = "text-body-secondary wb-all-done is-new"
    note.textContent = list.dataset.allDone
    place.prepend(note)
  }
  if (!completing) place?.querySelector(".wb-all-done.is-new")?.remove()
  delete form.dataset.busy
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
  let url
  try {
    ;[url] = await Promise.all([
      send(form),
      Promise.all(animations).then(() => completing && pause(HOLD)),
    ])
  } catch {
    form.submit()
    return
  }
  follow(url)
}

document.addEventListener("submit", (event) => {
  const form = event.target
  if (!form.matches?.("[data-celebrate]")) return
  const el = form.closest(".wb-todo")
  if (!el && reduced.matches) return
  event.preventDefault()
  if (form.dataset.busy) return
  form.dataset.busy = "1"
  if (el) row(form, el)
  else page(form)
})
