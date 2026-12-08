"""Texts migration 0033 stripped by mistake get back what they said, from
the audit log's old values (decided 2026-12-08 by the user, verification
round 21)"""

from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.test import TestCase

from biwak.accounts.models import User
from biwak.audit.models import LoggedAction
from biwak.items import operations as ops
from biwak.items.models import Comment, Group, Item, Todo
from biwak.test_utils import organization, person, project


migration = import_module("biwak.items.migrations.0036_mention_labels_restored")
before = import_module("biwak.items.migrations.0033_mention_labels_cleaned")


def as_migration(queryset, **values):
    """Changes the rows as a migration does, logged as it is"""
    with connection.cursor() as cursor:
        cursor.execute("SET application_name = 'manage.py migrate'")
    try:
        queryset.update(**values)
    finally:
        with connection.cursor() as cursor:
            cursor.execute("SET application_name = 'tests'")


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
        as_migration(Todo.objects.filter(item=self.todo), notes=self.stripped)
        as_migration(Item.objects.filter(pk=self.todo.pk), title=self.stripped)
        as_migration(Comment.objects.filter(pk=comment.pk), content=self.stripped)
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
        as_migration(Todo.objects.filter(item=self.todo), notes=self.stripped)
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
        as_migration(Todo.objects.filter(item=self.todo), notes="Something else")
        self.run_migration()
        self.assertEqual(Todo.objects.get(item=self.todo).notes, "Something else")

    def test_cleaned_right_stays(self):
        # 0033 changed it rightly: the same
        old = f"Ask [@Bo`b](person:{self.bob.pk}) about `x`"
        Todo.objects.filter(item=self.todo).update(notes=old)
        as_migration(Todo.objects.filter(item=self.todo), notes=before.cleaned(old))
        self.run_migration()
        self.assertEqual(
            Todo.objects.get(item=self.todo).notes,
            f"Ask [@Bob](person:{self.bob.pk}) about `x`",
        )

    def test_without_audit_rows(self):
        LoggedAction.objects.all().delete()
        self.run_migration()
        self.assertEqual(Item.objects.get(pk=self.todo.pk).title, "Tent")


class GroupTitlesTest(TestCase):
    """Group titles 0034 made from a mention with an address as its label
    get the neutral name (found 2026-12-08, verification round 21)"""

    titles = import_module("biwak.items.migrations.0037_group_titles_neutral_labels")

    def setUp(self):
        LoggedAction.objects.all().delete()
        own = organization("Example Agency Ltd", is_own=True)
        self.ada, self.bob = person("Ada"), person("Bob")
        self.zed = User.objects.create_user(
            "zed@example.org", full_name="", organization=own
        )
        site = project(members=[self.ada, self.bob, self.zed])
        self.list = ops.create_list(project=site, title="Launch", creator=self.ada)

    def group(self, title):
        return ops.create_group(todolist=self.list.todolist, title=title)

    def run_migration(self):
        self.titles.neutral_titles(apps, SimpleNamespace(connection=connection))

    def as_0034(self, group):
        made = self.titles.made_by_0034(group.title, migration.MENTION_BEFORE)
        as_migration(Group.objects.filter(pk=group.pk), title=made)
        return made

    def test_neutral(self):
        pk = self.zed.pk
        cases = {
            f"Ask [@zed](person:{pk})": "Ask @Someone at Example Agency Ltd",
            f"Ask [@zed@example.org](person:{pk})": (
                "Ask @Someone at Example Agency Ltd"
            ),
            f"Ask [@Bob](person:{self.bob.pk})": "Ask @Bob",
            f"\\[@all\\] then [@zed](person:{pk})": (
                "\\[@all\\] then @Someone at Example Agency Ltd"
            ),
        }
        groups = {}
        for old in cases:
            groups[old] = self.group(old)
            self.as_0034(groups[old])
        changed = self.group(f"Ask [@zed](person:{pk})")
        self.as_0034(changed)
        Group.objects.filter(pk=changed.pk).update(title="Renamed")
        self.run_migration()
        for old, expected in cases.items():
            with self.subTest(old):
                self.assertEqual(Group.objects.get(pk=groups[old].pk).title, expected)
        self.assertEqual(Group.objects.get(pk=changed.pk).title, "Renamed")
        # Again: nothing more
        self.run_migration()
        self.assertEqual(
            Group.objects.get(pk=groups[f"Ask [@zed](person:{pk})"].pk).title,
            "Ask @Someone at Example Agency Ltd",
        )

    def test_not_by_the_migration(self):
        group = self.group("Ask @zed")
        Group.objects.filter(pk=group.pk).update(title="Ask @zed!")
        self.run_migration()
        self.assertEqual(Group.objects.get(pk=group.pk).title, "Ask @zed!")

    def test_without_audit_rows(self):
        LoggedAction.objects.all().delete()
        self.run_migration()
