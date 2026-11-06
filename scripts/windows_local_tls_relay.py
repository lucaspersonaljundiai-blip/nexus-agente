"""Relay TLS from Windows localhost:443 to the local NEXUS TLS listener.

Run in the foreground. Ctrl+C releases the socket. No service, certificate
store, firewall or proxy settings are changed.
"""
import asyncio
import socket
import sys


async def copy_stream(reader, writer):
    while chunk := await reader.read(65536):
        writer.write(chunk)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()


async def serve():
    active = set()

    async def relay(reader, client):
        task = asyncio.current_task()
        upstream = None
        try:
            if len(active) >= 16:
                return
            active.add(task)
            async with asyncio.timeout(60):
                # Never forward a plain HTTP request to the local application.
                header = await asyncio.wait_for(reader.readexactly(5), 5)
                if header[:2] != b"\x16\x03" or not 0 < int.from_bytes(header[3:], "big") <= 16384:
                    return
                source, upstream = await asyncio.open_connection("127.0.0.1", 8765)
                upstream.write(header)
                await upstream.drain()
                async with asyncio.TaskGroup() as streams:
                    streams.create_task(copy_stream(reader, upstream))
                    streams.create_task(copy_stream(source, client))
        except (OSError, TimeoutError, asyncio.IncompleteReadError, ExceptionGroup):
            # Peer close and unavailable upstream do not expose request data.
            pass
        finally:
            active.discard(task)
            if upstream is not None:
                upstream.close()
            client.close()

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", 443))
        sock.setblocking(False)
        async with await asyncio.start_server(relay, sock=sock) as server:
            print("Loopback TLS relay ready on 127.0.0.1:443.", flush=True)
            await server.serve_forever()


if __name__ == "__main__":
    if sys.platform != "win32" or len(sys.argv) != 1:
        sys.exit("Windows and a fixed loopback destination are required.")
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        pass
    except OSError:
        sys.exit("Local port unavailable. Existing listeners were preserved.")
