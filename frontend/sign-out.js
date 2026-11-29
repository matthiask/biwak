// Signing out: one listener on every sign-out form runs each step, clearing
// the docs kept in the browser (frontend/stored-docs.js, specs/connection.md)
// and ending pushes on this device (frontend/push.js, specs/web-push.md),
// then posts the form once (found 2026-11-29, verification round 6: each
// step's own listener posted it, the first one without push_endpoint).
import { unsubscribeOnSignOut } from "./push.js"
import { clearStoredDocs, leaving } from "./stored-docs.js"

// Every sign-out form; signed in, the page names the URL (data-sign-out)
function isSignOut(form) {
  if (!(form instanceof HTMLFormElement)) return false
  const signOut = document.body.dataset.signOut
  return (
    (signOut &&
      new URL(form.action, window.location.href).pathname === signOut) ||
    form.matches('form[action$="/logout/"]')
  )
}

document.addEventListener("submit", (event) => {
  const form = event.target
  if (event.defaultPrevented || !isSignOut(form)) return
  event.preventDefault()
  // Once, also when clicked again meanwhile
  if (form.dataset.signingOut) return
  form.dataset.signingOut = "1"
  leaving.now = true
  Promise.allSettled([
    Promise.race([
      clearStoredDocs(),
      new Promise((resolve) => setTimeout(resolve, 2000)),
    ]),
    unsubscribeOnSignOut(form),
  ]).then(() => form.submit())
})
