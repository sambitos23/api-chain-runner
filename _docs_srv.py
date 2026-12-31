"""Throwaway: serve docs/ with pop-in animations skipped."""
import http.server
import os

ROOT = os.path.abspath("docs")
HEAD = "<script>try { localStorage.setItem('acr-site-theme', location.search.includes('dark') ? 'dark' : 'light'); } catch (e) {}</script>"
INJECT = """<style>[data-pop], .js .feat-copy > *, .js .feat-visual .win {opacity:1!important;transform:none!important;animation:none!important;transition:none!important}</style>
<script>window.addEventListener('load', () => { const go = new URLSearchParams(location.search).get('hide');
  if (go) { const h = document.createElement('style'); h.textContent = go.split(',').map(x => '#' + x).join(',') + '{display:none!important}'; document.head.appendChild(h); } });</script>"""


class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=ROOT, **k)

    def do_GET(self):
        if self.path.split("?")[0] in ("/", "/index.html"):
            html = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
            data = html.replace("<head>", "<head>" + HEAD, 1).replace("</head>", INJECT + "</head>", 1).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        super().do_GET()

    def log_message(self, *a):
        pass


http.server.ThreadingHTTPServer(("127.0.0.1", 8792), H).serve_forever()
