"""Editing and deleting comments, by their author only (decided 2026-12-02,
GitHub issue #12, specs/core.md, "Comments"): the operations, the pages,
the API, search and what stays as it was"""

import datetime as dt
from unittest.mock import patch

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from biwak.accounts.models import APIToken
from biwak.activity.models import Event, Mention, Notification, Subscription
from biwak.activity.notify import notify
from biwak.activity.operations import subscribe
from biwak.collab import live, ytext
from biwak.files.models import Attachment
from biwak.files.test_attachments import upload
from biwak.files.test_edited_out import night
from biwak.items import editing, operations as ops
from biwak.items.models import Comment, Item
from biwak.palette.test_actions import palette_data
from biwak.reactions import operations as reaction_ops
from biwak.reactions.models import Reaction
from biwak.richtext import checklists
from biwak.search import queries
from biwak.test_utils import MODAL, assert_modal, bare_doc, person, project


class Fixture(TestCase):
    """Ada and Bob are staff, Cleo a client; "Launch" is visible to Cleo,
    "Internal" isn't"""

    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.bob, self.cleo])
        shared = ops.create_list(
            project=self.project, title="Launch", creator=self.ada, visible=True
        )
        internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada, visible=True
        )
        self.todo = ops.create_todo(todolist=shared, title="Tent", creator=self.ada)
        self.secret = ops.create_todo(
            todolist=internal, title="Budget", creator=self.ada
        )
        self.comment = ops.add_comment(self.todo, author=self.ada, content="Giraffe")
        self.clients = ops.add_comment(self.todo, author=self.cleo, content="Thanks")
        # Cleo's comment on a list hidden from clients since
        self.internal = ops.add_comment(self.secret, author=self.cleo, content="Zebra")
        ops.set_visibility(internal, visible=False, actor=self.ada)

    def fresh(self, comment):
        return Comment.objects.get(pk=comment.pk)


class OperationsTest(Fixture):
    def test_editing(self):
        events, notifications = Event.objects.count(), Notification.objects.count()
        with patch.object(ops.live, "changed") as changed:
            ops.edit_comment(self.comment, actor=self.ada, content="Elephant")
        comment = self.fresh(self.comment)
        self.assertEqual(comment.content, "Elephant")
        self.assertIsNotNone(comment.edited_at)
        self.assertIsNone(comment.deleted_at)
        # Nobody told, no event: the pages showing it update
        self.assertEqual(Event.objects.count(), events)
        self.assertEqual(Notification.objects.count(), notifications)
        changed.assert_called_once()

    def test_the_same_text_is_no_edit(self):
        ops.edit_comment(self.comment, actor=self.ada, content="Giraffe")
        self.assertIsNone(self.fresh(self.comment).edited_at)

    def test_only_the_author(self):
        for comment, user in [
            (self.comment, self.bob),
            (self.comment, self.cleo),
            (self.clients, self.ada),
        ]:
            with self.assertRaises(PermissionDenied):
                ops.edit_comment(comment, actor=user, content="x")
            with self.assertRaises(PermissionDenied):
                ops.delete_comment(comment, actor=user)
        self.assertEqual(self.fresh(self.comment).content, "Giraffe")
        self.assertEqual(self.fresh(self.clients).content, "Thanks")

    def test_a_client_edits_their_own(self):
        ops.edit_comment(self.clients, actor=self.cleo, content="Thank you")
        self.assertEqual(self.fresh(self.clients).content, "Thank you")

    def test_out_of_sight(self):
        """A client's comment on an item hidden from them since"""
        with self.assertRaises(ops.Gone):
            ops.edit_comment(self.internal, actor=self.cleo, content="x")
        with self.assertRaises(ops.Gone):
            ops.delete_comment(self.internal, actor=self.cleo)

    def test_deleting(self):
        reaction_ops.toggle_reaction(self.bob, "👍", comment=self.comment)
        reaction_ops.toggle_reaction(self.cleo, "👍", item=self.todo)
        events = Event.objects.count()
        ops.delete_comment(self.comment, actor=self.ada)
        comment = self.fresh(self.comment)
        self.assertEqual(comment.content, "")
        self.assertIsNotNone(comment.deleted_at)
        # Its reactions go (and their events), the item's stay; the other
        # events stay as they were
        self.assertEqual(
            list(Reaction.objects.values_list("comment", flat=True)), [None]
        )
        self.assertEqual(Event.objects.count(), events - 1)
        # Neither edited nor deleted again
        with self.assertRaises(ops.CommentDeleted):
            ops.edit_comment(comment, actor=self.ada, content="Back")
        with self.assertRaises(ops.CommentDeleted):
            ops.delete_comment(comment, actor=self.ada)
        # Nobody reacts to it anymore
        with self.assertRaises(ValidationError):
            reaction_ops.add_reaction(self.bob, "👍", comment=comment)

    def test_deleting_removes_its_reactions_events(self):
        """As removing a reaction does: out of the feed and the lantern
        (verification round 12); the item's reactions' stay"""
        reaction_ops.toggle_reaction(self.bob, "👍", comment=self.comment)
        reaction_ops.toggle_reaction(self.cleo, "👍", item=self.todo)
        with self.captureOnCommitCallbacks(execute=True):
            ops.delete_comment(self.comment, actor=self.ada)
        self.assertEqual(
            list(
                Event.objects.filter(action="reacted").values_list("actor", flat=True)
            ),
            [self.cleo.pk],
        )
        self.assertFalse(
            Notification.objects.filter(event__action="reacted", user=self.ada)
        )

    def test_reacting_to_a_comment_deleted_meanwhile(self):
        """Read before it was deleted: refused under the project's lock
        (verification round 12)"""
        stale = Comment.objects.get(pk=self.comment.pk)
        ops.delete_comment(self.comment, actor=self.ada)
        with self.assertRaises(ValidationError):
            reaction_ops.add_reaction(self.bob, "👍", comment=stale)
        self.assertFalse(Reaction.objects.exists())

    def test_deleting_drops_its_attachments(self):
        """Those only the comment references; one the to-do's notes
        reference too stays"""
        only = upload(self.project, self.ada, "only.png")
        shared = upload(self.project, self.ada, "shared.png")
        ops.update_todo(
            self.todo, actor=self.ada, notes=f"![shared](attachment:{shared.key})"
        )
        comment = ops.add_comment(
            self.todo,
            author=self.ada,
            content=(
                f"![only](attachment:{only.key}) ![shared](attachment:{shared.key})"
            ),
        )
        self.assertEqual(Attachment.objects.filter(item=self.todo).count(), 2)
        ops.delete_comment(comment, actor=self.ada)
        # Once unused for a day (decided 2026-12-03 by the user,
        # verification round 14)
        night()
        self.assertEqual(
            list(Attachment.objects.values_list("name", flat=True)), ["shared.png"]
        )

    def test_editing_drops_attachments_edited_out(self):
        """A file edited out of a comment goes unless another text of the
        item uses it, as when deleting (decided 2026-12-02, verification
        round 12: it survived deleting the comment)"""
        only = upload(self.project, self.ada, "only.png")
        shared = upload(self.project, self.ada, "shared.png")
        kept = upload(self.project, self.ada, "kept.png")
        ops.update_todo(
            self.todo, actor=self.ada, notes=f"![shared](attachment:{shared.key})"
        )
        comment = ops.add_comment(
            self.todo,
            author=self.ada,
            content=(
                f"![only](attachment:{only.key}) ![shared](attachment:{shared.key})"
                f" ![kept](attachment:{kept.key})"
            ),
        )
        ops.edit_comment(
            comment, actor=self.ada, content=f"![kept](attachment:{kept.key})"
        )
        night()
        self.assertEqual(
            sorted(Attachment.objects.values_list("name", flat=True)),
            ["kept.png", "shared.png"],
        )
        ops.delete_comment(comment, actor=self.ada)
        night()
        self.assertEqual(
            list(Attachment.objects.values_list("name", flat=True)), ["shared.png"]
        )

    def test_a_docs_typing_keeps_attachments(self):
        """A comment's file copied into a doc's live editor stays when the
        comment goes before the typing is saved (found 2026-12-02,
        verification of the risks: deleted, the doc saved with a dead
        reference)"""
        doc = bare_doc(project=self.project, title="Minutes", creator=self.ada)
        image = upload(self.project, self.ada, "image.png")
        edited = upload(self.project, self.ada, "edited.png")
        comment = ops.add_comment(
            doc, author=self.ada, content=f"{image.markdown} {edited.markdown}"
        )
        live.prepare(doc.pk)
        text = f"Minutes\n\n{image.markdown} {edited.markdown}"
        live.append(doc.pk, ytext.edit(live.load(doc.pk), text), self.bob)
        ops.edit_comment(comment, actor=self.ada, content=image.markdown)
        ops.delete_comment(comment, actor=self.ada)
        night()
        self.assertEqual(Attachment.objects.filter(item=doc).count(), 2)

    def test_ticking_isnt_editing(self):
        """Ticking a box of a comment changes it, but it's no "edited" """
        comment = ops.add_comment(self.todo, author=self.ada, content="- [ ] Pegs")
        ops.tick(
            self.todo,
            actor=self.bob,
            index=0,
            version=checklists.text_hash("- [ ] Pegs"),
            comment=comment,
        )
        comment = self.fresh(comment)
        self.assertEqual(comment.content, "- [x] Pegs")
        self.assertIsNone(comment.edited_at)

    def test_search(self):
        """Edited comments are found by their new text, deleted ones not at
        all"""

        def found(word):
            return list(queries.search(self.ada, word))

        self.assertEqual(found("giraffe"), [self.todo])
        ops.edit_comment(self.comment, actor=self.ada, content="Elephant")
        self.assertEqual(found("giraffe"), [])
        self.assertEqual(found("elephant"), [self.todo])
        ops.delete_comment(self.comment, actor=self.ada)
        self.assertEqual(found("elephant"), [])


class PagesTest(Fixture):
    def edit_url(self, comment):
        return reverse("comment_edit", args=[comment.pk])

    def delete_url(self, comment):
        return reverse("comment_delete", args=[comment.pk])

    def test_editing_in_a_modal(self):
        self.client.force_login(self.ada)
        response = self.client.get(self.edit_url(self.comment), headers=MODAL)
        assert_modal(self, response, title="Edit comment")
        self.assertContains(response, "Giraffe")
        self.assertContains(response, "data-attachments=")
        response = self.client.post(
            self.edit_url(self.comment), {"content": "Elephant"}, headers=MODAL
        )
        # Back on the page, at the comment
        self.assertEqual(
            response["HX-Redirect"],
            f"{self.todo.get_absolute_url()}#comment-{self.comment.pk}",
        )
        self.assertEqual(self.fresh(self.comment).content, "Elephant")
        # An empty text is the form's error
        response = self.client.post(self.edit_url(self.comment), {"content": " "})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.fresh(self.comment).content, "Elephant")

    def test_the_page_shows_edited_and_the_menu(self):
        ops.edit_comment(self.comment, actor=self.ada, content="Elephant")
        self.client.force_login(self.ada)
        html = self.client.get(self.todo.get_absolute_url()).content.decode()
        self.assertIn('class="wb-edited"', html)
        self.assertIn('title="Edited ', html)
        # Ada's comment has the menu, Cleo's doesn't (for Ada)
        self.assertIn(self.edit_url(self.comment), html)
        self.assertIn(self.delete_url(self.comment), html)
        self.assertNotIn(self.edit_url(self.clients), html)
        self.client.force_login(self.bob)
        html = self.client.get(self.todo.get_absolute_url()).content.decode()
        self.assertNotIn(self.edit_url(self.comment), html)
        self.assertIn("Elephant", html)

    def test_others_get_403(self):
        """Staff too: only the author changes a comment"""
        for user, comment in [
            (self.bob, self.comment),
            (self.cleo, self.comment),
            (self.ada, self.clients),
        ]:
            self.client.force_login(user)
            for url in [self.edit_url(comment), self.delete_url(comment)]:
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(
                    self.client.post(url, {"content": "x"}).status_code, 403
                )
        self.assertEqual(self.fresh(self.comment).content, "Giraffe")
        self.assertIsNone(self.fresh(self.clients).deleted_at)

    def test_a_client(self):
        """Edits and deletes their own; their comment on an internal item
        is a 404"""
        self.client.force_login(self.cleo)
        self.assertEqual(self.client.get(self.edit_url(self.clients)).status_code, 200)
        self.client.post(self.edit_url(self.clients), {"content": "Thank you"})
        self.assertEqual(self.fresh(self.clients).content, "Thank you")
        for url in [self.edit_url(self.internal), self.delete_url(self.internal)]:
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(self.client.post(url, {"content": "x"}).status_code, 404)
        self.assertEqual(self.fresh(self.internal).content, "Zebra")
        response = self.client.post(self.delete_url(self.clients), headers=MODAL)
        self.assertEqual(
            response["HX-Redirect"],
            f"{self.todo.get_absolute_url()}#comment-{self.clients.pk}",
        )
        self.assertIsNotNone(self.fresh(self.clients).deleted_at)

    def test_deleting_asks_first(self):
        self.client.force_login(self.ada)
        response = self.client.get(self.delete_url(self.comment), headers=MODAL)
        assert_modal(self, response, title="Delete comment")
        self.assertContains(response, "btn-destructive")
        # Not "for good": the audit log keeps the text (decided 2026-12-02,
        # verification round 12)
        self.assertContains(response, "attached files are deleted;")
        self.assertNotContains(response, "for good")
        self.assertIsNone(self.fresh(self.comment).deleted_at)
        self.client.post(self.delete_url(self.comment))
        self.assertIsNotNone(self.fresh(self.comment).deleted_at)

    def test_a_deleted_comment(self):
        """Its author and date with "Deleted comment", no menu, no
        reactions; editing or deleting it again is a 410"""
        reaction_ops.toggle_reaction(self.bob, "Nice", comment=self.comment)
        ops.delete_comment(self.comment, actor=self.ada)
        self.client.force_login(self.ada)
        html = self.client.get(self.todo.get_absolute_url()).content.decode()
        self.assertIn(f'id="comment-{self.comment.pk}"', html)
        self.assertIn("Deleted comment", html)
        self.assertNotIn("Giraffe", html)
        self.assertNotIn(self.edit_url(self.comment), html)
        self.assertNotIn(reverse("comment_reactions", args=[self.comment.pk]), html)
        for url in [self.edit_url(self.comment), self.delete_url(self.comment)]:
            self.assertEqual(self.client.get(url).status_code, 410)
            self.assertEqual(self.client.post(url, {"content": "x"}).status_code, 410)

    def test_comments_on_answers(self):
        """On the question's page, at the answer's occurrence"""
        from biwak.test_utils import check_in_answers

        answer = check_in_answers(self.project, [self.ada])[0]
        comment = ops.add_comment(answer, author=self.ada, content="Giraffe")
        self.client.force_login(self.ada)
        response = self.client.post(self.edit_url(comment), {"content": "Elephant"})
        self.assertRedirects(
            response,
            answer.get_absolute_url().split("#")[0] + f"#comment-{comment.pk}",
        )
        html = self.client.get(answer.get_absolute_url()).content.decode()
        self.assertIn("Elephant", html)
        self.assertIn('class="wb-edited"', html)
        self.assertIn(self.delete_url(comment), html)
        ops.delete_comment(comment, actor=self.ada)
        html = self.client.get(answer.get_absolute_url()).content.decode()
        self.assertIn("Deleted comment", html)
        self.assertNotIn(self.edit_url(comment), html)

    def test_the_palette(self):
        """One's latest comment, not a deleted one, nobody else's"""
        self.client.force_login(self.ada)
        later = ops.add_comment(self.todo, author=self.ada, content="Later")

        def edits():
            response = self.client.get(self.todo.get_absolute_url())
            return [
                a["url"]
                for a in palette_data(response)["actions"]
                if a["label"] == "Edit my latest comment…"
            ]

        self.assertEqual(edits(), [self.edit_url(later)])
        ops.delete_comment(later, actor=self.ada)
        self.assertEqual(edits(), [self.edit_url(self.comment)])
        self.client.force_login(self.bob)
        self.assertEqual(edits(), [])


class DeletedDontCountTest(Fixture):
    """Deleted comments don't count: comment counts, a message's last
    activity and last commenter; the feed and pushes say "Deleted
    comment" (decided 2026-12-02, verification round 12)"""

    def test_counts(self):
        from biwak.files import queries
        from biwak.items import glance, visibility

        ops.delete_comment(self.clients, actor=self.cleo)
        todo = glance.with_signals(Item.objects.filter(pk=self.todo.pk)).get()
        self.assertEqual(todo.comment_count, 1)
        # Nor in the switch's question of what clients would see
        self.assertEqual(visibility.affected(self.todo.parent)["comments"], 1)
        self.client.force_login(self.ada)
        response = self.client.get(reverse("todo_peek", args=[self.todo.pk]))
        self.assertEqual(response.context["comment_count"], 1)
        self.assertEqual(response.context["shown_count"], 1)
        self.assertNotContains(response, "The latest")
        message = ops.create_message(
            project=self.project, title="Plan", creator=self.ada, visible=True
        )
        first = ops.add_comment(message, author=self.bob, content="Yes")
        last = ops.add_comment(message, author=self.cleo, content="No")
        Item.objects.filter(pk=message.pk).update(
            created_at=timezone.now() - dt.timedelta(hours=2)
        )
        Comment.objects.filter(pk=first.pk).update(
            created_at=timezone.now() - dt.timedelta(hours=1)
        )
        ops.refresh_message_activity(message)
        ops.delete_comment(last, actor=self.cleo)
        row = queries.board(self.project, self.ada).get(pk=message.pk)
        self.assertEqual(row.comment_count, 1)
        self.assertEqual(row.message.last_commenter, self.bob)
        self.assertEqual(
            row.message.last_activity_at, Comment.objects.get(pk=first.pk).created_at
        )

    def test_the_feed_and_pushes(self):
        from biwak.activity import feed

        ops.delete_comment(self.comment, actor=self.ada)
        event = ops.comment_event(self.comment)
        feed.add_excerpts([event])
        self.assertEqual(event.excerpt, "Deleted comment")


class TickingWhileEditingTest(Fixture):
    """The comment's edit form holds the editing marker and carries
    ``base``, like the other edit forms: a tick isn't lost by saving it
    (verification round 12, specs/editor.md)"""

    def setUp(self):
        super().setUp()
        self.pegs = ops.add_comment(self.todo, author=self.ada, content="- [ ] Pegs")
        self.client.force_login(self.ada)

    def tick(self, user, comment=None):
        text = self.fresh(comment).content if comment else ops.text_of(self.todo)
        return ops.tick(
            self.todo,
            actor=user,
            index=0,
            version=checklists.text_hash(text),
            comment=comment,
        )

    def test_the_form_holds_the_marker(self):
        url = reverse("comment_edit", args=[self.pegs.pk])
        response = self.client.get(url, headers=MODAL)
        self.assertContains(response, 'name="base"')
        self.assertContains(response, reverse("comment_editing", args=[self.pegs.pk]))
        with self.assertRaises(editing.BeingEdited):
            self.tick(self.bob, self.pegs)
        # Only this comment's boxes wait, not the to-do's
        ops.update_todo(self.todo, actor=self.bob, notes="- [ ] Poles")
        self.tick(self.bob)
        self.assertEqual(editing.holders(self.todo), [])
        # Saving gives it back
        response = self.client.post(
            url,
            {"content": "- [ ] Pegs and poles", "base": response.context["base"]},
        )
        self.assertEqual(response.status_code, 302)
        self.tick(self.bob, self.pegs)
        self.assertEqual(self.fresh(self.pegs).content, "- [x] Pegs and poles")

    def test_a_tick_meanwhile_isnt_lost(self):
        url = reverse("comment_edit", args=[self.pegs.pk])
        base = self.client.get(url, headers=MODAL).context["base"]
        # The form's tab was left (released), Bob ticks meanwhile
        response = self.client.post(
            reverse("comment_editing", args=[self.pegs.pk]), {"release": "1"}
        )
        self.assertEqual(response.status_code, 204)
        self.tick(self.bob, self.pegs)
        response = self.client.post(
            url, {"content": "- [ ] Pegs, all of them", "base": base}, headers=MODAL
        )
        self.assertContains(response, "your changes weren")
        self.assertEqual(self.fresh(self.pegs).content, "- [x] Pegs")
        self.assertIsNone(self.fresh(self.pegs).edited_at)

    def test_the_marker(self):
        url = reverse("comment_editing", args=[self.pegs.pk])
        self.assertEqual(self.client.post(url).status_code, 204)
        self.assertEqual(editing.holders(self.todo, comment=self.pegs), [self.ada])
        self.client.post(url, {"release": "1"})
        self.assertEqual(editing.holders(self.todo, comment=self.pegs), [])
        # Only its author
        self.client.force_login(self.bob)
        self.assertEqual(self.client.post(url).status_code, 403)


class APITest(Fixture):
    def api(self, method, comment, user, data=None):
        _token, secret = APIToken.create_for(user=user, title="T", access="write")
        return getattr(self.client, method)(
            f"/api/v1/comments/{comment.pk}/",
            data,
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )

    def test_stripped_like_the_forms(self):
        """The CLI's text from standard input ends with a newline: the same
        text isn't an edit (verification round 12)"""
        response = self.api("patch", self.comment, self.ada, {"content": "Giraffe\n"})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(self.fresh(self.comment).edited_at)
        self.assertEqual(self.fresh(self.comment).content, "Giraffe")
        _token, secret = APIToken.create_for(user=self.bob, title="T", access="write")
        response = self.client.post(
            f"/api/v1/items/{self.todo.pk}/comments/",
            {"content": "  Hello\n\n"},
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Comment.objects.latest("pk").content, "Hello")

    def test_editing_and_deleting(self):
        response = self.api("patch", self.comment, self.ada, {"content": "Elephant"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["content"], "Elephant")
        self.assertIsNotNone(data["edited_at"])
        self.assertFalse(data["deleted"])
        self.assertIsNone(data["deleted_at"])
        self.assertTrue(data["visible_to_clients"])
        response = self.api("patch", self.comment, self.ada, {"content": " "})
        self.assertEqual(response.status_code, 400)
        response = self.api("delete", self.comment, self.ada)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["deleted"])
        self.assertEqual(data["content"], "")
        self.assertEqual(data["content_html"], "")
        # Again: 410
        for method in ["patch", "delete"]:
            response = self.api(method, self.comment, self.ada, {"content": "x"})
            self.assertEqual(response.status_code, 410)
        # In the list of the item's comments
        _token, secret = APIToken.create_for(user=self.bob, title="T", access="read")
        listed = self.client.get(
            f"/api/v1/items/{self.todo.pk}/comments/",
            headers={"authorization": f"Bearer {secret}"},
        ).json()["results"]
        self.assertEqual(
            [(c["id"], c["deleted"]) for c in listed],
            [(self.comment.pk, True), (self.clients.pk, False)],
        )

    def test_others_and_clients(self):
        for user, comment in [(self.bob, self.comment), (self.ada, self.clients)]:
            for method in ["patch", "delete"]:
                response = self.api(method, comment, user, {"content": "x"})
                self.assertEqual(response.status_code, 403)
        response = self.api("patch", self.clients, self.cleo, {"content": "Merci"})
        self.assertEqual(response.status_code, 200)
        for method in ["patch", "delete"]:
            response = self.api(method, self.internal, self.cleo, {"content": "x"})
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.fresh(self.comment).content, "Giraffe")
        self.assertEqual(self.fresh(self.internal).content, "Zebra")


class MentionsTest(Fixture):
    """Mentions added by editing a comment tell and subscribe the person
    through the comment's event, removed before their mail they send none,
    deleting removes them all (decided 2026-12-02 by the user,
    specs/core.md, "Comments")"""

    def mention(self, user):
        return f"[@{user.short_name or user.full_name}](person:{user.pk})"

    def post(self, content, author=None):
        with self.captureOnCommitCallbacks(execute=True):
            return ops.add_comment(
                self.todo, author=author or self.ada, content=content
            )

    def edit(self, comment, content, actor=None):
        with self.captureOnCommitCallbacks(execute=True):
            return ops.edit_comment(comment, actor=actor or self.ada, content=content)

    def told(self, user, **kwargs):
        return Notification.objects.filter(user=user, **kwargs).count()

    def test_a_mention_added_by_editing_tells_and_subscribes(self):
        comment = self.post("Giraffe")
        self.assertEqual(self.told(self.cleo), 1)
        events = Event.objects.count()
        self.edit(comment, f"Giraffe, {self.mention(self.bob)}?")
        event = ops.comment_event(comment)
        notification = Notification.objects.get(user=self.bob)
        self.assertEqual(notification.event, event)
        self.assertEqual(event.data["mentioned"], [self.bob.pk])
        self.assertTrue(Subscription.objects.filter(user=self.bob, item=self.todo))
        self.assertEqual(
            list(
                Mention.objects.filter(comment=comment).values_list("user", flat=True)
            ),
            [self.bob.pk],
        )
        # No new event; Cleo, subscribed, isn't told about the edit
        self.assertEqual(Event.objects.count(), events)
        self.assertEqual(self.told(self.cleo), 1)
        # Editing again, the mention kept: nobody told twice
        self.edit(comment, f"Giraffe, {self.mention(self.bob)}? Please.")
        self.edit(comment, f"Giraffe, {self.mention(self.bob)}? Please.")
        self.assertEqual(self.told(self.bob), 1)
        self.assertEqual(self.told(self.cleo), 1)

    def test_a_mention_after_the_mail_tells_again(self):
        subscribe(self.bob, self.todo)
        comment = self.post("Giraffe")
        Notification.objects.update(sent_at=timezone.now())
        self.edit(comment, f"Giraffe, {self.mention(self.bob)}?")
        self.assertEqual(self.told(self.bob), 2)
        self.assertEqual(self.told(self.bob, sent_at=None), 1)
        # Cleo, mailed, isn't told again
        self.assertEqual(self.told(self.cleo, sent_at=None), 0)
        # Removed again before its mail: that one goes, the mail stays
        self.edit(comment, "Giraffe")
        self.assertEqual(self.told(self.bob), 1)
        self.assertEqual(self.told(self.bob, sent_at=None), 0)

    def test_mailed_before_the_mention(self):
        """The event no longer "mentions" Bob once the mention is removed:
        his mail was about the comment, not the mention (verification
        round 12)"""
        subscribe(self.bob, self.todo)
        comment = self.post("Giraffe")
        Notification.objects.update(sent_at=timezone.now())
        self.edit(comment, f"Giraffe, {self.mention(self.bob)}?")
        self.edit(comment, "Giraffe")
        self.assertEqual(self.told(self.bob), 1)
        self.assertNotIn("mentioned", ops.comment_event(comment).data)
        self.assertNotIn("unmentioned", ops.comment_event(comment).data)

    def test_subscribed_after_the_comment(self):
        """Bob subscribed after it was posted was never told of the comment:
        a mention added by an edit and removed tells him nothing
        (``told_anyway()`` compares with the event's time, verification
        round 12)"""
        comment = self.post("Giraffe")
        subscribe(self.bob, self.todo)
        self.edit(comment, f"Giraffe, {self.mention(self.bob)}?")
        self.assertEqual(self.told(self.bob), 1)
        self.edit(comment, "Giraffe")
        self.assertEqual(self.told(self.bob), 0)

    def test_seen_notifications_stay(self):
        """Read, pushed or marked unread, a notification stays when its
        mention is removed, and the event still mentions them; only
        unread, unmailed, unpushed ones go (decided 2026-12-02 by the user,
        verification round 12)"""
        eve, fay, gus = person("Eve"), person("Fay"), person("Gus")
        for user in [eve, fay, gus]:
            self.project.memberships.create(user=user)
        comment = self.post("Giraffe")
        self.edit(
            comment,
            " ".join(self.mention(user) for user in [self.bob, eve, fay, gus]),
        )
        now = timezone.now()
        Notification.objects.filter(user=self.bob).update(read_at=now)
        Notification.objects.filter(user=eve).update(pushed_at=now)
        Notification.objects.filter(user=fay).update(marked_unread_at=now)
        self.edit(comment, "Giraffe")
        for user in [self.bob, eve, fay]:
            self.assertEqual(self.told(user), 1)
        self.assertEqual(self.told(gus), 0)
        self.assertEqual(
            ops.comment_event(comment).data["mentioned"],
            sorted([self.bob.pk, eve.pk, fay.pk]),
        )

    def test_a_mention_removed_before_the_mail(self):
        comment = self.post(f"Giraffe, {self.mention(self.bob)}?")
        self.assertEqual(self.told(self.bob), 1)
        self.edit(comment, "Giraffe")
        self.assertEqual(self.told(self.bob), 0)
        self.assertFalse(Mention.objects.filter(comment=comment))
        event = ops.comment_event(comment)
        self.assertNotIn("mentioned", event.data)
        # Cleo's notification stays; the subscription the mention made too
        self.assertEqual(self.told(self.cleo), 1)
        self.assertTrue(Subscription.objects.filter(user=self.bob, item=self.todo))
        # The event doesn't tell Bob again
        with self.captureOnCommitCallbacks(execute=True):
            notify(event.pk)
        self.assertEqual(self.told(self.bob), 0)
        # Mentioned again: told again
        self.edit(comment, f"Giraffe, {self.mention(self.bob)}!")
        self.assertEqual(self.told(self.bob), 1)
        self.assertEqual(ops.comment_event(comment).data["mentioned"], [self.bob.pk])

    def test_a_mention_removed_when_subscribed_before(self):
        subscribe(self.bob, self.todo)
        comment = self.post(f"Giraffe, {self.mention(self.bob)}?")
        self.edit(comment, "Giraffe")
        # Told about the comment anyway, not as mentioned
        self.assertEqual(self.told(self.bob, sent_at=None), 1)
        self.assertNotIn("mentioned", ops.comment_event(comment).data)

    def test_a_mention_removed_after_the_mail(self):
        comment = self.post(f"Giraffe, {self.mention(self.bob)}?")
        Notification.objects.update(sent_at=timezone.now())
        self.edit(comment, "Giraffe")
        self.assertEqual(self.told(self.bob, sent_at__isnull=False), 1)
        self.assertEqual(self.told(self.bob), 1)
        self.assertEqual(ops.comment_event(comment).data["mentioned"], [self.bob.pk])

    def skip_the_mail(self):
        """Runs ``send_mails`` an hour later: notifications of items the
        person can't see now are marked sent without a mail (``skipped``)"""
        from biwak.activity import mails

        with self.captureOnCommitCallbacks(execute=True):
            mails.send_mails(now=timezone.now() + dt.timedelta(hours=1))

    def test_a_mention_removed_after_its_mail_was_skipped(self):
        """Marked sent without a mail (the item trashed or hidden from the
        person at the time) isn't mailed: removing the mention once it's
        back removes the notification as before the mail (found 2026-12-02,
        verification round 13)"""
        from biwak.activity import lantern

        dan = person("Dan")
        self.project.memberships.create(user=dan)
        comment = self.post(f"Giraffe, {self.mention(dan)}?")
        ops.trash(self.todo, actor=self.ada)
        self.skip_the_mail()
        self.assertEqual(self.told(dan, skipped=True), 1)
        ops.restore(self.todo, actor=self.ada)
        self.edit(comment, "Giraffe")
        self.assertEqual(list(lantern.notifications_for(dan, unread=True)), [])
        self.assertEqual(self.told(dan), 0)
        self.assertNotIn("mentioned", ops.comment_event(comment).data)

    def test_a_client_mentioned_while_the_item_was_hidden(self):
        from biwak.activity import lantern

        eve = person("Eve", client=True)
        self.project.memberships.create(user=eve)
        comment = self.post(f"Giraffe, {self.mention(eve)}?")
        shared = self.todo.parent
        ops.set_visibility(shared, visible=False, actor=self.ada)
        self.skip_the_mail()
        self.assertEqual(self.told(eve, skipped=True), 1)
        ops.set_visibility(shared, visible=True, actor=self.ada)
        self.edit(comment, "Giraffe")
        self.assertEqual(list(lantern.notifications_for(eve, unread=True)), [])
        self.assertEqual(self.told(eve), 0)

    def test_deleting_a_comment_whose_mail_was_skipped(self):
        dan = person("Dan")
        self.project.memberships.create(user=dan)
        comment = self.post(f"Giraffe, {self.mention(dan)}?")
        ops.trash(self.todo, actor=self.ada)
        self.skip_the_mail()
        ops.restore(self.todo, actor=self.ada)
        with self.captureOnCommitCallbacks(execute=True):
            ops.delete_comment(comment, actor=self.ada)
        self.assertEqual(self.told(dan), 0)

    def test_deleting_drops_the_unsent_mentions(self):
        dan = person("Dan")
        comment = self.post(f"{self.mention(self.bob)} and {self.mention(dan)}, look")
        self.assertEqual(self.told(dan), 1)
        Notification.objects.filter(user=dan).update(sent_at=timezone.now())
        with self.captureOnCommitCallbacks(execute=True):
            ops.delete_comment(comment, actor=self.ada)
        self.assertEqual(self.told(self.bob), 0)
        self.assertFalse(Mention.objects.filter(comment=comment))
        # Mailed: stays; the comment's other subscribers' too
        self.assertEqual(self.told(dan), 1)
        self.assertEqual(self.told(self.cleo, sent_at=None), 1)

    def test_clients(self):
        """Only people who see the item are mentioned, as when posting"""
        comment = self.post("Budget")
        secret = ops.add_comment(self.secret, author=self.ada, content="Budget")
        self.edit(secret, f"Budget, {self.mention(self.cleo)}?")
        self.assertFalse(Mention.objects.filter(comment=secret))
        self.assertEqual(self.told(self.cleo, event__item=self.secret), 0)
        # A client mentions a member
        mine = self.post("Thanks", author=self.cleo)
        self.edit(mine, f"Thanks, {self.mention(self.bob)}", actor=self.cleo)
        self.assertEqual(self.told(self.bob, event=ops.comment_event(mine)), 1)
        self.assertEqual(self.told(self.bob, event=ops.comment_event(comment)), 0)

    def test_a_client_mentioned_on_an_item_visible_now(self):
        """A comment posted while its item was internal: a client mentioned
        by an edit once the item is visible is told (decided 2026-12-02,
        verification round 12); its other clients still aren't"""
        from biwak.activity import lantern

        internal = self.secret.parent
        comment = ops.add_comment(self.secret, author=self.ada, content="Budget")
        eve = person("Eve", client=True)
        self.project.memberships.create(user=eve)
        ops.set_visibility(internal, visible=True, actor=self.ada)
        self.edit(comment, f"Budget, {self.mention(eve)}?")
        notification = Notification.objects.get(user=eve, event__item=self.secret)
        self.assertEqual(notification.event, ops.comment_event(comment))
        self.assertEqual(list(lantern.notifications_for(eve)), [notification])
        # Cleo, subscribed to the to-do, isn't told of it
        self.assertEqual(self.told(self.cleo, event__item=self.secret), 0)
        # Hidden again and mentioned anew: nobody's told
        self.edit(comment, "Budget")
        self.assertEqual(self.told(eve), 0)
        ops.set_visibility(internal, visible=False, actor=self.ada)
        self.edit(comment, f"Budget, {self.mention(eve)}!")
        self.assertEqual(self.told(eve), 0)

    def test_the_page(self):
        comment = self.post("Giraffe")
        self.client.force_login(self.ada)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse("comment_edit", args=[comment.pk]),
                {"content": f"Giraffe, {self.mention(self.bob)}?"},
            )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.told(self.bob), 1)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("comment_delete", args=[comment.pk]))
        self.assertEqual(self.told(self.bob), 0)

    def test_the_api(self):
        comment = self.post("Giraffe")
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        headers = {"authorization": f"Bearer {secret}"}
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.patch(
                f"/api/v1/comments/{comment.pk}/",
                {"content": f"Giraffe, @{self.bob.email}?"},
                content_type="application/json",
                headers=headers,
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.told(self.bob), 1)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.patch(
                f"/api/v1/comments/{comment.pk}/",
                {"content": "Giraffe"},
                content_type="application/json",
                headers=headers,
            )
        self.assertEqual(self.told(self.bob), 0)
