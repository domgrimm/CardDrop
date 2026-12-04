"""Command line entry point: ``python3 -m carddrop``."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path
from typing import Optional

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


def _log_file() -> Optional[Path]:
    """Keep the last run's log where it can be read back.

    Started from the launcher there is no terminal to watch, so this is the
    only way to find out afterwards which keyboard the app opened or what the
    shell said.  One run, one file, overwritten each time.
    """
    cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "carddrop"
    try:
        cache.mkdir(parents=True, exist_ok=True)
        return cache / "last-run.log"
    except OSError:
        return None


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    path = _log_file()
    if path is not None:
        try:
            handlers.append(logging.FileHandler(path, mode="w"))
        except OSError:
            pass
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )
    log = logging.getLogger("carddrop")
    log.info("CardDrop %s starting", __version__)
    for key in (
        "GH0ST_SHELL_FD",
        "APPLAUNCH_LINUX_KEYBOARD_DEVICE",
        "LV_LINUX_KEYBOARD_DEVICE",
        "APPLAUNCH_LINUX_FBDEV_DEVICE",
    ):
        log.info("env %s=%s", key, os.environ.get(key, "<unset>"))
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
