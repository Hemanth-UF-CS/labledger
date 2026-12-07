import asyncio
import json
import unittest

from fastapi import WebSocketDisconnect

from app.field import routes


class Socket:
    def __init__(self):
        self.accepted = asyncio.Event()
        self.sending = asyncio.Event()
        self.can_send = asyncio.Event()
        self.received = asyncio.Queue()
        self.inbound = asyncio.Queue()
        self.outbound = asyncio.Queue()

    async def accept(self):
        self.accepted.set()

    async def receive_text(self):
        message = await self.inbound.get()
        self.received.put_nowait(message)
        if message is None:
            raise WebSocketDisconnect(code=1000)
        return json.dumps(message)

    async def send_text(self, text):
        if self.sending.is_set():
            raise AssertionError("more than one task is sending")
        self.sending.set()
        try:
            await self.can_send.wait()
            self.outbound.put_nowait(json.loads(text))
        finally:
            self.sending.clear()


class FieldWebSocketTest(unittest.IsolatedAsyncioTestCase):
    async def test_subscription_heartbeat_and_disconnect(self):
        socket = Socket()
        session = asyncio.create_task(routes.ws(socket))
        self.addAsyncCleanup(self.cancel_session, session)
        await asyncio.wait_for(socket.accepted.wait(), 2)

        subscribe = {"subscribe": ["health"]}
        socket.inbound.put_nowait(subscribe)
        self.assertEqual(await asyncio.wait_for(socket.received.get(), 2), subscribe)
        await routes.hub.publish("reading", {"value": 7})
        await routes.hub.publish("health", {"value": 8})
        await asyncio.wait_for(socket.sending.wait(), 2)
        socket.inbound.put_nowait({"type": "ping"})
        self.assertEqual(
            await asyncio.wait_for(socket.received.get(), 2), {"type": "ping"}
        )
        socket.can_send.set()
        self.assertEqual(
            await asyncio.wait_for(socket.outbound.get(), 2),
            {"channel": "health", "data": {"value": 8}},
        )
        self.assertEqual(
            await asyncio.wait_for(socket.outbound.get(), 2),
            {"channel": "pong", "data": {}},
        )
        socket.inbound.put_nowait(None)
        await asyncio.wait_for(session, 2)
        self.assertFalse(routes.hub.clients)

    async def test_disconnect_cancels_an_active_send(self):
        socket = Socket()
        session = asyncio.create_task(routes.ws(socket))
        self.addAsyncCleanup(self.cancel_session, session)
        await asyncio.wait_for(socket.accepted.wait(), 2)
        await routes.hub.publish("reading", {"value": 7})
        await asyncio.wait_for(socket.sending.wait(), 2)
        socket.inbound.put_nowait(None)
        await asyncio.wait_for(session, 2)
        self.assertFalse(socket.sending.is_set())
        self.assertFalse(routes.hub.clients)

    async def cancel_session(self, session):
        session.cancel()
        await asyncio.gather(session, return_exceptions=True)
