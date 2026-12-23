"""Entry point for the Linux Server Desktop Widget."""

from __future__ import annotations

import argparse
import ctypes
import os
import tkinter as tk

from config import WidgetConfig
from widget import ServerWidgetApp


def _enable_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Widget bureau de monitoring serveur Linux via SSH")
    parser.add_argument("--demo", action="store_true", help="Lancer en mode démonstration (données simulées)")
    args = parser.parse_args()

    _enable_dpi_awareness()

    config = WidgetConfig.load()
    if args.demo:
        config.demo_mode = True
    elif not config.is_configured:
        # First launch without config: open in demo mode so the user immediately sees the widget
        config.demo_mode = True

    root = tk.Tk()
    app = ServerWidgetApp(root, config)

    # If unconfigured, gently prompt settings on first click or right-click (widget stays usable in demo mode)
    _ = app
    root.mainloop()


if __name__ == "__main__":
    main()
