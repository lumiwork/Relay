"""Local static preview with a PegasusAI prompt panel."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import secrets
import shutil
from threading import Lock
from urllib.parse import quote, unquote, urlsplit
import webbrowser

from relay import RelayError


ASSETS = Path(__file__).with_name("assets")
PAGE = """<!doctype html>
<html lang="en">
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Web Publish · Relay</title>
<style>
body{margin:0;background:#121817;color:#f2f3eb;font:15px system-ui}
iframe{display:block;width:100%;height:100dvh;border:0;background:#fff}
#widget{position:fixed;right:20px;bottom:20px;max-width:calc(100vw - 40px);z-index:2}
button{border:1px solid #766044;border-radius:9px;background:#211b13;color:#fff7e8;cursor:pointer;font:inherit;padding:10px 14px}
#toggle{display:flex;align-items:center;gap:9px;margin-left:auto;box-shadow:0 6px 24px #0005}
#toggle img{width:24px;height:24px}
form{width:350px;max-width:100%;box-sizing:border-box;padding:16px;background:#191611;border:1px solid #766044;border-radius:12px;margin-bottom:10px;box-shadow:0 6px 24px #0005}
label{display:block;margin-bottom:8px;font-weight:600}
textarea{display:block;box-sizing:border-box;width:100%;min-height:84px;padding:9px;margin-bottom:10px;background:#2b241a;color:inherit;border:1px solid #766044;border-radius:7px;font:inherit}
output{display:block;margin-top:10px;overflow-wrap:anywhere;white-space:pre-wrap;max-height:25vh;overflow:auto}
</style>
<iframe title="Website preview" sandbox="allow-scripts" src="__ENTRY__"></iframe>
<div id="widget">
  <form id="editor" hidden>
    <label for="prompt">PegasusAI prompt</label>
    <textarea id="prompt" required maxlength="4000"></textarea>
    <button type="submit">Send prompt</button>
    <output id="result" aria-live="polite"></output>
  </form>
  <button id="toggle" type="button" aria-expanded="false" aria-controls="editor">
    <img src="/pegasus.png" alt="">Edit with PegasusAI
  </button>
</div>
<script nonce="__NONCE__">
const toggle=document.querySelector('#toggle'), editor=document.querySelector('#editor');
const input=document.querySelector('#prompt'), output=document.querySelector('#result');
toggle.addEventListener('click',()=>{
  editor.hidden=!editor.hidden;
  toggle.setAttribute('aria-expanded',String(!editor.hidden));
  if(!editor.hidden) input.focus();
});
editor.addEventListener('submit',async event=>{
  event.preventDefault();
  try{
    const response=await fetch('/api/prompt',{method:'POST',headers:{'Content-Type':'application/json','X-Relay-Preview':'__NONCE__'},body:JSON.stringify({prompt:input.value})});
    if(!response.ok) throw Error();
    output.textContent=(await response.json()).prompt;
  }catch{output.textContent='Could not submit the prompt.';}
});
</script>
</html>"""


def preview_server(path, port=0):
    source = Path(path).resolve()
    root, entry = (source, source / "index.html") if source.is_dir() else (source.parent, source)
    if not entry.is_file() or entry.suffix.lower() not in {".html", ".htm"} or entry.resolve().parent != root:
        raise RelayError("Select an HTML file or a site folder with index.html.")
    nonce = secrets.token_urlsafe(24)
    state = {"prompt": ""}
    lock = Lock()

    class Preview(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def valid_host(self):
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

        def headers_for(self, status, content_type, length, policy=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if policy:
                self.send_header("Content-Security-Policy", policy)
            self.end_headers()

        def send(self, status, data, mime="text/plain; charset=utf-8", policy=None):
            self.headers_for(status, mime, len(data), policy)
            self.wfile.write(data)

        def send_prompt(self):
            with lock:
                payload = json.dumps(state).encode()
            self.send(200, payload, "application/json")

        def do_GET(self):
            if not self.valid_host():
                self.send(403, b"Invalid host")
                return
            route = urlsplit(self.path).path
            if route == "/":
                html = PAGE.replace("__ENTRY__", "/site/" + quote(entry.name)).replace("__NONCE__", nonce)
                self.send(200, html.encode(), "text/html; charset=utf-8",
                          f"default-src 'self'; style-src 'unsafe-inline'; script-src 'nonce-{nonce}'; frame-ancestors 'none'")
            elif route == "/pegasus.png":
                self.send(200, (ASSETS / "pegasus.png").read_bytes(), "image/png")
            elif route == "/api/prompt":
                self.send_prompt()
            elif route.startswith("/site/"):
                segments = unquote(route[6:]).split("/")
                if any(not part or part.startswith(".") or ":" in part or "\\" in part or "\x00" in part for part in segments):
                    self.send(404, b"Not found")
                    return
                candidate = (root.joinpath(*segments)).resolve()
                mime = mimetypes.guess_type(candidate.name)[0]
                if not candidate.is_relative_to(root) or not candidate.is_file() or not mime:
                    self.send(404, b"Not found")
                    return
                with candidate.open("rb") as stream:
                    self.headers_for(200, mime, candidate.stat().st_size, "sandbox allow-scripts; connect-src 'self'")
                    shutil.copyfileobj(stream, self.wfile)
            else:
                self.send(404, b"Not found")

        def do_POST(self):
            if self.path != "/api/prompt":
                self.send(404, b"Not found")
                return
            origin = f"http://127.0.0.1:{self.server.server_port}"
            if (not self.valid_host() or self.headers.get("Origin") != origin
                    or not secrets.compare_digest(self.headers.get("X-Relay-Preview", ""), nonce)):
                self.send(403, b"Invalid preview session")
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 20000:
                    raise ValueError()
                payload = json.loads(self.rfile.read(size))
                prompt = payload.get("prompt") if isinstance(payload, dict) else None
                if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 4000:
                    raise ValueError()
            except (ValueError, UnicodeError):
                self.send(400, b"Enter a prompt between 1 and 4000 characters")
                return
            with lock:
                state["prompt"] = prompt
                response = json.dumps({"prompt": prompt}).encode()
            self.send(200, response, "application/json")

    if not 0 <= port <= 65535:
        raise RelayError("Enter a port between 0 and 65535.")
    return ThreadingHTTPServer(("127.0.0.1", port), Preview)


def serve(path, port, open_browser):
    with preview_server(path, port) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(f"Web Publish: {url}\nPress Ctrl+C to stop.", flush=True)
        if open_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
