"""
Neds SDR Control App Entry Point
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

try:
    # Preferred when running as package, e.g. from repo root: python -m neds_sdr
    from neds_sdr.core.config_manager import ConfigManager
    from neds_sdr.core.device_manager import DeviceManager
    from neds_sdr.core.event_bus import EventBus
    from neds_sdr.ui.app import UIController
except ModuleNotFoundError:
    # Fallback when launched inside the neds_sdr directory.
    from core.config_manager import ConfigManager
    from core.device_manager import DeviceManager
    from core.event_bus import EventBus
    from ui.app import UIController


async def main():
    # Logging setup
    logging.basicConfig(level=logging.INFO)
    log = logging.getLogger("Main")

    # Start Qt Application first
    app = QtWidgets.QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(True)
    qloop = QEventLoop(app)
    asyncio.set_event_loop(qloop)

    # Backend core
    event_bus = EventBus()
    config = ConfigManager()
    device_manager = DeviceManager(config, event_bus)

    ui = UIController(device_manager, config, event_bus)
    ui.show()

    log.info("Neds SDR Command Center launched. Entering main loop.")
    quit_event = asyncio.Event()
    app.aboutToQuit.connect(quit_event.set)
    await quit_event.wait()

    # Ensure process exits cleanly even if a background lib leaves non-critical tasks behind.
    pending = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)

    raise SystemExit(0)


if __name__ == "__main__":
    run(main())
