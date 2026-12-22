"""Run the workbench: python -m rdf_workbench [PROJECT_DIR] [--port 8765]

The server binds to 127.0.0.1 only.
"""
import argparse
import webbrowser

import uvicorn

from .app import create_app

HOST = "127.0.0.1"  # never bind to other interfaces


def main() -> None:
    ap = argparse.ArgumentParser(prog="rdf_workbench")
    ap.add_argument("project", nargs="?", help="project folder (containing project.toml)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    app = create_app(args.project)
    url = f"http://{HOST}:{args.port}/"
    print(f"RDF Workbench on {url}")
    if not args.no_browser:
        webbrowser.open(url)
    uvicorn.run(app, host=HOST, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
