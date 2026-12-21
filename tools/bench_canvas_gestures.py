"""Benchmark the interactive board-canvas gesture paths.

Usage (needs wxPython and a display, like tools/canvas_smoke.py):

    GSETTINGS_BACKEND=memory .venv/bin/python tools/bench_canvas_gestures.py \
        --layout /path/to/layout.json [--size 1200x800] [--overlay-cell 0.25]
        [--json report.json]

No PCB is modified.  The heatmap grid is synthetic (random values across the
board bounds) and only exercises the rendering/overlay path, not the solver.
Scenarios:
  world   whole-board preview bitmap build time and size
  sharp   vector base + top layer cost at fit zoom
  pan     250 Hz pan in the real main loop with the heatmap overlay, a
          mid-drag pause and release: fast-frame cost, frame gaps, sharp-frame
          latency after release
  zoom    60 Hz wheel zoom in the real main loop with the heatmap overlay
  wobble  one-pixel pan tracking of a known pad at 4x/16x/64x zoom, using the
          crisp base cache ("near") and the whole-board preview ("far")
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

os.environ['PCB_HEATMAP_HEADLESS'] = '1'
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import wx  # noqa: E402

import pcb_heatmap.board_view as board_view  # noqa: E402
from pcb_heatmap.board_view import BoardCanvas  # noqa: E402

PAD_RGB = np.array([0xb6, 0xc5, 0xad], float)
PAUSE_TICKS = 10
PAUSE_SECONDS = 0.20


class Motion:
    def __init__(self, point):
        self.point = point

    def GetPosition(self):
        return self.point

    def ControlDown(self):
        return False

    def ShiftDown(self):
        return False

    def Skip(self):
        pass


def fixture_layout():
    def rect(x0, y0, x1, y1):
        return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]

    return {
        'bounds_mm': [0, 0, 100, 80],
        'outline': [[rect(0, 0, 100, 80)]],
        'holes': [], 'layers': [{'name': 'F.Cu'}],
        'pads': [{'identifier': 'p', 'label': 'P', 'reference': 'P', 'number': '1',
                  'net': 'N', 'x_mm': 50.2, 'y_mm': 40.2, 'layers': [0],
                  'polygons_by_layer': {'0': [[rect(50.0, 40.0, 50.4, 40.4)]]}}],
        'copper_by_layer': [[]], 'vias': [], 'footprints': [], 'drawings_by_layer': [],
    }


def synthetic_overlay(layout, cell):
    xmin, ymin, xmax, ymax = layout['bounds_mm']
    cols = max(1, int(np.ceil((xmax - xmin) / cell)))
    rows = max(1, int(np.ceil((ymax - ymin) / cell)))
    values = np.random.default_rng(0).random((rows, cols)) * 100
    return values, np.ones((rows, cols), bool), (xmin, ymin)


def pad_centroid(bitmap, width, height):
    """Centroid of the fixture pad's fill colour in an RGB bitmap."""
    image = bitmap.ConvertToImage()
    data = np.frombuffer(bytes(image.GetData()), dtype=np.uint8)
    rgb = data.reshape(height, width, 3).astype(float)
    ys, xs = np.nonzero(np.abs(rgb - PAD_RGB).sum(axis=2) < 12)
    return (float(xs.mean()), float(ys.mean())) if len(xs) else (None, None)


def measure_static(canvas, width, height):
    result = {}
    canvas.fit_board()
    canvas._fast_view = False
    canvas._cache_key = None
    canvas._bitmap = None
    bitmap = wx.Bitmap(width, height, 32)
    dc = wx.MemoryDC(bitmap)
    dc.SetBackground(wx.Brush(board_view.BACKGROUND))
    dc.Clear()
    t = time.perf_counter()
    canvas._render_frame(dc, width, height)  # base-cache miss: full vector render
    result['sharp_miss_ms'] = round((time.perf_counter() - t) * 1000, 1)
    times = []
    for _ in range(3):
        t = time.perf_counter()
        canvas._render_frame(dc, width, height)
        times.append((time.perf_counter() - t) * 1000)
    result['sharp_hit_ms'] = round(statistics.median(times), 1)
    base, top = [], []
    for _ in range(3):
        t = time.perf_counter()
        gc = wx.GraphicsContext.Create(dc)
        canvas._draw_base(gc)
        del gc
        base.append((time.perf_counter() - t) * 1000)
        t = time.perf_counter()
        gc = wx.GraphicsContext.Create(dc)
        canvas._draw_top(gc)
        del gc
        top.append((time.perf_counter() - t) * 1000)
    result['draw_base_ms'] = round(statistics.median(base), 1)
    result['draw_top_ms'] = round(statistics.median(top), 1)
    dc.SelectObject(wx.NullBitmap)
    t = time.perf_counter()
    canvas._invalidate_world()
    world = canvas._ensure_world_bitmap()
    result['world_build_ms'] = round((time.perf_counter() - t) * 1000, 1)
    result['world_size'] = list(world.GetSize()) if world is not None else None
    print(f'world build: {result["world_build_ms"]}ms size={result["world_size"]}')
    print(f'sharp frame at fit: miss={result["sharp_miss_ms"]}ms '
          f'cache-hit={result["sharp_hit_ms"]}ms '
          f'(base {result["draw_base_ms"]}ms, top {result["draw_top_ms"]}ms)')
    return result


def run_wobble(canvas, width, height):
    """Pan a known pad one pixel per step and report tracking error (px)."""
    canvas.set_layout(fixture_layout())
    canvas._invalidate_world()
    canvas._ensure_world_bitmap()
    fit = canvas.scale
    world_scale = canvas._world_bitmap.GetWidth() / 103.0
    bitmap = wx.Bitmap(width, height, 32)
    dc = wx.MemoryDC(bitmap)
    rows = []
    for label, zoom in (('4x', 4.0), ('16x', 16.0), ('64x', 64.0)):
        scale = fit * zoom
        start_x, start_y = 600 - 50.2 * scale, 400 - 40.2 * scale
        canvas.scale, canvas.offset = scale, [start_x, start_y]
        canvas._fast_view = False
        canvas._cache_key = None
        canvas._bitmap = None
        dc.SetBackground(wx.Brush(board_view.BACKGROUND))
        dc.Clear()
        canvas._render_frame(dc, width, height)  # sharp frame -> overscan base cache
        canvas._fast_view = True
        for mode in ('near', 'far'):
            if mode == 'far':
                canvas.offset = [start_x - 300, start_y]  # outside the base cache
            errors = []
            for step in range(12):
                if step:
                    canvas.offset[0] -= 1
                dc.SetBackground(wx.Brush(board_view.BACKGROUND))
                dc.Clear()
                assert canvas._paint_fast(dc, width, height)
                dc.SelectObject(wx.NullBitmap)
                cx, _ = pad_centroid(bitmap, width, height)
                dc.SelectObject(bitmap)
                ix, _ = canvas.world_to_screen(50.2, 40.2)
                errors.append(cx - ix)
            p2p = max(errors) - min(errors)
            rows.append({'zoom': label, 'mode': mode, 'wobble_p2p_px': round(p2p, 2),
                         'max_abs_err_px': round(max(abs(e) for e in errors), 2)})
            print(f'  pan tracking {label:3s} {mode:4s}: wobble p2p={p2p:.2f}px '
                  f'max|err|={max(abs(e) for e in errors):.2f}px '
                  f'r={scale / world_scale:.2f}')
        canvas._fast_view = False
    dc.SelectObject(wx.NullBitmap)
    canvas.set_layout(None)
    return rows


def report_paints(label, paints, release=None, pause=None, last_motion=None):
    fast = [p[1] for p in paints if p[2]]
    sharp = [p for p in paints if not p[2]]
    gaps = [(paints[i][0] - paints[i - 1][0]) * 1000 for i in range(1, len(paints))]
    summary = {
        'fast_frames': len(fast),
        'fast_median_ms': round(statistics.median(fast), 2) if fast else None,
        'fast_max_ms': round(max(fast), 2) if fast else None,
        'gap_median_ms': round(statistics.median(gaps), 1) if gaps else None,
        'gap_max_ms': round(max(gaps), 1) if gaps else None,
        'sharp_frames': len(sharp),
        'sharp_durations_ms': [round(p[1], 1) for p in sharp],
    }
    if pause is not None:
        summary['pause_wall_ms'] = round(pause * 1000, 1)
    if last_motion is not None:
        after = [p for p in paints if p[0] >= last_motion and not p[2]]
        summary['sharp_after_last_motion_ms'] = (
            round((after[-1][0] - last_motion) * 1000, 1) if after else None)
    if release is not None:
        after = [p for p in paints if p[0] >= release and not p[2]]
        summary['sharp_after_release_ms'] = (
            round((after[-1][0] - release) * 1000, 1) if after else None)
    print(f'{label}: fast={summary["fast_frames"]} med={summary["fast_median_ms"]}ms '
          f'max={summary["fast_max_ms"]}ms gap_med={summary["gap_median_ms"]}ms '
          f'gap_max={summary["gap_max_ms"]}ms sharp={summary["sharp_frames"]} '
          f'{summary["sharp_durations_ms"]}ms'
          + (f' pause={summary["pause_wall_ms"]}ms' if pause is not None else '')
          + (f' sharp_after_release={summary["sharp_after_release_ms"]}ms'
             if release is not None else '')
          + (f' sharp_after_last_motion={summary["sharp_after_last_motion_ms"]}ms'
             if summary.get('sharp_after_last_motion_ms') is not None else ''))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--layout', required=True, help='layout JSON exported by worker.py layout')
    parser.add_argument('--size', default='1200x800')
    parser.add_argument('--overlay-cell', type=float, default=0.25,
                        help='synthetic heatmap cell size in mm (0 disables overlay)')
    parser.add_argument('--json', help='write measured numbers to this JSON file')
    args = parser.parse_args()
    width, height = (int(v) for v in args.size.lower().split('x'))
    layout = json.loads(Path(args.layout).read_text())
    print(f'layout: {args.layout} ({len(layout.get("pads", []))} pads, '
          f'{sum(len(layer) for layer in layout.get("copper_by_layer", []))} copper items, '
          f'{len(layout.get("vias", []))} vias)')

    app = wx.App(False)
    paints = []
    original_paint = BoardCanvas._paint

    def timed_paint(self, event):
        t = time.perf_counter()
        original_paint(self, event)
        paints.append((time.perf_counter(), (time.perf_counter() - t) * 1000, self._fast_view))

    # Patch before construction: EVT_PAINT binds the bound method in __init__.
    BoardCanvas._paint = timed_paint
    frame = wx.Frame(None, size=(width, height))
    canvas = BoardCanvas(frame)
    sizer = wx.BoxSizer(wx.VERTICAL)
    sizer.Add(canvas, 1, wx.EXPAND)
    frame.SetSizer(sizer)
    frame.Layout()
    frame.Show()

    results = {}
    state = {}

    def finish():
        frame.Destroy()
        app.ExitMainLoop()

    def run_pan(kind, next_action):
        def begin():
            paints.clear()
            canvas._drag = (400, 400)
            canvas._pan_origin = (400, 400)
            canvas._pan_moved = False
            state.update(kind=kind, n=0, total=(30 if kind == 'near' else 90),
                         last_event=time.perf_counter(), pause_start=None, pause_wall=None)
            state['timer'] = wx.Timer(frame)
            frame.Bind(wx.EVT_TIMER, tick, state['timer'])
            state['timer'].Start(8)  # 125 Hz input x two events = 250 Hz

        def tick(event):
            i = state['n']
            if i >= state['total']:
                state['timer'].Stop()
                state['timer'] = None
                last = state['last_event']
                canvas._drag = None
                canvas._pan_moved = True
                canvas._pan_end(Motion((0, 0)))
                release = time.perf_counter()
                wx.CallLater(900, lambda: done(release, last))
                return
            for k in range(2):
                pos = (400 + (i * 2 + k) * 2, 400 + (i * 2 + k))
                canvas._motion(Motion(pos))
                state['last_event'] = time.perf_counter()
            state['n'] = i + 1
            if kind == 'far' and i == PAUSE_TICKS and state['pause_start'] is None:
                state['timer'].Stop()
                state['timer'] = None
                state['pause_start'] = time.perf_counter()
                wx.CallLater(int(PAUSE_SECONDS * 1000), resume)

        def resume():
            state['pause_wall'] = time.perf_counter() - state['pause_start']
            state['pause_start'] = None
            state['timer'] = wx.Timer(frame)
            frame.Bind(wx.EVT_TIMER, tick, state['timer'])
            state['timer'].Start(8)

        def done(release, last):
            results[f'pan_{kind}'] = report_paints(
                f'pan {kind}', paints, release=release,
                pause=state.get('pause_wall'), last_motion=last)
            wx.CallLater(150, next_action)

        wx.CallLater(250 if kind == 'near' else 100, begin)

    def run_zoom(next_action):
        def start():
            canvas.fit_board()
            canvas._cache_key = None
            canvas.Refresh(False)
            wx.CallLater(500, begin)

        def begin():
            paints.clear()
            state.update(n=0, total=40, last_event=time.perf_counter())
            state['timer'] = wx.Timer(frame)
            frame.Bind(wx.EVT_TIMER, tick, state['timer'])
            state['timer'].Start(16)

        def tick(event):
            i = state['n']
            if i >= state['total']:
                state['timer'].Stop()
                state['timer'] = None
                last = state['last_event']
                wx.CallLater(1000, lambda: done(last))
                return
            canvas.zoom_at(600 + (i % 5) * 8, 400 + (i % 3) * 4,
                           1.12 if i % 3 else 1 / 1.12)
            state['last_event'] = time.perf_counter()
            state['n'] = i + 1

        def done(last):
            results['zoom'] = report_paints('wheel zoom 60Hz', paints, last_motion=last)
            wx.CallLater(100, next_action)

        wx.CallLater(50, start)

    def run_wobble_and_finish():
        results['wobble'] = run_wobble(canvas, width, height)
        if args.json:
            Path(args.json).write_text(json.dumps(results, indent=2))
            print(f'wrote {args.json}')
        wx.CallLater(50, finish)

    def setup():
        canvas.set_layout(layout)
        if args.overlay_cell > 0:
            values, valid, origin = synthetic_overlay(layout, args.overlay_cell)
            canvas.set_overlay(values, valid, '\u00b0C', origin, args.overlay_cell,
                               scale=(0, 100), opacity=.68)
        canvas.fit_board()
        canvas._ensure_world_bitmap()
        results['sharp'] = measure_static(canvas, width, height)
        # Let the scheduled world prebuild and the first sharp frame finish.
        wx.CallLater(900, lambda: run_pan(
            'near', lambda: run_pan('far', lambda: run_zoom(run_wobble_and_finish))))

    wx.CallLater(50, setup)
    app.MainLoop()


if __name__ == '__main__':
    main()
