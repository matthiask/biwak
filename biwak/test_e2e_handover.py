"""Selecting to-dos and assigning them at once in the browser
(frontend/select-rows.js, specs/handover.md): Ctrl- and Shift-click, x and
Shift+arrows, Shift+x completing, the bar and the "Assign…" modal"""

import re

from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.test_e2e import E2ETestCase, expect
from biwak.test_utils import project


SELECTED = re.compile(r"\bis-selected\b")


class SelectingTodosTest(E2ETestCase):
    def setUp(self):
        super().setUp()
        self.todolist = self.make_list(
            "Launch",
            visible=True,
            groups=["Later"],
            todos=["One", "Two", "Three", ("Four", "Later")],
        )

    def row(self, page, title):
        return page.locator("[data-select-row]", has_text=title)

    def todo(self, title):
        return Item.objects.get(title=title)

    def test_the_mouse_on_a_list(self):
        page = self.page
        self.goto(page, self.todolist)
        bar = page.locator("[data-row-selection-bar]")
        expect(bar).to_be_hidden()
        title = self.row(page, "One").locator("[data-kb-open]")
        title.click(modifiers=["ControlOrMeta"])
        expect(bar).to_contain_text("1 selected")
        expect(self.row(page, "One")).to_have_class(SELECTED)
        # Shift-click: the range from the last one, across groups
        self.row(page, "Four").locator("[data-kb-open]").click(modifiers=["Shift"])
        expect(bar).to_contain_text("4 selected")
        # Ctrl-click takes one out; still on the page
        self.row(page, "Two").locator("[data-kb-open]").click(
            modifiers=["ControlOrMeta"]
        )
        expect(bar).to_contain_text("3 selected")
        self.assertTrue(page.url.endswith(self.todolist.get_absolute_url()))
        # Escape deselects
        page.keyboard.press("Escape")
        expect(bar).to_be_hidden()
        # So does "Deselect"
        title.click(modifiers=["ControlOrMeta"])
        bar.get_by_role("button", name="Deselect").click()
        expect(bar).to_be_hidden()
        expect(page.locator(".is-selected")).to_have_count(0)
        # A plain click opens the to-do as always
        title.click()
        page.wait_for_url(f"**{self.todo('One').get_absolute_url()}")
        self.assertEqual(self.errors, [])

    def test_grips_count_too(self):
        """Clicking grips selects for dragging with the same class: the bar
        counts them, and clicking the bar doesn't deselect them"""
        page = self.page
        self.goto(page, self.todolist)
        bar = page.locator("[data-row-selection-bar]")
        self.row(page, "One").locator("[data-handle]").click()
        expect(bar).to_contain_text("1 selected")
        bar.locator("[data-selection-count]").click()
        expect(bar).to_contain_text("1 selected")
        page.keyboard.press("Escape")
        expect(bar).to_be_hidden()
        expect(page.locator(".is-selected")).to_have_count(0)

    def test_the_keyboard(self):
        page = self.page
        self.goto(page, self.todolist)
        bar = page.locator("[data-row-selection-bar]")
        page.keyboard.press("j")
        page.keyboard.press("x")
        expect(bar).to_contain_text("1 selected")
        expect(self.row(page, "One")).to_have_class(SELECTED)
        page.keyboard.press("x")
        expect(bar).to_be_hidden()
        # Shift with the arrows selects on
        page.keyboard.press("x")
        page.keyboard.press("Shift+ArrowDown")
        page.keyboard.press("Shift+ArrowDown")
        expect(bar).to_contain_text("3 selected")
        expect(page.locator(".wb-kb-current")).to_contain_text("Three")
        page.keyboard.press("Shift+ArrowUp")
        expect(bar).to_contain_text("2 selected")
        # x didn't complete anything; Shift+x does
        self.assertFalse(self.todo("One").todo.is_completed)
        page.keyboard.press("Shift+x")
        # Answered: the row stays a moment, no longer selectable
        # (frontend/celebrate.js), its form no longer busy
        expect(
            page.locator(".wb-todo:not([data-select-row])", has_text="Two").locator(
                "form:not([data-busy])"
            )
        ).to_have_count(1)
        self.assertTrue(self.todo("Two").todo.is_completed)
        self.assertEqual(self.errors, [])

    def test_the_focused_row_with_shortcuts_off(self):
        """x and Shift+arrows act on the focused row whatever the setting,
        like a focused tile's x; the single keys elsewhere don't"""
        self.ada.keyboard_shortcuts = False
        self.ada.save()
        page = self.page
        self.goto(page, self.todolist)
        bar = page.locator("[data-row-selection-bar]")
        page.keyboard.press("x")
        expect(bar).to_be_hidden()
        self.row(page, "One").locator("[data-kb-open]").focus()
        page.keyboard.press("x")
        expect(bar).to_contain_text("1 selected")
        page.keyboard.press("Shift+ArrowDown")
        expect(bar).to_contain_text("2 selected")
        expect(self.row(page, "Two").locator("[data-kb-open]")).to_be_focused()
        # Shift+x completes only with the shortcuts on
        page.keyboard.press("Shift+x")
        self.assertFalse(self.todo("Two").todo.is_completed)
        self.assertEqual(self.errors, [])

    def test_assigning_on_the_todos_page(self):
        page = self.page
        self.goto(page, "/todos/?assignee=anybody")
        bar = page.locator("[data-row-selection-bar]")
        self.row(page, "One").locator("[data-kb-open]").click(
            modifiers=["ControlOrMeta"]
        )
        self.row(page, "Three").locator("[data-kb-open]").click(modifiers=["Shift"])
        expect(bar).to_contain_text("3 selected")
        bar.get_by_role("link", name="Assign…").click()
        dialog = page.get_by_role("dialog", name="Assign…")
        expect(dialog).to_contain_text("3 to-dos")
        dialog.locator(".wb-picker-input").click()
        dialog.locator(".wb-picker-list li", has_text="Cleo").click()
        dialog.get_by_role("button", name="Assign").click()
        expect(self.row(page, "One")).to_contain_text("Cleo")
        self.assertTrue(page.url.endswith("/todos/?assignee=anybody"))
        for title in ["One", "Two", "Three"]:
            self.assertEqual(list(self.todo(title).todo.assignees.all()), [self.cleo])
        self.assertEqual(list(self.todo("Four").todo.assignees.all()), [])
        self.assertEqual(self.errors, [])

    def test_a_client_assigns_too(self):
        page = self.login(self.cleo)
        self.goto(page, self.todolist)
        page.keyboard.press("j")
        page.keyboard.press("x")
        page.keyboard.press("Shift+ArrowDown")
        bar = page.locator("[data-row-selection-bar]")
        expect(bar).to_contain_text("2 selected")
        bar.get_by_role("link", name="Assign…").click()
        dialog = page.get_by_role("dialog", name="Assign…")
        expect(dialog).to_contain_text("2 to-dos")
        expect(
            dialog.get_by_label("Instead of the current assignees")
        ).not_to_be_checked()

    def test_on_the_board(self):
        ops.update_list(self.todolist, actor=self.ada, view="board")
        page = self.page
        self.goto(page, self.todolist)
        bar = page.locator("[data-row-selection-bar]")
        self.row(page, "One").locator("[data-kb-open]").click(
            modifiers=["ControlOrMeta"]
        )
        self.row(page, "Four").locator("[data-kb-open]").click(
            modifiers=["ControlOrMeta"]
        )
        expect(bar).to_contain_text("2 selected")

    def test_moving_from_the_bar(self):
        page = self.page
        self.goto(page, self.todolist)
        bar = page.locator("[data-row-selection-bar]")
        self.row(page, "One").locator("[data-kb-open]").click(
            modifiers=["ControlOrMeta"]
        )
        self.row(page, "Two").locator("[data-kb-open]").click(
            modifiers=["ControlOrMeta"]
        )
        bar.get_by_role("link", name="Move…").click()
        dialog = page.get_by_role("dialog", name="Move…")
        expect(dialog).to_contain_text("2 to-dos")
        dialog.get_by_label("List and group").select_option(label="Launch / Later")
        dialog.get_by_role("button", name="Move").click()
        expect(
            page.locator("[data-group-item]", has_text="Later").locator("[data-todo]")
        ).to_have_count(3)
        self.assertTrue(page.url.endswith(self.todolist.get_absolute_url()))
        self.assertEqual(
            self.order(self.todolist),
            [("Three", None), ("Four", "Later"), ("One", "Later"), ("Two", "Later")],
        )
        self.assertEqual(self.errors, [])

    def test_dating_from_the_bar(self):
        page = self.page
        self.goto(page, "/todos/?assignee=anybody")
        bar = page.locator("[data-row-selection-bar]")
        self.row(page, "One").locator("[data-kb-open]").click(
            modifiers=["ControlOrMeta"]
        )
        self.row(page, "Three").locator("[data-kb-open]").click(modifiers=["Shift"])
        bar.get_by_role("link", name="Due date…").click()
        dialog = page.get_by_role("dialog", name="Due date…")
        expect(dialog).to_contain_text("3 to-dos")
        # Only the field of the choice: none for "Remove"
        date = dialog.get_by_label("Due date", exact=True)
        days = dialog.get_by_label("Days", exact=True)
        expect(date).to_be_visible()
        expect(days).to_be_hidden()
        dialog.get_by_label("Move by").check()
        expect(date).to_be_hidden()
        expect(days).to_be_visible()
        dialog.get_by_label("Remove").check()
        expect(date).to_be_hidden()
        expect(days).to_be_hidden()
        dialog.get_by_label("Set a date").check()
        expect(days).to_be_hidden()
        date.fill("2030-12-20")
        dialog.get_by_role("button", name="Save").click()
        expect(self.row(page, "One")).to_contain_text("20")
        self.assertTrue(page.url.endswith("/todos/?assignee=anybody"))
        for title in ["One", "Two", "Three"]:
            self.assertEqual(self.todo(title).todo.due_on.isoformat(), "2030-12-20")
        self.assertIsNone(self.todo("Four").todo.due_on)
        self.assertEqual(self.errors, [])

    def test_moving_to_another_project(self):
        """Choosing the project shows its lists at once (htmx); who's added
        is said first, in the dialog"""
        shop = project("Shop", members=[self.ada], all_access=False)
        orders = ops.create_list(project=shop, title="Orders", creator=self.ada)
        ops.assign(self.todo("One"), [self.bob], actor=self.ada)
        page = self.page
        self.goto(page, self.todolist)
        bar = page.locator("[data-row-selection-bar]")
        self.row(page, "One").locator("[data-kb-open]").click(
            modifiers=["ControlOrMeta"]
        )
        self.row(page, "Two").locator("[data-kb-open]").click(
            modifiers=["ControlOrMeta"]
        )
        bar.get_by_role("link", name="Move…").click()
        dialog = page.get_by_role("dialog", name="Move…")
        field = dialog.get_by_role("combobox", name="Project")
        expect(field).to_have_value("Website")
        field.click()
        field.fill("sho")
        dialog.get_by_role("option", name="Shop").click()
        target = dialog.get_by_label("List and group")
        expect(target.locator("option", has_text="Orders")).to_have_count(1)
        expect(target.locator("option", has_text="Launch")).to_have_count(0)
        dialog.get_by_role("button", name="Move").click()
        expect(dialog.locator("[data-dropped]")).to_contain_text(
            "Bob Example will be added to Shop."
        )
        dialog.get_by_role("button", name="Move").click()
        expect(dialog).to_be_hidden()
        for title in ["One", "Two"]:
            self.assertEqual(self.todo(title).parent_id, orders.pk)
        self.assertEqual(self.errors, [])
