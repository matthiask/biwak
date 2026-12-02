"""The combobox in front of long selects in the browser
(frontend/combobox.js, specs/ui.md, "Forms")"""

import re

from biwak.test_e2e import E2ETestCase, expect
from biwak.test_utils import external, organization, person


class ComboboxTest(E2ETestCase):
    def test_filtering_and_choosing_with_the_keyboard(self):
        dora = person("Dora", client=True)
        person("Eve", client=True, organization="Other Client Ltd")
        page = self.page
        self.goto(page, f"/projects/{self.project.pk}/people/")
        page.get_by_role("link", name="Add someone").click()
        dialog = page.get_by_role("dialog", name="Add someone")
        field = dialog.get_by_role("combobox", name="Person")
        expect(field).to_be_visible()
        # The hidden select isn't a second, nameless one for screen readers
        expect(dialog.get_by_role("combobox")).to_have_count(1)
        listbox = dialog.get_by_role("listbox")
        expect(listbox).to_be_hidden()

        # A click lists everybody, with their organization
        field.click()
        expect(listbox).to_be_visible()
        expect(
            listbox.get_by_role("option", name="Bob Example · Our organization")
        ).to_be_visible()
        options = listbox.get_by_role("option")
        expect(options.filter(has_text="Example Client Ltd")).to_have_count(1)
        # Words anywhere: the organization and the name, in any order
        field.fill("client dora")
        expect(options).to_have_count(1)
        expect(options).to_have_text("Dora Example · Example Client Ltd")
        # The address finds people too
        field.fill("eve@")
        expect(options).to_have_text("Eve Example · Other Client Ltd")
        field.fill("nobody here")
        expect(options).to_have_count(0)
        expect(listbox).to_contain_text("Nothing found")

        # Escape closes the list, not the dialog
        field.press("Escape")
        expect(listbox).to_be_hidden()
        expect(dialog).to_be_visible()

        # The arrow keys move, Enter chooses without submitting
        field.fill("example client")
        field.press("ArrowDown")
        field.press("ArrowUp")
        expect(options).to_have_count(2)
        expect(options.first).to_have_class(re.compile(r"\bactive\b"))
        field.press("Enter")
        expect(listbox).to_be_hidden()
        expect(field).to_have_value("Dora Example · Example Client Ltd")
        expect(dialog).to_be_visible()
        dialog.get_by_role("button", name="Add").click()
        # The people page again, with Dora under her organization
        expect(dialog).to_be_hidden()
        expect(
            page.locator('[data-people-group="client"] .wb-person-link').filter(
                has_text="Dora Example"
            )
        ).to_be_visible()
        self.assertTrue(self.project.is_member(dora))
        self.assertEqual(self.errors, [])


class InviteRowsTest(E2ETestCase):
    """ "Add another" of the invite form (frontend/invite.js,
    specs/activation.md, "Inviting")"""

    def test_adding_rows(self):
        page = self.page
        self.goto(page, f"/projects/{self.project.pk}/people/")
        page.get_by_role("link", name="Invite by email").click()
        dialog = page.get_by_role("dialog", name="Invite people")
        emails = dialog.get_by_role("textbox", name="Email")
        expect(emails).to_have_count(3)
        dialog.get_by_role("button", name="Add another").click()
        expect(emails).to_have_count(4)
        expect(emails.nth(3)).to_be_focused()
        names = dialog.get_by_role("textbox", name="Name")
        emails.nth(0).fill("dora@example.net")
        names.nth(0).fill("Dora Example")
        emails.nth(3).fill("eve@example.net")
        names.nth(3).fill("Eve Example")
        dialog.get_by_role("button", name="Invite").click()
        expect(dialog).to_be_hidden()
        expect(page.locator(".wb-person-link", has_text="Eve Example")).to_be_visible()
        self.assertTrue(
            self.project.memberships.filter(user__email="dora@example.net").exists()
        )
        self.assertEqual(self.errors, [])

    def add_domain(self, name, domain):
        # Cleo's organization exists already (setUp)
        org = organization(name)
        org.domains = [domain]
        org.save()

    def open_form(self, page):
        self.goto(page, f"/projects/{self.project.pk}/people/")
        page.get_by_role("link", name="Invite by email").click()
        return page.get_by_role("dialog", name="Invite people")

    def test_filled_in_from_the_address(self):
        organization("Our organization", is_own=True, domains=["ours.example"])
        self.add_domain("Example Client Ltd", "client.example")
        organization("Other Client Ltd", domains=["other.example"])
        root = person("Root", is_admin=True)
        page = self.login(root)
        dialog = self.open_form(page)
        emails = dialog.get_by_role("textbox", name="Email")
        orgs = dialog.get_by_role("combobox", name="Organization")
        roles = dialog.get_by_role("combobox", name="Staff or client")
        expect(roles.nth(0)).to_have_value("1")

        # Leaving the address fills in the organization and the role
        emails.nth(0).fill("bob@ours.example")
        emails.nth(0).press("Tab")
        expect(orgs.nth(0)).to_have_value("Our organization")
        expect(roles.nth(0)).to_have_value("")
        # Another address refills the fields nobody changed
        emails.nth(0).fill("dora@client.example")
        emails.nth(0).press("Tab")
        expect(orgs.nth(0)).to_have_value("Example Client Ltd")
        expect(roles.nth(0)).to_have_value("1")

        # A field changed by hand stays, the other one still follows
        orgs.nth(1).fill("Other Client Ltd")
        emails.nth(1).fill("bob@ours.example")
        emails.nth(1).press("Tab")
        expect(roles.nth(1)).to_have_value("")
        expect(orgs.nth(1)).to_have_value("Other Client Ltd")
        roles.nth(1).select_option("1")
        emails.nth(1).fill("carl@ours.example")
        emails.nth(1).press("Tab")
        emails.nth(0).fill("bob@ours.example")
        emails.nth(0).press("Tab")
        expect(roles.nth(0)).to_have_value("")
        expect(roles.nth(1)).to_have_value("1")
        expect(orgs.nth(1)).to_have_value("Other Client Ltd")

        # Free mail and an unknown domain: no organization, a client
        for email in ["eve@gmail.com", "eve@unknown.example"]:
            emails.nth(0).fill(email)
            emails.nth(0).press("Tab")
            expect(orgs.nth(0)).to_have_value("")
            expect(roles.nth(0)).to_have_value("1")

        # A row added later fills in too
        dialog.get_by_role("button", name="Add another").click()
        emails.nth(3).fill("fay@client.example")
        emails.nth(3).press("Tab")
        expect(orgs.nth(3)).to_have_value("Example Client Ltd")
        self.assertEqual(self.errors, [])

    def test_staff_get_the_role_but_not_the_own_organization(self):
        # Staff invite externals too, own staff are admins' (decided
        # 2026-12-02 by the user, verification round 12)
        organization("Our organization", is_own=True, domains=["ours.example"])
        self.add_domain("Example Client Ltd", "client.example")
        external(organization_name="Example External Agency")
        self.add_domain("Example External Agency", "agency.example")
        dialog = self.open_form(self.page)
        emails = dialog.get_by_role("textbox", name="Email")
        orgs = dialog.get_by_role("combobox", name="Organization")
        roles = dialog.get_by_role("combobox", name="Staff or client")
        expect(roles.nth(0)).to_have_value("1")
        emails.nth(0).fill("paul@agency.example")
        emails.nth(0).press("Tab")
        expect(orgs.nth(0)).to_have_value("Example External Agency")
        expect(roles.nth(0)).to_have_value("")
        emails.nth(0).fill("dora@client.example")
        emails.nth(0).press("Tab")
        expect(orgs.nth(0)).to_have_value("Example Client Ltd")
        expect(roles.nth(0)).to_have_value("1")
        # Not the own organization: staff can't invite into it
        emails.nth(0).fill("bob@ours.example")
        emails.nth(0).press("Tab")
        expect(orgs.nth(0)).to_have_value("")
        self.assertEqual(self.errors, [])

    def test_a_known_colleague_says_staff(self):
        """Not "Staff (external)", the choice of staff who aren't admins
        (decided 2026-12-02 by the user, verification round 13)"""
        external(organization_name="Example External Agency")
        self.add_domain("Example External Agency", "agency.example")
        dialog = self.open_form(self.page)
        emails = dialog.get_by_role("textbox", name="Email")
        roles = dialog.get_by_role("combobox", name="Staff or client")
        selected = roles.nth(0).locator("option:checked")
        emails.nth(0).fill("bob@example.org")
        emails.nth(0).press("Tab")
        expect(selected).to_have_text("Staff")
        emails.nth(0).fill("paul@agency.example")
        emails.nth(0).press("Tab")
        expect(selected).to_have_text("Staff (external)")
        self.assertEqual(self.errors, [])

    def test_new_project_rows_fill_in_too(self):
        """The new-project modal's rows: the domain's organization if it's
        one of those involved and Ada may put people there, no role"""
        self.add_domain("Example Client Ltd", "client.example")
        self.add_domain("Other Client Ltd", "other.example")
        self.add_domain("Third Client Ltd", "third.example")
        external(organization_name="Example External Agency")
        self.add_domain("Example External Agency", "agency.example")
        page = self.page
        self.goto(page, "/projects/")
        page.get_by_role("link", name="New project").click()
        dialog = page.get_by_role("dialog", name="New project")
        dialog.locator("[name=name]").fill("Camp")
        for name in [
            "Example Client Ltd",
            "Other Client Ltd",
            "Example External Agency",
        ]:
            dialog.get_by_label(name, exact=True).check()
        dialog.get_by_role("button", name="Continue").click()
        emails = dialog.get_by_role("textbox", name="Email")
        orgs = dialog.get_by_role("combobox", name="Organization")
        expect(emails).to_have_count(3)
        expect(dialog.get_by_role("combobox", name="Staff or client")).to_have_count(0)
        client = str(organization("Example Client Ltd").pk)
        other = str(organization("Other Client Ltd").pk)

        emails.nth(0).fill("dora@client.example")
        emails.nth(0).press("Tab")
        expect(orgs.nth(0)).to_have_value(client)
        # Not involved, an external organization (the rows invite
        # clients, who don't fit it), free mail: by the address's domain
        for email in ["eve@third.example", "paul@agency.example", "eve@gmail.com"]:
            emails.nth(0).fill(email)
            emails.nth(0).press("Tab")
            expect(orgs.nth(0)).to_have_value("")
        # A choice by hand stays
        orgs.nth(1).select_option(other)
        emails.nth(1).fill("fay@client.example")
        emails.nth(1).press("Tab")
        emails.nth(0).fill("gus@client.example")
        emails.nth(0).press("Tab")
        expect(orgs.nth(0)).to_have_value(client)
        expect(orgs.nth(1)).to_have_value(other)
        self.assertEqual(self.errors, [])

    def test_a_known_person_fills_in_name_and_organization(self):
        """Somebody Ada may know fills in their name and organization
        (specs/activation.md, "Filled in from a person"); a name typed
        stays, the one filled in goes with another address"""
        self.add_domain("Example Client Ltd", "client.example")
        page = self.page
        dialog = self.open_form(page)
        emails = dialog.get_by_role("textbox", name="Email")
        names = dialog.get_by_role("textbox", name="Name")
        orgs = dialog.get_by_role("combobox", name="Organization")

        emails.nth(0).fill("CLEO@example.org")
        emails.nth(0).press("Tab")
        expect(names.nth(0)).to_have_value("Cleo Example")
        expect(orgs.nth(0)).to_have_value("Example Client Ltd")
        # Somebody unknown: the name filled in goes again, the domain's
        # organization follows
        emails.nth(0).fill("dora@client.example")
        emails.nth(0).press("Tab")
        expect(names.nth(0)).to_have_value("")
        expect(orgs.nth(0)).to_have_value("Example Client Ltd")
        # A name typed first stays
        names.nth(1).fill("Cleo E.")
        emails.nth(1).fill("cleo@example.org")
        emails.nth(1).press("Tab")
        expect(orgs.nth(1)).to_have_value("Example Client Ltd")
        expect(names.nth(1)).to_have_value("Cleo E.")
        # A name filled in can be changed, and then stays
        emails.nth(0).fill("bob@example.org")
        emails.nth(0).press("Tab")
        expect(names.nth(0)).to_have_value("Bob Example")
        names.nth(0).fill("Robert Example")
        emails.nth(0).fill("eve@client.example")
        emails.nth(0).press("Tab")
        expect(orgs.nth(0)).to_have_value("Example Client Ltd")
        expect(names.nth(0)).to_have_value("Robert Example")

        # Inviting Bob with what was filled in: added, his name kept
        names.nth(1).fill("")
        emails.nth(1).fill("")
        orgs.nth(1).fill("")
        emails.nth(0).fill("bob@example.org")
        emails.nth(0).press("Tab")
        names.nth(0).fill("Bob Example")
        dialog.get_by_role("button", name="Invite").click()
        expect(dialog).to_be_hidden()
        self.assertTrue(self.project.memberships.filter(user=self.bob).exists())
        self.assertEqual(self.errors, [])

    def test_new_project_rows_fill_in_a_known_person(self):
        self.add_domain("Example Client Ltd", "client.example")
        dora = person("Dora", client=True)
        page = self.page
        self.goto(page, "/projects/")
        page.get_by_role("link", name="New project").click()
        dialog = page.get_by_role("dialog", name="New project")
        dialog.locator("[name=name]").fill("Camp")
        dialog.get_by_label("Example Client Ltd", exact=True).check()
        dialog.get_by_role("button", name="Continue").click()
        emails = dialog.get_by_role("textbox", name="Email")
        # The project's name is a "Name" too
        name = dialog.locator("[name=invite-0-full_name]")
        orgs = dialog.get_by_role("combobox", name="Organization")
        emails.nth(0).fill(dora.email)
        emails.nth(0).press("Tab")
        expect(name).to_have_value("Dora Example")
        expect(orgs.nth(0)).to_have_value(str(dora.organization_id))
        self.assertEqual(self.errors, [])


class OrganizationFieldTest(E2ETestCase):
    """The organization field (biwak/organizations/forms.py): a text field
    whose names the combobox finds by words anywhere; a new name stays as
    typed and is created after confirming"""

    def setUp(self):
        super().setUp()
        organization("Zebra Clients")
        organization("Alpine Agency")
        self.dora = person("Dora", client=True, organization="Example Client Ltd")

    def open(self):
        page = self.page
        self.goto(page, "/people/")
        page.get_by_role("link", name="Change the organization of Dora Example").click()
        dialog = page.get_by_role("dialog", name="The organization of Dora Example")
        return dialog, dialog.get_by_role("combobox", name="Organization")

    def test_finding_and_choosing(self):
        dialog, field = self.open()
        expect(field).to_have_value("Example Client Ltd")
        listbox = dialog.get_by_role("listbox")
        options = listbox.get_by_role("option")
        # Words anywhere, not only the start
        field.fill("clients zeb")
        expect(options).to_have_count(1)
        expect(options).to_have_text("Zebra Clients")
        # Escape closes the list, not the dialog, keeping what was typed
        field.press("Escape")
        expect(listbox).to_be_hidden()
        expect(dialog).to_be_visible()
        expect(field).to_have_value("clients zeb")
        field.fill("agency")
        field.press("ArrowDown")
        field.press("Enter")
        expect(listbox).to_be_hidden()
        expect(field).to_have_value("Alpine Agency")
        dialog.get_by_role("button", name="Save").click()
        expect(dialog).to_be_hidden()
        self.dora.refresh_from_db()
        self.assertEqual(self.dora.organization.name, "Alpine Agency")
        self.assertEqual(self.errors, [])

    def test_a_new_name_stays(self):
        """Enter without choosing submits what was typed, even when it's the
        start of an existing name"""
        dialog, field = self.open()
        field.fill("Zebra")
        expect(dialog.get_by_role("option", name="Zebra Clients")).to_be_visible()
        field.press("Enter")
        expect(dialog.get_by_label("Create “Zebra”?")).to_be_visible()
        expect(field).to_have_value("Zebra")
        dialog.get_by_label("Create “Zebra”?").check()
        dialog.get_by_role("button", name="Save").click()
        expect(dialog).to_be_hidden()
        self.dora.refresh_from_db()
        self.assertEqual(self.dora.organization.name, "Zebra")
        self.assertEqual(self.errors, [])
