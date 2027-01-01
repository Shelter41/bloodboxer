"""Optional request multiplexing over an already connected trusted guest stream."""
import asyncio
import secrets
import struct

HEADER = struct.Struct("!cQI")
MAX_BODY = 65536
MAX_PENDING = 32


class CommandChannel:
    """One reader per VM incarnation. Never retry a command after lost contact."""

    def __init__(self, reader, writer):
        self.writer = writer
        self.pending = {}
        self.sequence = secrets.randbits(32) << 32
        self.paused = self.closed = False
        self.receiver = asyncio.create_task(self._receive(reader))

    async def _receive(self, reader):
        try:
            while True:
                tag, key, size = HEADER.unpack(await reader.readexactly(HEADER.size))
                if tag != b"!" or size > MAX_BODY or key not in self.pending:
                    raise ConnectionError("invalid guest frame")
                result = await reader.readexactly(size)
                future = self.pending.pop(key)
                if not future.cancelled():
                    future.set_result(result)
        except (OSError, EOFError) as error:
            self._abort(str(error))

    def _abort(self, reason):
        if self.closed:
            return
        self.closed = True
        # A graceful close can still flush queued commands after invalidation.
        self.writer.transport.abort()
        for future in self.pending.values():
            if not future.done():
                future.set_exception(ConnectionError(reason))
        self.pending.clear()
        if asyncio.current_task() is not self.receiver:
            self.receiver.cancel()

    async def call(self, body, timeout=5):
        if self.closed or self.paused:
            raise ConnectionError("channel unavailable")
        if not isinstance(body, bytes) or not 0 < len(body) <= MAX_BODY:
            raise ValueError("invalid command payload")
        if len(self.pending) >= MAX_PENDING:
            raise BufferError("command window full")
        self.sequence += 1
        key = self.sequence
        future = asyncio.get_running_loop().create_future()
        self.pending[key] = future
        try:
            # One write keeps frames contiguous. The bounded window also
            # bounds queued bytes when the guest stops reading.
            self.writer.write(HEADER.pack(b"!", key, len(body)) + body)
            # Await the reply directly, without a second task and proxy future
            # per request. Keep older event loops usable by the test client.
            if hasattr(asyncio, "timeout"):
                async with asyncio.timeout(timeout):
                    return await future
            return await asyncio.wait_for(future, timeout)
        except (asyncio.CancelledError, OSError, asyncio.TimeoutError):
            # The guest may already have executed this request. A late reply
            # must never be delivered to the next owner of this stream.
            if not future.cancel() and not future.cancelled():
                future.exception()
            self._abort("command outcome unknown")
            raise

    def pause(self):
        if self.pending or self.closed:
            raise RuntimeError("drain commands before pausing")
        self.paused = True

    def resume(self):
        if not self.paused or self.closed:
            raise RuntimeError("no paused channel")
        self.paused = False

    async def close(self):
        self._abort("channel invalidated")
        await asyncio.gather(self.receiver, return_exceptions=True)
        try:
            await self.writer.wait_closed()
        except OSError:
            pass


async def serve_channel(reader, writer, handle):
    """Serve a trusted stream using an application-provided async bytes handler."""
    active = {}
    failure = None

    async def respond(key, body):
        nonlocal failure
        try:
            result = await handle(body)
            if not isinstance(result, bytes) or len(result) > MAX_BODY:
                raise ValueError("invalid guest response")
            writer.write(HEADER.pack(b"!", key, len(result)) + result)
            # Do not let a slow reader build up unbounded response buffers.
            await writer.drain()
        except Exception as error:
            failure = error
            writer.close()
        finally:
            del active[key]

    try:
        while failure is None:
            try:
                header = await reader.readexactly(HEADER.size)
            except asyncio.IncompleteReadError as error:
                if error.partial:
                    raise
                break
            tag, key, size = HEADER.unpack(header)
            if tag != b"!" or not 0 < size <= MAX_BODY or key in active:
                raise ConnectionError("invalid command frame")
            if len(active) >= MAX_PENDING:
                await asyncio.wait(active.values(), return_when=asyncio.FIRST_COMPLETED)
            body = await reader.readexactly(size)
            if failure is None:
                active[key] = asyncio.create_task(respond(key, body))
        if failure is not None:
            raise failure
    finally:
        tasks = list(active.values())
        for task in tasks:
            task.cancel()
        writer.close()
        await asyncio.gather(*tasks, return_exceptions=True)
        await writer.wait_closed()
