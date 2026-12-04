"""Planted break for the CodeQL gate (step 1.2): a request's path handed to a shell. Never merged."""

import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        subprocess.run(f"echo {self.path}", shell=True, check=False)
        self.send_response(200)
        self.end_headers()


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 0), Handler).serve_forever()
