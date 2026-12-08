"""Texts migration 0033 stripped by mistake get back what they said, from
the audit log's old values (decided 2026-12-08 by the user, verification
round 21)"""

from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.test import TestCase

from biwak.audit.models import LoggedAction
from biwak.items import operations as ops
from biwak.items.models import Comment, Item, Todo
from biwak.test_utils import person, project


migration = import_module("biwak.items.migrations.0036_mention_labels_restored")
before = import_module("biwak.items.migrations.0033_mention_labels_cleaned")


class RestoredTest(TestCase):
    def setUp(self):
        LoggedAction.objects.all().delete()
        self.ada, self.bob = person("Ada"), person("Bob")
        site = project(members=[self.ada, self.bob])
        todolist = ops.create_list(project=site, title="Launch", creator=self.ada)
        self.todo = ops.create_todo(todolist=todolist, title="Tent", creator=self.ada)
        pk = self.bob.pk
        self.old = f"\\[@all\\] run `make test`, then ask [@Bo`b](person:{pk})"
        self.stripped = f"\\[@all\\] run make test, then ask [@Bob](person:{pk})"
        self.right = f"\\[@all\\] run `make test`, then ask [@Bob](person:{pk})"

    def as_0033(self, queryset, **values):
        """Changes the rows as migration 0033 did, logged as it was"""
        with connection.cursor() as cursor:
            cursor.execute("SET application_name = 'manage.py migrate'")
        try:
            queryset.update(**values)
        finally:
            with connection.cursor() as cursor:
                cursor.execute("SET application_name = 'tests'")

    def run_migration(self):
        migration.restore(apps, SimpleNamespace(connection=connection))

    def test_what_0033_made(self):
        self.assertEqual(
            before.cleaned(self.old, migration.MENTION_BEFORE), self.stripped
        )
        self.assertEqual(before.cleaned(self.old), self.right)

    def test_restored(self):
        Todo.objects.filter(item=self.todo).update(notes=self.old)
        Item.objects.filter(pk=self.todo.pk).update(title=self.old)
        comment = ops.add_comment(self.todo, author=self.ada, content="Thanks")
        Comment.objects.filter(pk=comment.pk).update(content=self.old)
        self.as_0033(Todo.objects.filter(item=self.todo), notes=self.stripped)
        self.as_0033(Item.objects.filter(pk=self.todo.pk), title=self.stripped)
        self.as_0033(Comment.objects.filter(pk=comment.pk), content=self.stripped)
        updated_at = Item.objects.get(pk=self.todo.pk).updated_at
        self.run_migration()
        todo = Item.objects.get(pk=self.todo.pk)
        self.assertEqual(todo.title, self.right)
        self.assertEqual(todo.todo.notes, self.right)
        self.assertEqual(Comment.objects.get(pk=comment.pk).content, self.right)
        self.assertEqual(todo.updated_at, updated_at)
        # Again: nothing more
        self.run_migration()
        self.assertEqual(Item.objects.get(pk=self.todo.pk).title, self.right)

    def test_changed_since_stays(self):
        Todo.objects.filter(item=self.todo).update(notes=self.old)
        self.as_0033(Todo.objects.filter(item=self.todo), notes=self.stripped)
        Todo.objects.filter(item=self.todo).update(notes=f"{self.stripped} Done.")
        self.run_migration()
        self.assertEqual(
            Todo.objects.get(item=self.todo).notes, f"{self.stripped} Done."
        )

    def test_others_changes_stay(self):
        # Not by the migration, or not what 0033 made of the old value
        Todo.objects.filter(item=self.todo).update(notes=self.old)
        Todo.objects.filter(item=self.todo).update(notes=self.stripped)
        self.run_migration()
        self.assertEqual(Todo.objects.get(item=self.todo).notes, self.stripped)
        Todo.objects.filter(item=self.todo).update(notes=self.old)
        self.as_0033(Todo.objects.filter(item=self.todo), notes="Something else")
        self.run_migration()
        self.assertEqual(Todo.objects.get(item=self.todo).notes, "Something else")

    def test_cleaned_right_stays(self):
        # 0033 changed it rightly: the same
        old = f"Ask [@Bo`b](person:{self.bob.pk}) about `x`"
        Todo.objects.filter(item=self.todo).update(notes=old)
        self.as_0033(Todo.objects.filter(item=self.todo), notes=before.cleaned(old))
        self.run_migration()
        self.assertEqual(
            Todo.objects.get(item=self.todo).notes,
            f"Ask [@Bob](person:{self.bob.pk}) about `x`",
        )

    def test_without_audit_rows(self):
        LoggedAction.objects.all().delete()
        self.run_migration()
        self.assertEqual(Item.objects.get(pk=self.todo.pk).title, "Tent")
