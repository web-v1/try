from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote
import io
import re
import requests


def sanitize_filename(name):
    cleaned = re.sub(r'[\\/*?:"<>|]+', "", name or "AliCodes_Media").strip()
    cleaned = re.sub(r"\s+", "_", cleaned)
    return (cleaned[:60] or "AliCodes_Media")


class handler(BaseHTTPRequestHandler):
    def send_error_text(self, code, message):
        body = message.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)

        raw_media_url = (params.get("url") or [""])[0].strip()
        raw_name = (params.get("name") or ["AliCodes_Media.mp4"])[0].strip()

        media_url = unquote(raw_media_url)
        if not media_url.startswith(("https://", "http://")):
            return self.send_error_text(400, "Invalid download URL.")

        filename = sanitize_filename(unquote(raw_name))

        req_headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept": "*/*",
            "Referer": "https://www.youtube.com/",
        }
        if "facebook.com" in media_url or "fbcdn.net" in media_url:
            req_headers["Referer"] = "https://www.facebook.com/"

        range_header = self.headers.get("Range")
        if range_header:
            req_headers["Range"] = range_header

        try:
            upstream = requests.get(
                media_url,
                headers=req_headers,
                stream=True,
                allow_redirects=True,
                timeout=25,
            )
            if upstream.status_code >= 400:
                code = upstream.status_code
                upstream.close()
                return self.send_error_text(502, f"Upstream stream rejected ({code}).")

            content_type = upstream.headers.get("Content-Type", "application/octet-stream")
            ct_lower = content_type.lower()
            if any(bad in ct_lower for bad in ("text/html", "application/json", "text/plain", "application/xml")):
                upstream.close()
                return self.send_error_text(502, f"Invalid media content-type: {content_type}")

            status_to_send = 206 if upstream.status_code == 206 else 200
            self.send_response(status_to_send)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')

            for hdr in ("Content-Length", "Content-Range", "Accept-Ranges"):
                val = upstream.headers.get(hdr)
                if val:
                    self.send_header(hdr, val)
            self.end_headers()

            for chunk in upstream.iter_content(chunk_size=65536):
                if chunk:
                    try:
                        self.wfile.write(chunk)
                    except (BrokenPipeError, ConnectionResetError):
                        break

            upstream.close()
        except Exception as e:
            self.send_error_text(500, f"Proxy error: {str(e)}")


def _run_wsgi(handler_cls, environ, start_response):
    method = environ.get("REQUEST_METHOD", "GET")
    path = environ.get("PATH_INFO", "/")
    qs = environ.get("QUERY_STRING", "")
    full_path = f"{path}?{qs}" if qs else path

    length = 0
    try:
        length = int(environ.get("CONTENT_LENGTH") or 0)
    except ValueError:
        length = 0
    body = environ["wsgi.input"].read(length) if length > 0 and environ.get("wsgi.input") else b""

    status_line = "200 OK"
    resp_headers = []
    out_buf = io.BytesIO()

    class _Adapter(handler_cls):
        def __init__(self, req_body, out):
            self.rfile = io.BytesIO(req_body)
            self.wfile = out
            self.headers = {}
            self.command = method
            self.path = full_path
            self.request_version = "HTTP/1.1"
            for k, v in environ.items():
                if k.startswith("HTTP_"):
                    h_name = k[5:].replace("_", "-").title()
                    self.headers[h_name] = v
            if environ.get("CONTENT_TYPE"):
                self.headers["Content-Type"] = environ["CONTENT_TYPE"]
            if environ.get("CONTENT_LENGTH"):
                self.headers["Content-Length"] = str(environ["CONTENT_LENGTH"])

        def send_response(self, code, message=None):
            nonlocal status_line
            reason = message or ("OK" if code == 200 else "Error")
            status_line = f"{code} {reason}"

        def send_header(self, keyword, value):
            resp_headers.append((keyword, str(value)))

        def end_headers(self):
            pass

    inst = _Adapter(body, out_buf)
    fn = getattr(inst, f"do_{method.upper()}", None)
    if callable(fn):
        fn()
    else:
        inst.send_response(405, "Method Not Allowed")
        inst.send_header("Content-Type", "text/plain")
        inst.end_headers()
        inst.wfile.write(b"Method Not Allowed")

    start_response(status_line, resp_headers)
    return [out_buf.getvalue()]


def app(environ, start_response):
    return _run_wsgi(handler, environ, start_response)
