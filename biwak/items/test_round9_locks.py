"""Found in verification round 9 (2026-11-29, specs/access.md "Decided
under the locks"): what's locked is read again under the lock"""

import threading
import time
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.db import close_old_connections, connection, transaction
from django.test import TransactionTestCase

from biwak.items import operations as ops
from biwak.items.models import Item
from biwak.test_utils import person, project


def fresh(item):
    return Item.objects.select_related("project", "parent").get(pk=item.pk)


class ThreeWayTest(TransactionTestCase):
    """T1 moves folder A under folder C; T2 moves file D out of A into the
    internal folder B: it locked A (D's root when it looked), not C; T3
    shows C at the same moment: its recompute took D (in C's tree when it
    read it) and, once T2 committed, stored D, now in B, visible"""

    def test_the_file_moved_into_an_internal_folder_stays_internal(self):
        ada = person("Ada")
        p = project(members=[ada])
        a = ops.create_folder(project=p, title="A", creator=ada)
        b = ops.create_folder(project=p, title="B", creator=ada)
        c = ops.create_folder(project=p, title="C", creator=ada)
        d = ops.create_upload(
            project=p, file=ContentFile(b"x", name="d.txt"), creator=ada, parent=a
        )
        errors = {}
        t1_paused, go1 = threading.Event(), threading.Event()
        t2_paused, go2 = threading.Event(), threading.Event()
        real_record = ops.record
        threads = {}

        def record(*args, **kwargs):
            me = threading.current_thread()
            if me is threads.get("t1") and not t1_paused.is_set():
                t1_paused.set()
                go1.wait(10)
            if me is threads.get("t2") and not t2_paused.is_set():
                t2_paused.set()
                go2.wait(10)
            return real_record(*args, **kwargs)

        def run(name, work):
            def target():
                try:
                    with transaction.atomic():
                        work()
                except Exception as exc:  # noqa: BLE001
                    errors[name] = exc
                finally:
                    t1_paused.set() if name == "t1" else None
                    t2_paused.set() if name == "t2" else None
                    close_old_connections()
                    connection.close()

            return threading.Thread(target=target)

        with patch.object(ops, "record", record):
            threads["t1"] = run(
                "t1", lambda: ops.move_item(fresh(a), parent=fresh(c), actor=ada)
            )
            threads["t2"] = run(
                "t2", lambda: ops.move_item(fresh(d), parent=fresh(b), actor=ada)
            )
            threads["t3"] = run(
                "t3", lambda: ops.set_visibility(fresh(c), visible=True, actor=ada)
            )
            threads["t1"].start()
            t1_paused.wait(10)
            threads["t2"].start()
            time.sleep(0.3)  # T2 waits for A
            go1.set()
            t2_paused.wait(10)
            threads["t3"].start()
            time.sleep(0.3)  # T3 waits for D
            go2.set()
            for thread in threads.values():
                thread.join(20)
        self.assertEqual({k: repr(e)[:200] for k, e in errors.items()}, {})
        d = fresh(d)
        self.assertEqual(d.parent_id, b.pk)
        self.assertTrue(fresh(c).is_client_visible)
        self.assertFalse(d.is_client_visible)


class PublicLinkWhileListArchivedTest(TransactionTestCase):
    """Sharing a to-do locked it, its links and the project, not its list:
    archiving the list ended its to-dos' links before the new one was
    committed, and it lived on in the archived list"""

    def test_the_link_ends_with_the_archiving(self):
        from biwak.items.test_lock_order import Race
        from biwak.public_links import operations as link_ops
        from biwak.public_links.models import PublicLink

        ada = person("Ada")
        p = project(members=[ada])
        todolist = ops.create_list(project=p, title="Chores", creator=ada)
        todo = ops.create_todo(todolist=todolist, title="Tent", creator=ada)
        race = Race(
            lambda: link_ops.create_public_link(fresh(todo), days=7, actor=ada),
            lambda: ops.archive(fresh(todolist), actor=ada),
            pause="biwak.public_links.operations.record",
        )
        self.assertEqual({k: repr(e)[:200] for k, e in race.errors.items()}, {})
        self.assertEqual(fresh(todolist).status, "archived")
        self.assertFalse(PublicLink.objects.filter(item=todo).exists())


class OrganizationChangeLockOrderTest(TransactionTestCase):
    """``set_organization()`` saved Bob's typing (his doc's project's row),
    then unassigned him in another project (that project's row after it):
    a list moving between the two projects locks them the other way
    round"""

    def test_moving_bob_while_a_list_moves(self):
        from biwak.collab import live, ytext
        from biwak.items.test_lock_order import Race
        from biwak.organizations import operations as org_ops
        from biwak.projects.models import Membership
        from biwak.test_utils import organization

        admin = person("Ada", is_admin=True)
        bob = person("Bob")
        q = project("Q", members=[admin, bob])
        p = project("P", members=[admin, bob])
        chores = ops.create_list(project=q, title="Chores", creator=admin)
        todo = ops.create_todo(
            todolist=chores, title="Water", creator=admin, assignees=[bob]
        )
        Membership.objects.filter(project=q, user=bob).delete()
        moving = ops.create_list(project=q, title="Moving", creator=admin)
        doc = ops.create_doc(project=p, title="Doc", content="Text", creator=admin)
        live.prepare(doc.pk)
        live.append(doc.pk, ytext.edit(live.load(doc.pk), "# Doc\n\nText B"), bob)
        agency = organization("Agency", kind="external")
        race = Race(
            lambda: org_ops.set_organization(bob, agency, actor=admin),
            lambda: ops.move_to_project(fresh(moving), project=p, actor=admin),
            pause="biwak.items.operations.unassign_unseen",
        )
        self.assertEqual({k: repr(e)[:200] for k, e in race.errors.items()}, {})
        self.assertFalse(fresh(todo).todo.assignees.exists())


class RemovingAMemberLockOrderTest(TransactionTestCase):
    """Removing a member recorded it (the project's row), then unassigned
    them from the project's open to-dos: each event's key share waited for
    a to-do a drag held, waiting for the project's row"""

    def test_removing_bob_while_his_to_do_is_dragged(self):
        from biwak.items.test_lock_order import Race
        from biwak.projects import operations as project_ops

        ada = person("Ada")
        bob = person("Bob")
        p = project(members=[ada, bob])
        chores = ops.create_list(project=p, title="Chores", creator=ada)
        other = ops.create_list(project=p, title="Other", creator=ada)
        water = ops.create_todo(
            todolist=chores, title="Water", creator=ada, assignees=[bob]
        )
        race = Race(
            lambda: ops.move_todos([fresh(water)], todolist=fresh(other), actor=ada),
            lambda: project_ops.remove_member(p, bob, actor=ada),
            pause="biwak.items.operations.record",
        )
        self.assertEqual({k: repr(e)[:200] for k, e in race.errors.items()}, {})
        self.assertFalse(fresh(water).todo.assignees.exists())

    def test_making_the_project_limited_while_a_to_do_is_dragged(self):
        """The same for staff who aren't members, unassigned when the
        project is made limited"""
        from biwak.items.test_lock_order import Race
        from biwak.projects import operations as project_ops
        from biwak.projects.models import Project

        ada = person("Ada", is_admin=True)
        bob = person("Bob")
        p = project(members=[ada])
        chores = ops.create_list(project=p, title="Chores", creator=ada)
        other = ops.create_list(project=p, title="Other", creator=ada)
        water = ops.create_todo(todolist=chores, title="Water", creator=ada)
        # Assigned without being a member (moved there before verification
        # round 5)
        water.todo.assignees.add(bob)
        race = Race(
            lambda: ops.move_todos([fresh(water)], todolist=fresh(other), actor=ada),
            lambda: project_ops.update_project(
                Project.objects.get(pk=p.pk), actor=ada, is_all_access=False
            ),
            pause="biwak.items.operations.record",
        )
        self.assertEqual({k: repr(e)[:200] for k, e in race.errors.items()}, {})
        self.assertFalse(fresh(water).todo.assignees.exists())
