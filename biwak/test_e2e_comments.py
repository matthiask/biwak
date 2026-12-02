"""Comments in the browser: posting and editing land on the comment
(specs/core.md, "Comments")"""

import time

from biwak.items import operations as ops
from biwak.items.models import Comment, Editing
from biwak.test_e2e import E2ETestCase, expect


class CommentsTest(E2ETestCase):
    def setUp(self):
        super().setUp()
        todolist = self.make_list(todos=["Order the banners"])
        self.todo = todolist.children.get()
        # Enough to scroll: the page is taller than the window
        for number in range(12):
            ops.add_comment(
                self.todo,
                author=self.ada,
                content=f"Comment {number}\n\n" + "A line.\n\n" * 4,
            )

    def test_posting_lands_on_the_comment(self):
        page = self.page
        self.goto(page, self.todo)
        form = page.locator("form:has(input[name=form][value=comment])")
        self.set_markdown(form.locator("textarea[name=content]"), "The new one")
        form.get_by_role("button", name="Add comment").click()
        comment = Comment.objects.get(content="The new one")
        card = page.locator(f"#comment-{comment.pk}")
        expect(card).to_contain_text("The new one")
        page.wait_for_url(f"**#comment-{comment.pk}")
        self.wait_for_editors(page)
        expect(card).to_be_in_viewport()

    def test_editing_lands_on_the_comment(self):
        """Saving the modal loads the page again at the comment, also when
        the page is at that comment already (the redirect is the same
        address with the comment's anchor)"""
        comment = Comment.objects.filter(item=self.todo).order_by("pk")[3]
        page = self.page
        for start in ["", f"#comment-{comment.pk}"]:
            self.goto(page, self.todo.get_absolute_url() + start)
            card = page.locator(f"#comment-{comment.pk}")
            card.locator(".wb-comment-menu > summary").click()
            card.get_by_role("link", name="Edit comment…").click()
            dialog = page.get_by_role("dialog", name="Edit comment")
            expect(dialog).to_be_visible()
            text = f"Changed from {start or 'the top'}"
            self.set_markdown(dialog.locator("textarea[name=content]"), text)
            dialog.get_by_role("button", name="Save").click()
            expect(card).to_contain_text(text)
            expect(card.locator(".wb-edited")).to_have_text("edited")
            expect(dialog).to_be_hidden()
            page.wait_for_url(f"**#comment-{comment.pk}")
            self.wait_for_editors(page)
            expect(card).to_be_in_viewport()

    def test_the_edit_form_holds_the_comment(self):
        """Open, the comment's boxes aren't ticked; Cancel and Escape give
        it back (frontend/editing.js, verification round 12)"""
        comment = Comment.objects.filter(item=self.todo).order_by("pk")[3]
        page = self.page
        self.goto(page, self.todo)
        card = page.locator(f"#comment-{comment.pk}")
        dialog = page.get_by_role("dialog", name="Edit comment")
        for close in [
            lambda: dialog.get_by_role("button", name="Cancel").click(),
            lambda: page.keyboard.press("Escape"),
        ]:
            card.locator(".wb-comment-menu > summary").click()
            card.get_by_role("link", name="Edit comment…").click()
            expect(dialog).to_be_visible()
            self.assertTrue(Editing.objects.filter(comment=comment).exists())
            close()
            expect(dialog).to_be_hidden()
            # The release is a beacon: the server gets it a moment later
            for _ in range(50):
                if not Editing.objects.exists():
                    break
                time.sleep(0.1)
            self.assertFalse(Editing.objects.exists())
        self.assertEqual(self.errors, [])

    def test_deleting(self):
        comment = Comment.objects.filter(item=self.todo).order_by("pk")[3]
        page = self.page
        self.goto(page, self.todo)
        card = page.locator(f"#comment-{comment.pk}")
        card.locator(".wb-comment-menu > summary").click()
        card.get_by_role("link", name="Delete comment…").click()
        dialog = page.get_by_role("dialog", name="Delete comment")
        dialog.get_by_role("button", name="Delete comment").click()
        expect(card).to_contain_text("Deleted comment")
        expect(card.locator(".wb-comment-menu > summary")).to_have_count(0)
        page.wait_for_url(f"**#comment-{comment.pk}")
        expect(card).to_be_in_viewport()
