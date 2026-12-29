#!/usr/bin/env python3
"""Small QMP client: status, PNG screendump, quit, or send comma-separated keys."""
from __future__ import annotations

import argparse
import json
import socket
import time
from pathlib import Path


class Qmp:
    def __init__(self, port: int):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        self.f = self.sock.makefile("rwb")
        self._read()
        self.cmd("qmp_capabilities")

    def _read(self) -> dict:
        while True:
            line = self.f.readline()
            if not line:
                raise EOFError("QMP closed")
            msg = json.loads(line)
            if "event" in msg:
                continue
            return msg

    def cmd(self, execute: str, arguments: dict | None = None):
        req: dict = {"execute": execute}
        if arguments is not None:
            req["arguments"] = arguments
        self.f.write((json.dumps(req) + "\n").encode())
        self.f.flush()
        resp = self._read()
        if "error" in resp:
            raise RuntimeError(f"{execute}: {resp['error']}")
        return resp.get("return")

    def close(self) -> None:
        try:
            self.f.close()
        finally:
            self.sock.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=4444)
    ap.add_argument("action", choices=["status", "screendump", "quit", "keys"])
    ap.add_argument("--out", type=Path, default=Path("screen.png"))
    ap.add_argument("--keys", nargs="*", default=[])
    args = ap.parse_args()
    q = Qmp(args.port)
    try:
        if args.action == "status":
            print(json.dumps(q.cmd("query-status")))
        elif args.action == "screendump":
            args.out.parent.mkdir(parents=True, exist_ok=True)
            q.cmd("screendump", {"filename": str(args.out), "format": "png"})
            print(f"saved {args.out} ({args.out.stat().st_size} bytes)")
        elif args.action == "quit":
            print(json.dumps(q.cmd("quit")))
        elif args.action == "keys":
            for key in args.keys:
                q.cmd("send-key", {"keys": [{"type": "qcode", "data": key}]})
                time.sleep(0.05)
            print(f"sent {args.keys}")
    finally:
        q.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
