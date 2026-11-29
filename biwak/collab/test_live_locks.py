"""Live docs never wait for their project's lock (decided 2026-11-29 by
the user, verification round 10, specs/access.md "One lock per project"):
a save waiting froze every websocket of the process (their database calls
shared one thread); nor for a row lock (verification round 11: typing
waited for the doc's row a move held, and deadlocked with an access
change)"""

import asyncio
import datetime as dt
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from channels.db import database_sync_to_async
from django.core.management import call_command
from django.db import close_old_connections, connection, transaction
from django.test import Client, TransactionTestCase, override_settings
from django.utils import timezone

from biwak.collab import consumers, live
from biwak.collab.models import LiveState, LiveUpdate
from biwak.collab.test_consumers import ConsumerBase
from biwak.files import operations
from biwak.items import editing, operations as ops
from biwak.items.models import Doc, Item
from biwak.organizations import activation
from biwak.projects import locks
from biwak.test_utils import bare_doc, person, project


class Holder:
    """Another transaction holding a project's lock (a long operation)"""

    def __init__(self, pk):
        self.pk = pk
        self.taken, self.release = threading.Event(), threading.Event()
        self.thread = threading.Thread(target=self.run)

    def run(self):
        try:
            with transaction.atomic():
                locks.lock_projects(self.pk)
                self.taken.set()
                self.release.wait(30)
        finally:
            close_old_connections()
            connection.close()

    def __enter__(self):
        self.thread.start()
        self.taken.wait(10)
        return self

    def __exit__(self, *exc):
        self.release.set()
        self.thread.join(30)


async def holding(pk):
    holder = Holder(pk)
    await asyncio.to_thread(holder.__enter__)
    return holder


def count_saved(pk):
    """The updates not merged yet, the doc's text"""
    try:
        return (
            LiveUpdate.objects.filter(doc_id=pk).count(),
            Doc.objects.get(pk=pk).content,
        )
    finally:
        close_old_connections()
        connection.close()


def behind(pk):
    doc = Doc.objects.get(pk=pk)
    return live._behind(doc, LiveState.objects.get(doc=doc))


@patch.multiple(consumers, SAVE_AFTER=0.05, SAVE_AT_LEAST_EVERY=1)
class BusyProjectTest(ConsumerBase):
    async def test_other_projects_editors_go_on(self):
        """A save in a held project doesn't stop another doc's editor"""
        other = await database_sync_to_async(project)("Beta", members=[self.ada])
        elsewhere = await database_sync_to_async(bare_doc)(
            project=other, title="Notes", content="Hello\n", creator=self.ada
        )
        ada = await self.connect(self.ada, self.shared)
        key = await database_sync_to_async(self.session)(self.ada)
        holder = await holding(self.project.pk)
        try:
            await ada.type(0, "Hi ")
            await asyncio.sleep(0.3)
            started = time.monotonic()
            editor = await asyncio.wait_for(
                self.connect(self.ada, elsewhere, key=key), timeout=3
            )
            self.assertEqual(str(editor), "Hello")
            self.assertLess(time.monotonic() - started, 3)
        finally:
            await asyncio.to_thread(holder.__exit__)

    async def test_saved_after_the_lock_is_released(self):
        """Busy: typing is stored, the save tried again at the next pause
        (not only at the next update)"""
        ada = await self.connect(self.ada, self.shared)
        holder = await holding(self.project.pk)
        try:
            await ada.type(0, "Hi ")
            await asyncio.sleep(0.3)
            pending, content = await asyncio.to_thread(count_saved, self.shared.pk)
            self.assertGreaterEqual(pending, 1)
            self.assertNotIn("Hi", content)
        finally:
            await asyncio.to_thread(holder.__exit__)
        for _ in range(60):
            if "Hi" in (await asyncio.to_thread(count_saved, self.shared.pk))[1]:
                break
            await asyncio.sleep(0.05)
        else:
            self.fail("not saved after the lock was released")

    async def test_a_new_docs_state_busy(self):
        """No state yet and the project held: the editor is told to connect
        again (1013), not made to wait"""
        await database_sync_to_async(
            LiveState.objects.filter(doc_id=self.shared.pk).delete
        )()
        holder = await holding(self.project.pk)
        try:
            editor = await asyncio.wait_for(
                self.connect(self.ada, self.shared, sync=False), timeout=3
            )
            output = await editor.receive()
            while output["type"] != "websocket.close":
                output = await editor.receive()
            self.assertEqual(output["code"], consumers.CLOSE_TRY_AGAIN)
        finally:
            await asyncio.to_thread(holder.__exit__)


class PrepareTest(ConsumerBase):
    def test_no_lock_when_nothing_changes(self):
        """Connecting and opening the editor only read"""
        live.prepare(self.shared.pk)
        with Holder(self.project.pk), self.assertNumQueries(3):
            self.assertEqual(live.prepare(self.shared.pk), self.project.pk)

    def test_busy_without_a_state(self):
        LiveState.objects.filter(doc_id=self.shared.pk).delete()
        with Holder(self.project.pk), self.assertRaises(locks.Busy):
            live.prepare(self.shared.pk)

    def test_busy_with_a_state_behind(self):
        """Used as it is: it follows the content at the next connect"""
        live.prepare(self.shared.pk)
        Doc.objects.filter(pk=self.shared.pk).update(content="Changed\n")
        with Holder(self.project.pk):
            self.assertEqual(live.prepare(self.shared.pk), self.project.pk)
            self.assertTrue(behind(self.shared.pk))
        live.prepare(self.shared.pk)
        self.assertFalse(behind(self.shared.pk))

    def test_save_without_waiting(self):
        live.prepare(self.shared.pk)
        live.append(self.shared.pk, b"\x00\x00", self.ada)
        with Holder(self.project.pk):
            self.assertIsNone(operations.save_live(self.shared.pk, wait=False))
        self.assertIsNotNone(operations.save_live(self.shared.pk, wait=False))


class DocsLocked(Holder):
    """Another transaction as a move or a visibility switch holds it: the
    project's lock, then the docs' rows (``ops._lock_docs()``), for as long
    as the operation runs"""

    def run(self):
        try:
            with transaction.atomic():
                ops._lock_docs(Item.objects.get(pk=self.pk))
                self.taken.set()
                self.release.wait(30)
        finally:
            close_old_connections()
            connection.close()


def pending(pk):
    try:
        return LiveUpdate.objects.filter(doc_id=pk).count()
    finally:
        close_old_connections()
        connection.close()


@patch.multiple(consumers, SAVE_AFTER=0.05, SAVE_AT_LEAST_EVERY=1, RETRY_AFTER=0.1)
class RowLockTest(ConsumerBase):
    """Typing doesn't wait for a row lock either (found 2026-11-29,
    verification round 11): ``live.append()`` and ``editing.start()`` give
    up after ``locks.BRIEFLY``, the consumer keeps the typing and stores it
    later"""

    async def test_typing_kept_while_the_docs_row_is_held(self):
        ada = await self.connect(self.ada, self.shared)
        bob = await self.connect(self.bob, self.shared)
        holder = DocsLocked(self.shared.pk)
        await asyncio.to_thread(holder.__enter__)
        try:
            await ada.type(0, "Hi ")
            await asyncio.sleep(0.6)
            self.assertEqual(await asyncio.to_thread(pending, self.shared.pk), 0)
            # Not passed on before it's stored
            self.assertEqual(str(bob), "Agenda")
            await ada.type(3, "you ")
            # Tried again and again, not only at the next update
            await asyncio.sleep(0.6)
        finally:
            await asyncio.to_thread(holder.__exit__)
        await bob.wait_for("Hi you Agenda")
        await self.assertContent(self.shared, "Hi you Agenda\n")

    async def test_tried_again_until_stored(self):
        """Without more typing too"""
        ada = await self.connect(self.ada, self.shared)
        calls = []
        store_typing = live.store_typing

        def busy_three_times(pk, updates, user):
            calls.append(len(updates))
            if len(calls) <= 3:
                raise locks.Busy
            store_typing(pk, updates, user)

        with patch.object(live, "store_typing", busy_three_times):
            await ada.type(0, "Hi ")
            await self.assertContent(self.shared, "Hi Agenda\n")
        self.assertEqual(calls, [1, 1, 1, 1])

    async def test_waiting_typists_dont_stop_the_process(self):
        """Each typist waiting held a thread of the pool: once all were
        taken, every websocket of the process stopped, also another
        project's doc"""
        other = await database_sync_to_async(project)("Beta", members=[self.ada])
        elsewhere = await database_sync_to_async(bare_doc)(
            project=other, title="Notes", content="Hello\n", creator=self.ada
        )
        key = await database_sync_to_async(self.session)(self.ada)
        ada = await self.connect(self.ada, self.shared, key=key)
        bob = await self.connect(self.bob, self.shared)
        holder = DocsLocked(self.shared.pk)
        await asyncio.to_thread(holder.__enter__)
        # Stands for min(32, CPUs + 4) threads with that many typists
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(2))
        try:
            await ada.type(0, "Hi ")
            await bob.type(0, "Yo ")
            await asyncio.sleep(0.3)
            editor = await asyncio.wait_for(
                self.connect(self.ada, elsewhere, key=key), timeout=3
            )
            self.assertEqual(str(editor), "Hello")
        finally:
            await asyncio.to_thread(holder.__exit__)

    async def test_the_editing_marker_doesnt_wait(self):
        """Connecting while the doc's item row is held (a move): the
        marker is set at a later check"""
        holder = Holder(self.project.pk)

        def run():
            try:
                with transaction.atomic():
                    locks.lock_projects(self.project.pk)
                    list(Item.objects.select_for_update().filter(pk=self.shared.pk))
                    holder.taken.set()
                    holder.release.wait(30)
            finally:
                close_old_connections()
                connection.close()

        holder.thread = threading.Thread(target=run)
        await database_sync_to_async(live.prepare)(self.shared.pk)
        await asyncio.to_thread(holder.__enter__)
        try:
            editor = await asyncio.wait_for(
                self.connect(self.ada, self.shared), timeout=3
            )
            self.assertEqual(editor.modes, [1])
        finally:
            await asyncio.to_thread(holder.__exit__)


class TypingDuringAccessChangeTest(TransactionTestCase):
    def test_typing_while_deactivated(self):
        """Pia typed in a doc (pending); an admin deactivates her (her row
        locked, then ``save_typing()`` locks the doc's row) while one more
        of her updates is being stored (its foreign keys: the doc's row,
        then hers): a deadlock (found 2026-11-29, verification round 11).
        The typing gives up instead."""
        ada = person("Ada", is_admin=True)
        pia = person("Pia")
        p = project("One", members=[ada, pia])
        doc = bare_doc(project=p, title="Notes", creator=ada, content="Hello\n")
        live.prepare(doc.pk)
        with transaction.atomic():
            locks.lock_projects(p)
            live.apply_text(
                Doc.objects.select_for_update().get(pk=doc.pk),
                "Hello there\n",
                user=pia,
            )
        errors = {}
        paused, go = threading.Event(), threading.Event()
        save_typing = operations.save_typing

        def pausing(**kwargs):
            paused.set()
            go.wait(10)
            return save_typing(**kwargs)

        def deactivate():
            try:
                activation.deactivate([pia], actor=ada)
            except Exception as exc:  # noqa: BLE001
                errors["deactivate"] = exc
            finally:
                paused.set()
                close_old_connections()
                connection.close()

        def type_on():
            # In a transaction of its own, as the consumer stores
            try:
                paused.wait(10)
                # Deactivating goes on while the typing waits for her row
                threading.Timer(0.1, go.set).start()
                live.store_typing(doc.pk, [b"\x00\x00"], pia)
            except Exception as exc:  # noqa: BLE001
                errors["typing"] = exc
            finally:
                close_old_connections()
                connection.close()

        with patch.object(operations, "save_typing", pausing):
            threads = [
                threading.Thread(target=deactivate),
                threading.Thread(target=type_on),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(20)
        self.assertEqual(list(errors), ["typing"], errors)
        self.assertIsInstance(errors["typing"], locks.Busy)
        pia.refresh_from_db()
        self.assertFalse(pia.is_active)
        self.assertEqual(Doc.objects.get(pk=doc.pk).content, "Hello there\n")


def content(pk):
    try:
        return Doc.objects.get(pk=pk).content
    finally:
        close_old_connections()
        connection.close()


@patch.multiple(consumers, SAVE_AFTER=0.3, SAVE_AT_LEAST_EVERY=1)
class AtLeastEveryTest(ConsumerBase):
    async def test_saved_at_least_every_while_typing_after_a_busy_save(self):
        """After one busy save, typing without a pause of ``SAVE_AFTER``
        wasn't saved: "at least every 30 seconds" no longer held (found
        2026-11-29, verification round 11)"""
        ada = await self.connect(self.ada, self.shared)
        holder = await holding(self.project.pk)
        try:
            await ada.type(0, "a")
            await asyncio.sleep(0.6)  # the save tried, busy
        finally:
            await asyncio.to_thread(holder.__exit__)
        # Typing on, every 0.1 s, for 3 s (three times SAVE_AT_LEAST_EVERY)
        for _ in range(30):
            await ada.type(0, "b")
            await asyncio.sleep(0.1)
        saved = await asyncio.to_thread(content, self.shared.pk)
        self.assertRegex(saved, r"^b+aAgenda\n$")


@patch.multiple(consumers, SAVE_AFTER=0.05, SAVE_AT_LEAST_EVERY=0.3)
class LeavingTest(ConsumerBase):
    async def test_a_save_in_flight_when_leaving_tries_for_a_while(self):
        """Busy when the editor has left: tried again for a while like the
        save at leaving, not every ``SAVE_AFTER`` for as long as the process
        runs (found 2026-11-29, verification round 11)"""
        tries = []
        started, go = asyncio.Event(), asyncio.Event()

        async def busy(pk):
            tries.append(pk)
            started.set()
            await go.wait()
            return False

        ada = await self.connect(self.ada, self.shared)
        with patch.object(consumers, "save_now", busy):
            await ada.type(0, "Hi ")
            await started.wait()
            # Left while the save is in flight
            await ada.communicator.disconnect()
            go.set()
            await asyncio.sleep(1)
            self.assertLessEqual(len(tries), 1 + 0.3 // 0.05)
            await asyncio.sleep(0.5)
            count = len(tries)
            await asyncio.sleep(0.5)
            self.assertEqual(len(tries), count)


@override_settings(LOCK_TIMEOUT=1)
class ReadingWhileBusyTest(ConsumerBase):
    """The doc's page and "Tell people about it?" save pending typing
    without waiting (found 2026-11-29, verification round 11: a 503 while
    the project was held)"""

    def setUp(self):
        super().setUp()
        live.prepare(self.shared.pk)
        with transaction.atomic():
            locks.lock_projects(self.project)
            live.apply_live_text(
                Doc.objects.select_for_update().get(pk=self.shared.pk),
                "Agenda typed\n",
                user=self.ada,
            )
        self.client = Client()
        self.client.force_login(self.ada)

    def test_the_doc_shows_the_live_text(self):
        with Holder(self.project.pk):
            started = time.monotonic()
            response = self.client.get(f"/docs/{self.shared.pk}/")
            self.assertLess(time.monotonic() - started, 1)
        self.assertContains(response, "Agenda typed")
        self.assertEqual(Doc.objects.get(pk=self.shared.pk).content, "Agenda\n")
        # Saved once the project is free
        self.client.get(f"/docs/{self.shared.pk}/")
        self.assertEqual(Doc.objects.get(pk=self.shared.pk).content, "Agenda typed\n")

    def test_a_draft_goes_back_to_the_editor(self):
        draft = ops.create_draft(project=self.project, creator=self.ada)
        live.prepare(draft.pk)
        with transaction.atomic():
            locks.lock_projects(self.project)
            live.apply_live_text(
                Doc.objects.select_for_update().get(pk=draft.pk),
                "Plans\n",
                user=self.ada,
            )
        for url in [f"/docs/{draft.pk}/", f"/docs/{draft.pk}/tell/"]:
            with self.subTest(url=url), Holder(self.project.pk):
                response = self.client.get(url)
                self.assertRedirects(
                    response, f"/docs/{draft.pk}/edit/", fetch_redirect_response=False
                )
        # Through the API: not "still empty", busy (telling needs the
        # project anyway)
        with Holder(self.project.pk):
            response = self.client.post(
                f"/api/v1/docs/{draft.pk}/tell/",
                {"also": [], "note": ""},
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 503)

    def test_tell_asks_with_the_typing_pending(self):
        Doc.objects.filter(pk=self.shared.pk).update(tell_pending=True)
        with Holder(self.project.pk):
            response = self.client.get(f"/docs/{self.shared.pk}/tell/")
        self.assertEqual(response.status_code, 200)


class SaveLeftTest(ConsumerBase):
    """``send_mails`` saves the typing of docs nobody edits anymore (decided
    2026-11-29 by the user, verification round 11)"""

    def setUp(self):
        super().setUp()
        live.prepare(self.shared.pk)
        with transaction.atomic():
            locks.lock_projects(self.project)
            live.apply_live_text(
                Doc.objects.select_for_update().get(pk=self.shared.pk),
                "Agenda typed\n",
                user=self.ada,
            )

    def age(self, seconds):
        LiveUpdate.objects.filter(doc_id=self.shared.pk).update(
            created_at=timezone.now() - dt.timedelta(seconds=seconds)
        )

    def saved(self):
        return Doc.objects.get(pk=self.shared.pk).content == "Agenda typed\n"

    def test_saved_once_nobody_edits(self):
        self.age(10)
        self.assertEqual(operations.save_left(), 0)
        self.age(consumers.SAVE_AT_LEAST_EVERY + 1)
        editing.start(self.shared, self.ada)
        self.assertEqual(operations.save_left(), 0)
        self.assertFalse(self.saved())
        editing.stop(self.shared, self.ada)
        call_command("send_mails")
        self.assertTrue(self.saved())

    def test_busy_projects_skipped_without_waiting(self):
        self.age(consumers.SAVE_AT_LEAST_EVERY + 1)
        with Holder(self.project.pk):
            started = time.monotonic()
            self.assertEqual(operations.save_left(), 0)
            self.assertLess(time.monotonic() - started, 1)
        self.assertFalse(self.saved())
        self.assertEqual(operations.save_left(), 1)
        self.assertTrue(self.saved())
