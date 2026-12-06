"""The sandbox's egress proxy: the only way out of a card's private network.

Runs in its own container (no capabilities, an unprivileged user), on the bridge network and on the
card's internal network under the alias ``prat-egress``. Card containers reach it through
``HTTPS_PROXY``. It answers HTTPS ``CONNECT`` requests to port 443 of an allowed host and refuses
everything else: plain HTTP, other ports, and every host not on the list. A host is allowed when it
equals an entry or ends with "." + the entry. The list comes from ``PRAT_EGRESS_ALLOW`` (comma
separated), set by PRAT from the installation's ``sandbox_egress`` setting.

Standard library only, on purpose: nothing here comes from a package index.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import sys

PORT = 3128
HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")
IDLE_SECONDS = 300
MAX_HEADER = 8192


def allowed_hosts() -> tuple[str, ...]:
    raw = os.environ.get("PRAT_EGRESS_ALLOW", "")
    return tuple(h.strip().lower().rstrip(".") for h in raw.split(",") if h.strip())


ALLOW = allowed_hosts()


def is_allowed(host: str, port: int) -> bool:
    host = host.lower().rstrip(".")
    if port != 443 or not HOST_RE.match(host):
        return False
    return any(host == entry or host.endswith("." + entry) for entry in ALLOW)


def log(decision: str, target: str) -> None:
    print(f"egress {decision} {target}", flush=True)


async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await asyncio.wait_for(reader.read(65536), IDLE_SECONDS)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (TimeoutError, ConnectionError, OSError):
        pass
    finally:
        with contextlib.suppress(OSError):
            writer.close()


async def handle(client_r: asyncio.StreamReader, client_w: asyncio.StreamWriter) -> None:
    try:
        head = await asyncio.wait_for(client_r.readuntil(b"\r\n\r\n"), 30)
    except (TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError):
        client_w.close()
        return
    if len(head) > MAX_HEADER:
        client_w.close()
        return
    line = head.split(b"\r\n", 1)[0].decode("latin-1")
    parts = line.split(" ")
    if len(parts) != 3 or parts[0] != "CONNECT" or ":" not in parts[1]:
        log("refused", line[:120])
        client_w.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
        await client_w.drain()
        client_w.close()
        return
    host, _, port_text = parts[1].rpartition(":")
    try:
        port = int(port_text)
    except ValueError:
        port = -1
    if not is_allowed(host, port):
        log("refused", parts[1][:120])
        client_w.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
        await client_w.drain()
        client_w.close()
        return
    try:
        up_r, up_w = await asyncio.wait_for(asyncio.open_connection(host, port), 20)
    except (TimeoutError, OSError):
        log("unreachable", parts[1][:120])
        client_w.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
        await client_w.drain()
        client_w.close()
        return
    log("allowed", parts[1][:120])
    client_w.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
    await client_w.drain()
    await asyncio.gather(pipe(client_r, up_w), pipe(up_r, client_w))


async def main() -> None:
    if not ALLOW:
        print("egress: PRAT_EGRESS_ALLOW is empty, nothing would be allowed", file=sys.stderr)
    # all interfaces of its own container: the card network and the bridge it forwards through
    server = await asyncio.start_server(handle, "0.0.0.0", PORT, limit=MAX_HEADER * 2)  # noqa: S104
    print(f"egress proxy on :{PORT}, allowed: {', '.join(ALLOW) or 'nothing'}", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
