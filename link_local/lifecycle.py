"""Cooperative lifecycle for authorized callbacks, not autonomous chat access.

Only transport failures are retryable. Callback failures are surfaced without
printing callback inputs, tokens or original exception messages. Cancellation
cannot undo external effects; callbacks must be idempotent and cooperative.
"""
import asyncio
import errno
import inspect
from collections.abc import Awaitable, Callable
from typing import Any

from websockets.exceptions import ConnectionClosed


class CallbackFailed(RuntimeError):
    """An authorized callback failed; this is not a reconnect instruction."""


async def invoke_callback(callback: Callable[[dict], Any], message: dict) -> Any:
    try:
        result = callback(message)
        return await result if inspect.isawaitable(result) else result
    except asyncio.CancelledError:
        raise
    except Exception:
        # Preserve the pending task; avoid exposing secrets in a traceback.
        raise CallbackFailed('Authorized callback failed; work remains unacknowledged') from None


async def _attempt(factory: Callable[[], Awaitable[None]], stop: asyncio.Event | None) -> bool:
    """Return True on requested stop, and always join owned async tasks."""
    session = asyncio.create_task(factory())
    watcher = asyncio.create_task(stop.wait()) if stop is not None else None
    owned = [session] + ([watcher] if watcher is not None else [])
    try:
        if watcher is None:
            await session
            return False
        done, _ = await asyncio.wait(owned, return_when=asyncio.FIRST_COMPLETED)
        # Don't hide a simultaneous permanent error behind the stop signal.
        if session in done:
            await session
            return False
        session.cancel()
        await asyncio.gather(session, return_exceptions=True)
        return True
    finally:
        for task in owned:
            if not task.done():
                task.cancel()
        await asyncio.gather(*owned, return_exceptions=True)


async def _pause(stop: asyncio.Event | None, delay: float) -> None:
    if stop is None:
        await asyncio.sleep(delay)
    else:
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass


async def reconnect(factory: Callable[[], Awaitable[None]], *,
                    stop: asyncio.Event | None = None, initial_delay: float = 1,
                    maximum_delay: float = 30, stable_after: float = 60) -> None:
    """Retry transient network loss, not invalid credentials or callback errors.

    stop requests cancellation of an active session as well as backoff. Trusted
    callbacks must not block the event loop or swallow cancellation; external
    effects require their own idempotency boundary even after cancellation.
    """
    if not (0 < initial_delay <= maximum_delay and stable_after > 0):
        raise ValueError('Invalid reconnect timing')
    delay = initial_delay
    transient_errno = {errno.ECONNREFUSED, errno.ECONNRESET, errno.ECONNABORTED,
                       errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ETIMEDOUT,
                       errno.EPIPE, errno.ENETDOWN, errno.ENETRESET}
    transient_winerror = {10050, 10051, 10052, 10053, 10054, 10060, 10061, 10065}
    while stop is None or not stop.is_set():
        started = asyncio.get_running_loop().time()
        try:
            if await _attempt(factory, stop):
                return
        except asyncio.CancelledError:
            raise
        except ConnectionClosed as exc:
            codes = {frame.code for frame in (exc.rcvd, exc.sent) if frame is not None}
            if 1008 in codes:
                raise PermissionError('LINK connection policy rejected; automatic retry stopped') from None
            if codes & {1002, 1003, 1007, 1009, 1010}:
                raise RuntimeError('LINK protocol rejected; automatic retry stopped') from None
        except asyncio.TimeoutError:
            pass
        except OSError as exc:
            if (exc.errno not in transient_errno
                    and getattr(exc, 'winerror', None) not in transient_winerror):
                raise
        if stop is not None and stop.is_set():
            return
        if asyncio.get_running_loop().time() - started >= stable_after:
            delay = initial_delay
        await _pause(stop, delay)
        delay = min(maximum_delay, delay * 2)
