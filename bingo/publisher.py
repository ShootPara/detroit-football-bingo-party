"""Verify an atomic publication against SlopCopy's public files."""

from base64 import b64encode
from hashlib import sha256
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .release import json_bytes


# The existing edge inserts this browser-check script immediately before </body>.
# Accept the exact page after removing only that bounded edge insertion.
EDGE_SCRIPT = re.compile(rb"<script>\(function\(\)\{function c\(\)\{var b=a\.contentDocument[^<]*</script>(?=</body>)")


def page_bytes(payload):
    def edge_check(match):
        script = match.group()
        if b"__CF$cv$params" in script and b"/cdn-cgi/challenge-platform/scripts/jsd/main.js" in script:
            return b""
        return script

    return EDGE_SCRIPT.sub(edge_check, payload, count=1)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Publisher:
    def __init__(self, url, token_file, *, opener=None):
        self.url = url
        self.token = token_file.read_text(encoding="ascii").strip()
        if len(self.token) < 32 or not self.token.isascii() or not self.token.isalnum():
            raise ValueError("Publisher token has the wrong format")
        self.opener = opener or build_opener(NoRedirect)
        self.prefix = url.removesuffix("_publish")
        address = urlsplit(url)
        self.origin = f"{address.scheme}://{address.netloc}"

    def request(self, url, *, data=None, authenticated=False):
        headers = {"Cache-Control": "no-cache", "User-Agent": "BingoPublisher/1"}
        if authenticated:
            headers["Authorization"] = f"Bearer {self.token}"
        if data is not None:
            headers["Content-Type"] = "application/json"
        return self.opener.open(Request(url, headers=headers, data=data), timeout=45)

    def revision(self):
        with self.request(self.url, authenticated=True) as response:
            return json.load(response)["revision"]

    def is_active(self, revision):
        return self.revision() == revision

    def publish(self, directory, hashes, revision, *, base_revision, retired):
        remote = self.revision()
        if remote != revision:
            if remote != base_revision:
                raise RuntimeError("Publisher revision differs from the last local acknowledgement")
            packet = json_bytes({
                "baseRevision": remote,
                "revision": revision,
                "files": {key: b64encode((directory / key).read_bytes()).decode("ascii") for key in sorted(hashes)},
            })
            try:
                with self.request(self.url, data=packet, authenticated=True) as response:
                    if json.load(response)["revision"] != revision:
                        raise RuntimeError("Publisher acknowledged the wrong revision")
            except HTTPError as error:
                if error.code < 500 and error.code != 409:
                    raise RuntimeError(f"Publication rejected with HTTP {error.code}") from error
                self.confirm_uncertain(revision, error)
            except (URLError, TimeoutError) as error:
                self.confirm_uncertain(revision, error)

        self.verify(hashes, retired=retired)

    def verify(self, hashes, *, retired):
        # Compare the acknowledged revision's public bytes, including direct retirement.
        for path, expected in hashes.items():
            url = self.prefix.rstrip("/") if path == "index.html" else self.prefix + path
            with self.request(url) as response:
                body = response.read()
                if path == "index.html":
                    body = page_bytes(body)
                if sha256(body).hexdigest() != expected:
                    raise RuntimeError(f"Public file differs from the approved release: {path}")
        for path in retired:
            try:
                with self.request(self.origin + path):
                    raise RuntimeError(f"A retired public file remains reachable: {path}")
            except HTTPError as error:
                if error.code not in (404, 410):
                    raise RuntimeError(f"Could not verify retirement: HTTP {error.code}") from error

    def confirm_uncertain(self, revision, cause):
        if not self.is_active(revision):
            raise RuntimeError("Publication was not acknowledged after readback") from cause
