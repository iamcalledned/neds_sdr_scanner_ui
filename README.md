# Ned's SDR Command Center

A desktop control application for managing multi-dongle RTL-SDR scanner workflows, paired with an optional terminal dashboard for service monitoring and operational control.

This project is designed to manage and monitor a local SDR environment that uses `rtl_tcp`, per-dongle receivers, logical channels, sink routing, configuration persistence, and scanner-oriented operator workflows.

## What this project is

Ned's SDR Command Center is a Python-based operator console for a local SDR scanner stack. It provides:

- a **PyQt6 desktop UI** for dongles, channels, sinks, logs, and system controls
- a **Textual terminal dashboard** for systemd service control, health checks, and log monitoring
- runtime management for `rtl_tcp`-backed RTL-SDR dongles
- YAML-backed configuration for dongles and channel presets
- event-driven coordination between backend services and UI components

This repository is currently focused on the **desktop/operator control layer**, not the public-facing scanner website.

## Current architecture

The codebase is organized into a few main areas:

### Entry points

- `__main__.py`  
  Main application entry point. Launches the Qt desktop application.

- `neds_sdr.py`  
  Convenience launcher from the project root.

- `scanner_dashboard.py`  
  Textual-based terminal dashboard for service control and health monitoring.

### Core runtime

- `core/device_manager.py`  
  Discovers SDR devices, manages `rtl_tcp` services, attaches receivers, and handles runtime device actions.

- `core/receiver.py`  
  Manages one SDR receiver connection, source settings, active channels, scanning behavior, reconnect handling, and sample dispatch.

- `core/event_bus.py`  
  Lightweight internal pub/sub system used to coordinate UI and runtime updates.

- `core/config_manager.py`  
  Loads and saves YAML configuration for dongles and channels.

### UI

- `ui/app.py`  
  Main Qt window and tab controller.

- `ui/tabs/`  
  Operator-facing tab implementations for dongles, channels, sinks, logs, and system controls.

### Config

- `config/config.yaml`  
  Primary persisted runtime configuration.

## Main features

- Detect attached RTL-SDR devices
- Discover and manage `rtl_tcp` services on expected ports
- Attach logical receivers to running SDR TCP endpoints
- Configure gain and retune channels
- Manage channel presets and block tuning
- Monitor channel activity and signal updates
- Tail service logs from the operator interface
- Monitor Redis, MCP reachability, and GPU memory from the terminal dashboard
- Edit transcriber model settings from the terminal dashboard

## Project status

This project is functional and already useful as an internal operator tool, but it is still being actively professionalized.

Current priorities include:

- clearer architecture boundaries
- stronger configuration validation and persistence safety
- better separation between runtime logic and UI logic
- improved state management
- more polished operator workflows and visual design
- better packaging and documentation

## Requirements

At a minimum, this project expects a Linux environment with:

- Python 3.11+
- RTL-SDR tooling available on the system
- `rtl_tcp`
- `systemctl --user` support for managed services
- optional NVIDIA tooling for GPU health visibility in the terminal dashboard

Python dependencies currently used in the codebase include:

- `PyQt6`
- `qasync`
- `textual`
- `redis`
- `PyYAML`
- `numpy`
- `pyrtlsdr` (optional, when available)

Additional runtime dependencies may exist depending on the rest of the local scanner stack.

## Running the desktop UI

From the project root:

```bash
python -m neds_sdr
```

Or:

```bash
python neds_sdr.py
```

## Running the terminal dashboard

```bash
python scanner_dashboard.py
```

## Configuration

The application uses a YAML configuration file at:

```text
config/config.yaml
```

This file stores persisted dongle and channel settings. The configuration manager writes keys in a stable, human-readable order to keep the file maintainable.

## Intended use

This tool is intended for local scanner operations where the user needs to:

- manage multiple dongles
- inspect active SDR endpoints
- tune and retune channels
- route audio sinks
- inspect runtime health
- control supporting services used by the scanner/transcriber pipeline

## Notable design characteristics

- The desktop UI and terminal dashboard serve different operator needs.
- Runtime control is event-driven and centered around receiver lifecycle and channel activity.
- The code is structured for practical scanner operations first, with ongoing cleanup toward a more formal product architecture.

## Near-term roadmap

Planned improvements include:

1. formal README and docs expansion
2. stronger config validation and atomic writes
3. typed runtime state and cleaner event contracts
4. clearer separation between orchestration and UI layers
5. refined operator UX and packaging cleanup

## Disclaimer

This is an active working project. Some interfaces, module boundaries, and operational flows may change as the application is cleaned up and hardened.

## License

No license has been added yet.
If you plan to make the repository public for reuse, add an explicit license file so people know what they are allowed to do.
