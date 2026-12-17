import hashlib
import re
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Registry:
    def __init__(self):
        self.blobs = {}
        self.manifests = {}
        self.uploads = {}
        self.server = None

    def start(self):
        registry = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def reply(self, code, headers=None, body=b""):
                self.send_response(code)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def body(self):
                return self.rfile.read(int(self.headers.get("Content-Length") or 0))

            def do_GET(self):
                self.route()

            do_HEAD = do_GET

            def do_POST(self):
                match = re.match(r"^/v2/(.+)/blobs/uploads/?$", self.path)
                if not match:
                    return self.reply(404)
                token = uuid.uuid4().hex
                registry.uploads[token] = b""
                self.reply(202, {"Location": f"/v2/{match.group(1)}/blobs/uploads/{token}", "Docker-Upload-UUID": token})

            def do_PATCH(self):
                token = self.path.rsplit("/", 1)[1].split("?")[0]
                registry.uploads[token] += self.body()
                self.reply(202, {"Location": self.path, "Range": "0-0"})

            def do_PUT(self):
                path, _, query = self.path.partition("?")
                if "/blobs/uploads/" in path:
                    token = path.rsplit("/", 1)[1]
                    data = registry.uploads.pop(token, b"") + self.body()
                    digest = re.search(r"digest=([^&]+)", query).group(1).replace("%3A", ":")
                    registry.blobs[digest] = data
                    return self.reply(201, {"Docker-Content-Digest": digest})
                match = re.match(r"^/v2/(.+)/manifests/(.+)$", path)
                if match:
                    data = self.body()
                    digest = "sha256:" + hashlib.sha256(data).hexdigest()
                    registry.manifests[(match.group(1), match.group(2))] = (digest, data, self.headers.get("Content-Type"))
                    registry.manifests[(match.group(1), digest)] = registry.manifests[(match.group(1), match.group(2))]
                    return self.reply(201, {"Docker-Content-Digest": digest})
                self.reply(404)

            def route(self):
                path = self.path.split("?")[0]
                match = re.match(r"^/v2/(.+)/manifests/(.+)$", path)
                if match:
                    found = registry.manifests.get((match.group(1), match.group(2)))
                    if not found:
                        return self.reply(404)
                    return self.reply(200, {"Docker-Content-Digest": found[0], "Content-Type": found[2]}, found[1])
                match = re.match(r"^/v2/(.+)/blobs/(sha256:[0-9a-f]+)$", path)
                if match and match.group(2) in registry.blobs:
                    return self.reply(200, {"Docker-Content-Digest": match.group(2)}, registry.blobs[match.group(2)])
                self.reply(404 if path != "/v2/" else 200)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self.server.server_address[1]

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
