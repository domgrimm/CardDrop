"""Command line entry point: ``python3 -m carddrop``."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from . import __version__
from .app import App
from .config import Config, normalize_server


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="carddrop",
        description="Native PairDrop client for the CardputerZero",
    )
    parser.add_argument("--server", help="PairDrop server URL (default from config)")
    parser.add_argument("--name", help="Display name shown to other devices")
    parser.add_argument("--downloads", help="Folder for received files")
    parser.add_argument("--device", help="Framebuffer device (default: auto-detect)")
    parser.add_argument("--input", dest="input_path", help="evdev keyboard device")
    parser.add_argument("--simulate", action="store_true", help="Do not touch the framebuffer")
    parser.add_argument("--headless", action="store_true", help="No UI; useful for testing")
    parser.add_argument("--no-input", action="store_true", help="Do not open the keyboard")
    parser.add_argument("--screenshot", metavar="PATH", help="Render the home screen to a PNG and exit")
    parser.add_argument("--log-level", default="INFO", help="DEBUG, INFO, WARNING…")
    parser.add_argument("--version", action="version", version=f"CardDrop {__version__}")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    config = Config.load()
    if args.server:
        config.server = normalize_server(args.server)
    if args.name:
        config.display_name = args.name.strip()
    if args.downloads:
        config.download_dir = args.downloads
        config.downloads.mkdir(parents=True, exist_ok=True)

    if args.screenshot:
        app = App(
            config,
            device=args.device,
            simulate=True,
            no_input=True,
        )
        app.render_to(args.screenshot)
        print(args.screenshot)
        return 0

    app = App(
        config,
        device=args.device,
        simulate=args.simulate,
        headless=args.headless,
        no_input=args.no_input,
        input_path=args.input_path,
    )
    try:
        asyncio.run(app.run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
