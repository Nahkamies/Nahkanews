"""Local static preview with History API fallback for clean URLs.

Usage: python tools/dev_server.py [--port 8765]
"""

from __future__ import annotations

import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class SpaHandler(SimpleHTTPRequestHandler):
    """Serve real files, and let the app handle extensionless routes."""

    def send_head(self):  # noqa: N802 - stdlib method name
        request_path = self.path.split("?", 1)[0].split("#", 1)[0]
        translated = Path(self.translate_path(self.path))
        if not translated.exists() and "." not in Path(request_path).name:
            self.path = "/index.html"
        return super().send_head()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument(
        "--directory",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "site",
    )
    args = parser.parse_args()
    handler = partial(SpaHandler, directory=str(args.directory))
    server = ThreadingHTTPServer((args.bind, args.port), handler)
    print(f"Nahkanews preview: http://{args.bind}:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
