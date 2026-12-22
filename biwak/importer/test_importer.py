"""The Basecamp importer against recorded shapes with made-up data
(specs/import-basecamp.md)"""

import datetime as dt
import importlib
import io
import re
from contextlib import ExitStack, contextmanager
from unittest import mock
from urllib.parse import unquote

from django.apps import apps
from django.contrib.contenttypes.models import ContentType
from django.core import mail
from django.core.management import CommandError, call_command
from django.db import connection
from django.db.models import Max
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from biwak.accounts.middleware import set_user_name
from biwak.accounts.models import User
from biwak.activity.models import Action, Event, Notification, Subscription
from biwak.audit.models import IMPORT_USER_NAME, LoggedAction
from biwak.bookmarks.models import Bookmark
from biwak.checkins.models import Answer, Occurrence, Question
from biwak.collab import live, ytext
from biwak.files import attachments
from biwak.files.models import Attachment, FileVersion
from biwak.importer import client as client_api, importer as importer_module, support
from biwak.importer.importer import Importer, ImportRefused
from biwak.importer.models import MERGED_FROM, ImportedObject
from biwak.items import operations as ops, visibility
from biwak.items.models import (
    Comment,
    Group,
    Item,
    Kind,
    MessageCategory,
    Status,
    Todo,
    TodoList,
)
from biwak.organizations import activation
from biwak.organizations.models import Organization
from biwak.projects import locks, operations as project_ops
from biwak.projects.models import Membership, Project
from biwak.templatetags.biwak import render_markdown
from biwak.test_utils import organization, person, png_claiming


def at(text):
    return dt.datetime.fromisoformat(text)


# Writes (``watched()``): the import's own rows are written before the
# projects' locks, outside any project (mappings, people, organizations)
WRITE = re.compile(r'^\s*(?:INSERT INTO|UPDATE|DELETE FROM) "(\w+)"')
OWN_TABLES = ("importer_", "accounts_", "organizations_", "audit_")


@contextmanager
def stopped_at_twin():
    """The run stops once just before creating an "(internal)" twin of a
    list (``Importer._upsert()`` of one taken for new)"""
    original, stopped = Importer._upsert, []

    def upsert(importer, bc_type, rec, **kwargs):
        new = importer._mappings.get((bc_type, rec["id"]), False) is None
        if bc_type.startswith("Todolist::Internal") and new and not stopped:
            stopped.append(bc_type)
            raise ConnectionError("down")
        return original(importer, bc_type, rec, **kwargs)

    with mock.patch.object(Importer, "_upsert", upsert):
        yield stopped


class ImportCase(TestCase):
    """Ada (staff) runs the import; Bob and Cleo don't have accounts yet

    Classes whose tests all start from the same import run it once in
    ``setUpTestData()`` (``import_once()``): each test starts from its
    result, the database rolled back, the client (its data, its counts)
    and Ada copied (Django's ``TestData``)."""

    @classmethod
    def setUpTestData(cls):
        cls.ada = person("Ada", is_admin=True)
        cls.client_ = support.FakeClient()

    @classmethod
    def import_once(cls, **kwargs):
        """The import every test of the class starts from"""
        return Importer(cls.client_, actor=cls.ada, **kwargs).run(support.PROJECT)

    def run_import(self, **kwargs):
        importer = Importer(self.client_, actor=self.ada, **kwargs)
        return importer.run(support.PROJECT)

    def titles(self, qs):
        return {item.title for item in qs}

    @property
    def project(self):
        return Project.objects.get()

    def names(self, users):
        return {str(user) for user in users}

    def item(self, title, kind=None):
        found = Item.objects.filter(title=title, **({"kind": kind} if kind else {}))
        return found.get()


class ImportEveryKindTest(ImportCase):
    def test_every_row_of_the_mapping(self):
        self.run_import()
        project = self.project
        self.assertEqual(project.name, "Camp kitchen")
        self.assertFalse(project.is_all_access)
        self.assertEqual(project.created_at, at("2026-01-05T09:00:00+00:00"))

        # To-do lists, groups, to-dos
        kinds = lambda kind: self.titles(Item.objects.filter(kind=kind))  # noqa: E731
        self.assertEqual(
            kinds(Kind.LIST),
            {
                "Kitchen plan",
                "Kitchen plan (internal)",
                "Budget",
                "Old ideas",
                "Planning board",
            },
        )
        plan = self.item("Kitchen plan")
        self.assertEqual(plan.todolist.view, TodoList.View.LIST)
        # Eve has no account here: plain text
        self.assertEqual(
            plan.todolist.description, "What we cook, @Eve knows the rest."
        )
        self.assertEqual(self.item("Planning board").todolist.view, TodoList.View.BOARD)
        self.assertEqual(self.item("Old ideas").status, Status.ARCHIVED)
        self.assertEqual(
            kinds(Kind.TODO),
            {
                "Buy giraffe food",
                "Pick a camp date",
                "Peel potatoes",
                "Negotiate the price",
                "Whale watching",
                "New menu",
                "Order pots",
                "Raise the rate for Cleo",
            },
        )
        self.assertEqual(
            list(
                Group.objects.order_by("pk").values_list(
                    "todolist__item__title", "title", "color"
                )
            ),
            [
                ("Kitchen plan", "Week 1", ""),
                # The columns' colors, nearest in the palette; white is none
                ("Planning board", "Triage", ""),
                ("Planning board", "Cooking", "ember"),
                ("Planning board", "Done", ""),
            ],
        )
        peel = self.item("Peel potatoes")
        self.assertEqual(peel.todo.group.title, "Week 1")
        self.assertEqual(self.item("New menu").todo.group.title, "Triage")
        self.assertEqual(self.item("Order pots").todo.group.title, "Done")
        self.assertTrue(self.item("Order pots").todo.is_completed)
        self.assertIn("- [x] Find inspiration", self.item("New menu").todo.notes)
        self.assertIn("- [ ] Write it down", self.item("New menu").todo.notes)

        food = self.item("Buy giraffe food")
        self.assertEqual(food.todo.due_on, dt.date(2026, 6, 1))
        self.assertEqual(food.todo.starts_on, dt.date(2026, 5, 28))
        self.assertEqual(
            self.names(food.todo.assignees.all()), {"Bob Example", "Cleo Example"}
        )
        # Basecamp doesn't say who assigned
        self.assertEqual(
            list(food.todo.assignment_set.values_list("assigned_by", flat=True)),
            [None, None],
        )
        self.assertIn("[@Bob](person:", food.todo.notes)
        # Links to recordings keep Basecamp's address, shown through the
        # trampoline to the import (biwak/importer/links.py)
        self.assertIn(
            f"[the announcement]({support.APP}/buckets/{support.PROJECT}/messages/2001)",
            food.todo.notes,
        )
        self.assertIn('href="/basecamp/?to=', render_markdown(food.todo.notes))
        done = self.item("Pick a camp date")
        self.assertEqual(done.todo.completed_at, at("2026-01-08T16:30:00+00:00"))
        self.assertEqual(done.todo.completed_by, self.ada)
        # Archived to-dos come in completed, not archived (specs/archiving.md)
        whale = self.item("Whale watching")
        self.assertEqual(whale.status, Status.ACTIVE)
        self.assertEqual(whale.todo.completed_at, at("2026-01-08T09:00:00+00:00"))
        # Basecamp doesn't say who archived: by nobody (decided 2026-11-28)
        self.assertIsNone(whale.todo.completed_by)

        # Messages
        announcement = self.item("We have a camp")
        self.assertEqual(announcement.message.category.name, "Announcement")
        self.assertIn(
            f"[@Cleo](person:{User.objects.get(email='cleo@example.org').pk})",
            announcement.message.content,
        )
        link = re.search(
            r'href="/basecamp/\?to=([^"]+)"',
            render_markdown(announcement.message.content),
        )
        self.client.force_login(self.ada)
        self.assertRedirects(
            self.client.get("/basecamp/", {"to": unquote(link[1])}),
            food.get_absolute_url(),
            fetch_redirect_response=False,
        )
        # Announcement and the email forwards' category
        self.assertEqual(MessageCategory.objects.count(), 2)
        # The board's order from the original times (specs/files.md)
        self.assertEqual(
            announcement.message.last_activity_at,
            max([
                announcement.created_at,
                *announcement.comments.values_list("created_at", flat=True),
            ]),
        )
        latest = announcement.comments.order_by("created_at", "pk").last()
        self.assertEqual(
            announcement.message.last_commenter, latest.author if latest else None
        )

        # Folders, docs, files
        self.assertEqual(
            kinds(Kind.FOLDER),
            {"Public", "Private", "Mixed", "Mixed (internal)", "Deeper"},
        )
        self.assertEqual(self.item("Deeper").parent.title, "Private")
        self.assertEqual(self.item("Public doc").parent.title, "Public")
        self.assertEqual(self.item("Shopping list").parent, None)
        self.assertEqual(
            self.item("Shopping list").doc.content, "# Shopping list\n\nText"
        )
        self.assertEqual(kinds(Kind.FILE), {"plan.png", "map.png", "salaries.png"})
        upload = self.item("map.png").upload
        self.assertEqual(upload.description, "Check this")
        self.assertEqual(upload.versions.get().name, "map.png")

        # Check-ins
        q = Question.objects.get(item__title="What did you cook today?")
        self.assertEqual(
            q.rule,
            "FREQ=WEEKLY;BYDAY=FR,MO,TH,TU,WE".replace(
                "FR,MO,TH,TU,WE", "MO,TU,WE,TH,FR"
            ),
        )
        self.assertEqual(q.starts_on, dt.date(2026, 2, 11))
        self.assertEqual(q.time_of_day, dt.time(9, 0))
        self.assertTrue(q.is_paused)
        self.assertEqual(
            Question.objects.get(item__title="Any worries?").rule,
            "FREQ=MONTHLY;BYMONTHDAY=5",
        )
        self.assertEqual(Occurrence.objects.filter(question=q).count(), 2)
        self.assertEqual(Answer.objects.filter(occurrence__question=q).count(), 3)
        self.assertEqual(self.names(q.people.all()), {"Ada Example", "Bob Example"})

        # Email forwards: internal messages by the forwarder in their own
        # category, the original sender in a line above the mail's lines,
        # the replies as comments
        delivery = self.item("Delivery on Monday")
        bob = User.objects.get(email="bob@example.org")
        self.assertEqual(delivery.kind, Kind.MESSAGE)
        self.assertEqual(delivery.creator, bob)
        self.assertFalse(delivery.visible_to_clients)
        self.assertEqual(
            (delivery.message.category.name, delivery.message.category.emoji),
            ("Email forwards", "\N{INCOMING ENVELOPE}"),
        )
        receipt = Attachment.objects.get(name="receipt.png")
        self.assertEqual(receipt.item, delivery)
        self.assertEqual(
            delivery.message.content,
            "Forwarded from <orders@example.org>, 20 Jan 2026\n\n"
            "Hello Bob\n\nWe deliver on Monday, see\n"
            "https://example.org/delivery\n\n"
            "> Can you deliver soon?\n\n"
            f"![receipt.png](attachment:{receipt.key})",
        )
        self.assertEqual(delivery.created_at, at("2026-01-20T09:00:00+00:00"))
        self.assertEqual(
            list(delivery.comments.values_list("author__email", "content")),
            [("ada@example.org", "Thanks, noted")],
        )
        self.assertEqual(
            self.names(User.objects.filter(subscriptions__item=delivery)),
            {"Bob Example"},
        )

        # Comments, attachments
        self.assertEqual(Comment.objects.count(), 5)
        self.assertEqual(Comment.objects.filter(item=food).count(), 2)
        negotiate = self.item("Negotiate the price")
        attachment = Attachment.objects.get(name="menu.png")
        self.assertEqual(attachment.item, negotiate)
        self.assertIn(f"![menu.png](attachment:{attachment.key})", negotiate.todo.notes)

        # Subscriptions as in Basecamp, bookmarks
        self.assertEqual(
            self.names(User.objects.filter(subscriptions__item=food)),
            {"Ada Example", "Bob Example"},
        )
        self.assertEqual(
            list(Bookmark.objects.values_list("user", "item")),
            [(self.ada.pk, announcement.pk)],
        )

    def test_profile_images_are_imported_unless_generated(self):
        report = self.run_import()
        ada = User.objects.get(pk=self.ada.pk)
        bob = User.objects.get(email="bob@example.org")
        cleo = User.objects.get(email="cleo@example.org")
        # Ada's is Basecamp's own initials: skipped; the others are kept
        self.assertEqual(ada.image, "")
        self.assertTrue(bob.image.endswith(".webp"))
        self.assertTrue(cleo.image.endswith(".webp"))
        self.assertEqual(report.images, ["Bob Example", "Cleo Example"])
        self.assertEqual(report.generated, ["Ada Example"])
        self.assertIn("Profile images imported:", report.as_text())
        self.assertIn("generated by Basecamp", report.as_text())
        avatars = [url for url in self.client_.downloads if "avatar" in url]
        self.assertEqual(len(avatars), 3)
        # The per-person request has the URL, people.json hasn't
        self.assertIn(("/people/2.json", {}), self.client_.requests)

    def test_profile_images_are_fetched_once(self):
        self.run_import()
        downloads = len(self.client_.downloads)
        self.run_import()
        # Only Ada, who has none, is looked at again
        self.assertEqual(len(self.client_.downloads), downloads + 1)

    def test_profile_images_never_overwrite_ones_set_in_biwak(self):
        bob = User.objects.create_user("bob@example.org", full_name="Bob Example")
        bob.image = "people/mine.webp"
        bob.save()
        self.run_import()
        bob.refresh_from_db()
        self.assertEqual(bob.image, "people/mine.webp")
        self.assertNotIn(support.avatar_url(2), self.client_.downloads)
        self.assertNotIn(("/people/2.json", {}), self.client_.requests)

    def test_a_dry_run_fetches_no_profile_images(self):
        self.run_import(dry_run=True)
        self.assertFalse([r for r in self.client_.requests if r[0] == "/people/1.json"])
        self.assertEqual(self.client_.downloads, [])

    def test_a_missing_profile_image_is_a_problem(self):
        del self.client_.files[support.avatar_url(2)]
        report = self.run_import()
        self.assertTrue(any("Bob Example" in p for p in report.problems))
        self.assertEqual(User.objects.get(email="bob@example.org").image, "")

    def test_a_profile_image_with_too_many_pixels_is_a_problem(self):
        """Not decoded at all (found 2026-11-29, verification round 7)"""
        self.client_.files[support.avatar_url(2)] = png_claiming(8000, 8000)
        report = self.run_import()
        self.assertTrue(
            any(
                "Profile image of Bob Example not imported" in p
                and "50 megapixels" in p
                for p in report.problems
            ),
            report.problems,
        )
        self.assertEqual(User.objects.get(email="bob@example.org").image, "")

    def test_people(self):
        self.run_import()
        self.assertEqual(User.objects.filter(email="ada@example.org").count(), 1)
        bob = User.objects.get(email="bob@example.org")
        # Own staff active in Basecamp are active (decided 2026-11-22)
        self.assertTrue(bob.is_active)
        self.assertFalse(bob.is_client)
        cleo = User.objects.get(email="cleo@example.org")
        self.assertFalse(cleo.is_active)
        self.assertTrue(cleo.is_client)
        self.assertEqual(cleo.organization.name, "Example Client Ltd")
        self.assertEqual(
            self.names(User.objects.filter(memberships__project=self.project)),
            {"Ada Example", "Bob Example", "Cleo Example"},
        )
        # Eve was only mentioned: no account, no membership
        self.assertFalse(User.objects.filter(email="eve@example.org").exists())

    def test_authors_and_times_are_the_originals(self):
        self.run_import()
        food = self.item("Buy giraffe food")
        self.assertEqual(food.creator, self.ada)
        self.assertEqual(food.created_at, at("2026-01-07T08:00:00+00:00"))
        self.assertEqual(food.updated_at, at("2026-01-09T08:00:00+00:00"))
        created = Event.objects.get(item=food, action="created")
        self.assertEqual(created.created_at, at("2026-01-07T08:00:00+00:00"))
        self.assertEqual(created.actor, self.ada)
        comment = Comment.objects.get(item=food, content="Done by Friday.")
        self.assertEqual(comment.author.email, "bob@example.org")
        self.assertEqual(comment.created_at, at("2026-01-10T08:00:00+00:00"))
        self.assertEqual(
            Event.objects.get(
                item=food, action="commented", actor=comment.author
            ).created_at,
            at("2026-01-10T08:00:00+00:00"),
        )
        completed = Event.objects.get(
            item=self.item("Pick a camp date"), action="completed"
        )
        self.assertEqual(completed.created_at, at("2026-01-08T16:30:00+00:00"))
        # Basecamp doesn't say when people were assigned: at the creation,
        # before the comments (decided 2026-11-22)
        for assigned in Event.objects.filter(item=food, action=Action.ASSIGNED):
            self.assertEqual(assigned.created_at, food.created_at)
            self.assertLess(assigned.created_at, comment.created_at)
        # The project's activity is the latest original time, not now
        self.assertEqual(self.project.last_activity_at.year, 2026)
        self.assertLess(self.project.last_activity_at, at("2026-03-01T00:00:00+00:00"))


# What Basecamp had: the titles of everything clients may see, item by item
VISIBLE = {
    "Kitchen plan",  # a visible list, and its to-dos
    "Buy giraffe food",
    "Pick a camp date",
    "Peel potatoes",
    "We have a camp",  # a visible message
    "Public",  # a visible folder, and what's in it
    "Public doc",
    "Mixed",  # a visible folder, its internal doc is in "Mixed (internal)"
    "map.png",
    "Camp rules",  # a visible doc at the top
    "What did you cook today?",  # a visible check-in with its answers
}
INTERNAL = {
    "Budget",
    "Negotiate the price",
    "Old ideas",
    "Whale watching",
    "Planning board",
    "New menu",
    "Order pots",
    "Kitchen plan (internal)",  # the internal to-do of a visible list
    "Raise the rate for Cleo",
    "Mixed (internal)",  # the internal doc of a visible folder
    "Internal in a public folder",
    "Prices",  # posted by a client, internal in Basecamp
    "Delivery on Monday",  # an email forward: always internal
    "Shopping list",
    "plan.png",
    "Private",
    "Deeper",
    "Deep doc",
    "salaries.png",
    "Any worries?",
}


class VisibilityTest(ImportCase):
    def test_an_email_forward_by_a_client_stays_internal(self):
        forwards = self.client_.data[
            f"/buckets/{support.PROJECT}/inboxes/900/forwards.json"
        ]
        forwards[0]["creator"] = support.CLEO
        self.run_import()
        delivery = self.item("Delivery on Monday")
        self.assertTrue(delivery.creator.is_client)
        self.assertFalse(delivery.visible_to_clients)
        self.assertFalse(delivery.is_client_visible)

    def test_item_by_item_as_in_basecamp(self):
        report = self.run_import()
        for item in Item.objects.exclude(kind=Kind.ANSWER):
            with self.subTest(item.title):
                self.assertEqual(
                    item.is_client_visible,
                    item.title in VISIBLE,
                    f"{item.title}: stored visibility differs from Basecamp's",
                )
        # Every title is accounted for
        titles = self.titles(Item.objects.exclude(kind=Kind.ANSWER))
        self.assertEqual(titles - VISIBLE - INTERNAL, set())
        self.assertEqual(visibility.check(), [])
        text = " ".join(report.internal)
        self.assertIn("to-do 3013 ('Raise the rate for Cleo') into list", text)
        self.assertIn("doc 4301 ('Internal in a public folder') into folder", text)
        # Answers follow their question
        for answer in Item.objects.filter(kind=Kind.ANSWER):
            self.assertEqual(
                answer.is_client_visible, answer.parent.title in VISIBLE, answer
            )

    def test_a_client_sees_exactly_the_visible_items(self):
        self.run_import()
        cleo = User.objects.get(email="cleo@example.org")
        cleo.is_active = True
        cleo.save()
        seen = Item.objects.visible_to(cleo).exclude(kind=Kind.ANSWER)
        self.assertEqual(self.titles(seen), VISIBLE)
        # Through the pages
        self.client.force_login(cleo)
        for item in Item.objects.exclude(kind__in=[Kind.ANSWER, Kind.QUESTION]):
            with self.subTest(item.title):
                status = self.client.get(item.get_absolute_url()).status_code
                self.assertEqual(status, 200 if item.title in VISIBLE else 404)
        # In the feed and the comments: nothing internal in what clients get
        events = Event.objects.visible_to(cleo)
        self.assertTrue(events.exists())
        self.assertEqual(
            {e.item.title for e in events if e.item.kind != Kind.ANSWER} - VISIBLE,
            set(),
        )
        self.assertEqual(
            {c.item.title for c in Comment.objects.filter(item__in=seen)} - VISIBLE,
            set(),
        )

    def test_a_clients_internal_message_stays_internal(self):
        # Messages by clients are visible by definition; the importer
        # sets what Basecamp had
        self.run_import()
        prices = self.item("Prices")
        self.assertEqual(prices.creator.email, "cleo@example.org")
        self.assertFalse(prices.is_client_visible)
        self.assertFalse(prices.visible_to_clients)

    def test_visible_in_basecamp_but_a_container_changed(self):
        # A second run follows Basecamp: the list turned internal (with
        # --full: switching doesn't change ``updated_at``)
        self.run_import()
        data = self.client_.data
        data["/todosets/300/todolists.json"][1]["visible_to_clients"] = False
        self.run_import(full=True)
        food = self.item("Buy giraffe food")
        self.assertFalse(food.is_client_visible)
        self.assertEqual(visibility.check(), [])


class NotifyNobodyTest(ImportCase):
    def setUp(self):
        super().setUp()
        # People with accounts, who would be told about everything
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)

    def test_nobody_is_told(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.run_import()
        self.assertTrue(Event.objects.filter(item__isnull=False).exists())
        self.assertFalse(Subscription.objects.filter(user=self.bob).count() == 0)
        self.assertEqual(Notification.objects.count(), 0)
        # Mails go after the commit: run those callbacks too, or nothing is
        # sent whatever is due (summaries of every imported check-in went
        # out, found 2026-11-22)
        with self.captureOnCommitCallbacks(execute=True):
            call_command("send_mails")
        self.assertEqual(mail.outbox, [])

    def test_a_second_run_tells_nobody_either(self):
        self.run_import()
        self.client_.data["/recordings/3011/comments.json"].append(
            support.recording(
                8003,
                "Comment",
                "Re: x",
                support.ADA,
                "2026-01-12T08:00:00.000Z",
                content=f"<div>Hi {support.mention(support.BOB)}</div>",
                content_attachments=[],
            )
        )
        self.client_.data["/todolists/301/todos.json"][0]["comments_count"] = 3
        with self.captureOnCommitCallbacks(execute=True):
            self.run_import()
        self.assertEqual(Notification.objects.count(), 0)
        self.assertEqual(Comment.objects.count(), 6)

    def test_the_same_event_outside_an_import_does_notify(self):
        # The control: what would have happened without importing()
        from biwak.items import operations as ops

        self.run_import()
        food = self.item("Buy giraffe food")
        with self.captureOnCommitCallbacks(execute=True):
            ops.add_comment(food, author=self.ada, content="Hello")
        self.assertEqual(Notification.objects.filter(user=self.bob).count(), 1)

    def test_existing_people_are_used_not_created(self):
        self.run_import()
        self.assertEqual(
            User.objects.filter(email__iexact="bob@example.org").count(), 1
        )
        self.assertTrue(User.objects.get(email="bob@example.org").is_active)
        self.assertEqual(
            Comment.objects.get(content="Done by Friday.").author, self.bob
        )


class QueriesTest(ImportCase):
    """The import may run against production through a tunnel, where every
    query counts (decided 2026-11-23): mappings and people are looked up
    once, not per object; the projects' activity is recomputed once per
    project, not touched by every event"""

    def test_the_first_run_stays_cheap(self):
        # 1,680 before the caches and recomputing the activity once. At most what it takes now, so lookups
        # per object don't creep back; not assertNumQueries, which every
        # change to the operations would break.
        with CaptureQueriesContext(connection) as queries:
            self.run_import()
        # (1,424 measured before the "(internal)" twins looked at their
        # originals' trash, one query each, imported occurrences counted
        # their answers' authors as asked, one query each, and the
        # project's questions and forwards were compared with Basecamp's
        # listings, 2026-11-28; 1,440 on 2026-11-29, over the limit, and
        # 1,378 after the import stopped asking about what a new item
        # can't have: assignees, a completion, archiving to undo, its
        # switch, its state stored apart; 1,393 on 2026-11-29 after
        # locking lists without their project joined and folders before
        # creating in them, verification round 6; 1,417 after assigning
        # took its list's lock and moves read the projects again under
        # theirs, verification round 7; 1,418 after a run checks whether
        # its project was merged into another, merging projects; 1,432
        # after the roots are read again under their locks and bulk
        # actions lock first, verification round 9; 1,469 after round 9's
        # fixes read visibility, groups and the trash again under the
        # locks; 1,522 after one lock per project, 2026-11-29: a lock
        # and a read of where the object is now per transaction; 1,653
        # after what follows an operation (the original times, a
        # completion, subscribers, the trash) went into a transaction
        # under its project's lock, verification round 10: a savepoint,
        # a lock and a read of where the item is now each; 1,655 with the
        # activity times recomputed per project, each in a transaction of
        # its own under its lock, ``recompute_activity(project)``; 1,667
        # after what's created at the top of the project and the members
        # read the project again under its lock, merged meanwhile,
        # verification round 11; 1,673 after what's written in a list reads
        # the list's mappings again under the lock, merged meanwhile,
        # verification round 14; 1,679 after new people join their
        # organization as invited ones do, ``lock_joined()`` in a savepoint,
        # verification round 14; 1,693 after trashing, moving and making
        # internal note who had the items unread, to ping their tabs,
        # ``announce.lantern_lost()``, verification round 24; 1,708 after
        # adding members and showing items note who has them unread, to
        # ping their tabs when they come back, ``announce.lantern_found()``,
        # verification round 25; 1,717 after check-in questions' and
        # folders' titles store their mentions, verification round 28)
        self.assertLessEqual(len(queries.captured_queries), 1717)

    def test_an_interrupted_run_leaves_the_activity_as_far_as_it_got(self):
        def fail(path):
            if path == "/vaults/400/vaults.json":
                raise ConnectionError("down")

        self.client_.on_request = fail
        with self.assertRaises(ConnectionError):
            self.run_import()
        events = Event.objects.filter(project=self.project)
        latest = lambda events: events.aggregate(Max("created_at"))["created_at__max"]  # noqa: E731
        self.assertIsNotNone(self.project.last_activity_at)
        self.assertEqual(self.project.last_activity_at, latest(events))
        self.assertEqual(
            self.project.last_client_activity_at,
            latest(events.filter(item__is_client_visible=True)),
        )
        self.client_.on_request = None
        self.run_import()
        self.assertEqual(self.project.last_activity_at, latest(events))


class SecondRunTest(ImportCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def snapshot(self):
        return {
            model.__name__: model.objects.count()
            for model in (
                Item,
                Group,
                Comment,
                Attachment,
                Subscription,
                Event,
                Membership,
                Answer,
                Occurrence,
                User,
                ImportedObject,
                Bookmark,
            )
        }

    def test_a_second_run_changes_nothing(self):
        before = self.snapshot()
        events = set(Event.objects.values_list("pk", flat=True))
        downloads = len(self.client_.downloads)
        report = self.run_import()
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(set(Event.objects.values_list("pk", flat=True)), events)
        # Files aren't downloaded again; profile images only for Ada, whose
        # generated one wasn't kept
        self.assertEqual(len(self.client_.downloads), downloads + 1)
        self.assertEqual(report.counts["to-dos"]["created"], 0)
        self.assertEqual(report.counts["to-dos"]["updated"], 0)
        self.assertEqual(report.counts["to-dos"]["unchanged"], 6)
        self.assertEqual(visibility.check(), [])

    def test_unchanged_recordings_keep_their_times(self):
        """A rerun doesn't write Basecamp's times onto what it skips: an
        item changed in Biwak since keeps its own"""
        later = timezone.now()
        Item.objects.update(updated_at=later)
        self.run_import()
        self.assertEqual(
            set(Item.objects.values_list("updated_at", flat=True)), {later}
        )

    def test_people_assigned_since_the_last_run_at_the_last_change(self):
        food = self.item("Buy giraffe food")
        todo = self.client_.data["/todolists/301/todos.json"][0]
        todo["assignees"] = [*todo["assignees"], support.ADA]
        todo["updated_at"] = "2026-03-01T08:00:00.000Z"
        self.run_import()
        assigned = Event.objects.filter(item=food, action=Action.ASSIGNED)
        self.assertEqual(
            max((event.created_at, event.data["assignees"]) for event in assigned),
            (at("2026-03-01T08:00:00+00:00"), [self.ada.pk]),
        )
        # The first run's stay at the creation
        self.assertEqual(
            assigned.order_by("created_at").first().created_at, food.created_at
        )

    def test_a_columns_new_color(self):
        column = self.client_.data["/card_tables/600.json"]["lists"][1]
        column |= {"color": "aqua", "updated_at": "2026-03-01T08:00:00.000Z"}
        self.run_import()
        self.assertEqual(Group.objects.get(title="Cooking").color, "glacier")

    def test_a_second_run_updates_what_changed(self):
        food = self.item("Buy giraffe food")
        data = self.client_.data
        todo = data["/todolists/301/todos.json"][0]
        todo["title"] = todo["content"] = "Buy giraffe and zebra food"
        todo["description"] = "<div>New notes</div>"
        todo["due_on"] = "2026-07-01"
        todo["assignees"] = [support.BOB]
        todo["updated_at"] = "2026-03-01T08:00:00.000Z"
        todo["comments_count"] = 3
        changed = {"updated_at": "2026-03-01T08:00:00.000Z"}
        done = data["/todolists/301/todos.json?completed=true"][0]
        data["/todolists/301/todos.json"].append(done | {"completed": False} | changed)
        data["/todolists/301/todos.json?completed=true"] = []
        data["/recordings/3011/comments.json"].append(
            support.recording(
                8003,
                "Comment",
                "Re: x",
                support.BOB,
                "2026-02-01T08:00:00.000Z",
                content="<div>One more</div>",
                content_attachments=[],
            )
        )
        data["/vaults/400/documents.json"][1] |= {"content": "<div>New rules</div>"}
        data["/message_boards/200/messages.json"][1]["subject"] = "We have a camp!"
        data[f"/projects/{support.PROJECT}.json"]["name"] = "Camp kitchen 2"
        for rec in (
            data["/vaults/400/documents.json"][1],
            data["/message_boards/200/messages.json"][1],
            data[f"/projects/{support.PROJECT}.json"],
        ):
            rec.update(changed)
        self.run_import()
        food.refresh_from_db()
        self.assertEqual(food.title, "Buy giraffe and zebra food")
        self.assertEqual(food.todo.notes, "New notes")
        self.assertEqual(food.todo.due_on, dt.date(2026, 7, 1))
        # Changed when Basecamp says, not now (verification round 39)
        self.assertEqual(food.updated_at, at("2026-03-01T08:00:00+00:00"))
        self.assertEqual(self.names(food.todo.assignees.all()), {"Bob Example"})
        self.assertEqual(Item.objects.filter(kind=Kind.TODO).count(), 8)
        self.assertEqual(Comment.objects.filter(item=food).count(), 3)
        self.assertFalse(self.item("Pick a camp date").todo.is_completed)
        self.assertEqual(
            self.item("Camp rules").doc.content, "# Camp rules\n\nNew rules"
        )
        self.assertEqual(
            self.item("We have a camp!").pk, self.item("We have a camp!").pk
        )
        self.assertEqual(Project.objects.get().name, "Camp kitchen 2")
        self.assertEqual(Project.objects.count(), 1)
        # Completing in Basecamp completes here
        todo["completed"] = True
        todo["completion"] = {
            "created_at": "2026-03-02T08:00:00.000Z",
            "creator": support.BOB,
        }
        todo["updated_at"] = "2026-03-02T08:00:00.000Z"
        self.run_import()
        self.assertTrue(Todo.objects.get(item=food).is_completed)

    def test_changes_from_basecamp_name_nobody(self):
        """Basecamp says when a recording changed, never who changed it: what
        a later run brings over is recorded without a person, at Basecamp's
        time, noted as the import's (decided 2026-11-28: a to-do's creator
        who had left months before "edited" it)"""
        data = self.client_.data
        changed = {"updated_at": "2026-03-01T08:00:00.000Z"}
        todo = data["/todolists/301/todos.json"][0]
        todo |= {"title": "Buy zebra food", "content": "Buy zebra food"} | changed
        todo["assignees"] = [support.ADA]
        done = data["/todolists/301/todos.json?completed=true"][0]
        data["/todolists/301/todos.json"].append(done | {"completed": False} | changed)
        data["/todolists/301/todos.json?completed=true"] = []
        data["/message_boards/200/messages.json"][1] |= {"subject": "Camp!"} | changed
        self.run_import()
        events = Event.objects.filter(created_at=at("2026-03-01T08:00:00+00:00"))
        self.assertEqual(
            set(events.values_list("action", flat=True)),
            {Action.EDITED, Action.REOPENED, Action.ASSIGNED, Action.UNASSIGNED},
        )
        for event in events:
            with self.subTest(event.action):
                self.assertIsNone(event.actor)
                self.assertEqual(event.data.get("imported"), "basecamp")

    def test_the_backfill_of_earlier_runs(self):
        """activity 0025: what earlier runs recorded in the creator's name"""
        import importlib

        from django.apps import apps

        food = self.item("Buy giraffe food")
        rules = self.item("Camp rules")
        ms = at("2026-03-01T08:00:00.123000+00:00")

        def event(item, action, when, actor=None):
            return Event.objects.create(
                project=item.project,
                item=item,
                action=action,
                actor=actor or item.creator,
                created_at=when,
            )

        edited = event(food, Action.EDITED, ms)
        reopened = event(food, Action.REOPENED, ms)
        assigned_later = event(food, Action.ASSIGNED, ms)
        # Stay: at the creation, in Biwak, by somebody else, a doc
        assigned = event(food, Action.ASSIGNED, food.created_at)
        in_biwak = event(food, Action.EDITED, at("2026-03-01T08:00:00.123456+00:00"))
        somebody = User.objects.exclude(pk=food.creator_id).first()
        other = event(food, Action.EDITED, ms, actor=somebody)
        doc = event(rules, Action.EDITED, ms)
        migration = importlib.import_module(
            "biwak.activity.migrations.0025_imported_changes_without_actor"
        )
        migration.forget_actors(apps, None)
        for e in (edited, reopened, assigned_later):
            e.refresh_from_db()
            self.assertIsNone(e.actor)
            self.assertEqual(e.data["imported"], "basecamp")
        for name, e in {
            "assigned": assigned,
            "in Biwak": in_biwak,
            "other": other,
            "doc": doc,
        }.items():
            actor = e.actor_id
            e.refresh_from_db()
            self.assertEqual(e.actor_id, actor, name)
            self.assertNotIn("imported", e.data)

    def test_documents_get_their_title_as_a_heading_once(self):
        rules = self.item("Camp rules")
        self.assertTrue(rules.doc.content.startswith("# Camp rules\n\n"))
        self.run_import()
        rules.doc.refresh_from_db()
        self.assertEqual(rules.doc.content.count("# Camp rules"), 1)
        self.assertEqual(rules.title, "Camp rules")

    def test_the_visibility_switch_follows_basecamp(self):
        """Switching doesn't change ``updated_at``: only ``--full`` sees it"""
        message = self.client_.data["/message_boards/200/messages.json"][1]
        message["visible_to_clients"] = False
        self.run_import()
        self.assertTrue(self.item("We have a camp").is_client_visible)
        self.run_import(full=True)
        self.assertFalse(self.item("We have a camp").is_client_visible)


class InterruptedRunTest(ImportCase):
    """A run after one stopped in the middle (not from SecondRunTest's
    import: there is none before it)"""

    def test_an_interrupted_run_continues(self):
        # The run stops in the middle (the connection fails)
        def fail(path):
            if path == "/vaults/400/vaults.json":
                raise ConnectionError("down")

        self.client_.on_request = fail
        with self.assertRaises(ConnectionError):
            self.run_import()
        partial = Item.objects.count()
        self.assertGreater(partial, 0)
        self.assertFalse(Item.objects.filter(kind=Kind.FOLDER).exists())
        self.client_.on_request = None
        self.run_import()
        # As after one run: what was there isn't there twice
        self.assertGreater(Item.objects.count(), partial)
        self.assertEqual(Project.objects.count(), 1)
        self.assertEqual(Item.objects.filter(kind=Kind.TODO).count(), 8)
        self.assertEqual(Item.objects.filter(kind=Kind.LIST).count(), 5)
        self.assertEqual(Item.objects.filter(kind=Kind.FOLDER).count(), 5)
        self.assertEqual(Membership.objects.count(), 3)
        self.assertEqual(Comment.objects.count(), 5)


class UndoingBiwakTest(ImportCase):
    """A second run sets Basecamp's state over what was changed in Biwak
    meanwhile; when Biwak's change is newer than Basecamp's, that happens
    now, by Biwak, noted as the Basecamp import (decided 2026-11-27)"""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def run_again(self):
        importer = Importer(self.client_, actor=self.ada, full=True)
        importer.run(support.PROJECT)

    def last_event(self, item):
        return Event.objects.filter(item=item).latest("created_at", "pk")

    def lines(self, item):
        from biwak.activity import timeline

        return [
            str(line.text)
            for line in timeline.entries_for(item, self.ada, [])
            if getattr(line, "is_line", False)
        ]

    def test_completed_in_biwak_is_reopened_now(self):
        item = self.item("Raise the rate for Cleo")
        ops.complete(item, actor=self.ada)
        before = timezone.now()
        self.run_again()
        self.assertFalse(item.todo.__class__.objects.get(item=item).is_completed)
        event = self.last_event(item)
        self.assertEqual(event.action, Action.REOPENED)
        self.assertIsNone(event.actor)
        self.assertGreaterEqual(event.created_at, before)
        self.assertEqual(event.data["imported"], "basecamp")
        self.assertEqual(self.lines(item)[-2:], ["completed this", "reopened this"])

    def test_reopened_unassigns_who_cant_open_it(self):
        """Reopened by the import (``ops.reopen()``), it loses who was
        removed from the project in Biwak meanwhile (decided 2026-12-02 by
        the user, the risks of verification rounds 12 and 13), by nobody
        as the import's change"""
        item = self.item("Buy giraffe food")
        cleo = User.objects.get(email=support.CLEO["email_address"])
        self.assertIn(cleo, item.todo.assignees.all())
        ops.complete(item, actor=self.ada)
        project_ops.remove_member(item.project, cleo, actor=self.ada)
        self.run_again()
        item = Item.objects.get(pk=item.pk)
        self.assertFalse(item.todo.is_completed)
        self.assertNotIn(cleo, item.todo.assignees.all())
        event = self.last_event(item)
        self.assertEqual(event.action, Action.UNASSIGNED)
        self.assertEqual(event.data["assignees"], [cleo.pk])
        self.assertIsNone(event.actor)
        self.assertEqual(event.data["imported"], "basecamp")

    def test_reopened_in_biwak_is_completed_now(self):
        item = self.item("Pick a camp date")
        ops.reopen(item, actor=self.ada)
        before = timezone.now()
        self.run_again()
        event = self.last_event(item)
        self.assertEqual(event.action, Action.COMPLETED)
        self.assertIsNone(event.actor)
        self.assertGreaterEqual(event.created_at, before)
        self.assertEqual(event.data["imported"], "basecamp")

    def test_the_page_says_so(self):
        item = self.item("Raise the rate for Cleo")
        ops.complete(item, actor=self.ada)
        self.run_again()
        self.client.force_login(self.ada)
        page = " ".join(
            self.client.get(item.get_absolute_url()).content.decode().split()
        )
        self.assertRegex(
            page, r"Biwak</strong> reopened this <span[^>]*>\(Basecamp import\)"
        )
        feed = " ".join(self.client.get("/feed/").content.decode().split())
        self.assertRegex(
            feed, r"reopened .*Raise the rate for Cleo.*\(Basecamp import\)"
        )


class ShownAgainTest(ImportCase):
    """Messages, docs and files staff made internal in Biwak get
    Basecamp's switch at any change there: the report names what clients
    see again, with how many comments written in Biwak (decided 2026-12-22
    by the user, verification round 39)"""

    LATER = "2026-03-01T08:00:00.000Z"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        for rec in (
            cls.client_.data["/vaults/400/uploads.json"][0],
            cls.client_.data["/vaults/400/documents.json"][0],
        ):
            rec["visible_to_clients"] = True
        cls.import_once()

    def change(self, listing, index):
        self.client_.data[listing][index]["updated_at"] = self.LATER

    def assertReported(self, *entries):
        """The dry run says the same, writing nothing"""
        dry = self.run_import(dry_run=True)
        self.assertEqual(dry.shown_again, list(entries))
        report = self.run_import()
        self.assertEqual(report.shown_again, list(entries))
        return dry.as_text(), report.as_text()

    def test_a_message_with_its_comments(self):
        item = self.item("We have a camp")
        ops.set_visibility(item, visible=False, actor=self.ada)
        for text in ("They pay too little", "Agreed"):
            ops.add_comment(item, author=self.ada, content=text)
        deleted = ops.add_comment(item, author=self.ada, content="Oops")
        ops.delete_comment(deleted, actor=self.ada)
        self.change("/message_boards/200/messages.json", 1)
        entry = (
            "Camp kitchen: message 2001 ('We have a camp'), with 2 comments"
            " written in Biwak"
        )
        dry, text = self.assertReported(entry)
        self.assertIn(
            f"Made internal in Biwak, to show to clients again:\n  {entry}", dry
        )
        self.assertIn(
            f"Made internal in Biwak, visible to clients again:\n  {entry}", text
        )
        item.refresh_from_db()
        self.assertTrue(item.is_client_visible)
        # Once: the next run has nothing to undo
        self.assertEqual(self.run_import(full=True).shown_again, [])

    def test_docs_and_files(self):
        for title in ("Shopping list", "plan.png"):
            ops.set_visibility(self.item(title), visible=False, actor=self.ada)
        ops.add_comment(self.item("plan.png"), author=self.ada, content="Too big")
        self.change("/vaults/400/documents.json", 0)
        self.change("/vaults/400/uploads.json", 0)
        self.assertReported(
            "Camp kitchen: doc 4001 ('Shopping list')",
            "Camp kitchen: file 4003 ('plan.png'), with 1 comment written in Biwak",
        )

    def test_a_doc_moved_into_a_visible_folder_in_basecamp(self):
        """Its switch goes with the move, clients see it all the same"""
        ops.set_visibility(self.item("Shopping list"), visible=False, actor=self.ada)
        data = self.client_.data
        self.change("/vaults/400/documents.json", 0)
        data["/vaults/410/documents.json"].append(
            data["/vaults/400/documents.json"].pop(0)
        )
        self.assertReported("Camp kitchen: doc 4001 ('Shopping list')")
        self.assertTrue(self.item("Shopping list").is_client_visible)

    def test_not_what_basecamp_shows(self):
        """Internal from Basecamp, shown there now: nothing of Biwak's is
        undone; nor what's unchanged there, or internal there too"""
        data = self.client_.data
        data["/message_boards/200/messages.json"][0] |= {
            "visible_to_clients": True,
            "updated_at": self.LATER,
        }
        for title in ("Shopping list", "plan.png"):
            ops.set_visibility(self.item(title), visible=False, actor=self.ada)
        self.change("/vaults/400/documents.json", 0)
        data["/vaults/400/documents.json"][0]["visible_to_clients"] = False
        self.assertReported()
        self.assertTrue(self.item("Prices").is_client_visible)
        self.assertFalse(self.item("Shopping list").is_client_visible)
        self.assertFalse(self.item("plan.png").is_client_visible)


class CompletionWithoutPersonTest(ImportCase):
    """A completion Basecamp names nobody for is noted as the import's, at
    its time (verification round 39: it said nobody completed it)"""

    WHEN = "2026-01-08T16:30:00.000Z"

    def assertImports(self, title):
        event = Event.objects.get(item=self.item(title), action=Action.COMPLETED)
        self.assertEqual(
            (event.actor, event.created_at, event.data.get("imported")),
            (None, at(self.WHEN), "basecamp"),
        )

    def test_at_the_first_import(self):
        done = self.client_.data["/todolists/301/todos.json?completed=true"][0]
        done["completion"] = {"created_at": self.WHEN, "creator": None}
        self.run_import()
        self.assertImports("Pick a camp date")

    def test_in_a_later_run(self):
        self.run_import()
        self.client_.data["/todolists/301/todos.json"][0] |= {
            "completed": True,
            "completion": {"created_at": self.WHEN},
            "updated_at": "2026-03-01T08:00:00.000Z",
        }
        self.run_import()
        self.assertImports("Buy giraffe food")

    def test_not_one_with_its_person(self):
        self.run_import()
        event = Event.objects.get(
            item=self.item("Pick a camp date"), action=Action.COMPLETED
        )
        self.assertEqual(event.actor, self.ada)
        self.assertNotIn("imported", event.data)


class UndoingBiwakEverywhereTest(ImportCase):
    """Every field, not only completing: overwriting what was changed in
    Biwak after Basecamp's last change happens now, noted as the import's
    (decided 2026-11-28 by the user, verification round 2)"""

    run_again = UndoingBiwakTest.run_again
    last_event = UndoingBiwakTest.last_event

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def assertUndoneNow(self, item, action, before, actor=None):
        event = self.last_event(item)
        self.assertEqual(
            (event.action, event.actor, event.data.get("imported")),
            (action, actor, "basecamp"),
        )
        self.assertGreaterEqual(event.created_at, before)

    def test_a_title(self):
        item = self.item("Raise the rate for Cleo")
        ops.update_todo(item, actor=self.ada, title="Lower the rate")
        before = timezone.now()
        self.run_again()
        item.refresh_from_db()
        self.assertEqual(item.title, "Raise the rate for Cleo")
        self.assertUndoneNow(item, Action.EDITED, before)

    def test_assignees(self):
        item = self.item("Raise the rate for Cleo")
        ops.assign(item, [self.ada], actor=self.ada)
        before = timezone.now()
        self.run_again()
        self.assertEqual(list(item.todo.assignees.all()), [])
        self.assertUndoneNow(item, Action.UNASSIGNED, before)

    def test_a_move(self):
        """Moved in Basecamp too, before Biwak's move (alone, Biwak's
        stays: ``PlaceStaysTest``)"""
        item = self.item("Raise the rate for Cleo")
        ops.move_todo(item, todolist=self.item("Budget"), actor=self.ada)
        data = self.client_.data
        data["/todolists/3014/todos.json"].append(
            data["/todolists/301/todos.json"].pop(1)
        )
        before = timezone.now()
        self.run_again()
        item.refresh_from_db()
        self.assertEqual(item.parent, self.item("Kitchen plan (internal)"))
        self.assertUndoneNow(item, Action.MOVED, before)

    def test_a_message(self):
        item = self.item("We have a camp")
        from biwak.files import operations as file_ops

        file_ops.update_message(item, actor=self.ada, title="We have no camp")
        before = timezone.now()
        self.run_again()
        item.refresh_from_db()
        self.assertEqual(item.title, "We have a camp")
        self.assertUndoneNow(item, Action.EDITED, before)

    def test_a_doc_in_its_creators_name(self):
        """Not merged into the creator's own edit, which stays theirs"""
        from biwak.files import operations as file_ops

        item = self.item("Public doc")
        file_ops.update_doc(item, actor=self.ada, content="# Public doc\n\nMine")
        before = timezone.now()
        self.run_again()
        self.assertNotIn("Mine", item.doc.__class__.objects.get(item=item).content)
        self.assertUndoneNow(item, Action.EDITED, before, actor=self.ada)
        own = Event.objects.filter(item=item, action=Action.EDITED, actor=self.ada)
        self.assertEqual(
            [e.data.get("imported") for e in own.order_by("created_at")],
            [None, "basecamp"],
        )

    def test_basecamps_newer_change_at_its_time(self):
        item = self.item("Raise the rate for Cleo")
        ops.update_todo(item, actor=self.ada, title="Lower the rate")
        self.client_.data["/todolists/301/todos.json"][1] |= {
            "updated_at": (timezone.now() + dt.timedelta(minutes=1)).isoformat()
        }
        self.run_import()
        event = self.last_event(item)
        self.assertEqual(event.action, Action.EDITED)
        self.assertIsNone(event.actor)
        self.assertGreater(event.created_at, timezone.now())


class SubscribersLaterTest(ImportCase):
    """Later runs only add Basecamp's subscribers: nobody is removed, and
    who unsubscribed in Biwak isn't subscribed again (decided 2026-11-28
    by the user, verification round 2)"""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def test_only_added(self):
        from biwak.activity import operations as activity_ops

        item = self.item("We have a camp")
        bob = User.objects.get(email="bob@example.org")
        dan = person("Dan")
        activity_ops.unsubscribe(bob, item)
        activity_ops.subscribe(dan, item)
        subscribed = set(Subscription.objects.filter(item=item).values_list("user"))
        # Cleo unsubscribed in Basecamp, Eve subscribed
        data = self.client_.data
        data["/recordings/2001/subscription.json"]["subscribers"] = [
            support.ADA,
            support.BOB,
            support.EVE,
        ]
        data["/projects/100/people.json"].append(support.EVE)
        self.run_import(full=True)
        eve = User.objects.get(email=support.EVE["email_address"])
        self.assertEqual(
            set(Subscription.objects.filter(item=item).values_list("user")),
            subscribed | {(eve.pk,)},
        )

    def test_not_who_lost_access(self):
        # Found 2026-11-28 in verification round 3: a later run subscribed
        # a member removed in Biwak again
        item = self.item("We have a camp")
        bob = User.objects.get(email="bob@example.org")
        project_ops.remove_member(self.project, bob, actor=self.ada)
        self.assertFalse(Item.objects.visible_to(bob).filter(pk=item.pk).exists())
        self.run_import(full=True)
        self.assertFalse(Subscription.objects.filter(item=item, user=bob).exists())

    def test_not_the_author_of_a_new_comment_who_lost_access(self):
        item = self.item("We have a camp")
        bob = User.objects.get(email="bob@example.org")
        project_ops.remove_member(self.project, bob, actor=self.ada)
        data = self.client_.data
        comments = data["/recordings/2001/comments.json"]
        comments.append(comments[0] | {"id": 8199, "content": "<div>Again</div>"})
        message = data["/message_boards/200/messages.json"][1]
        message |= {"comments_count": 2, "updated_at": "2026-03-01T08:00:00.000Z"}
        self.run_import()
        self.assertTrue(Comment.objects.filter(item=item, content="Again").exists())
        self.assertFalse(Subscription.objects.filter(item=item, user=bob).exists())


class DeactivatedInBiwakTest(ImportCase):
    """People deactivated in Biwak aren't assigned or subscribed by a run,
    and who took over their to-do stays assigned (decided 2026-12-22 by the
    user, verification round 39: a to-do handed over went back to them, the
    new assignee taken off, at any change in Basecamp)"""

    LATER = "2026-03-01T08:00:00.000Z"
    HEADING = "Deactivated in Biwak, not assigned or subscribed:"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()
        cls.bob = User.objects.get(email=support.BOB["email_address"])
        cls.cleo = User.objects.get(email=support.CLEO["email_address"])
        cls.dan = person("Dan")
        project_ops.add_member(Project.objects.get(), cls.dan, actor=cls.ada)

    def deactivate(self):
        activation.deactivate([self.bob], actor=self.ada)
        self.bob.refresh_from_db()

    def hand_over(self):
        """ "Buy giraffe food" from Bob (and Cleo) to Dan (and Cleo)"""
        self.deactivate()
        food = self.item("Buy giraffe food")
        ops.unassign(food, [self.bob], actor=self.ada)
        ops.assign(food, [self.dan], actor=self.ada)
        return food

    def change(self, *people):
        self.client_.data["/todolists/301/todos.json"][0] |= {
            "updated_at": self.LATER,
            "assignees": list(people),
        }

    def assertAssigned(self, item, *people):
        self.assertEqual(set(Todo.objects.get(item=item).assignees.all()), set(people))

    def test_handed_over(self):
        food = self.hand_over()
        self.change(support.BOB, support.CLEO)
        dry = self.run_import(dry_run=True)
        self.assertAssigned(food, self.dan, self.cleo)
        report = self.run_import()
        self.assertAssigned(food, self.dan, self.cleo)
        entry = (
            "Camp kitchen: to-do 3011 ('Buy giraffe food'): not assigned"
            f" {self.bob}, kept {self.dan}"
        )
        for made in (dry, report):
            with self.subTest(dry=made.dry_run):
                self.assertEqual(made.deactivated, [entry])
                self.assertIn(f"{self.HEADING}\n  {entry}", made.as_text())
        self.assertFalse(
            Event.objects.filter(
                item=food,
                action__in=[Action.ASSIGNED, Action.UNASSIGNED],
                data__imported="basecamp",
            ).exists()
        )

    def test_basecamps_other_changes_of_its_people(self):
        """Who was assigned in Basecamp and isn't anymore goes, who is new
        there comes; Dan stays while it's Bob's there"""
        food = self.hand_over()
        self.change(support.BOB, support.ADA)
        self.run_import()
        self.assertAssigned(food, self.dan, self.ada)

    def test_handed_over_in_basecamp_too(self):
        food = self.hand_over()
        self.change(support.ADA)
        report = self.run_import()
        self.assertAssigned(food, self.ada)
        self.assertEqual(report.deactivated, [])

    def test_still_assigned(self):
        """Not handed over: deactivated people stay assigned, and Basecamp
        wins over who was added in Biwak, as before"""
        food = self.item("Buy giraffe food")
        ops.assign(food, [self.dan], actor=self.ada)
        self.deactivate()
        self.change(support.BOB, support.CLEO)
        report = self.run_import()
        self.assertAssigned(food, self.bob, self.cleo)
        self.assertEqual(report.deactivated, [])

    def test_left_in_basecamp_or_waiting(self):
        """Today's rules: Basecamp wins"""
        food = self.item("Buy giraffe food")
        ops.unassign(food, [self.bob, self.cleo], actor=self.ada)
        ops.assign(food, [self.dan], actor=self.ada)
        User.objects.filter(pk=self.bob.pk).update(
            is_active=False, left_at=dt.date(2026, 2, 1), left_in_basecamp=True
        )
        self.client_.data["/people.json"].remove(support.BOB)
        self.change(support.BOB, support.CLEO)
        report = self.run_import()
        self.assertAssigned(food, self.bob, self.cleo)
        self.assertEqual(report.deactivated, [])

    def test_new_in_basecamp(self):
        self.deactivate()
        todos = self.client_.data["/todolists/301/todos.json"]
        todos.append(
            todos[0]
            | {
                "id": 3099,
                "title": "Wash the pots",
                "creator": support.BOB,
                "assignees": [support.BOB, support.CLEO],
                "comments_count": 1,
            }
        )
        data = self.client_.data
        data["/recordings/3099/comments.json"] = [
            data["/recordings/3011/comments.json"][0] | {"id": 8099}
        ]
        data["/recordings/3099/subscription.json"] = {
            "subscribers": [support.ADA, support.BOB]
        }
        dry = self.run_import(dry_run=True)
        report = self.run_import()
        pots = self.item("Wash the pots")
        self.assertAssigned(pots, self.cleo)
        self.assertEqual(pots.creator, self.bob)
        # Neither as its creator, assignee, commenter nor subscriber
        self.assertFalse(Subscription.objects.filter(item=pots, user=self.bob).exists())
        self.assertTrue(Subscription.objects.filter(item=pots, user=self.ada).exists())
        entry = f"Camp kitchen: to-do 3099 ('Wash the pots'): not assigned {self.bob}"
        self.assertEqual(dry.deactivated, [entry])
        self.assertEqual(report.deactivated, [entry])
        self.assertIn(
            f"{self.HEADING}\n  {entry}\n"
            f"  {self.bob} <bob@example.org>: not subscribed to 1 item",
            report.as_text(),
        )

    def test_subscribed(self):
        """Those subscribed stay so; who isn't anymore isn't again"""
        self.deactivate()
        camp, food = self.item("We have a camp"), self.item("Buy giraffe food")
        Subscription.objects.filter(item=camp, user=self.bob).delete()
        report = self.run_import(full=True)
        self.assertFalse(Subscription.objects.filter(item=camp, user=self.bob).exists())
        self.assertTrue(Subscription.objects.filter(item=food, user=self.bob).exists())
        self.assertEqual(
            dict(report.not_subscribed), {f"{self.bob} <bob@example.org>": 1}
        )


class CheckinsChangedTest(ImportCase):
    """Check-in questions and answers changed in Basecamp are updated, as
    Basecamp's changes (found 2026-11-28)"""

    LATER = "2026-03-01T08:00:00.000Z"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def test_a_question(self):
        rec = self.client_.data["/questionnaires/500/questions.json"][0]
        rec |= {"title": "What did you bake today?", "updated_at": self.LATER}
        rec["schedule"] |= {"days": [1, 3], "hour": 16}
        self.run_import()
        item = self.item("What did you bake today?", Kind.QUESTION)
        question = Question.objects.get(item=item)
        self.assertEqual(
            (question.rule, question.time_of_day),
            ("FREQ=WEEKLY;BYDAY=MO,WE", dt.time(16, 0)),
        )
        self.assertIsNotNone(question.paused_at)
        # (pausing at the creation is an edit too)
        event = Event.objects.filter(item=item, action=Action.EDITED).latest(
            "created_at"
        )
        self.assertEqual(
            (event.actor, event.created_at, event.data["imported"]),
            (None, at("2026-03-01T08:00:00+00:00"), "basecamp"),
        )

    def test_a_question_made_internal(self):
        # Found 2026-11-28 (verification): an internal answer landed
        # visible to clients
        data = self.client_.data
        data["/questionnaires/500/questions.json"][0] |= {
            "visible_to_clients": False,
            "updated_at": self.LATER,
        }
        answers = data["/questions/5001/answers.json"]
        answers.append(
            answers[0]
            | {
                "id": 5199,
                "visible_to_clients": False,
                "group_on": "2026-03-01",
                "created_at": self.LATER,
                "updated_at": self.LATER,
                "content": "<div>Internal answer</div>",
            }
        )
        self.run_import()
        question = self.item("What did you cook today?", Kind.QUESTION)
        self.assertFalse(question.is_client_visible)
        new = Item.objects.get(kind=Kind.ANSWER, answer__content="Internal answer")
        self.assertFalse(new.is_client_visible)
        event = Event.objects.get(item=question, action=Action.VISIBILITY_CHANGED)
        self.assertEqual((event.actor, event.data["imported"]), (None, "basecamp"))

    def test_occurrences_count_their_answers_authors_as_asked(self):
        """Decided 2026-11-28 by the user: nobody was asked"""

        def asked():
            return {
                occurrence.date.isoformat(): self.names(occurrence.asked.all())
                for occurrence in Occurrence.objects.filter(
                    question__item__title="What did you cook today?"
                )
            }

        self.assertEqual(
            asked(),
            {
                "2026-02-12": {"Ada Example", "Bob Example"},
                "2026-02-13": {"Ada Example"},
            },
        )
        # An answer arriving later too
        answers = self.client_.data["/questions/5001/answers.json"]
        answers.append(
            answers[0]
            | {
                "id": 5199,
                "creator": support.BOB,
                "group_on": "2026-02-13",
                "created_at": self.LATER,
                "updated_at": self.LATER,
            }
        )
        self.run_import()
        self.assertEqual(asked()["2026-02-13"], {"Ada Example", "Bob Example"})

    def test_imported_before_by_the_migration(self):
        from importlib import import_module

        from django.apps import apps

        migration = import_module(
            "biwak.importer.migrations.0005_answers_authors_asked"
        )
        for occurrence in Occurrence.objects.all():
            occurrence.asked.clear()
        migration.forwards(apps, None)
        self.assertEqual(
            {
                (answer.occurrence_id, answer.author_id)
                for answer in Answer.objects.all()
            },
            {
                (occurrence.pk, user.pk)
                for occurrence in Occurrence.objects.all()
                for user in occurrence.asked.all()
            },
        )

    def test_an_answer(self):
        entry = support.file_entry(7201, "cake.png")
        self.client_.files[entry["download_url"]] = support.PNG + b"cake"
        rec = self.client_.data["/questions/5001/answers.json"][2]
        rec |= {
            "content": f"<div>Pizza{support.image(entry)}</div>",
            "content_attachments": [entry],
            "updated_at": self.LATER,
        }
        self.run_import()
        answer = Answer.objects.get(item__created_at__date="2026-02-13")
        self.assertTrue(answer.content.startswith("Pizza"))
        self.assertEqual(Attachment.objects.get(name="cake.png").item, answer.item)
        event = Event.objects.filter(item=answer.item, action=Action.EDITED).get()
        self.assertEqual((event.actor, event.data["imported"]), (None, "basecamp"))


class MembersLaterTest(ImportCase):
    """The project's mapping remembers which of Basecamp's people were
    made members (and the importing person's bookmarks): only new ones
    are added, so what was removed in Biwak stays removed, and a run
    stopped among them goes on (decided 2026-11-28, verification round 2:
    every run added everybody again, in the importing person's name)"""

    def members(self):
        return set(self.project.memberships.values_list("user__email", flat=True))

    def test_a_member_removed_in_biwak_stays_removed(self):
        self.run_import()
        cleo = User.objects.get(email="cleo@example.org")
        project_ops.remove_member(self.project, cleo, actor=self.ada)
        events = Event.objects.count()
        self.run_import()
        self.assertNotIn("cleo@example.org", self.members())
        self.assertEqual(Event.objects.count(), events)

    def test_a_run_stopped_among_the_people_goes_on(self):
        class Stop(Exception):
            pass

        def fail(path):
            if path == f"/people/{support.BOB['id']}.json":
                raise Stop

        self.client_.on_request = fail
        with self.assertRaises(Stop):
            self.run_import()
        self.assertEqual(self.members(), {"ada@example.org"})
        self.client_.on_request = None
        self.run_import()
        self.assertEqual(
            self.members(), {"ada@example.org", "bob@example.org", "cleo@example.org"}
        )
        # As in one run: added at the project's creation, by who imports
        added = Event.objects.filter(action=Action.ADDED, project=self.project)
        self.assertEqual({e.actor for e in added}, {self.ada})
        self.assertEqual(len({e.created_at for e in added}), 1)

    def test_somebody_new_in_basecamp_is_added(self):
        self.run_import()
        self.client_.data[f"/projects/{support.PROJECT}/people.json"].append(
            support.EVE
        )
        self.run_import()
        self.assertIn("eve@example.org", self.members())
        event = Event.objects.filter(action=Action.ADDED).latest("pk")
        # Basecamp's change names nobody
        self.assertEqual((event.actor, event.data["imported"]), (None, "basecamp"))

    def test_a_bookmark_removed_in_biwak_stays_removed(self):
        self.run_import()
        self.assertEqual(Bookmark.objects.count(), 1)
        Bookmark.objects.all().delete()
        self.run_import()
        self.assertEqual(Bookmark.objects.count(), 0)

    def test_a_bookmark_moved_to_another_project_before(self):
        """The Basecamp project decides, not the Biwak one it is in (found
        2026-11-29 in the risks checked again: an item moved before a
        stopped run's bookmarks was never bookmarked)"""

        def fail(path):
            if path == "/my/bookmarks.json":
                raise ConnectionError("down")

        self.client_.on_request = fail
        with self.assertRaises(ConnectionError):
            self.run_import()
        self.client_.on_request = None
        announcement = self.item("We have a camp")
        zoo = project_ops.create_project(name="Zoo", actor=self.ada)
        ops.move_to_project(announcement, project=zoo, actor=self.ada)
        self.run_import()
        self.assertEqual(
            list(Bookmark.objects.values_list("user", "item")),
            [(self.ada.pk, announcement.pk)],
        )


class SinceLaterTest(ImportCase):
    def test_skipped_comments_come_with_the_next_run(self):
        """A recording whose older comments ``--since`` skipped isn't stored
        as read completely (found 2026-11-28: they came only with --full)"""
        data = self.client_.data
        data["/todolists/301/todos.json"][0]["updated_at"] = "2026-03-01T08:00:00.000Z"
        self.run_import(since=at("2026-02-05T00:00:00+00:00"))
        food = self.item("Buy giraffe food")
        self.assertEqual(Comment.objects.filter(item=food).count(), 0)
        self.run_import()
        self.assertEqual(Comment.objects.filter(item=food).count(), 2)

    def test_comments_imported_before_dont_keep_it_unread(self):
        """Older comments ``--since`` skips are in Biwak already: the
        recording is read completely, and the next run leaves it alone
        (found 2026-11-28, round 2: it reopened a to-do completed in Biwak)"""
        self.run_import()
        data = self.client_.data
        later = "2026-03-01T08:00:00.000Z"
        data["/todolists/301/todos.json"][0] |= {
            "comments_count": 3,
            "updated_at": later,
        }
        data["/recordings/3011/comments.json"].append(
            support.recording(
                8003,
                "Comment",
                "Re: Buy giraffe food",
                support.BOB,
                later,
                content="<div>One more</div>",
                content_attachments=[],
            )
        )
        self.run_import(since=at("2026-02-05T00:00:00+00:00"))
        food = self.item("Buy giraffe food")
        self.assertEqual(Comment.objects.filter(item=food).count(), 3)
        ops.complete(food, actor=self.ada)
        report = self.run_import()
        self.assertEqual(report.counts["to-dos"]["updated"], 0)
        self.assertTrue(Todo.objects.get(item=food).is_completed)


class BiwakChangesStayTest(ImportCase):
    """A recording unchanged in Basecamp isn't touched at all: what was
    changed in Biwak since stays (decided 2026-11-28); toggles which don't
    change ``updated_at`` come with ``--full`` only"""

    LATER = "2026-03-01T08:00:00.000Z"
    LATER2 = "2026-03-02T08:00:00.000Z"
    LATER3 = "2026-03-03T08:00:00.000Z"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def test_a_completion(self):
        item = self.item("Raise the rate for Cleo")
        ops.complete(item, actor=self.ada)
        self.run_import()
        self.assertTrue(Todo.objects.get(item=item).is_completed)

    def test_a_switch_basecamp_didnt_change(self):
        """A container's visibility is followed only when Basecamp changed
        it since the last run (decided 2026-11-29 by the user, verification
        round 5: any change of it in Basecamp undid staff's switch)"""
        lists = self.client_.data["/todosets/300/todolists.json"]
        budget, plan = self.item("Budget"), self.item("Kitchen plan")
        ops.set_visibility(budget, visible=True, actor=self.ada)
        ops.set_visibility(plan, visible=False, actor=self.ada)
        lists[0] |= {"title": "Money", "updated_at": self.LATER}
        lists[1] |= {"description": "<div>New</div>", "updated_at": self.LATER}
        self.run_import()
        self.run_import(full=True)
        for item, visible in ((budget, True), (plan, False)):
            with self.subTest(item.title):
                item.refresh_from_db()
                self.assertEqual(item.is_client_visible, visible)
        self.assertEqual(budget.title, "Money")
        # Changed in Basecamp: followed
        lists[1] |= {"visible_to_clients": False, "updated_at": self.LATER2}
        lists[0] |= {"visible_to_clients": True, "updated_at": self.LATER2}
        self.run_import()
        lists[1] |= {"visible_to_clients": True, "updated_at": self.LATER3}
        self.run_import()
        plan.refresh_from_db()
        self.assertTrue(plan.is_client_visible)

    def test_a_folder_staff_made_visible(self):
        """An internal top-level folder of Basecamp ("Private", with the
        internal subfolder "Deeper") shown to clients in Biwak: later runs
        went on (found 2026-11-29 in verification round 9: every one
        crashed, dry runs too), its internal children unchanged in
        Basecamp stay, a new internal one goes into "Private (internal)",
        as for lists"""
        private = self.item("Private")
        ops.set_visibility(private, visible=True, actor=self.ada)
        self.run_import(dry_run=True)
        self.run_import()
        self.assertTrue(self.item("Deeper").is_client_visible)
        self.client_.data["/vaults/420/documents.json"].append(
            support.recording(
                4202,
                "Document",
                "Secret plan",
                support.ADA,
                self.LATER,
                parent={"id": 420, "type": "Vault", "title": "Private"},
                visible=False,
                content="<div>Secret</div>",
                content_attachments=[],
            )
        )
        dry = self.run_import(dry_run=True)
        report = self.run_import()
        plan = self.item("Secret plan")
        self.assertEqual(plan.parent, self.item("Private (internal)"))
        self.assertFalse(plan.is_client_visible)
        self.assertEqual(
            report.internal,
            ["doc 4202 ('Secret plan') into folder \"Private (internal)\""],
        )
        self.assertEqual(dry.internal, report.internal)
        private.refresh_from_db()
        self.assertTrue(private.is_client_visible)
        self.assertEqual(visibility.check(), [])

    def test_the_switch_of_what_has_no_children_follows_basecamp(self):
        """Messages, docs, files and forwards follow Basecamp's switch
        whenever they changed there, as before round 5 (decided 2026-11-29
        by the user: "the importer should follow Basecamp"); the rule of
        ``test_a_switch_basecamp_didnt_change`` is for containers only"""
        messages = self.client_.data["/message_boards/200/messages.json"]
        docs = self.client_.data["/vaults/400/documents.json"]
        message, rules = self.item(messages[1]["subject"]), self.item("Camp rules")
        for item in (message, rules):
            ops.set_visibility(item, visible=False, actor=self.ada)
        messages[1] |= {"content": "<div>New</div>", "updated_at": self.LATER}
        docs[1] |= {"content": "<div>New rules</div>", "updated_at": self.LATER}
        self.run_import()
        for item in (message, rules):
            with self.subTest(item.title):
                item.refresh_from_db()
                self.assertTrue(item.is_client_visible)
        # Unchanged in Basecamp: staff's switch stays
        ops.set_visibility(message, visible=False, actor=self.ada)
        self.run_import()
        message.refresh_from_db()
        self.assertFalse(message.is_client_visible)

    def test_a_switch_of_rows_from_before(self):
        """Mappings which don't know what Basecamp had follow it once, at
        their next changed run, as before"""
        plan = self.item("Kitchen plan")
        ops.set_visibility(plan, visible=False, actor=self.ada)
        for mapped in ImportedObject.objects.filter(basecamp_type="Todolist"):
            mapped.done = {}
            mapped.save()
        lists = self.client_.data["/todosets/300/todolists.json"]
        lists[1] |= {"description": "<div>New</div>", "updated_at": self.LATER}
        self.run_import()
        plan.refresh_from_db()
        self.assertTrue(plan.is_client_visible)

    def test_the_projects_fields_basecamp_didnt_change(self):
        """Only the fields Basecamp changed since the last run (decided
        2026-11-28 by the user, verification round 3: a change of the
        project in Basecamp undid every field changed in Biwak)"""
        project_ops.update_project(
            self.project,
            actor=self.ada,
            name="Kitchen",
            description="Ours now",
            is_all_access=True,
        )
        data = self.client_.data[f"/projects/{support.PROJECT}.json"]
        data |= {"name": "Camp kitchen 2", "updated_at": "2026-03-06T08:00:00.000Z"}
        self.run_import()
        project = self.project
        self.assertEqual(
            (project.name, project.description, project.is_all_access),
            ("Camp kitchen 2", "Ours now", True),
        )
        # Not again: unchanged since the last run, also with ``--full``
        project_ops.update_project(project, actor=self.ada, name="Kitchen")
        self.run_import(full=True)
        self.assertEqual(self.project.name, "Kitchen")

    def test_an_assignment(self):
        item = self.item("Raise the rate for Cleo")
        ops.assign(item, [self.ada], actor=self.ada)
        self.run_import()
        self.assertEqual(list(item.todo.assignees.all()), [self.ada])

    def test_a_list_hidden_from_clients(self):
        plan = self.item("Kitchen plan")
        ops.set_visibility(plan, visible=False, actor=self.ada)
        events = Event.objects.count()
        self.run_import()
        plan.refresh_from_db()
        self.assertFalse(plan.is_client_visible)
        self.assertEqual(Event.objects.count(), events)

    def test_a_list_unarchived(self):
        old = self.item("Old ideas")
        ops.unarchive(old, actor=self.ada)
        self.run_import()
        old.refresh_from_db()
        self.assertEqual(old.status, Status.ACTIVE)

    def test_an_archived_project(self):
        from biwak.projects import operations as project_ops

        project_ops.archive_project(self.project, actor=self.ada)
        self.run_import()
        self.assertIsNotNone(self.project.archived_at)

    def test_the_people_asked(self):
        from biwak.checkins import operations as checkin_ops

        item = self.item("What did you cook today?", Kind.QUESTION)
        checkin_ops.set_people(item, [self.ada], actor=self.ada)
        self.run_import()
        self.assertEqual(list(item.question.people.all()), [self.ada])

    def test_new_answers_ask_their_authors(self):
        item = self.item("What did you cook today?", Kind.QUESTION)
        bob = User.objects.get(full_name="Bob Example")
        from biwak.checkins import operations as checkin_ops

        checkin_ops.set_people(item, [self.ada], actor=self.ada)
        answers = self.client_.data["/questions/5001/answers.json"]
        answers.append(
            answers[1]
            | {
                "id": 5104,
                "group_on": "2026-02-16",
                "created_at": "2026-02-16T17:00:00.000Z",
                "updated_at": "2026-02-16T17:00:00.000Z",
            }
        )
        self.run_import()
        self.assertEqual(set(item.question.people.all()), {self.ada, bob})

    def test_an_interrupted_run_asks_who_answered_all_the_same(self):
        """Stopped among a question's answers: the next run asks the
        authors of those imported already too (found 2026-11-28, round 2)"""

        def people():
            item = self.item("What did you cook today?", Kind.QUESTION)
            return set(item.question.people.all())

        expected = people()
        self.assertGreater(len(expected), 1)
        Item.objects.all().delete()
        Project.objects.all().delete()
        ImportedObject.objects.exclude(basecamp_type="Person").delete()

        last = self.client_.data["/questions/5001/answers.json"][-1]
        last["comments_count"] = 1
        self.client_.data[f"/recordings/{last['id']}/comments.json"] = []

        def fail(path):
            if path == f"/recordings/{last['id']}/comments.json":
                raise ConnectionError("down")

        self.client_.on_request = fail
        with self.assertRaises(ConnectionError):
            self.run_import()
        self.client_.on_request = None
        self.run_import()
        self.assertEqual(people(), expected)
        # Asked once: taken off in Biwak later, they stay off
        from biwak.checkins import operations as checkin_ops

        item = self.item("What did you cook today?", Kind.QUESTION)
        checkin_ops.set_people(item, [self.ada], actor=self.ada)
        self.run_import()
        self.assertEqual(people(), {self.ada})

    def test_full_brings_basecamps_switch_undoing_one_now(self):
        """After what it undoes, as for completions (decided 2026-11-27)"""
        plan = self.item("Kitchen plan")
        ops.set_visibility(plan, visible=False, actor=self.ada)
        ops.set_visibility(plan, visible=True, actor=self.ada)
        # Switching doesn't change ``updated_at``
        self.client_.data["/todosets/300/todolists.json"][1]["visible_to_clients"] = (
            False
        )
        self.run_import()
        plan.refresh_from_db()
        self.assertTrue(plan.is_client_visible)
        before = timezone.now()
        self.run_import(full=True)
        plan.refresh_from_db()
        self.assertFalse(plan.is_client_visible)
        event = Event.objects.filter(item=plan).latest("created_at", "pk")
        self.assertEqual(
            (event.action, event.actor, event.data["imported"]),
            (Action.VISIBILITY_CHANGED, None, "basecamp"),
        )
        self.assertGreaterEqual(event.created_at, before)

    def test_full_brings_basecamps_state(self):
        item = self.item("Raise the rate for Cleo")
        ops.assign(item, [self.ada], actor=self.ada)
        self.run_import(full=True)
        self.assertEqual(list(item.todo.assignees.all()), [])


class InactiveAnswerersTest(ImportCase):
    """Who answered a check-in question is asked (the answers changed
    before the first import)"""

    def test_inactive_people_who_answered_are_asked(self):
        """Clients and externals are imported inactive: added all the same,
        asked once activated (decided 2026-11-29 by the user, found in
        verification round 4: they were left out)"""
        answers = self.client_.data["/questions/5001/answers.json"]
        answers.append(
            answers[1]
            | {
                "id": 5104,
                "creator": support.CLEO,
                "group_on": "2026-02-16",
                "created_at": "2026-02-16T17:00:00.000Z",
                "updated_at": "2026-02-16T17:00:00.000Z",
            }
        )
        self.run_import()
        item = self.item("What did you cook today?", Kind.QUESTION)
        cleo = User.objects.get(email="cleo@example.org")
        self.assertFalse(cleo.is_active)
        self.assertIn(cleo, item.question.people.all())


class ArchivedProjectTest(ImportCase):
    """A project archived in Basecamp is archived in Biwak only at its first
    import (decided 2026-11-28): after ``--archive`` people work in it"""

    def archived_in_basecamp(self):
        self.client_.data[f"/projects/{support.PROJECT}.json"] |= {
            "status": "archived",
            "updated_at": "2026-03-05T08:00:00.000Z",
        }

    def test_at_the_first_import(self):
        self.archived_in_basecamp()
        self.run_import()
        self.assertIsNotNone(self.project.archived_at)

    def test_renames_and_archiving_name_nobody(self):
        """At Basecamp's time, without a person (decided 2026-11-28)"""
        self.archived_in_basecamp()
        self.run_import()
        self.client_.data[f"/projects/{support.PROJECT}.json"] |= {
            "name": "Camp kitchen 2",
            "updated_at": "2026-03-06T08:00:00.000Z",
        }
        self.run_import()
        events = Event.objects.filter(
            action__in=[Action.EDITED_PROJECT, Action.ARCHIVED], item=None
        )
        self.assertEqual(
            sorted(
                (
                    (
                        e.action,
                        e.actor,
                        e.created_at.isoformat(),
                        e.data.get("imported"),
                    )
                    for e in events
                ),
                key=lambda event: event[0],
            ),
            [
                (Action.ARCHIVED, None, "2026-03-05T08:00:00+00:00", "basecamp"),
                (Action.EDITED_PROJECT, None, "2026-03-06T08:00:00+00:00", "basecamp"),
            ],
        )

    def test_not_after_it(self):
        self.run_import(archive=True)
        self.assertEqual(self.client_.archived_projects, [support.PROJECT])
        # What Basecamp says from now on
        self.archived_in_basecamp()
        self.run_import()
        self.assertIsNone(self.project.archived_at)
        self.run_import(full=True)
        self.assertIsNone(self.project.archived_at)

    def test_both_ways(self):
        """Unarchived in Basecamp after the first import doesn't unarchive
        it either (found 2026-11-28 in verification round 1: archived in
        Biwak, unarchived by a change in Basecamp)"""
        self.run_import()
        project_ops.archive_project(self.project, actor=self.ada)
        self.client_.data[f"/projects/{support.PROJECT}.json"] |= {
            "name": "Camp kitchen 2",
            "updated_at": "2026-03-06T08:00:00.000Z",
        }
        self.run_import()
        self.assertEqual(self.project.name, "Camp kitchen 2")
        self.assertIsNotNone(self.project.archived_at)
        self.run_import(full=True)
        self.assertIsNotNone(self.project.archived_at)


class TrashedTest(ImportCase):
    """Trashed in Basecamp means trashed in Biwak; deleted in Biwak isn't
    imported again (decided 2026-11-28). Basecamp's listings leave trashed
    recordings out; the recordings' listing with ``status=trashed`` has
    them."""

    LATER = "2026-03-01T08:00:00.000Z"
    LATER2 = "2026-03-02T08:00:00.000Z"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def trash_in_basecamp(self, listing, index, bc_type):
        rec = self.client_.data[listing].pop(index)
        rec |= {"status": "trashed", "updated_at": self.LATER}
        key = (
            f"/projects/recordings.json?bucket={support.PROJECT}"
            f"&status=trashed&type={bc_type}"
        )
        self.client_.data.setdefault(key, []).append(rec)
        return rec

    def test_trashed_here_by_nobody_at_basecamps_time(self):
        self.trash_in_basecamp("/todolists/301/todos.json", 1, "Todo")
        self.trash_in_basecamp("/vaults/410/documents.json", 0, "Document")
        report = self.run_import()
        for title in ("Raise the rate for Cleo", "Public doc"):
            with self.subTest(title):
                item = self.item(title)
                self.assertEqual(item.status, Status.TRASHED)
                event = Event.objects.get(item=item, action=Action.TRASHED)
                self.assertEqual(
                    (event.actor, event.created_at, event.data["imported"]),
                    (None, at("2026-03-01T08:00:00+00:00"), "basecamp"),
                )
        self.assertIn(
            "Trashed in Basecamp, trashed here:\n"
            "  to-do: Raise the rate for Cleo\n"
            "  doc: Public doc",
            report.as_text(),
        )

    def test_a_list_takes_its_todos_along(self):
        self.trash_in_basecamp("/todosets/300/todolists.json", 1, "Todolist")
        self.client_.data["/todolists/301/todos.json"] = []
        self.run_import()
        self.assertEqual(self.item("Kitchen plan").status, Status.TRASHED)
        self.assertEqual(self.item("Buy giraffe food").status, Status.TRASHED)

    def test_now_when_restored_in_biwak_after_it(self):
        """Found 2026-11-28 in the verification's risks: at Basecamp's
        older time, the timeline said "restored" of what was in the
        trash"""
        item = self.item("Raise the rate for Cleo")
        ops.trash(item, actor=self.ada)
        ops.restore(self.item("Raise the rate for Cleo"), actor=self.ada)
        self.trash_in_basecamp("/todolists/301/todos.json", 1, "Todo")
        before = timezone.now()
        self.run_import()
        item.refresh_from_db()
        self.assertEqual(item.status, Status.TRASHED)
        event = Event.objects.get(
            item=item, action=Action.TRASHED, data__imported="basecamp"
        )
        self.assertEqual(event.actor, None)
        self.assertGreaterEqual(event.created_at, before)

    def test_now_after_any_later_change_in_biwak(self):
        """Found 2026-11-29 in verification round 4: at Basecamp's older
        time it sorted before a completion in Biwak ("completed" after
        "trashed"); dated now after any later Biwak change (decided
        2026-11-29 by the user)"""
        item = self.item("Raise the rate for Cleo")
        ops.complete(item, actor=self.ada)
        self.trash_in_basecamp("/todolists/301/todos.json", 1, "Todo")
        before = timezone.now()
        self.run_import()
        event = Event.objects.get(item=item, action=Action.TRASHED)
        self.assertEqual(event.actor, None)
        self.assertGreaterEqual(event.created_at, before)

    def test_once_restoring_in_biwak_sticks(self):
        self.trash_in_basecamp("/todolists/301/todos.json", 1, "Todo")
        self.run_import()
        item = self.item("Raise the rate for Cleo")
        ops.restore(item, actor=self.ada)
        self.run_import(full=True)
        item.refresh_from_db()
        self.assertEqual(item.status, Status.ACTIVE)

    def restore_in_basecamp(self, listing, rec, bc_type, **changes):
        key = (
            f"/projects/recordings.json?bucket={support.PROJECT}"
            f"&status=trashed&type={bc_type}"
        )
        self.client_.data[key].remove(rec)
        self.client_.data[listing].append(rec | {"status": "active"} | changes)

    def test_restored_in_basecamp_is_restored_here(self):
        """Also when Basecamp's restoring kept its time: now then, after
        the trashing (decided 2026-11-28 by the user, verification round 2:
        it stayed in the trash and was deleted for good)"""
        listing = "/todolists/301/todos.json"
        original = self.client_.data[listing][1]["updated_at"]
        rec = self.trash_in_basecamp(listing, 1, "Todo")
        self.run_import()
        item = self.item("Raise the rate for Cleo")
        self.restore_in_basecamp(listing, rec, "Todo", updated_at=original)
        before = timezone.now()
        report = self.run_import()
        item.refresh_from_db()
        self.assertEqual(item.status, Status.ACTIVE)
        event = Event.objects.get(item=item, action=Action.RESTORED)
        self.assertEqual((event.actor, event.data["imported"]), (None, "basecamp"))
        self.assertGreaterEqual(event.created_at, before)
        self.assertIn(
            "Restored in Basecamp, restored here:\n  to-do: Raise the rate for Cleo",
            report.as_text(),
        )
        mapped = ImportedObject.objects.get(basecamp_type="Todo", basecamp_id=3013)
        self.assertIsNone(mapped.trashed_at)
        # Trashed in Basecamp again: followed again
        self.trash_in_basecamp(listing, 1, "Todo")
        self.run_import()
        item.refresh_from_db()
        self.assertEqual(item.status, Status.TRASHED)

    def test_restored_in_basecamp_with_since(self):
        """``--since`` doesn't skip what the import trashed: restoring may
        keep ``updated_at`` (found 2026-11-28 in verification round 3: it
        stayed in the trash and was purged after 30 days)"""
        trashed = [
            ("/todolists/301/todos.json", 1, "Todo", "Raise the rate for Cleo"),
            ("/vaults/410/documents.json", 0, "Document", "Public doc"),
            ("/message_boards/200/messages.json", 1, "Message", "We have a camp"),
        ]
        recs = []
        for listing, index, bc_type, _title in trashed:
            original = self.client_.data[listing][index]["updated_at"]
            recs.append((self.trash_in_basecamp(listing, index, bc_type), original))
        self.run_import()
        for (listing, _index, bc_type, title), (rec, original) in zip(
            trashed, recs, strict=True
        ):
            self.assertEqual(self.item(title).status, Status.TRASHED)
            self.restore_in_basecamp(listing, rec, bc_type, updated_at=original)
        self.run_import(since=at("2026-02-05T00:00:00+00:00"))
        for _listing, _index, _bc_type, title in trashed:
            with self.subTest(title):
                self.assertEqual(self.item(title).status, Status.ACTIVE)

    def test_a_restored_list_brings_its_todos(self):
        listing = "/todosets/300/todolists.json"
        rec = self.trash_in_basecamp(listing, 1, "Todolist")
        self.run_import()
        self.restore_in_basecamp(listing, rec, "Todolist", updated_at=self.LATER2)
        self.run_import()
        self.assertEqual(self.item("Kitchen plan").status, Status.ACTIVE)
        self.assertEqual(self.item("Buy giraffe food").status, Status.ACTIVE)
        event = Event.objects.get(
            item=self.item("Kitchen plan"), action=Action.RESTORED
        )
        self.assertEqual(event.created_at, at("2026-03-02T08:00:00+00:00"))

    def test_trashed_in_biwak_since_stays(self):
        listing = "/todolists/301/todos.json"
        rec = self.trash_in_basecamp(listing, 1, "Todo")
        self.run_import()
        item = self.item("Raise the rate for Cleo")
        ops.restore(item, actor=self.ada)
        ops.trash(item, actor=self.ada)
        self.restore_in_basecamp(listing, rec, "Todo", updated_at=self.LATER2)
        self.run_import()
        item.refresh_from_db()
        self.assertEqual(item.status, Status.TRASHED)
        mapped = ImportedObject.objects.get(basecamp_type="Todo", basecamp_id=3013)
        self.assertIsNone(mapped.trashed_at)

    def test_restored_into_a_list_trashed_in_biwak(self):
        """It comes back with the list"""
        listing = "/todolists/301/todos.json"
        rec = self.trash_in_basecamp(listing, 1, "Todo")
        self.run_import()
        plan = self.item("Kitchen plan (internal)")
        ops.trash(plan, actor=self.ada)
        self.restore_in_basecamp(listing, rec, "Todo", updated_at=self.LATER2)
        self.run_import()
        item = self.item("Raise the rate for Cleo")
        self.assertEqual(item.status, Status.TRASHED)
        plan.refresh_from_db()
        ops.restore(plan, actor=self.ada)
        item.refresh_from_db()
        self.assertEqual(item.status, Status.ACTIVE)

    def test_a_dry_run_only_lists_them(self):
        self.trash_in_basecamp("/todolists/301/todos.json", 1, "Todo")
        report = self.run_import(dry_run=True)
        self.assertEqual(self.item("Raise the rate for Cleo").status, Status.ACTIVE)
        self.assertIn(
            "Trashed in Basecamp, to trash here:\n  to-do: Raise the rate for Cleo",
            report.as_text(),
        )

    def test_a_cached_listing_doesnt_restore(self):
        """Trashed in Basecamp within the answer cache's hour: the cached
        listing still has it, the trashed listing (always asked) too. Found
        2026-11-29 in verification round 5: every run within the hour
        restored it and trashed it again."""
        listing = "/message_boards/200/messages.json"
        rec = self.client_.data[listing][0]
        self.client_.data.setdefault(
            f"/projects/recordings.json?bucket={support.PROJECT}"
            "&status=trashed&type=Message",
            [],
        ).append(rec | {"status": "trashed", "updated_at": self.LATER})
        self.run_import()
        report = self.run_import()
        item = self.item(rec["subject"])
        self.assertEqual(item.status, Status.TRASHED)
        self.assertEqual(report.restored, [])
        self.assertEqual(
            list(
                Event.objects.filter(
                    item=item, action__in=[Action.TRASHED, Action.RESTORED]
                ).values_list("action", flat=True)
            ),
            [Action.TRASHED],
        )

    def answer_anew(self):
        old = self.trash_in_basecamp(
            "/questions/5001/answers.json", 1, "Question%3A%3AAnswer"
        )
        self.client_.data["/questions/5001/answers.json"].append(
            old
            | {
                "id": 5104,
                "status": "active",
                "content": "<div>Rolls</div>",
                "created_at": "2026-02-12T18:00:00.000Z",
                "updated_at": "2026-02-12T18:00:00.000Z",
            }
        )

    def test_answered_anew_for_the_same_day(self):
        """One active answer per person and occurrence (round 4): the one
        trashed in Basecamp doesn't count (found 2026-11-29 in verification
        round 5: the new one was skipped for good)"""
        self.answer_anew()
        report = self.run_import()
        self.assertEqual(report.problems, [])
        bread = Answer.objects.get(content__contains="Bread")
        rolls = Answer.objects.get(content__contains="Rolls")
        self.assertEqual(bread.item.status, Status.TRASHED)
        self.assertEqual(rolls.occurrence, bread.occurrence)
        self.assertEqual(rolls.item.status, Status.ACTIVE)

    def test_answered_anew_after_trashing_in_biwak(self):
        ops.trash(Answer.objects.get(content__contains="Bread").item, actor=self.ada)
        self.answer_anew()
        self.client_.data.pop(
            f"/projects/recordings.json?bucket={support.PROJECT}"
            "&status=trashed&type=Question%3A%3AAnswer"
        )
        report = self.run_import()
        self.assertEqual(report.problems, [])
        self.assertTrue(Answer.objects.filter(content__contains="Rolls").exists())

    def test_an_active_answer_still_counts(self):
        rec = self.client_.data["/questions/5001/answers.json"][1]
        self.client_.data["/questions/5001/answers.json"].append(
            rec | {"id": 5104, "content": "<div>Rolls</div>"}
        )
        report = self.run_import()
        self.assertIn(
            "Skipped answer 5104: Bob Example answered on 2026-02-12 already",
            report.problems,
        )

    def test_deleted_in_biwak_isnt_imported_again(self):
        self.item("Peel potatoes").delete()
        self.item("Kitchen plan").delete()
        self.item("Public").delete()
        self.item("Any worries?", Kind.QUESTION).delete()
        self.item("We have a camp").delete()
        # Changed and with new children in Basecamp meanwhile
        data = self.client_.data
        todos = data["/todolists/301/todos.json"]
        todos.append(todos[1] | {"id": 3099, "title": "Wash the pots"})
        data["/vaults/410/documents.json"].append(
            data["/vaults/410/documents.json"][0] | {"id": 4199, "title": "New doc"}
        )
        data["/message_boards/200/messages.json"][1] |= {
            "updated_at": self.LATER,
            "comments_count": 2,
        }
        data["/recordings/2001/comments.json"].append(
            data["/recordings/2001/comments.json"][0] | {"id": 8102}
        )
        answers = data["/questions/5002/answers.json"]
        answers.append(answers[0] | {"id": 5299, "group_on": "2026-03-05"})
        before = Item.objects.count()
        report = self.run_import(full=True)
        self.assertEqual(Item.objects.count(), before)
        for title in ("Peel potatoes", "Wash the pots", "New doc", "Public doc"):
            self.assertFalse(Item.objects.filter(title=title).exists(), title)
        self.assertIn("lists: 0 new, 2 updated, 1 deleted in Biwak", report.as_text())
        # Still after a project's mappings were read again
        self.run_import()
        self.assertEqual(Item.objects.count(), before)


class MissingFromListingsTest(ImportCase):
    """Check-in questions, email forwards, groups and columns missing from
    Basecamp's listings were trashed there (the recordings' listing refuses their
    types): trashed here, by nobody, and restored when they come back;
    comments missing are only listed (decided 2026-11-28 by the user)"""

    QUESTIONS = "/questionnaires/500/questions.json"
    FORWARDS = f"/buckets/{support.PROJECT}/inboxes/900/forwards.json"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def assertTrashedNow(self, item, before):
        item.refresh_from_db()
        self.assertEqual(item.status, Status.TRASHED)
        event = Event.objects.get(item=item, action=Action.TRASHED)
        self.assertEqual((event.actor, event.data["imported"]), (None, "basecamp"))
        self.assertGreaterEqual(event.created_at, before)

    def test_a_question_and_a_forward(self):
        data = self.client_.data
        question = data[self.QUESTIONS].pop(0)
        forward = data[self.FORWARDS].pop(0)
        before = timezone.now()
        report = self.run_import()
        cook = self.item("What did you cook today?", Kind.QUESTION)
        delivery = self.item("Delivery on Monday")
        self.assertTrashedNow(cook, before)
        self.assertTrashedNow(delivery, before)
        self.assertIn(
            "Trashed in Basecamp, trashed here:\n"
            "  check-in question: What did you cook today?\n"
            "  email forward: Delivery on Monday",
            report.as_text(),
        )
        # Once: restoring it in Biwak sticks
        ops.restore(delivery, actor=self.ada)
        self.run_import()
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, Status.ACTIVE)
        # Back in Basecamp: restored, also with --since
        data[self.QUESTIONS].insert(0, question)
        report = self.run_import(since=at("2026-11-01T00:00:00+00:00"))
        cook.refresh_from_db()
        self.assertEqual(cook.status, Status.ACTIVE)
        self.assertIn(
            "Restored in Basecamp, restored here:\n"
            "  check-in question: What did you cook today?",
            report.as_text(),
        )
        data[self.FORWARDS].insert(0, forward)
        self.run_import()
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, Status.ACTIVE)

    def test_a_forward_moved_to_another_imported_project(self):
        """Found 2026-11-29 in verification round 4: trashed by the other
        project's runs and restored by its own's, back and forth. Only the
        listing of the Basecamp project it came from decides (decided
        2026-11-29 by the user)."""
        data = self.client_.data
        data["/projects/101.json"] = data[f"/projects/{support.PROJECT}.json"] | {
            "id": 101,
            "name": "Zoo",
            "dock": [
                {"id": 901, "title": "Forwards", "name": "inbox", "enabled": True}
            ],
        }
        data["/projects/101/people.json"] = [support.ADA]
        data["/buckets/101/inboxes/901/forwards.json"] = []
        Importer(self.client_, actor=self.ada).run(101)
        delivery = self.item("Delivery on Monday")
        ops.move_to_project(
            delivery, project=Project.objects.get(name="Zoo"), actor=self.ada
        )
        Importer(self.client_, actor=self.ada).run(101)
        delivery.refresh_from_db()
        self.assertEqual(delivery.status, Status.ACTIVE)
        # Its own project's listing still decides
        data[self.FORWARDS].pop(0)
        before = timezone.now()
        self.run_import()
        self.assertTrashedNow(delivery, before)

    def test_the_bucket_of_rows_from_before(self):
        """Migration 0006 tells it from where the item was before it was
        first moved to another project"""
        migration = importlib.import_module(
            "biwak.importer.migrations.0006_basecamp_bucket"
        )
        delivery = self.item("Delivery on Monday")
        zoo = project_ops.create_project(name="Zoo", actor=self.ada)
        ops.move_to_project(delivery, project=zoo, actor=self.ada)
        ImportedObject.objects.update(basecamp_bucket=None)
        migration.forwards(apps, None)
        rows = ImportedObject.objects.filter(
            basecamp_type__in=["Project", "Inbox::Forward", "Todolist::Group", "Todo"]
        )
        self.assertEqual(
            set(rows.values_list("basecamp_bucket", flat=True)), {support.PROJECT}
        )
        self.assertFalse(
            ImportedObject.objects.filter(
                basecamp_type="Person", basecamp_bucket__isnull=False
            ).exists()
        )

    def test_a_wrong_bucket_is_fixed_also_with_since(self):
        """The migration's guess (or a move in Basecamp) is fixed by the
        next listing, also of what ``--since`` skips (round 4 and 5 still
        open, found 2026-11-29)"""
        ImportedObject.objects.filter(
            basecamp_type__in=["Todo", "Document", "Message"]
        ).update(basecamp_bucket=4242)
        self.run_import(since=at("2026-12-01T00:00:00+00:00"))
        self.assertEqual(
            set(
                ImportedObject.objects.filter(
                    basecamp_type__in=["Todo", "Document", "Message"]
                ).values_list("basecamp_bucket", flat=True)
            ),
            {support.PROJECT},
        )

    def test_an_archived_question_isnt_missing(self):
        data = self.client_.data
        data[f"{self.QUESTIONS}?status=archived"] = [
            data[self.QUESTIONS].pop(0) | {"status": "archived"}
        ]
        self.run_import()
        cook = self.item("What did you cook today?", Kind.QUESTION)
        self.assertNotEqual(cook.status, Status.TRASHED)

    def test_not_from_a_listing_not_read(self):
        data = self.client_.data
        data[self.QUESTIONS] = []
        for tool in data[f"/projects/{support.PROJECT}.json"]["dock"]:
            if tool["name"] == "questionnaire":
                tool["enabled"] = False
        del data[self.FORWARDS]
        self.run_import()
        for title, kind in (
            ("What did you cook today?", Kind.QUESTION),
            ("Delivery on Monday", Kind.MESSAGE),
        ):
            with self.subTest(title):
                self.assertNotEqual(self.item(title, kind).status, Status.TRASHED)

    def test_a_group_takes_its_todos_along(self):
        data = self.client_.data
        grouped = data["/todolists/3014/todos.json"]
        grouped.append(
            grouped[0]
            | {"id": 3016, "title": "Wash the pots", "visible_to_clients": False}
        )
        self.run_import()
        group_rec = data["/todolists/301/groups.json"].pop(0)
        report = self.run_import()
        week = Group.objects.get(todolist=self.item("Kitchen plan").todolist)
        self.assertEqual(week.title, "Week 1")
        for title in ("Peel potatoes", "Wash the pots"):
            with self.subTest(title):
                self.assertEqual(self.item(title).status, Status.TRASHED)
        # Naming what it trashed (decided 2026-11-29 by the user)
        self.assertIn(
            "  group: Week 1\n"
            '  to-do in group "Week 1": Peel potatoes\n'
            '  to-do in group "Week 1": Wash the pots',
            report.as_text(),
        )
        # Back in Basecamp, also with --since
        data["/todolists/301/groups.json"].append(group_rec)
        self.run_import(since=at("2026-11-01T00:00:00+00:00"))
        for title in ("Peel potatoes", "Wash the pots"):
            with self.subTest(title):
                item = self.item(title)
                self.assertEqual(item.status, Status.ACTIVE)
                self.assertEqual(item.todo.group.title, "Week 1")

    def test_a_column_takes_its_cards_along(self):
        """Missing card table columns are followed like groups (decided
        2026-11-29 by the user): the card table's record lists them, never
        from the answer cache"""
        data = self.client_.data
        table = data["/card_tables/600.json"]
        column = table["lists"].pop(0)
        self.client_.fresh.clear()
        report = self.run_import()
        self.assertIn("/card_tables/600.json", self.client_.fresh)
        self.assertEqual(self.item("New menu").status, Status.TRASHED)
        self.assertNotEqual(self.item("Order pots").status, Status.TRASHED)
        self.assertIn(
            '  column: Triage\n  card in column "Triage": New menu', report.as_text()
        )
        # Back in Basecamp
        table["lists"].insert(0, column)
        self.run_import()
        self.assertEqual(self.item("New menu").status, Status.ACTIVE)

    def test_a_card_table_without_its_columns(self):
        """A record without ``lists`` lists no columns: nothing is missing
        (verification round 6's risk: all its cards were trashed)"""
        del self.client_.data["/card_tables/600.json"]["lists"]
        report = self.run_import()
        self.assertEqual(report.trashed, [])
        self.assertEqual(self.item("New menu").status, Status.ACTIVE)

    def test_a_group_moved_to_another_imported_project(self):
        """Found 2026-11-29 after verification round 6: the old project's
        runs trashed the group again and the new one's restored it, back
        and forth. Only the listing of the Basecamp project it is in now
        decides, as for forwards; it stays in its list, as a list moved
        there would (the import never moves across projects)."""
        data = self.client_.data
        todoset = {"id": 310, "title": "To-dos", "type": "Todoset"}
        data["/projects/101.json"] = data[f"/projects/{support.PROJECT}.json"] | {
            "id": 101,
            "name": "Zoo",
            "dock": [
                {"id": 310, "title": "To-dos", "name": "todoset", "enabled": True}
            ],
        }
        data["/projects/101/people.json"] = [support.ADA]
        data["/todosets/310.json"] = support.tool("todoset", 310, "To-dos")
        data["/todosets/310/todolists.json"] = [
            data["/todosets/300/todolists.json"][1]
            | {
                "id": 311,
                "title": "Enclosures",
                "name": "Enclosures",
                "parent": todoset,
                "groups_url": f"{support.BASE}/todolists/311/groups.json",
            }
        ]
        data["/todosets/310/todolists.json?status=archived"] = []
        data["/todolists/311/todos.json"] = []
        # Moved in Basecamp into the other project's list
        group = data["/todolists/301/groups.json"].pop(0)
        data["/todolists/311/groups.json"] = [
            group | {"parent": {"id": 311, "type": "Todolist", "title": "Enclosures"}}
        ]
        # Missing from its project before the other one is imported: trashed,
        # then restored by the other one's run (as a forward moved there)
        self.run_import()
        self.assertEqual(self.item("Peel potatoes").status, Status.TRASHED)
        Importer(self.client_, actor=self.ada).run(101)
        potatoes = self.item("Peel potatoes")
        self.assertEqual(potatoes.status, Status.ACTIVE)
        self.assertEqual(potatoes.project.name, "Camp kitchen")
        self.assertEqual(potatoes.todo.group.title, "Week 1")
        # From then on neither run changes it
        for _ in range(2):
            report = self.run_import()
            self.assertEqual(report.trashed, [])
            other = Importer(self.client_, actor=self.ada).run(101)
            self.assertEqual(other.restored, [])
        self.assertEqual(self.item("Peel potatoes").status, Status.ACTIVE)

    def test_not_the_todos_listed_elsewhere(self):
        """Found 2026-11-29 in verification round 4: a to-do moved in Biwak
        into a group trashed in Basecamp was trashed with it. Only what no
        listing of the run had elsewhere (decided 2026-11-29 by the user)."""
        plan = self.item("Kitchen plan")
        week = Group.objects.get(todolist=plan.todolist, title="Week 1")
        food = self.item("Buy giraffe food")
        ops.move_todo(food, todolist=plan, group=week, actor=self.ada)
        self.client_.data["/todolists/301/groups.json"].pop(0)
        self.run_import()
        self.assertEqual(self.item("Peel potatoes").status, Status.TRASHED)
        food.refresh_from_db()
        self.assertEqual(food.status, Status.ACTIVE)

    def test_a_group_of_an_interrupted_run(self):
        """Found 2026-11-29 in verification round 5: a run stopped before
        the project's end never trashed the to-dos of a group missing
        since; the group's mapping noted it trashed at once"""
        self.client_.data["/todolists/301/groups.json"].pop(0)

        def fail(path):
            if path == "/vaults/400/vaults.json":
                raise ConnectionError("down")

        self.client_.on_request = fail
        with self.assertRaises(ConnectionError):
            self.run_import()
        self.client_.on_request = None
        self.assertEqual(self.item("Peel potatoes").status, Status.ACTIVE)
        self.run_import()
        self.assertEqual(self.item("Peel potatoes").status, Status.TRASHED)

    def test_comments_are_only_listed(self):
        data = self.client_.data
        data["/recordings/2001/comments.json"] = []
        data["/message_boards/200/messages.json"][1] |= {
            "comments_count": 0,
            "updated_at": "2026-03-01T08:00:00.000Z",
        }
        report = self.run_import()
        self.assertTrue(Comment.objects.filter(content__contains="Great").exists())
        self.assertIn(
            "Comments trashed in Basecamp, kept here:\n"
            "  We have a camp: Bob Example, Great",
            report.as_text(),
        )

    def test_a_dry_run_only_lists_them(self):
        self.client_.data[self.QUESTIONS].pop(0)
        report = self.run_import(dry_run=True)
        self.assertIn(
            "Trashed in Basecamp, to trash here:\n"
            "  check-in question: What did you cook today?",
            report.as_text(),
        )
        self.assertNotEqual(
            self.item("What did you cook today?", Kind.QUESTION).status,
            Status.TRASHED,
        )


class GroupMovedTest(ImportCase):
    """A group moved in Basecamp to another list is followed, with its
    to-dos (decided 2026-11-29 by the user, found in the risks checked
    again: every later run stopped, "The group belongs to another list")"""

    LATER = "2026-03-01T08:00:00.000Z"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        grouped = cls.client_.data["/todolists/3014/todos.json"]
        # Internal in a visible list: in the group's twin
        grouped.append(
            grouped[0]
            | {"id": 3016, "title": "Wash the pots", "visible_to_clients": False}
        )
        cls.import_once()

    def setUp(self):
        super().setUp()
        data = self.client_.data
        # "Week 1" from "Kitchen plan" (301) to "Budget" (302, internal)
        group_rec = data["/todolists/301/groups.json"].pop(0)
        group_rec |= {
            "parent": {"id": 302, "type": "Todolist", "title": "Budget"},
            "updated_at": self.LATER,
        }
        data["/todolists/302/groups.json"] = [group_rec]

    def assertInBudget(self, *titles):
        budget = self.item("Budget")
        week = Group.objects.get(todolist=budget.todolist)
        self.assertEqual(week.title, "Week 1")
        for title in titles:
            with self.subTest(title):
                item = self.item(title)
                self.assertEqual(
                    (item.parent, item.todo.group, item.status),
                    (budget, week, Status.ACTIVE),
                )
                self.assertFalse(item.is_client_visible)

    def test_with_its_todos(self):
        report = self.run_import()
        self.assertInBudget("Peel potatoes", "Wash the pots")
        # Gone from the old list and its twin, not trashed
        self.assertFalse(
            Group.objects.filter(
                todolist__item__title__startswith="Kitchen plan"
            ).exists()
        )
        self.assertNotIn("group: Week 1", report.as_text())
        self.assertEqual(visibility.check(), [])
        # The next run finds it there
        report = self.run_import()
        self.assertEqual(report.trashed, [])
        self.assertInBudget("Peel potatoes", "Wash the pots")

    def test_a_changed_and_a_new_todo_of_it(self):
        grouped = self.client_.data["/todolists/3014/todos.json"]
        grouped[0] |= {"title": "Peel more potatoes", "updated_at": self.LATER}
        grouped.append(grouped[1] | {"id": 3017, "title": "Dry the pots"})
        self.run_import()
        self.assertInBudget("Peel more potatoes", "Wash the pots", "Dry the pots")

    def test_into_a_list_read_before(self):
        """Budget before Kitchen plan: the old list doesn't miss it"""
        self.client_.data["/todosets/300/todolists.json"][0]["position"] = 0
        report = self.run_import()
        self.assertInBudget("Peel potatoes", "Wash the pots")
        self.assertEqual(report.trashed, [])

    def test_not_across_projects(self):
        """Its list was moved to another project in Biwak: the group stays
        there, a new to-do comes into Basecamp's list, ungrouped"""
        plan = self.item("Kitchen plan")
        zoo = project_ops.create_project(name="Zoo", actor=self.ada)
        ops.move_to_project(plan, project=zoo, actor=self.ada)
        grouped = self.client_.data["/todolists/3014/todos.json"]
        grouped.append(grouped[0] | {"id": 3017, "title": "Dry the pots"})
        report = self.run_import()
        self.assertEqual(report.trashed, [])
        self.assertEqual(self.item("Peel potatoes").todo.group.todolist.item, plan)
        pots = self.item("Dry the pots")
        self.assertEqual((pots.parent, pots.todo.group), (self.item("Budget"), None))

    def test_keeps_its_settings(self):
        """Biwak's "Keep untouched to-dos" stays, and it's where Basecamp
        has it among the new list's groups (found 2026-11-29 in verification
        round 6: made again with its title and color, at the end)"""
        Group.objects.filter(title="Week 1").update(stale_after=365)
        budget = self.item("Budget")
        ops.create_group(todolist=budget.todolist, title="Later")
        self.run_import()
        self.assertEqual(
            list(budget.todolist.groups.values_list("title", "stale_after")),
            [("Week 1", 365), ("Later", Group().stale_after)],
        )


class GroupMovedOutOfInternalTest(ImportCase):
    """A group moved in Basecamp from an internal list into a visible one:
    its internal to-dos go into the "(internal)" list, also unchanged
    ones, reported (found 2026-11-29 in verification round 6: they went
    along, visible to clients)"""

    LATER = "2026-03-01T08:00:00.000Z"

    def move_prices(self, **changes):
        """ "Prices" with "Haggle" from Budget (internal) to Kitchen plan
        (visible); ``changes`` to "Haggle" in Basecamp"""
        data = self.client_.data
        group = data["/todolists/301/groups.json"][0] | {
            "id": 3091,
            "title": "Prices",
            "visible_to_clients": False,
            "parent": {"id": 302, "type": "Todolist", "title": "Budget"},
        }
        data["/todolists/302/groups.json"] = [group]
        data["/todolists/3091/todos.json"] = [
            data["/todolists/302/todos.json"][0]
            | {
                "id": 3092,
                "title": "Haggle",
                "description_attachments": [],
                "description": "",
                "assignees": [],
            }
        ]
        self.run_import()
        haggle = self.item("Haggle")
        self.assertFalse(haggle.is_client_visible)
        data["/todolists/302/groups.json"] = []
        data["/todolists/301/groups.json"].append(
            group
            | {
                "parent": {"id": 301, "type": "Todolist", "title": "Kitchen plan"},
                "updated_at": self.LATER,
            }
        )
        data["/todolists/3091/todos.json"][0] |= changes
        return haggle

    def test_internal_group_into_visible_list(self):
        haggle = self.move_prices()
        # The dry run names it too, writing nothing (found 2026-11-29 in
        # verification round 7: it named none)
        dry = self.run_import(dry_run=True)
        self.assertEqual(self.item("Haggle").parent, self.item("Budget"))
        report = self.run_import()
        self.assertEqual(dry.internal, report.internal)
        haggle.refresh_from_db()
        twin = self.item("Kitchen plan (internal)")
        self.assertEqual(
            (haggle.parent, haggle.todo.group.title, haggle.status),
            (twin, "Prices", Status.ACTIVE),
        )
        self.assertFalse(haggle.is_client_visible)
        self.assertEqual(
            Group.objects.get(
                title="Prices", todolist__item__title="Kitchen plan"
            ).todos.count(),
            0,
        )
        self.assertIn(
            "to-do 3092 ('Haggle') into list \"Kitchen plan (internal)\"",
            report.internal,
        )
        self.assertEqual(visibility.check(), [])
        # The next run leaves it there
        report = self.run_import()
        haggle.refresh_from_db()
        self.assertEqual(haggle.parent, twin)
        self.assertEqual(report.internal, [])

    def test_internal_group_into_visible_list_with_a_changed_todo(self):
        """Changed in Basecamp too: the dry run names it once, as the run
        (found 2026-11-29 among verification round 8's risks: twice)"""
        self.move_prices(updated_at=self.LATER, title="Haggle hard")
        dry = self.run_import(dry_run=True)
        report = self.run_import()
        self.assertEqual(
            report.internal,
            ["to-do 3092 ('Haggle') into list \"Kitchen plan (internal)\""],
        )
        self.assertEqual(dry.internal, report.internal)


class NewInTrashedTest(ImportCase):
    """New Basecamp children of a list or folder in Biwak's trash arrive
    trashed, and come back or go with it (decided 2026-11-28 by the user,
    verification round 2: they were created active inside it)"""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def assertWithIt(self, item, container):
        item.refresh_from_db()
        container.refresh_from_db()
        self.assertEqual(
            (item.status, item.trashed_at), (Status.TRASHED, container.trashed_at)
        )

    def test_a_todo_of_a_trashed_list(self):
        plan = self.item("Kitchen plan")
        ops.trash(plan, actor=self.ada)
        todos = self.client_.data["/todolists/301/todos.json"]
        todos.append(todos[0] | {"id": 3099, "title": "Wash the pots"})
        self.run_import()
        pots = self.item("Wash the pots")
        self.assertWithIt(pots, plan)
        ops.restore(plan, actor=self.ada)
        pots.refresh_from_db()
        self.assertEqual(pots.status, Status.ACTIVE)

    def test_docs_files_and_folders_of_a_trashed_folder(self):
        public = self.item("Public")
        ops.trash(public, actor=self.ada)
        data = self.client_.data
        p410 = {"id": 410, "type": "Vault", "title": "Public"}
        data["/vaults/410/documents.json"].append(
            data["/vaults/410/documents.json"][0] | {"id": 4199, "title": "New doc"}
        )
        data["/vaults/410/uploads.json"].append(
            data["/vaults/410/uploads.json"][0]
            | {"id": 4198, "title": "new.png", "filename": "new.png"}
        )
        data["/vaults/410/vaults.json"].append(
            data["/vaults/400/vaults.json"][0]
            | {"id": 4197, "title": "Sub", "parent": p410}
        )
        data["/vaults/4197/vaults.json"] = []
        data["/vaults/4197/uploads.json"] = []
        data["/vaults/4197/documents.json"] = [
            data["/vaults/410/documents.json"][0]
            | {"id": 4196, "title": "Deep new doc"}
        ]
        self.run_import()
        for title in ("New doc", "new.png", "Sub", "Deep new doc"):
            with self.subTest(title):
                self.assertWithIt(self.item(title), public)
        self.assertEqual(list(ops.trashed_roots(Item.objects.all())), [public])
        ops.purge_trash(now=timezone.now() + dt.timedelta(days=31))
        self.assertFalse(Item.objects.filter(title="Deep new doc").exists())


class MovesTest(ImportCase):
    """Moves in Basecamp are followed for changed recordings, with the new
    place's visibility (decided 2026-11-28), as Basecamp's change: at its
    time, without a person"""

    LATER = "2026-03-01T08:00:00.000Z"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def move(self, source, target, index=0, **changes):
        data = self.client_.data
        rec = data[source].pop(index)
        rec |= {"updated_at": self.LATER} | changes
        data.setdefault(target, []).append(rec)
        return rec

    def assertMoved(self, item):
        event = Event.objects.filter(item=item, action=Action.MOVED).get()
        self.assertEqual(
            (event.actor, event.created_at, event.data["imported"]),
            (None, at("2026-03-01T08:00:00+00:00"), "basecamp"),
        )
        self.client.force_login(self.ada)
        self.assertEqual(self.client.get(item.get_absolute_url()).status_code, 200)

    def test_a_todo_into_an_internal_list(self):
        self.move(
            "/todolists/301/todos.json",
            "/todolists/302/todos.json",
            visible_to_clients=False,
        )
        self.run_import()
        food = self.item("Buy giraffe food")
        self.assertEqual(food.parent, self.item("Budget"))
        self.assertFalse(food.is_client_visible)
        self.assertMoved(food)
        self.assertEqual(visibility.check(), [])

    def test_a_todo_into_a_group(self):
        self.move("/todolists/301/todos.json", "/todolists/3014/todos.json")
        self.run_import()
        food = self.item("Buy giraffe food")
        self.assertEqual(
            (food.parent, food.todo.group.title), (self.item("Kitchen plan"), "Week 1")
        )
        self.assertMoved(food)

    def test_a_todo_turned_internal_in_a_visible_list(self):
        self.client_.data["/todolists/301/todos.json"][0] |= {
            "visible_to_clients": False,
            "updated_at": self.LATER,
        }
        self.run_import()
        food = self.item("Buy giraffe food")
        self.assertEqual(food.parent.title, "Kitchen plan (internal)")
        self.assertFalse(food.is_client_visible)

    def test_a_card_into_another_column(self):
        self.move(
            "/card_tables/lists/6001/cards.json", "/card_tables/lists/6002/cards.json"
        )
        self.run_import()
        card = self.item("New menu")
        self.assertEqual(card.todo.group.title, "Cooking")
        self.assertMoved(card)

    def test_a_doc_into_an_internal_folder(self):
        self.move(
            "/vaults/410/documents.json",
            "/vaults/420/documents.json",
            visible_to_clients=False,
        )
        self.run_import()
        doc = self.item("Public doc")
        self.assertEqual(doc.parent, self.item("Private"))
        self.assertFalse(doc.is_client_visible)
        self.assertMoved(doc)
        self.assertEqual(visibility.check(), [])

    def test_a_file_out_of_a_folder(self):
        self.move(
            "/vaults/420/uploads.json",
            "/vaults/400/uploads.json",
            visible_to_clients=False,
        )
        self.run_import()
        upload = self.item("salaries.png")
        self.assertIsNone(upload.parent)
        self.assertFalse(upload.is_client_visible)
        self.assertMoved(upload)

    def test_folders_nested_the_other_way_in_biwak(self):
        """Biwak moved "Mixed" into "Public", Basecamp "Public" into "Mixed":
        Basecamp wins, Biwak's move undone first, now (decided 2026-11-29 by
        the user, verification round 7: "A folder can't be moved into
        itself." aborted every later run)"""
        public, mixed = self.item("Public"), self.item("Mixed")
        ops.move_item(mixed, parent=public, actor=self.ada)
        self.move("/vaults/400/vaults.json", "/vaults/430/vaults.json")
        before = timezone.now()
        report = self.run_import()
        public.refresh_from_db()
        mixed.refresh_from_db()
        self.assertEqual((mixed.parent, public.parent), (None, mixed))
        self.assertEqual(report.unnested, ['Camp kitchen: "Mixed" out of "Public"'])
        self.assertIn(
            "Folders nested the other way in Basecamp, moved out again:\n"
            '  Camp kitchen: "Mixed" out of "Public"',
            report.as_text(),
        )
        undone = Event.objects.filter(item=mixed, action=Action.MOVED).latest("pk")
        self.assertEqual((undone.actor, undone.data["imported"]), (None, "basecamp"))
        self.assertGreaterEqual(undone.created_at, before)
        # Basecamp's own move follows it, now too: at Basecamp's older time
        # it sorted before the undoing (decided 2026-11-29 by the user,
        # verification round 8)
        moved = Event.objects.filter(item=public, action=Action.MOVED).get()
        self.assertEqual((moved.actor, moved.data["imported"]), (None, "basecamp"))
        self.assertGreaterEqual(moved.created_at, undone.created_at)
        self.assertEqual(visibility.check(), [])
        self.assertEqual(self.run_import().unnested, [])

    def test_folders_nested_the_other_way_get_basecamps_switch(self):
        """The folder moved out to the top gets Basecamp's switch, as one
        at the top has (found 2026-11-29 in verification round 8: Biwak's
        move had left it internal, with what it contains)"""
        public, mixed = self.item("Public"), self.item("Mixed")
        private = self.item("Private")
        self.assertTrue(mixed.visible_to_clients)
        ops.move_item(mixed, parent=public, actor=self.ada)
        self.move("/vaults/400/vaults.json", "/vaults/430/vaults.json")
        self.run_import()
        public.refresh_from_db()
        mixed.refresh_from_db()
        self.assertEqual((mixed.parent, public.parent), (None, mixed))
        self.assertTrue(mixed.is_client_visible)
        self.assertTrue(self.item("Public doc").is_client_visible)
        event = Event.objects.filter(
            item=mixed, action=Action.VISIBILITY_CHANGED
        ).latest("pk")
        self.assertEqual((event.actor, event.data["imported"]), (None, "basecamp"))
        self.assertEqual(visibility.check(), [])
        # One this run didn't read: as noted on its mapping
        importer = Importer(self.client_, actor=self.ada)
        self.assertEqual(
            [importer._basecamp_switch(mixed), importer._basecamp_switch(private)],
            [True, False],
        )

    def test_folders_nested_the_other_way_out_into_the_trash(self):
        """The folder moved out goes where Basecamp has it, into a folder in
        Biwak's trash: in the trash with it, as the other moves (found
        2026-11-29 in verification round 8: it stayed active)"""
        public, deeper, private = (
            self.item("Public"),
            self.item("Deeper"),
            self.item("Private"),
        )
        ops.move_item(deeper, parent=public, actor=self.ada)
        ops.trash(private, actor=self.ada)
        self.move("/vaults/400/vaults.json", "/vaults/421/vaults.json")
        self.run_import()
        deeper.refresh_from_db()
        public.refresh_from_db()
        private.refresh_from_db()
        self.assertEqual((deeper.parent, public.parent), (private, deeper))
        for item in (deeper, public, self.item("Public doc")):
            self.assertEqual(
                (item.status, item.trashed_at),
                (Status.TRASHED, private.trashed_at),
                item,
            )

    def add_box(self):
        """An internal folder "Box" in the visible "Mixed", imported into
        "Mixed (internal)" """
        data = self.client_.data
        mixed = {"id": 430, "type": "Vault", "title": "Mixed"}
        data["/vaults/430/vaults.json"].append(
            support.recording(
                431,
                "Vault",
                "Box",
                support.ADA,
                "2026-02-03T08:00:00.000Z",
                parent=mixed,
                visible=False,
                documents_count=0,
                uploads_count=0,
                vaults_count=0,
                position=431,
            )
        )
        for listing in ("vaults", "documents", "uploads"):
            data[f"/vaults/431/{listing}.json"] = []
        self.run_import()

    def test_folders_nested_the_other_way_out_of_one_staying(self):
        """The folder holding the target stays where it is (internal in a
        visible folder, without its twin): this run didn't read where it
        goes, so it goes where the moved folder is (verification round 8's
        risk: to the top)"""
        self.add_box()
        public, private, box = (
            self.item("Public"),
            self.item("Private"),
            self.item("Box"),
        )
        twin = self.item("Mixed (internal)")
        self.assertEqual(box.parent, twin)
        ops.move_item(public, parent=private, actor=self.ada)
        ops.move_item(box, parent=public, actor=self.ada)
        twin.delete()
        self.move("/vaults/400/vaults.json", "/vaults/431/vaults.json")
        self.run_import()
        public.refresh_from_db()
        box.refresh_from_db()
        self.assertEqual((box.parent, public.parent), (private, box))
        self.assertEqual(visibility.check(), [])
        # Not a place staff gave it: at its next change it goes home
        self.client_.data["/vaults/430/vaults.json"][0]["updated_at"] = self.LATER
        self.run_import()
        self.assertEqual(self.item("Box").parent, self.item("Mixed (internal)"))

    def box_moved_out(self):
        """Staff moved "Box" out of its twin into the visible "Mixed": it
        stays there, visible to clients"""
        self.add_box()
        box, mixed = self.item("Box"), self.item("Mixed")
        ops.move_item(box, parent=mixed, actor=self.ada)
        box.refresh_from_db()
        self.assertTrue(box.is_client_visible)
        return box

    def test_into_an_internal_folder_staying_where_it_is(self):
        """An internal folder staff moved into a visible one stays there
        (``_needs_twin()``), visible to clients: what is internal in
        Basecamp and moved into it, or created there, goes into the twin,
        as other internal items inside visible containers, in a dry run
        too (decided 2026-11-29 by the user, verification round 8: it went
        into the folder, visible to clients)"""
        box = self.box_moved_out()
        self.move(
            "/vaults/410/documents.json",
            "/vaults/431/documents.json",
            visible_to_clients=False,
        )
        self.client_.data["/vaults/431/documents.json"].append(
            support.recording(
                4311,
                "Document",
                "Boxed doc",
                support.ADA,
                self.LATER,
                parent={"id": 431, "type": "Vault", "title": "Box"},
                content="<div>In the box</div>",
                comments_count=0,
            )
        )
        dry = self.run_import(dry_run=True)
        self.assertEqual(
            (dry.counts["docs"]["created"], dry.counts["docs"]["updated"]), (1, 1)
        )
        report = self.run_import()
        twin = self.item("Mixed (internal)")
        self.assertEqual(
            (self.item("Public doc").parent, self.item("Boxed doc").parent),
            (twin, twin),
        )
        self.assertFalse(self.item("Public doc").is_client_visible)
        self.assertFalse(self.item("Boxed doc").is_client_visible)
        self.assertEqual(self.item("Box").parent, box.parent)
        self.assertMoved(self.item("Public doc"))
        self.assertEqual(
            report.internal,
            [
                "doc 4101 ('Public doc') into folder \"Mixed (internal)\"",
                "doc 4311 ('Boxed doc') into folder \"Mixed (internal)\"",
            ],
        )
        self.assertEqual(dry.internal, report.internal)
        self.assertEqual(visibility.check(), [])

    def test_into_a_deleted_twin_made_again(self):
        """What goes into an "(internal)" twin staff deleted goes into one
        made again (decided 2026-11-29 by the user, found among
        verification round 8's risks: nothing moved, the report said it
        went into the twin)"""
        self.box_moved_out()
        self.item("Mixed (internal)").delete()
        self.move(
            "/vaults/410/documents.json",
            "/vaults/431/documents.json",
            visible_to_clients=False,
        )
        self.client_.data["/vaults/431/documents.json"].append(
            support.recording(
                4311,
                "Document",
                "Boxed doc",
                support.ADA,
                self.LATER,
                parent={"id": 431, "type": "Vault", "title": "Box"},
                content="<div>In the box</div>",
                comments_count=0,
            )
        )
        dry = self.run_import(dry_run=True)
        report = self.run_import()
        twin = self.item("Mixed (internal)")
        self.assertEqual((twin.parent, twin.is_client_visible), (None, False))
        self.assertEqual(
            (self.item("Public doc").parent, self.item("Boxed doc").parent),
            (twin, twin),
        )
        self.assertFalse(self.item("Public doc").is_client_visible)
        self.assertEqual(
            report.internal,
            [
                "doc 4101 ('Public doc') into folder \"Mixed (internal)\"",
                "doc 4311 ('Boxed doc') into folder \"Mixed (internal)\"",
            ],
        )
        self.assertEqual(dry.internal, report.internal)
        for counted in (dry, report):
            self.assertEqual(counted.counts["internal folders"]["created"], 1)
        self.assertEqual(visibility.check(), [])
        # The next run finds it
        report = self.run_import()
        self.assertEqual(self.item("Mixed (internal)"), twin)
        self.assertEqual(report.internal, [])

    def test_a_todo_into_a_deleted_twin_made_again(self):
        """A list's twin and its groups the same"""
        self.client_.data["/todolists/3014/todos.json"][0] |= {
            "visible_to_clients": False,
            "updated_at": self.LATER,
        }
        self.run_import()
        twin = self.item("Kitchen plan (internal)")
        self.assertEqual(self.item("Peel potatoes").todo.group.title, "Week 1")
        twin.delete()
        self.client_.data["/todolists/3014/todos.json"].append(
            support.recording(
                3016,
                "Todo",
                "Boil potatoes",
                support.ADA,
                self.LATER,
                parent={"id": 3014, "type": "Todolist", "title": "Week 1"},
                content="Boil potatoes",
                description="",
                description_attachments=[],
                completed=False,
                starts_on=None,
                due_on=None,
                assignees=[],
                completion_subscribers=[],
                steps=[],
            )
        )
        dry = self.run_import(dry_run=True)
        report = self.run_import()
        boil = self.item("Boil potatoes")
        self.assertEqual(
            (boil.parent.title, boil.todo.group.title),
            ("Kitchen plan (internal)", "Week 1"),
        )
        self.assertFalse(boil.is_client_visible)
        self.assertEqual(
            report.internal,
            ["to-do 3016 ('Boil potatoes') into list \"Kitchen plan (internal)\""],
        )
        self.assertEqual(dry.internal, report.internal)
        self.assertEqual(visibility.check(), [])

    def new_todo(self, tid, title, parent):
        return support.recording(
            tid,
            "Todo",
            title,
            support.ADA,
            self.LATER,
            parent=parent,
            content=title,
            description="",
            description_attachments=[],
            completed=False,
            starts_on=None,
            due_on=None,
            assignees=[],
            completion_subscribers=[],
            steps=[],
            visible_to_clients=False,
        )

    def test_the_group_of_a_twin_made_again_in_an_earlier_run(self):
        """The twin made again for an ungrouped to-do, the group needed in
        a later run: made again then too (found 2026-11-29 in verification
        round 9: only twins made again in the same run got their groups)"""
        data = self.client_.data
        data["/todolists/3014/todos.json"][0] |= {
            "visible_to_clients": False,
            "updated_at": self.LATER,
        }
        self.run_import()
        self.item("Kitchen plan (internal)").delete()
        # Peel potatoes (deleted with the twin) shown to clients again in
        # Basecamp: nothing of Week 1 goes into the twin in the next run
        data["/todolists/3014/todos.json"][0] |= {
            "visible_to_clients": True,
            "updated_at": "2026-03-02T08:00:00.000Z",
        }
        kitchen = {"id": 301, "type": "Todolist", "title": "Kitchen plan"}
        data["/todolists/301/todos.json"].append(
            self.new_todo(3017, "Scrub the floor", kitchen)
        )
        self.run_import()
        twin = self.item("Kitchen plan (internal)")
        self.assertEqual(self.item("Scrub the floor").parent, twin)
        week = {"id": 3014, "type": "Todolist", "title": "Week 1"}
        data["/todolists/3014/todos.json"].append(
            self.new_todo(3016, "Boil potatoes", week)
        )
        self.run_import()
        boil = self.item("Boil potatoes")
        self.assertEqual((boil.parent, boil.todo.group.title), (twin, "Week 1"))
        # One staff deleted from the twin made again stays deleted
        boil.todo.group.delete()
        data["/todolists/3014/todos.json"].append(
            self.new_todo(3018, "Mash potatoes", week)
        )
        self.run_import()
        self.assertIsNone(self.item("Mash potatoes").todo.group)

    def test_a_twin_made_again_is_dated_now(self):
        """As the import's reaction to a change in Biwak: now, by nobody
        (found 2026-11-29 in verification round 9: at the container's
        creation in Basecamp, by the to-do's creator)"""
        self.client_.data["/todolists/3014/todos.json"][0] |= {
            "visible_to_clients": False,
            "updated_at": self.LATER,
        }
        self.run_import()
        self.item("Kitchen plan (internal)").delete()
        deleted = timezone.now()
        week = {"id": 3014, "type": "Todolist", "title": "Week 1"}
        self.client_.data["/todolists/3014/todos.json"].append(
            self.new_todo(3016, "Boil potatoes", week)
        )
        self.run_import()
        again = self.item("Kitchen plan (internal)")
        self.assertGreaterEqual(again.created_at, deleted)
        event = Event.objects.get(item=again, action=Action.CREATED)
        self.assertGreaterEqual(event.created_at, deleted)
        self.assertIsNone(event.actor)

    def test_a_twin_made_again_after_a_stop(self):
        """A run stopped before the twin made again was written makes it
        again in the next one as such: now, by nobody (found 2026-12-03
        among verification round 14's risks: the old mapping was deleted
        before the twin's transaction)"""
        self.client_.data["/todolists/3014/todos.json"][0] |= {
            "visible_to_clients": False,
            "updated_at": self.LATER,
        }
        self.run_import()
        self.item("Kitchen plan (internal)").delete()
        deleted = timezone.now()
        week = {"id": 3014, "type": "Todolist", "title": "Week 1"}
        self.client_.data["/todolists/3014/todos.json"].append(
            self.new_todo(3016, "Boil potatoes", week)
        )
        with stopped_at_twin() as stopped, self.assertRaises(ConnectionError):
            self.run_import()
        self.assertEqual(stopped, ["Todolist::Internal"])
        self.run_import()
        again = self.item("Kitchen plan (internal)")
        self.assertEqual(self.item("Boil potatoes").parent, again)
        event = Event.objects.get(item=again, action=Action.CREATED)
        self.assertGreaterEqual(event.created_at, deleted)
        self.assertIsNone(event.actor)

    def test_visible_into_an_internal_folder_staying_where_it_is(self):
        """What is visible in Basecamp goes into the folder all the same"""
        box = self.box_moved_out()
        self.move("/vaults/410/documents.json", "/vaults/431/documents.json")
        dry = self.run_import(dry_run=True)
        report = self.run_import()
        doc = self.item("Public doc")
        self.assertEqual(doc.parent, box)
        self.assertTrue(doc.is_client_visible)
        self.assertMoved(doc)
        self.assertEqual((dry.internal, report.internal), ([], []))
        self.assertEqual(visibility.check(), [])

    def test_not_for_unchanged_ones_nor_in_a_dry_run(self):
        food = self.item("Buy giraffe food")
        self.move("/todolists/301/todos.json", "/todolists/302/todos.json")
        self.run_import(dry_run=True)
        food.refresh_from_db()
        self.assertEqual(food.parent, self.item("Kitchen plan"))
        # Moved in Biwak, unchanged in Basecamp: stays
        self.client_.data["/todolists/302/todos.json"][-1]["updated_at"] = (
            "2026-01-09T08:00:00.000Z"
        )
        self.run_import()
        food.refresh_from_db()
        self.assertEqual(food.parent, self.item("Kitchen plan"))


class PlaceStaysTest(ImportCase):
    """A to-do's (card's) list, group or column is followed only where
    Basecamp's differs from what it had at the last run; else the place
    staff gave it stays, also with ``--full`` (decided 2026-12-22 by the
    user, verification round 39: one moved from a visible into an internal
    list went back, visible to clients, after any change in Basecamp)"""

    LATER = "2026-03-01T08:00:00.000Z"
    TODOS = "/todolists/301/todos.json"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def change(self, listing=TODOS, index=0, **changes):
        rec = self.client_.data[listing][index]
        rec |= {"updated_at": self.LATER} | changes
        return rec

    def move(self, title, todolist, group=None):
        """In Biwak, by staff"""
        item = self.item(title)
        ops.move_todo(item, todolist=todolist, group=group, actor=self.ada)
        return item

    def in_basecamp(self, source, target, index=0, **changes):
        self.change(source, index, **changes)
        data = self.client_.data
        data.setdefault(target, []).append(data[source].pop(index))

    def forget(self):
        """As rows from before the place was noted"""
        for mapped in ImportedObject.objects.filter(
            basecamp_type__in=["Todo", "Kanban::Card"]
        ):
            mapped.done = {}
            mapped.save()

    def assertIn_(self, item, parent, group=None, *, visible):
        item = Item.objects.get(pk=item.pk)
        self.assertEqual(
            (item.parent.title, getattr(item.todo.group, "title", None)),
            (parent, group),
        )
        self.assertEqual(item.is_client_visible, visible)
        self.assertEqual(visibility.check(), [])

    def test_moved_into_an_internal_list_in_biwak(self):
        food = self.move("Buy giraffe food", self.item("Budget"))
        self.change(title="Buy more giraffe food")
        self.run_import()
        food.refresh_from_db()
        self.assertEqual(food.title, "Buy more giraffe food")
        self.assertIn_(food, "Budget", visible=False)
        self.run_import(full=True)
        self.assertIn_(food, "Budget", visible=False)

    def test_moved_into_its_lists_twin_in_biwak(self):
        food = self.move("Buy giraffe food", self.item("Kitchen plan (internal)"))
        self.change()
        self.run_import()
        self.assertIn_(food, "Kitchen plan (internal)", visible=False)

    def test_moved_to_another_group_and_column_in_biwak(self):
        plan = self.item("Kitchen plan")
        food = self.move("Buy giraffe food", plan, Group.objects.get(title="Week 1"))
        potatoes = self.move("Peel potatoes", plan)
        cooking = Group.objects.get(title="Cooking")
        card = self.move("New menu", cooking.todolist.item, cooking)
        self.change()
        self.change("/todolists/3014/todos.json")
        self.change("/card_tables/lists/6001/cards.json")
        self.run_import()
        self.assertIn_(food, "Kitchen plan", "Week 1", visible=True)
        self.assertIn_(potatoes, "Kitchen plan", visible=True)
        self.assertIn_(card, "Planning board", "Cooking", visible=False)

    def test_moved_in_both(self):
        """Basecamp's own move is followed, then Biwak's later one stays"""
        food = self.move("Buy giraffe food", self.item("Budget"))
        before = timezone.now()
        self.in_basecamp(self.TODOS, "/todolists/3014/todos.json")
        self.run_import()
        self.assertIn_(food, "Kitchen plan", "Week 1", visible=True)
        event = Event.objects.filter(item=food, action=Action.MOVED).latest(
            "created_at", "pk"
        )
        self.assertEqual((event.actor, event.data["imported"]), (None, "basecamp"))
        self.assertGreaterEqual(event.created_at, before)
        self.move("Buy giraffe food", self.item("Budget"))
        self.run_import(full=True)
        self.assertIn_(food, "Budget", visible=False)

    def test_made_internal_in_basecamp(self):
        """Never left visible to clients, wherever staff put it"""
        other = ops.create_list(
            project=self.project, title="Shopping", creator=self.ada, visible=True
        )
        food = self.move("Buy giraffe food", other)
        self.change(visible_to_clients=False)
        dry = self.run_import(dry_run=True)
        report = self.run_import()
        self.assertEqual(
            report.internal,
            ["to-do 3011 ('Buy giraffe food') into list \"Kitchen plan (internal)\""],
        )
        self.assertEqual(dry.internal, report.internal)
        self.assertIn_(food, "Kitchen plan (internal)", visible=False)

    def test_internal_in_basecamp_shown_in_biwak(self):
        """Moved into a list clients see: back where Basecamp has it once it
        changes there, as what's internal in a container staff made visible"""
        rate = self.move("Raise the rate for Cleo", self.item("Kitchen plan"))
        secret = self.move("Negotiate the price", self.item("Kitchen plan"))
        self.change(index=1)
        self.change("/todolists/302/todos.json")
        self.run_import()
        self.assertIn_(rate, "Kitchen plan (internal)", visible=False)
        self.assertIn_(secret, "Budget", visible=False)

    def test_internal_moved_into_another_internal_list_in_biwak(self):
        """It stays; the report and a dry run don't name it, and a twin
        nothing goes into isn't made again"""
        rate = self.move("Raise the rate for Cleo", self.item("Budget"))
        self.item("Kitchen plan (internal)").delete()
        self.change(index=1)
        self.assertEqual(self.run_import(dry_run=True).internal, [])
        self.assertEqual(self.run_import().internal, [])
        self.assertIn_(rate, "Budget", visible=False)
        self.assertFalse(Item.objects.filter(title="Kitchen plan (internal)").exists())

    def test_made_visible_in_basecamp(self):
        """Out of the twin the import put it in into its list"""
        rate = self.item("Raise the rate for Cleo")
        self.change(index=1, visible_to_clients=True)
        self.run_import()
        self.assertIn_(rate, "Kitchen plan", visible=True)

    def test_made_visible_in_basecamp_moved_in_biwak(self):
        """Not out of another internal list staff put it in"""
        rate = self.move("Raise the rate for Cleo", self.item("Budget"))
        self.change(index=1, visible_to_clients=True)
        self.run_import()
        self.assertIn_(rate, "Budget", visible=False)

    def test_its_list_made_visible_in_basecamp(self):
        secret = self.item("Negotiate the price")
        self.change("/todosets/300/todolists.json", 0, visible_to_clients=True)
        self.change("/todolists/302/todos.json")
        dry = self.run_import(dry_run=True)
        report = self.run_import()
        self.assertEqual(len(report.internal), 1)
        self.assertEqual(dry.internal, report.internal)
        self.assertIn_(secret, "Budget (internal)", visible=False)

    def test_moved_in_biwak_before_places_were_noted(self):
        food = self.move("Buy giraffe food", self.item("Budget"))
        self.forget()
        # Moved in Basecamp too: it can't be told apart, once
        self.in_basecamp(self.TODOS, "/todolists/3014/todos.json")
        self.run_import()
        self.assertIn_(food, "Budget", visible=False)
        self.in_basecamp(
            "/todolists/3014/todos.json",
            self.TODOS,
            index=1,
            updated_at="2026-03-02T08:00:00.000Z",
        )
        self.run_import()
        self.assertIn_(food, "Kitchen plan", visible=True)

    def test_moved_in_basecamp_only_before_places_were_noted(self):
        food = self.item("Buy giraffe food")
        self.forget()
        self.in_basecamp(
            self.TODOS, "/todolists/302/todos.json", visible_to_clients=False
        )
        self.run_import()
        self.assertIn_(food, "Budget", visible=False)

    def test_a_run_stopped_after_the_move(self):
        """What Basecamp had is noted with the move: staff's move before
        the next run stays"""
        self.in_basecamp(self.TODOS, "/todolists/3014/todos.json")

        def fail(path):
            if path == "/recordings/3011/comments.json":
                raise ConnectionError("down")

        self.client_.on_request = fail
        with self.assertRaises(ConnectionError):
            self.run_import()
        self.client_.on_request = None
        food = self.item("Buy giraffe food")
        self.assertIn_(food, "Kitchen plan", "Week 1", visible=True)
        self.move("Buy giraffe food", self.item("Budget"))
        self.run_import()
        self.assertIn_(food, "Budget", visible=False)

    def test_a_first_run_stopped_after_creating_it(self):
        potatoes = self.client_.data["/todolists/3014/todos.json"]
        potatoes.append(
            potatoes[0] | {"id": 3016, "title": "Wash", "comments_count": 1}
        )

        def fail(path):
            if path == "/recordings/3016/comments.json":
                raise ConnectionError("down")

        self.client_.on_request = fail
        with self.assertRaises(ConnectionError):
            self.run_import()
        self.client_.on_request = None
        wash = self.move("Wash", self.item("Budget"))
        self.run_import()
        self.assertIn_(wash, "Budget", visible=False)

    def test_out_of_a_merged_list(self):
        """Merged in Biwak: its to-dos stay in the target, and where staff
        put them from there"""
        old = ops.create_list(
            project=self.project, title="Shopping", creator=self.ada, visible=True
        )
        ops.merge_list(self.item("Kitchen plan"), into=old, actor=self.ada)
        food = self.move("Buy giraffe food", self.item("Budget"))
        potatoes = self.item("Peel potatoes")
        self.change()
        self.change("/todolists/3014/todos.json")
        self.run_import()
        self.assertIn_(food, "Budget", visible=False)
        self.assertIn_(potatoes, "Shopping", "Week 1", visible=True)

    def test_its_group_moved_in_basecamp(self):
        """That moves what's in it, not what staff took out of it: a
        to-do's place in Basecamp is its group"""
        data = self.client_.data
        lists = data["/todosets/300/todolists.json"]
        lists.append(lists[1] | {"id": 304, "title": "Later", "position": 4})
        potatoes = self.move("Peel potatoes", self.item("Kitchen plan"))
        data["/todolists/304/groups.json"] = [
            data["/todolists/301/groups.json"].pop(0) | {"updated_at": self.LATER}
        ]
        self.change("/todolists/3014/todos.json")
        self.run_import()
        self.assertIn_(potatoes, "Kitchen plan", visible=True)


class FolderStaysTest(ImportCase):
    """The same for the folder of docs, files and folders (decided
    2026-12-22 by the user, verification round 39: a doc staff moved into an
    internal folder went back, visible to clients, after any change in
    Basecamp), whose top-level ones have a switch of their own"""

    LATER = "2026-03-01T08:00:00.000Z"
    LAST = "2026-03-02T08:00:00.000Z"
    TOP, PUBLIC, SUB, PRIVATE, DEEPER, MIXED = 400, 410, 411, 420, 421, 430

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        data = cls.client_.data
        public = {"id": 410, "type": "Vault", "title": "Public"}
        sub = {"id": 411, "type": "Vault", "title": "Sub"}
        data["/vaults/410/vaults.json"].append(
            data["/vaults/400/vaults.json"][0]
            | {"id": 411, "title": "Sub", "parent": public}
        )
        doc = data["/vaults/410/documents.json"][0]
        data["/vaults/411/documents.json"] = [
            doc | {"id": 4111, "title": "Sub doc", "parent": sub}
        ]
        for listing in ("vaults", "uploads"):
            data[f"/vaults/411/{listing}.json"] = []
        cls.import_once()

    def listing(self, vault, kind):
        return self.client_.data[f"/vaults/{vault}/{kind}.json"]

    def change(self, title, vault, kind="documents", **changes):
        """In Basecamp"""
        rec = next(r for r in self.listing(vault, kind) if r["title"] == title)
        rec |= {"updated_at": self.LATER} | changes
        return rec

    def in_basecamp(self, title, source, target, kind="documents", **changes):
        rec = self.change(title, source, kind, **changes)
        self.listing(source, kind).remove(rec)
        self.listing(target, kind).append(rec)

    def add(self, title, vault, **changes):
        """A new doc in Basecamp"""
        self.listing(vault, "documents").append(
            self.listing(self.MIXED, "documents")[0]
            | {"id": 4900 + len(title), "title": title}
            | changes
        )

    def move(self, title, folder):
        """In Biwak, by staff"""
        item = self.item(title)
        ops.move_item(item, parent=folder and self.item(folder), actor=self.ada)
        return item

    def show(self, title, *, visible=True):
        ops.set_visibility(self.item(title), visible=visible, actor=self.ada)

    def forget(self):
        """As rows from before the place was noted"""
        for mapped in ImportedObject.objects.filter(
            basecamp_type__in=["Vault", "Document", "Upload"]
        ):
            mapped.done.pop("place", None)
            mapped.save()

    def run_both(self, **kwargs):
        """The dry run says what the run does, writing nothing"""
        before = list(Item.objects.order_by("pk").values())
        dry = self.run_import(dry_run=True, **kwargs)
        self.assertEqual(list(Item.objects.order_by("pk").values()), before)
        report = self.run_import(**kwargs)
        self.assertEqual(dry.internal, report.internal)
        self.assertEqual(dry.shown_again, report.shown_again)
        self.assertEqual(visibility.check(), [])
        return report

    def assertIn_(self, title, parent, *, visible):
        item = self.item(title)
        self.assertEqual(
            (getattr(item.parent, "title", None), item.is_client_visible),
            (parent, visible),
            title,
        )

    def test_moved_into_an_internal_folder_in_biwak(self):
        for title in ("Public doc", "map.png", "Sub"):
            self.move(title, "Private")
        self.change("Public doc", self.PUBLIC, content="<div>New text</div>")
        self.change("map.png", self.PUBLIC, "uploads")
        self.change("Sub", self.PUBLIC, "vaults")
        self.change("Sub doc", self.SUB)
        for full in (False, True):
            report = self.run_both(full=full)
            self.assertEqual((report.internal, report.shown_again), ([], []))
            for title in ("Public doc", "map.png", "Sub"):
                self.assertIn_(title, "Private", visible=False)
            self.assertIn_("Sub doc", "Sub", visible=False)
        self.assertIn("New text", self.item("Public doc").doc.content)

    def test_moved_in_both(self):
        """Basecamp's own move is followed, named in the report where it
        shows again what staff put away; then Biwak's later one stays"""
        self.move("Public doc", "Private")
        self.move("Sub", "Private")
        self.in_basecamp("Public doc", self.PUBLIC, self.MIXED)
        self.in_basecamp("Sub", self.PUBLIC, self.MIXED, "vaults")
        report = self.run_both()
        self.assertEqual(report.shown_again, ["Camp kitchen: doc 4101 ('Public doc')"])
        self.assertIn_("Public doc", "Mixed", visible=True)
        self.assertIn_("Sub", "Mixed", visible=True)
        self.move("Public doc", "Private")
        self.move("Sub", "Private")
        self.run_both(full=True)
        self.assertIn_("Public doc", "Private", visible=False)
        self.assertIn_("Sub", "Private", visible=False)

    def test_from_the_top_into_an_internal_folder_in_biwak(self):
        """No switch there: Basecamp's isn't followed, nothing is shown"""
        self.move("Camp rules", "Private")
        self.move("Public", "Private")
        self.change("Camp rules", self.TOP)
        self.change("Public", self.TOP, "vaults")
        self.change("Public doc", self.PUBLIC)
        self.add("New", self.PUBLIC, visible_to_clients=True)
        self.add("New secret", self.PUBLIC)
        report = self.run_both()
        self.assertEqual((report.internal, report.shown_again), ([], []))
        self.assertIn_("Camp rules", "Private", visible=False)
        self.assertIn_("Public", "Private", visible=False)
        for title in ("Public doc", "New", "New secret"):
            self.assertIn_(title, "Public", visible=False)

    def test_out_to_the_top_in_biwak(self):
        """It's internal there, and Basecamp has no switch for it: it stays
        internal, or as staff switched it"""
        for title in ("Public doc", "map.png", "Sub"):
            self.move(title, None)
        self.change("Public doc", self.PUBLIC)
        self.change("map.png", self.PUBLIC, "uploads")
        self.change("Sub", self.PUBLIC, "vaults")
        self.change("Sub doc", self.SUB)
        report = self.run_both()
        self.assertEqual((report.internal, report.shown_again), ([], []))
        for title in ("Public doc", "map.png", "Sub"):
            self.assertIn_(title, None, visible=False)
        self.assertIn_("Sub doc", "Sub", visible=False)
        for title in ("Public doc", "map.png", "Sub"):
            self.show(title)
        self.run_both(full=True)
        for title in ("Public doc", "map.png", "Sub"):
            self.assertIn_(title, None, visible=True)

    def test_out_to_the_top_and_shown_in_biwak_internal_in_basecamp(self):
        for title in ("salaries.png", "Deeper", "Public doc"):
            self.move(title, None)
            self.show(title)
        self.change("salaries.png", self.PRIVATE, "uploads")
        self.change("Deeper", self.PRIVATE, "vaults")
        self.change("Public doc", self.PUBLIC, visible_to_clients=False)
        report = self.run_both()
        self.assertEqual(
            report.internal,
            ["doc 4101 ('Public doc') into folder \"Public (internal)\""],
        )
        self.assertIn_("salaries.png", "Private", visible=False)
        self.assertIn_("Deeper", "Private", visible=False)
        self.assertIn_("Deep doc", "Deeper", visible=False)
        self.assertIn_("Public doc", "Public (internal)", visible=False)

    def test_into_a_folder_and_back_to_the_top_in_biwak(self):
        """Where Basecamp has it: a doc gets Basecamp's switch at any change,
        which the report names; a folder only where Basecamp changed it"""
        for title in ("Camp rules", "Public"):
            self.move(title, "Private")
            self.move(title, None)
        self.change("Camp rules", self.TOP)
        self.change("Public", self.TOP, "vaults")
        report = self.run_both()
        self.assertEqual(report.shown_again, ["Camp kitchen: doc 4002 ('Camp rules')"])
        self.assertIn_("Camp rules", None, visible=True)
        self.assertIn_("Public", None, visible=False)

    def test_internal_in_basecamp_shown_by_a_move_in_biwak(self):
        for title in ("salaries.png", "Deeper", "Shopping list"):
            self.move(title, "Public")
        self.change("salaries.png", self.PRIVATE, "uploads")
        self.change("Deeper", self.PRIVATE, "vaults")
        self.change("Shopping list", self.TOP)
        self.run_both()
        self.assertIn_("salaries.png", "Private", visible=False)
        self.assertIn_("Deeper", "Private", visible=False)
        self.assertIn_("Deep doc", "Deeper", visible=False)
        self.assertIn_("Shopping list", None, visible=False)

    def test_an_internal_top_folder_shown_by_a_move_in_biwak(self):
        self.move("Private", "Public")
        self.assertIn_("salaries.png", "Private", visible=True)
        self.change("Private", self.TOP, "vaults")
        self.run_both()
        self.assertIn_("Private", None, visible=False)
        self.assertIn_("salaries.png", "Private", visible=False)

    def test_made_internal_in_basecamp_moved_in_biwak(self):
        self.move("Public doc", "Mixed")
        self.move("Camp rules", "Mixed")
        self.move("Sub", "Mixed")
        self.change("Public doc", self.PUBLIC, visible_to_clients=False)
        self.change("Camp rules", self.TOP, visible_to_clients=False)
        self.change("Sub", self.PUBLIC, "vaults", visible_to_clients=False)
        report = self.run_both()
        self.assertEqual(
            report.internal,
            [
                "folder 411 ('Sub') into folder \"Public (internal)\"",
                "doc 4101 ('Public doc') into folder \"Public (internal)\"",
            ],
        )
        self.assertIn_("Public doc", "Public (internal)", visible=False)
        self.assertIn_("Sub", "Public (internal)", visible=False)
        self.assertIn_("Camp rules", None, visible=False)

    def test_internal_moved_into_another_internal_folder_in_biwak(self):
        """It stays, isn't named, and no twin is made for it"""
        self.move("Internal in a public folder", "Private")
        self.item("Mixed (internal)").delete()
        self.change("Internal in a public folder", self.MIXED)
        self.assertEqual(self.run_both().internal, [])
        self.assertIn_("Internal in a public folder", "Private", visible=False)
        self.assertFalse(Item.objects.filter(title="Mixed (internal)").exists())

    def test_internal_in_an_internal_folder_shown_by_a_move_in_biwak(self):
        """The folder, unchanged in Basecamp, stays; what's internal and new
        or changed there goes into the twin"""
        self.move("Deeper", "Public")
        self.change("Deep doc", self.DEEPER)
        self.add("New secret", self.DEEPER)
        report = self.run_both()
        self.assertEqual(len(report.internal), 2)
        self.assertIn_("Deeper", "Public", visible=True)
        self.assertIn_("Deep doc", "Private (internal)", visible=False)
        self.assertIn_("New secret", "Private (internal)", visible=False)

    def test_made_visible_in_basecamp(self):
        """Out of the twin the import put it in, not out of another internal
        folder staff put it in"""
        title = "Internal in a public folder"
        self.change(title, self.MIXED, visible_to_clients=True)
        self.move("salaries.png", "Mixed (internal)")
        self.change("salaries.png", self.PRIVATE, "uploads", visible_to_clients=True)
        self.assertEqual(self.run_both().shown_again, [])
        self.assertIn_(title, "Mixed", visible=True)
        self.assertIn_("salaries.png", "Mixed (internal)", visible=False)
        self.change(title, self.MIXED, visible_to_clients=False, updated_at=self.LAST)
        self.run_both()
        self.move(title, "Private")
        self.change(
            title,
            self.MIXED,
            visible_to_clients=True,
            updated_at="2026-03-03T08:00:00.000Z",
        )
        self.assertEqual(self.run_both().shown_again, [])
        self.assertIn_(title, "Private", visible=False)

    def test_a_subfolder_made_visible_in_basecamp(self):
        """Out of the twin; what's internal in it, unchanged, into the twin:
        it went along, visible to clients"""
        self.change("Sub", self.PUBLIC, "vaults", visible_to_clients=False)
        self.add("Secret", self.SUB)
        self.run_both()
        self.assertIn_("Sub", "Public (internal)", visible=False)
        self.assertIn_("Secret", "Sub", visible=False)
        self.change(
            "Sub",
            self.PUBLIC,
            "vaults",
            visible_to_clients=True,
            updated_at=self.LAST,
        )
        report = self.run_both()
        self.assertIn_("Sub", "Public", visible=True)
        self.assertIn_("Sub doc", "Sub", visible=True)
        self.assertIn_("Secret", "Public (internal)", visible=False)
        self.assertEqual(len(report.internal), 1)

    def test_a_folder_put_away_in_biwak_moved_in_basecamp(self):
        """What's internal and was imported into it meanwhile doesn't become
        visible with it"""
        self.move("Sub", "Private")
        self.add("Secret", self.SUB)
        self.run_both()
        self.assertIn_("Secret", "Sub", visible=False)
        self.in_basecamp("Sub", self.PUBLIC, self.TOP, "vaults")
        self.run_both()
        self.assertIn_("Sub", None, visible=True)
        self.assertIn_("Sub doc", "Sub", visible=True)
        self.assertIn_("Secret", "Sub (internal)", visible=False)

    def test_moved_in_biwak_before_places_were_noted(self):
        self.move("Public doc", "Private")
        self.forget()
        # Moved in Basecamp too: it can't be told apart, once
        self.in_basecamp("Public doc", self.PUBLIC, self.MIXED)
        self.run_both()
        self.assertIn_("Public doc", "Private", visible=False)
        self.in_basecamp("Public doc", self.MIXED, self.PUBLIC, updated_at=self.LAST)
        self.run_both()
        self.assertIn_("Public doc", "Public", visible=True)

    def test_moved_in_basecamp_only_before_places_were_noted(self):
        self.forget()
        self.in_basecamp(
            "Public doc", self.PUBLIC, self.PRIVATE, visible_to_clients=False
        )
        self.run_both()
        self.assertIn_("Public doc", "Private", visible=False)

    def stopped(self, path):
        def fail(requested):
            if requested == path:
                raise ConnectionError("down")

        self.client_.on_request = fail
        with self.assertRaises(ConnectionError):
            self.run_import()
        self.client_.on_request = None

    def test_a_run_stopped_after_the_move(self):
        """What Basecamp had is noted with the move: staff's before the next
        run stays"""
        self.in_basecamp("Public doc", self.PUBLIC, self.MIXED, comments_count=1)
        self.in_basecamp("Sub", self.PUBLIC, self.TOP, "vaults")
        self.client_.data["/recordings/4101/comments.json"] = []
        self.stopped("/recordings/4101/comments.json")
        self.assertIn_("Public doc", "Mixed", visible=True)
        self.move("Public doc", "Private")
        self.run_both()
        self.assertIn_("Public doc", "Private", visible=False)

    def test_a_folder_a_stopped_run_moved_to_the_top(self):
        """With its switch, in one transaction"""
        self.in_basecamp("Sub", self.PUBLIC, self.TOP, "vaults")
        self.stopped("/vaults/411/vaults.json")
        self.assertIn_("Sub", None, visible=True)
        self.show("Sub", visible=False)
        self.run_both()
        self.assertIn_("Sub", None, visible=False)

    def test_nested_in_biwak_only(self):
        """Not undone without a move in Basecamp"""
        self.move("Mixed", "Public")
        self.change("Public", self.TOP, "vaults")
        self.change("Mixed", self.TOP, "vaults")
        self.assertEqual(self.run_both().unnested, [])
        self.assertIn_("Mixed", "Public", visible=True)
        self.assertIn_("Public", None, visible=True)

    def test_in_a_trashed_folder(self):
        """Moved there in Biwak, it stays in the trash with it"""
        self.move("Public doc", "Private")
        ops.trash(self.item("Private"), actor=self.ada)
        self.change("Public doc", self.PUBLIC)
        self.run_both()
        self.assertIn_("Public doc", "Private", visible=False)
        self.assertEqual(self.item("Public doc").status, Status.TRASHED)

    def test_at_the_top_of_another_project(self):
        """Moved there in Biwak out of its folder: it stays internal"""
        other = project_ops.create_project(name="Zoo", actor=self.ada)
        doc = self.move("Public doc", None)
        ops.move_to_project(doc, project=other, actor=self.ada)
        self.assertIn_("Public doc", None, visible=False)
        self.change("Public doc", self.PUBLIC)
        self.assertEqual(self.run_both().shown_again, [])
        self.assertIn_("Public doc", None, visible=False)
        # Not either for a move in Basecamp, which isn't made there
        self.in_basecamp("Public doc", self.PUBLIC, self.MIXED, updated_at=self.LAST)
        self.assertEqual(self.run_both().shown_again, [])
        self.assertIn_("Public doc", None, visible=False)


class MovedIntoTrashedTest(ImportCase):
    """Moved in Basecamp into a list or folder in Biwak's trash: in the
    trash with it, as new children are (found 2026-11-28 in verification
    round 3: it stayed active inside the trashed container)"""

    LATER = "2026-03-01T08:00:00.000Z"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def assertWithIt(self, item, container):
        item.refresh_from_db()
        container.refresh_from_db()
        self.assertEqual(item.parent, container)
        self.assertEqual(
            (item.status, item.trashed_at), (Status.TRASHED, container.trashed_at)
        )

    def test_a_todo_into_a_trashed_list(self):
        budget = self.item("Budget")
        ops.trash(budget, actor=self.ada)
        data = self.client_.data
        rec = data["/todolists/301/todos.json"].pop(1)
        data["/todolists/302/todos.json"].append(rec | {"updated_at": self.LATER})
        self.run_import()
        self.assertWithIt(self.item("Raise the rate for Cleo"), budget)
        ops.restore(budget, actor=self.ada)
        self.assertEqual(self.item("Raise the rate for Cleo").status, Status.ACTIVE)

    def test_a_doc_into_a_trashed_folder(self):
        private = self.item("Private")
        ops.trash(private, actor=self.ada)
        data = self.client_.data
        rec = data["/vaults/410/documents.json"].pop(0)
        data["/vaults/420/documents.json"].append(
            rec | {"updated_at": self.LATER, "visible_to_clients": False}
        )
        self.run_import()
        self.assertWithIt(self.item("Public doc"), private)


class MovedOutOfTrashedTest(ImportCase):
    """Moved in Basecamp out of a list or folder in Biwak's trash into an
    active one: Basecamp's later change wins, it is restored there, by
    nobody, unless somebody trashed it on its own in Biwak (decided
    2026-11-28 by the user, verification round 3: it stayed in the trash
    with the old container's ``trashed_at`` and was purged)"""

    LATER = "2026-03-01T08:00:00.000Z"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def move_todo(self):
        data = self.client_.data
        rec = data["/todolists/301/todos.json"].pop(0)
        data["/todolists/302/todos.json"].append(rec | {"updated_at": self.LATER})

    def test_a_todo_out_of_a_trashed_list(self):
        plan = self.item("Kitchen plan")
        ops.trash(plan, actor=self.ada)
        self.move_todo()
        self.run_import()
        food = self.item("Buy giraffe food")
        self.assertEqual(food.parent, self.item("Budget"))
        self.assertEqual((food.status, food.trashed_at), (Status.ACTIVE, None))
        event = Event.objects.filter(item=food, action=Action.RESTORED).get()
        self.assertEqual((event.actor, event.data["imported"]), (None, "basecamp"))
        self.assertEqual(visibility.check(), [])
        # The list's other to-dos stay in the trash with it
        plan.refresh_from_db()
        self.assertEqual(self.item("Peel potatoes").trashed_at, plan.trashed_at)

    def test_not_one_trashed_on_its_own(self):
        food = self.item("Buy giraffe food")
        ops.trash(food, actor=self.ada)
        food.refresh_from_db()
        own = food.trashed_at
        ops.trash(self.item("Kitchen plan"), actor=self.ada)
        self.move_todo()
        self.run_import()
        food.refresh_from_db()
        self.assertEqual(food.parent, self.item("Budget"))
        self.assertEqual((food.status, food.trashed_at), (Status.TRASHED, own))

    def test_into_another_trashed_list(self):
        ops.trash(self.item("Kitchen plan"), actor=self.ada)
        budget = self.item("Budget")
        ops.trash(budget, actor=self.ada)
        self.move_todo()
        self.run_import()
        food = self.item("Buy giraffe food")
        budget.refresh_from_db()
        self.assertEqual(
            (food.status, food.trashed_at), (Status.TRASHED, budget.trashed_at)
        )
        ops.restore(budget, actor=self.ada)
        self.assertEqual(self.item("Buy giraffe food").status, Status.ACTIVE)

    def test_a_doc_out_of_a_trashed_folder(self):
        ops.trash(self.item("Public"), actor=self.ada)
        data = self.client_.data
        rec = data["/vaults/410/documents.json"].pop(0)
        data["/vaults/420/documents.json"].append(
            rec | {"updated_at": self.LATER, "visible_to_clients": False}
        )
        self.run_import()
        doc = self.item("Public doc")
        self.assertEqual(doc.parent, self.item("Private"))
        self.assertEqual((doc.status, doc.trashed_at), (Status.ACTIVE, None))
        self.assertEqual(visibility.check(), [])


class MovedOrLockedInBiwakTest(ImportCase):
    """Basecamp wins also over what was moved to another project or made
    read-only in Biwak: the import follows the item and writes on it,
    without crashing or skipping (decided 2026-11-28 by the user,
    verification round 2). Moves across projects aren't made by the import:
    the item stays in its Biwak project."""

    LATER = "2026-03-01T08:00:00.000Z"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()
        cls.camp = Project.objects.get(name="Camp kitchen")
        cls.other = project_ops.create_project(name="Zoo", actor=cls.ada)

    def dry_then_run(self, item):
        """The dry run names what goes into an "(internal)" twin as the run
        does, writing nothing (found 2026-11-29 in verification round 7:
        it named nothing moved there where it is)"""
        parent = item.parent_id
        dry = self.run_import(dry_run=True)
        item.refresh_from_db()
        self.assertEqual(item.parent_id, parent)
        report = self.run_import()
        self.assertNotEqual(report.internal, [])
        self.assertEqual(dry.internal, report.internal)
        return report

    def test_a_todo_moved_to_another_project_and_changed_in_basecamp(self):
        food = self.item("Buy giraffe food")
        target = ops.create_list(project=self.other, title="Zoo list", creator=self.ada)
        ops.move_todos_to([food], todolist=target, actor=self.ada)
        rec = self.client_.data["/todolists/301/todos.json"][0]
        rec |= {"updated_at": self.LATER, "title": "Buy zebra food"}
        self.run_import()
        food.refresh_from_db()
        self.assertEqual((food.title, food.parent), ("Buy zebra food", target))
        self.assertEqual(food.project, self.other)
        # Moved in Basecamp too: it stays all the same
        self.client_.data["/todolists/302/todos.json"].append(
            self.client_.data["/todolists/301/todos.json"].pop(0)
            | {"updated_at": "2026-03-02T08:00:00.000Z"}
        )
        self.run_import()
        food.refresh_from_db()
        self.assertEqual(food.parent, target)
        self.assertEqual(visibility.check(), [])

    def test_new_todos_of_a_list_moved_to_another_project(self):
        plan = self.item("Kitchen plan")
        ops.move_to_project(plan, project=self.other, actor=self.ada)
        todos = self.client_.data["/todolists/301/todos.json"]
        todos.append(todos[0] | {"id": 3099, "title": "Wash the pots"})
        self.run_import()
        self.assertEqual(self.item("Wash the pots").project, self.other)
        self.assertEqual(visibility.check(), [])

    def test_new_children_of_a_folder_moved_to_another_project(self):
        public = self.item("Public")
        ops.move_to_project(public, project=self.other, actor=self.ada)
        data = self.client_.data
        p410 = {"id": 410, "type": "Vault", "title": "Public"}
        data["/vaults/410/documents.json"].append(
            data["/vaults/410/documents.json"][0] | {"id": 4199, "title": "New doc"}
        )
        data["/vaults/410/uploads.json"].append(
            data["/vaults/410/uploads.json"][0]
            | {"id": 4198, "title": "new.png", "filename": "new.png"}
        )
        data["/vaults/410/vaults.json"].append(
            data["/vaults/400/vaults.json"][0]
            | {"id": 4197, "title": "Sub", "parent": p410}
        )
        for path in ("vaults", "documents", "uploads"):
            data[f"/vaults/4197/{path}.json"] = []
        self.run_import()
        for title in ("New doc", "new.png", "Sub"):
            with self.subTest(title):
                item = self.item(title)
                self.assertEqual((item.project, item.parent), (self.other, public))
        self.assertEqual(visibility.check(), [])

    def test_a_doc_of_a_folder_moved_away_moved_in_basecamp(self):
        """Into a folder of the run's project: it stays in its project; into
        an internal one, in its folder's "(internal)" twin there (found
        2026-11-29 in the risks checked again: it stayed visible to
        clients)"""
        public = self.item("Public")
        ops.move_to_project(public, project=self.other, actor=self.ada)
        data = self.client_.data
        data["/vaults/430/documents.json"].append(
            data["/vaults/410/documents.json"].pop(0)
            | {
                "updated_at": self.LATER,
                "parent": {"id": 430, "type": "Vault", "title": "Mixed"},
            }
        )
        self.run_import()
        doc = self.item("Public doc")
        self.assertEqual((doc.project, doc.parent), (self.other, public))
        self.assertTrue(doc.is_client_visible)
        rec = data["/vaults/430/documents.json"].pop()
        data["/vaults/420/documents.json"].append(
            rec
            | {
                "updated_at": "2026-03-02T08:00:00.000Z",
                "visible_to_clients": False,
                "parent": {"id": 420, "type": "Vault", "title": "Private"},
            }
        )
        report = self.dry_then_run(doc)
        doc.refresh_from_db()
        self.assertEqual(
            (doc.parent.title, doc.project, doc.is_client_visible),
            ("Public (internal)", self.other, False),
        )
        self.assertIn(
            "doc 4101 ('Public doc') into folder \"Public (internal)\"",
            report.as_text(),
        )
        self.assertEqual(visibility.check(), [])

    def test_a_doc_of_a_folder_moved_away_moved_to_the_top_internal(self):
        """To the top level, internal: the same, in its folder's
        "(internal)" twin where it is (found 2026-11-29 in verification
        round 6: it stayed visible to clients)"""
        public = self.item("Public")
        ops.move_to_project(public, project=self.other, actor=self.ada)
        data = self.client_.data
        data["/vaults/400/documents.json"].append(
            data["/vaults/410/documents.json"].pop(0)
            | {
                "updated_at": self.LATER,
                "visible_to_clients": False,
                "parent": {"id": 400, "type": "Vault", "title": "Docs & Files"},
            }
        )
        report = self.dry_then_run(self.item("Public doc"))
        doc = self.item("Public doc")
        self.assertEqual(
            (doc.parent.title, doc.project, doc.is_client_visible),
            ("Public (internal)", self.other, False),
        )
        self.assertIn(
            "doc 4101 ('Public doc') into folder \"Public (internal)\"",
            report.as_text(),
        )
        self.assertEqual(visibility.check(), [])

    def test_a_todo_of_a_list_moved_away_moved_into_an_internal_one(self):
        """The same for to-dos (found 2026-11-29 in the risks checked
        again)"""
        plan = self.item("Kitchen plan")
        ops.move_to_project(plan, project=self.other, actor=self.ada)
        food = self.item("Buy giraffe food")
        self.assertTrue(food.is_client_visible)
        data = self.client_.data
        data["/todolists/302/todos.json"].append(
            data["/todolists/301/todos.json"].pop(0)
            | {
                "parent": {"id": 302, "type": "Todolist", "title": "Budget"},
                "visible_to_clients": False,
                "updated_at": self.LATER,
            }
        )
        self.dry_then_run(food)
        food.refresh_from_db()
        self.assertEqual(
            (food.parent.title, food.project, food.is_client_visible),
            ("Kitchen plan (internal)", self.other, False),
        )
        self.assertEqual(visibility.check(), [])

    def test_a_todo_moved_away_made_internal_in_basecamp(self):
        """Into the "(internal)" twin in its project, made there (decided
        2026-11-28 by the user: it stayed visible to clients)"""
        food = self.item("Buy giraffe food")
        target = ops.create_list(project=self.other, title="Zoo list", creator=self.ada)
        ops.set_visibility(target, visible=True, actor=self.ada)
        ops.move_todos_to([food], todolist=target, actor=self.ada)
        rec = self.client_.data["/todolists/301/todos.json"][0]
        rec |= {"updated_at": self.LATER, "visible_to_clients": False}
        self.run_import()
        food.refresh_from_db()
        twin = food.parent
        self.assertEqual(
            (twin.title, twin.project, twin.is_client_visible),
            ("Kitchen plan (internal)", self.other, False),
        )
        self.assertFalse(food.is_client_visible)
        # The twin in the run's project stays where it is
        home = Item.objects.get(title="Kitchen plan (internal)", project=self.camp)
        self.assertEqual(home.children.get().title, "Raise the rate for Cleo")
        # Found there again; renamed with its original
        self.client_.data["/todosets/300/todolists.json"][1] |= {
            "title": "Kitchen",
            "updated_at": self.LATER,
        }
        rec["updated_at"] = "2026-03-02T08:00:00.000Z"
        self.run_import()
        self.assertEqual(
            set(
                Item.objects.filter(title="Kitchen (internal)").values_list(
                    "project__name", flat=True
                )
            ),
            {"Camp kitchen", "Zoo"},
        )
        self.assertEqual(visibility.check(), [])

    def test_a_doc_of_a_folder_moved_away_made_internal_in_basecamp(self):
        public = self.item("Public")
        ops.move_to_project(public, project=self.other, actor=self.ada)
        self.client_.data["/vaults/410/documents.json"][0] |= {
            "updated_at": self.LATER,
            "visible_to_clients": False,
        }
        self.run_import()
        doc = self.item("Public doc")
        self.assertEqual(
            (doc.parent.title, doc.project, doc.is_client_visible),
            ("Public (internal)", self.other, False),
        )
        # It follows its original there
        ops.trash(public, actor=self.ada)
        self.assertEqual(self.item("Public (internal)").status, Status.TRASHED)

    def test_new_internal_docs_of_a_folder_moved_away(self):
        """Not into the twin in the run's project"""
        mixed = self.item("Mixed")
        ops.move_to_project(mixed, project=self.other, actor=self.ada)
        docs = self.client_.data["/vaults/430/documents.json"]
        docs.append(docs[0] | {"id": 4399, "title": "Secret doc"})
        self.run_import()
        doc = self.item("Secret doc")
        self.assertEqual(
            (doc.parent.title, doc.project), ("Mixed (internal)", self.other)
        )
        self.assertEqual(
            self.item("Internal in a public folder").parent.project, self.camp
        )

    def test_a_read_only_doc_changed_in_basecamp(self):
        from biwak.files import operations as file_ops

        doc = self.item("Public doc")
        file_ops.set_read_only(doc, read_only=True, actor=self.ada)
        self.client_.data["/vaults/410/documents.json"][0] |= {
            "updated_at": self.LATER,
            "content": "<div>New text</div>",
        }
        self.run_import()
        doc.refresh_from_db()
        self.assertIn("New text", doc.doc.content)
        self.assertTrue(doc.doc.read_only)
        self.run_import(full=True)
        doc.refresh_from_db()
        self.assertTrue(doc.doc.read_only)


class DocCreatorTest(ImportCase):
    LATER = "2026-03-01T08:00:00.000Z"

    def test_a_doc_whose_creator_cant_write(self):
        """Found 2026-11-29 in verification round 4: ``live.merge()`` dropped
        the import's change as typing of somebody who lost access. The
        import's doc changes apply whoever the author is (decided
        2026-11-29 by the user)."""
        documents = self.client_.data["/vaults/400/documents.json"]
        documents[1]["creator"] = support.CLEO
        self.run_import()
        documents[1] |= {"updated_at": self.LATER, "content": "<div>New rules</div>"}
        self.run_import()
        doc = self.item("Camp rules")
        self.assertFalse(doc.creator.is_active)
        self.assertIn("New rules", doc.doc.content)


class PendingTypingTest(ImportCase):
    """Somebody's typing not saved yet when a later run updates the doc is
    saved first as theirs (decided 2026-11-29 by the user, found in
    verification round 5: it was saved as part of the import, the audit
    log naming the import, at Basecamp's time, mentions never told)"""

    LATER = "2026-03-01T08:00:00.000Z"

    def test_saved_as_the_typists_first(self):
        self.run_import()
        item = self.item("Public doc")
        dora = person("Dora")
        Membership.objects.create(project=self.project, user=dora)
        live.prepare(item.pk)
        live.append(
            item.pk,
            ytext.edit(
                live.load(item.pk),
                f"{item.doc.content}\n\nAsk [@Dora Example](person:{dora.pk})",
            ),
            self.ada,
        )
        documents = self.client_.data["/vaults/410/documents.json"]
        documents[0] |= {"updated_at": self.LATER, "content": "<div>Basecamp's</div>"}
        set_user_name(IMPORT_USER_NAME)
        self.addCleanup(set_user_name, "manage.py test")
        LoggedAction.objects.all().delete()
        before = timezone.now()
        with self.captureOnCommitCallbacks(execute=True):
            self.run_import()
        item.doc.refresh_from_db()
        self.assertIn("Basecamp's", item.doc.content)
        # Hers, now; the import's in the doc's creator's name (Ada too)
        typed = Event.objects.filter(
            item=item, action=Action.EDITED, actor=self.ada
        ).exclude(data__has_key="imported")
        self.assertEqual(len(typed), 1)
        self.assertGreaterEqual(typed[0].created_at, before)
        # Her mention counted (it subscribed Dora) and told her; the
        # import's text removing it changes nothing (decided 2026-12-17 by
        # the user, review of the notification code)
        self.assertTrue(Subscription.objects.filter(user=dora, item=item).exists())
        self.assertTrue(
            Notification.objects.filter(user=dora, event__item=item).exists()
        )
        self.assertIn(
            f"user-{self.ada.pk}-Ada",
            set(
                LoggedAction.objects.filter(table_name="items_doc").values_list(
                    "user_name", flat=True
                )
            ),
        )


class PendingTypingInsideTest(ImportCase):
    """Somebody's typing not saved yet in a doc inside a folder the import
    switches or moves is saved first as theirs, now, too (found 2026-11-29
    in verification round 6: saved as the import's change, at Basecamp's
    time, its mentions never told)"""

    LATER = "2026-03-01T08:00:00.000Z"

    def type_in_public_doc(self):
        self.run_import()
        item = self.item("Public doc")
        dora = person("Dora")
        Membership.objects.create(project=self.project, user=dora)
        live.prepare(item.pk)
        live.append(
            item.pk,
            ytext.edit(
                live.load(item.pk),
                f"{item.doc.content}\n\nAsk [@Dora Example](person:{dora.pk})",
            ),
            self.ada,
        )
        set_user_name(IMPORT_USER_NAME)
        self.addCleanup(set_user_name, "manage.py test")
        return item, dora

    def assertSavedAsHers(self, item, dora, before):
        (typed,) = Event.objects.filter(item=item, action=Action.EDITED, actor=self.ada)
        self.assertEqual(
            (typed.created_at >= before, "imported" in typed.data), (True, False)
        )
        self.assertTrue(
            Notification.objects.filter(user=dora, event__item=item).exists()
        )

    def test_folder_switched_in_basecamp(self):
        item, dora = self.type_in_public_doc()
        self.client_.data["/vaults/400/vaults.json"][0] |= {
            "updated_at": self.LATER,
            "visible_to_clients": False,
        }
        before = timezone.now()
        with self.captureOnCommitCallbacks(execute=True):
            self.run_import()
        self.assertFalse(self.item("Public").is_client_visible)
        self.assertSavedAsHers(item, dora, before)

    def test_folder_moved_in_basecamp(self):
        item, dora = self.type_in_public_doc()
        data = self.client_.data
        data["/vaults/420/vaults.json"].append(
            data["/vaults/400/vaults.json"].pop(0)
            | {
                "updated_at": self.LATER,
                "parent": {"id": 420, "type": "Vault", "title": "Private"},
            }
        )
        before = timezone.now()
        with self.captureOnCommitCallbacks(execute=True):
            self.run_import()
        self.assertEqual(self.item("Public").parent, self.item("Private"))
        self.assertSavedAsHers(item, dora, before)


class NewAttachmentsTest(ImportCase):
    """Files new in a text changed in Basecamp are linked to its item, so
    the cleanup of unlinked attachments leaves them (found 2026-11-28)"""

    def change(self, rec, field, eid):
        entry = support.file_entry(eid, f"new-{eid}.png")
        self.client_.files[entry["download_url"]] = support.PNG + str(eid).encode()
        rec |= {
            field: f"<div>New.{support.image(entry)}</div>",
            f"{field}_attachments": [entry],
            "updated_at": "2026-03-01T08:00:00.000Z",
        }

    def test_todos_messages_forwards_and_files(self):
        self.run_import()
        data = self.client_.data
        self.change(data["/todolists/302/todos.json"][0], "description", 7101)
        self.change(data["/message_boards/200/messages.json"][1], "content", 7102)
        forward = data[f"/buckets/{support.PROJECT}/inboxes/900/forwards.json"][0]
        self.change(forward, "content", 7103)
        self.change(data["/vaults/410/uploads.json"][0], "description", 7104)
        self.run_import()
        for eid, title in [
            (7101, "Negotiate the price"),
            (7102, "We have a camp"),
            (7103, "Delivery on Monday"),
            (7104, "map.png"),
        ]:
            with self.subTest(title):
                attachment = Attachment.objects.get(name=f"new-{eid}.png")
                self.assertEqual(attachment.item, self.item(title))

    def test_lists_descriptions(self):
        # The pages offer no files there, Basecamp's lists have them
        self.client_.data["/todosets/300/todolists.json"][0] |= {
            "description": "<div>Old.</div>"
        }
        self.run_import()
        self.change(
            self.client_.data["/todosets/300/todolists.json"][0], "description", 7105
        )
        self.run_import()
        attachment = Attachment.objects.get(name="new-7105.png")
        self.assertEqual(attachment.item, self.item("Budget"))

    def test_deleted_meanwhile(self):
        """The file's row deleted by the nightly ``delete_unused()`` after
        the run found it: downloaded again (found 2026-12-03 among
        verification round 14's risks: the text kept a deleted row's
        key). The row is read again ``FOR KEY SHARE``, which the job
        skips."""
        self.run_import()
        rec = self.client_.data["/todolists/302/todos.json"][0]
        rec |= {
            "title": "Negotiate the price again",
            "updated_at": "2026-03-01T08:00:00.000Z",
        }
        original, deleted = Importer._own_attachment, []

        def own_attachment(importer, known, text):
            if not deleted:
                deleted.append(known.key)
                Attachment.objects.filter(pk=known.pk).delete()
            return original(importer, known, text)

        with mock.patch.object(Importer, "_own_attachment", own_attachment):
            self.run_import()
        todo = self.item("Negotiate the price again")
        # (The deleted row is back: the test deleted it inside the run's
        # transaction, rolled back)
        row = Attachment.objects.exclude(key=deleted[0]).get(item=todo)
        self.assertIn(f"attachment:{row.key}", todo.todo.notes)
        self.assertNotIn(deleted[0], todo.todo.notes)
        url = f"{support.BASE}/blobs/7001/download/menu.png"
        self.assertEqual(self.client_.downloads.count(url), 2)


class SharedAttachmentTest(ImportCase):
    """The same Basecamp file in texts of several items (found 2026-11-28 in
    verification round 1: one row, another item's, shown as a plain
    "attachment"): a row per item, sharing the stored file"""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        logo = support.file_entry(7001, "menu.png")
        message = cls.client_.data["/message_boards/200/messages.json"][1]
        message |= {
            "content": f"<div>The menu.{support.image(logo)}</div>",
            "content_attachments": [logo],
        }
        comment = cls.client_.data["/recordings/2001/comments.json"][0]
        comment |= {
            "content": f"<div>Again.{support.image(logo)}</div>",
            "content_attachments": [logo],
        }
        cls.import_once()

    def rows(self, title):
        item = self.item(title)
        return item, list(Attachment.objects.filter(item=item))

    def test_each_item_its_own(self):
        todo, (in_todo,) = self.rows("Negotiate the price")
        message, (in_message,) = self.rows("We have a camp")
        self.assertNotEqual(in_todo.key, in_message.key)
        self.assertEqual(in_todo.file.name, in_message.file.name)
        url = f"{support.BASE}/blobs/7001/download/menu.png"
        self.assertEqual(self.client_.downloads.count(url), 1)
        for item, row, text in [
            (todo, in_todo, todo.todo.notes),
            (message, in_message, message.message.content),
            (
                message,
                in_message,
                Comment.objects.get(content__contains="Again").content,
            ),
        ]:
            with self.subTest(item.title):
                self.assertIn(f"attachment:{row.key}", text)
                # Not the plain "attachment" of another item's
                self.assertIn("wb-attachment-image", render_markdown(text, item))

    def test_a_later_run_makes_no_more(self):
        self.run_import(full=True)
        self.assertEqual(Attachment.objects.filter(name="menu.png").count(), 2)

    def test_the_file_stays_with_the_other_row(self):
        _todo, (in_todo,) = self.rows("Negotiate the price")
        _message, (in_message,) = self.rows("We have a camp")
        with self.captureOnCommitCallbacks(execute=True):
            in_message.delete()
        self.assertTrue(in_todo.file.storage.exists(in_todo.file.name))

    def test_an_item_moved_to_another_project(self):
        """The row in the item's project (found 2026-11-28 in the
        verification's risks: in the old one)"""
        zoo = project_ops.create_project(name="Zoo", actor=self.ada)
        target = ops.create_list(project=zoo, title="Zoo list", creator=self.ada)
        food = self.item("Buy giraffe food")
        ops.move_todos_to([food], todolist=target, actor=self.ada)
        logo = support.file_entry(7001, "menu.png")
        self.client_.data["/todolists/301/todos.json"][0] |= {
            "updated_at": "2026-03-01T08:00:00.000Z",
            "description": f"<div>Same file.{support.image(logo)}</div>",
            "description_attachments": [logo],
        }
        self.run_import()
        _food, (row,) = self.rows("Buy giraffe food")
        self.assertEqual(row.project, zoo)


class EmptyCommentTest(ImportCase):
    """A comment without text in Basecamp is imported with a placeholder
    (Biwak's comments can't be blank; found 2026-11-29 in an import, it
    aborted the run)"""

    def test_a_placeholder(self):
        for pk, content in [(8003, ""), (8004, "<div><br></div>"), (8005, None)]:
            self.client_.data["/recordings/3011/comments.json"].append(
                support.recording(
                    pk,
                    "Comment",
                    "Re: x",
                    support.ADA,
                    "2026-01-12T08:00:00.000Z",
                    content=content,
                    content_attachments=[],
                )
            )
        self.client_.data["/todolists/301/todos.json"][0]["comments_count"] = 5
        self.run_import()
        self.assertEqual(
            list(
                Comment.objects.filter(item__title="Buy giraffe food").values_list(
                    "content", flat=True
                )[2:]
            ),
            ["(empty comment)"] * 3,
        )


class CachedCommentsTest(ImportCase):
    """A recording's listing may be fresher than its comments' cached answer
    (``--answers-max-age``): a comment added in between was missed while the
    fresh count was stored (found 2026-11-28 in verification round 1)"""

    COMMENTS = "/recordings/3011/comments.json"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def setUp(self):
        super().setUp()
        # The cache's answer, fetched before the third comment
        self.cached = self.client_.data[self.COMMENTS]
        self.fetched = at("2026-03-01T08:00:00+00:00")
        third = dict(self.cached[0], id=8003, content="<div>And Monday.</div>")
        third["created_at"] = third["updated_at"] = "2026-03-01T09:00:00.000Z"
        self.client_.data[self.COMMENTS] = [*self.cached, third]
        self.fresh = []
        paginate = self.client_.paginate

        def cached_paginate(path, *, newer_than=None, **params):
            if path == self.COMMENTS:
                self.fresh.append(newer_than)
                if newer_than is None or newer_than <= self.fetched:
                    return iter(self.cached)
            return paginate(path, newer_than=newer_than, **params)

        self.client_.paginate = cached_paginate

    def food(self, **changes):
        self.client_.data["/todolists/301/todos.json"][0] |= {
            "comments_count": 3,
            **changes,
        }

    def comments(self):
        return Comment.objects.filter(item=self.item("Buy giraffe food")).count()

    def test_changed_after_the_cached_answer(self):
        self.food(updated_at="2026-03-01T09:00:00.000Z")
        self.run_import()
        self.assertEqual(self.comments(), 3)
        self.assertEqual(len(self.fresh), 1)

    def test_more_comments_than_the_cached_answer(self):
        """Only the count says so: read again"""
        self.food()
        self.run_import()
        self.assertEqual(self.comments(), 3)
        self.assertEqual(len(self.fresh), 2)

    def test_a_fresh_cached_answer_is_used(self):
        self.food(updated_at="2026-02-28T09:00:00.000Z", comments_count=2)
        self.run_import()
        self.assertEqual(self.comments(), 2)
        self.assertEqual(len(self.fresh), 1)


class FreshListingsTest(ImportCase):
    def test_listings_which_decide_trashing(self):
        """Never from the hour's answer cache (decided 2026-11-29 by the
        user, verification round 4: another person's run, or one with
        ``--no-cache``, meanwhile trashed and restored again)"""
        self.run_import()
        self.client_.data["/questionnaires/500/questions.json"].pop(0)
        self.client_.data["/todolists/301/groups.json"].pop(0)
        self.client_.fresh.clear()
        self.run_import()
        trashed = {
            f"/projects/recordings.json?bucket={support.PROJECT}&status=trashed"
            f"&type={bc_type.replace(':', '%3A')}"
            for bc_type in importer_module.TRASHED
        }
        self.assertLessEqual(
            trashed
            | {
                "/questionnaires/500/questions.json",
                "/questionnaires/500/questions.json?status=archived",
                f"/buckets/{support.PROJECT}/inboxes/900/forwards.json",
                "/todolists/301/groups.json",
                "/todolists/301/groups.json?status=archived",
            },
            set(self.client_.fresh),
        )


class UnchangedTest(ImportCase):
    """A later run skips recordings whose ``updated_at`` and comment count
    are as stored: no update, no requests for comments and subscribers"""

    def run_import(self, **kwargs):
        start = len(self.client_.requests)
        importer = Importer(self.client_, actor=self.ada, **kwargs)
        self.report = importer.run(support.PROJECT)
        return [path for path, _params in self.client_.requests[start:]]

    def following(self, paths):
        """The requests for comments and subscribers"""
        return sorted(
            p
            for p in paths
            if p.endswith(("/comments.json", "/replies.json", "/subscription.json"))
        )

    def test_a_later_run_saves_the_requests(self):
        first = self.run_import()
        self.assertGreater(len(self.following(first)), 20)
        second = self.run_import()
        self.assertEqual(self.following(second), [])
        # Everything else is read as before (containers' children too), but
        # the profile images of Bob and Cleo, which were imported
        self.assertEqual(len(second), len(first) - len(self.following(first)) - 2)
        self.assertEqual(self.report.counts["to-dos"]["unchanged"], 6)
        self.assertEqual(self.report.counts["messages"]["unchanged"], 2)
        self.assertEqual(self.report.counts["comments"], {})
        self.assertIn("to-dos: 0 new, 0 updated, 6 unchanged", self.report.as_text())

    def test_full_reads_everything(self):
        first = self.run_import()
        again = self.run_import(full=True)
        self.assertEqual(self.following(again), self.following(first))
        self.assertEqual(self.report.counts["to-dos"]["updated"], 6)
        self.assertNotIn("unchanged", self.report.as_text())

    def test_a_changed_recording_is_read(self):
        self.run_import()
        data = self.client_.data
        message = data["/message_boards/200/messages.json"][1]
        message["subject"] = "We have a camp!"
        message["updated_at"] = "2026-03-01T08:00:00.000Z"
        # A new comment changes the count, not necessarily ``updated_at``
        data["/todolists/301/todos.json"][0]["comments_count"] = 3
        data["/recordings/3011/comments.json"].append(
            support.recording(
                8003,
                "Comment",
                "Re: x",
                support.BOB,
                "2026-02-01T08:00:00.000Z",
                content="<div>One more</div>",
                content_attachments=[],
            )
        )
        paths = self.run_import()
        self.assertEqual(
            self.following(paths),
            [
                "/recordings/2001/comments.json",
                "/recordings/2001/subscription.json",
                "/recordings/3011/comments.json",
                "/recordings/3011/subscription.json",
            ],
        )
        self.assertTrue(Item.objects.filter(title="We have a camp!").exists())
        self.assertEqual(
            Comment.objects.filter(item__title="Buy giraffe food").count(), 3
        )
        counts = self.report.counts
        self.assertEqual(counts["messages"]["updated"], 1)
        self.assertEqual(counts["messages"]["unchanged"], 1)
        self.assertEqual(counts["comments"]["created"], 1)
        # Those of the message too, which were fetched again
        self.assertEqual(counts["comments"]["unchanged"], 3)
        # And then it's unchanged again
        self.assertEqual(self.following(self.run_import()), [])

    def test_new_children_of_unchanged_containers_are_found(self):
        self.run_import()
        todos = self.client_.data["/todolists/301/todos.json"]
        todos.append(todos[1] | {"id": 3099, "title": "Wash the pots"})
        self.run_import()
        self.assertTrue(Item.objects.filter(title="Wash the pots").exists())
        self.assertEqual(self.report.counts["lists"]["unchanged"], 3)

    def test_what_was_imported_before_is_read_once_completely(self):
        self.run_import()
        # As imported before the state was stored
        ImportedObject.objects.update(
            basecamp_updated_at=None, basecamp_comments_count=None
        )
        self.assertGreater(len(self.following(self.run_import())), 20)
        self.assertEqual(self.following(self.run_import()), [])

    def test_an_interrupted_recording_is_read_again(self):
        def fail(path):
            if path == "/recordings/3011/subscription.json":
                raise ConnectionError("down")

        self.client_.on_request = fail
        with self.assertRaises(ConnectionError):
            self.run_import()
        self.client_.on_request = None
        # Its comments were imported, its subscribers not yet: read again
        paths = self.following(self.run_import())
        self.assertIn("/recordings/3011/subscription.json", paths)
        self.assertEqual(
            Subscription.objects.filter(item__title="Buy giraffe food").count(), 2
        )

    def test_a_dry_run_reports_what_it_would_skip(self):
        self.run_import()
        paths = self.run_import(dry_run=True)
        self.assertEqual(self.following(paths), [])
        self.assertEqual(self.report.counts["to-dos"]["unchanged"], 6)
        self.assertIn("6 unchanged", self.report.as_text())

    def test_since_still_skips_what_is_older(self):
        self.run_import()
        todo = self.client_.data["/todolists/301/todos.json"][0]
        todo["title"] = "Buy zebra food"
        todo["updated_at"] = "2026-03-01T08:00:00.000Z"
        paths = self.run_import(since=at("2026-02-05T00:00:00+00:00"))
        self.assertTrue(Item.objects.filter(title="Buy zebra food").exists())
        self.assertEqual(
            self.following(paths),
            ["/recordings/3011/comments.json", "/recordings/3011/subscription.json"],
        )
        # The others are older: skipped by --since, not even counted
        self.assertEqual(self.report.counts["to-dos"]["updated"], 1)
        self.assertEqual(self.report.counts["to-dos"]["unchanged"], 0)


class ToolsTest(ImportCase):
    """Several tools of a kind are merged and named in the report;
    switched-off ones are skipped, the report says what's in them"""

    @property
    def dock(self):
        return self.client_.data[f"/projects/{support.PROJECT}.json"]["dock"]

    def switch_off(self, *names):
        for tool in self.dock:
            if tool["name"] in names:
                tool["enabled"] = False

    def add_todoset(self, *, enabled=True):
        """A second to-do set with a list and a to-do"""
        data = self.client_.data
        self.dock.append({
            "id": 310,
            "title": "Kitchen to-dos",
            "name": "todoset",
            "enabled": enabled,
        })
        data["/todosets/310.json"] = support.tool(
            "todoset", 310, "Kitchen to-dos", todolists_count=1, completed_ratio="0/1"
        )
        data["/todosets/310/todolists.json"] = [
            support.recording(
                311,
                "Todolist",
                "Dishes",
                support.ADA,
                "2026-01-06T10:00:00.000Z",
                description="",
                description_attachments=[],
            )
        ]
        data["/todosets/310/todolists.json?status=archived"] = []
        data["/todolists/311/todos.json"] = [
            data["/todolists/301/todos.json"][1] | {"id": 3111, "title": "Dry"}
        ]

    def test_several_of_a_kind_are_merged_and_listed(self):
        self.add_todoset()
        report = self.run_import()
        self.assertTrue(Item.objects.filter(title="Dishes").exists())
        self.assertTrue(Item.objects.filter(title="Kitchen plan").exists())
        self.assertEqual(
            report.several, ['Camp kitchen, To-dos: "To-dos", "Kitchen to-dos"']
        )
        self.assertIn(
            'Several tools of a kind, merged:\n  Camp kitchen, To-dos: "To-dos",',
            report.as_text(),
        )

    def test_one_of_each_kind_says_nothing(self):
        report = self.run_import()
        self.assertEqual(report.several, [])
        self.assertNotIn("Several tools", report.as_text())

    def test_switched_off_ones_are_skipped_and_listed(self):
        self.switch_off(
            "todoset",
            "kanban_board",
            "message_board",
            "vault",
            "questionnaire",
            "inbox",
        )
        report = self.run_import()
        self.assertFalse(Item.objects.exists())
        self.assertEqual(
            report.switched_off,
            [
                'Camp kitchen, Message board "Message Board": 2 messages',
                'Camp kitchen, To-dos "To-dos": 2 lists, 5 to-dos',
                'Camp kitchen, Docs & files "Docs & Files": 3 folders, 2 docs, 1 file',
                'Camp kitchen, Card table "Card Table": 2 cards',
                'Camp kitchen, Check-ins "Automatic Check-ins": 2 questions',
                'Camp kitchen, Email forwards "Email Forwards": 1 forward',
            ],
        )
        self.assertIn(
            "Switched off in Basecamp, not imported (--include-disabled imports"
            " them):\n  Camp kitchen, Message board",
            report.as_text(),
        )
        # One request each, for the tool itself, and nothing in them
        paths = [path for path, _params in self.client_.requests]
        for path in (
            "/todosets/300.json",
            "/message_boards/200.json",
            "/vaults/400.json",
            "/card_tables/600.json",
            "/questionnaires/500.json",
            "/inboxes/900.json",
        ):
            self.assertEqual(paths.count(path), 1)
        self.assertFalse(
            any(
                path.startswith((
                    "/todosets/300/",
                    "/message_boards/200/",
                    "/vaults/400/",
                    f"/buckets/{support.PROJECT}/inboxes/",
                ))
                for path in paths
            )
        )

    def test_empty_ones_stay_silent(self):
        self.switch_off("message_board", "kanban_board", "inbox")
        self.client_.data["/message_boards/200.json"]["messages_count"] = 0
        self.client_.data["/inboxes/900.json"]["forwards_count"] = 0
        for column in self.client_.data["/card_tables/600.json"]["lists"]:
            column["cards_count"] = 0
        report = self.run_import()
        self.assertEqual(report.switched_off, [])
        self.assertNotIn("Switched off", report.as_text())
        self.assertFalse(Item.objects.filter(kind=Kind.MESSAGE).exists())

    def test_tools_never_imported_are_ignored(self):
        # The chat and the schedule, switched off or not
        self.switch_off("chat", "schedule")
        report = self.run_import()
        self.assertEqual(report.switched_off, [])
        self.assertFalse([p for p in report.problems if "Switched-off" in p])
        paths = [path for path, _params in self.client_.requests]
        self.assertFalse(any(p.startswith(("/chats", "/schedules")) for p in paths))

    def test_a_dry_run_lists_them_too(self):
        self.switch_off("message_board")
        self.add_todoset()
        report = self.run_import(dry_run=True)
        self.assertEqual(
            report.switched_off,
            ['Camp kitchen, Message board "Message Board": 2 messages'],
        )
        self.assertEqual(len(report.several), 1)
        self.assertEqual(report.counts["messages"], {})

    def test_include_disabled_imports_them(self):
        self.switch_off("message_board")
        self.add_todoset(enabled=False)
        importer = Importer(self.client_, actor=self.ada, include_disabled=True)
        report = importer.run(support.PROJECT)
        self.assertEqual(report.switched_off, [])
        self.assertTrue(Item.objects.filter(title="We have a camp").exists())
        self.assertTrue(Item.objects.filter(title="Dishes").exists())
        self.assertEqual(len(report.several), 1)

    def test_a_tool_which_cant_be_checked_is_a_problem(self):
        self.switch_off("questionnaire")
        del self.client_.data["/questionnaires/500.json"]
        report = self.run_import()
        self.assertIn(
            "Switched-off tool 'Automatic Check-ins' (500) in Camp kitchen not checked",
            report.problems[-1],
        )


class ArchivedTest(ImportCase):
    def test_archived_recordings_are_skipped_and_reported(self):
        report = self.run_import()
        titles = set(Item.objects.values_list("title", flat=True))
        for title in [
            "Old announcement",
            "Old notes",
            "old.png",
        ]:
            self.assertNotIn(title, titles)
        # Basecamp lists no archived questions there (400, checked
        # 2026-11-22): they're neither imported nor reported
        self.assertEqual(len(report.archived), 3)

    def test_archived_to_dos_keep_their_comments_and_complete_once(self):
        self.client_.data["/recordings/3031/comments.json"] = [
            support.recording(
                9100,
                "Comment",
                "Re: Whale watching",
                support.BOB,
                "2026-01-09T09:00:00.000Z",
                parent={"id": 3031, "type": "Todo", "title": "Whale watching"},
                content="Too cold",
                content_attachments=[],
            )
        ]
        for rec in self.client_.data["/todolists/303/todos.json?status=archived"]:
            rec["comments_count"] = 1
        self.run_import()
        self.run_import()
        whale = self.item("Whale watching")
        self.assertTrue(whale.todo.is_completed)
        self.assertEqual(Comment.objects.filter(item=whale).count(), 1)
        self.assertEqual(
            Event.objects.filter(item=whale, action="completed").count(), 1
        )

    def test_archived_to_dos_are_completed_by_nobody(self):
        """Basecamp doesn't say who archived: its change, at its time (found
        2026-11-28 in verification round 1: the importing person completed
        them)"""
        listing = self.client_.data["/todolists/303/todos.json?status=archived"]
        listing[0]["updated_at"] = "2026-01-20T10:00:00.000Z"
        self.run_import()
        whale = self.item("Whale watching")
        self.assertIsNone(whale.todo.completed_by)
        self.assertEqual(whale.todo.completed_at, at("2026-01-20T10:00:00+00:00"))
        event = Event.objects.get(item=whale, action=Action.COMPLETED)
        self.assertIsNone(event.actor)
        self.assertEqual(event.created_at, at("2026-01-20T10:00:00+00:00"))
        self.assertEqual(event.data.get("imported"), "basecamp")

    def test_archived_lists_stay_archived(self):
        self.run_import()
        self.assertEqual(self.item("Old ideas").status, Status.ARCHIVED)


class FileCountTest(ImportCase):
    def test_the_report_counts_files_downloaded_and_from_the_cache(self):
        """The client's counts; profile images (never cached) aren't files"""
        report = self.run_import()
        files = [url for url in self.client_.downloads if "avatar" not in url]
        self.assertTrue(files)
        self.assertEqual(report.files["downloaded"], len(files))
        self.assertIn(
            f"  Files: {len(files)} downloaded, 0 from the cache", report.as_text()
        )
        self.client_.file_counts.update({"cached": 2, "not redirected": 1})
        self.assertIn(
            " 2 from the cache (1 answered without a redirect, not cached)",
            report.as_text(),
        )

    def test_the_report_counts_answers_from_the_cache(self):
        report = self.run_import()
        self.assertNotIn("Basecamp answers", report.as_text())
        self.client_.answer_counts["cached"] = 7
        self.assertIn("  Basecamp answers: 7 from the cache", report.as_text())

    def test_a_dry_run_counts_no_files(self):
        report = self.run_import(dry_run=True)
        self.assertNotIn("Files:", report.as_text())


class DryRunTest(ImportCase):
    def test_writes_nothing(self):
        report = self.run_import(dry_run=True)
        self.assertTrue(report.dry_run)
        self.assertEqual(Project.objects.count(), 0)
        self.assertEqual(Item.objects.count(), 0)
        self.assertEqual(User.objects.count(), 1)
        self.assertEqual(ImportedObject.objects.count(), 0)
        self.assertEqual(Attachment.objects.count(), 0)
        self.assertEqual(Event.objects.count(), 0)
        self.assertEqual(self.client_.downloads, [])

    def test_writes_nothing_for_what_was_imported_before(self):
        """Completion, assignees, archiving, visibility, times, members:
        the callers of ``_upsert()`` wrote on what it returned"""
        self.run_import()
        data = self.client_.data
        later = "2026-03-01T08:00:00.000Z"
        data["/todolists/301/todos.json"][1] |= {
            "completed": True,
            "completion": {"created_at": later, "creator": support.ADA},
            "assignees": [support.ADA],
            "updated_at": later,
        }
        data["/todosets/300/todolists.json"][0] |= {
            "status": "archived",
            "visible_to_clients": True,
            "updated_at": later,
        }
        data["/message_boards/200/messages.json"][0] |= {
            "visible_to_clients": True,
            "updated_at": later,
        }
        data[f"/projects/{support.PROJECT}.json"] |= {
            "status": "archived",
            "updated_at": later,
        }
        data[f"/projects/{support.PROJECT}/people.json"].append(support.EVE)

        def state():
            return (
                list(Item.objects.order_by("pk").values()),
                list(Todo.objects.order_by("pk").values()),
                list(Todo.assignees.through.objects.order_by("pk").values()),
                list(Project.objects.values()),
                list(Membership.objects.order_by("pk").values()),
                list(Event.objects.order_by("pk").values()),
                list(ImportedObject.objects.order_by("pk").values()),
            )

        before = state()
        for full in (False, True):
            with self.subTest(full=full):
                self.run_import(dry_run=True, full=full)
                self.assertEqual(state(), before)

    def test_deletes_no_mapping_of_what_was_deleted_in_biwak(self):
        """People and companies are made again: the run deletes their
        mappings, a dry run doesn't (found 2026-11-29 in the risks checked
        again)"""
        self.run_import()
        bob = ImportedObject.objects.get(
            basecamp_type="Person",
            object_id=User.objects.get(email="bob@example.org").pk,
        )
        company = ImportedObject.objects.get(basecamp_type="Company")
        # As if Bob and Cleo's organization were deleted in Biwak
        bob.object_id = User.objects.aggregate(m=Max("pk"))["m"] + 1000
        bob.save()
        company.object_id = Organization.objects.aggregate(m=Max("pk"))["m"] + 1000
        company.save()
        # Somebody new of Cleo's company makes the run look for it
        dan = support.person(
            5,
            "Dan Example",
            "dan@client.example",
            client=True,
            company={"id": 10, "name": "Example Client Ltd"},
        )
        data = self.client_.data
        data[f"/projects/{support.PROJECT}/people.json"].append(dan)
        data["/people.json"].append(dan)
        data["/people/5.json"] = dan
        self.run_import(dry_run=True, full=True)
        self.assertEqual(
            ImportedObject.objects.filter(pk__in=[bob.pk, company.pk]).count(), 2
        )

    def test_counts_people_and_problems(self):
        report = self.run_import(dry_run=True)
        counts = {label: c["created"] for label, c in report.counts.items()}
        self.assertEqual(counts["projects"], 1)
        self.assertEqual(counts["lists"], 3)
        self.assertEqual(counts["card tables"], 1)
        self.assertEqual(counts["to-dos"], 6)
        self.assertEqual(counts["cards"], 2)
        self.assertEqual(counts["groups"], 1)
        self.assertEqual(counts["columns"], 3)
        self.assertEqual(counts["messages"], 2)
        self.assertEqual(counts["folders"], 4)
        self.assertEqual(counts["docs"], 5)
        self.assertEqual(counts["files"], 3)
        self.assertEqual(counts["check-in questions"], 2)
        self.assertEqual(counts["check-in answers"], 4)
        self.assertEqual(counts["comments"], 4)
        self.assertEqual(
            sorted(report.people),
            [
                "Bob Example <bob@example.org> (staff, active, Example Team)",
                "Cleo Example <cleo@example.org> (client, Example Client Ltd)",
            ],
        )
        self.assertEqual(len(report.internal), 2)
        text = report.as_text()
        self.assertIn("Dry run", text)
        self.assertIn("Raise the rate for Cleo", text)
        self.assertIn("to-dos: 6 new", text)

    def test_lists_archived_recordings_it_skips(self):
        report = self.run_import(dry_run=True)
        self.assertEqual(
            report.archived,
            [
                "message: Old announcement",
                "doc: Old notes",
                "file: old.png",
            ],
        )
        text = report.as_text()
        self.assertIn("Archived in Basecamp, skipped:", text)
        self.assertIn("  doc: Old notes", text)

    def test_a_todo_moved_into_a_list_it_doesnt_create(self):
        """Into a list deleted in Biwak, or a new one: the dry run has no
        list to follow the move into, and skips it as the run does (found
        2026-11-29 in verification round 8: it crashed)"""
        self.run_import()
        data = self.client_.data
        later = "2026-03-01T08:00:00.000Z"
        food = data["/todolists/301/todos.json"].pop(0) | {"updated_at": later}
        data["/todolists/302/todos.json"].append(food)
        self.item("Budget").delete()
        report = self.run_import(dry_run=True)
        self.assertEqual(report.counts["lists"]["deleted"], 1)
        self.assertEqual(
            self.item("Buy giraffe food").parent, self.item("Kitchen plan")
        )
        data["/todolists/302/todos.json"].remove(food)
        data["/todosets/300/todolists.json"].append(
            support.recording(
                304,
                "Todolist",
                "Shopping",
                support.ADA,
                "2026-02-20T10:00:00.000Z",
                parent={"id": 300, "type": "Todoset", "title": "To-dos"},
                visible=True,
                position=4,
                description="",
                description_attachments=[],
            )
        )
        data["/todolists/304/todos.json"] = [
            food | {"parent": {"id": 304, "type": "Todolist", "title": "Shopping"}}
        ]
        report = self.run_import(dry_run=True)
        self.assertEqual(report.counts["lists"]["created"], 1)
        self.assertEqual(report.counts["to-dos"]["updated"], 1)

    def test_after_a_run_it_counts_existing_ones(self):
        self.run_import()
        report = self.run_import(dry_run=True)
        self.assertEqual(report.counts["to-dos"]["unchanged"], 6)
        self.assertEqual(report.counts["to-dos"]["created"], 0)
        self.assertEqual(report.people, [])


class SinceTest(ImportCase):
    def test_only_what_changed_since(self):
        self.run_import(since=at("2026-02-05T00:00:00+00:00"))
        # Containers always, leaves only when changed since
        self.assertTrue(Item.objects.filter(title="Kitchen plan").exists())
        self.assertFalse(Item.objects.filter(title="Buy giraffe food").exists())
        self.assertFalse(Item.objects.filter(title="Camp rules").exists())
        self.assertTrue(Item.objects.filter(kind=Kind.ANSWER).exists())
        self.assertFalse(Comment.objects.exists())


class PeopleTest(ImportCase):
    def test_companies_become_organizations(self):
        """Clients' and collaborators' companies, by name ignoring case and
        spaces; employees in the own organization, if one is
        marked (specs/organizations.md)"""
        own = organization("Example Team", is_own=True)
        existing = organization("Example client LTD")
        people = self.client_.data[f"/projects/{support.PROJECT}/people.json"]
        freelancer = support.person(
            5,
            "Finn Example",
            "finn@example.org",
            company={"id": 11, "name": "Example  Freelance"},
        ) | {"employee": False}
        people.append(freelancer)
        report = self.run_import()
        bob = User.objects.get(email="bob@example.org")
        self.assertEqual(bob.organization, own)
        self.assertFalse(bob.is_external)
        cleo = User.objects.get(email="cleo@example.org")
        self.assertEqual(cleo.organization, existing)
        finn = User.objects.get(email="finn@example.org")
        self.assertEqual(finn.organization.name, "Example Freelance")
        self.assertEqual(finn.organization.kind, "external")
        self.assertTrue(finn.is_external)
        self.assertIn(
            "Finn Example <finn@example.org> (external, Example  Freelance)",
            report.people,
        )

    def test_organizations_of_the_kind_they_fit(self):
        """A new company's organization is a client one for clients, an
        external one for collaborators; a company that's an organization of
        the other kind gives none, reported (decided 2026-11-28)"""
        organization("Example Freelance")  # a client organization
        people = self.client_.data[f"/projects/{support.PROJECT}/people.json"]
        people.append(
            support.person(
                5,
                "Finn Example",
                "finn@example.org",
                company={"id": 11, "name": "Example Freelance"},
            )
            | {"employee": False}
        )
        report = self.run_import()
        finn = User.objects.get(email="finn@example.org")
        self.assertIsNone(finn.organization)
        self.assertTrue(finn.is_external)
        self.assertIn(
            "Finn Example <finn@example.org> is external and Example Freelance a"
            " client organization: imported without an organization",
            report.problems,
        )
        cleo = User.objects.get(email="cleo@example.org")
        self.assertEqual(cleo.organization.kind, "client")

    def test_a_company_of_clients_and_collaborators(self):
        """A client organization ("clients win", decided 2026-11-29 by the
        user), also when a collaborator comes first; they get none,
        reported, and the dry run says so too (found 2026-11-29 in the
        risks checked again: it didn't)"""
        dan = support.person(
            5,
            "Dan Example",
            "dan@client.example",
            company={"id": 10, "name": "Example Client Ltd"},
        ) | {"employee": False}
        data = self.client_.data
        data[f"/projects/{support.PROJECT}/people.json"].insert(0, dan)
        data["/people.json"].append(dan)
        data["/people/5.json"] = dan
        problem = (
            "Dan Example <dan@client.example> is external and Example Client Ltd"
            " a client organization: imported without an organization"
        )
        dry = self.run_import(dry_run=True)
        self.assertIn(problem, dry.problems)
        self.assertIn("Dan Example <dan@client.example> (external)", dry.people)
        report = self.run_import()
        self.assertEqual(report.problems, dry.problems)
        self.assertEqual(report.people, dry.people)
        cleo = User.objects.get(email="cleo@example.org")
        self.assertEqual(
            (cleo.organization.name, cleo.organization.kind),
            ("Example Client Ltd", "client"),
        )
        self.assertIsNone(User.objects.get(email="dan@client.example").organization)

    def test_employees_in_the_own_organization_which_always_exists(self):
        self.run_import()
        bob = User.objects.get(email="bob@example.org")
        self.assertTrue(bob.organization.is_own)
        self.assertFalse(bob.is_external)

    def test_the_own_company_is_the_own_organization_whatever_its_name(self):
        # On a real account the own organization was renamed: collaborators
        # of the employees' company got a new organization of its old name
        # on every run (fixed 2026-11-22)
        own = Organization.objects.own()
        own.name = "Our Agency AG"
        own.save()
        people = self.client_.data[f"/projects/{support.PROJECT}/people.json"]
        people.append(
            support.person(
                7, "Hal Example", "hal@example.org", company=support.BOB["company"]
            )
            | {"employee": False}
        )
        self.run_import()
        self.assertEqual(User.objects.get(email="bob@example.org").organization, own)
        hal = User.objects.get(email="hal@example.org")
        self.assertTrue(hal.is_external)
        self.assertIsNone(hal.organization)
        self.assertFalse(Organization.objects.filter(name="Example Team").exists())

    def test_merged_organizations_stay_merged(self):
        from biwak.organizations import operations as org_ops

        self.run_import()
        cleo = User.objects.get(email="cleo@example.org")
        imported = cleo.organization
        clients = Organization.objects.create(name="Clients AG")
        org_ops.merge(imported, clients, actor=self.ada)
        people = self.client_.data[f"/projects/{support.PROJECT}/people.json"]
        people.append(
            support.person(
                8,
                "Ivy Example",
                "ivy@example.org",
                client=True,
                company=support.CLEO["company"],
            )
        )
        self.run_import()
        self.assertEqual(
            User.objects.get(email="ivy@example.org").organization, clients
        )
        self.assertFalse(Organization.objects.filter(name=imported.name).exists())

    def test_merged_during_a_run(self):
        """An organization merged while the run creates its company's
        people: the next one goes into the target as if merged before
        (decided 2026-12-03 by the user, verification round 14: the run
        made the source again)"""
        from biwak.organizations import operations as org_ops

        self.run_import()
        imported = User.objects.get(email="cleo@example.org").organization
        clients = Organization.objects.create(name="Clients AG")
        people = self.client_.data[f"/projects/{support.PROJECT}/people.json"]
        for pid, name in ((8, "Ivy"), (9, "Jo")):
            people.append(
                support.person(
                    pid,
                    f"{name} Example",
                    f"{name.lower()}@example.org",
                    client=True,
                    company=support.CLEO["company"],
                )
            )
        original = Importer._match_or_create

        def match_or_create(importer, person):
            if person["id"] == 9:
                org_ops.merge(imported, clients, actor=self.ada)
            return original(importer, person)

        with mock.patch.object(Importer, "_match_or_create", match_or_create):
            self.run_import()
        self.assertEqual(
            User.objects.get(email="ivy@example.org").organization, clients
        )
        self.assertEqual(User.objects.get(email="jo@example.org").organization, clients)
        self.assertFalse(Organization.objects.filter(name=imported.name).exists())

    def test_an_organization_converted_meanwhile(self):
        """An external organization made a client one after the run decided
        on it: the collaborator isn't put into it, as for invitations
        (``lock_joined()``; found 2026-12-03 among verification round 14's
        risks)"""
        freelance = organization("Example Freelance", kind="external")
        people = self.client_.data[f"/projects/{support.PROJECT}/people.json"]
        people.append(
            support.person(
                5,
                "Finn Example",
                "finn@example.org",
                company={"id": 11, "name": "Example Freelance"},
            )
            | {"employee": False}
        )
        original = Importer._organization

        def converted(importer, company, *, kind):
            found = original(importer, company, kind=kind)
            if found is not None and found.pk == freelance.pk:
                Organization.objects.filter(pk=found.pk).update(kind="client")
            return found

        with mock.patch.object(Importer, "_organization", converted):
            report = self.run_import()
        finn = User.objects.get(email="finn@example.org")
        self.assertIsNone(finn.organization)
        self.assertFalse(finn.is_client)
        self.assertIn(
            "Finn Example <finn@example.org> is external and Example Freelance a"
            " client organization: imported without an organization",
            report.problems,
        )

    def test_collaborators_without_a_company_are_individual_externals(self):
        people = self.client_.data[f"/projects/{support.PROJECT}/people.json"]
        people.append(
            support.person(6, "Gus Example", "gus@example.org") | {"employee": False}
        )
        self.run_import()
        gus = User.objects.get(email="gus@example.org")
        self.assertIsNone(gus.organization)
        self.assertTrue(gus.is_external)

    def test_without_a_company_the_domain_decides(self):
        """As for invitations (decided 2026-11-23): people removed from
        Basecamp have no company; free-mail domains never match, a company
        keeps deciding"""
        own = organization("Example Team", is_own=True, domains=["team.example"])
        client_org = organization("Example Shop", domains=["shop.example"])
        people = self.client_.data[f"/projects/{support.PROJECT}/people.json"]
        people.extend([
            support.person(6, "Gus Example", "gus@team.example") | {"employee": False},
            support.person(7, "Hal Example", "hal@shop.example", client=True),
            support.person(8, "Ivy Example", "ivy@gmail.com", client=True),
            support.person(
                9,
                "Jo Example",
                "jo@shop.example",
                client=True,
                company={"id": 12, "name": "Example Market"},
            ),
        ])
        report = self.run_import(dry_run=True)
        self.assertIn(
            "Gus Example <gus@team.example> (staff, Example Team by the address)",
            report.people,
        )
        self.assertIn(
            "Hal Example <hal@shop.example> (client, Example Shop by the address)",
            report.people,
        )
        self.assertIn("Ivy Example <ivy@gmail.com> (client)", report.people)
        self.assertIn(
            "Jo Example <jo@shop.example> (client, Example Market)", report.people
        )
        self.run_import()
        gus = User.objects.get(email="gus@team.example")
        self.assertEqual(gus.organization, own)
        self.assertFalse(gus.is_external)
        self.assertFalse(gus.is_active)  # Waits to be activated, as before
        self.assertEqual(
            User.objects.get(email="hal@shop.example").organization, client_org
        )
        self.assertIsNone(User.objects.get(email="ivy@gmail.com").organization)
        self.assertEqual(
            User.objects.get(email="jo@shop.example").organization.name,
            "Example Market",
        )

    def test_the_domain_gives_the_own_organization_only_for_admins(self):
        self.ada.is_admin = False
        self.ada.save()
        organization("Example Team", is_own=True, domains=["team.example"])
        people = self.client_.data[f"/projects/{support.PROJECT}/people.json"]
        people.append(
            support.person(6, "Gus Example", "gus@team.example") | {"employee": False}
        )
        report = self.run_import(dry_run=True)
        self.assertIn("Gus Example <gus@team.example> (external)", report.people)
        self.run_import()
        self.assertIsNone(User.objects.get(email="gus@team.example").organization)

    def test_own_staff_gone_from_basecamp_stay_inactive(self):
        tombstone = support.BOB | {"personable_type": "Tombstone"}
        people = self.client_.data[f"/projects/{support.PROJECT}/people.json"]
        people[1] = tombstone
        self.run_import()
        self.assertFalse(User.objects.get(email="bob@example.org").is_active)

    def test_excluded_projects_are_skipped(self):
        with mock.patch.object(importer_module, "EXCLUDED", {support.PROJECT}):
            report = self.run_import()
        self.assertFalse(Project.objects.exists())
        self.assertFalse(User.objects.filter(email="bob@example.org").exists())
        self.assertTrue(any("excluded" in p for p in report.problems))
        # Only the project itself was read
        self.assertEqual(
            [r[0] for r in self.client_.requests], [f"/projects/{support.PROJECT}.json"]
        )

    def test_basecamps_sample_project_is_refused(self):
        # Its people are made up: DummyUser, example.com (checked against a
        # real account 2026-11-22); nothing of it is imported
        people = self.client_.data[f"/projects/{support.PROJECT}/people.json"]
        people[1] = people[1] | {"personable_type": "DummyUser"}
        report = self.run_import()
        self.assertFalse(Project.objects.exists())
        self.assertFalse(User.objects.filter(email="bob@example.org").exists())
        self.assertTrue(any("sample project" in p for p in report.problems))

    def test_a_dummy_person_elsewhere_stops_the_import(self):
        # A creator nobody listed among the project's people
        sample = support.person(99, "Sample Person", "sample@example.com")
        sample["personable_type"] = "DummyUser"
        found = 0
        for value in self.client_.data.values():
            for rec in value if isinstance(value, list) else [value]:
                if isinstance(rec, dict) and rec.get("title") == "Buy giraffe food":
                    rec["creator"] = sample
                    found += 1
        self.assertTrue(found)
        with self.assertRaises(ImportRefused):
            self.run_import()

    def test_redacted_addresses_become_placeholders(self):
        # Only administrators get addresses (sections/people.md)
        people = self.client_.data[f"/projects/{support.PROJECT}/people.json"]
        people[1] = people[1] | {"email_address": "b••••@••••••.org"}
        report = self.run_import()
        bob = User.objects.get(full_name="Bob Example")
        self.assertEqual(bob.email, f"basecamp-{support.BOB['id']}@import.invalid")
        self.assertFalse(bob.is_active)
        self.assertTrue(any("No email address for Bob" in p for p in report.problems))

    def test_a_mention_of_somebody_not_in_the_list_is_found_by_its_global_id(self):
        # Not in the project's people: the signed global ID names Cleo
        importer = Importer(self.client_, actor=self.ada)
        importer.run(support.PROJECT)
        cleo = User.objects.get(email="cleo@example.org")
        importer._people_by_sgid.clear()
        self.assertEqual(importer.user_for_sgid(support.CLEO["attachable_sgid"]), cleo)
        self.assertIsNone(importer.user_for_sgid("nonsense"))

    def test_imported_people_get_marks_like_everybody(self):
        """The one fewest people of the organization have (specs/people.md):
        imported people wait to be activated and count too, so staff
        imported together get different ones"""
        people = self.client_.data[f"/projects/{support.PROJECT}/people.json"]
        people.append(support.person(7, "Finn Example", "finn@example.org"))
        self.run_import()
        staff = User.objects.filter(organization__kind="own")
        self.assertEqual(staff.count(), 3)
        self.assertEqual(len(set(staff.values_list("mark", flat=True))), 3)
        cleo = User.objects.get(email="cleo@example.org")
        self.assertEqual(cleo.mark, "tent")  # the first of her organization

    def test_staff_and_clients_as_in_basecamp(self):
        self.run_import()
        self.assertEqual(
            dict(User.objects.values_list("email", "is_client")),
            {
                "ada@example.org": False,
                "bob@example.org": False,
                "cleo@example.org": True,
            },
        )
        # Nobody becomes an administrator
        self.assertEqual(User.objects.filter(is_admin=True).count(), 1)


LEFT_ON = dt.date(2025, 3, 3)


class PeopleWhoLeftTest(ImportCase):
    """Who turns up in a project but isn't among the account's people
    anymore has left Basecamp (specs/activation.md, "People who left")"""

    def leave(self, *people):
        ids = {p["id"] for p in people}
        self.client_.data["/people.json"] = [
            p for p in self.client_.data["/people.json"] if p["id"] not in ids
        ]

    def left_at(self, email):
        return User.objects.get(email=email).left_at

    def account_reads(self):
        return [r for r in self.client_.requests if r[0] == "/people.json"]

    def test_people_still_in_the_account_wait_to_be_activated(self):
        report = self.run_import()
        self.assertEqual(report.left, [])
        self.assertIsNone(self.left_at("bob@example.org"))
        self.assertNotIn("People who left", report.as_text())

    def test_people_gone_from_the_account_have_left(self):
        self.leave(support.BOB)
        report = self.run_import()
        bob = User.objects.get(email="bob@example.org")
        self.assertFalse(bob.is_active)
        self.assertEqual(bob.left_at, timezone.localdate())
        self.assertIsNone(self.left_at("cleo@example.org"))
        self.assertEqual(report.left, ["Bob Example <bob@example.org>"])
        self.assertIn(
            "People who left Basecamp:\n  Bob Example <bob@example.org>",
            report.as_text(),
        )
        # Read once per run, for several projects too
        self.assertEqual(len(self.account_reads()), 1)

    def test_a_tombstone_in_the_account_has_left(self):
        # /people.json lists removed people too, as tombstones (checked
        # against a real account 2026-11-22)
        self.client_.data["/people.json"] = [
            p | {"personable_type": "Tombstone"} if p["id"] == support.CLEO["id"] else p
            for p in self.client_.data["/people.json"]
        ]
        report = self.run_import()
        self.assertEqual(self.left_at("cleo@example.org"), timezone.localdate())
        self.assertEqual(report.left, ["Cleo Example <cleo@example.org>"])

    def test_read_once_for_several_projects(self):
        self.leave(support.BOB)
        importer = Importer(self.client_, actor=self.ada)
        importer.run(support.PROJECT)
        importer.run(support.PROJECT)
        self.assertEqual(len(self.account_reads()), 1)
        self.assertEqual(importer.report.left, ["Bob Example <bob@example.org>"])

    def test_active_people_are_not_touched(self):
        bob = person("Bob")
        bob.email = "bob@example.org"
        bob.save()
        self.leave(support.BOB)
        report = self.run_import()
        bob.refresh_from_db()
        self.assertTrue(bob.is_active)
        self.assertIsNone(bob.left_at)
        self.assertEqual(report.left, [])

    def test_the_day_they_left_stays(self):
        self.leave(support.BOB)
        self.run_import()
        User.objects.filter(email="bob@example.org").update(left_at=dt.date(2025, 3, 3))
        report = self.run_import()
        self.assertEqual(self.left_at("bob@example.org"), dt.date(2025, 3, 3))
        self.assertEqual(report.left, [])

    def test_people_back_in_the_account_are_cleared(self):
        """Decided 2026-11-22: a date the import set (gone from Basecamp) is
        cleared when they are back; they wait to be activated again"""
        account = list(self.client_.data["/people.json"])
        self.leave(support.BOB)
        self.run_import()
        bob = User.objects.get(email="bob@example.org")
        self.assertTrue(bob.left_in_basecamp)
        self.client_.data["/people.json"] = account
        report = self.run_import(dry_run=True)
        self.assertEqual(report.back, ["Bob Example <bob@example.org>"])
        self.assertIn("Back in Basecamp:\n  Bob Example", report.as_text())
        self.assertEqual(self.left_at("bob@example.org"), timezone.localdate())
        report = self.run_import()
        self.assertEqual(report.back, ["Bob Example <bob@example.org>"])
        self.assertEqual(report.left, [])
        bob.refresh_from_db()
        self.assertIsNone(bob.left_at)
        self.assertFalse(bob.left_in_basecamp)
        self.assertEqual(self.run_import().back, [])

    def test_back_with_a_new_basecamp_id(self):
        """Removed and added again, Basecamp makes a new person for the same
        address; the old one is a tombstone. Who is among the account's
        people under any of their IDs hasn't left (checked 2026-11-28 in
        verification round 1: marked left and cleared in every run, listed
        under both headings)"""
        self.run_import()
        again = support.person(
            33,
            "Cleo Example",
            "cleo@example.org",
            client=True,
            company={"id": 10, "name": "Example Client Ltd"},
        )
        data = self.client_.data
        data["/people.json"] = [
            p for p in data["/people.json"] if p["id"] != support.CLEO["id"]
        ] + [again]
        data[f"/projects/{support.PROJECT}/people.json"] = [
            support.ADA,
            support.BOB,
            again,
        ]
        for _run in range(2):
            report = self.run_import()
            self.assertEqual((report.left, report.back), ([], []))
            self.assertIsNone(self.left_at("cleo@example.org"))
        cleo = User.objects.get(email="cleo@example.org")
        self.assertEqual(
            set(
                ImportedObject.objects.filter(
                    basecamp_type="Person", object_id=cleo.pk
                ).values_list("basecamp_id", flat=True)
            ),
            {support.CLEO["id"], 33},
        )

    def test_mapped_meanwhile_by_another_run(self):
        """The mappings are read once per run; another run may map
        somebody's new Basecamp ID in between (a race found 2026-11-28 in
        the verification's risks): asked again before marking anybody"""
        self.run_import()
        cleo = User.objects.get(email="cleo@example.org")
        again = support.person(
            33,
            "Cleo Example",
            "cleo@example.org",
            client=True,
            company={"id": 10, "name": "Example Client Ltd"},
        )
        data = self.client_.data
        data["/people.json"] = [
            p for p in data["/people.json"] if p["id"] != support.CLEO["id"]
        ] + [again]
        original = Importer._people_who_left

        def meanwhile(importer):
            ImportedObject.objects.create(
                basecamp_type="Person",
                basecamp_id=33,
                content_type=ContentType.objects.get_for_model(User),
                object_id=cleo.pk,
            )
            original(importer)

        with mock.patch.object(Importer, "_people_who_left", meanwhile):
            report = self.run_import()
        self.assertEqual(report.left, [])
        self.assertIsNone(self.left_at("cleo@example.org"))

    def test_deactivated_in_biwak_stays_whatever_basecamp_lists(self):
        from biwak.organizations import activation

        self.run_import()
        bob = User.objects.get(email="bob@example.org")
        User.objects.filter(pk=bob.pk).update(is_active=True)
        activation.deactivate([bob], actor=self.ada)
        for dry_run in [True, False]:
            with self.subTest(dry_run=dry_run):
                report = self.run_import(dry_run=dry_run)
                self.assertEqual(report.back, [])
                self.assertEqual(self.left_at("bob@example.org"), timezone.localdate())

    def test_a_dry_run_reports_and_writes_nothing(self):
        self.leave(support.BOB)
        report = self.run_import(dry_run=True)
        self.assertEqual(report.left, ["Bob Example <bob@example.org>"])
        self.assertIn("People who left Basecamp:", report.as_text())
        self.assertFalse(User.objects.filter(email="bob@example.org").exists())
        # People who exist, inactive, are reported and not changed
        self.run_import()
        User.objects.filter(email="bob@example.org").update(left_at=None)
        report = self.run_import(dry_run=True)
        self.assertEqual(report.left, ["Bob Example <bob@example.org>"])
        self.assertIsNone(self.left_at("bob@example.org"))

    def test_people_met_only_in_comments_of_skipped_recordings(self):
        """Somebody met only as the author of a comment on a recording that
        later runs skip (unchanged, its comments aren't read again) is
        checked too: every person imported from the account, not only
        those met in this run (fixed 2026-11-28: a run stopped halfway left
        one behind, its restart skipped the message she had commented on)"""
        # A client: imported inactive, waiting to be activated
        gil = support.person(8, "Gil Example", "gil@example.org", client=True)
        self.client_.data["/people.json"].append(gil)
        self.client_.data["/recordings/3011/comments.json"][0]["creator"] = gil
        self.run_import()
        self.assertIsNone(self.left_at("gil@example.org"))
        self.client_.data["/people.json"] = [
            p | {"personable_type": "Tombstone"} if p["id"] == gil["id"] else p
            for p in self.client_.data["/people.json"]
        ]
        report = self.run_import()
        self.assertEqual(report.counts["comments"]["created"], 0)
        self.assertEqual(report.left, ["Gil Example <gil@example.org>"])
        self.assertEqual(self.left_at("gil@example.org"), timezone.localdate())

    def test_later_runs_read_the_account_every_time(self):
        """Skipping unchanged recordings or reading everything with
        ``--full``: the account's people are read either way"""
        self.run_import()
        self.leave(support.CLEO)
        report = Importer(self.client_, actor=self.ada).run(support.PROJECT)
        self.assertEqual(report.counts["to-dos"]["created"], 0)
        self.assertEqual(report.left, ["Cleo Example <cleo@example.org>"])
        self.assertEqual(self.left_at("cleo@example.org"), timezone.localdate())
        # Bob is own staff, imported active: active people aren't touched
        self.leave(support.BOB)
        report = Importer(self.client_, actor=self.ada, full=True).run(support.PROJECT)
        self.assertEqual(report.left, [])
        self.assertEqual(len(self.account_reads()), 3)


class ScheduleTest(ImportCase):
    def schedule(self, **kwargs):
        from biwak.importer.importer import schedule_of

        base = {
            "frequency": "every_day",
            "days": [],
            "hour": 17,
            "minute": 30,
            "week_instance": None,
            "week_interval": None,
            "month_interval": None,
            "start_date": "2026-02-11",  # a Wednesday
        }
        return schedule_of(base | kwargs)

    def test_rules_are_stored_in_canonical_form(self):
        rule, starts_on, time_of_day = self.schedule(
            frequency="on_certain_days", days=["5", "1"]
        )
        self.assertEqual(rule, "FREQ=WEEKLY;BYDAY=MO,FR")
        self.assertEqual(starts_on, dt.date(2026, 2, 11))
        self.assertEqual(time_of_day, dt.time(17, 30))

    def test_the_frequencies(self):
        self.assertEqual(self.schedule()[0], "FREQ=DAILY")
        self.assertEqual(
            self.schedule(days=[1, 2, 3, 4, 5])[0], "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
        )
        self.assertEqual(
            self.schedule(frequency="every_week", days=[0])[0], "FREQ=WEEKLY;BYDAY=SU"
        )
        # Without days: the first date's weekday
        self.assertEqual(
            self.schedule(frequency="every_week")[0], "FREQ=WEEKLY;BYDAY=WE"
        )
        self.assertEqual(
            self.schedule(frequency="every_other_week", days=[2])[0],
            "FREQ=WEEKLY;INTERVAL=2;BYDAY=TU",
        )
        self.assertEqual(
            self.schedule(frequency="every_month")[0], "FREQ=MONTHLY;BYMONTHDAY=11"
        )
        self.assertEqual(
            self.schedule(frequency="every_month", month_interval=3)[0],
            "FREQ=MONTHLY;INTERVAL=3;BYMONTHDAY=11",
        )
        self.assertEqual(
            self.schedule(frequency="every_month", start_date="2026-01-31")[0],
            "FREQ=MONTHLY;BYMONTHDAY=28,29,30,31;BYSETPOS=-1",
        )
        self.assertEqual(
            self.schedule(frequency="every_month", week_instance=2, days=[1])[0],
            "FREQ=MONTHLY;BYDAY=MO;BYSETPOS=2",
        )
        # "The last Monday": whether Basecamp says -1 or 5, it's the last
        # one, also in months with only four Mondays
        for last in (-1, 5):
            with self.subTest(week_instance=last):
                self.assertEqual(
                    self.schedule(
                        frequency="every_month", week_instance=last, days=[1]
                    )[0],
                    "FREQ=MONTHLY;BYDAY=MO;BYSETPOS=-1",
                )

    def test_unknown_frequencies_are_a_problem_not_a_crash(self):
        self.client_.data["/questionnaires/500/questions.json"][0]["schedule"][
            "frequency"
        ] = "every_decade"
        report = self.run_import()
        self.assertTrue(any("unknown frequency" in p for p in report.problems))
        self.assertFalse(
            Question.objects.filter(item__title="What did you cook today?").exists()
        )
        self.assertTrue(Question.objects.filter(item__title="Any worries?").exists())

    def test_imported_questions_are_paused_and_never_asked(self):
        self.run_import()
        occurrences = Occurrence.objects.count()
        self.assertEqual(Question.objects.filter(paused_at__isnull=True).count(), 0)
        self.assertEqual(Question.objects.exclude(next_at=None).count(), 0)
        with self.captureOnCommitCallbacks(execute=True):
            call_command("send_mails")
        self.assertEqual(Occurrence.objects.count(), occurrences)
        self.assertEqual(mail.outbox, [])

    def test_the_pause_is_the_imports_own(self):
        """Not its Basecamp creator's (decided 2026-12-13 by the user,
        verification round 29): "Biwak paused …" at the creation's time"""
        self.run_import()
        item = self.item("What did you cook today?", Kind.QUESTION)
        event = Event.objects.get(item=item, action=Action.PAUSED)
        self.assertEqual(
            (event.actor, event.created_at, event.data["imported"]),
            (None, item.created_at, "basecamp"),
        )
        self.client.force_login(self.ada)
        feed = " ".join(self.client.get("/feed/").content.decode().split())
        self.assertRegex(
            feed,
            r"Biwak</span> paused <a[^>]*>What did you cook today\?</a>"
            r" <span[^>]*>\(Basecamp import\)",
        )


class CommandTest(ImportCase):
    def setUp(self):
        super().setUp()
        self.err = io.StringIO()  # the progress lines

    def call(self, *args, token="secret", **kwargs):
        out = io.StringIO()
        with (
            mock.patch.dict(
                "os.environ", {"BASECAMP_TOKEN": token} if token else {}, clear=False
            ),
            mock.patch(
                "biwak.importer.management.commands.import_basecamp.make_client",
                return_value=self.client_,
            ) as make,
        ):
            call_command(
                "import_basecamp", *args, stdout=out, stderr=self.err, **kwargs
            )
        return out.getvalue(), make

    def test_progress_while_it_runs(self):
        """On stderr by default: the project, its people, each tool, a line
        every 25 items and a summary; -v 0 prints none"""
        self.call("--account", "1000", "--project", str(support.PROJECT))
        progress = self.err.getvalue()
        self.assertIn(f"[1/1] Basecamp project {support.PROJECT}", progress)
        self.assertIn("people", progress)
        self.assertIn("  To-dos", progress)
        self.assertIn("  Message board", progress)
        self.assertIn("  done: ", progress)
        self.assertIn(" requests, ", progress)
        self.err = io.StringIO()
        self.call("--account", "1000", "--project", str(support.PROJECT), verbosity=0)
        self.assertEqual(self.err.getvalue(), "")

    def test_runs_as_the_person_of_the_token(self):
        # The profile says Ada
        text, make = self.call("--account", "1000", "--project", str(support.PROJECT))
        make.assert_called_once_with(
            "1000",
            "secret",
            cache_dir=client_api.default_cache_dir(),
            answers_max_age=3600,
            renew_token=None,
        )
        self.assertIn("Imported.", text)
        self.assertIn("to-dos: 6 new", text)
        self.assertEqual(Project.objects.count(), 1)
        self.assertEqual(
            Project.objects.get().memberships.filter(user=self.ada).count(), 1
        )

    def test_dry_run(self):
        text, _make = self.call(
            "--account", "1000", "--project", str(support.PROJECT), "--dry-run"
        )
        self.assertIn("Dry run", text)
        self.assertIn("People to create:", text)
        self.assertEqual(Project.objects.count(), 0)

    def test_since_and_user(self):
        self.call(
            "--account",
            "1000",
            "--project",
            str(support.PROJECT),
            "--since",
            "2026-02-05",
            "--user",
            "ada@example.org",
        )
        self.assertFalse(Item.objects.filter(title="Camp rules").exists())

    def added_meanwhile(self, address):
        """Somebody with ``address`` added in Biwak after the run read
        everybody, just before it creates Bob"""
        original = Importer._create_person

        def create_person(importer, email, *args, **kwargs):
            if email == "bob@example.org":
                User.objects.create_user(address, full_name="Bob Example")
            return original(importer, email, *args, **kwargs)

        with (
            mock.patch.object(Importer, "_create_person", create_person),
            self.assertRaisesMessage(
                CommandError,
                "Somebody with the address bob@example.org (capitals don't"
                " count) was added in Biwak meanwhile: run the import again.",
            ),
        ):
            self.call("--account", "1000", "--project", str(support.PROJECT))
        self.assertEqual(User.objects.filter(email__iexact=address).count(), 1)

    def test_somebody_added_meanwhile_in_other_case(self):
        """The run stops saying so, not with a traceback (decided 2026-12-04
        by the user, verification round 15's risks)"""
        self.added_meanwhile("Bob@example.org")

    def test_somebody_added_meanwhile_with_the_same_address(self):
        self.added_meanwhile("bob@example.org")

    def test_full(self):
        args = ("--account", "1000", "--project", str(support.PROJECT))
        self.call(*args)
        text, _make = self.call(*args)
        self.assertIn("to-dos: 0 new, 0 updated, 6 unchanged", text)
        text, _make = self.call(*args, "--full")
        self.assertIn("to-dos: 0 new, 6 updated", text)
        self.assertNotIn("unchanged", text)

    def test_include_disabled(self):
        dock = self.client_.data[f"/projects/{support.PROJECT}.json"]["dock"]
        dock[0]["enabled"] = False  # the message board
        args = ("--account", "1000", "--project", str(support.PROJECT))
        text, _make = self.call(*args, "--dry-run")
        self.assertIn('Message board "Message Board": 2 messages', text)
        text, _make = self.call(*args, "--include-disabled")
        self.assertNotIn("Switched off", text)
        self.assertIn("messages: 2 new", text)

    def test_archive(self):
        args = ("--account", "1000", "--project", str(support.PROJECT), "--archive")
        text, _make = self.call(*args, "--dry-run")
        self.assertIn("Projects to archive in Basecamp:\n  Camp kitchen", text)
        self.assertEqual(self.client_.archived_projects, [])

        text, _make = self.call(*args)
        self.assertIn("Projects archived in Basecamp:\n  Camp kitchen", text)
        self.assertEqual(self.client_.archived_projects, [support.PROJECT])

    def test_no_archiving_without_the_option(self):
        self.call("--account", "1000", "--project", str(support.PROJECT))
        self.assertEqual(self.client_.archived_projects, [])

    def test_archived_projects_are_not_archived_again(self):
        self.client_.data[f"/projects/{support.PROJECT}.json"]["status"] = "archived"
        text, _make = self.call(
            "--account", "1000", "--project", str(support.PROJECT), "--archive"
        )
        self.assertNotIn("archived in Basecamp:", text)
        self.assertEqual(self.client_.archived_projects, [])

    def test_a_failed_import_archives_nothing(self):
        def fail(path):
            if path.startswith("/todolists/"):
                raise RuntimeError("Connection lost")

        self.client_.on_request = fail
        with self.assertRaises(RuntimeError):
            self.call(
                "--account", "1000", "--project", str(support.PROJECT), "--archive"
            )
        self.assertEqual(self.client_.archived_projects, [])

    def test_cache_options(self):
        """On by default; --cache-dir elsewhere, --no-cache off (the client
        is a fake: nothing touches a real cache)"""
        args = ["--account", "1000", "--project", str(support.PROJECT)]
        _text, make = self.call(*args, "--cache-dir", "/srv/somewhere")
        make.assert_called_once_with(
            "1000",
            "secret",
            cache_dir="/srv/somewhere",
            answers_max_age=3600,
            renew_token=None,
        )
        _text, make = self.call(*args, "--no-cache")
        make.assert_called_once_with(
            "1000", "secret", cache_dir=None, answers_max_age=3600, renew_token=None
        )
        _text, make = self.call(*args, "--answers-max-age", "0.5")
        self.assertEqual(make.call_args.kwargs["answers_max_age"], 1800)
        with self.assertRaisesMessage(CommandError, "not both"):
            self.call(*args, "--no-cache", "--cache-dir", "/srv/somewhere")

    def test_make_client(self):
        import tempfile

        from biwak.importer.management.commands.import_basecamp import make_client

        with tempfile.TemporaryDirectory() as directory:
            client = make_client("1000", "secret", cache_dir=directory)
            self.assertEqual(str(client.cache.directory), directory)
        self.assertIsNone(make_client("1000", "secret").cache)

    def test_needs_a_token(self):
        with (
            mock.patch.dict("os.environ", {}, clear=False),
            self.assertRaisesMessage(CommandError, "BASECAMP_TOKEN"),
        ):
            import os

            os.environ.pop("BASECAMP_TOKEN", None)
            call_command("import_basecamp", "--account", "1", "--project", "2")

    def test_a_token_command(self):
        """For the token, and again when Basecamp refuses it: run without
        BASECAMP_TOKEN, which the Basecamp CLI would echo"""
        command = "sh -c 'echo ${BASECAMP_TOKEN:-fresh}'"
        _text, make = self.call(
            "--account",
            "1000",
            "--project",
            str(support.PROJECT),
            "--token-command",
            command,
            token=None,
        )
        self.assertEqual(make.call_args.args, ("1000", "fresh"))
        renew = make.call_args.kwargs["renew_token"]
        with mock.patch.dict("os.environ", {"BASECAMP_TOKEN": "stale"}):
            self.assertEqual(renew(), "fresh")
        with self.assertRaisesMessage(CommandError, "--token-command"):
            self.call(
                "--account",
                "1000",
                "--project",
                "1",
                "--token-command",
                "false",
                token=None,
            )

    def test_a_refused_token_stops_the_run(self):
        """What was imported stays; the message says how to go on"""

        def refuse(path):
            if path == "/vaults/400/vaults.json":
                raise client_api.Unauthorized(path)

        self.client_.on_request = refuse
        args = ("--account", "1000", "--project", str(support.PROJECT))
        with self.assertRaisesMessage(CommandError, "--token-command"):
            self.call(*args)
        self.assertEqual(Project.objects.count(), 1)
        with self.assertRaisesMessage(CommandError, "also the one 'echo x' gave"):
            self.call(*args, "--token-command", "echo x")

    def test_needs_a_staff_member_to_run_as(self):
        with self.assertRaisesMessage(CommandError, "No active staff member"):
            self.call(
                "--account",
                "1000",
                "--project",
                str(support.PROJECT),
                "--user",
                "nobody@example.org",
            )
        person("Cleo", client=True)
        with self.assertRaisesMessage(CommandError, "No active staff member"):
            self.call(
                "--account",
                "1000",
                "--project",
                str(support.PROJECT),
                "--user",
                "cleo@example.org",
            )


class SearchTest(ImportCase):
    def found(self, word):
        response = self.client.get("/search/", {"q": word})
        self.assertEqual(response.status_code, 200)
        return {result["item"].title for result in response.context["results"]}

    def test_clients_find_nothing_internal(self):
        self.run_import()
        cleo = User.objects.get(email="cleo@example.org")
        cleo.is_active = True
        cleo.save()
        self.client.force_login(cleo)
        # Internal titles and texts (an answer, a doc, a message)
        for word in [
            "Negotiate",
            "Shopping",
            "salaries",
            "stove",
            "worries",
            "Deep",
            "Raise",
            "Internal in",
            "internal",
        ]:
            with self.subTest(word):
                self.assertEqual(self.found(word), set())
        # What is visible is found, and staff find everything
        self.assertEqual(self.found("giraffe"), {"Buy giraffe food"})
        self.client.force_login(self.ada)
        self.assertEqual(self.found("Negotiate"), {"Negotiate the price"})
        self.assertEqual(self.found("stove"), {"Any worries?"})


class InternalInsideVisibleTest(ImportCase):
    """What was internal inside a container visible to clients goes into an
    internal container of its own (decided 2026-11-21)"""

    def test_a_todo_goes_into_an_internal_list(self):
        self.run_import()
        plan = self.item("Kitchen plan")
        internal = self.item("Kitchen plan (internal)")
        self.assertEqual(internal.kind, Kind.LIST)
        self.assertFalse(internal.is_client_visible)
        self.assertFalse(internal.visible_to_clients)
        todo = self.item("Raise the rate for Cleo")
        self.assertEqual(todo.parent, internal)
        self.assertFalse(todo.is_client_visible)
        self.assertEqual(plan.children.filter(title=todo.title).count(), 0)

    def test_a_doc_goes_into_a_top_level_internal_folder(self):
        self.run_import()
        internal = self.item("Mixed (internal)")
        self.assertEqual(internal.kind, Kind.FOLDER)
        self.assertIsNone(internal.parent)
        self.assertFalse(internal.is_client_visible)
        doc = self.item("Internal in a public folder")
        self.assertEqual(doc.parent, internal)
        self.assertFalse(doc.is_client_visible)

    def test_a_second_run_reuses_them(self):
        self.run_import()
        before = Item.objects.count()
        self.run_import()
        self.assertEqual(Item.objects.count(), before)
        self.assertEqual(
            ImportedObject.objects.filter(
                basecamp_type__in=["Vault::Internal", "Todolist::Internal"]
            ).count(),
            2,
        )
        self.assertEqual(Item.objects.filter(title="Mixed (internal)").count(), 1)

    def test_the_dry_run_lists_them(self):
        report = self.run_import(dry_run=True)
        self.assertEqual(Item.objects.count(), 0)
        self.assertEqual(report.counts["internal folders"]["created"], 1)
        self.assertEqual(report.counts["internal lists"]["created"], 1)
        self.assertEqual(len(report.internal), 2)
        self.assertIn('into folder "Mixed (internal)"', report.as_text())

    def test_clients_see_none_of_it_staff_find_it(self):
        self.run_import()
        cleo = User.objects.get(email="cleo@example.org")
        cleo.is_active = True
        cleo.save()
        titles = [
            "Kitchen plan (internal)",
            "Raise the rate for Cleo",
            "Mixed (internal)",
            "Internal in a public folder",
        ]
        self.client.force_login(cleo)
        for title in titles:
            item = self.item(title)
            self.assertEqual(self.client.get(item.get_absolute_url()).status_code, 404)
            self.assertNotIn(item, Item.objects.visible_to(cleo))
        for word in ["Raise", "Internal in"]:
            response = self.client.get("/search/", {"q": word})
            self.assertEqual(response.context["results"], [])
        self.client.force_login(self.ada)
        for title in titles:
            item = self.item(title)
            self.assertEqual(self.client.get(item.get_absolute_url()).status_code, 200)
        response = self.client.get("/search/", {"q": "Raise"})
        self.assertEqual(
            {r["item"].title for r in response.context["results"]},
            {"Raise the rate for Cleo"},
        )

    def test_a_todo_in_a_group_keeps_its_group(self):
        data = self.client_.data
        grouped = data["/todolists/3014/todos.json"]
        pots = dict(
            grouped[0], id=3016, title="Wash the pots", visible_to_clients=False
        )
        grouped.append(pots)
        self.run_import()
        internal = self.item("Kitchen plan (internal)")
        pots = self.item("Wash the pots")
        self.assertEqual(pots.parent, internal)
        self.assertEqual(pots.todo.group.title, "Week 1")
        self.assertEqual(pots.todo.group.todolist, internal.todolist)
        self.assertEqual(self.item("Peel potatoes").todo.group.title, "Week 1")
        self.assertEqual(internal.todolist.groups.count(), 1)


class MadeVisibleTest(ImportCase):
    """A container made visible in Basecamp: its internal children go into
    the "(internal)" twin also when they're unchanged; an internal answer
    keeps its question internal (decided 2026-11-29 by the user, found in
    verification round 4: they stayed, visible to clients, while the report
    said they went into the twin)"""

    LATER = "2026-03-01T08:00:00.000Z"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def make_visible(self, listing, index, **changes):
        self.client_.data[listing][index] |= {
            "visible_to_clients": True,
            "updated_at": self.LATER,
            **changes,
        }

    def assertInternalIn(self, title, twin):
        item = self.item(title)
        self.assertEqual(item.parent, self.item(twin))
        self.assertFalse(item.is_client_visible)

    def test_a_folder(self):
        self.make_visible("/vaults/400/vaults.json", 1, title="Secret")
        report = self.run_import()
        self.assertTrue(self.item("Secret").is_client_visible)
        self.assertInternalIn("salaries.png", "Secret (internal)")
        self.assertInternalIn("Deeper", "Secret (internal)")
        self.assertFalse(self.item("Deep doc").is_client_visible)
        self.assertIn(
            "file 4201 ('salaries.png') into folder \"Secret (internal)\"",
            report.as_text(),
        )
        self.assertEqual(visibility.check(), [])
        # Said only of what was moved
        report = self.run_import()
        self.assertEqual(report.internal, [])

    def test_a_list(self):
        self.make_visible("/todosets/300/todolists.json", 0)
        report = self.run_import()
        self.assertTrue(self.item("Budget").is_client_visible)
        self.assertInternalIn("Negotiate the price", "Budget (internal)")
        self.assertEqual(len(report.internal), 1)
        self.assertEqual(visibility.check(), [])

    def test_a_question_with_an_internal_answer(self):
        self.make_visible("/questionnaires/500/questions.json", 1)
        report = self.run_import()
        worries = self.item("Any worries?", Kind.QUESTION)
        self.assertFalse(worries.is_client_visible)
        stove = Answer.objects.get(content__contains="stove").item
        self.assertFalse(stove.is_client_visible)
        self.assertIn("Any worries?", "\n".join(report.problems))

    def interrupted(self, path):
        def fail(requested):
            if requested == path:
                raise ConnectionError("down")

        self.client_.on_request = fail
        with self.assertRaises(ConnectionError):
            self.run_import()
        self.client_.on_request = None

    def test_a_list_of_an_interrupted_run(self):
        """A run stopped among the children of a container it made visible:
        the next one goes on with them (decided 2026-11-29 by the user,
        found in verification round 5: they stayed visible to clients for
        good); a dry run knows too"""
        self.make_visible("/todosets/300/todolists.json", 0)
        self.interrupted("/todolists/302/todos.json")
        report = self.run_import(dry_run=True)
        self.assertEqual(len(report.internal), 1)
        self.run_import()
        self.assertTrue(self.item("Budget").is_client_visible)
        self.assertInternalIn("Negotiate the price", "Budget (internal)")
        self.assertEqual(visibility.check(), [])
        mapped = ImportedObject.objects.get(basecamp_type="Todolist", basecamp_id=302)
        self.assertNotIn("made_visible", mapped.done)

    def test_staffs_switch_after_an_interrupted_run(self):
        """A run stopped after switching a container, before storing it as
        read: what Basecamp had is noted with the switch, so staff's switch
        made before the next run stays (found 2026-11-29 in verification
        round 5: the next run followed Basecamp again)"""
        self.make_visible("/todosets/300/todolists.json", 0)
        self.interrupted("/todolists/302/todos.json")
        budget = self.item("Budget")
        self.assertTrue(budget.is_client_visible)
        ops.set_visibility(budget, visible=False, actor=self.ada)
        self.run_import()
        budget.refresh_from_db()
        self.assertFalse(budget.is_client_visible)
        self.assertEqual(visibility.check(), [])

    def test_a_folder_of_an_interrupted_run(self):
        self.make_visible("/vaults/400/vaults.json", 1)
        self.interrupted("/vaults/420/vaults.json")
        self.run_import()
        self.assertTrue(self.item("Private").is_client_visible)
        self.assertInternalIn("salaries.png", "Private (internal)")
        self.assertEqual(visibility.check(), [])

    def test_not_what_staff_moved_out(self):
        """Something staff moved out of the internal container stays where
        they put it (decided 2026-11-29 by the user, found in verification
        round 5: it was pulled into the twin)"""
        secret = self.item("Negotiate the price")
        ops.move_todo(
            secret, todolist=self.item("Kitchen plan"), group=None, actor=self.ada
        )
        salaries = self.item("salaries.png")
        ops.move_item(salaries, parent=self.item("Public"), actor=self.ada)
        self.make_visible("/todosets/300/todolists.json", 0)
        self.make_visible("/vaults/400/vaults.json", 1)
        report = self.run_import()
        said = "\n".join(report.internal)
        self.assertNotIn("salaries.png", said)
        self.assertNotIn("Negotiate the price", said)
        for item, parent in ((secret, "Kitchen plan"), (salaries, "Public")):
            with self.subTest(item.title):
                item.refresh_from_db()
                self.assertEqual(item.parent.title, parent)
        self.assertEqual(visibility.check(), [])

    def test_with_since(self):
        """``--since`` skips unchanged leaves, not the internal children of
        a container made visible (round 4 still open, found 2026-11-29:
        they stayed in it, visible to clients)"""
        self.make_visible("/todosets/300/todolists.json", 0)
        self.make_visible("/vaults/400/vaults.json", 1)
        report = self.run_import(since=at("2026-02-28T00:00:00+00:00"))
        self.assertInternalIn("Negotiate the price", "Budget (internal)")
        self.assertInternalIn("salaries.png", "Private (internal)")
        self.assertEqual(len(report.internal), 3)
        self.assertEqual(visibility.check(), [])

    def test_no_twin_when_staff_moved_everything_out(self):
        """No empty "(internal)" twin when nothing goes into it (found
        2026-11-29 in verification round 5)"""
        ops.move_todo(
            self.item("Negotiate the price"),
            todolist=self.item("Kitchen plan"),
            group=None,
            actor=self.ada,
        )
        for title in ("salaries.png", "Deeper"):
            ops.move_item(self.item(title), parent=self.item("Public"), actor=self.ada)
        self.make_visible("/todosets/300/todolists.json", 0)
        self.make_visible("/vaults/400/vaults.json", 1)
        report = self.run_import()
        self.assertEqual(report.internal, [])
        for title in ("Budget (internal)", "Private (internal)"):
            with self.subTest(title):
                self.assertFalse(Item.objects.filter(title=title).exists())
        self.assertEqual(visibility.check(), [])
        # Something new and internal makes it
        self.client_.data["/todolists/302/todos.json"].append(
            dict(
                self.client_.data["/todolists/302/todos.json"][0],
                id=3029,
                title="Count the coins",
            )
        )
        self.run_import()
        self.assertInternalIn("Count the coins", "Budget (internal)")


class InternalRenamedTest(ImportCase):
    """The internal twins follow renames of their originals in Basecamp
    (found 2026-11-28 in verification round 1: they kept the old names, and
    a renamed group got a second one)"""

    LATER = "2026-03-01T08:00:00.000Z"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        grouped = cls.client_.data["/todolists/3014/todos.json"]
        grouped.append(
            dict(grouped[0], id=3016, title="Wash the pots", visible_to_clients=False)
        )
        cls.import_once()

    def rename(self, rec, title):
        rec |= {"title": title, "name": title, "updated_at": self.LATER}

    def test_a_list_and_its_group(self):
        data = self.client_.data
        self.rename(data["/todosets/300/todolists.json"][1], "Kitchen")
        self.rename(data["/todolists/301/groups.json"][0], "First week")
        self.run_import()
        internal = self.item("Kitchen (internal)")
        self.assertEqual(
            list(internal.todolist.groups.values_list("title", flat=True)),
            ["First week"],
        )
        pots = self.item("Wash the pots")
        self.assertEqual(pots.parent, internal)
        self.assertEqual(pots.todo.group.title, "First week")
        event = Event.objects.filter(item=internal, action=Action.EDITED).get()
        self.assertIsNone(event.actor)
        self.assertEqual(event.created_at, at("2026-03-01T08:00:00+00:00"))

    def test_a_folder(self):
        data = self.client_.data
        self.rename(data["/vaults/400/vaults.json"][2], "Shared")
        self.run_import()
        self.assertEqual(self.item("Shared (internal)").kind, Kind.FOLDER)
        self.assertEqual(
            self.item("Internal in a public folder").parent,
            self.item("Shared (internal)"),
        )
        # The folder itself too, like lists
        self.assertEqual(self.item("Shared").kind, Kind.FOLDER)


class InternalTwinTrashTest(ImportCase):
    """An "(internal)" twin follows its original into the trash and back,
    trashed in Biwak or in Basecamp (decided 2026-11-28 by the user; found
    2026-11-28 in the verification's risks: trashing a list or folder in
    Basecamp left its twin, with what was internal, active)"""

    LATER = "2026-03-01T08:00:00.000Z"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def trash_in_basecamp(self, listing, index, bc_type):
        rec = self.client_.data[listing].pop(index)
        rec |= {"status": "trashed", "updated_at": self.LATER}
        key = (
            f"/projects/recordings.json?bucket={support.PROJECT}"
            f"&status=trashed&type={bc_type}"
        )
        self.client_.data.setdefault(key, []).append(rec)
        return rec

    def assertTrashedWith(self, twin, original):
        twin.refresh_from_db()
        original.refresh_from_db()
        self.assertEqual(
            (twin.status, twin.trashed_at), (Status.TRASHED, original.trashed_at)
        )

    def test_a_list_trashed_in_basecamp(self):
        self.trash_in_basecamp("/todosets/300/todolists.json", 1, "Todolist")
        self.run_import()
        plan, twin = self.item("Kitchen plan"), self.item("Kitchen plan (internal)")
        self.assertTrashedWith(twin, plan)
        self.assertEqual(self.item("Raise the rate for Cleo").status, Status.TRASHED)
        event = Event.objects.get(item=twin, action=Action.TRASHED)
        self.assertEqual(
            (event.actor, event.created_at, event.data["imported"]),
            (None, at("2026-03-01T08:00:00+00:00"), "basecamp"),
        )

    def test_a_folder_trashed_in_basecamp(self):
        self.trash_in_basecamp("/vaults/400/vaults.json", 2, "Vault")
        self.run_import()
        self.assertTrashedWith(self.item("Mixed (internal)"), self.item("Mixed"))
        self.assertEqual(
            self.item("Internal in a public folder").status, Status.TRASHED
        )

    def test_trashed_and_restored_in_biwak(self):
        for title in ("Kitchen plan", "Mixed"):
            with self.subTest(title):
                original = self.item(title)
                twin = self.item(f"{title} (internal)")
                ops.trash(original, actor=self.ada)
                self.assertTrashedWith(twin, original)
                event = Event.objects.filter(item=twin, action=Action.TRASHED).get()
                self.assertEqual(event.actor, self.ada)
                ops.restore(self.item(title), actor=self.ada)
                twin.refresh_from_db()
                self.assertEqual(twin.status, Status.ACTIVE)
                self.assertEqual(
                    Event.objects.get(item=twin, action=Action.RESTORED).actor,
                    self.ada,
                )

    def test_a_twin_trashed_on_its_own_stays(self):
        twin = self.item("Kitchen plan (internal)")
        ops.trash(twin, actor=self.ada)
        twin.refresh_from_db()
        trashed_at = twin.trashed_at
        plan = self.item("Kitchen plan")
        ops.trash(plan, actor=self.ada)
        ops.restore(self.item("Kitchen plan"), actor=self.ada)
        twin.refresh_from_db()
        self.assertEqual((twin.status, twin.trashed_at), (Status.TRASHED, trashed_at))

    def test_restored_in_basecamp(self):
        listing = "/todosets/300/todolists.json"
        rec = self.trash_in_basecamp(listing, 1, "Todolist")
        self.run_import()
        key = (
            f"/projects/recordings.json?bucket={support.PROJECT}"
            "&status=trashed&type=Todolist"
        )
        self.client_.data[key].remove(rec)
        self.client_.data[listing].append(
            rec | {"status": "active", "updated_at": "2026-03-02T08:00:00.000Z"}
        )
        self.run_import()
        self.assertEqual(self.item("Kitchen plan (internal)").status, Status.ACTIVE)
        self.assertEqual(self.item("Raise the rate for Cleo").status, Status.ACTIVE)

    def test_the_originals_only(self):
        # Trashing the twin leaves its original alone
        ops.trash(self.item("Kitchen plan (internal)"), actor=self.ada)
        self.assertEqual(self.item("Kitchen plan").status, Status.ACTIVE)


class NewTwinInTrashTest(ImportCase):
    """The "(internal)" twin made for a list or folder in Biwak's trash is
    in the trash with it (found 2026-11-28 in the verification's risks: an
    internal to-do went into an active twin)"""

    def assertTrashedWith(self, item, original):
        item.refresh_from_db()
        self.assertEqual(
            (item.status, item.trashed_at), (Status.TRASHED, original.trashed_at)
        )

    def test_a_todo(self):
        todos = self.client_.data["/todolists/301/todos.json"]
        leaky = todos.pop(1)
        self.run_import()
        self.assertFalse(Item.objects.filter(title="Kitchen plan (internal)").exists())
        plan = self.item("Kitchen plan")
        ops.trash(plan, actor=self.ada)
        plan.refresh_from_db()
        todos.append(leaky)
        self.run_import()
        twin = self.item("Kitchen plan (internal)")
        self.assertTrashedWith(twin, plan)
        self.assertTrashedWith(self.item("Raise the rate for Cleo"), plan)
        ops.restore(plan, actor=self.ada)
        self.assertEqual(self.item("Raise the rate for Cleo").status, Status.ACTIVE)

    def test_a_doc(self):
        self.run_import()
        public = self.item("Public")
        ops.trash(public, actor=self.ada)
        public.refresh_from_db()
        docs = self.client_.data["/vaults/410/documents.json"]
        docs.append(
            docs[0] | {"id": 4199, "title": "Secret doc", "visible_to_clients": False}
        )
        self.run_import()
        self.assertTrashedWith(self.item("Public (internal)"), public)
        self.assertTrashedWith(self.item("Secret doc"), public)


class ListMergedTest(ImportCase):
    """An imported list merged in Biwak (specs/merging-lists.md): only the
    emptied source goes to the trash, not its "(internal)" twin (decided
    2026-12-02, verification round 12)"""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def assertActive(self, *titles):
        for title in titles:
            with self.subTest(title):
                self.assertEqual(self.item(title).status, Status.ACTIVE)

    def test_the_twin_stays(self):
        ops.merge_list(
            self.item("Kitchen plan"), into=self.item("Budget"), actor=self.ada
        )
        self.assertEqual(self.item("Kitchen plan").status, Status.TRASHED)
        self.assertActive("Kitchen plan (internal)", "Raise the rate for Cleo")

    def test_into_its_twin(self):
        ops.merge_list(
            self.item("Kitchen plan"),
            into=self.item("Kitchen plan (internal)"),
            actor=self.ada,
        )
        self.assertEqual(self.item("Kitchen plan").status, Status.TRASHED)
        self.assertActive(
            "Kitchen plan (internal)", "Raise the rate for Cleo", "Buy giraffe food"
        )

    def test_its_twin_into_it(self):
        ops.merge_list(
            self.item("Kitchen plan (internal)"),
            into=self.item("Kitchen plan"),
            actor=self.ada,
        )
        self.assertEqual(self.item("Kitchen plan (internal)").status, Status.TRASHED)
        self.assertActive("Kitchen plan", "Raise the rate for Cleo")


class ListMergedLaterTest(ImportCase):
    """A later run follows a list merged in Biwak into the target, as it
    follows a merged project (decided 2026-12-02, verification round 12:
    it moved the merged to-dos back into the trashed source, and new ones
    landed in the trash)"""

    LATER = "2026-03-01T08:00:00.000Z"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def merge(self, source, target):
        ops.merge_list(self.item(source), into=self.item(target), actor=self.ada)

    def assertIn_(self, title, todolist, *, group=None):
        item = self.item(title)
        self.assertEqual(
            (item.parent, item.status, item.is_client_visible),
            (todolist, Status.ACTIVE, todolist.is_client_visible),
        )
        self.assertEqual(
            item.todo.group.title if item.todo.group else None, group, title
        )

    def change(self, listing, index, **fields):
        self.client_.data[listing][index] |= {"updated_at": self.LATER, **fields}

    def add(self, listing, index, bc_id, title, **fields):
        todos = self.client_.data[listing]
        todos.append(
            todos[index]
            | {"id": bc_id, "title": title, "updated_at": self.LATER, **fields}
        )

    def test_unchanged(self):
        self.merge("Kitchen plan", "Budget")
        budget = self.item("Budget")
        report = self.run_import()
        self.assertEqual(report.trashed, [])
        self.assertIn_("Buy giraffe food", budget)
        self.assertIn_("Peel potatoes", budget, group="Week 1")
        self.assertIn_("Pick a camp date", budget)
        # The twin stays as it was
        self.assertIn_("Raise the rate for Cleo", self.item("Kitchen plan (internal)"))
        self.assertEqual(self.item("Kitchen plan").status, Status.TRASHED)
        self.assertEqual(visibility.check(), [])

    def test_changed_and_new(self):
        self.merge("Kitchen plan", "Budget")
        budget = self.item("Budget")
        self.change("/todolists/301/todos.json", 0, title="Buy more giraffe food")
        self.change("/todolists/3014/todos.json", 0, title="Peel more potatoes")
        self.add("/todolists/301/todos.json", 0, 3091, "Wash the pots")
        self.add("/todolists/3014/todos.json", 0, 3092, "Dry the pots")
        # Internal in Basecamp: the target is internal, so it goes there
        self.add(
            "/todolists/301/todos.json",
            1,
            3093,
            "Hide the receipts",
            visible_to_clients=False,
        )
        report = self.run_import()
        self.assertEqual(report.trashed, [])
        self.assertIn_("Buy more giraffe food", budget)
        self.assertIn_("Peel more potatoes", budget, group="Week 1")
        self.assertIn_("Wash the pots", budget)
        self.assertIn_("Dry the pots", budget, group="Week 1")
        self.assertIn_("Hide the receipts", budget)
        self.assertEqual(self.item("Kitchen plan").status, Status.TRASHED)
        self.assertFalse(Item.objects.filter(parent=self.item("Kitchen plan")).exists())
        self.assertEqual(visibility.check(), [])

    def test_basecamp_changes_the_list(self):
        """The list's own fields stay the target's: renamed, made visible,
        archived or trashed in Basecamp, the target isn't"""
        self.merge("Kitchen plan", "Budget")
        lists = self.client_.data["/todosets/300/todolists.json"]
        lists[0] |= {"title": "Spending", "updated_at": self.LATER}
        plan = lists.pop(1)
        plan |= {"status": "trashed", "updated_at": self.LATER}
        key = (
            f"/projects/recordings.json?bucket={support.PROJECT}"
            "&status=trashed&type=Todolist"
        )
        self.client_.data.setdefault(key, []).append(plan)
        self.run_import()
        budget = self.item("Spending")
        self.assertEqual(budget.status, Status.ACTIVE)
        self.assertFalse(budget.is_client_visible)
        self.assertIn_("Buy giraffe food", budget)
        self.assertIn_("Peel potatoes", budget, group="Week 1")

    def trash_in_basecamp(self, index):
        lists = self.client_.data["/todosets/300/todolists.json"]
        rec = lists.pop(index)
        rec |= {"status": "trashed", "updated_at": self.LATER}
        key = (
            f"/projects/recordings.json?bucket={support.PROJECT}"
            "&status=trashed&type=Todolist"
        )
        self.client_.data.setdefault(key, []).append(rec)
        return rec

    def test_trashed_in_basecamp_takes_its_twin(self):
        """The twin wasn't merged: it follows Basecamp's trashing and
        restoring of its original all the same, the merged to-dos stay in
        the target (decided 2026-12-02, verification round 13)"""
        self.merge("Kitchen plan", "Budget")
        budget = self.item("Budget")
        rec = self.trash_in_basecamp(1)
        dry = self.run_import(dry_run=True)
        self.assertEqual(self.item("Kitchen plan (internal)").status, Status.ACTIVE)
        report = self.run_import()
        self.assertEqual(dry.trashed, report.trashed)
        self.assertEqual(report.trashed, ["list: Kitchen plan (internal)"])
        self.assertEqual(self.item("Kitchen plan (internal)").status, Status.TRASHED)
        self.assertEqual(self.item("Raise the rate for Cleo").status, Status.TRASHED)
        self.assertActive("Budget")
        self.assertIn_("Buy giraffe food", budget)
        self.assertEqual(visibility.check(), [])
        # Restored in Basecamp: it comes back
        trashed = self.client_.data[
            f"/projects/recordings.json?bucket={support.PROJECT}"
            "&status=trashed&type=Todolist"
        ]
        trashed.remove(rec)
        rec |= {"status": "active", "updated_at": "2026-03-02T08:00:00.000Z"}
        self.client_.data["/todosets/300/todolists.json"].append(rec)
        report = self.run_import()
        self.assertEqual(report.restored, ["list: Kitchen plan (internal)"])
        self.assertActive("Kitchen plan (internal)", "Raise the rate for Cleo")
        self.assertEqual(self.item("Kitchen plan").status, Status.TRASHED)

    def test_merged_into_a_twin_trashed_with_its_original(self):
        """A list merged into a twin is trashed with the twin's original,
        as the twin follows it, and comes back with it (decided 2026-12-02,
        verification round 13)"""
        self.merge("Budget", "Kitchen plan (internal)")
        twin = self.item("Kitchen plan (internal)")
        rec = self.trash_in_basecamp(1)
        self.run_import()
        for title in ("Kitchen plan", "Kitchen plan (internal)"):
            self.assertEqual(self.item(title).status, Status.TRASHED, title)
        for title in ("Negotiate the price", "Raise the rate for Cleo"):
            self.assertEqual(self.item(title).status, Status.TRASHED, title)
        # Restored in Basecamp
        trashed = self.client_.data[
            f"/projects/recordings.json?bucket={support.PROJECT}"
            "&status=trashed&type=Todolist"
        ]
        trashed.remove(rec)
        rec |= {"status": "active", "updated_at": "2026-03-02T08:00:00.000Z"}
        self.client_.data["/todosets/300/todolists.json"].append(rec)
        report = self.run_import()
        self.assertEqual(report.restored, ["list: Kitchen plan"])
        self.assertActive("Kitchen plan", "Kitchen plan (internal)")
        self.assertIn_("Negotiate the price", twin)
        self.assertIn_("Raise the rate for Cleo", twin)
        self.assertEqual(visibility.check(), [])

    def test_into_its_twin_trashed_in_basecamp(self):
        """Merged into its own twin, the list trashed and restored in
        Basecamp doesn't change the target: the twin and what the merge
        brought stay (decided 2026-12-03, verification round 14)"""
        self.merge("Kitchen plan", "Kitchen plan (internal)")
        rec = self.trash_in_basecamp(1)
        dry = self.run_import(dry_run=True)
        report = self.run_import()
        self.assertEqual((dry.trashed, report.trashed), ([], []))
        self.assertActive(
            "Kitchen plan (internal)", "Buy giraffe food", "Raise the rate for Cleo"
        )
        trashed = self.client_.data[
            f"/projects/recordings.json?bucket={support.PROJECT}"
            "&status=trashed&type=Todolist"
        ]
        trashed.remove(rec)
        rec |= {"status": "active", "updated_at": "2026-03-02T08:00:00.000Z"}
        self.client_.data["/todosets/300/todolists.json"].append(rec)
        report = self.run_import()
        self.assertEqual(report.restored, [])
        self.assertActive("Kitchen plan (internal)", "Buy giraffe food")
        self.assertEqual(self.item("Kitchen plan").status, Status.TRASHED)

    def test_moved_merged_and_trashed_in_basecamp(self):
        """Moved to another project and merged there, the list trashed in
        Basecamp leaves its twin in the first project, as without the
        merge (decided 2026-12-03, verification round 14)"""
        zoo = project_ops.create_project(name="Zoo", actor=self.ada)
        enclosures = ops.create_list(
            project=zoo, title="Enclosures", creator=self.ada, visible=True
        )
        ops.move_to_project(self.item("Kitchen plan"), project=zoo, actor=self.ada)
        self.merge("Kitchen plan", "Enclosures")
        self.trash_in_basecamp(1)
        report = self.run_import()
        self.assertEqual(report.trashed, [])
        self.assertActive("Kitchen plan (internal)", "Raise the rate for Cleo")
        enclosures.refresh_from_db()
        self.assertEqual(enclosures.status, Status.ACTIVE)

    def test_renamed_in_basecamp(self):
        self.merge("Kitchen plan", "Budget")
        self.client_.data["/todosets/300/todolists.json"][1] |= {
            "title": "Cooking plan",
            "updated_at": self.LATER,
        }
        self.run_import()
        self.assertEqual(self.item("Budget").status, Status.ACTIVE)
        # The twin follows its original's name as before
        self.assertActive("Cooking plan (internal)")

    def test_made_internal_in_a_merged_list_moved_away(self):
        """A to-do of two imported lists merged, the target moved to another
        project in Biwak, moved by Basecamp into an internal list: into the
        twin of the target's own Basecamp list there, not of the merged one
        (found 2026-12-02 among verification round 13's risks)"""
        zoo = project_ops.create_project(name="Zoo", actor=self.ada)
        budget = self.item("Budget")
        ops.set_visibility(budget, visible=True, actor=self.ada)
        self.merge("Kitchen plan", "Budget")
        ops.move_to_project(self.item("Budget"), project=zoo, actor=self.ada)
        food = self.item("Buy giraffe food")
        self.assertEqual((food.project, food.is_client_visible), (zoo, True))
        data = self.client_.data
        data["/todolists/303/todos.json"] = [
            data["/todolists/301/todos.json"].pop(0)
            | {
                "parent": {"id": 303, "type": "Todolist", "title": "Old ideas"},
                "visible_to_clients": False,
                "updated_at": self.LATER,
            }
        ]
        report = self.run_import()
        food.refresh_from_db()
        self.assertEqual(
            (food.parent.title, food.project, food.is_client_visible),
            ("Budget (internal)", zoo, False),
        )
        self.assertIn(
            "to-do 3011 ('Buy giraffe food') into list \"Budget (internal)\"",
            report.as_text(),
        )
        self.assertEqual(visibility.check(), [])

    def test_merged_back(self):
        """Merged back into its own list (restored from the trash), the
        list's mapping is its own again: Basecamp's renames are followed
        (decided 2026-12-02, verification round 13)"""
        self.merge("Kitchen plan", "Budget")
        ops.restore(self.item("Kitchen plan"), actor=self.ada)
        self.merge("Budget", "Kitchen plan")
        mapped = ImportedObject.objects.get(basecamp_type="Todolist", basecamp_id=301)
        self.assertNotIn("merged_from", mapped.done)
        # Budget's mapping is the merge's
        self.assertIn(
            "merged_from",
            ImportedObject.objects.get(basecamp_type="Todolist", basecamp_id=302).done,
        )
        self.client_.data["/todosets/300/todolists.json"][1] |= {
            "title": "Cooking plan",
            "updated_at": self.LATER,
        }
        self.run_import()
        self.assertActive("Cooking plan", "Cooking plan (internal)")
        self.assertIn_("Buy giraffe food", self.item("Cooking plan"))

    def assertActive(self, *titles):
        for title in titles:
            self.assertEqual(self.item(title).status, Status.ACTIVE, title)

    def test_into_its_twin(self):
        """Everything of the list goes into the twin, which stays internal"""
        self.merge("Kitchen plan", "Kitchen plan (internal)")
        twin = self.item("Kitchen plan (internal)")
        self.change("/todolists/3014/todos.json", 0, title="Peel more potatoes")
        self.add("/todolists/301/todos.json", 0, 3091, "Wash the pots")
        self.add(
            "/todolists/301/todos.json",
            1,
            3093,
            "Hide the receipts",
            visible_to_clients=False,
        )
        report = self.run_import()
        self.assertEqual(report.trashed, [])
        self.assertFalse(twin.is_client_visible)
        for title in ("Buy giraffe food", "Wash the pots", "Hide the receipts"):
            self.assertIn_(title, twin)
        self.assertIn_("Raise the rate for Cleo", twin)
        self.assertIn_("Peel more potatoes", twin, group="Week 1")
        self.assertEqual(
            Item.objects.filter(title__startswith="Kitchen plan").count(), 2
        )
        self.assertEqual(visibility.check(), [])

    def test_its_twin_into_it(self):
        """The twin's mapping goes to the list that stays: internal to-dos
        go there, no new twin is made"""
        self.merge("Kitchen plan (internal)", "Kitchen plan")
        plan = self.item("Kitchen plan")
        self.change(
            "/todolists/301/todos.json", 1, title="Raise the rate for Cleo again"
        )
        self.add(
            "/todolists/301/todos.json",
            1,
            3093,
            "Hide the receipts",
            visible_to_clients=False,
        )
        report = self.run_import()
        self.assertEqual(report.trashed, [])
        self.assertTrue(plan.is_client_visible)
        self.assertIn_("Raise the rate for Cleo again", plan)
        self.assertIn_("Hide the receipts", plan)
        self.assertIn_("Buy giraffe food", plan)
        self.assertEqual(self.item("Kitchen plan (internal)").status, Status.TRASHED)
        self.assertEqual(
            Item.objects.filter(title__startswith="Kitchen plan").count(), 2
        )
        # Renamed in Basecamp: the list that stays isn't called "(internal)"
        self.client_.data["/todosets/300/todolists.json"][1] |= {
            "title": "Cooking plan",
            "updated_at": "2026-03-02T08:00:00.000Z",
        }
        self.run_import()
        self.assertActive("Cooking plan")

    def test_its_twin_into_another_visible_list(self):
        """The twin merged into a visible list other than its original:
        Basecamp's new and changed internal to-dos go into a new
        "(internal)" twin of the target, not visible to clients there
        (decided 2026-12-02, verification round 13)"""
        menu = ops.create_list(
            project=self.project, title="Menu", creator=self.ada, visible=True
        )
        self.merge("Kitchen plan (internal)", "Menu")
        self.change(
            "/todolists/301/todos.json", 1, title="Raise the rate for Cleo again"
        )
        self.add(
            "/todolists/301/todos.json",
            1,
            3093,
            "Hide the receipts",
            visible_to_clients=False,
        )
        dry = self.run_import(dry_run=True)
        self.assertFalse(Item.objects.filter(title="Menu (internal)").exists())
        report = self.run_import()
        self.assertEqual(dry.internal, report.internal)
        self.assertEqual(report.trashed, [])
        twin = self.item("Menu (internal)")
        self.assertFalse(twin.is_client_visible)
        self.assertEqual(twin.project, menu.project)
        self.assertIn_("Raise the rate for Cleo again", twin)
        self.assertIn_("Hide the receipts", twin)
        self.assertIn_("Buy giraffe food", self.item("Kitchen plan"))
        self.assertEqual(visibility.check(), [])
        # A later run goes on there, no other twin is made
        self.add(
            "/todolists/301/todos.json",
            1,
            3094,
            "Shred the receipts",
            visible_to_clients=False,
        )
        # Named after the target: Basecamp's rename of the original doesn't
        # rename it
        self.client_.data["/todosets/300/todolists.json"][1] |= {
            "title": "Cooking plan",
            "updated_at": self.LATER,
        }
        self.run_import()
        self.assertIn_("Shred the receipts", twin)
        self.assertEqual(
            Item.objects.filter(title__endswith="(internal)", kind=Kind.LIST).count(),
            2,
        )
        self.assertActive("Menu (internal)", "Cooking plan")

    def test_after_the_source_is_purged(self):
        """The trashed source deleted for good after 30 days: still followed"""
        self.merge("Kitchen plan", "Budget")
        self.item("Kitchen plan").delete()
        self.add("/todolists/301/todos.json", 0, 3091, "Wash the pots")
        self.run_import()
        self.assertIn_("Wash the pots", self.item("Budget"))

    def merged_during_run(self, source, target, *, at_todo=None):
        """``source`` merged into ``target`` in Biwak just as the run comes
        to list 301 (or to the to-do ``at_todo``)"""
        merged = []

        def merge():
            if not merged:
                merged.append(True)
                ops.merge_list(
                    Item.objects.get(title=source),
                    into=Item.objects.get(title=target),
                    actor=self.ada,
                )

        todolist, todo = Importer._todolist, Importer._todo

        def todolist_(importer, rec, project):
            if rec["id"] == 301 and at_todo is None:
                merge()
            return todolist(importer, rec, project)

        def todo_(importer, rec, *args):
            if rec["id"] == at_todo:
                merge()
            return todo(importer, rec, *args)

        stack = ExitStack()
        stack.enter_context(mock.patch.object(Importer, "_todolist", todolist_))
        stack.enter_context(mock.patch.object(Importer, "_todo", todo_))
        return stack

    def test_merged_during_a_run(self):
        """Followed as if merged before the run (decided 2026-12-03 by the
        user, verification round 14: changed and new to-dos went into the
        trashed source)"""
        budget = self.item("Budget")
        self.change("/todolists/301/todos.json", 0, title="Buy more giraffe food")
        self.add("/todolists/301/todos.json", 0, 3091, "Wash the pots")
        self.change("/todolists/3014/todos.json", 0, title="Peel more potatoes")
        with self.merged_during_run("Kitchen plan", "Budget"):
            report = self.run_import()
        self.assertEqual(report.trashed, [])
        self.assertIn_("Buy more giraffe food", budget)
        self.assertIn_("Wash the pots", budget)
        self.assertIn_("Peel more potatoes", budget, group="Week 1")
        self.assertFalse(Item.objects.filter(parent=self.item("Kitchen plan")).exists())
        self.assertIn(
            MERGED_FROM,
            ImportedObject.objects.get(basecamp_type="Todolist", basecamp_id=301).done,
        )
        self.run_import()
        self.assertIn_("Buy more giraffe food", budget)
        self.assertIn_("Wash the pots", budget)
        self.assertEqual(visibility.check(), [])

    def test_merged_during_a_run_its_groups(self):
        """Its groups, merged along, aren't taken for moved back by
        Basecamp"""
        budget = self.item("Budget")
        self.change("/todolists/3014/todos.json", 0, title="Peel more potatoes")
        with self.merged_during_run("Kitchen plan", "Budget"):
            self.run_import()
        self.assertIn_("Peel more potatoes", budget, group="Week 1")
        self.assertEqual(Group.objects.get(title="Week 1").todolist_id, budget.pk)
        self.assertEqual(visibility.check(), [])

    def test_merged_during_a_run_changed_in_basecamp(self):
        """Basecamp's change of the list itself doesn't change the target,
        and its mapping keeps the merge's note (verification round 14:
        written back without it)"""
        budget = self.item("Budget")
        ops.set_visibility(budget, visible=True, actor=self.ada)
        self.client_.data["/todosets/300/todolists.json"][1] |= {
            "visible_to_clients": False,
            "updated_at": self.LATER,
        }
        with self.merged_during_run("Kitchen plan", "Budget"):
            self.run_import()
        mapped = ImportedObject.objects.get(basecamp_type="Todolist", basecamp_id=301)
        self.assertEqual(mapped.object_id, budget.pk)
        self.assertIn(MERGED_FROM, mapped.done)
        budget.refresh_from_db()
        self.assertTrue(budget.is_client_visible)
        self.assertIn_("Buy giraffe food", budget)
        self.assertEqual(visibility.check(), [])

    def test_merged_during_its_to_dos_changed_in_basecamp(self):
        """Merged after the run changed the list: what the run notes on the
        list's mapping afterwards keeps the merge's note"""
        self.client_.data["/todosets/300/todolists.json"][1] |= {
            "visible_to_clients": False,
            "updated_at": self.LATER,
        }
        with self.merged_during_run("Kitchen plan", "Budget", at_todo=3011):
            self.run_import()
        mapped = ImportedObject.objects.get(basecamp_type="Todolist", basecamp_id=301)
        self.assertEqual(mapped.object_id, self.item("Budget").pk)
        self.assertIn(MERGED_FROM, mapped.done)
        self.assertEqual(visibility.check(), [])

    def test_merged_while_made_visible(self):
        """Merged while the run takes the internal to-dos of a list made
        visible in Basecamp into its twin: its mapping keeps the merge's
        note when the run notes it's done with them"""
        self.client_.data["/todosets/300/todolists.json"][0] |= {
            "visible_to_clients": True,
            "updated_at": self.LATER,
        }
        with self.merged_during_run("Budget", "Kitchen plan", at_todo=3021):
            self.run_import()
        mapped = ImportedObject.objects.get(basecamp_type="Todolist", basecamp_id=302)
        self.assertEqual(mapped.object_id, self.item("Kitchen plan").pk)
        self.assertIn(MERGED_FROM, mapped.done)
        self.assertFalse(self.item("Negotiate the price").is_client_visible)
        self.assertEqual(visibility.check(), [])

    def test_its_twin_merged_into_a_visible_list_during_a_run(self):
        """The twin merged into a visible list after the run used it: the
        next new internal to-do goes into the target's new twin, not into
        the trashed twin, nor into the visible target"""
        ops.create_list(
            project=self.project, title="Menu", creator=self.ada, visible=True
        )
        self.add(
            "/todolists/301/todos.json",
            1,
            3093,
            "Hide the receipts",
            visible_to_clients=False,
        )
        self.change(
            "/todolists/301/todos.json", 1, title="Raise the rate for Cleo again"
        )
        with self.merged_during_run("Kitchen plan (internal)", "Menu", at_todo=3093):
            report = self.run_import()
        self.assertIn_("Hide the receipts", self.item("Menu (internal)"))
        # Counted and named once
        self.assertEqual(report.counts["to-dos"]["created"], 1)
        self.assertEqual(
            [line for line in report.internal if "Hide the receipts" in line],
            ["to-do 3093 ('Hide the receipts') into list \"Kitchen plan (internal)\""],
        )
        self.assertEqual(
            self.item("Raise the rate for Cleo again").parent.title, "Menu"
        )
        self.assertEqual(visibility.check(), [])

    def test_its_twin_into_an_imported_visible_list(self):
        """The target's own to-dos go on into it, its new twin takes only
        the twin's"""
        budget = self.item("Budget")
        ops.set_visibility(budget, visible=True, actor=self.ada)
        self.merge("Kitchen plan (internal)", "Budget")
        self.add(
            "/todolists/301/todos.json",
            1,
            3093,
            "Hide the receipts",
            visible_to_clients=False,
        )
        self.add(
            "/todolists/302/todos.json",
            0,
            3094,
            "Count the coins",
            visible_to_clients=True,
        )
        self.run_import()
        self.assertIn_("Hide the receipts", self.item("Budget (internal)"))
        self.assertIn_("Count the coins", budget)
        self.assertEqual(visibility.check(), [])

    def test_its_twin_into_a_visible_list_after_a_stop(self):
        """A run stopped before the target's new twin was written makes it
        in the next one (found 2026-12-03 among verification round 14's
        risks: the twin's mapping was deleted before its transaction, the
        next run made "Kitchen plan (internal)" again)"""
        ops.create_list(
            project=self.project, title="Menu", creator=self.ada, visible=True
        )
        self.merge("Kitchen plan (internal)", "Menu")
        self.add(
            "/todolists/301/todos.json",
            1,
            3093,
            "Hide the receipts",
            visible_to_clients=False,
        )
        with stopped_at_twin() as stopped, self.assertRaises(ConnectionError):
            self.run_import()
        self.assertEqual(stopped, ["Todolist::Internal"])
        self.run_import()
        self.assertIn_("Hide the receipts", self.item("Menu (internal)"))
        self.assertEqual(
            Item.objects.filter(title="Kitchen plan (internal)").count(), 1
        )
        self.assertEqual(visibility.check(), [])

    def test_its_twin_into_a_visible_list_after_an_unchanged_one(self):
        """A new internal to-do listed after an unchanged internal one goes
        into the target's new twin, not into the visible target (found
        2026-12-03 among verification round 14's risks: the run kept the
        target for the twin)"""
        ops.create_list(
            project=self.project, title="Menu", creator=self.ada, visible=True
        )
        self.merge("Kitchen plan (internal)", "Menu")
        self.add(
            "/todolists/301/todos.json",
            1,
            3093,
            "Hide the receipts",
            visible_to_clients=False,
        )
        self.run_import()
        self.assertIn_("Hide the receipts", self.item("Menu (internal)"))
        self.assertFalse(self.item("Hide the receipts").is_client_visible)
        self.assertEqual(visibility.check(), [])

    def test_internal_list_into_a_visible_one_during_a_run(self):
        """An internal list merged into a visible one while the run works
        in it: its changed and new internal to-dos go into its "(internal)"
        twin, as if merged before the run (found 2026-12-04 in
        verification round 15: they went into the visible list)"""
        ops.create_list(
            project=self.project, title="Menu", creator=self.ada, visible=True
        )
        self.change("/todolists/302/todos.json", 0, title="Negotiate a better price")
        self.add("/todolists/302/todos.json", 0, 3095, "Hide the receipts")
        self.add(
            "/todolists/302/todos.json",
            0,
            3096,
            "Count the coins",
            visible_to_clients=True,
        )
        with self.merged_during_run("Budget", "Menu", at_todo=3021):
            self.run_import()
        twin = self.item("Budget (internal)")
        self.assertIn_("Negotiate a better price", twin)
        self.assertIn_("Hide the receipts", twin)
        self.assertIn_("Count the coins", self.item("Menu"))
        self.assertEqual(visibility.check(), [])

    def test_visible_list_into_an_internal_one_during_a_run(self):
        """The other way: its internal to-dos, changed and new, go into the
        internal target, as if merged before the run, not into its twin"""
        budget = self.item("Budget")
        self.change(
            "/todolists/301/todos.json", 1, title="Raise the rate for Cleo again"
        )
        self.add(
            "/todolists/301/todos.json",
            1,
            3093,
            "Hide the receipts",
            visible_to_clients=False,
        )
        self.add(
            "/todolists/3014/todos.json",
            0,
            3092,
            "Hide the peels",
            visible_to_clients=False,
        )
        with self.merged_during_run("Kitchen plan", "Budget", at_todo=3013):
            self.run_import()
        self.assertIn_("Raise the rate for Cleo again", budget)
        self.assertIn_("Hide the receipts", budget)
        self.assertIn_("Hide the peels", budget, group="Week 1")
        self.assertEqual(visibility.check(), [])

    def grouped_twin(self):
        """An internal to-do in the group "Week 1" imported (its twin has
        the group's twin), and a new one"""
        self.add(
            "/todolists/3014/todos.json",
            0,
            3092,
            "Hide the peels",
            visible_to_clients=False,
        )
        self.run_import()
        self.assertIn_(
            "Hide the peels", self.item("Kitchen plan (internal)"), group="Week 1"
        )
        self.add(
            "/todolists/3014/todos.json",
            0,
            3097,
            "Hide the knives",
            visible_to_clients=False,
        )

    def test_grouped_twin_into_a_visible_list_during_a_run(self):
        """A grouped list's twin merged into a visible list while the run
        works in it: its group's twin is made in the target's new twin, in
        the to-do's transaction (found 2026-12-04 in verification round 15:
        made in the trashed twin, "The group belongs to another list."
        stopped this run and every later one)"""
        self.grouped_twin()
        ops.create_list(
            project=self.project, title="Menu", creator=self.ada, visible=True
        )
        with self.merged_during_run("Kitchen plan (internal)", "Menu", at_todo=3097):
            self.run_import()
        twin = self.item("Menu (internal)")
        self.assertIn_("Hide the knives", twin, group="Week 1")
        self.assertFalse(
            Group.objects.filter(
                todolist_id=self.item("Kitchen plan (internal)").pk
            ).exists()
        )
        self.run_import()
        self.assertIn_("Hide the knives", twin, group="Week 1")
        self.assertEqual(visibility.check(), [])

    def test_grouped_twin_with_a_group_left_in_the_trashed_twin(self):
        """A group's twin a run before the fix made in the trashed twin, and
        its mapping: replaced, the run goes on"""
        self.grouped_twin()
        ops.create_list(
            project=self.project, title="Menu", creator=self.ada, visible=True
        )
        self.merge("Kitchen plan (internal)", "Menu")
        left = ops.create_group(
            todolist=self.item("Kitchen plan (internal)").todolist, title="Week 1"
        )
        twin_type = importer_module.GROUP + importer_module.INTERNAL
        mapped = ImportedObject.objects.get(basecamp_type=twin_type, basecamp_id=3014)
        mapped.pk, mapped.object_id = None, left.pk
        mapped.basecamp_type = f"{twin_type}::{self.project.pk}"
        mapped.save()
        self.run_import()
        self.assertIn_("Hide the knives", self.item("Menu (internal)"), group="Week 1")
        self.assertEqual(visibility.check(), [])

    def test_grouped_twin_into_an_internal_list_during_a_run(self):
        """Into an internal list: into the group's twin merged along"""
        self.grouped_twin()
        menu = ops.create_list(
            project=self.project, title="Menu", creator=self.ada, visible=False
        )
        with self.merged_during_run("Kitchen plan (internal)", "Menu", at_todo=3097):
            self.run_import()
        self.assertIn_("Hide the knives", menu, group="Week 1")
        self.assertIn_("Hide the peels", menu, group="Week 1")
        self.assertEqual(Group.objects.filter(title="Week 1").count(), 2)
        self.run_import()
        self.assertIn_("Hide the knives", menu, group="Week 1")
        self.assertEqual(visibility.check(), [])

    def show_budget(self):
        """Budget made visible to clients in Basecamp: its internal to-do
        goes into its own "(internal)" twin"""
        self.client_.data["/todosets/300/todolists.json"][0] |= {
            "visible_to_clients": True,
            "updated_at": self.LATER,
        }

    def assertOneTwin(self, title):
        self.assertEqual(
            Item.objects.filter(title=title, kind=Kind.LIST).count(), 1, title
        )

    def test_its_twin_into_a_list_with_its_own_twin(self):
        """The twin merged into an imported visible list that has a twin of
        its own: the internal to-dos go into that one, no second list of
        the same name (decided 2026-12-03)"""
        self.show_budget()
        self.run_import()
        own = self.item("Budget (internal)")
        self.assertIn_("Negotiate the price", own)
        self.merge("Kitchen plan (internal)", "Budget")
        self.add(
            "/todolists/301/todos.json",
            1,
            3093,
            "Hide the receipts",
            visible_to_clients=False,
        )
        dry = self.run_import(dry_run=True)
        report = self.run_import()
        self.assertEqual(dry.internal, report.internal)
        self.assertEqual(dry.counts["internal lists"], report.counts["internal lists"])
        self.assertEqual(report.counts["internal lists"].get("created", 0), 0)
        self.assertIn_("Hide the receipts", own)
        self.assertOneTwin("Budget (internal)")
        self.assertEqual(visibility.check(), [])

    def test_its_twin_into_a_list_whose_own_twin_comes_later(self):
        """The target's twin made for the merged twin's internal to-dos is
        the target's own: its internal to-dos go there too, it follows
        Basecamp's renames and trashing of the target, not of the merged
        twin's original (decided 2026-12-03)"""
        self.show_budget()
        self.change("/todolists/302/todos.json", 0, visible_to_clients=True)
        self.run_import()
        self.assertFalse(Item.objects.filter(title="Budget (internal)").exists())
        self.merge("Kitchen plan (internal)", "Budget")
        self.add(
            "/todolists/301/todos.json",
            1,
            3093,
            "Hide the receipts",
            visible_to_clients=False,
        )
        self.run_import()
        twin = self.item("Budget (internal)")
        self.assertIn_("Hide the receipts", twin)
        self.add(
            "/todolists/302/todos.json",
            0,
            3094,
            "Count the coins",
            visible_to_clients=False,
        )
        dry = self.run_import(dry_run=True)
        report = self.run_import()
        self.assertEqual(dry.internal, report.internal)
        self.assertEqual(dry.counts["internal lists"], report.counts["internal lists"])
        self.assertIn_("Count the coins", twin)
        self.assertOneTwin("Budget (internal)")
        # Renamed with the target in Basecamp, not with the merged twin's
        # original
        lists = self.client_.data["/todosets/300/todolists.json"]
        lists[0] |= {"title": "Cash", "updated_at": "2026-03-02T08:00:00.000Z"}
        lists[1] |= {"title": "Cooking plan", "updated_at": "2026-03-02T08:00:00.000Z"}
        self.run_import()
        twin.refresh_from_db()
        self.assertEqual(twin.title, "Cash (internal)")
        # The merged twin's original trashed in Basecamp: the target's twin
        # stays; the target trashed: it goes along
        self.trash_in_basecamp(1)
        report = self.run_import()
        self.assertEqual(report.trashed, ["list: Cooking plan"])
        self.assertActive("Cash (internal)", "Hide the receipts", "Count the coins")
        self.trash_in_basecamp(0)
        self.run_import()
        self.assertEqual(self.item("Cash (internal)").status, Status.TRASHED)
        self.assertEqual(visibility.check(), [])

    def test_its_twin_and_the_targets_internal_ones_in_one_run(self):
        """New internal to-dos of the target and of the merged twin's
        original in the same run: one twin"""
        self.in_one_run()

    def test_its_twin_and_the_targets_internal_ones_the_other_way(self):
        """The merged twin's original read first: its twin is the target's
        own, which the target's internal to-dos take"""
        self.in_one_run(reverse=True)

    def test_its_twin_into_a_list_whose_own_twin_was_deleted(self):
        """The target's own twin deleted in Biwak: made again, the target's
        own, as its own internal to-dos would"""
        self.show_budget()
        self.run_import()
        self.item("Budget (internal)").delete()
        self.merge("Kitchen plan (internal)", "Budget")
        # The merged twin's original read first
        self.client_.data["/todosets/300/todolists.json"].reverse()
        self.add(
            "/todolists/301/todos.json",
            1,
            3093,
            "Hide the receipts",
            visible_to_clients=False,
        )
        self.add(
            "/todolists/302/todos.json",
            0,
            3094,
            "Count the coins",
            visible_to_clients=False,
        )
        self.run_import()
        twin = self.item("Budget (internal)")
        self.assertIn_("Hide the receipts", twin)
        self.assertIn_("Count the coins", twin)
        self.assertEqual(visibility.check(), [])

    def in_one_run(self, *, reverse=False):
        self.show_budget()
        self.change("/todolists/302/todos.json", 0, visible_to_clients=True)
        self.run_import()
        self.merge("Kitchen plan (internal)", "Budget")
        if reverse:
            self.client_.data["/todosets/300/todolists.json"].reverse()
        self.add(
            "/todolists/301/todos.json",
            1,
            3093,
            "Hide the receipts",
            visible_to_clients=False,
        )
        self.add(
            "/todolists/302/todos.json",
            0,
            3094,
            "Count the coins",
            visible_to_clients=False,
        )
        dry = self.run_import(dry_run=True)
        report = self.run_import()
        self.assertEqual(dry.internal, report.internal)
        self.assertEqual(dry.counts["internal lists"], report.counts["internal lists"])
        self.assertEqual(report.counts["internal lists"].get("created"), 1)
        twin = self.item("Budget (internal)")
        self.assertIn_("Hide the receipts", twin)
        self.assertIn_("Count the coins", twin)
        self.assertEqual(visibility.check(), [])

    def test_made_visible_and_merged_during_a_run(self):
        """A list the run makes visible, merged while the run checks what's
        still inside it: its later new to-dos go into the target, as if
        merged before the run (found 2026-12-04 among verification round
        15's risks: into the trashed source, for good)"""
        menu = ops.create_list(
            project=self.project, title="Menu", creator=self.ada, visible=True
        )
        self.show_budget()
        self.add(
            "/todolists/302/todos.json",
            0,
            3098,
            "Count the coins",
            visible_to_clients=True,
        )
        # 3021: Budget's internal to-do, unchanged
        with self.merged_during_run("Budget", "Menu", at_todo=3021):
            self.run_import()
        self.assertIn_("Count the coins", menu)
        self.run_import()
        self.assertIn_("Count the coins", menu)
        self.assertEqual(visibility.check(), [])

    def test_groups_twin_made_again_after_a_file_deleted_meanwhile(self):
        """A group's twin made in a to-do's transaction begun again (a file
        of its text deleted meanwhile): made again, the run goes on (found
        2026-12-04 among verification round 15's risks: the run's mappings
        pointed at the rolled back group, ``NotUpdated``)"""
        logo = support.file_entry(7001, "menu.png")
        self.add(
            "/todolists/3014/todos.json",
            0,
            3097,
            "Hide the knives",
            visible_to_clients=False,
            description=f"<div>See {support.image(logo)}</div>",
            description_attachments=[logo],
        )
        original, deleted = Importer._own_attachment, []

        def own_attachment(importer, known, text):
            if not deleted:
                deleted.append(known.key)
                Attachment.objects.filter(pk=known.pk).delete()
            return original(importer, known, text)

        with mock.patch.object(Importer, "_own_attachment", own_attachment):
            self.run_import()
        twin = self.item("Kitchen plan (internal)")
        self.assertIn_("Hide the knives", twin, group="Week 1")
        self.assertIn("(attachment:", self.item("Hide the knives").todo.notes)
        self.run_import()
        self.assertIn_("Hide the knives", twin, group="Week 1")
        self.assertEqual(twin.todolist.groups.filter(title="Week 1").count(), 1)
        self.assertEqual(visibility.check(), [])


class CardTwinMergedDuringRunTest(ImportCase):
    """A card table's twin merged into another list while the run works in
    it: its column's twin is found or made in the list the card goes into
    under the card's lock (found 2026-12-04 in verification round 15: made
    in the trashed twin, "The group belongs to another list." stopped the
    run)"""

    def setUp(self):
        data = self.client_.data
        data["/card_tables/600.json"]["visible_to_clients"] = True
        cards = data["/card_tables/lists/6001/cards.json"]
        cards[0]["visible_to_clients"] = True
        cards.append(
            cards[0]
            | {"id": 60012, "title": "Secret card", "visible_to_clients": False}
        )
        self.run_import()
        self.assertEqual(
            self.item("Secret card").parent.title, "Planning board (internal)"
        )
        cards.append(
            cards[1]
            | {
                "id": 60013,
                "title": "Another secret",
                "updated_at": "2026-03-01T08:00:00.000Z",
            }
        )

    def run_merged(self, target):
        merged, todo = [], Importer._todo

        def todo_(importer, rec, *args):
            if rec["id"] == 60013 and not merged:
                merged.append(True)
                ops.merge_list(
                    self.item("Planning board (internal)"), into=target, actor=self.ada
                )
            return todo(importer, rec, *args)

        with mock.patch.object(Importer, "_todo", todo_):
            self.run_import()
        self.run_import()

    def assertIn_(self, title, todolist):
        item = self.item(title)
        self.assertEqual(
            (item.parent, item.status, item.is_client_visible, item.todo.group.title),
            (todolist, Status.ACTIVE, False, "Triage"),
        )

    def test_into_a_visible_list(self):
        menu = ops.create_list(
            project=self.project, title="Menu", creator=self.ada, visible=True
        )
        self.run_merged(menu)
        self.assertIn_("Another secret", self.item("Menu (internal)"))
        self.assertEqual(visibility.check(), [])

    def test_into_an_internal_list(self):
        menu = ops.create_list(
            project=self.project, title="Menu", creator=self.ada, visible=False
        )
        self.run_merged(menu)
        self.assertIn_("Another secret", menu)
        self.assertIn_("Secret card", menu)
        self.assertEqual(visibility.check(), [])


class StartDatesTest(ImportCase):
    """Basecamp's ``starts_on`` (specs/start-dates.md)"""

    def food(self):
        return self.client_.data["/todolists/301/todos.json"][0]

    def test_a_second_run_changes_it(self):
        self.run_import()
        self.food().update(
            starts_on="2026-06-20",
            due_on="2026-07-01",
            updated_at="2026-03-01T08:00:00.000Z",
        )
        self.run_import()
        todo = self.item("Buy giraffe food").todo
        self.assertEqual(
            (todo.starts_on, todo.due_on), (dt.date(2026, 6, 20), dt.date(2026, 7, 1))
        )

    def test_without_a_due_date_or_after_it_none(self):
        for due_on in [None, "2026-05-01"]:
            with self.subTest(due_on=due_on):
                Item.objects.all().delete()
                ImportedObject.objects.all().delete()
                self.food()["due_on"] = due_on
                self.run_import()
                todo = self.item("Buy giraffe food").todo
                self.assertIsNone(todo.starts_on)


class LongTitleTest(ImportCase):
    """Titles longer than Biwak's columns (an item's 500, a group's 200
    characters) are cut with "…"; a to-do's full title goes at the top of
    its notes; the report lists each (decided 2026-11-29 by the user,
    verification round 7: they aborted the run)"""

    LONG = "Feed " * 119 + "the giraffes"

    def test_a_todo(self):
        food = self.client_.data["/todolists/301/todos.json"][0]
        food["title"] = self.LONG
        line = f"Camp kitchen: to-do 3011, {len(self.LONG)} characters (at most 500): 'Feed Feed Feed Feed Feed Feed Feed Feed Feed Feed Feed Feed…'"
        self.assertEqual(self.run_import(dry_run=True).cut, [line])
        report = self.run_import()
        self.assertEqual(report.cut, [line])
        self.assertIn(f"Titles too long for Biwak, cut:\n  {line}", report.as_text())
        item = Item.objects.get(kind=Kind.TODO, title__startswith="Feed")
        self.assertEqual(item.title, "Feed " * 99 + "Feed\N{HORIZONTAL ELLIPSIS}")
        notes = item.todo.notes
        self.assertTrue(notes.startswith(f"{self.LONG}\n\nAsk [@Bob]"), notes)
        # Changed in Basecamp: the full title once, at the top
        food |= {
            "updated_at": "2026-03-01T08:00:00.000Z",
            "description": "<div>More hay.</div>",
        }
        self.assertEqual(self.run_import().cut, [line])
        item.todo.refresh_from_db()
        self.assertEqual(item.todo.notes, f"{self.LONG}\n\nMore hay.")
        # Unchanged: not reported again
        self.assertEqual(self.run_import().cut, [])

    def test_a_list_and_its_twin(self):
        (plan,) = [
            rec
            for rec in self.client_.data["/todosets/300/todolists.json"]
            if rec["id"] == 301
        ]
        plan["title"] = self.LONG
        self.run_import()
        twin = self.item("Raise the rate for Cleo").parent
        self.assertLessEqual(len(twin.title), 500)
        self.assertTrue(twin.title.endswith("\N{HORIZONTAL ELLIPSIS} (internal)"))
        (listed,) = Item.objects.filter(
            kind=Kind.LIST, title__startswith="Feed", is_client_visible=True
        )
        self.assertTrue(listed.todolist.description.startswith(f"{self.LONG}\n\n"))

    def test_the_full_title_reads_as_plain_text(self):
        title = "1. *Feed* the " + "giraffes " * 60
        text = importer_module.with_full_title(title, "Notes")
        self.assertEqual(
            str(render_markdown(text)).split("</p>")[0],
            "<p>" + " ".join(title.split()),
        )
        self.assertEqual(importer_module.with_full_title("Short", "Notes"), "Notes")

    def test_a_group(self):
        long = "Week " * 50
        self.client_.data["/todolists/301/groups.json"][0]["title"] = long
        report = self.run_import()
        group = Group.objects.get(todos__item__title="Peel potatoes")
        self.assertEqual(group.title, "Week " * 39 + "Week\N{HORIZONTAL ELLIPSIS}")
        self.assertEqual(
            report.cut,
            [
                (
                    f"Camp kitchen: group 3014, {len(long)} characters (at most 200):"
                    " 'Week Week Week Week Week Week Week Week Week Week Week Week…'"
                )
            ],
        )


class TooLargeTest(ImportCase):
    """Files over the upload limit aren't imported but listed, with where
    they would have gone and their link in Basecamp, so they can be put
    elsewhere (decided 2026-11-22); the run goes on"""

    def setUp(self):
        super().setUp()
        patcher = mock.patch("biwak.files.models.MAX_SIZE", 10)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch("biwak.files.attachments.MAX_SIZE", 10)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_files_too_large_are_listed_not_imported(self):
        report = self.run_import()
        self.assertFalse(Item.objects.filter(kind=Kind.FILE).exists())
        self.assertFalse(Attachment.objects.exists())
        text = report.as_text()
        self.assertIn("Too large to import (at most 0 MB), put them elsewhere:", text)
        # Where it would have gone and where it is in Basecamp
        self.assertIn("plan.png", text)
        self.assertIn(f"/buckets/{support.PROJECT}/uploads/4003", text)
        # The rest is imported
        self.assertTrue(Item.objects.filter(kind=Kind.TODO).exists())

    def test_a_dry_run_lists_them_too(self):
        report = self.run_import(dry_run=True)
        self.assertIn("plan.png", report.as_text())


class GroupColorTest(TestCase):
    def test_basecamps_colors_in_the_palette(self):
        """specs/import-basecamp.md, decided 2026-11-23 by the user"""
        for basecamp, color in [
            ("red", "ember"),
            ("yellow", "moss"),
            ("aqua", "glacier"),
            ("brown", "bark"),
            ("white", ""),
            (None, ""),
            ("chartreuse", ""),
        ]:
            with self.subTest(basecamp=basecamp):
                self.assertEqual(importer_module.group_color(basecamp), color)
        self.assertEqual(
            sorted(importer_module.BASECAMP_COLORS),
            sorted([
                "red",
                "orange",
                "yellow",
                "green",
                "blue",
                "aqua",
                "purple",
                "gray",
                "pink",
                "brown",
            ]),
        )


def repetition(frequency, days, **extra):
    """A to-do's ``repetition_schedule`` as the API gives it"""
    return {
        "days": days,
        "duration": None,
        "end_date": None,
        "frequency": frequency,
        "hour": 0,
        "minute": 0,
        "month_interval": None,
        "start_date": "2026-12-17",
        "week_instance": None,
        "week_interval": None,
    } | extra


class RepeatTest(ImportCase):
    """Repeating to-dos (specs/import-basecamp.md): the newest to-do of a
    series has Basecamp's schedule, which becomes its rule"""

    def test_the_shapes(self):
        for schedule, rule in [
            (repetition("every_week", [1]), "FREQ=WEEKLY;BYDAY=MO"),
            (repetition("every_day_of_month", [17]), "FREQ=MONTHLY;BYMONTHDAY=17"),
            (
                repetition("every_month", [1], week_instance=1),
                "FREQ=MONTHLY;BYDAY=MO;BYSETPOS=1",
            ),
            (
                repetition("custom_month", [10], month_interval=3),
                "FREQ=MONTHLY;INTERVAL=3;BYMONTHDAY=10",
            ),
            (
                repetition("every_day_of_month", [31]),
                "FREQ=MONTHLY;BYMONTHDAY=28,29,30,31;BYSETPOS=-1",
            ),
        ]:
            with self.subTest(schedule["frequency"]):
                self.assertEqual(importer_module.recurrence_of(schedule), (rule, None))
        self.assertEqual(
            importer_module.recurrence_of(
                repetition("every_week", [1], end_date="2027-06-30")
            ),
            ("FREQ=WEEKLY;BYDAY=MO", dt.date(2027, 6, 30)),
        )

    def todos(self, *, completed=False):
        key = "/todolists/301/todos.json" + ("?completed=true" if completed else "")
        return self.client_.data[key]

    def test_an_open_one_repeats(self):
        self.todos()[0]["repetition_schedule"] = repetition(
            "custom_month", [1], month_interval=3, end_date="2027-12-31"
        )
        self.run_import()
        food = Todo.objects.get(item__title="Buy giraffe food")
        self.assertEqual(food.recurrence, "FREQ=MONTHLY;INTERVAL=3;BYMONTHDAY=1")
        self.assertEqual(food.recurrence_ends_on, dt.date(2027, 12, 31))
        self.assertFalse(Todo.objects.filter(previous=food.item).exists())

    def test_a_done_one_neither_repeats_nor_makes_a_next_one(self):
        # Basecamp moves the schedule on; if a done one had it all the same,
        # completing it while importing would make a next one
        self.todos(completed=True)[0]["repetition_schedule"] = repetition(
            "every_week", [1]
        )
        self.run_import()
        done = Todo.objects.get(item__title="Pick a camp date")
        self.assertTrue(done.is_completed)
        self.assertEqual(done.recurrence, "")
        self.assertFalse(Todo.objects.filter(previous=done.item).exists())

    def test_an_unknown_schedule_is_a_problem(self):
        self.todos()[0]["repetition_schedule"] = repetition("every_full_moon", [1])
        report = self.run_import(dry_run=True)
        self.assertIn(
            "To-do 'Buy giraffe food' (3011) in Camp kitchen doesn't repeat: its"
            " schedule isn't known (unknown frequency 'every_full_moon')",
            report.problems,
        )
        self.run_import()
        self.assertEqual(
            Todo.objects.get(item__title="Buy giraffe food").recurrence, ""
        )

    def test_a_later_run_takes_the_change(self):
        food = self.todos()[0]
        food["repetition_schedule"] = repetition("every_week", [1])
        self.run_import()
        food["repetition_schedule"] = None
        food["updated_at"] = "2026-02-01T08:00:00.000Z"
        self.run_import()
        self.assertEqual(
            Todo.objects.get(item__title="Buy giraffe food").recurrence, ""
        )

    def test_ending_before_the_due_date(self):
        """Postponed in Basecamp past the series' end: both dates come in,
        the series ends (decided 2026-11-29 by the user, verification round
        5: the refusal aborted the run)"""
        food = self.todos()[0]  # due 2026-06-01
        food["repetition_schedule"] = repetition(
            "every_week", [1], end_date="2026-05-25"
        )
        self.run_import()
        todo = Todo.objects.get(item__title="Buy giraffe food")
        self.assertEqual(todo.due_on, dt.date(2026, 6, 1))
        self.assertEqual(todo.recurrence_ends_on, dt.date(2026, 5, 25))
        ops.complete(todo.item, actor=self.ada)
        self.assertFalse(Todo.objects.filter(previous=todo.item).exists())

    def test_postponed_past_the_end_by_a_later_run(self):
        food = self.todos()[0]
        food["due_on"] = "2026-05-18"
        food["repetition_schedule"] = repetition(
            "every_week", [1], end_date="2026-05-25"
        )
        self.run_import()
        food["due_on"] = "2026-06-01"
        food["starts_on"] = None
        food["updated_at"] = "2026-02-01T08:00:00.000Z"
        self.run_import()
        todo = Todo.objects.get(item__title="Buy giraffe food")
        self.assertEqual(todo.due_on, dt.date(2026, 6, 1))
        self.assertEqual(todo.recurrence_ends_on, dt.date(2026, 5, 25))


class ScheduleMovedOnTest(ImportCase):
    def test_no_schedule_again_for_one_reopened(self):
        """Completed in Biwak, the rule went to the next to-do; reopened,
        it has none and gets none again (found 2026-11-28, round 2: two
        to-dos of one series had the rule)"""
        todos = self.client_.data["/todolists/301/todos.json"]
        todos[0]["repetition_schedule"] = repetition("every_week", [1])
        self.run_import()
        item = self.item("Buy giraffe food")
        self.assertEqual(item.todo.recurrence, "FREQ=WEEKLY;BYDAY=MO")
        ops.complete(item, actor=self.ada)
        ops.reopen(item, actor=self.ada)
        self.assertEqual(self.run_import().schedules, [])
        self.assertEqual(Todo.objects.get(item=item).recurrence, "")

    def test_changed_in_basecamp_after_completing_in_biwak(self):
        """Still open there, so Basecamp wins and reopens it, without the
        rule its next to-do has (found 2026-11-29 in the risks checked
        again: two series)"""
        todos = self.client_.data["/todolists/301/todos.json"]
        todos[0]["repetition_schedule"] = repetition("every_week", [1])
        self.run_import()
        item = self.item("Buy giraffe food")
        ops.complete(item, actor=self.ada)
        todos[0] |= {
            "updated_at": "2026-12-20T08:00:00.000Z",
            "description": "<div>More hay.</div>",
        }
        self.run_import()
        self.assertEqual(
            list(
                Todo.objects
                .filter(item__title="Buy giraffe food")
                .order_by("pk")
                .values_list("completed_at", "recurrence")
            ),
            [(None, ""), (None, "FREQ=WEEKLY;BYDAY=MO")],
        )

    def completed_in_both(self, when="2026-12-20T08:00:00.000Z", **changes):
        """Completed in Biwak, which made its next to-do, and in Basecamp
        (at ``when``), which made its own, 3099 (``changes``); Biwak's"""
        todos = self.client_.data["/todolists/301/todos.json"]
        todos[0]["repetition_schedule"] = repetition("every_week", [1])
        todos[0]["due_on"] = "2026-12-21"
        self.run_import()
        item = self.item("Buy giraffe food")
        ops.complete(item, actor=self.ada)
        (biwaks,) = Todo.objects.filter(previous=item)
        first = todos.pop(0)
        todos.insert(
            0,
            first
            | {
                "id": 3099,
                "created_at": when,
                "updated_at": when,
                "due_on": "2026-12-28",
                "comments_count": 0,
            }
            | changes,
        )
        first = first | {
            "updated_at": when,
            "completed": True,
            "completion": {"created_at": when, "creator": support.ADA},
        }
        del first["repetition_schedule"]
        self.client_.data["/todolists/301/todos.json?completed=true"].append(first)
        return biwaks

    def test_completed_in_both(self):
        """Completed in Biwak, which made its next to-do, and in Basecamp,
        which made its own: Basecamp's is mapped to Biwak's, one series
        (decided 2026-11-29 by the user, verification round 6: two)"""
        biwaks = self.completed_in_both()
        # The report names the match, the dry run too, counted as an update
        # (decided 2026-11-29 by the user: easier to check)
        for dry_run, heading in [
            (True, "To match to Biwak's next to-do:"),
            (False, "Matched to Biwak's next to-do:"),
        ]:
            report = self.run_import(dry_run=dry_run)
            self.assertEqual(report.matched, ['list "Kitchen plan": Buy giraffe food'])
            text = report.as_text()
            self.assertIn(f'{heading}\n  list "Kitchen plan": Buy giraffe food', text)
            self.assertEqual(report.counts["to-dos"]["created"], 0, text)
        for _run in range(2):
            self.run_import()
            self.assertEqual(
                list(
                    Todo.objects.filter(
                        item__title="Buy giraffe food", completed_at=None
                    ).values_list("pk", "recurrence", "due_on")
                ),
                [(biwaks.pk, "FREQ=WEEKLY;BYDAY=MO", dt.date(2026, 12, 28))],
            )
        self.assertEqual(
            ImportedObject.objects.get(
                basecamp_type="Todo", basecamp_id=3099
            ).object_id,
            biwaks.pk,
        )

    def test_completed_in_both_matched_once_in_a_dry_run(self):
        """Two of Basecamp's for one of Biwak's: the dry run matches it
        once, as the run does (verification round 7's risk: it matched
        both)"""
        self.completed_in_both()
        todos = self.client_.data["/todolists/301/todos.json"]
        todos.insert(1, todos[0] | {"id": 3098})
        dry = self.run_import(dry_run=True)
        real = self.run_import()
        self.assertEqual(real.matched, ['list "Kitchen plan": Buy giraffe food'])
        self.assertEqual(dry.matched, real.matched)
        self.assertEqual(dry.counts["to-dos"], real.counts["to-dos"])

    def test_completed_in_both_title_too_long_in_a_dry_run(self):
        """The dry run reports the title it cuts on the match, as the run
        does (found 2026-11-29 in verification round 8: it didn't)"""
        long = "Buy giraffe food " + "and hay " * 70
        self.client_.data["/todolists/301/todos.json"][0]["title"] = long
        # Cut in Biwak
        self.item = lambda title: Item.objects.get(title__startswith=title)
        self.completed_in_both(title=long)
        dry = self.run_import(dry_run=True)
        real = self.run_import()
        self.assertEqual(len(real.matched), 1)
        self.assertEqual((dry.matched, dry.cut), (real.matched, real.cut))
        self.assertTrue(any("to-do 3099," in cut for cut in dry.cut), dry.cut)

    def test_completed_in_both_biwaks_subscribers_stay(self):
        """The matched to-do is Biwak's: Basecamp's subscribers are only
        added, who unsubscribed in Biwak isn't subscribed again (found
        2026-11-29 in verification round 7: taken for new, its
        subscriptions were replaced)"""
        from biwak.activity import operations as activity_ops

        biwaks = self.completed_in_both()
        self.client_.data["/recordings/3099/subscription.json"] = {
            "subscribed": True,
            "count": 1,
            "subscribers": [support.ADA],
        }
        dan = person("Dan")
        project_ops.add_member(self.project, dan, actor=self.ada)
        activity_ops.subscribe(dan, biwaks.item, added_by=dan)
        activity_ops.unsubscribe(self.ada, biwaks.item)
        self.assertEqual(
            self.run_import().matched, ['list "Kitchen plan": Buy giraffe food']
        )
        subscribed = self.names(User.objects.filter(subscriptions__item=biwaks.item))
        self.assertIn("Dan Example", subscribed)
        self.assertNotIn("Ada Example", subscribed)

    def test_completed_in_both_changed_now(self):
        """Its values were set at its creation in Biwak, after Basecamp's
        time: Basecamp's change happens now, noted as the import's, and it
        keeps its creation time (found 2026-11-29 in verification round 7:
        dated before it existed, its ``created_at`` moved back)"""
        biwaks = self.completed_in_both(
            "2026-11-20T08:00:00.000Z", due_on="2026-12-14", assignees=[support.ADA]
        )
        created_at = biwaks.item.created_at
        before = timezone.now()
        self.run_import()
        item = Item.objects.get(pk=biwaks.pk)
        self.assertEqual(
            (item.todo.due_on, item.created_at), (dt.date(2026, 12, 14), created_at)
        )
        changes = Event.objects.filter(item=item, data__imported="basecamp")
        self.assertEqual(
            set(changes.values_list("action", flat=True)),
            {Action.EDITED, Action.ASSIGNED, Action.UNASSIGNED},
        )
        for event in changes:
            self.assertIsNone(event.actor)
            self.assertGreaterEqual(event.created_at, before)
        # Changed again in Basecamp: still its own creation time
        self.client_.data["/todolists/301/todos.json"][0] |= {
            "updated_at": "2026-12-01T08:00:00.000Z",
            "title": "Buy more giraffe food",
        }
        self.run_import()
        item.refresh_from_db()
        self.assertEqual(
            (item.title, item.created_at), ("Buy more giraffe food", created_at)
        )

    def test_completed_in_both_older_comment_dated_now(self):
        """A comment on Basecamp's next to-do older than Biwak's to-do is
        dated now, as the import's time, in its author's name; a newer one
        keeps its time (decided 2026-11-29 by the user, found in
        verification round 8: commented before the to-do existed)"""
        biwaks = self.completed_in_both("2026-11-20T08:00:00.000Z", comments_count=2)

        def comment(pk, when, text):
            return support.recording(
                pk,
                "Comment",
                "Re: Buy giraffe food",
                support.BOB,
                when,
                parent={"id": 3099, "type": "Todo", "title": "Buy giraffe food"},
                content=f"<div>{text}</div>",
                content_attachments=[],
            )

        later = biwaks.item.created_at + dt.timedelta(days=400)
        self.client_.data["/recordings/3099/comments.json"] = [
            comment(8999, "2026-11-21T08:00:00.000Z", "Older"),
            comment(8998, later.isoformat(), "Newer"),
        ]
        before = timezone.now()
        self.run_import()
        created = Event.objects.get(item=biwaks.item, action=Action.CREATED)
        older, newer = Event.objects.filter(
            item=biwaks.item, action=Action.COMMENTED
        ).order_by("created_at")
        self.assertGreaterEqual(older.created_at, before)
        self.assertGreater(older.created_at, created.created_at)
        self.assertEqual(older.actor.get_full_name(), "Bob Example")
        self.assertNotIn("imported", older.data)
        self.assertEqual(newer.created_at, later)
        stored = Comment.objects.filter(item=biwaks.item)
        older_comment, newer_comment = stored.order_by("created_at")
        self.assertEqual(older_comment.content, "Older")
        self.assertGreaterEqual(older_comment.created_at, before)
        self.assertGreaterEqual(older_comment.updated_at, older_comment.created_at)
        self.assertEqual(
            (newer_comment.content, newer_comment.created_at), ("Newer", later)
        )


class FillScheduleTest(ImportCase):
    """To-dos imported before schedules were, unchanged since: a later run
    adds the schedule the listing gives, where Biwak never had a rule"""

    todos = RepeatTest.todos

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()

    def setUp(self):
        super().setUp()
        # Unchanged in Basecamp (the same updated_at), now with a schedule
        self.todos()[0]["repetition_schedule"] = repetition("every_week", [1])

    @property
    def food(self):
        return Todo.objects.get(item__title="Buy giraffe food")

    def test_added_and_listed(self):
        report = self.run_import(dry_run=True)
        line = "Camp kitchen: 'Buy giraffe food' (3011), every Monday"
        self.assertEqual(report.schedules, [line])
        self.assertIn(
            f"Schedules to add to to-dos imported before:\n  {line}", report.as_text()
        )
        self.assertEqual(self.food.recurrence, "")
        report = self.run_import()
        self.assertEqual(report.counts["to-dos"]["unchanged"], 6)
        self.assertEqual(report.schedules, [line])
        self.assertEqual(self.food.recurrence, "FREQ=WEEKLY;BYDAY=MO")
        # Once there, nothing more to add
        self.assertEqual(self.run_import().schedules, [])

    def test_a_rule_removed_in_biwak_stays_removed(self):
        item = self.food.item
        ops.update_todo(item, actor=self.ada, recurrence="FREQ=DAILY")
        ops.update_todo(item, actor=self.ada, recurrence="")
        report = self.run_import()
        self.assertEqual(report.schedules, [])
        self.assertEqual(self.food.recurrence, "")

    def test_a_rule_set_in_biwak_stays(self):
        ops.update_todo(self.food.item, actor=self.ada, recurrence="FREQ=DAILY")
        self.assertEqual(self.run_import().schedules, [])
        self.assertEqual(self.food.recurrence, "FREQ=DAILY")

    def test_not_for_one_completed_in_biwak(self):
        ops.complete(self.food.item, actor=self.ada)
        self.assertEqual(self.run_import().schedules, [])
        self.assertEqual(self.food.recurrence, "")


class MergedInBiwakTest(ImportCase):
    """The Basecamp project's Biwak project merged into another one: later
    runs import there, its recordings updated where they are now, new
    ones and people new in Basecamp too; the merged project stays
    archived and empty (decided 2026-11-29, specs/merging-projects.md)"""

    LATER = "2026-03-01T08:00:00.000Z"

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.import_once()
        cls.camp = Project.objects.get(name="Camp kitchen")
        cls.website = project_ops.create_project(name="Website", actor=cls.ada)
        cls.count = Item.objects.count()
        project_ops.merge_project(cls.camp, into=cls.website, actor=cls.ada)

    def run_import(self, **kwargs):
        self.lines = []
        importer = Importer(
            self.client_, actor=self.ada, progress=self.lines.append, **kwargs
        )
        return importer.run(support.PROJECT)

    def test_a_later_run_follows_the_merge(self):
        data = self.client_.data
        data["/todolists/301/todos.json"][0] |= {
            "updated_at": self.LATER,
            "title": "Buy zebra food",
        }
        todos = data["/todolists/301/todos.json"]
        todos.append(todos[0] | {"id": 3099, "title": "Wash the pots"})
        data[f"/projects/{support.PROJECT}/people.json"].append(support.EVE)
        self.run_import()
        self.assertIn("  merged into Website in Biwak: imported there", self.lines)
        food = self.item("Buy zebra food")
        self.assertEqual(food.project, self.website)
        self.assertEqual(self.item("Wash the pots").project, self.website)
        # Nothing imported again, nothing in the merged project
        self.assertEqual(Item.objects.count(), self.count + 1)
        self.assertFalse(Item.objects.filter(project=self.camp).exists())
        self.camp.refresh_from_db()
        self.assertIsNotNone(self.camp.archived_at)
        self.assertTrue(
            self.website.is_member(User.objects.get(email="eve@example.org"))
        )
        self.assertFalse(self.camp.is_member(User.objects.get(email="eve@example.org")))
        self.assertEqual(visibility.check(), [])

    def test_moves_in_basecamp_followed_there(self):
        """Both lists are in the target now: Basecamp's move is made"""
        data = self.client_.data
        rec = data["/todolists/301/todos.json"].pop(0)
        data["/todolists/302/todos.json"].append(rec | {"updated_at": self.LATER})
        self.run_import()
        food = self.item("Buy giraffe food")
        self.assertEqual(food.parent, self.item("Budget"))
        self.assertEqual(food.project, self.website)
        self.assertEqual(visibility.check(), [])

    def test_merged_again(self):
        zoo = project_ops.create_project(name="Zoo", actor=self.ada)
        project_ops.merge_project(self.website, into=zoo, actor=self.ada)
        todos = self.client_.data["/todolists/301/todos.json"]
        todos.append(todos[0] | {"id": 3099, "title": "Wash the pots"})
        self.run_import()
        self.assertIn("  merged into Zoo in Biwak: imported there", self.lines)
        self.assertEqual(self.item("Wash the pots").project, zoo)

    def test_merged_back(self):
        """Camp brought back from the archive, Website merged into it: runs
        import into Camp (found 2026-11-29 in verification round 9: into
        Website, archived and empty)"""
        project_ops.unarchive_project(self.camp, actor=self.ada)
        project_ops.merge_project(
            Project.objects.get(pk=self.website.pk),
            into=Project.objects.get(pk=self.camp.pk),
            actor=self.ada,
        )
        todos = self.client_.data["/todolists/301/todos.json"]
        todos.append(todos[0] | {"id": 3099, "title": "Wash the pots"})
        self.client_.data[f"/projects/{support.PROJECT}/people.json"].append(
            support.EVE
        )
        self.run_import()
        self.assertNotIn("  merged into Website in Biwak: imported there", self.lines)
        self.assertEqual(self.item("Wash the pots").project, self.camp)
        self.assertTrue(self.camp.is_member(User.objects.get(email="eve@example.org")))

    def test_a_first_import_stopped_among_the_people(self):
        """Merged before the first import got through its people: those
        left join the target as people new in Basecamp do, by nobody, now,
        not at Basecamp's creation date by who imports (verification round
        9's risk: the target's history said Ada added them back then)"""
        mapped = ImportedObject.objects.get(
            basecamp_type="Project", basecamp_id=support.PROJECT
        )
        mapped.done = {"members": [support.ADA["id"]]}
        mapped.save()
        self.client_.data[f"/projects/{support.PROJECT}/people.json"].append(
            support.EVE
        )
        self.run_import()
        eve = User.objects.get(email="eve@example.org")
        event = Event.objects.get(
            action=Action.ADDED, project=self.website, data__user=eve.pk
        )
        self.assertEqual((event.actor, event.data["imported"]), (None, "basecamp"))

    def test_the_merged_projects_fields(self):
        """A rename in Basecamp renames the merged project, not the target"""
        self.client_.data[f"/projects/{support.PROJECT}.json"] |= {
            "name": "Camp kitchen 2",
            "updated_at": self.LATER,
        }
        self.run_import()
        self.camp.refresh_from_db()
        self.website.refresh_from_db()
        self.assertEqual(
            (self.camp.name, self.website.name), ("Camp kitchen 2", "Website")
        )


class MergedDuringRunTest(ImportCase):
    """The project merged into another one while a run goes on: what the
    run creates afterwards goes into the merge's target, read again under
    its lock (found 2026-11-29, verification round 11: new recordings were
    created in the archived source)"""

    def test_new_recordings_and_people_go_to_the_target(self):
        self.run_import()
        camp = Project.objects.get(name="Camp kitchen")
        website = project_ops.create_project(name="Website", actor=self.ada)
        data = self.client_.data
        todos = data["/todolists/301/todos.json"]
        todos.append(todos[0] | {"id": 3099, "title": "Wash the pots"})
        data[f"/projects/{support.PROJECT}/people.json"].append(support.EVE)
        real = Importer._merged

        def merged_meanwhile(importer, found):
            found = real(importer, found)
            with locks.meanwhile():
                project_ops.merge_project(
                    Project.objects.get(pk=camp.pk),
                    into=Project.objects.get(pk=website.pk),
                    actor=self.ada,
                )
            return found

        lines = []
        importer = Importer(self.client_, actor=self.ada, progress=lines.append)
        with mock.patch.object(Importer, "_merged", merged_meanwhile):
            importer.run(support.PROJECT)
        self.assertIn("  merged into Website in Biwak meanwhile: imported there", lines)
        self.assertEqual(self.item("Wash the pots").project, website)
        self.assertFalse(Item.objects.filter(project=camp).exists())
        eve = User.objects.get(email="eve@example.org")
        self.assertTrue(website.is_member(eve))
        self.assertFalse(camp.is_member(eve))
        self.assertEqual(visibility.check(), [])


class ProjectLockTest(ImportCase):
    """The import under one lock per project (specs/access.md; found
    2026-11-29 in verification round 10): files downloaded and stored
    before the lock, everything a transaction writes in locked before it
    writes, in id order, the writes after an operation under the lock of
    the project they're in, the activity recomputed for the import's
    projects only"""

    LATER = "2026-03-01T08:00:00.000Z"
    maxDiff = None

    @contextmanager
    def watched(self):
        """Downloads and files stored under a project's lock, writes outside
        any transaction (autocommit in production) but the import's own
        (mappings, people, organizations), project locks out of id order"""
        found = {"locked": [], "autocommit": [], "order": []}

        def locked(what):
            if locks._scope() is not None and (held := locks.taken()):
                found["locked"].append((what, sorted(held)))

        download, store, take = self.client_.download, attachments.store, locks._take

        def watched_download(url, **kwargs):
            locked(url)
            return download(url, **kwargs)

        def watched_store(fieldfile, name, file):
            locked(name)
            return store(fieldfile, name, file)

        def watched_take(pks, **kwargs):
            # Waiting and in order (trying without waiting can't deadlock)
            held = locks.taken()
            wanted = set(pks) - held
            waits = kwargs.get("wait", True) and kwargs.get("ordered", True)
            if waits and wanted and held and min(wanted) < max(held):
                found["order"].append((sorted(held), sorted(wanted)))
            return take(pks, **kwargs)

        def writes(execute, sql, params, many, context):
            if (
                (match := WRITE.match(sql))
                and not match[1].startswith(OWN_TABLES)
                and locks._scope() is None
            ):
                found["autocommit"].append(sql[:80])
            return execute(sql, params, many, context)

        self.client_.download = watched_download
        try:
            with (
                mock.patch.object(attachments, "store", watched_store),
                mock.patch.object(locks, "_take", watched_take),
                connection.execute_wrapper(writes),
            ):
                yield found
        finally:
            self.client_.download = download

    def assertLocked(self, found):
        self.assertEqual(found, {"locked": [], "autocommit": [], "order": []})

    def test_the_first_run(self):
        with self.watched() as found:
            self.run_import()
        self.assertTrue(self.client_.downloads)
        self.assertLocked(found)

    def test_new_files_in_changed_texts(self):
        self.run_import()
        NewAttachmentsTest.change(
            self, self.client_.data["/todolists/302/todos.json"][0], "description", 7101
        )
        NewAttachmentsTest.change(
            self,
            self.client_.data["/recordings/3011/comments.json"][0],
            "content",
            7102,
        )
        with self.watched() as found:
            self.run_import()
        self.assertLocked(found)
        self.assertEqual(
            Attachment.objects.get(name="new-7101.png").item,
            self.item("Negotiate the price"),
        )

    def test_a_refused_upload_takes_its_files_back(self):
        """Stored before the transaction, which then fails: deleted again,
        as uploads and mail replies are (``cleans_up_files``)"""
        stored, store = [], attachments.store

        def recorded(fieldfile, name, file):
            store(fieldfile, name, file)
            stored.append((fieldfile.storage, fieldfile.name))

        refused = RuntimeError("refused")
        with (
            mock.patch.object(attachments, "store", recorded),
            mock.patch.object(ops, "create_upload", side_effect=refused),
            self.assertRaises(RuntimeError),
        ):
            self.run_import()
        kept = {
            *Attachment.objects.values_list("file", flat=True),
            *FileVersion.objects.values_list("file", flat=True),
        }
        self.assertTrue(stored)
        self.assertEqual(
            [name for storage, name in stored if storage.exists(name)],
            [name for _storage, name in stored if name in kept],
        )

    def test_only_its_projects_activity(self):
        """Not every project's (under the global lock, which queued behind a
        project's lock stopped everybody): ``recompute_activity(project)``
        for those it wrote in"""
        zoo = project_ops.create_project(name="Zoo", actor=self.ada)
        stale = at("2020-01-01T00:00:00+00:00")
        Project.objects.filter(pk=zoo.pk).update(last_activity_at=stale)
        real = project_ops.recompute_activity
        with mock.patch.object(
            project_ops, "recompute_activity", side_effect=real
        ) as recompute:
            self.run_import()
        self.assertTrue(recompute.call_args_list)
        self.assertNotIn(mock.call(), recompute.call_args_list)
        zoo.refresh_from_db()
        self.assertEqual(zoo.last_activity_at, stale)
        latest = Event.objects.filter(project=self.camp()).aggregate(Max("created_at"))[
            "created_at__max"
        ]
        self.assertEqual(self.camp().last_activity_at, latest)

    def camp(self):
        return Project.objects.get(
            name=self.client_.data[f"/projects/{support.PROJECT}.json"]["name"]
        )

    def test_a_deleted_twin_of_a_renamed_list(self):
        """Its mapping's ``deleted_at`` was written in the transaction
        before the projects' locks"""
        grouped = self.client_.data["/todolists/3014/todos.json"]
        grouped.append(
            dict(grouped[0], id=3016, title="Wash the pots", visible_to_clients=False)
        )
        self.run_import()
        twin = Item.objects.get(title__endswith="(internal)", kind=Kind.LIST)
        title = twin.title.removesuffix(" (internal)")
        Item.objects.filter(pk=twin.pk).delete()
        rec = next(
            rec
            for rec in self.client_.data["/todosets/300/todolists.json"]
            if rec["title"] == title
        )
        rec |= {"title": "Kitchen", "name": "Kitchen", "updated_at": self.LATER}
        with self.watched() as found:
            self.run_import()
        self.assertLocked(found)
        self.assertTrue(Item.objects.filter(title="Kitchen").exists())

    def test_moved_into_and_out_of_trashed_lists(self):
        """Trashed or restored with the list, under its lock"""
        self.run_import()
        budget = self.item("Budget")
        ops.trash(budget, actor=self.ada)
        ops.trash(self.item("Kitchen plan"), actor=self.ada)
        data = self.client_.data
        for rec in data["/todolists/301/todos.json"][:2]:
            rec["updated_at"] = self.LATER
        data["/todolists/302/todos.json"].append(
            data["/todolists/301/todos.json"].pop(1)
        )
        data["/todolists/302/todos.json"][0]["updated_at"] = self.LATER
        data["/todolists/302/todos.json"][0]["completed"] = True
        with self.watched() as found:
            self.run_import()
        self.assertLocked(found)
        budget.refresh_from_db()
        self.assertEqual(
            self.item("Raise the rate for Cleo").trashed_at, budget.trashed_at
        )


class LowerProjectTest(ImportCase):
    """Something moved in Biwak to a project with a lower id than the
    imported one, new in Basecamp: created there, its project locked with
    the imported one's at the start, in id order (found 2026-11-29 in
    verification round 10: only the imported project was locked)"""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # Before the import: a lower id
        cls.zoo = project_ops.create_project(name="Zoo", actor=cls.ada)
        cls.import_once()
        assert cls.zoo.pk < Project.objects.exclude(pk=cls.zoo.pk).get().pk

    def run_watched(self):
        with ProjectLockTest.watched(self) as found:
            self.run_import()
        ProjectLockTest.assertLocked(self, found)

    def assertActivity(self):
        """The activity of the project the import created in is recomputed"""
        self.zoo.refresh_from_db()
        latest = Event.objects.filter(project=self.zoo).aggregate(Max("created_at"))
        self.assertEqual(self.zoo.last_activity_at, latest["created_at__max"])

    def test_a_todo_in_a_list_moved_there(self):
        ops.move_to_project(self.item("Kitchen plan"), project=self.zoo, actor=self.ada)
        todos = self.client_.data["/todolists/301/todos.json"]
        todos.append(todos[0] | {"id": 3099, "title": "Wash the pots"})
        self.run_watched()
        self.assertEqual(self.item("Wash the pots").project, self.zoo)
        self.assertActivity()

    def test_moved_again_to_a_busy_project(self):
        """What it writes in moved meanwhile to a project somebody holds
        (``locks.Busy``): its locks taken again, the run goes on (decided
        2026-11-29 by the user, verification round 10)"""
        from biwak.importer import importer

        ops.move_to_project(self.item("Kitchen plan"), project=self.zoo, actor=self.ada)
        todos = self.client_.data["/todolists/301/todos.json"]
        todos.append(todos[0] | {"id": 3099, "title": "Wash the pots"})
        real, calls = importer.lock_projects_of, []

        def busy_once(*items):
            calls.append(items)
            if len(calls) == 1:
                raise locks.Busy
            return real(*items)

        with mock.patch.object(importer, "lock_projects_of", busy_once):
            self.run_import()
        self.assertGreater(len(calls), 1)
        self.assertEqual(self.item("Wash the pots").project, self.zoo)

    def test_a_doc_in_a_folder_moved_there(self):
        ops.move_to_project(self.item("Public"), project=self.zoo, actor=self.ada)
        docs = self.client_.data["/vaults/410/documents.json"]
        docs.append(docs[0] | {"id": 4199, "title": "New doc"})
        self.run_watched()
        self.assertEqual(self.item("New doc").project, self.zoo)
        self.assertActivity()

    def test_a_comment_on_a_todo_moved_there(self):
        food = self.item("Buy giraffe food")
        target = ops.create_list(project=self.zoo, title="Zoo list", creator=self.ada)
        ops.move_todos_to([food], todolist=target, actor=self.ada)
        data = self.client_.data
        todo = data["/todolists/301/todos.json"][0]
        todo |= {"updated_at": "2026-03-01T08:00:00.000Z", "comments_count": 3}
        entry = support.file_entry(7201, "pots.png")
        self.client_.files[entry["download_url"]] = support.PNG + b"7201"
        data["/recordings/3011/comments.json"].append(
            support.recording(
                8003,
                "Comment",
                "Re: x",
                support.BOB,
                "2026-02-01T08:00:00.000Z",
                content=f"<div>One more{support.image(entry)}</div>",
                content_attachments=[entry],
            )
        )
        self.run_watched()
        food.refresh_from_db()
        self.assertEqual((food.project, food.comments.count()), (self.zoo, 3))
        attachment = Attachment.objects.get(name="pots.png")
        self.assertEqual((attachment.project, attachment.item), (self.zoo, food))
        self.assertActivity()
