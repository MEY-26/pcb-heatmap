# PCB Heatmap 0.4.0 — Linux support, themed UI rebuild, explicit terminal groups, faster repeat runs

> **Vibecoded by `deepseek-v4.1-flash:1017`** (DeepSeek Harness).
> Tested on **Fedora Linux 44** (KDE Plasma, Wayland) with **KiCad 10.0.8**.

Fork of [MEY-26/pcb-heatmap](https://github.com/MEY-26/pcb-heatmap) at `v0.3.4`.

## Summary

This branch makes the plugin a first-class Linux and Windows KiCad 10 plugin,
rebuilds the window so it follows the host KiCad PCB theme and the desktop accent
colour, makes grouped terminals explicit (one total, a visible per-pad split),
and removes most of the wait from repeated analyses of the same board.

The numerical model is unchanged. All solver changes are additive: extra
diagnostics, an optional copper-thickness override, and a warm start.

## Why

- `0.3.4` declared `platforms: ["windows"]`, wrote run folders through
  `%LOCALAPPDATA%`, and its window forced a light navy palette inside a dark
  KiCad session.
- Grouped terminals already worked, but the split rule was invisible (equal per
  copper cell), and the multi-pad flow was buried in a paragraph of hints.
- Vias, copper area, timings and CPU information were computed or available but
  never shown; the results text did not scroll with the pane.
- Interactive pan/zoom rebuilt ~2.4k paths and re-stroked them on every mouse
  event (~350 ms per frame, 3 fps).

## What changed

### Linux

- `metadata.json`: `platforms: ["windows", "linux"]`; install and runtime text
  describes distribution-provided or bundled KiCad Python.
- New `paths.py`: XDG config/state paths with Windows `%APPDATA%` /
  `%LOCALAPPDATA%` precedence, and writable fallbacks for the run folder
  (state directory → KiCad config → private temporary folder).
- `worker_python()` now accepts any interpreter that can import `pcbnew` and
  `numpy` (probe cached), instead of a hard-coded name whitelist.
- PCM gate accepts any non-empty subset of `{windows, linux}`; package tests and
  README/README.tr install instructions cover native and Flatpak KiCad.
- New Linux GUI job in CI (`python3-wxgtk4.0`, `xvfb`, `GSETTINGS_BACKEND=memory`).

### Interface

- One top bar, one action bar and a Board / Inputs / Model / Results / Report
  tool rail replace six stacked control bands.
- New `theme.py` reads the active KiCad PCB theme (`appearance.color_theme`,
  plus `colors/user.json` overrides) and the KDE accent colour, composes a
  dark/light palette, and repaints live. No KiCad window is restyled and no
  global appearance setting is touched.
- New `widgets.py` and `icons.py`: painted buttons, segmented controls, pills,
  tool rail, legend, message bar and code-drawn glyphs.
- Assignment: right-click a pad for *Set as source / load / heat*, an adaptive
  selection card (nothing / one pad / a group), Ctrl+click and Shift+drag
  marquee, pad role tinting, and a marker visibility toggle (pin, `M`, Layers).
- List: Delete/Backspace removes rows (confirming for four or more), inline
  value editing, Ctrl+Z / Ctrl+Shift+Z undo/redo.
- Results: rich summary plus a scrolling detail pane that wraps to the pane
  width, and a session run history.
- The Layers dialog is widened and no longer elides its labels.

### Terminals and model

- Explicit split rule per load group: *Equal per pad* (new default) or *By
  copper area* (the 0.3.4 rule). The assignment dialog previews the division and
  `Split…` changes the rule later.
- Per-layer copper foil thickness in µm, defaulting to the board stackup and
  saved with the scenario/case.
- Speed / precision presets (Fast 0.5 mm / Balanced 0.35 mm / Fine 0.25 mm) set
  mesh size and solver tolerance together; every model control has a tooltip.
- Results now state what was analysed: per-net draw and copper loss, copper
  area, via count and worst via current density, mesh cells, iterations,
  preconditioner, geometry/solver/output seconds and CPU cores.

### Performance

- Polygon sampling moved to `geometry.py` and vectorised with NumPy.
- Only the `(stackup)` subtree is parsed instead of the whole board file.
- Rasterised boards are cached (JSON + compressed NumPy), keyed by board hash,
  cell size, cell budget, plating and analysed nets, with size/age pruning.
- A persistent `worker.py serve` keeps the meshed board, thermal multilevel
  preconditioner and previous temperature/voltage as warm starts between runs.
- Pan/zoom paints every frame with the same path: the base (whole-board bitmap
  while supersampled, cached vector base when zoomed in) and the static top
  layer (outline, holes, via drills, pad outlines/numbers, references) are
  rendered into screen-resolution caches and copied 1:1 to the window; the map,
  role tints, selection, markers and chrome stay live. At high zoom, panning
  past the overscan margin scrolls the cached base and paints only the newly
  exposed strips. Releasing the mouse triggers no redraw. On Twin-GaN (1,068
  pads, 1,342 vias, 2,380 copper items, 2000×1200 window), paint cost dropped
  from 84 ms to 5.4–6.1 ms per frame at fit/2×/4×/8×/16×, reaching the test
  harness's 60 Hz cadence cap at every zoom (median 59.7–60.1 fps; fit
  11.9→60.1, 2× 26.5→59.7, 4× 50.9→60.1). Long drags across the cache margins
  stayed at 60 fps median (p90 17.6–18.2 ms); at 8× a few top-cache rebuild
  frames reached ~27–32 ms. Wheel zoom still rebuilds the caches on each tick
  (first frame at 2×/4× took ~70/130 ms in the probe).

Measured on a six-layer board with one analysed net (0.25 mm cells):

| Metric | Before | After |
| --- | --- | --- |
| First analysis in a session | ~17 s | ~17 s (unchanged) |
| Re-run after changing a load value | ~17 s | **~2.6 s** |
| Geometry phase on a cached re-run | 6.8 s | **0.4 s** |
| Gesture frame with a map shown | ~350 ms (six-layer) / 84 ms (Twin-GaN fit) | **2–8 ms**; **5.4–6.1 ms** on Twin-GaN (release frame identical) |

Solver-only multithreading was evaluated and not added: threaded NumPy scaled
1.4× at 16 threads on this hardware, and the matvec is gather + `bincount`.

## Screenshots

- [Temperature analysis in the KiCad `wDark` theme](docs/screenshots/ui-temperature.png)
- [Temperature map with markers hidden](docs/screenshots/board-temperature.png)
- [Current density zoomed around the 54 V / 90 A terminals](docs/screenshots/current-density.png)
- [Model panel: presets, per-layer copper, solver precision](docs/screenshots/ui-dark-model.png)
- [Results: nets, copper area, vias, cells, timings and history](docs/screenshots/ui-dark-results.png)

## Compatibility

- Windows behaviour is preserved (no `fcntl`, `CREATE_NO_WINDOW`, `%APPDATA%`).
- Scenarios saved by 0.3.4 keep the old area-weighted split; absent
  `copper_um` means the physical stackup is used.
- Existing calculation settings load unchanged; `solver_tolerance` defaults to
  1e-8 when absent.
- Read-only guarantee unchanged: no network, no PCB writes, worker isolated, SHA
  checks on every read and solve.

## Test environment

Everything below was run on **Fedora Linux 44** (KDE Plasma, Wayland session,
AMD Ryzen 9 5950X, 32 logical CPUs) with **KiCad 10.0.8**, Python 3.14.10,
wxPython 4.2.4/GTK3 and NumPy 2.4.6. The native suite used the distribution's
`pcbnew`; the plugin was installed and exercised inside the Flatpak KiCad build.

## Testing

```
python ci/run_tests.py portable   # 146 tests
python ci/run_tests.py gui        # 72 tests (requires wxPython + display)
python ci/run_tests.py native     # 34 tests (requires pcbnew)
python ci/run_tests.py package    # 8 tests
python build_pcm.py               # deterministic PCM archive
python tools/canvas_smoke.py      # canvas/overlay smoke
python tools/bench_canvas_gestures.py --layout layout.json  # gesture frames
```

260 tests pass locally. New coverage: theme/KDE/theme-JSON parsing, colormap
parity with 0.3.4, geometry parity against brute force, raster cache
round-trip/corruption/pruning, copper override physics, warm-start equivalence
and invalidation, terminal split conservation, adaptive card, Delete/undo/inline
edit, presets, the marker toggle, and canvas visual regressions covering live
top-layer content, screen-cached base/top layers, vector-sharp high-zoom pans,
overlay interpolation and a release that repaints nothing.

## Known limitations

- Flatpak/AppImage KiCad works only when its bundled interpreter can import
  `pcbnew` and `numpy`; the Board page reports the interpreter it found.
- The whole-board bitmap costs ~150 MB on a square 6144² board (Twin-GaN) while
  a map is shown. At 2000×1200 the base cache is ~17 MB, the top cache is
  6–91 MB depending on zoom (whole-board top cache ~91 MB at 4×), and the base
  scroll scratch adds ~17 MB at high zoom. Lower
  `board_view.WORLD_BITMAP_LIMIT` to 4096 for ~67 MB. The geometry path cache
  adds ~10 MB on a four-layer board and ~85 MB on a dense ten-layer board.
- Wheel zoom rebuilds the screen-resolution caches on every tick; the first
  frame at 2×/4× on Twin-GaN took ~70/130 ms (panning is unaffected). If a
  backend cannot composite a transparent cached top layer, the canvas falls
  back to drawing the top layer directly.
- At low zoom the base is the supersampled whole-board bitmap, so the
  board-only view (no heatmap) on very dense boards is slightly softer than a
  pure vector frame; zoomed-in frames and all map views are vector-sharp.
- The warm worker is killed on Cancel (next run starts cold) and holds tens of
  MB while the window is open.
- Per-net parallel solving is a documented follow-up, not included.
- macOS is untested.

## Checklist

- [x] Portable, GUI, native and package suites pass
- [x] Windows path preserved, Linux added to metadata and CI
- [x] No new runtime dependencies (`wx`, `numpy`, `pcbnew` only)
- [x] Read-only behaviour and worker isolation preserved
- [x] README, README.tr, release notes and PCM archive updated
- [x] Provenance and Fedora 44 test environment documented
