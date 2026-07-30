from __future__ import annotations

import argparse

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(prog="feedguard")
    parser.add_argument("command", choices=["serve"])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8000, type=int)
    args = parser.parse_args()
    if args.command == "serve":
        uvicorn.run("feedguard.api.app:app", host=args.host, port=args.port, workers=1)


if __name__ == "__main__":
    main()
