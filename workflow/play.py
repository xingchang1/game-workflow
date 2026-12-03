"""Play the Godot Web export in the current folder on localhost."""
import argparse
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4
import webbrowser

WEB_FILES = ("index.html", "index.js", "index.wasm", "index.pck")


class PreviewHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_head(self):
        path = urlsplit(self.path).path
        prefix = self.server.game_prefix
        if path in ("/", "/index.html"):
            self.send_response(HTTPStatus.TEMPORARY_REDIRECT)
            self.send_header("Location", prefix + "index.html")
            self.end_headers()
            return None
        if not path.startswith(prefix):
            self.send_error(HTTPStatus.NOT_FOUND)
            return None
        self.path = "/" + self.path.removeprefix(prefix)
        del self.headers["If-Modified-Since"]
        del self.headers["If-None-Match"]
        return super().send_head()


def preview_server(web, port):
    server = ThreadingHTTPServer(("127.0.0.1", port), partial(PreviewHandler, directory=str(web)))
    server.game_prefix = f"/play/{uuid4().hex}/"
    return server


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--port", type=int, default=8000)
    cli.add_argument("--no-open", action="store_true")
    args = cli.parse_args(argv)
    here = Path.cwd()
    web = here / "web" if (here / "web/index.html").is_file() else here
    if not all((web / file).is_file() for file in WEB_FILES):
        cli.error("请在已导出的 Web 目录或它的交付根目录启动")
    try:
        with preview_server(web, args.port) as server:
            url = f"http://127.0.0.1:{server.server_port}/"
            print(f"本机试玩 {url}\n导出目录 {web}\n按 Ctrl+C 停止试玩服务", flush=True)
            if not args.no_open:
                webbrowser.open(url)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except OSError as error:
        cli.error(f"无法启动端口 {args.port}。切换游戏前请停止上一局的试玩服务。{error}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
