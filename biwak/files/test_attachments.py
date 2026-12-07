import datetime as dt
import io
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import boto3
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from moto import mock_aws

from biwak.accounts.models import APIToken
from biwak.files import attachments, operations
from biwak.files.models import MAX_SIZE, Attachment
from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.templatetags.biwak import markdown, render_markdown
from biwak.test_utils import person, project


PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08"
    b"\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00"
    b"\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


def upload(project, user, name="sketch.png", content=PNG):
    return attachments.upload(
        project=project, file=ContentFile(content, name=name), uploaded_by=user
    )


class Fixture:
    def setUp(self):
        self.ada = person("Ada")
        self.bob = person("Bob")
        self.cleo = person("Cleo", client=True)
        self.project = project(members=[self.ada, self.cleo])
        self.internal = ops.create_list(
            project=self.project, title="Internal", creator=self.ada
        )
        self.shared = ops.create_list(
            project=self.project, title="Shared", creator=self.ada, visible=True
        )
        self.secret = ops.create_todo(
            todolist=self.internal, title="Secret", creator=self.ada
        )
        self.todo = ops.create_todo(
            todolist=self.shared, title="Visible", creator=self.ada
        )

    def status(self, url, **kwargs):
        """The status of a GET; reading the file closes it (the test
        client's wrapper)"""
        response = self.client.get(url, **kwargs)
        if response.streaming:
            b"".join(response.streaming_content)
        return response.status_code

    def visible(self, user, attachment):
        return Attachment.objects.visible_to(user).filter(pk=attachment.pk).exists()


class OperationsTest(Fixture, TestCase):
    def test_upload(self):
        attachment = upload(self.project, self.ada, name="../dir\\My  sketch.png")
        self.assertEqual(attachment.name, "My sketch.png")
        self.assertEqual(attachment.content_type, "image/png")
        self.assertEqual(attachment.size, len(PNG))
        self.assertEqual(len(attachment.key), 16)
        self.assertTrue(
            attachment.file.name.startswith(
                f"files/{self.project.pk}/{attachment.key}/"
            )
        )
        with attachment.file.open("rb") as file:
            self.assertEqual(file.read(), PNG)
        self.assertEqual(
            attachment.markdown, f"![My sketch.png](attachment:{attachment.key})"
        )
        self.assertIsNone(attachment.item)

        pdf = upload(self.project, self.ada, name="Plan [v2].pdf", content=b"%PDF")
        self.assertEqual(pdf.content_type, "application/pdf")
        self.assertEqual(pdf.markdown, rf"[Plan \[v2\].pdf](attachment:{pdf.key})")
        # The name decides the type, not what the browser claims
        self.assertEqual(
            upload(self.project, self.ada, name="x", content=b"<html>").content_type,
            "application/octet-stream",
        )

    def test_size_limit(self):
        file = ContentFile(b"x", name="big.bin")
        file.size = MAX_SIZE + 1
        with self.assertRaises(attachments.UploadError):
            attachments.upload(project=self.project, file=file, uploaded_by=self.ada)
        self.assertFalse(Attachment.objects.exists())

    def test_linking_when_texts_are_saved(self):
        a, b, c = (upload(self.project, self.ada) for _i in range(3))
        todo = ops.create_todo(
            todolist=self.internal,
            title="With a sketch",
            creator=self.ada,
            notes=f"See {a.markdown}",
        )
        a.refresh_from_db()
        self.assertEqual(a.item, todo)

        ops.update_todo(self.todo, actor=self.ada, notes=f"[b](attachment:{b.key})")
        b.refresh_from_db()
        self.assertEqual(b.item, self.todo)
        # Linked once, it stays with its item
        ops.update_todo(todo, actor=self.ada, notes=b.markdown)
        b.refresh_from_db()
        self.assertEqual(b.item, self.todo)

        ops.add_comment(self.secret, author=self.ada, content=c.markdown)
        c.refresh_from_db()
        self.assertEqual(c.item, self.secret)

        message = ops.create_message(
            project=self.project,
            title="News",
            creator=self.ada,
            content=upload(self.project, self.ada).markdown,
        )
        self.assertEqual(message.attachments.count(), 1)

    def test_linking_lists_descriptions(self):
        # A list's description is a Markdown field with the toolbar too
        a, b = (upload(self.project, self.ada) for _i in range(2))
        todolist = ops.create_list(
            project=self.project,
            title="Launch",
            creator=self.ada,
            description=a.markdown,
        )
        a.refresh_from_db()
        self.assertEqual(a.item, todolist)
        ops.update_list(self.internal, actor=self.ada, description=b.markdown)
        b.refresh_from_db()
        self.assertEqual(b.item, self.internal)

    def test_linking_only_own_uploads_in_the_project(self):
        other = project("Other", members=[self.ada])
        elsewhere = upload(other, self.ada)
        bobs = upload(self.project, self.bob)
        ops.add_comment(
            self.todo,
            author=self.ada,
            content=f"{elsewhere.markdown} {bobs.markdown}",
        )
        self.assertFalse(Attachment.objects.filter(item__isnull=False).exists())

    def test_linking_own_uploads_from_before_a_move(self):
        """A form left open while its item (or what it's in) moved to
        another project uploads into the old one: linked and moved along"""
        new = project("Relaunch", members=[self.ada, self.cleo])
        doc = ops.create_doc(project=self.project, title="Minutes", creator=self.ada)
        for_doc, for_comment = (upload(self.project, self.ada) for _i in range(2))
        ops.move_to_project(doc, project=new, actor=self.bob)
        ops.move_to_project(self.shared, project=new, actor=self.bob)
        operations.update_doc(
            Item.objects.get(pk=doc.pk), actor=self.ada, content=for_doc.markdown
        )
        ops.add_comment(
            Item.objects.get(pk=self.todo.pk),
            author=self.ada,
            content=for_comment.markdown,
        )
        for attachment, item in [(for_doc, doc), (for_comment, self.todo)]:
            with self.subTest(item=item):
                attachment.refresh_from_db()
                self.assertEqual(attachment.item, item)
                self.assertEqual(attachment.project, new)
        # Still only one's own, and not from projects it never was in
        bobs = upload(self.project, self.bob)
        elsewhere = upload(project("Other", members=[self.ada]), self.ada)
        ops.add_comment(
            Item.objects.get(pk=self.todo.pk),
            author=self.ada,
            content=f"{bobs.markdown} {elsewhere.markdown}",
        )
        self.assertFalse(
            Attachment.objects.filter(
                pk__in=[bobs.pk, elsewhere.pk], item__isnull=False
            ).exists()
        )

    def test_visibility(self):
        """Through the item, unlinked ones only for their uploader"""
        unlinked = upload(self.project, self.ada)
        self.assertTrue(self.visible(self.ada, unlinked))
        self.assertFalse(self.visible(self.bob, unlinked))
        self.assertFalse(self.visible(self.cleo, unlinked))

        secret = upload(self.project, self.ada)
        ops.update_todo(self.secret, actor=self.ada, notes=secret.markdown)
        shared = upload(self.project, self.ada)
        ops.add_comment(self.todo, author=self.ada, content=shared.markdown)
        for user, attachment, expected in [
            (self.ada, secret, True),
            (self.bob, secret, True),
            (self.cleo, secret, False),
            (self.cleo, shared, True),
        ]:
            with self.subTest(user=user, attachment=attachment):
                self.assertEqual(self.visible(user, attachment), expected)

        # Follows the item when it moves and when the switch changes
        ops.move_todo(self.todo, todolist=self.internal, actor=self.ada)
        self.assertFalse(self.visible(self.cleo, shared))
        ops.set_visibility(self.internal, visible=True, actor=self.ada)
        self.assertTrue(self.visible(self.cleo, secret))
        self.assertTrue(self.visible(self.cleo, shared))
        # Trashed items' attachments are gone with them
        ops.trash(self.secret, actor=self.ada)
        self.assertFalse(self.visible(self.ada, secret))

        # Not in limited projects people can't open
        limited = project("Limited", all_access=False, members=[self.ada])
        own = upload(limited, self.bob)
        self.assertFalse(self.visible(self.bob, own))

    def test_delete_unlinked_and_purge(self):
        old = upload(self.project, self.ada)
        recent = upload(self.project, self.ada)
        linked = upload(self.project, self.ada)
        ops.update_todo(self.secret, actor=self.ada, notes=linked.markdown)
        Attachment.objects.filter(pk__in=[old.pk, linked.pk]).update(
            created_at=timezone.now() - dt.timedelta(days=2)
        )
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(attachments.delete_unlinked(), 1)
        self.assertFalse(default_storage.exists(old.file.name))
        self.assertTrue(default_storage.exists(recent.file.name))
        self.assertEqual(
            set(Attachment.objects.values_list("pk", flat=True)),
            {recent.pk, linked.pk},
        )

        # Deleting the item for good deletes its attachments' files
        ops.trash(self.internal, actor=self.ada)
        with self.captureOnCommitCallbacks(execute=True):
            ops.purge_trash(now=timezone.now() + dt.timedelta(days=31))
        self.assertFalse(Item.objects.filter(pk=self.secret.pk).exists())
        self.assertFalse(Attachment.objects.filter(pk=linked.pk).exists())
        self.assertFalse(default_storage.exists(linked.file.name))

    def test_fairy_tasks(self):
        old = upload(self.project, self.ada)
        Attachment.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - dt.timedelta(days=2)
        )
        with self.captureOnCommitCallbacks(execute=True):
            call_command("fairy_tasks", stdout=io.StringIO())
        self.assertFalse(Attachment.objects.exists())
        self.assertFalse(default_storage.exists(old.file.name))

    def test_markdown(self):
        image = upload(self.project, self.ada)
        pdf = upload(self.project, self.ada, name="plan.pdf", content=b"%PDF")
        notes = (
            f"{image.markdown}\n\n{pdf.markdown}\n\n"
            "[gone](attachment:aaaaaaaaaaaaaaaa) [web](https://example.org)"
        )
        ops.update_todo(self.todo, actor=self.ada, notes=notes)
        html = str(markdown(notes, self.todo))
        # Pages: the storage's URL (on disk MEDIA_URL; specs/files.md)
        self.assertIn(
            f'<img src="{image.file.url}" alt="sketch.png"'
            ' class="wb-attachment-image" loading="lazy"',
            html,
        )
        self.assertIn(f'<a href="{pdf.file.url}">plan.pdf</a>', html)
        self.assertIn("<p>attachment <a", html)  # gone
        self.assertIn(
            '<a href="https://example.org" target="_blank" rel="noopener noreferrer">'
            "web</a>",
            html,
        )
        self.assertIn(
            f'src="http://127.0.0.1:8000/attachments/{image.key}/',
            str(render_markdown(image.markdown, self.todo, absolute=True)),
        )


class SharedFilesTest(Fixture, TestCase):
    """The next to-do of a repeating one shares the attachments its notes
    show: rows of its own, the same stored file, deleted with its last
    row (decided 2026-11-28, specs/files.md)"""

    def test_the_next_todo_shares_the_files(self):
        plan = upload(self.project, self.ada, name="plan.pdf", content=b"%PDF")
        # In a project Ada doesn't see: it stays another item's
        limited = project("Limited", members=[self.bob], all_access=False)
        elsewhere = upload(limited, self.bob, name="other.png")
        todolist = ops.create_list(project=limited, title="Bob's", creator=self.bob)
        ops.create_todo(
            todolist=todolist, title="Bob's", creator=self.bob, notes=elsewhere.markdown
        )
        item = ops.create_todo(
            todolist=self.shared,
            title="Water the plants",
            creator=self.ada,
            notes=f"{plan.markdown} [not its own](attachment:{elsewhere.key})",
            recurrence="FREQ=WEEKLY",
        )
        ops.complete(item, actor=self.bob)
        following = Item.objects.get(todo__previous=item)
        [shared] = Attachment.objects.filter(item=following)
        self.assertNotEqual(shared.key, plan.key)
        self.assertEqual(shared.file.name, plan.file.name)
        self.assertEqual(
            (shared.name, shared.size, shared.uploaded_by),
            ("plan.pdf", plan.size, self.ada),
        )
        self.assertEqual(
            following.todo.notes,
            f"{shared.markdown} [not its own](attachment:{elsewhere.key})",
        )
        self.assertIn(
            f"/attachments/{shared.key}/plan.pdf",
            str(render_markdown(following.todo.notes, following, absolute=True)),
        )
        # Moving it renames nothing
        other = project("Other", members=[self.ada, self.cleo])
        ops.move_to_project(self.shared, project=other, actor=self.ada)
        shared.refresh_from_db()
        self.assertEqual(shared.file.name, plan.file.name)

        # The completed one deleted for good: the file stays for the next
        # (read again: moved, the old instance is refused, ``MovedAway``)
        item.refresh_from_db()
        following.refresh_from_db()
        ops.trash(item, actor=self.ada)
        with self.captureOnCommitCallbacks(execute=True):
            ops.purge_trash(now=timezone.now() + dt.timedelta(days=31))
        self.assertFalse(Attachment.objects.filter(pk=plan.pk).exists())
        self.assertTrue(default_storage.exists(shared.file.name))
        self.client.force_login(self.cleo)
        self.assertEqual(self.status(shared.get_absolute_url()), 200)
        # With its last row it goes
        ops.trash(following, actor=self.ada)
        with self.captureOnCommitCallbacks(execute=True):
            ops.purge_trash(now=timezone.now() + dt.timedelta(days=31))
        self.assertFalse(default_storage.exists(shared.file.name))


class ForeignReferencesTest(Fixture, TestCase):
    """A reference to an attachment of another item (copied from an
    internal to-do into a visible one by somebody who doesn't see it) shows
    neither its name nor its URL, which has the name: a plain "attachment"
    (specs/files.md)"""

    def setUp(self):
        super().setUp()
        self.salaries = upload(self.project, self.ada, name="Salaries 2027.pdf")
        ops.update_todo(self.secret, actor=self.ada, notes=self.salaries.markdown)
        self.own = upload(self.project, self.cleo, name="sketch.png")
        ops.update_todo(
            self.todo,
            actor=self.cleo,
            notes=f"{self.own.markdown} [the table](attachment:{self.salaries.key})"
            f" ![chart](attachment:{self.salaries.key})",
        )

    def test_rendering(self):
        html = str(markdown(self.todo.todo.notes, self.todo))
        self.assertIn(self.own.file.url, html)
        self.assertNotIn("Salaries", html)
        self.assertNotIn(self.salaries.key, html)
        self.assertNotIn("the table", html)
        self.assertIn(' loading="lazy" /> attachment attachment</p>', html)
        # Still linked where it belongs
        html = str(markdown(self.secret.todo.notes, self.secret))
        self.assertIn(self.salaries.file.url, html)

    def test_page_and_api(self):
        self.client.force_login(self.cleo)
        response = self.client.get(self.todo.get_absolute_url())
        self.assertContains(response, self.own.file.url)
        # (The key is in the to-do's form, without the name)
        self.assertNotContains(response, "Salaries")
        _token, secret = APIToken.create_for(user=self.cleo, title="T", access="read")
        data = self.client.get(
            f"/api/v1/todos/{self.todo.pk}/",
            headers={"authorization": f"Bearer {secret}"},
        ).json()
        self.assertIn(f"/attachments/{self.own.key}/sketch.png", data["notes_html"])
        self.assertNotIn("Salaries", data["notes_html"])
        self.assertNotIn(self.salaries.key, data["notes_html"])


class ViewsTest(Fixture, TestCase):
    def post_file(self, name="sketch.png", content=PNG, project=None):
        return self.client.post(
            f"/projects/{(project or self.project).pk}/attachments/",
            {"file": SimpleUploadedFile(name, content)},
        )

    def test_upload_and_download(self):
        self.client.force_login(self.ada)
        response = self.post_file()
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["markdown"], f"![sketch.png](attachment:{data['key']})")
        self.assertEqual(data["url"], f"/attachments/{data['key']}/sketch.png")
        self.assertEqual(self.client.post("/projects/1/attachments/x").status_code, 404)
        self.assertEqual(
            self.client.post(f"/projects/{self.project.pk}/attachments/").status_code,
            400,
        )

        response = self.client.get(data["url"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), PNG)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertTrue(response["Content-Disposition"].startswith("inline"))
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        # The name in the URL is only for people
        self.assertEqual(self.status(f"/attachments/{data['key']}/other.png"), 200)

        # Saving the to-do links it, and the to-do page shows it
        response = self.client.post(
            self.secret.get_absolute_url(),
            {"form": "todo", "title": "Secret", "notes": data["markdown"]},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Attachment.objects.get().item_id, self.secret.pk)
        response = self.client.get(self.secret.get_absolute_url())
        stored = Attachment.objects.get().file.url
        self.assertContains(response, f'<img src="{stored}"')
        self.assertContains(response, "data-attachments=")
        self.assertContains(response, "Attach files")

        # Bob sees the to-do, so he sees the attachment too
        self.client.force_login(self.bob)
        self.assertEqual(self.status(data["url"]), 200)

    def test_empty_files_are_refused(self):
        """Like the API's (decided 2026-11-28 by the user, verification
        round 2; found in round 3: the pages' upload stored them)"""
        self.client.force_login(self.ada)
        response = self.post_file(name="empty.txt", content=b"")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {"detail": "The submitted file is empty."})
        self.assertFalse(Attachment.objects.exists())

    def test_client(self):
        self.client.force_login(self.cleo)
        response = self.post_file(name="from-cleo.png")
        self.assertEqual(response.status_code, 201)
        key = response.json()["key"]
        response = self.client.post(
            self.todo.get_absolute_url(),
            {"form": "comment", "content": f"Here: ![x](attachment:{key})"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Attachment.objects.get(key=key).item_id, self.todo.pk)
        self.assertEqual(self.status(f"/attachments/{key}/x"), 200)

        # An attachment of an internal to-do: 404, also by its key
        secret = upload(self.project, self.ada)
        ops.update_todo(self.secret, actor=self.ada, notes=secret.markdown)
        self.assertEqual(self.status(secret.get_absolute_url()), 404)
        # Somebody else's unlinked upload: 404
        unlinked = upload(self.project, self.ada)
        self.assertEqual(self.status(unlinked.get_absolute_url()), 404)
        # Moving the to-do into the internal list hides its attachments
        ops.move_todo(self.todo, todolist=self.internal, actor=self.ada)
        self.assertEqual(self.status(f"/attachments/{key}/x"), 404)
        # Not into projects the client isn't a member of
        other = project("Other", members=[self.ada])
        self.assertEqual(self.post_file(project=other).status_code, 404)

    def test_dangerous_types_are_downloads(self):
        self.client.force_login(self.ada)
        for name, content, inline in [
            ("evil.svg", b"<svg onload='alert(1)'/>", False),
            ("evil.html", b"<script>alert(1)</script>", False),
            ("notes.txt", b"hello", False),
            ("plan.pdf", b"%PDF", True),
        ]:
            with self.subTest(name=name):
                url = self.post_file(name=name, content=content).json()["url"]
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                disposition = response["Content-Disposition"]
                self.assertEqual(disposition.startswith("inline"), inline)
                self.assertEqual(disposition.startswith("attachment"), not inline)
                self.assertEqual(response["X-Content-Type-Options"], "nosniff")
                b"".join(response.streaming_content)

    def test_too_large(self):
        self.client.force_login(self.ada)
        with patch.object(attachments, "MAX_SIZE", 3):
            response = self.post_file()
        self.assertEqual(response.status_code, 413)
        self.assertIn("at most", response.json()["detail"])
        self.assertFalse(Attachment.objects.exists())

    def test_inline_add_form(self):
        self.client.force_login(self.ada)
        response = self.client.get(self.shared.get_absolute_url())
        self.assertContains(
            response, f'data-attachments="/projects/{self.project.pk}/attachments/"'
        )


@mock_aws
@override_settings(
    STORAGES={
        "default": {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": {
                "bucket_name": "biwak-test",
                "access_key": "testing",
                "secret_key": "testing",
                "region_name": "us-east-1",
                "default_acl": None,
                "querystring_auth": True,
                "file_overwrite": False,
                "signature_version": "s3v4",
            },
        },
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        },
    }
)
class BucketTest(Fixture, TestCase):
    def setUp(self):
        super().setUp()
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="biwak-test")

    def test_presigned_redirect(self):
        attachment = upload(self.project, self.ada, name="evil.svg", content=b"<svg/>")
        objects = boto3.client("s3", region_name="us-east-1").list_objects_v2(
            Bucket="biwak-test"
        )
        self.assertEqual(
            [o["Key"] for o in objects["Contents"]], [attachment.file.name]
        )
        ops.update_todo(self.secret, actor=self.ada, notes=attachment.markdown)

        self.client.force_login(self.ada)
        response = self.client.get(attachment.get_absolute_url())
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        url = urlsplit(response["Location"])
        self.assertIn("biwak-test", url.netloc + url.path)
        query = parse_qs(url.query)
        self.assertEqual(query["X-Amz-Expires"], ["3600"])
        self.assertEqual(query["response-content-type"], ["image/svg+xml"])
        self.assertEqual(
            query["response-content-disposition"], ['attachment; filename="evil.svg"']
        )

        self.client.force_login(self.cleo)
        self.assertEqual(self.status(attachment.get_absolute_url()), 404)

        # Purging deletes the object in the bucket
        ops.trash(self.secret, actor=self.ada)
        with self.captureOnCommitCallbacks(execute=True):
            ops.purge_trash(now=timezone.now() + dt.timedelta(days=31))
        objects = boto3.client("s3", region_name="us-east-1").list_objects_v2(
            Bucket="biwak-test"
        )
        self.assertNotIn("Contents", objects)


def stored_files(project):
    """Every file stored for the project"""
    found = []
    todo = [f"files/{project.pk}"]
    while todo:
        folder = todo.pop()
        try:
            folders, files = default_storage.listdir(folder)
        except FileNotFoundError:
            continue
        todo += [f"{folder}/{f}" for f in folders]
        found += [f"{folder}/{f}" for f in files]
    return found


class StorageNameTest(Fixture, TestCase):
    def test_a_long_name_with_umlauts_is_stored(self):
        name = "ä" * 200 + ".txt"
        attachment = upload(self.project, self.ada, name=name, content=b"x")
        self.assertEqual(attachment.name, name)
        self.assertTrue(attachment.file.name.endswith(".txt"))
        self.assertLessEqual(len(attachment.file.name.rsplit("/", 1)[1].encode()), 255)

    def test_a_long_name_of_a_file_version_is_stored(self):
        item = ops.create_upload(
            project=self.project,
            file=ContentFile(b"x", name="ä" * 200 + ".txt"),
            creator=self.ada,
        )
        version = item.upload.versions.get()
        self.assertEqual(version.name, "ä" * 200 + ".txt")
        self.assertTrue(version.file.name.endswith(".txt"))

    def test_a_name_of_symbols_is_stored(self):
        for name in ["@@", "📄", "📄.png", ".."]:
            with self.subTest(name=name):
                attachment = upload(self.project, self.ada, name=name, content=b"x")
                self.assertEqual(attachment.name, name)
                self.assertTrue(attachment.file.name.startswith("files/"))

    def test_the_upload_endpoint_takes_odd_names(self):
        self.client.force_login(self.ada)
        for name in ["ä" * 200 + ".txt", "@@", "📄"]:
            with self.subTest(name=name):
                response = self.client.post(
                    f"/projects/{self.project.pk}/attachments/",
                    {"file": SimpleUploadedFile(name, b"x")},
                )
                self.assertEqual(response.status_code, 201)

    def test_the_new_file_form_takes_odd_names(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            f"/projects/{self.project.pk}/files/new/",
            {"files": [SimpleUploadedFile("@@", b"x")]},
        )
        self.assertEqual(response.status_code, 302)

    def test_the_extension_survives_shortening(self):
        attachment = upload(self.project, self.ada, name="a" * 300 + ".pdf")
        self.assertTrue(attachment.file.name.endswith(".pdf"))


class RollbackTest(Fixture, TestCase):
    def test_a_failed_upload_leaves_no_file(self):
        with (
            patch.object(Attachment, "save", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            upload(self.project, self.ada)
        self.assertEqual(stored_files(self.project), [])

    def test_a_failed_new_file_leaves_no_file(self):
        with (
            patch.object(attachments, "link", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            ops.create_upload(
                project=self.project,
                file=ContentFile(b"x", name="a.txt"),
                creator=self.ada,
            )
        self.assertEqual(stored_files(self.project), [])

    def test_a_failed_replacement_keeps_only_the_old_file(self):
        from biwak.files import operations as file_ops

        item = ops.create_upload(
            project=self.project,
            file=ContentFile(b"x", name="a.txt"),
            creator=self.ada,
        )
        before = stored_files(self.project)
        with (
            patch.object(file_ops, "record", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            file_ops.replace_upload(
                item, ContentFile(b"y", name="b.txt"), actor=self.ada
            )
        self.assertEqual(stored_files(self.project), before)


class LiveDocUploadTest(Fixture, TestCase):
    """An image attached in the live editor is linked to the doc at once,
    so the other open editors load it before the save (decided 2026-11-29
    by the user, verification round 5: only its uploader could)"""

    def post_file(self, item):
        return self.client.post(
            f"/projects/{self.project.pk}/attachments/?item={item.pk}",
            {"file": SimpleUploadedFile("photo.png", PNG)},
        )

    def test_linked_at_once(self):
        doc = ops.create_doc(project=self.project, title="Minutes", creator=self.ada)
        self.client.force_login(self.ada)
        response = self.client.get(f"/docs/{doc.pk}/edit/")
        self.assertContains(
            response,
            f'data-attachments="/projects/{self.project.pk}/attachments/'
            f'?item={doc.pk}"',
        )
        response = self.post_file(doc)
        self.assertEqual(response.status_code, 201)
        key = response.json()["key"]
        self.assertEqual(Attachment.objects.get(key=key).item_id, doc.pk)
        self.client.force_login(self.bob)
        self.assertEqual(self.status(f"/attachments/{key}/image"), 200)
        # Not to the client, who doesn't see the internal doc
        self.client.force_login(self.cleo)
        self.assertEqual(self.status(f"/attachments/{key}/image"), 404)

    def test_after_a_move_to_another_project(self):
        """The editor left open across a move keeps uploading (verification
        round 6: a 404), into the doc's new project"""
        doc = ops.create_doc(project=self.project, title="Minutes", creator=self.ada)
        self.client.force_login(self.ada)
        self.client.get(f"/docs/{doc.pk}/edit/")
        other = project("Other", members=[self.ada])
        ops.move_to_project(doc, project=other, actor=self.ada)
        response = self.post_file(doc)
        self.assertEqual(response.status_code, 201)
        attachment = Attachment.objects.get(key=response.json()["key"])
        self.assertEqual(
            (attachment.item_id, attachment.project_id), (doc.pk, other.pk)
        )

    def test_a_draft(self):
        """Its creator's draft: they see it, nobody else"""
        draft = ops.create_draft(project=self.project, creator=self.ada)
        self.client.force_login(self.ada)
        key = self.post_file(draft).json()["key"]
        self.assertEqual(Attachment.objects.get(key=key).item_id, draft.pk)
        self.assertEqual(self.status(f"/attachments/{key}/image"), 200)
        self.client.force_login(self.bob)
        self.assertEqual(self.status(f"/attachments/{key}/image"), 404)

    def test_only_into_docs_they_may_change(self):
        doc = ops.create_doc(
            project=self.project, title="Minutes", creator=self.ada, visible=True
        )
        internal = ops.create_doc(project=self.project, title="Notes", creator=self.ada)
        self.client.force_login(self.cleo)
        # Somebody else's doc, and one they don't see: 404
        self.assertEqual(self.post_file(doc).status_code, 404)
        self.assertEqual(self.post_file(internal).status_code, 404)
        self.client.force_login(self.ada)
        self.assertEqual(self.post_file(self.todo).status_code, 404)
        self.assertFalse(Attachment.objects.exists())


class PastedFromAnotherItemTest(Fixture, TestCase):
    """An image pasted from another item into a doc gets the doc's own
    attachment row on save, for references the typist can see, so pages,
    mails and public links render it (decided 2026-11-29 by the user,
    verification round 5: it showed as "attachment")"""

    def setUp(self):
        super().setUp()
        self.photo = upload(self.project, self.ada, name="photo.png")
        ops.update_todo(self.todo, actor=self.ada, notes=self.photo.markdown)
        self.secret_file = upload(self.project, self.ada, name="secret.png")
        ops.update_todo(self.secret, actor=self.ada, notes=self.secret_file.markdown)
        self.doc = ops.create_doc(
            project=self.project, title="Minutes", creator=self.cleo, visible=True
        )

    def type(self, user, text):
        from biwak.collab import live, ytext

        live.prepare(self.doc.pk)
        live.append(self.doc.pk, ytext.edit(live.load(self.doc.pk), text), user)
        operations.save_live(self.doc.pk)
        return Item.objects.get(pk=self.doc.pk)

    def test_own_row_on_save(self):
        from biwak.collab import live, ytext

        doc = self.type(
            self.cleo,
            f"# Minutes\n\n{self.photo.markdown}\n\n{self.secret_file.markdown}",
        )
        own = Attachment.objects.get(item=doc)
        self.assertEqual(own.file.name, self.photo.file.name)
        # Who shared it (decided 2026-12-07, verification round 19)
        self.assertEqual(own.uploaded_by, self.cleo)
        content = doc.doc.content
        self.assertIn(f"attachment:{own.key}", content)
        self.assertNotIn(self.photo.key, content)
        # Not what Cleo can't see: it stays a plain "attachment"
        self.assertIn(self.secret_file.key, content)
        html = str(markdown(content, doc))
        self.assertIn(own.file.url, html)
        # The open editors get the new key
        self.assertEqual(ytext.text(live.load(doc.pk), content), content)
        # Saved again: nothing more
        self.type(self.cleo, content + "\n\nMore")
        self.assertEqual(Attachment.objects.filter(item=doc).count(), 1)
        # The other item's row stays its own
        self.assertEqual(Attachment.objects.get(pk=self.photo.pk).item_id, self.todo.pk)


class SharedWhenNewTest(Fixture, TestCase):
    """Only references new in a save are shared, and only when who typed
    them can see the file; in docs per author of the new reference
    (decided 2026-12-04 by the user, among verification round 15's risks:
    a client's reference to an internal file got its own row,
    downloadable by the client, as soon as staff saved the text for any
    reason)"""

    def setUp(self):
        super().setUp()
        self.secret_file = upload(self.project, self.ada, name="secret.png")
        ops.update_todo(self.secret, actor=self.ada, notes=self.secret_file.markdown)
        self.photo = upload(self.project, self.ada, name="photo.png")
        ops.update_todo(self.todo, actor=self.ada, notes=self.photo.markdown)
        self.typed = ops.create_todo(
            todolist=self.shared,
            title="Cleo's",
            creator=self.cleo,
            notes=self.secret_file.markdown,
        )
        self.typed.refresh_from_db()

    def assertNotShared(self, item):
        self.assertFalse(
            Attachment.objects.filter(
                item=item, file=self.secret_file.file.name
            ).exists()
        )

    def test_todo_notes(self):
        self.assertNotShared(self.typed)
        ops.update_todo(
            self.typed, actor=self.ada, notes=self.typed.todo.notes + "\n\nAda"
        )
        self.assertNotShared(self.typed)
        # What Ada pastes is shared, in the same text
        self.typed.todo.refresh_from_db()
        ops.update_todo(
            self.typed,
            actor=self.ada,
            notes=f"{self.typed.todo.notes}\n\n{self.photo.markdown}",
        )
        self.assertNotShared(self.typed)
        self.typed.todo.refresh_from_db()
        own = Attachment.objects.get(item=self.typed, file=self.photo.file.name)
        self.assertIn(own.key, self.typed.todo.notes)
        self.assertIn(self.secret_file.key, self.typed.todo.notes)

    def test_todo_page(self):
        self.client.force_login(self.ada)
        response = self.client.post(
            self.typed.get_absolute_url(),
            {
                "form": "todo",
                "title": "Cleo's",
                "notes": self.typed.todo.notes + "\n\nAda",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.typed.todo.refresh_from_db()
        self.assertIn("Ada", self.typed.todo.notes)
        self.assertNotShared(self.typed)

    def test_todo_api(self):
        _token, secret = APIToken.create_for(user=self.ada, title="T", access="write")
        response = self.client.patch(
            f"/api/v1/todos/{self.typed.pk}/",
            {"notes": self.typed.todo.notes + "\n\nAda"},
            content_type="application/json",
            headers={"authorization": f"Bearer {secret}"},
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotShared(self.typed)

    def test_message(self):
        message = ops.create_message(
            project=self.project,
            title="News",
            creator=self.cleo,
            content=self.secret_file.markdown,
            visible=True,
        )
        self.assertNotShared(message)
        operations.update_message(
            message, actor=self.ada, content=message.message.content + "\n\nAda"
        )
        self.assertNotShared(message)

    def type(self, doc, user, text):
        from biwak.collab import live, ytext

        live.prepare(doc.pk)
        live.append(doc.pk, ytext.edit(live.load(doc.pk), text), user)

    def test_doc_saved_later(self):
        doc = ops.create_doc(
            project=self.project, title="Minutes", creator=self.cleo, visible=True
        )
        self.type(doc, self.cleo, f"# Minutes\n\n{self.secret_file.markdown}")
        operations.save_live(doc.pk)
        self.assertNotShared(doc)
        doc.doc.refresh_from_db()
        self.type(doc, self.ada, doc.doc.content + "\n\nAda")
        operations.save_live(doc.pk)
        self.assertNotShared(doc)
        # Through the API
        doc.doc.refresh_from_db()
        operations.update_doc(doc, actor=self.ada, content=doc.doc.content + " More")
        self.assertNotShared(doc)

    def test_doc_typed_in_the_same_save(self):
        """Cleo types the key, Ada elsewhere: shared only what Ada typed"""
        doc = ops.create_doc(
            project=self.project, title="Minutes", creator=self.cleo, visible=True
        )
        self.type(doc, self.cleo, f"# Minutes\n\n{self.secret_file.markdown}")
        self.type(
            doc,
            self.ada,
            f"# Minutes\n\n{self.secret_file.markdown}\n\n{self.photo.markdown}",
        )
        operations.save_live(doc.pk)
        self.assertNotShared(doc)
        doc.doc.refresh_from_db()
        own = Attachment.objects.get(item=doc, file=self.photo.file.name)
        self.assertIn(own.key, doc.doc.content)
        self.assertIn(self.secret_file.key, doc.doc.content)

    def test_doc_typed_again_by_somebody_else(self):
        """In one save Ada types the key and takes it out, Cleo types it
        again: Cleo's stays, not shared (found 2026-12-04, verification
        round 16: the first to type it was credited)"""
        doc = ops.create_doc(
            project=self.project, title="Minutes", creator=self.cleo, visible=True
        )
        ref = self.secret_file.markdown
        self.type(doc, self.cleo, "# Minutes\n\nA")
        operations.save_live(doc.pk)
        self.type(doc, self.ada, f"# Minutes\n\nA\n\n{ref}")
        self.type(doc, self.cleo, f"# Minutes\n\nAx\n\n{ref}")
        self.type(doc, self.ada, "# Minutes\n\nAx")
        self.type(doc, self.cleo, f"# Minutes\n\nAx\n\n{ref}")
        operations.save_live(doc.pk)
        doc.doc.refresh_from_db()
        self.assertIn(self.secret_file.key, doc.doc.content)
        self.assertNotShared(doc)

    def test_doc_copy_by_somebody_else_stays(self):
        """Ada types the key, Cleo a second copy, Ada takes one out: the
        key was there all along, but the one that stays may be Cleo's.
        Shared only when everybody who typed a copy can see the file."""
        doc = ops.create_doc(
            project=self.project, title="Minutes", creator=self.cleo, visible=True
        )
        ref = self.secret_file.markdown
        self.type(doc, self.cleo, "# Minutes\n\nA")
        operations.save_live(doc.pk)
        self.type(doc, self.ada, f"# Minutes\n\nA\n\n{ref}")
        self.type(doc, self.cleo, f"# Minutes\n\nA\n\n{ref}\n\n{ref}")
        self.type(doc, self.ada, f"# Minutes\n\nA\n\n{ref}")
        operations.save_live(doc.pk)
        self.assertNotShared(doc)

    def test_doc_typed_again_by_the_same_person(self):
        """Taken out and typed again by Ada in the same save: hers, shared"""
        doc = ops.create_doc(
            project=self.project, title="Minutes", creator=self.cleo, visible=True
        )
        ref = self.photo.markdown
        self.type(doc, self.ada, f"# Minutes\n\n{ref}")
        self.type(doc, self.cleo, f"# Minutes\n\nCleo\n\n{ref}")
        self.type(doc, self.ada, "# Minutes\n\nCleo")
        self.type(doc, self.ada, f"# Minutes\n\nCleo\n\n{ref}")
        operations.save_live(doc.pk)
        doc.doc.refresh_from_db()
        own = Attachment.objects.get(item=doc, file=self.photo.file.name)
        self.assertIn(own.key, doc.doc.content)

    def test_doc_version_restored(self):
        """A restore shares nothing: a reference it brings back was typed
        by whoever typed it then (decided 2026-12-04 by the user)"""
        doc = ops.create_doc(
            project=self.project, title="Minutes", creator=self.cleo, visible=True
        )
        self.type(doc, self.cleo, f"# Minutes\n\n{self.secret_file.markdown}")
        operations.save_version(doc, actor=self.cleo)
        typed = doc.doc.versions.first()
        self.type(doc, self.ada, "# Minutes\n\nAda")
        operations.save_version(doc, actor=self.ada)
        operations.restore_doc_version(doc, typed, actor=self.ada)
        doc.doc.refresh_from_db()
        self.assertIn(self.secret_file.key, doc.doc.content)
        self.assertNotShared(doc)


class PastedIntoOtherTextsTest(Fixture, TestCase):
    """Every text that shows attachments gets its own rows for what was
    pasted from another item, on save (``attachments.link()``), like docs
    (decided 2026-11-29 by the user, verification round 5)"""

    def setUp(self):
        super().setUp()
        self.photo = upload(self.project, self.ada, name="photo.png")
        ops.update_todo(self.todo, actor=self.ada, notes=self.photo.markdown)
        self.secret_file = upload(self.project, self.ada, name="secret.png")
        ops.update_todo(self.secret, actor=self.ada, notes=self.secret_file.markdown)
        self.pasted = f"{self.photo.markdown}\n\n{self.secret_file.markdown}"

    def assertOwn(self, item, text, *, secret_seen=False):
        """``text`` references the item's own row of the photo (and of the
        secret file when the saver sees it), the other items keep theirs;
        their uploader is who pasted them: Ada, who sees the secret file,
        or Cleo (decided 2026-12-07 by the user, verification round 19)"""
        rows = Attachment.objects.filter(item=item, file=self.photo.file.name)
        self.assertEqual(rows.count(), 1)
        self.assertIn(f"attachment:{rows.get().key}", text)
        self.assertNotIn(self.photo.key, text)
        self.assertEqual(rows.get().uploaded_by, self.ada if secret_seen else self.cleo)
        self.assertIn(rows.get().file.url, str(markdown(text, item)))
        secret = Attachment.objects.filter(item=item, file=self.secret_file.file.name)
        self.assertEqual(secret.exists(), secret_seen)
        self.assertEqual(self.secret_file.key in text, not secret_seen)
        self.assertEqual(Attachment.objects.get(pk=self.photo.pk).item_id, self.todo.pk)

    def test_todo_notes(self):
        todo = ops.create_todo(
            todolist=self.shared, title="New", creator=self.cleo, notes=self.pasted
        )
        self.assertOwn(todo, todo.todo.notes)
        other = ops.create_todo(todolist=self.shared, title="Other", creator=self.ada)
        ops.update_todo(other, actor=self.ada, notes=self.pasted)
        other.todo.refresh_from_db()
        self.assertOwn(other, other.todo.notes, secret_seen=True)
        # Saved again: nothing more
        ops.update_todo(other, actor=self.ada, notes=other.todo.notes + "\n\nMore")
        self.assertEqual(Attachment.objects.filter(item=other).count(), 2)

    def test_message(self):
        message = ops.create_message(
            project=self.project,
            title="News",
            creator=self.cleo,
            content=self.pasted,
            visible=True,
        )
        self.assertOwn(message, message.message.content)
        other = ops.create_message(project=self.project, title="Old", creator=self.ada)
        operations.update_message(other, actor=self.ada, content=self.pasted)
        other.message.refresh_from_db()
        self.assertOwn(other, other.message.content, secret_seen=True)

    def test_comment(self):
        ops.add_comment(self.todo, author=self.cleo, content=f"See\n\n{self.pasted}")
        comment = self.todo.comments.get()
        rows = Attachment.objects.filter(item=self.todo)
        # The photo is the to-do's own already: nothing new
        self.assertEqual(list(rows), [self.photo])
        self.assertIn(self.photo.key, comment.content)
        message = ops.create_message(
            project=self.project, title="News", creator=self.ada, visible=True
        )
        ops.add_comment(message, author=self.cleo, content=self.pasted)
        self.assertOwn(message, message.comments.get().content)

    def test_list_description(self):
        todolist = ops.create_list(
            project=self.project,
            title="More",
            creator=self.cleo,
            description=self.pasted,
            visible=True,
        )
        self.assertOwn(todolist, todolist.todolist.description)
        ops.update_list(self.internal, actor=self.ada, description=self.pasted)
        self.internal.todolist.refresh_from_db()
        self.assertOwn(
            self.internal, self.internal.todolist.description, secret_seen=True
        )

    def test_file_description(self):
        item = ops.create_upload(
            project=self.project,
            file=ContentFile(b"text", name="notes.txt"),
            creator=self.ada,
            description=self.pasted,
        )
        self.assertOwn(item, item.upload.description, secret_seen=True)
        other = ops.create_upload(
            project=self.project,
            file=ContentFile(b"text", name="more.txt"),
            creator=self.ada,
        )
        operations.update_upload(other, actor=self.ada, description=self.pasted)
        other.upload.refresh_from_db()
        self.assertOwn(other, other.upload.description, secret_seen=True)

    def test_doc_created(self):
        """Through the API and the CLI too"""
        doc = ops.create_doc(
            project=self.project,
            title="Minutes",
            creator=self.ada,
            content=self.pasted,
        )
        self.assertOwn(doc, doc.doc.content, secret_seen=True)
        self.assertOwn(doc, doc.doc.versions.get().content, secret_seen=True)

    def test_doc_updated_through_the_api(self):
        doc = ops.create_doc(
            project=self.project, title="Minutes", creator=self.cleo, visible=True
        )
        operations.update_doc(
            doc, actor=self.cleo, content=f"# Minutes\n\n{self.pasted}"
        )
        doc.doc.refresh_from_db()
        self.assertOwn(doc, doc.doc.content)


class CodeIsNoReferenceTest(Fixture, TestCase):
    """``attachment:KEY`` in code spans and blocks shows as written: it
    isn't a reference, neither shared, rewritten, linked nor counted as
    used (decided 2026-12-04 by the user, verification round 16)"""

    def setUp(self):
        super().setUp()
        self.secret_file = upload(self.project, self.ada, name="secret.png")
        ops.update_todo(self.secret, actor=self.ada, notes=self.secret_file.markdown)

    def test_not_shared_nor_rewritten(self):
        notes = (
            f"Internal: `attachment:{self.secret_file.key}`\n\n"
            f"```\n{self.secret_file.markdown}\n```"
        )
        ops.update_todo(self.todo, actor=self.ada, notes=notes)
        self.todo.todo.refresh_from_db()
        self.assertEqual(self.todo.todo.notes, notes)
        self.assertFalse(Attachment.objects.filter(item=self.todo).exists())

    def test_shared_outside_code_only(self):
        """The same key in code and in a link: only the link is rewritten"""
        key = self.secret_file.key
        ops.update_todo(
            self.todo,
            actor=self.ada,
            notes=f"`attachment:{key}` {self.secret_file.markdown}",
        )
        self.todo.todo.refresh_from_db()
        own = Attachment.objects.get(item=self.todo)
        self.assertEqual(
            self.todo.todo.notes,
            f"`attachment:{key}` ![secret.png](attachment:{own.key})",
        )

    def test_not_linked(self):
        sketch = upload(self.project, self.ada)
        ops.update_todo(self.todo, actor=self.ada, notes=f"`{sketch.markdown}`")
        sketch.refresh_from_db()
        self.assertIsNone(sketch.item)

    def test_not_used(self):
        ops.update_todo(
            self.secret, actor=self.ada, notes=f"`{self.secret_file.markdown}`"
        )
        self.secret_file.refresh_from_db()
        self.assertIsNotNone(self.secret_file.unused_since)

    def test_backticks_in_names_are_escaped(self):
        """Two names with a backtick don't make a code span of what's
        between them, which would leave both files unlinked"""
        one = upload(self.project, self.ada, name="a`b.png")
        two = upload(self.project, self.ada, name="c`d.pdf")
        ops.update_todo(
            self.todo, actor=self.ada, notes=f"{one.markdown} and {two.markdown}"
        )
        self.assertEqual(
            set(Attachment.objects.filter(item=self.todo).values_list("pk", flat=True)),
            {one.pk, two.pk},
        )
        self.assertIn("a\\`b.png", one.markdown)
