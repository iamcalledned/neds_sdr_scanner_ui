"""
app.py

Main window and controller for Ned's SDR Control UI.

This module defines UIController, the top-level Qt window that
coordinates the various control tabs (dongles, channels, sinks, logs, system).
It wires up the backend event bus to the UI and provides helper methods
used by the tabs.
"""

from __future__ import annotations
import asyncio
from typing import Optional, Any
from PyQt6 import QtWidgets, QtGui, QtCore

# Import tab implementations
from .tabs.tcp_tab import TcpTab
from .tabs.sdr_tab import SdrTab
from .tabs.sink_tab import SinkTab
from .tabs.log_tab import LogTab
from .tabs.system_tab import SystemTab

class UIController(QtWidgets.QMainWindow):
    """Top‑level application window.

    UIController constructs the main tabbed interface,
    exposes references to each tab, and subscribes to backend events.
    """

    def __init__(self, device_manager, config_manager: Optional[Any], event_bus,
                 parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self.device_manager = device_manager
        self.config_manager = config_manager
        self.event_bus = event_bus

        self.setWindowTitle("Ned's SDR Command Center")
        self.resize(1024, 768)
        self._apply_theme()

        # Central tab widget
        self.tabs = QtWidgets.QTabWidget()
        self.setCentralWidget(self.tabs)

        # Instantiate tabs, passing self so tabs can access device_manager, log_tab, etc.
        self.tcp_tab = TcpTab(self)
        self.sdr_tab = SdrTab(self)
        self.sink_tab = SinkTab(self)
        self.log_tab = LogTab(self)
        self.system_tab = SystemTab(self)

        # Add tabs
        self.tabs.addTab(self.tcp_tab, "Dongles")
        self.tabs.addTab(self.sdr_tab, "Channels")
        self.tabs.addTab(self.sink_tab, "Sinks")
        self.tabs.addTab(self.log_tab, "Logs")
        self.tabs.addTab(self.system_tab, "System")

        # Subscribe to backend events
        if self.event_bus is not None:
            # When receivers are created or connected, refresh dongle/channel tables
            self.event_bus.subscribe("receiver_created",
                                     lambda data: self._refresh())
            self.event_bus.subscribe("receiver_connected",
                                     lambda data: self._refresh())
            self.event_bus.subscribe("channel_added",
                                     lambda data: self.sdr_tab.refresh_table())
            self.event_bus.subscribe("channel_removed",
                                     lambda data: self.sdr_tab.refresh_table())
            # When channel presets change or signal-power updates come in, update SdrTab
            self.event_bus.subscribe("channel_presets_updated",
                                     lambda data: self.sdr_tab.refresh_table())
            self.event_bus.subscribe("channel_activity",
                                     lambda data: self.sdr_tab.append_activity_event(data or {}))
            self.event_bus.subscribe("signal_update", self.sdr_tab.update_signal)
            # Keep backward compatibility in case another module emits this event name.
            self.event_bus.subscribe("signal_power", self.sdr_tab.update_signal)

    def _apply_theme(self):
        """Apply a high-contrast scanner-console theme."""
        self.setStyleSheet(
            """
            QMainWindow { background: #0a1118; color: #d7e6f5; }
            QWidget { background: #0a1118; color: #d7e6f5; font-family: 'JetBrains Mono', 'DejaVu Sans Mono', monospace; }
            QTabWidget::pane { border: 1px solid #1f3247; top: -1px; background: #0b141d; }
            QTabBar::tab {
                background: #111d29;
                color: #a9c0d6;
                border: 1px solid #1f3247;
                border-bottom: none;
                padding: 8px 14px;
                margin-right: 2px;
            }
            QTabBar::tab:selected {
                background: #17324a;
                color: #e7f3ff;
            }
            QHeaderView::section {
                background: #102233;
                color: #c7dbef;
                border: 1px solid #1f3247;
                padding: 4px;
                font-weight: 600;
            }
            QTableWidget {
                background: #0d1822;
                gridline-color: #1c2f42;
                border: 1px solid #1f3247;
                alternate-background-color: #0f1d29;
            }
            QTableWidget::item:selected { background: #214769; }
            QPushButton {
                background: #174463;
                border: 1px solid #2a5e85;
                color: #e8f4ff;
                padding: 5px 10px;
                border-radius: 4px;
            }
            QPushButton:hover { background: #1d5379; }
            QPushButton:pressed { background: #12374f; }
            QLineEdit, QPlainTextEdit, QComboBox, QDoubleSpinBox, QSpinBox {
                background: #0f1b26;
                border: 1px solid #2a4054;
                color: #d7e6f5;
                selection-background-color: #2d688f;
            }
            QSlider::groove:horizontal {
                height: 6px;
                background: #1e2e3e;
                border-radius: 3px;
            }
            QSlider::handle:horizontal {
                background: #6ec6ff;
                border: 1px solid #2b83bf;
                width: 12px;
                margin: -4px 0;
                border-radius: 6px;
            }
            """
        )

    def _refresh(self):
        """Refresh UI when receivers appear or connect."""
        self.tcp_tab.refresh_table()
        self.sdr_tab.refresh_table()

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        """Gracefully shut down the backend when the window closes."""
        if hasattr(self.device_manager, "shutdown"):
            try:
                loop = asyncio.get_event_loop()
                loop.create_task(self.device_manager.shutdown())
            except RuntimeError:
                # No running loop; run shutdown synchronously
                asyncio.run(self.device_manager.shutdown())
        super().closeEvent(event)

__all__ = ["UIController"]
