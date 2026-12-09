"""Adding to-dos from text (specs/todos-from-text.md): the parser, the
operation, the modal and its preview, the API"""

import datetime as dt
import json

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from biwak.accounts.models import APIToken, User
from biwak.activity import mails, mentions
from biwak.activity.mentions import syntax
from biwak.activity.models import Action, Event, Mention, Notification, Subscription
from biwak.activity.operations import subscribe
from biwak.files.models import Attachment
from biwak.files.test_attachments import upload
from biwak.items import from_text, operations as ops, visibility
from biwak.items.models import Item, Kind
from biwak.palette.test_actions import palette_data
from biwak.test_utils import (
    MODAL,
    assert_modal,
    assert_modal_redirect,
    assert_page,
    organization,
    person,
    project,
)


EXAMPLE = """\
Some words about the plan.

- Book the hall
- [x] Pick a date

# Design
1. Draw the **logo**
   with a second line

   - colors
   - [x] fonts
     - serif or not
- [ ] Print the *flyers*

## Later
* Ship it

```
not a to-do
```
"""


class ParserTest(TestCase):
    def sections(self, text):
        return [
            (section.title, [todo.title for todo in section.todos])
            for section in from_text.parse(text).sections
        ]

    def test_headings_become_sections_list_items_todos(self):
        parsed = from_text.parse(EXAMPLE)
        self.assertEqual(
            self.sections(EXAMPLE),
            [
                (None, ["Book the hall", "Pick a date"]),
                ("Design", ["Draw the logo", "Print the flyers"]),
                ("Later", ["Ship it"]),
            ],
        )
        self.assertEqual(parsed.count, 5)
        # The paragraph and the code block
        self.assertEqual(parsed.left_out, 2)

    def test_ticked_items_are_completed(self):
        todos = from_text.parse(EXAMPLE).todos
        self.assertEqual(
            [todo.completed for todo in todos], [False, True, False, False, False]
        )

    def test_what_is_indented_becomes_the_notes_nested_items_a_checklist(self):
        logo = from_text.parse(EXAMPLE).todos[2]
        self.assertEqual(
            logo.notes,
            "with a second line\n\n- [ ] colors\n- [x] fonts\n  - serif or not",
        )
        self.assertEqual((logo.done, logo.total), (1, 2))

    def test_ordered_nested_items_and_deeper_levels(self):
        todo = from_text.parse(
            "- Pack\n  1. tent\n  2. stove\n     * gas\n     * matches\n"
        ).todos[0]
        self.assertEqual(todo.notes, "- [ ] tent\n- [ ] stove\n   * gas\n   * matches")
        self.assertEqual((todo.done, todo.total), (0, 2))

    def test_paragraphs_and_code_in_the_notes_as_written(self):
        todo = from_text.parse(
            "- Pack\n\n  Bring *everything*.\n\n  ```\n  ls -l\n  ```\n"
        ).todos[0]
        self.assertEqual(todo.notes, "Bring *everything*.\n\n```\nls -l\n```")

    def test_a_text_without_list_items_a_todo_per_line(self):
        text = "Book the hall\nPick a **date**\n\n# Later\n\nShip it\n"
        self.assertEqual(
            self.sections(text),
            [(None, ["Book the hall", "Pick a date"]), ("Later", ["Ship it"])],
        )
        self.assertEqual(from_text.parse(text).left_out, 0)

    def test_underlined_headings_and_any_level(self):
        text = "Design\n======\n- Logo\n\n### Launch\n- Party\n\nLater\n---\n- Ship\n"
        self.assertEqual(
            self.sections(text),
            [
                (None, []),
                ("Design", ["Logo"]),
                ("Launch", ["Party"]),
                ("Later", ["Ship"]),
            ],
        )

    def test_the_same_heading_twice_is_one_section(self):
        text = "# Design\n- Logo\n# Launch\n- Party\n#  design \n- Flyers\n"
        self.assertEqual(
            self.sections(text)[1:],
            [("Design", ["Logo", "Flyers"]), ("Launch", ["Party"])],
        )

    def test_long_titles_are_cut_the_line_kept_in_the_notes(self):
        line = "word " * 120
        todo = from_text.parse(f"- {line}\n  more\n").todos[0]
        self.assertLessEqual(len(todo.title), 500)
        self.assertTrue(todo.title.endswith("…"))
        self.assertEqual(todo.notes, f"{line.strip()}\n\nmore")

    def test_long_titles_arent_cut_in_a_mention(self):
        """Cut before it (verification round 20's risks: half a mention was
        the title)"""
        line = "x" * 490 + " [@Bob](person:12) and more"
        todo = from_text.parse(f"- {line}\n").todos[0]
        self.assertEqual(todo.title, "x" * 490 + "…")
        self.assertEqual(todo.notes, line)

    def test_titles_keep_what_isnt_a_mention_text(self):
        """Escaped, or in code, the syntax stays text in the title, escaped
        (decided 2026-12-09 by the user, verification round 22: it became a
        mention and told)"""
        for text, title, ids in [
            ("- Call \\[@Bob\\](person:12)\n", "Call \\[@Bob](person:12)", set()),
            ("- Call `[@Bob](person:12)`\n", "Call \\[@Bob](person:12)", set()),
            ("- Call `\\[@Bob](person:12)`\n", "Call \\[@Bob](person:12)", set()),
            ("- Call `\\\\[@Bob](person:12)`\n", "Call \\\\\\[@Bob](person:12)", set()),
            # A mention after an escaped backslash stays one
            ("- Call \\\\[@Bob](person:12)\n", "Call \\\\[@Bob](person:12)", {12}),
            ("```\n[@Bob](person:12)\n```\n", "\\[@Bob](person:12)", set()),
        ]:
            with self.subTest(text):
                todo = from_text.parse(text).todos[0]
                self.assertEqual(todo.title, title)
                self.assertEqual(
                    mentions.mentioned_ids(todo.title, markdown=False), ids
                )
        text = "## Ask `[@Bob](person:12)`\n\n- Call\n"
        group = from_text.parse(text).sections[1].title
        self.assertEqual(group, "Ask \\[@Bob](person:12)")
        self.assertEqual(mentions.plain(group), group)

    def test_a_quote_is_read_like_the_other_lines(self):
        """Its mention counts in the title (decided 2026-12-09 by the user,
        verification round 23: the line as written, escaped)"""
        for text, title, notes in [
            ("- > Ask [@Bob](person:12)\n", "Ask [@Bob](person:12)", ""),
            ("- > > Ask **now**\n", "Ask now", ""),
            ("- > Ask\n  > more\n", "Ask", "> more"),
        ]:
            with self.subTest(text):
                todo = from_text.parse(text).todos[0]
                self.assertEqual((todo.title, todo.notes), (title, notes))
        todo = from_text.parse("- > Ask [@Bob](person:12)\n").todos[0]
        self.assertEqual(mentions.mentioned_ids(todo.title, markdown=False), {12})

    def test_titles_are_plain_text(self):
        todo = from_text.parse("- Call [Ada](https://example.com) about `x` ~~y~~\n")
        self.assertEqual(todo.todos[0].title, "Call Ada about x y")

    def test_empty_items_are_left_out(self):
        self.assertEqual(self.sections("- \n- [ ]\n- Real\n"), [(None, ["Real"])])

    def test_crlf(self):
        self.assertEqual(
            self.sections("# A\r\n- one\r\n- two\r\n"),
            [(None, []), ("A", ["one", "two"])],
        )


class Fixture:
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.project = project("Pitch", members=[self.ada, self.bob, self.cleo])
        self.list = ops.create_list(
            project=self.project, title="Launch", creator=self.ada, visible=True
        )
        self.design = ops.create_group(todolist=self.list.todolist, title="Design")
        self.hall = ops.create_todo(
            todolist=self.list, title="Old to-do", creator=self.ada
        )
        self.internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )

    def todos(self, todolist=None):
        return sorted(
            Item.objects.filter(
                parent=todolist or self.list, kind=Kind.TODO
            ).select_related("todo", "todo__group"),
            key=lambda t: (
                t.todo.group is not None,
                t.todo.group.position if t.todo.group else 0,
                t.position,
                t.pk,
            ),
        )


class OperationTest(Fixture, TestCase):
    def test_adding(self):
        Event.objects.all().delete()
        plan = ops.add_from_text(self.list, EXAMPLE, actor=self.bob)
        self.assertEqual(plan.count, 5)
        todos = self.todos()
        self.assertEqual(
            [(t.title, t.todo.group and t.todo.group.title) for t in todos],
            [
                ("Old to-do", None),
                ("Book the hall", None),
                ("Pick a date", None),
                ("Draw the logo", "Design"),
                ("Print the flyers", "Design"),
                ("Ship it", "Later"),
            ],
        )
        # "Design" is the existing group, "Later" new at the end
        self.assertEqual(
            [g.title for g in self.list.todolist.groups.all()], ["Design", "Later"]
        )
        by_title = {t.title: t for t in todos}
        self.assertEqual(by_title["Book the hall"].position, 2)
        self.assertIsNotNone(by_title["Pick a date"].todo.completed_at)
        self.assertEqual(by_title["Pick a date"].todo.completed_by, self.bob)
        logo = by_title["Draw the logo"].todo
        self.assertEqual((logo.checklist_done, logo.checklist_total), (1, 2))
        self.assertEqual(by_title["Ship it"].creator, self.bob)

    def test_one_event_silent_todos(self):
        subscribe(self.ada, self.list)
        Event.objects.all().delete()
        with self.captureOnCommitCallbacks(execute=True):
            ops.add_from_text(self.list, "- One\n- Two\n- Three\n", actor=self.bob)
        event = Event.objects.get()
        self.assertEqual(event.action, Action.ADDED_TODOS)
        self.assertEqual(event.item, self.list)
        self.assertEqual(event.data["todos"], 3)
        self.assertTrue(event.is_client_visible)
        # The list's subscribers hear of it once
        self.assertEqual(
            list(Notification.objects.values_list("user", flat=True)),
            [self.ada.pk],
        )
        # The adder follows the to-dos as their creator
        new = [t for t in self.todos() if t != self.hall]
        self.assertEqual(
            Subscription.objects.filter(user=self.bob, item__in=new).count(), 3
        )

    def test_visibility_is_the_lists(self):
        ops.add_from_text(self.list, "- Visible\n", actor=self.ada)
        ops.add_from_text(self.internal, "- Hidden\n", actor=self.ada)
        self.assertTrue(Item.objects.get(title="Visible").is_client_visible)
        self.assertFalse(Item.objects.get(title="Hidden").is_client_visible)
        self.assertFalse(
            Item.objects.visible_to(self.cleo).filter(title="Hidden").exists()
        )

    def test_visibility_of_a_switch_meanwhile(self):
        """The list's switch read under its lock, not from the instance
        in memory (verification round 4, 2026-11-29)"""
        ops.set_visibility(
            Item.objects.get(pk=self.list.pk), visible=False, actor=self.ada
        )
        ops.add_from_text(self.list, "- Raise the rate\n", actor=self.ada)
        self.assertFalse(Item.objects.get(title="Raise the rate").is_client_visible)
        self.assertEqual(visibility.check(), [])

    def test_clients_create_groups_only_in_lists_they_created(self):
        with self.assertRaises(ops.FromTextRefused) as cm:
            ops.add_from_text(self.list, "# New\n- One\n", actor=self.cleo)
        self.assertIn("New", str(cm.exception))
        self.assertEqual(len(self.todos()), 1)
        # Existing groups are fine
        ops.add_from_text(self.list, "# design\n- One\n- Two\n", actor=self.cleo)
        self.assertEqual(
            [t.title for t in self.todos() if t.todo.group == self.design],
            ["One", "Two"],
        )

    def test_limits(self):
        text = "".join(f"- {n}\n" for n in range(501))
        with self.assertRaisesMessage(
            ops.FromTextRefused,
            "This text has 501 to-dos; up to 500 can be added at once.",
        ):
            ops.add_from_text(self.list, text, actor=self.ada)
        with self.assertRaisesMessage(ops.FromTextRefused, "200 KB"):
            ops.add_from_text(self.list, "- x" * 70000, actor=self.ada)
        with self.assertRaisesMessage(ops.FromTextRefused, "no to-dos"):
            ops.add_from_text(self.list, "Just words.\n\n- \n", actor=self.ada)
        self.assertEqual(len(self.todos()), 1)

    def test_not_to_archived_lists(self):
        ops.archive(self.list, actor=self.ada)
        with self.assertRaises(ops.FromTextRefused):
            ops.add_from_text(self.list, "- One\n", actor=self.ada)


class AttachmentsTest(Fixture, TestCase):
    """The to-dos' notes link their files like the to-do form's
    (``attachments.link()``, references credited to the adder; decided
    2026-12-07 by the user, verification round 19: other items' files
    stayed "attachment", an own upload was deleted the next day)"""

    def added(self, text):
        ops.add_from_text(self.list, text, actor=self.ada)
        return Item.objects.get(parent=self.list, title="New")

    def test_another_items_file_is_shared(self):
        secret = ops.create_todo(
            todolist=self.internal, title="Secret", creator=self.ada
        )
        file = upload(self.project, self.ada)
        ops.update_todo(secret, actor=self.ada, notes=file.markdown)
        todo = self.added(f"- New\n\n  {file.markdown}\n")
        shared = Attachment.objects.get(item=todo)
        self.assertEqual(shared.uploaded_by, self.ada)
        self.assertEqual(todo.todo.notes, shared.markdown)
        self.assertEqual(Attachment.objects.get(pk=file.pk).item_id, secret.pk)

    def test_own_upload_is_linked(self):
        file = upload(self.project, self.ada)
        todo = self.added(f"- New\n\n  {file.markdown}\n")
        self.assertEqual(Attachment.objects.get(pk=file.pk).item_id, todo.pk)
        self.assertEqual(todo.todo.notes, file.markdown)

    def test_a_file_on_the_first_line(self):
        """Goes into the notes, the title keeps its name (decided
        2026-12-08 by the user, verification round 20: the reference was
        lost, the file deleted the next day)"""
        file, other = upload(self.project, self.ada), upload(self.project, self.ada)
        ops.add_from_text(
            self.list,
            f"- {file.markdown}\n- See {other.markdown} now\n  more\n",
            actor=self.ada,
        )
        alone = Item.objects.get(parent=self.list, title=file.name)
        self.assertEqual(alone.todo.notes, file.markdown)
        self.assertEqual(Attachment.objects.get(pk=file.pk).item_id, alone.pk)
        see = Item.objects.get(parent=self.list, title=f"See {other.name} now")
        self.assertEqual(see.todo.notes, f"{other.markdown}\n\nmore")
        self.assertEqual(Attachment.objects.get(pk=other.pk).item_id, see.pk)

    def test_a_file_on_a_long_line(self):
        """The notes start with the line as written (decided 2026-12-09 by
        the user, verification round 22: the title, a code span's
        backticks without it, opened a fence there, the file's reference
        was code and the file deleted the next day)"""
        for start in ["plain", "`` ``` ``"]:
            with self.subTest(start):
                file = upload(self.project, self.ada)
                line = f"{start} {'x' * 500} {file.markdown}"
                ops.add_from_text(self.list, f"- {line}\n  more\n", actor=self.ada)
                todo = Item.objects.filter(parent=self.list).latest("pk")
                self.assertEqual(todo.todo.notes, f"{line}\n\nmore")
                self.assertEqual(Attachment.objects.get(pk=file.pk).item_id, todo.pk)

    def test_a_file_on_a_line_of_plain_text(self):
        file = upload(self.project, self.ada)
        ops.add_from_text(self.list, f"Look at {file.markdown}\n", actor=self.ada)
        todo = Item.objects.get(parent=self.list, title=f"Look at {file.name}")
        self.assertEqual(todo.todo.notes, file.markdown)
        self.assertEqual(Attachment.objects.get(pk=file.pk).item_id, todo.pk)

    def test_not_what_the_adder_cant_see(self):
        """A client's reference to an internal file isn't shared"""
        secret = ops.create_todo(
            todolist=self.internal, title="Secret", creator=self.ada
        )
        file = upload(self.project, self.ada)
        ops.update_todo(secret, actor=self.ada, notes=file.markdown)
        ops.add_from_text(self.list, f"- New\n\n  {file.markdown}\n", actor=self.cleo)
        todo = Item.objects.get(parent=self.list, title="New")
        self.assertFalse(Attachment.objects.filter(item=todo).exists())
        self.assertEqual(todo.todo.notes, file.markdown)


class TellingTest(Fixture, TestCase):
    """Adding from text tells the people mentioned in the to-dos, once
    per person and adding, by the list's ``added_todos`` event (decided
    2026-12-07 by the user: no longer silent)"""

    def setUp(self):
        super().setUp()
        self.dan = person("Dan")
        self.project.memberships.create(user=self.dan)

    def text(self):
        bob, cleo = syntax(self.bob), syntax(self.cleo)
        return (
            f"- Call {bob}\n"
            f"- Book the hall\n\n  Ask {bob} and {cleo}\n"
            f"- Print\n\n  {bob} knows\n"
        )

    def add(self, todolist=None):
        Event.objects.all().delete()
        with self.captureOnCommitCallbacks(execute=True):
            ops.add_from_text(todolist or self.list, self.text(), actor=self.ada)
        return Event.objects.get(action=Action.ADDED_TODOS)

    def test_one_notification_per_person(self):
        event = self.add()
        self.assertEqual(event.data["mentioned"], sorted([self.bob.pk, self.cleo.pk]))
        self.assertEqual(
            sorted(Notification.objects.values_list("user", "event")),
            sorted([(self.bob.pk, event.pk), (self.cleo.pk, event.pk)]),
        )
        # Stored and subscribed like the to-do form's mentions; the title
        # keeps the mention
        call = Item.objects.get(parent=self.list, title=f"Call {syntax(self.bob)}")
        hall = Item.objects.get(parent=self.list, title="Book the hall")
        self.assertEqual(
            set(Mention.objects.values_list("item", "user")),
            {
                (call.pk, self.bob.pk),
                (hall.pk, self.bob.pk),
                (hall.pk, self.cleo.pk),
                (Item.objects.get(title="Print").pk, self.bob.pk),
            },
        )
        self.assertTrue(Subscription.objects.filter(user=self.cleo, item=hall).exists())
        # One mail each, about the list
        Notification.objects.update(created_at=timezone.now() - dt.timedelta(hours=1))
        with self.captureOnCommitCallbacks(execute=True):
            call_command("send_mails", verbosity=0)
        self.assertEqual(
            sorted(m.to[0] for m in mail.outbox), [self.bob.email, self.cleo.email]
        )
        self.assertIn("Ada Example added 3 to-dos.", mail.outbox[0].body)

    def test_escaped_or_in_code_tells_nobody(self):
        # Verification round 22: the title made a mention of it
        pk = self.bob.pk
        ops.add_from_text(
            self.list,
            f"- Call \\[@Bob\\](person:{pk})\n- Run `[@Bob](person:{pk})`\n",
            actor=self.ada,
        )
        self.assertEqual(
            sorted(
                Item.objects.filter(parent=self.list).values_list("title", flat=True)
            ),
            sorted([
                "Old to-do",
                f"Call \\[@Bob](person:{pk})",
                f"Run \\[@Bob](person:{pk})",
            ]),
        )
        self.assertFalse(Mention.objects.exists())
        self.assertFalse(Notification.objects.exists())

    def test_watchers_and_the_mentioned_once(self):
        subscribe(self.bob, self.list)
        subscribe(self.dan, self.list)
        self.add()
        self.assertEqual(
            sorted(Notification.objects.values_list("user", flat=True)),
            sorted([self.bob.pk, self.cleo.pk, self.dan.pk]),
        )

    def test_clients_not_about_internal_to_dos(self):
        event = self.add(self.internal)
        self.assertFalse(event.is_client_visible)
        self.assertEqual(event.data["mentioned"], [self.bob.pk])
        self.assertFalse(Mention.objects.filter(user=self.cleo).exists())
        self.assertEqual(
            list(Notification.objects.values_list("user", flat=True)), [self.bob.pk]
        )

    def test_a_later_edit_doesnt_mention_again(self):
        """Told of the edit as subscribers, not mentioned anew"""
        self.add()
        hall = Item.objects.get(parent=self.list, title="Book the hall")
        with self.captureOnCommitCallbacks(execute=True):
            ops.update_todo(
                hall, actor=self.ada, notes=f"{hall.todo.notes}\n\nAnd more"
            )
        edit = Event.objects.get(item=hall, action=Action.EDITED)
        self.assertNotIn("mentioned", edit.data)
        self.assertEqual(Mention.objects.filter(item=hall).count(), 2)

    def test_removing_the_mention_before_the_mail(self):
        """Like any mention removed before its mail (``forget_mentions()``),
        unless another to-do of the adding still mentions the person"""
        event = self.add()
        hall = Item.objects.get(parent=self.list, title="Book the hall")
        with self.captureOnCommitCallbacks(execute=True):
            ops.update_todo(hall, actor=self.ada, notes="Ask nobody")
        event.refresh_from_db()
        self.assertEqual(event.data["mentioned"], [self.bob.pk])
        self.assertEqual(
            list(
                Notification.objects.filter(event=event).values_list("user", flat=True)
            ),
            [self.bob.pk],
        )

    def test_through_the_page(self):
        self.client.force_login(self.ada)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(
                reverse("list_from_text", args=[self.list.pk]),
                {"todolist": self.list.pk, "text": self.text()},
            )
        self.assertEqual(
            sorted(Notification.objects.values_list("user", flat=True)),
            sorted([self.bob.pk, self.cleo.pk]),
        )

    def test_the_preview_shows_mentions_as_names(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            reverse("list_from_text_preview", args=[self.list.pk]),
            {"todolist": self.list.pk, "text": self.text()},
        )
        self.assertContains(response, "Call @Bob")
        self.assertNotContains(response, "person:")

    def test_a_heading_with_a_mention(self):
        """Groups are titled "Ask @Bob", their titles aren't Markdown
        (decided 2026-12-08 by the user, verification round 20: the syntax
        with the person's ID was the group's title, shown to clients)"""
        text = f"## Ask {syntax(self.bob)}\n\n- Call\n"
        self.assertEqual(from_text.parse(text).sections[1].title, "Ask @Bob")
        self.client.force_login(self.ada)
        response = self.client.post(
            reverse("list_from_text_preview", args=[self.list.pk]),
            {"todolist": self.list.pk, "text": text},
        )
        self.assertContains(response, "Ask @Bob")
        self.assertNotContains(response, "person:")
        ops.add_from_text(self.list, text, actor=self.ada)
        call = Item.objects.get(parent=self.list, title="Call")
        self.assertEqual(call.todo.group.title, "Ask @Bob")
        # And again into the same group
        ops.add_from_text(self.list, text.replace("Call", "Mail"), actor=self.ada)
        mail = Item.objects.get(parent=self.list, title="Mail")
        self.assertEqual(mail.todo.group, call.todo.group)

    def test_through_the_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f"/api/v1/lists/{self.internal.pk}/todos/from-text/",
                {"text": self.text()},
                content_type="application/json",
                headers={"authorization": f"Bearer {secret}"},
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            list(Notification.objects.values_list("user", flat=True)), [self.bob.pk]
        )


class AddressLabelsTest(Fixture, TestCase):
    """An address written as a mention's label becomes the neutral name
    ("Someone at …", ``names.mention_label()``) before titles are cut and
    in group titles (found 2026-12-08, verification round 21)"""

    def setUp(self):
        super().setUp()
        own = organization("O" * 60, is_own=True)
        self.zed = User.objects.create_user(
            "zed@example.org", full_name="", organization=own
        )
        self.project.memberships.create(user=self.zed)
        self.someone = f"Someone at {'O' * 60}"
        self.line = f"{'x' * 470} [@zed](person:{self.zed.pk})"

    def test_parsed(self):
        todo = from_text.parse(f"- {self.line}\n").todos[0]
        self.assertLessEqual(len(todo.title), 500)
        self.assertEqual(todo.title, "x" * 470 + "…")
        # The line as written; saving makes the label neutral
        self.assertEqual(todo.notes, self.line)
        ops.add_from_text(self.list, f"- {self.line}\n", actor=self.ada)
        todo = Item.objects.get(parent=self.list, title__startswith="xxx")
        self.assertEqual(
            todo.todo.notes, f"{'x' * 470} [@{self.someone}](person:{self.zed.pk})"
        )

    def test_a_file_through_the_page(self):
        # A file's text isn't the form's field, whose labels the form makes
        # safe before the text is read (``biwak.forms``)
        self.client.force_login(self.ada)
        upload = SimpleUploadedFile(
            "plan.md", f"- {self.line}\n".encode(), content_type="text/markdown"
        )
        response = self.client.post(
            reverse("list_from_text", args=[self.list.pk]),
            {"todolist": self.list.pk, "text": "", "file": upload},
        )
        self.assertEqual(response.status_code, 302)
        todo = Item.objects.get(parent=self.list, title__startswith="xxx")
        self.assertEqual(todo.title, "x" * 470 + "…")

    def test_through_the_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        response = self.client.post(
            f"/api/v1/lists/{self.list.pk}/todos/from-text/",
            {"text": f"- {self.line}\n"},
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 201, response.content)

    def test_a_short_title(self):
        todo = from_text.parse(f"- Ask [@zed](person:{self.zed.pk})\n").todos[0]
        self.assertEqual(todo.title, f"Ask [@{self.someone}](person:{self.zed.pk})")

    def test_other_ways_to_write_the_link(self):
        # Verification round 22: the people were looked up by the syntax
        # alone, the address stayed in the title
        pk = self.zed.pk
        for text in [
            f"- Ask [@zed@example.org](<person:{pk}>)\n",
            f'- Ask [@zed@example.org](person:{pk} "x")\n',
        ]:
            with self.subTest(text):
                todo = from_text.parse(text).todos[0]
                self.assertEqual(todo.title, f"Ask [@{self.someone}](person:{pk})")

    def test_a_heading(self):
        for label in ["zed", "zed@example.org"]:
            with self.subTest(label):
                text = f"## Ask [@{label}](person:{self.zed.pk})\n\n- Call\n"
                self.assertEqual(
                    from_text.parse(text).sections[1].title, f"Ask @{self.someone}"
                )


class FileHeadingsTest(Fixture, TestCase):
    """A heading with a file is refused, naming the heading: a group's
    title can't keep it (decided 2026-12-08 by the user, verification
    round 21: the file was lost)"""

    def text(self):
        return (
            "## Plan ![sketch](attachment:abcdefgh12345678)\n- Draw\n"
            "## [Brief](attachment:ijklmnop12345678)\n- Read\n"
            "## Later\n- Ship\n"
        )

    def test_the_plan(self):
        plan = from_text.plan(self.list.todolist, self.text())
        self.assertEqual(
            plan.problem,
            "Headings can’t have files: a group’s title can’t keep them. Move "
            "the files under a list item: Plan sketch, Brief",
        )
        plan = from_text.plan(self.list.todolist, self.text().split("## [")[0])
        self.assertEqual(
            plan.problem,
            "A heading can’t have files: a group’s title can’t keep them. Move "
            "the files under a list item: Plan sketch",
        )

    def test_refused(self):
        with self.assertRaises(ops.FromTextRefused):
            ops.add_from_text(self.list, self.text(), actor=self.ada)
        self.assertEqual(Item.objects.filter(parent=self.list).count(), 1)

    def test_the_form(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            reverse("list_from_text", args=[self.list.pk]),
            {"todolist": self.list.pk, "text": self.text()},
        )
        self.assertContains(response, "Plan sketch, Brief")
        self.assertEqual(Item.objects.filter(parent=self.list).count(), 1)

    def test_the_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        response = self.client.post(
            f"/api/v1/lists/{self.list.pk}/todos/from-text/",
            {"text": self.text()},
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Plan sketch, Brief", response.json()["detail"])

    def test_other_links_and_images(self):
        text = "## Plan ![logo](https://example.com/logo.png) [site](https://example.com)\n- Draw\n"
        self.assertEqual(from_text.plan(self.list.todolist, text).problem, "")


class ViewTest(Fixture, TestCase):
    def url(self, item=None):
        return reverse("list_from_text", args=[(item or self.list).pk])

    def test_modal_and_page(self):
        self.client.force_login(self.ada)
        response = self.client.get(self.url(), headers=MODAL)
        assert_modal(self, response, title="Add from text…")
        self.assertContains(response, "Paste a text or choose a file.")
        self.assertContains(response, 'data-ready="false"')
        # A plain textarea, not the editor
        self.assertNotContains(response, "data-toolbar")
        assert_page(self, self.client.get(self.url()), title="Add from text…")

    def test_adding_as_staff(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            self.url(),
            {"todolist": self.list.pk, "text": "# Later\n- One\n- Two\n"},
            headers=MODAL,
        )
        assert_modal_redirect(self, response, self.list.get_absolute_url())
        self.assertEqual([t.title for t in self.todos()][1:], ["One", "Two"])

    def test_another_list(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            self.url(), {"todolist": self.internal.pk, "text": "- Elsewhere\n"}
        )
        self.assertRedirects(response, self.internal.get_absolute_url())
        self.assertEqual([t.title for t in self.todos(self.internal)], ["Elsewhere"])

    def test_a_file_without_javascript(self):
        self.client.force_login(self.ada)
        upload = SimpleUploadedFile(
            "plan.md", b"- From the file\n", content_type="text/markdown"
        )
        self.client.post(
            self.url(), {"todolist": self.list.pk, "text": "- Typed\n", "file": upload}
        )
        self.assertEqual(
            [t.title for t in self.todos()][1:], ["Typed", "From the file"]
        )

    def test_other_files_are_refused(self):
        self.client.force_login(self.ada)
        upload = SimpleUploadedFile("a.png", b"\x89PNG", content_type="image/png")
        response = self.client.post(
            self.url(), {"todolist": self.list.pk, "file": upload}
        )
        self.assertContains(response, "Only text files can be added as to-dos.")
        self.assertEqual(len(self.todos()), 1)

    def test_errors_and_the_preview_after_posting(self):
        self.client.force_login(self.ada)
        text = "".join(f"- {n}\n" for n in range(501))
        response = self.client.post(
            self.url(), {"todolist": self.list.pk, "text": text}, headers=MODAL
        )
        self.assertContains(response, "This text has 501 to-dos")
        self.assertEqual(len(self.todos()), 1)

    def test_preview(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            reverse("list_from_text_preview", args=[self.list.pk]),
            {"todolist": self.list.pk, "text": EXAMPLE},
        )
        self.assertContains(response, 'data-label="Add 5 to-dos"')
        self.assertContains(response, 'data-ready="true"')
        self.assertContains(response, "Design")
        self.assertContains(response, ">existing<")
        self.assertContains(response, ">new<")
        self.assertContains(response, "1/2")
        self.assertContains(
            response, "2 paragraphs aren’t list items and are left out."
        )
        self.assertEqual(len(self.todos()), 1)

    def test_clients(self):
        self.client.force_login(self.cleo)
        # Internal lists aren't there
        self.assertEqual(self.client.get(self.url(self.internal)).status_code, 404)
        response = self.client.get(self.url(), headers=MODAL)
        assert_modal(self, response, title="Add from text…")
        self.assertNotContains(response, "Internal")
        # New groups only in lists they created
        response = self.client.post(
            reverse("list_from_text_preview", args=[self.list.pk]),
            {"todolist": self.list.pk, "text": "# New\n- One\n"},
        )
        self.assertContains(response, "Only the list’s creator can add groups.")
        self.assertContains(response, 'data-ready="false"')
        response = self.client.post(
            self.url(), {"todolist": self.list.pk, "text": "- One\n"}, headers=MODAL
        )
        assert_modal_redirect(self, response)
        self.assertEqual(Item.objects.get(title="One").creator, self.cleo)
        # Not into the internal list by its ID either
        response = self.client.post(
            self.url(), {"todolist": self.internal.pk, "text": "- Two\n"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Item.objects.filter(title="Two").exists())

    def test_the_more_menu_and_the_drop_zone(self):
        self.client.force_login(self.cleo)
        response = self.client.get(self.list.get_absolute_url())
        self.assertContains(response, self.url())
        self.assertContains(response, "data-drop-text-page")
        response = self.client.get(self.project.get_absolute_url())
        self.assertContains(response, f'data-drop-text="{self.url()}"')
        ops.archive(self.list, actor=self.ada)
        response = self.client.get(self.list.get_absolute_url())
        self.assertNotContains(response, self.url())
        self.assertEqual(self.client.get(self.url()).status_code, 403)

    def test_palette(self):
        for user in [self.ada, self.cleo]:
            self.client.force_login(user)
            response = self.client.get(self.list.get_absolute_url())
            actions = {a["label"]: a for a in palette_data(response)["actions"]}
            self.assertEqual(actions["Add from text…"]["url"], self.url())
        ops.archive(self.list, actor=self.ada)
        response = self.client.get(self.list.get_absolute_url())
        labels = {a["label"] for a in palette_data(response)["actions"]}
        self.assertNotIn("Add from text…", labels)

    def test_feed_and_mail(self):
        subscribe(self.ada, self.list)
        with self.captureOnCommitCallbacks(execute=True):
            ops.add_from_text(self.list, "- One\n- Two\n", actor=self.bob)
        self.client.force_login(self.ada)
        response = self.client.get(reverse("feed"))
        self.assertContains(response, "added 2 to-dos to")
        event = Event.objects.get(action=Action.ADDED_TODOS)
        self.assertEqual(mails.describe(event, self.ada), "Bob Example added 2 to-dos.")


class APITest(Fixture, TestCase):
    def api(self, user):
        _token, secret = APIToken.create_for(user=user, title="T", access="write")
        return {"authorization": f"Bearer {secret}"}

    def post(self, user, text, *, preview=False, item=None):
        return self.client.post(
            f"/api/v1/lists/{(item or self.list).pk}/todos/from-text/",
            {"text": text, "preview": preview},
            content_type="application/json",
            headers=self.api(user),
        )

    def test_preview(self):
        response = self.post(self.ada, EXAMPLE, preview=True)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["added"])
        self.assertEqual(data["count"], 5)
        self.assertEqual(data["left_out"], 2)
        self.assertEqual(
            [(g["title"], g["new"], g["id"]) for g in data["groups"]],
            [
                (None, False, None),
                ("Design", False, self.design.pk),
                ("Later", True, None),
            ],
        )
        logo = data["groups"][1]["todos"][0]
        self.assertEqual(
            (logo["title"], logo["checklist_done"], logo["checklist_total"]),
            ("Draw the logo", 1, 2),
        )
        self.assertEqual(len(self.todos()), 1)

    def test_adding(self):
        response = self.post(self.ada, EXAMPLE)
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertTrue(data["added"])
        later = data["groups"][2]
        self.assertTrue(later["new"])
        self.assertIsNotNone(later["id"])
        ids = [t["id"] for g in data["groups"] for t in g["todos"]]
        self.assertEqual(len(self.todos()), 6)
        self.assertTrue(all(ids))

    def test_problems(self):
        response = self.post(self.ada, "")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self.post(self.ada, "", preview=True).json()["problem"],
            "Paste a text or choose a file.",
        )

    def test_clients(self):
        self.assertEqual(
            self.post(self.cleo, "- x\n", item=self.internal).status_code, 404
        )
        response = self.post(self.cleo, "# New\n- x\n")
        self.assertEqual(response.status_code, 400)
        self.assertIn("creator", json.dumps(response.json()))
        self.assertEqual(self.post(self.cleo, "- x\n").status_code, 201)


class GroupTitlesMigrationTest(Fixture, TestCase):
    def test_titles_with_the_syntax(self):
        from importlib import import_module

        from django.apps import apps

        from biwak.items.models import Group

        migration = import_module(
            "biwak.items.migrations.0034_group_titles_without_mentions"
        )
        group = ops.create_group(
            todolist=self.list.todolist, title=f"Ask {syntax(self.bob)}"
        )
        migration.plain_titles(apps, None)
        self.assertEqual(Group.objects.get(pk=group.pk).title, "Ask @Bob")
        self.assertEqual(Group.objects.get(pk=self.design.pk).title, "Design")
