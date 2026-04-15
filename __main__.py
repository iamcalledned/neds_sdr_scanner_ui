"""
__main__.py — Entry point for Neds SDR Control.
Launches the main UI directly.
"""

import sys
import asyncio
import logging
import warnings
from PyQt6 import QtWidgets
from qasync import QEventLoop, run

# Silence noisy upstream deprecation warning from pyrtlsdr/pkg_resources.
warnings.filterwarnings(
    "ignore",
    message=r".*pkg_resources is deprecated as an API.*",
    category=UserWarning,
)

from neds_sdr.core.event_bus import EventBus
from neds_sdr.core.device_manager import DeviceManager
from neds_sdr.core.config_manager import ConfigManager
from neds_sdr.ui.app import UIController


async def main():
    logging.basicConfig(level=logging.INFO)
    log = logging.getLogger("Main")

    app = QtWidgets.QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)
    loop = QEventLoop(app)
    asyncio.set_event_loop(loop)

    # --- Core Initialization ---
    event_bus = EventBus()
    config_manager = ConfigManager()

    device_manager = DeviceManager(config_manager, event_bus)

    # --- show main UI ---
    ui = UIController(device_manager, config_manager, event_bus)
    ui.show()
    log.info("Neds SDR Command Center launched and running.")

    quit_event = asyncio.Event()
    app.aboutToQuit.connect(quit_event.set)
    await quit_event.wait()

    pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)

    raise SystemExit(0)


if __name__ == "__main__":
    run(main())
