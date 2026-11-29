"""The gateway may queue a review without dispatching a second background model call."""
import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app import AdmissionLimit


class BackgroundQueueTest(unittest.IsolatedAsyncioTestCase):
    async def test_two_waiters_keep_arrival_order_and_readers_can_enter(self):
        order, entered = [], asyncio.Event()
        release = asyncio.Event()

        async def application(scope, receive, send):
            order.append(scope["path"])
            entered.set()
            if scope["path"] == "/book":
                await release.wait()

        gateway = AdmissionLimit(application)
        responses = []
        async def request(path, background):
            delivered = False
            async def receive():
                nonlocal delivered
                if delivered:
                    await asyncio.Event().wait()
                delivered = True
                return {"type": "http.request", "body": b"", "more_body": False}
            async def send(message):
                if "status" in message:
                    responses.append((path, message["status"]))
            headers = [(b"x-stl-work-class", b"background")] if background else []
            await gateway({"type": "http", "method": "POST", "path": path, "headers": headers}, receive, send)

        book = asyncio.create_task(request("/book", True))
        await asyncio.wait_for(entered.wait(), 1)
        article = asyncio.create_task(request("/article", True))
        await asyncio.sleep(0)
        review = asyncio.create_task(request("/review", True))
        await asyncio.sleep(0)
        await request("/overflow", True)
        await request("/reader", False)
        self.assertEqual(order, ["/book", "/reader"])
        self.assertIn(("/overflow", 429), responses)
        release.set()
        await asyncio.wait_for(asyncio.gather(book, article, review), 2)
        self.assertEqual(order, ["/book", "/reader", "/article", "/review"])
