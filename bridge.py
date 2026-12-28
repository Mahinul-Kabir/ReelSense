"""Receives reel links from the ReelSense browser extension, on this PC only."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import core
from chat_reader import newest_last, read_moment

PORT = 47653
ORIGIN = "chrome-extension://bbgnhnbompdhkmjnfhlfehohljpkjjfk"  # fixed by "key" in extension/manifest.json
CHATS = {"Instagram", "Messenger"}


def _extension_version():
    """Version in the extension folder, so an older loaded copy knows to reload itself."""
    try:
        return json.loads((core.BASE / "extension" / "manifest.json").read_text("utf-8"))["version"].encode()
    except (OSError, ValueError, KeyError):
        return b""


def _shared(entry):
    """What the extension found, as Shared. Version 1.3 and older only sends the link."""
    if not isinstance(entry, dict):
        entry = {"url": entry}
    sent, sure = entry.get("at"), True
    if not isinstance(sent, (int, float)) or not 1.2e12 < sent < (time.time() + 86400) * 1000:
        sent = 0
    if not sent and entry.get("when"):  # Messenger only has the time as text
        seconds, sure = read_moment(str(entry["when"])[:60])
        sent = seconds * 1000
    sender = " ".join(str(entry.get("by") or "").split())[:60]
    return [core.Shared(url, sender, sent / 1000, sure) for url in core.extract_links(str(entry.get("url") or ""))]


def start(on_links, port=PORT, on_ask=lambda ask, url: None):
    """Call on_links(chat, links) for every report (empty for a hello). Returns the server, or None if the port is taken."""

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def _reply(self, code, body=b""):
            self.send_response(code)
            self.send_header("Access-Control-Allow-Origin", ORIGIN)
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _ours(self):  # websites cannot fake these headers
            return (self.headers.get("Origin") == ORIGIN
                    and self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}")

        def do_OPTIONS(self):
            self._reply(204 if self._ours() else 403)

        def do_POST(self):
            try:
                size = int(self.headers.get("Content-Length", 0))
                if not self._ours() or not 0 < size < 100_000:
                    return self._reply(403)
                msg = json.loads(self.rfile.read(size))
                if msg.get("ask"):  # the button on a reel; the answer is shown next to it
                    answer = on_ask(str(msg["ask"]), next(iter(core.extract_links(str(msg.get("url") or ""))), ""))
                    return self._reply(200 if answer else 400, json.dumps(answer).encode())
                if msg.get("hello") is True:  # a chat site was opened; shows the extension works
                    on_links("", [])
                    return self._reply(200, _extension_version())
                chat, links = msg["chat"], newest_last([s for x in msg["links"] for s in _shared(x)])
            except (ValueError, KeyError, TypeError, AttributeError):
                return self._reply(400)
            if chat not in CHATS:
                return self._reply(400)
            on_links(chat, links)
            self._reply(200, _extension_version())

        def log_message(self, *args):
            pass

    class Server(ThreadingHTTPServer):
        allow_reuse_address = False
        daemon_threads = True

    try:
        server = Server(("127.0.0.1", port), Handler)
    except OSError:
        return None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
