from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote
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
                upstream.close()
                return self.send_error_text(502, f"Upstream blocked or expired ({upstream.status_code}).")

            content_type = upstream.headers.get("Content-Type", "application/octet-stream")
            ct_lower = content_type.lower()
            if "text/html" in ct_lower or "application/json" in ct_lower or "text/plain" in ct_lower:
                upstream.close()
                return self.send_error_text(502, f"Upstream returned non-media ({content_type}).")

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
            self.send_error_text(500, f"Download failed: {str(e)}")
