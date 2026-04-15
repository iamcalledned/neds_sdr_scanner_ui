# UI Professionalization Plan

## Purpose

This project evolved from two different tools:

1. a desktop app used to start, stop, and inspect scanner-related user services
2. a tuner-oriented UI used to control RTL dongles and channels

Those two concepts have now merged into a single tool.

The product direction going forward is:

> **Ned's SDR Command Center is an operator console that serves as both a tuner and a command center for the running scanner stack.**

That means the UI should no longer feel like two separate apps sharing code. It should feel like one intentional product with one mental model.

---

## Product identity

The UI should present itself as a single operator console with two responsibilities:

### 1. Radio control
- inspect dongles
- tune channels
- retune frequencies
- manage gains and source settings
- view signal activity
- manage scan workflows

### 2. System control
- inspect user services
- start, stop, and restart service components
- monitor logs
- inspect health signals such as Redis, MCP, GPU, and service reachability
- manage operational configuration relevant to the scanner pipeline

These are not separate products anymore.
They are two halves of the same operator experience.

---

## UX goal

The application should feel like a real command center:

- immediate system awareness
- clear device and service status
- low-friction tuning and operational actions
- visible health and failures
- consistent naming and layout
- minimal ambiguity about what is connected, active, scanning, muted, failing, or disconnected

---

## Current problems

### Split product identity
The current UI still shows its history:
- one path grew around SDR tuning
- another path grew around service management

This makes the experience feel merged rather than designed.

### Mixed responsibilities
Some runtime and operational responsibilities are spread across different entrypoints and views, which makes the overall system harder to reason about.

### Tab-first rather than workflow-first design
The current layout is tab oriented, but operator workflows are cross-cutting:
- a user tunes a dongle and also cares whether supporting services are healthy
- a user sees service trouble and also needs to understand radio impact

### Status is too distributed
Important state is spread across tables, logs, and backend assumptions. The UI needs stronger top-level situational awareness.

---

## Target UI model

The UI should be reorganized around a central command-center layout.

## Recommended primary layout

### A. Top status bar
A persistent summary strip that always shows:
- number of configured dongles
- number of connected dongles
- active channels
- current scan status
- recorder status
- transcriber status
- websocket status
- critical health warnings

This should be the first thing the operator sees.

### B. Main navigation
Recommended primary sections:

- **Overview**
- **Radios**
- **Channels**
- **Services**
- **Logs**
- **Settings**

This is cleaner than mixing domain nouns like dongles, sinks, and system without a clear hierarchy.

### C. Overview page
The Overview page should become the default landing page and show:

- system summary cards
- radio status summary
- service health summary
- recent activity feed
- active warnings/errors
- quick actions

This is the command center view.

### D. Radios page
The Radios page should focus on physical or attached receiver context:

- dongle name
- host/port
- device index
- connection state
- gain
- sample rate
- PPM correction
- AGC state
- active channel count
- current block center / frequency context
- quick connect/disconnect/restart actions

### E. Channels page
The Channels page should focus on logical channel workflows:

- active channels by dongle
- frequency
- squelch
- tone
- sink routing
- signal level
- scan participation
- add/remove/edit controls
- preset application

### F. Services page
The Services page should absorb the operational parts that currently live in the separate dashboard:

- scanner-mcp.service
- scanner-recorder.service
- scanner-transcriber.service
- scanner-websocket.service
- rtl_tcp services

Each service should show:
- active state
- substate
- PID
- last start time
- health summary
- quick actions

### G. Logs page
The Logs page should provide:
- service log selection
- radio activity feed
- warnings/errors filter
- follow mode
- copy/export convenience

### H. Settings page
The Settings page should include:
- persisted dongle config
- source settings
- model/transcriber settings
- future app preferences

---

## Immediate structural changes

These are the first changes recommended before any heavy visual redesign.

### 1. Establish a single primary entrypoint
The Qt UI should be treated as the main operator application.

The separate terminal dashboard should become one of the following:
- a secondary admin tool
- a feature source to be gradually folded into the Qt UI

The product should no longer appear to have two equal front doors.

### 2. Introduce an Overview tab/page
This is the highest-value UI change.

Without an Overview page, the operator has no unified command-center landing screen.
That makes the app feel like a toolkit instead of a product.

### 3. Rename tabs to reflect operator mental model
Recommended tab naming:
- Dongles -> Radios
- System -> Services
- Sinks -> Audio Routing or Audio
- Logs -> Logs
- Channels -> Channels

These names are more user-facing and less implementation-facing.

### 4. Add status badges and health indicators
The UI should use consistent visual indicators for:
- connected
- disconnected
- active
- inactive
- scanning
- degraded
- error
- warning

This should appear in tables and summary cards, not only in logs.

### 5. Move critical operational summary out of logs
An operator should not need to read log text to understand the current condition of the system.

Logs should explain.
The UI should summarize.

---

## Design language recommendations

The current dark scanner-console direction is good and should be preserved.
Professionalization does not require abandoning that identity.

Recommended style characteristics:
- dark command-center palette
- restrained accent colors
- consistent typography
- explicit grouping and spacing
- status chips/badges
- bordered panels with deliberate hierarchy
- high readability over novelty

Avoid:
- random control placement
- overuse of identical buttons
- crowded table-only layouts
- log-first design

---

## Operator workflow goals

The UI should support these workflows cleanly:

### Workflow 1: Start of day
- launch app
- see if all critical services are healthy
- see which radios are connected
- see whether channels are active
- resolve any warnings immediately

### Workflow 2: Tune and monitor
- pick a radio
- inspect active channels
- add or retune a channel
- confirm signal activity
- verify sink/audio behavior

### Workflow 3: Service failure response
- see service degradation in overview
- navigate to service details
- inspect logs
- restart service
- confirm recovery

### Workflow 4: Scan and discovery
- start scan range
- observe hits
- confirm active frequency
- promote interesting frequencies into saved presets

---

## Proposed phased implementation

## Phase 1: Identity and layout cleanup
- define Qt app as primary operator console
- add Overview tab
- rename tabs for product clarity
- add top status summary area
- add consistent status badge helpers

## Phase 2: Bring service control into the main app
- fold key dashboard capabilities into the Qt Services view
- provide health summaries in the main UI
- reduce dependence on the separate Textual tool for routine use

## Phase 3: Unify logs and activity
- centralize radio activity and service log viewing
- add filters and severity-aware views
- separate operational summary from raw logs

## Phase 4: Settings and persistence cleanup
- expose validated source and scanner settings cleanly
- improve configuration UX
- reduce ambiguity between live state and persisted state

---

## Definition of success

The UI will feel professional when:

- a new operator can understand what the application does within one minute
- the app feels like one product rather than two merged utilities
- radio control and service control live inside one coherent mental model
- important status is visible without reading logs
- common workflows are obvious and low-friction
- failures are surfaced clearly and recoverably

---

## Immediate next implementation target

The best first UI implementation target is:

> **Create an Overview tab that acts as the true command-center landing page.**

That single change will do more to professionalize the product feel than any color tweak or tab reshuffle.
