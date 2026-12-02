// Inviting several people at once (specs/activation.md, "Inviting",
// projects/invite.html): "Add another" adds a row to the formset from its
// <template>, numbered after the others, and focuses its address. Without
// JavaScript the button stays hidden and the form has a few empty rows.
// Leaving an address fills in the row's organization and the
// role from its domain ("Filled in from the address", invite_address), as
// long as the inviter hasn't changed those fields in that row; the same in
// the new-project modal's rows (projects/project_new.html), without a role.
// The address of somebody the inviter may know fills in their name too
// ("Filled in from a person"): only into an empty name field or one this
// script filled, so a name typed (or sent back with the form's errors)
// stays; another address takes the name it filled away again. A known
// colleague's row says "Staff", their role, also where the form says
// "Staff (external)" (staff_label).

function show(root) {
  for (const button of root.querySelectorAll?.("[data-invite-add]") ?? [])
    button.hidden = false
}

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-invite-add]")
  if (!button) return
  const fieldset = button.closest("[data-invite-rows]")
  const form = fieldset.closest("form")
  const total = form.querySelector("[name$=-TOTAL_FORMS]")
  const max = form.querySelector("[name$=-MAX_NUM_FORMS]")
  const index = Number.parseInt(total.value, 10) || 0
  if (max && index >= Number.parseInt(max.value, 10)) return
  const template = fieldset.querySelector("template[data-invite-template]")
  const holder = document.createElement("template")
  holder.innerHTML = template.innerHTML.replaceAll("__prefix__", index)
  const row = holder.content.firstElementChild
  const rows = fieldset.querySelectorAll("[data-invite-row]")
  ;(rows[rows.length - 1] || template).after(row)
  total.value = index + 1
  row.querySelector("input")?.focus()
})

// The fields the inviter changed: setting a value from the script fires no
// events, so every input or change event is the inviter's
const touched = new WeakSet()
// The latest lookup per row: an older answer arriving later is ignored
const latest = new WeakMap()
// The names this script filled in, per field
const filled = new WeakMap()

// The organization field's value: the name in the invite form's text field;
// in the new-project rows' select the organization if it's one of those
// involved, else the empty choice (by the address's domain)
function organizationValue(field, organization) {
  if (field.tagName !== "SELECT") return organization?.name ?? ""
  const id = String(organization?.id ?? "")
  return [...field.options].some((option) => option.value === id) ? id : ""
}

document.addEventListener("input", (event) => {
  if (event.target.closest("[data-invite-row]")) touched.add(event.target)
})

document.addEventListener("change", async (event) => {
  const field = event.target
  const row = field.closest("[data-invite-row]")
  if (!row) return
  touched.add(field)
  if (!field.name.endsWith("-email")) return
  const url = new URL(
    row.closest("[data-invite-address]").dataset.inviteAddress,
    location.href,
  )
  url.searchParams.set("email", field.value)
  const lookup = {}
  latest.set(row, lookup)
  const response = await fetch(url, { headers: { Accept: "application/json" } })
  if (!response.ok || latest.get(row) !== lookup) return
  const {
    organization,
    role,
    name,
    staff_label: staffLabel,
  } = await response.json()
  if (latest.get(row) !== lookup) return
  const fullName = row.querySelector("[name$=-full_name]")
  if (
    fullName &&
    !touched.has(fullName) &&
    (!fullName.value || fullName.value === filled.get(fullName))
  ) {
    fullName.value = name ?? ""
    filled.set(fullName, fullName.value)
  }
  const org = row.querySelector("[name$=-organization]")
  const isClient = row.querySelector("[name$=-is_client]")
  // Rows without the role invite clients (the new project's): a staff
  // organization (an external one) isn't theirs
  const fits = isClient || role !== "staff"
  if (org && !touched.has(org))
    org.value = organizationValue(org, fits ? organization : null)
  if (isClient && role && !touched.has(isClient))
    isClient.value = role === "staff" ? "" : "1"
  // A known colleague's role says "Staff", not the form's "Staff
  // (external)" (staff_label); other addresses get the form's label back
  const staff = isClient?.querySelector('option[value=""]')
  if (staff) {
    staff.dataset.label ??= staff.textContent
    staff.textContent = staffLabel ?? staff.dataset.label
  }
})

show(document)
// The form in a modal
document.addEventListener("htmx:after:process", (event) => show(event.target))
