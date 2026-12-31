import argparse
import json
import mimetypes
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

from airium import Airium

from .stitcher import stitch_json_file

DEFAULT_JSON_CANDIDATES = ("pages_cleaned.json", "pages.json", "data.json")


def resolve_json_path(book_dir: Path, json_file: str | Path | None = None) -> Path:
    """Resolve the target JSON file inside book_dir (or an explicit path)."""
    if json_file is not None:
        candidate = Path(json_file)
        if not candidate.is_absolute():
            candidate = book_dir / candidate
        if not candidate.exists():
            raise FileNotFoundError(f"JSON file not found: {candidate}")
        return candidate

    for name in DEFAULT_JSON_CANDIDATES:
        candidate = book_dir / name
        if candidate.exists():
            return candidate

    searched = ", ".join(DEFAULT_JSON_CANDIDATES)
    raise FileNotFoundError(f"No review JSON found in {book_dir} (checked: {searched})")


def render_review_html(pages: list[dict], book_title: str) -> str:
    """Render the proofreading HTML page from the loaded page records."""
    html = Airium()
    html("<!DOCTYPE html>")
    with html.html():
        with html.head():
            html.meta(charset="utf-8")
            html.link(rel="stylesheet", href="/assets/style.css")
            html.title(_t=book_title)
        with html.body():
            with html.div(klass="toolbar"):
                html.button(_t="Save", id="saveButton", type="button", onclick="saveFile()")
                html.button(_t="Stitch to TXT", id="stitchButton", type="button", onclick="stitchFile()")
                html.button(_t="B", id="boldButton", type="button", klass="fmt-btn fmt-bold", title="Bold (Ctrl+B)", onmousedown="event.preventDefault()", onclick="formatSelection('bold')")
                html.button(_t="I", id="italicButton", type="button", klass="fmt-btn fmt-italic", title="Italic (Ctrl+I)", onmousedown="event.preventDefault()", onclick="formatSelection('italic')")
                html.span("", id="statusMessage", klass="status-message")
            for page in pages:
                page_id = page["id"]
                image_filename = page.get("image_filename", f"{page_id}.jpg")
                with html.div(id=page_id, klass="row"):
                    with html.div(klass="image-wrap"):
                        html.img(src=f"/images/{quote(image_filename)}")
                        html.div(klass="bbox-overlay")
                    html.div(klass="box", contenteditable="true")
                    with html.label(klass="proofread-label"):
                        html.input(
                            type="checkbox",
                            id=f"{page_id}_cb",
                            name=f"{page_id}_cb",
                            klass="checkbox",
                        )
                        html(" Proofread")
                    html.hr()
            html.script(src="/assets/script.js")
    return str(html)


class ReviewServer(ThreadingHTTPServer):
    """Local HTTP server holding state for a single book review session."""

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_class: type[BaseHTTPRequestHandler],
        *,
        book_dir: Path,
        image_dir: Path,
        json_path: Path,
        assets_dir: Path,
        book_title: str,
    ):
        self.book_dir = book_dir.resolve()
        self.image_dir = image_dir.resolve()
        self.json_path = json_path.resolve()
        self.assets_dir = assets_dir.resolve()
        self.book_title = book_title
        self._io_lock = threading.Lock()
        super().__init__(server_address, handler_class)


class ReviewHandler(BaseHTTPRequestHandler):
    """Serves the centralized review UI, book images, and JSON save/stitch APIs."""

    server: ReviewServer

    def log_message(self, format: str, *args) -> None:
        # Keep terminal output focused on API actions and errors
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(format, *args)

    def _send_bytes(self, status: int, content_type: str, data: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, status: int, payload: dict) -> None:
        self._send_bytes(
            status,
            "application/json; charset=utf-8",
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        )

    def _serve_safe_file(self, base_dir: Path, rel_path: str, allowed_exts: set[str] | None = None) -> None:
        clean_rel = unquote(rel_path).lstrip("/")
        if not clean_rel:
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        target = (base_dir / clean_rel).resolve()
        if not target.is_relative_to(base_dir) or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        if allowed_exts is not None and target.suffix.lower() not in allowed_exts:
            self.send_error(HTTPStatus.FORBIDDEN)
            return

        content_type, _ = mimetypes.guess_type(target)
        if target.suffix.lower() == ".js":
            content_type = "application/javascript; charset=utf-8"
        elif target.suffix.lower() == ".css":
            content_type = "text/css; charset=utf-8"
        elif not content_type:
            content_type = "application/octet-stream"

        self._send_bytes(HTTPStatus.OK, content_type, target.read_bytes())

    def do_GET(self) -> None:
        path = urlparse(self.path).path

        if path == "/":
            with self.server._io_lock:
                pages = json.loads(self.server.json_path.read_text(encoding="utf-8"))
            html_str = render_review_html(pages, self.server.book_title)
            self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", html_str.encode("utf-8"))
            return

        if path == "/api/data":
            with self.server._io_lock:
                raw = self.server.json_path.read_bytes()
            self._send_bytes(HTTPStatus.OK, "application/json; charset=utf-8", raw)
            return

        if path.startswith("/assets/"):
            self._serve_safe_file(self.server.assets_dir, path[len("/assets/"):], {".css", ".js"})
            return

        if path.startswith("/images/"):
            self._serve_safe_file(self.server.image_dir, path[len("/images/"):])
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        path = urlparse(self.path).path

        if path == "/api/save":
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
                return

            body = self.rfile.read(length)
            try:
                data = json.loads(body.decode("utf-8"))
                if not isinstance(data, list):
                    raise ValueError("Expected a JSON array of pages")
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            formatted = json.dumps(data, ensure_ascii=False, indent=4)
            with self.server._io_lock:
                tmp_path = self.server.json_path.with_suffix(".json.tmp")
                tmp_path.write_text(formatted, encoding="utf-8")
                tmp_path.replace(self.server.json_path)

            self._send_json(HTTPStatus.OK, {"status": "ok", "count": len(data)})
            return

        if path == "/api/stitch":
            output_txt = self.server.book_dir / "booktext.txt"
            with self.server._io_lock:
                stitch_json_file(self.server.json_path, output_txt)
            self._send_json(HTTPStatus.OK, {"status": "ok", "output": output_txt.name})
            return

        self.send_error(HTTPStatus.NOT_FOUND)


def create_review_server(
    book_dir: str | Path,
    image_dir: str | Path | None = None,
    json_file: str | Path | None = None,
    title: str | None = None,
    port: int = 8000,
) -> ReviewServer:
    """Create and configure a ReviewServer instance without starting the loop."""
    book_path = Path(book_dir)
    if not book_path.is_dir():
        raise NotADirectoryError(f"Book folder does not exist: {book_path}")

    img_path = Path(image_dir) if image_dir is not None else book_path
    if not img_path.is_dir():
        raise NotADirectoryError(f"Image folder does not exist: {img_path}")

    json_path = resolve_json_path(book_path, json_file)
    assets_dir = Path(__file__).parent / "ui_assets"
    if not assets_dir.is_dir():
        raise FileNotFoundError(f"UI assets directory not found: {assets_dir}")

    return ReviewServer(
        ("127.0.0.1", port),
        ReviewHandler,
        book_dir=book_path,
        image_dir=img_path,
        json_path=json_path,
        assets_dir=assets_dir,
        book_title=title or book_path.name,
    )


def serve_review(
    book_dir: str | Path,
    image_dir: str | Path | None = None,
    json_file: str | Path | None = None,
    title: str | None = None,
    port: int = 8000,
    open_browser: bool = True,
) -> None:
    """Start the local review server and open the proofreading UI in a browser."""
    server = create_review_server(
        book_dir=book_dir,
        image_dir=image_dir,
        json_file=json_file,
        title=title,
        port=port,
    )
    actual_port = server.server_address[1]
    url = f"http://127.0.0.1:{actual_port}/"

    print(f"Reviewing : {server.json_path}")
    print(f"Images    : {server.image_dir}")
    print(f"UI URL    : {url}")
    print("Press Ctrl+C to stop the server.")

    if open_browser:
        webbrowser.open(url)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping review server...")
    finally:
        server.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Launch the local proofreading UI for an OCR'd book folder."
    )
    parser.add_argument("book_folder", type=str, help="Path to the book output folder containing pages_cleaned.json or pages.json.")
    parser.add_argument("-i", "--images", type=str, default=None, help="Path to scanned images folder (defaults to book_folder).")
    parser.add_argument("-j", "--json", type=str, default=None, help="Specific JSON filename/path to edit (auto-detects by default).")
    parser.add_argument("-t", "--title", type=str, default=None, help="Browser tab title (defaults to folder name).")
    parser.add_argument("-p", "--port", type=int, default=8000, help="Local port to bind (default: 8000).")
    parser.add_argument("--no-browser", action="store_true", help="Do not automatically open the browser.")
    args = parser.parse_args()

    serve_review(
        book_dir=args.book_folder,
        image_dir=args.images,
        json_file=args.json,
        title=args.title,
        port=args.port,
        open_browser=not args.no_browser,
    )


if __name__ == "__main__":
    main()
