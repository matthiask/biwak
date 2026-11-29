"""Live docs never wait for their project's lock (decided 2026-11-29 by
the user, verification round 10, specs/access.md "One lock per project"):
a save waiting froze every websocket of the process (their database calls
shared one thread)"""

import asyncio
import threading
import time
from unittest.mock import patch

from channels.db import database_sync_to_async
from django.db import close_old_connections, connection, transaction

from biwak.collab import consumers, live
from biwak.collab.models import LiveState, LiveUpdate
from biwak.collab.test_consumers import ConsumerBase
from biwak.files import operations
from biwak.items.models import Doc
from biwak.projects import locks
from biwak.test_utils import bare_doc, project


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
