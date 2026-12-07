import argparse
import threading
import time
import webbrowser
from contextlib import suppress

import uvicorn

from app.core.config import settings


def open_when_ready(server: uvicorn.Server, url: str) -> None:
    deadline = time.monotonic() + 20
    while not server.started and not server.should_exit and time.monotonic() < deadline:
        time.sleep(0.1)
    if server.started:
        webbrowser.open(url)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run PerfectInterview on this computer.")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the web page automatically.")
    args = parser.parse_args()

    host, port = "127.0.0.1", settings.app_port
    url = f"http://{host}:{port}/web/"
    config = uvicorn.Config("app.main:app", host=host, port=port, timeout_graceful_shutdown=5)
    server = uvicorn.Server(config)
    print(f"PerfectInterview: {url}", flush=True)
    if not args.no_browser:
        threading.Thread(target=open_when_ready, args=(server, url), daemon=True).start()
    with suppress(KeyboardInterrupt):
        server.run()


if __name__ == "__main__":
    main()
