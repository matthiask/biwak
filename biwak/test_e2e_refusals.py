"""Error answers to what the page sends (frontend/refusals.js, modal.js,
checklist.js; found 2026-11-29, verification round 11): nothing is
swapped in, the form keeps what was typed and the refusal says why"""

from unittest import mock

from biwak.items import operations as ops
from biwak.projects.locks import Busy
from biwak.public_links import operations as link_ops
from biwak.reactions import operations as reaction_ops
from biwak.test_e2e import E2ETestCase, expect


BUSY = "Somebody else is changing this right now. Please try again in a moment."
GONE = "This isn’t here anymore: it was trashed, or you can’t see it anymore."


def raising(exc):
    def refuse(*args, **kwargs):
        raise exc

    return refuse


class RefusalsTest(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.todolist = ops.create_list(
            project=self.project, title="Camp", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(
            todolist=self.todolist,
            title="Order the tent",
            creator=self.ada,
            notes="Two *poles*\n\n- [ ] pegs",
        )

    def edit_todo(self):
        page = self.page
        self.goto(page, self.todo)
        page.locator("#live-text .wb-markdown em").click()
        form = page.locator("#live-text form[data-view-edit-form]")
        expect(form).to_be_visible()
        page.locator("#live-text input[name=title]").fill("Order the big tent")
        return form

    def test_an_in_place_edit_answered_busy_then_saved(self):
        form = self.edit_todo()
        with mock.patch.object(ops, "update_todo_and_carrier", raising(Busy())):
            form.locator("button[type=submit]").first.click()
            expect(form.get_by_role("alert")).to_have_text(BUSY)
        # The form stays, with what was typed
        expect(form).to_be_visible()
        expect(form.locator("input[name=title]")).to_have_value("Order the big tent")
        self.todo.refresh_from_db()
        self.assertEqual(self.todo.title, "Order the tent")
        # Trying again saves, the refusal goes
        form.locator("button[type=submit]").first.click()
        expect(self.page.locator("#live-text form[data-view-edit-form]")).to_have_count(
            0
        )
        expect(self.page.locator("#live-header")).to_contain_text("Order the big tent")
        expect(self.page.get_by_role("alert")).to_have_count(0)

    def test_an_in_place_edit_answered_gone(self):
        form = self.edit_todo()
        with mock.patch.object(ops, "update_todo_and_carrier", raising(ops.Gone())):
            form.locator("button[type=submit]").first.click()
            expect(form.get_by_role("alert")).to_have_text(GONE)
        expect(form.locator("input[name=title]")).to_have_value("Order the big tent")

    def test_a_reaction_answered_busy(self):
        page = self.page
        self.goto(page, self.todo)
        reactions = page.locator(".wb-reactions").first
        reactions.locator(".wb-reaction-add summary").click()
        with mock.patch.object(reaction_ops, "add_reaction", raising(Busy())):
            reactions.locator("button", has_text="🎉").click()
            refusal = page.locator(".wb-refusal")
            expect(refusal).to_have_text(BUSY)
        expect(page.locator(".wb-reactions")).to_have_count(1)
        # A click takes it away
        refusal.click()
        expect(refusal).to_have_count(0)

    def test_a_checklist_tick_answered_busy(self):
        page = self.page
        self.goto(page, self.todo)
        box = page.locator(".wb-checklist input.task-list-item-checkbox").first
        with mock.patch.object(ops, "tick", raising(Busy())):
            box.check()
            expect(page.locator(".wb-tick-note")).to_have_text(BUSY)
        expect(box).not_to_be_checked()
        expect(box).to_be_enabled()

    def test_stop_on_the_page_of_public_links_answered_busy(self):
        page = self.page
        link_ops.create_public_link(self.todo, days=1, actor=self.ada)
        self.goto(page, "/public-links/")
        rows = page.locator("[data-public-link]")
        with mock.patch.object(link_ops, "stop_public_link", raising(Busy())):
            rows.first.get_by_role("button", name="Stop sharing").click()
            expect(page.locator(".wb-refusal")).to_have_text(BUSY)
        expect(rows).to_have_count(1)

    def test_a_modal_form_answered_busy(self):
        page = self.page
        self.goto(page, self.project)
        page.get_by_role("link", name="New list").click()
        dialog = page.get_by_role("dialog", name="New list")
        expect(dialog).to_be_visible()
        dialog.locator("[name=title]").fill("Launch plan")
        with mock.patch.object(ops, "create_list", raising(Busy())):
            dialog.get_by_role("button", name="Add list").click()
            expect(dialog.get_by_role("alert")).to_have_text(BUSY)
        expect(dialog).to_be_visible()
        expect(dialog.locator("[name=title]")).to_have_value("Launch plan")
        self.assertTrue(page.url.endswith(self.project.get_absolute_url()))
        # Trying again adds it
        dialog.get_by_role("button", name="Add list").click()
        expect(page.get_by_role("heading", name="Launch plan")).to_be_visible()

    def test_stop_in_the_share_dialog_answered_gone(self):
        page = self.page
        link_ops.create_public_link(self.todo, days=1, actor=self.ada)
        self.goto(page, self.todo)
        page.locator("summary", has_text="More").click()
        page.get_by_role("link", name="Share…").click()
        dialog = page.get_by_role("dialog", name="Share “Order the tent”")
        expect(dialog).to_be_visible()
        with mock.patch.object(link_ops, "stop_public_link", raising(ops.MovedAway())):
            dialog.get_by_role("button", name="Stop sharing").click()
            expect(dialog.get_by_role("alert")).to_have_text(
                "It was moved to another project meanwhile: nothing was changed."
            )
        expect(dialog.locator("#public-link")).to_have_count(1)
