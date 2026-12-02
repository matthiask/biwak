// Copyright (c) 2026, Feinheit AG and individual contributors (Governance's
// frontend/modal.js, see NOTICE)
//
// Forms in a modal with a <dialog> and htmx (biwak/modals.py): links with
// data-modal load their form with the HX-Modal header into the dialog, the
// form posts there (modal_form.html), saving loads the page the view
// redirects to (HX-Redirect), errors render the form again in the dialog.
// Without JavaScript, or with a modifier key, the links open the form's own
// page. Escape closes a form nobody changed, a changed one needs it twice.
// The focus goes back to the link (or its menu's button) when it closes.
import htmx from "htmx.org"
import { refusalText, showRefusal } from "./refusals.js"

const HEADERS = { "HX-Modal": "true" }

let dialog = null
let initial = null
let opener = null
let lastEscape = Number.NEGATIVE_INFINITY

// All the dialog's forms (Share… has two)
const serialize = () => {
  const forms = [...dialog.querySelectorAll("form")]
  return forms.length
    ? forms
        .map((form) => new URLSearchParams(new FormData(form)).toString())
        .join("&")
    : null
}

function getDialog() {
  if (dialog) return dialog
  dialog = document.createElement("dialog")
  dialog.id = "modal"
  dialog.className = "wb-modal"
  dialog.setAttribute("aria-labelledby", "modal-title")
  document.body.append(dialog)

  dialog.addEventListener("close", () => {
    dialog.replaceChildren()
    initial = null
    lastEscape = Number.NEGATIVE_INFINITY
    // The browser returns the focus to what had it, which may be gone or
    // closed in a menu: the link, or the button of the menu it's in
    const target =
      opener?.isConnected && opener.checkVisibility()
        ? opener
        : opener?.closest("details")?.querySelector(":scope > summary")
    target?.focus()
    opener = null
  })
  dialog.addEventListener("click", (event) => {
    if (event.target.closest("[data-modal-close]")) dialog.close()
  })
  // Escape (the dialog's close request, not when the mentions' list takes
  // it) closes the form as long as nothing has been changed, pressing it
  // again shortly after closes changed forms anyway
  dialog.addEventListener("cancel", (event) => {
    const repeated = event.timeStamp - lastEscape < 1500
    lastEscape = event.timeStamp
    if (initial !== null && serialize() !== initial && !repeated) {
      event.preventDefault()
      dialog.classList.add("wb-modal-shake")
      setTimeout(() => dialog.classList.remove("wb-modal-shake"), 300)
    }
  })
  return dialog
}

function focusFirstField() {
  const field =
    dialog.querySelector("[autofocus]") ||
    dialog.querySelector(
      ":is(input, select, textarea):not([type=hidden]):not([disabled])",
    ) ||
    dialog.querySelector("button[type=submit]")
  field?.focus()
}

// Opens the form at ``url`` (the link's) in the dialog; ``from`` is what
// gets the focus back
export function openModal(url, from = document.activeElement) {
  opener = from
  // A menu's entry closes the menu
  from?.closest?.("details[open]")?.removeAttribute("open")
  return htmx.ajax("GET", url, {
    target: getDialog(),
    swap: "innerHTML",
    headers: HEADERS,
  })
}

document.addEventListener("click", (event) => {
  const link = event.target.closest("a[data-modal]")
  if (
    !link ||
    event.defaultPrevented ||
    event.button !== 0 ||
    event.ctrlKey ||
    event.metaKey ||
    event.shiftKey ||
    event.altKey
  ) {
    return
  }
  event.preventDefault()
  openModal(link.href, link)
})

const isModal = (event) => dialog && event.detail.ctx?.target === dialog

document.addEventListener("htmx:after:swap", (event) => {
  if (!isModal(event)) return
  if (!dialog.open) {
    dialog.showModal()
    focusFirstField()
    initial = serialize()
  } else {
    // The form again, with its errors
    focusFirstField()
  }
})

// Saving loads the page the view redirects to (HX-Redirect). This page at
// an anchor (editing a comment goes back to it, GitHub issue #12) would
// only scroll there, showing what was before: it's loaded again, at the
// anchor rather than where it was scrolled to.
const samePage = (url) =>
  url.origin === location.origin &&
  url.pathname === location.pathname &&
  url.search === location.search

document.addEventListener("htmx:after:request", (event) => {
  const redirect = event.detail.ctx.hx?.redirect
  if (!isModal(event) || !redirect) return
  const url = new URL(redirect, location.href)
  if (!url.hash || !samePage(url)) return
  event.preventDefault()
  history.replaceState(history.state, "", url)
  // Not where it was scrolled to: the reloaded page goes to the anchor
  history.scrollRestoration = "manual"
  location.reload()
})
// The reloaded page (the browser scrolls a reload to where it was, or with
// "manual" not at all): at the anchor, then back to the browser's way
if (history.scrollRestoration === "manual") {
  window.addEventListener(
    "load",
    () => {
      const id = decodeURIComponent(location.hash.slice(1))
      if (id) document.getElementById(id)?.scrollIntoView()
      history.scrollRestoration = "auto"
    },
    { once: true },
  )
}

// Refusals of an open form ("busy, try again", 503; gone or moved
// meanwhile, 410; verification round 11, 2026-11-29: the form's page
// opened, empty and without a word) keep the dialog with what was typed and
// say why at the top of the form. Other errors (no permission, a server
// error) show the form's page.
const REFUSED = [410, 503]

document.addEventListener("htmx:after:request", (event) => {
  const ctx = event.detail.ctx
  if (!isModal(event) || ctx.response.status < 400) return
  event.preventDefault()
  if (dialog.open && REFUSED.includes(ctx.response.status)) {
    const form = ctx.sourceElement?.closest?.("form")
    showRefusal(
      form && dialog.contains(form) ? form : dialog.querySelector("form"),
      refusalText(ctx.text),
      { inline: true },
    )
    return
  }
  window.location.href = ctx.request.action
})
document.addEventListener("htmx:error", (event) => {
  if (!isModal(event)) return
  window.location.href = event.detail.ctx.request.action
})
