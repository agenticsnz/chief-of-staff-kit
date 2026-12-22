"""Passes the sandbox's model calls on to Anthropic with the real token, which it reads from stdin. The sandbox itself has
only a fake one, and no other way out."""
import http.client
import http.server
import sys

TOKEN = sys.stdin.readline().strip()


class Proxy(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if not self.path.startswith("/v1/"):
            return self.send_error(403)
        head = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "authorization", "x-api-key", "connection", "accept-encoding")}
        up = http.client.HTTPSConnection("api.anthropic.com", timeout=300)
        up.request("POST", self.path, body, {**head, "Authorization": f"Bearer {TOKEN}"})
        r = up.getresponse()
        self.send_response(r.status)
        for k, v in r.getheaders():
            if k.lower() not in ("transfer-encoding", "connection", "content-length"):
                self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        while chunk := r.read1(65536):
            self.wfile.write(chunk)
            self.wfile.flush()
        self.close_connection = True

    def log_message(self, *a):
        pass


http.server.ThreadingHTTPServer(("0.0.0.0", 8000), Proxy).serve_forever()
