"""People without a name (specs/people.md, "Names"): readers who may not
see their address (``people.shows_email()``) read "Someone at Example Ltd"
("Someone" without an organization), never the address; those who see it
read the address (decided 2026-11-29 by the user, verification round 6)"""

from django.core import mail
from django.test import TestCase, override_settings

from biwak.accounts.readers import reading_as
from biwak.activity.mails import send_mails
from biwak.activity.models import Mention
from biwak.items import operations as item_ops
from biwak.organizations.models import Organization
from biwak.test_utils import person, project


ADDRESS = "olga.private@other.example"


class NamelessTest(TestCase):
    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.other = Organization.objects.create(name="Other Client Ltd", kind="client")
        # Invited without a name
        self.olga = person("Olga", client=True, organization=self.other)
        self.olga.full_name = ""
        self.olga.email = ADDRESS
        self.olga.save()
        # A colleague of Olga's, who sees her address
        self.otto = person("Otto", client=True, organization=self.other)
        self.project = project(members=[self.ada, self.cleo, self.olga, self.otto])
        self.todolist = item_ops.create_list(
            project=self.project, title="Packing", creator=self.ada, visible=True
        )
        self.todo = item_ops.create_todo(
            todolist=self.todolist, title="Order the tent", creator=self.ada
        )

    def test_the_name_per_reader(self):
        for reader, name, short in [
            (self.cleo, "Someone at Other Client Ltd", "Someone at Other Client Ltd"),
            (None, "Someone at Other Client Ltd", "Someone at Other Client Ltd"),
            (self.otto, ADDRESS, "olga.private"),
            (self.olga, ADDRESS, "olga.private"),
            (self.ada, ADDRESS, "olga.private"),
        ]:
            with self.subTest(reader=reader), reading_as(reader):
                self.assertEqual(str(self.olga), name)
                self.assertEqual(self.olga.get_short_name(), short)

    def test_an_individual(self):
        self.olga.organization = None
        self.olga.save()
        with reading_as(self.cleo):
            self.assertEqual(str(self.olga), "Someone")
        with reading_as(self.olga):
            self.assertEqual(str(self.olga), ADDRESS)

    def test_the_projects_people_page(self):
        self.client.force_login(self.cleo)
        response = self.client.get(f"/projects/{self.project.pk}/people/")
        self.assertNotContains(response, "olga.private")
        self.assertContains(response, "Someone at Other Client Ltd")
        self.client.force_login(self.ada)
        response = self.client.get(f"/projects/{self.project.pk}/people/")
        self.assertContains(response, ADDRESS)

    def test_the_person_page(self):
        self.client.force_login(self.cleo)
        response = self.client.get(f"/people/{self.olga.pk}/")
        self.assertNotContains(response, "olga.private")
        self.assertContains(response, "Someone at Other Client Ltd")

    def test_the_api(self):
        self.client.force_login(self.cleo)
        response = self.client.get(f"/api/v1/projects/{self.project.pk}/members/")
        self.assertNotIn("olga.private", response.content.decode())
        (olga,) = [m for m in response.json() if m["id"] == self.olga.pk]
        self.assertEqual(olga["name"], "Someone at Other Client Ltd")
        self.client.force_login(self.ada)
        response = self.client.get(f"/api/v1/projects/{self.project.pk}/members/")
        self.assertIn(ADDRESS, response.content.decode())

    def test_the_api_with_a_token(self):
        from biwak.accounts.models import APIToken

        self.client.logout()
        _token, secret = APIToken.create_for(user=self.cleo, title="T", access="read")
        response = self.client.get(
            f"/api/v1/projects/{self.project.pk}/members/",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("olga.private", response.content.decode())

    def test_the_mention_list(self):
        self.client.force_login(self.cleo)
        response = self.client.get(f"/items/{self.todo.pk}/mentionable/?q=")
        self.assertNotIn("olga.private", response.content.decode())
        self.assertIn("Someone at Other Client Ltd", response.content.decode())

    def test_clients_find_by_what_they_read(self):
        # Decided 2026-11-29 by the user (verification round 7): "Someone at
        # <organization>", and their own organization's addresses
        def found(viewer, query):
            self.client.force_login(viewer)
            response = self.client.get(f"/items/{self.todo.pk}/mentionable/?q={query}")
            return {p["id"] for p in response.json()}

        for query in ["Someone", "someone at", "Other Client", "Someone at Other"]:
            with self.subTest(query=query):
                self.assertIn(self.olga.pk, found(self.cleo, query))
        self.assertNotIn(self.olga.pk, found(self.cleo, "Someone at Example"))
        self.assertNotIn(self.olga.pk, found(self.cleo, "olga.private"))
        self.assertIn(self.olga.pk, found(self.otto, "olga.private"))
        # Named people aren't "Someone"
        self.assertNotIn(self.otto.pk, found(self.cleo, "Someone"))
        self.assertNotIn(self.ada.pk, found(self.otto, "ada@"))

    def test_the_mention_list_names_the_organization_once(self):
        # "Someone at Other Client Ltd" has it (verification round 8)
        def organization(viewer):
            self.client.force_login(viewer)
            response = self.client.get(f"/items/{self.todo.pk}/mentionable/?q=")
            (olga,) = [p for p in response.json() if p["id"] == self.olga.pk]
            return olga["name"], olga["organization"]

        self.assertEqual(organization(self.cleo), ("Someone at Other Client Ltd", ""))
        self.assertEqual(organization(self.ada), (ADDRESS, "Other Client Ltd"))

    def test_the_feeds_person_filter(self):
        # Not "Someone at Other Client Ltd · Other Client Ltd" (verification
        # round 8)
        item_ops.add_comment(self.todo, author=self.olga, content="Two poles")
        self.client.force_login(self.cleo)
        response = self.client.get(f"/projects/{self.project.pk}/feed/")
        self.assertContains(response, "Someone at Other Client Ltd</option>")
        self.client.force_login(self.ada)
        response = self.client.get(f"/projects/{self.project.pk}/feed/")
        self.assertContains(response, f"{ADDRESS} · Other Client Ltd</option>")

    def test_a_comment(self):
        item_ops.add_comment(self.todo, author=self.olga, content="Two poles")
        self.client.force_login(self.cleo)
        response = self.client.get(f"/todos/{self.todo.pk}/")
        self.assertContains(response, "Two poles")
        self.assertNotContains(response, "olga.private")

    def test_the_organization_named_once(self):
        # ``display_name`` adds the organization, which "Someone at …"
        # already has (verification round 7)
        item_ops.add_comment(self.todo, author=self.olga, content="Two poles")
        with reading_as(self.cleo):
            self.assertEqual(self.olga.display_name, "Someone at Other Client Ltd")
        with reading_as(self.ada):
            self.assertEqual(self.olga.display_name, f"{ADDRESS}, Other Client Ltd")
        self.client.force_login(self.cleo)
        response = self.client.get(f"/todos/{self.todo.pk}/")
        self.assertContains(response, "Two poles")
        self.assertNotContains(response, "Other Client Ltd, Other Client Ltd")

    @override_settings(DEFAULT_FROM_EMAIL="biwak@example.org")
    def test_a_mails_sender(self):
        import datetime as dt

        from django.utils import timezone

        from biwak.activity.operations import subscribe

        subscribe(self.ada, self.todo)
        subscribe(self.cleo, self.todo)
        with self.captureOnCommitCallbacks(execute=True):
            item_ops.add_comment(self.todo, author=self.olga, content="Two poles")
        with self.captureOnCommitCallbacks(execute=True):
            send_mails(now=timezone.now() + dt.timedelta(minutes=11))
        (message,) = [m for m in mail.outbox if m.to == [self.cleo.email]]
        self.assertEqual(
            message.from_email,
            '"Someone at Other Client Ltd (Biwak)" <biwak@example.org>',
        )
        self.assertNotIn("olga.private", message.body)
        (message,) = [m for m in mail.outbox if m.to == [self.ada.email]]
        self.assertIn(ADDRESS, message.from_email)


class MentionListAddressesTest(TestCase):
    """The ``@`` list's addresses follow ``shows_email()`` like the rest of
    the API (verification round 6): clients see their own organization's"""

    def setUp(self):
        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.carl = person("Carl", client=True)
        self.project = project(members=[self.ada, self.cleo, self.carl])
        todolist = item_ops.create_list(
            project=self.project, title="Packing", creator=self.ada, visible=True
        )
        self.todo = item_ops.create_todo(
            todolist=todolist, title="Order the tent", creator=self.ada
        )

    def test_a_client(self):
        self.client.force_login(self.cleo)
        people = {
            p["id"]: p["email"]
            for p in self.client.get(f"/items/{self.todo.pk}/mentionable/?q=").json()
        }
        self.assertEqual(people[self.carl.pk], "carl@example.org")
        self.assertEqual(people[self.ada.pk], "")


@override_settings(DEFAULT_FROM_EMAIL="biwak@example.org")
class MailsFromNamelessStaffTest(TestCase):
    """The invitation and the sign-in reset mail are rendered for their
    recipient, like the other mails (verification round 7): a client
    reads "Someone at …" for a nameless sender, never the address"""

    def setUp(self):
        self.sam = person("Sam", is_admin=True)
        self.sam.full_name = ""
        self.sam.email = "sam.private@agency.example"
        self.sam.save()
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.sam, self.cleo])

    def assertWithoutAddress(self, message):
        for text in [message.subject, message.from_email, message.body]:
            self.assertNotIn("sam.private", text)
        self.assertIn("Someone at", message.subject)

    def test_the_invitation(self):
        self.client.force_login(self.sam)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                f"/api/v1/projects/{self.project.pk}/members/invite/",
                {"email": "nina@example.org", "name": "Nina Example"},
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 201, response.content)
        (message,) = [m for m in mail.outbox if m.to == ["nina@example.org"]]
        self.assertWithoutAddress(message)

    def test_an_invitation_to_staff_names_the_address(self):
        from biwak.projects import operations as project_ops

        with self.captureOnCommitCallbacks(execute=True):
            project_ops.send_invitation([self.project], person("Ada"), actor=self.sam)
        (message,) = mail.outbox
        self.assertIn("sam.private@agency.example", message.subject)

    def test_the_sign_in_reset(self):
        from biwak.accounts.models import APIToken

        APIToken.create_for(user=self.cleo, title="T", access="read")
        self.client.force_login(self.sam)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(f"/people/{self.cleo.pk}/reset-sign-in/")
        (message,) = [m for m in mail.outbox if m.to == [self.cleo.email]]
        self.assertWithoutAddress(message)


class MentionLabelsTest(TestCase):
    """A mention's label is safe for every reader (verification round 7):
    stored as the neutral name for people without one, never their
    address or its local part (the typist's view), and such labels
    already stored read as the neutral name where the label is shown"""

    def setUp(self):
        from biwak.accounts.models import APIToken

        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.other = Organization.objects.create(name="Other Client Ltd", kind="client")
        self.olga = person("Olga", client=True, organization=self.other)
        self.olga.full_name = ""
        self.olga.email = ADDRESS
        self.olga.save()
        # Own staff, not in the project
        self.sam = person("Sam")
        self.sam.full_name = ""
        self.sam.email = "sam.private@agency.example"
        self.sam.save()
        self.project = project(members=[self.ada, self.cleo, self.olga])
        self.todolist = item_ops.create_list(
            project=self.project, title="Packing", creator=self.ada, visible=True
        )
        self.todo = item_ops.create_todo(
            todolist=self.todolist, title="Order the tent", creator=self.ada
        )
        _token, self.secret = APIToken.create_for(
            user=self.ada, title="T", access="write"
        )

    def comments_for_cleo(self):
        self.client.force_login(self.cleo)
        return self.client.get(f"/api/v1/items/{self.todo.pk}/comments/").json()

    def test_the_list_labels(self):
        self.client.force_login(self.ada)
        (olga,) = [
            p
            for p in self.client.get(f"/items/{self.todo.pk}/mentionable/?q=").json()
            if p["id"] == self.olga.pk
        ]
        self.assertEqual(olga["short_name"], "olga.private")
        self.assertEqual(olga["label"], "Someone at Other Client Ltd")
        (ada,) = [
            p
            for p in self.client.get(f"/items/{self.todo.pk}/mentionable/?q=").json()
            if p["id"] == self.ada.pk
        ]
        self.assertEqual(ada["label"], "Ada")

    def test_the_api_by_address(self):
        response = self.client.post(
            f"/api/v1/items/{self.todo.pk}/comments/",
            {"content": f"Ask @{ADDRESS}"},
            content_type="application/json",
            headers={"authorization": f"Bearer {self.secret}"},
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(
            response.json()["content"],
            f"Ask [@Someone at Other Client Ltd](person:{self.olga.pk})",
        )
        self.assertNotIn("olga.private", str(self.comments_for_cleo()))

    def test_the_api_with_the_syntax(self):
        # Written with the API's ``short_name`` for staff, the local part
        response = self.client.post(
            f"/api/v1/items/{self.todo.pk}/comments/",
            {"content": f"Ask [@olga.private](person:{self.olga.pk})"},
            content_type="application/json",
            headers={"authorization": f"Bearer {self.secret}"},
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertNotIn("olga.private", str(self.comments_for_cleo()))

    def test_an_organization_with_brackets(self):
        # Left out of the label, which they would end early (found
        # 2026-11-29, verification round 8)
        self.other.name = "Other Client [Zurich]"
        self.other.save()
        response = self.client.post(
            f"/api/v1/items/{self.todo.pk}/comments/",
            {"content": f"Ask @{ADDRESS}"},
            content_type="application/json",
            headers={"authorization": f"Bearer {self.secret}"},
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(
            response.json()["content"],
            f"Ask [@Someone at Other Client Zurich](person:{self.olga.pk})",
        )
        self.assertTrue(Mention.objects.filter(user=self.olga).exists())

    def test_a_stored_label_of_somebody_unknown(self):
        # Stored before: Sam can't see the item, so pages show the label
        item_ops.add_comment(
            self.todo,
            author=self.ada,
            content=f"Ask [@sam.private](person:{self.sam.pk})",
        )
        self.client.force_login(self.cleo)
        response = self.client.get(f"/todos/{self.todo.pk}/")
        self.assertContains(response, "Ask @Someone at Our organization")
        self.assertNotContains(response, "sam.private")
        (comment,) = self.comments_for_cleo()["results"]
        self.assertNotIn("sam.private", comment["content_html"])

    def test_a_title(self):
        from biwak.activity import mentions

        with reading_as(self.cleo):
            self.assertEqual(
                mentions.plain(f"Ask [@sam.private](person:{self.sam.pk})", self.todo),
                "Ask @Someone at Our organization",
            )
            # A label typed by hand stays
            self.assertEqual(
                mentions.plain(f"Ask [@Sam](person:{self.sam.pk})", self.todo),
                "Ask @Sam",
            )

    def test_a_stored_neutral_label(self):
        """Shown as the reader's current name for the person, in the
        reader's language (decided 2026-11-29 by the user, verification
        round 8: "Someone at Old Ltd" went stale, in the typist's
        language); readers who may not know the person read it with the
        organization as written, never their name (specs/access.md)"""
        from django.utils import translation

        from biwak.activity import mentions

        text = f"Ask [@Jemand von Old Ltd](person:{self.olga.pk})"
        # Olga can't see the item any more: the label is shown
        self.project.memberships.filter(user=self.olga).delete()
        for reader, language, shown in [
            (self.ada, "en", "Ask @olga.private"),
            (self.cleo, "en", "Ask @Someone at Old Ltd"),
            (self.cleo, "de", "Ask @Jemand von Old Ltd"),
            (None, "en", "Ask @Someone at Old Ltd"),
        ]:
            with (
                self.subTest(reader=reader, language=language),
                reading_as(reader),
                translation.override(language),
            ):
                self.assertEqual(mentions.plain(text, self.todo), shown)
        item_ops.add_comment(self.todo, author=self.ada, content=text)
        self.client.force_login(self.cleo)
        response = self.client.get(f"/todos/{self.todo.pk}/")
        self.assertContains(response, "Ask @Someone at Old Ltd")
        self.client.force_login(self.ada)
        response = self.client.get(f"/todos/{self.todo.pk}/")
        self.assertContains(response, "Ask @olga.private")
        # Named since
        self.olga.full_name = "Olga Example"
        self.olga.save()
        # A new request (names are computed once per reader)
        self.ada.refresh_from_db()
        del self.ada._display_names
        with reading_as(self.ada):
            self.assertEqual(mentions.plain(text, self.todo), "Ask @Olga")
        with reading_as(self.cleo):
            self.assertEqual(mentions.plain(text, self.todo), "Ask @Someone at Old Ltd")
        # A label typed by hand stays
        with reading_as(self.ada):
            self.assertEqual(
                mentions.plain(
                    f"Ask [@Someone special](person:{self.olga.pk})", self.todo
                ),
                "Ask @Someone special",
            )

    def test_the_editors_names(self):
        """The editors show stale labels as pages do (``data-mention-names``,
        verification round 8); a current label isn't there"""
        import html
        import json
        import re

        from biwak.items.models import Todo

        Todo.objects.filter(item=self.todo).update(
            notes=f"Ask [@Jemand von Old Ltd](person:{self.olga.pk}) and"
            f" [@Ada](person:{self.ada.pk})"
        )
        self.client.force_login(self.ada)
        response = self.client.get(f"/todos/{self.todo.pk}/edit/")
        (names,) = re.findall(r'data-mention-names="([^"]*)"', response.text)
        self.assertEqual(
            json.loads(html.unescape(names)), {str(self.olga.pk): "olga.private"}
        )

    def test_a_label_typed_by_hand_in_a_page_form(self):
        """An address typed as the label is stored as the neutral name, like
        the API (verification round 8)"""
        from biwak.items.models import Comment

        self.client.force_login(self.ada)
        self.client.post(
            f"/todos/{self.todo.pk}/",
            {
                "form": "comment",
                "content": f"Ask [@olga.private](person:{self.olga.pk})",
            },
        )
        self.assertEqual(
            Comment.objects.get(item=self.todo).content,
            f"Ask [@Someone at Other Client Ltd](person:{self.olga.pk})",
        )


class UnchangedLabelsTest(TestCase):
    """Saving a text unchanged changes nothing (found 2026-11-29,
    verification round 9): its labels stay as stored and no edit is
    recorded; a label that was the person's name when written isn't an
    address after a rename"""

    def setUp(self):
        from biwak.accounts.models import User

        self.ada = person("Ada")
        self.hans = person("Hans")
        self.sam = User.objects.create_user("sam@example.org", full_name="")
        self.project = project(members=[self.ada, self.hans, self.sam])
        self.item = item_ops.create_message(
            project=self.project, title="Hello", creator=self.ada
        )

    def save_unchanged(self, text):
        from biwak.activity.models import Action, Event
        from biwak.items.models import Message

        Message.objects.filter(item=self.item).update(content=text)
        edits = Event.objects.filter(item=self.item, action=Action.EDITED)
        before = edits.count()
        self.client.force_login(self.ada)
        response = self.client.post(
            f"/messages/{self.item.pk}/edit/",
            {"title": "Hello", "content": text, "category": ""},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Message.objects.get(item=self.item).content, text)
        self.assertEqual(edits.count(), before)

    def test_a_renamed_person(self):
        from biwak.accounts import operations as account_ops

        text = f"Ask [@Hans](person:{self.hans.pk}) about it."
        account_ops.set_name(self.hans, full_name="Johannes Example", short_name="")
        self.save_unchanged(text)

    def test_an_address_stored_before(self):
        # Before verification round 7: shown as the neutral name, but kept
        self.save_unchanged(f"Ask [@sam](person:{self.sam.pk}) about it.")

    def test_a_new_address_label(self):
        from biwak.items.models import Message

        self.client.force_login(self.ada)
        old = f"Ask [@sam](person:{self.sam.pk})."
        Message.objects.filter(item=self.item).update(content=old)
        self.client.post(
            f"/messages/{self.item.pk}/edit/",
            {
                "title": "Hello",
                "content": f"{old} And [@sam](person:{self.sam.pk}) again.",
                "category": "",
            },
        )
        # The same mention as before stays as it was, written again too
        self.assertEqual(
            Message.objects.get(item=self.item).content,
            f"{old} And [@sam](person:{self.sam.pk}) again.",
        )
        self.client.post(
            f"/messages/{self.item.pk}/edit/",
            {
                "title": "Hello",
                "content": f"Ask [@sam@example.org](person:{self.sam.pk}).",
                "category": "",
            },
        )
        self.assertEqual(
            Message.objects.get(item=self.item).content,
            f"Ask [@Someone](person:{self.sam.pk}).",
        )

    def test_the_api(self):
        from biwak.accounts import operations as account_ops
        from biwak.accounts.models import APIToken
        from biwak.activity.models import Action, Event
        from biwak.items.models import Message

        text = f"Ask [@Hans](person:{self.hans.pk}) and [@sam](person:{self.sam.pk})."
        Message.objects.filter(item=self.item).update(content=text)
        account_ops.set_name(self.hans, full_name="Johannes Example", short_name="")
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        response = self.client.patch(
            f"/api/v1/messages/{self.item.pk}/",
            {"content": text},
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(Message.objects.get(item=self.item).content, text)
        self.assertFalse(
            Event.objects.filter(item=self.item, action=Action.EDITED).exists()
        )


class FieldEditorNamesTest(TestCase):
    """The fields' editors name people as the page does: the form's item
    decides whom the reader may know (found 2026-11-29, verification round
    9: without it clients read the neutral name for a person the page
    names)"""

    def setUp(self):
        from biwak.items.models import Todo

        self.ada = person("Ada")
        self.cleo = person("Cleo", client=True)
        self.carl = person("Carl", client=True)  # Cleo's colleague
        self.project = project(members=[self.ada, self.cleo, self.carl])
        todolist = item_ops.create_list(
            project=self.project, title="Packing", creator=self.ada, visible=True
        )
        self.todo = item_ops.create_todo(
            todolist=todolist, title="Order the tent", creator=self.ada
        )
        self.text = f"Ask [@Jemand von Example Client Ltd](person:{self.carl.pk})"
        Todo.objects.filter(item=self.todo).update(notes=self.text)

    def names(self, response):
        import html
        import json
        import re

        (names,) = re.findall(r'data-mention-names="([^"]*)"', response.text)
        return json.loads(html.unescape(names))

    def test_the_page_and_the_field_agree(self):
        self.client.force_login(self.cleo)
        page = self.client.get(f"/todos/{self.todo.pk}/")
        self.assertContains(page, "@Carl")
        self.assertNotContains(page, "Someone at Example Client Ltd")
        response = self.client.get(f"/todos/{self.todo.pk}/edit/")
        self.assertEqual(self.names(response), {str(self.carl.pk): "Carl"})

    def test_a_new_items_form(self):
        """A new message's form shown again (an error): the project's
        people"""
        self.client.force_login(self.cleo)
        response = self.client.post(
            f"/projects/{self.project.pk}/messages/new/",
            {"title": "", "content": self.text},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.names(response), {str(self.carl.pk): "Carl"})
