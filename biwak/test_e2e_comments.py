"""Comments in the browser: posting lands on the comment"""

from biwak.items import operations as ops
from biwak.items.models import Comment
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
