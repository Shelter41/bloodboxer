#!/usr/bin/env python3
"""Check bounded request routing and channel lifecycle without KVM."""
import asyncio
import socket
import unittest

from command_channel import CommandChannel, serve_channel, HEADER, MAX_BODY, MAX_PENDING


class ChannelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        host, guest = socket.socketpair()
        self.channel = CommandChannel(*await asyncio.open_unix_connection(sock=host))
        self.reader, self.writer = await asyncio.open_unix_connection(sock=guest)

    async def asyncTearDown(self):
        await self.channel.close()
        self.writer.close()
        await self.writer.wait_closed()

    async def frame(self):
        tag, key, size = HEADER.unpack(await self.reader.readexactly(HEADER.size))
        self.assertEqual(tag, b"!")
        return key, await self.reader.readexactly(size)

    async def test_parallel_handler(self):
        release = asyncio.Event()

        async def handler(body):
            if body == b"first":
                await release.wait()
            else:
                release.set()
            return body.upper()

        server = asyncio.create_task(serve_channel(self.reader, self.writer, handler))
        calls = [self.channel.call(b"first"), self.channel.call(b"second")]
        self.assertEqual(await asyncio.gather(*calls), [b"FIRST", b"SECOND"])
        await self.channel.close()
        await asyncio.wait_for(server, 1)

    async def test_reverse_fragmented_replies(self):
        calls = [asyncio.create_task(self.channel.call(body)) for body in (b"one", b"two")]
        requests = [await self.frame(), await self.frame()]
        with self.assertRaises(RuntimeError):
            self.channel.pause()
        for key, body in reversed(requests):
            self.writer.write(HEADER.pack(b"!", key, len(body)))
            await asyncio.sleep(0)
            self.writer.write(body)
        self.assertEqual(await asyncio.gather(*calls), [b"one", b"two"])
        self.channel.pause()
        with self.assertRaises(ConnectionError):
            await self.channel.call(b"paused")
        self.channel.resume()
        await self.channel.close()
        with self.assertRaises(ConnectionError):
            await self.channel.call(b"stale")

    async def test_unknown_id(self):
        request = asyncio.create_task(self.channel.call(b"T"))
        key, _ = await self.frame()
        self.writer.write(HEADER.pack(b"!", key ^ 1, 0))
        with self.assertRaises(ConnectionError):
            await request

    async def test_window_and_cancel(self):
        requests = [asyncio.create_task(self.channel.call(b"T")) for _ in range(MAX_PENDING)]
        for _ in requests:
            await self.frame()
        with self.assertRaises(BufferError):
            await self.channel.call(b"T")
        requests[0].cancel()
        results = await asyncio.gather(*requests, return_exceptions=True)
        self.assertIsInstance(results[0], asyncio.CancelledError)
        self.assertTrue(all(isinstance(x, ConnectionError) for x in results[1:]))

    async def test_oversize(self):
        with self.assertRaises(ValueError):
            await self.channel.call(bytes(MAX_BODY + 1))
        request = asyncio.create_task(self.channel.call(b"T"))
        key, _ = await self.frame()
        self.writer.write(HEADER.pack(b"!", key, MAX_BODY + 1))
        with self.assertRaises(ConnectionError):
            await request

    async def test_disconnect_fails_all(self):
        requests = [asyncio.create_task(self.channel.call(body)) for body in (b"A", b"B")]
        await self.frame()
        await self.frame()
        self.writer.close()
        results = await asyncio.gather(*requests, return_exceptions=True)
        self.assertTrue(all(isinstance(x, ConnectionError) for x in results))
        self.assertFalse(self.channel.pending)
        with self.assertRaises(RuntimeError):
            self.channel.resume()

    async def test_timeout_no_replay(self):
        with self.assertRaises(asyncio.TimeoutError):
            await self.channel.call(b"T", .01)
        self.assertEqual((await self.frame())[1], b"T")
        self.assertEqual(await self.reader.read(), b"")
        with self.assertRaises(ConnectionError):
            await self.channel.call(b"T")


if __name__ == "__main__":
    unittest.main()
