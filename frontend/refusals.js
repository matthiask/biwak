// Error answers to htmx requests (decided 2026-11-29, verification round
// 11; specs/ui.md, "Refusals"): "busy, try again" (503), gone or moved
// meanwhile (410), not found (404) and the like are never swapped in. htmx
// swaps error responses, and an edit form saving into `hx-select="#live-text"`
// found nothing in the refusal's page: the form and what was typed went,
// without a word. Now what was there stays, and the refusal's text (the
// error page's [data-refusal], base.html's data-refused otherwise) is shown
// the way forms show their errors: at the top of the form when it has a
// text (the text typed is still below), otherwise in a box at the bottom
// of the screen (reactions, the bookmark button, "Stop" on public links).
// The modal's forms are modal.js's (the same text in the dialog).

const NOTE = "data-refusal-note"

// The refusal's text in an error answer's HTML
export function refusalText(html) {
  const page = new DOMParser().parseFromString(html || "", "text/html")
  return (
    page.querySelector("[data-refusal]")?.textContent ||
    document.body.dataset.refused ||
    ""
  )
    .replace(/\s+/g, " ")
    .trim()
}

function alertBox(message) {
  const box = document.createElement("div")
  box.className = "alert alert-danger"
  box.setAttribute("role", "alert")
  box.setAttribute(NOTE, "")
  box.textContent = message
  return box
}

// Removes the refusals shown (in ``within``, else everywhere)
export function clearRefusals(within = document) {
  for (const old of within.querySelectorAll(`[${NOTE}]`)) old.remove()
}

// Forms with a text (edit forms, answers): the message goes above it
const hasText = (form) => form?.querySelector("textarea")

// Shows ``message`` for what ``source`` sent: at the top of its form when it
// has a text (or ``inline``: in a dialog), else at the bottom of the screen
export function showRefusal(source, message, { inline = false } = {}) {
  clearRefusals()
  if (!message) return
  const form = source?.closest?.("form") || source?.form
  if (form && (inline || hasText(form))) {
    form.prepend(alertBox(message))
    return
  }
  const box = alertBox(message)
  box.classList.add("wb-refusal")
  // Gone with a click on it
  box.addEventListener("click", () => box.remove())
  document.body.append(box)
}

const inModal = (ctx) => ctx?.target?.closest?.("dialog#modal")

document.addEventListener("htmx:after:request", (event) => {
  const ctx = event.detail.ctx
  if (!ctx?.response || ctx.response.status < 400 || inModal(ctx)) return
  // Nothing swapped: the form and its text stay
  event.preventDefault()
  showRefusal(ctx.sourceElement, refusalText(ctx.text))
})

// A request that went through takes the refusal shown for it away
document.addEventListener("htmx:before:request", (event) => {
  const ctx = event.detail.ctx
  if (inModal(ctx)) return
  const form = ctx?.sourceElement?.closest?.("form")
  if (form) clearRefusals(form)
  for (const box of document.querySelectorAll(".wb-refusal")) box.remove()
})
