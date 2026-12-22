"""Benchmark the interactive board-canvas rendering paths.

Usage (needs wxPython and a display, like tools/canvas_smoke.py):

    GSETTINGS_BACKEND=memory .venv/bin/python tools/bench_canvas_gestures.py \
        --layout /path/to/layout.json [--size 1200x800] [--overlay-cell 0.25]
        [--json report.json]

No PCB is modified.  The heatmap grid is synthetic (random values across the
board bounds) and only exercises the rendering/overlay path, not the solver.

Every frame is painted by the same path (there is no separate gesture preview
or release redraw).  The base is the whole-board bitmap while it is
supersampled (fit / low zoom), and the cached vector base when zoomed in; both
are rendered into a screen-resolution cache and copied 1:1 to the target DC.
The static top layer is cached too (whole-board at fit/low zoom, viewport plus
overscan when zoomed in); markers, selection, role tints and chrome stay live.
Panning past the overscan margin scrolls the base cache and re-renders only the
newly exposed strips.
Scenarios:
  static  world-bitmap build, geometry-path cache build, fit/16x frame costs
  pan     250 Hz pan at 16x in the real main loop with the heatmap overlay, a
          mid-drag pause and release: frame cost/gaps, base cache rebuilds and
          scrolls, release parity and first post-release frame cost
  zoom    60 Hz wheel zoom from fit past the vector threshold and back
          (rebuilds the screen-resolution caches per tick)
  wobble  one-pixel pan tracking of a known pad at 4x/8x/16x/64x zoom
  parity  fit/16x frames vs a directly drawn vector reference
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
BACKGROUND = np.array([0x15, 0x20, 0x2d], float)
PAUSE_TICKS = 8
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


def snapshot(bitmap):
    """Fresh RGB copy, avoiding wxGTK's stale selected-bitmap pixbuf cache."""
    copy = bitmap.GetSubBitmap(wx.Rect(0, 0, bitmap.GetWidth(), bitmap.GetHeight()))
    image = copy.ConvertToImage()
    data = np.frombuffer(bytes(image.GetData()), dtype=np.uint8)
    return data.reshape(bitmap.GetHeight(), bitmap.GetWidth(), 3).astype(int).copy()


def pad_centroid(rgb, near=None, radius=40):
    """Centroid of the fixture pad's fill colour, optionally near a point."""
    mask = np.abs(rgb - PAD_RGB).sum(axis=2) < 12
    if near is not None:
        height, width = mask.shape
        grid_y, grid_x = np.ogrid[:height, :width]
        mask &= (grid_x - near[0]) ** 2 + (grid_y - near[1]) ** 2 <= radius * radius
    ys, xs = np.nonzero(mask)
    return (float(xs.mean()), float(ys.mean())) if len(xs) else (None, None)


def frame_diff(a, b):
    diff = np.abs(a - b).sum(axis=2)
    return round(float((diff > 24).mean() * 100), 2)


def measure_render(canvas, width, height):
    canvas.fit_board()
    world_start = time.perf_counter()
    canvas._invalidate_world()
    world = canvas._ensure_world_bitmap()
    result = {'world_build_ms': round((time.perf_counter() - world_start) * 1000, 1),
              'world_size': list(world.GetSize()) if world is not None else None,
              'world_scale': round(canvas._world_scale(), 2),
              'fit_scale': round(canvas.scale, 2)}
    cache_start = time.perf_counter()
    canvas._path_cache = None
    canvas._paths_usable = None
    paths = canvas._draw_cache()
    result['path_cache_build_ms'] = round((time.perf_counter() - cache_start) * 1000, 1)
    result['cached_paths'] = paths is not None

    bitmap = wx.Bitmap(width, height, 32)
    dc = wx.MemoryDC(bitmap)

    def render():
        dc.SetBackground(wx.Brush(board_view.BACKGROUND))
        dc.Clear()
        t = time.perf_counter()
        canvas._render_frame(dc, width, height)
        return (time.perf_counter() - t) * 1000

    # Fit zoom: whole-board bitmap base (cold build then warm).
    canvas.fit_board()
    canvas._invalidate_world()
    result['fit_frame_cold_ms'] = round(render(), 1)
    result['fit_frame_warm_ms'] = round(statistics.median([render() for _ in range(3)]), 1)

    # 16x zoom: cached vector base (cold cache then warm cache).
    xmin, ymin, xmax, ymax = canvas._board_bounds()
    scale = canvas.scale * 16
    canvas.scale = scale
    canvas.offset = [width / 2 - (xmin + xmax) / 2 * scale,
                     height / 2 - (ymin + ymax) / 2 * scale]
    canvas._cache_key = None
    canvas._bitmap = None
    result['vector_frame_cold_ms'] = round(render(), 1)
    result['vector_frame_warm_ms'] = round(statistics.median([render() for _ in range(3)]), 1)

    # Direct vector base and top cost at fit zoom, for reference.
    canvas.fit_board()
    base_times, top_times = [], []
    for _ in range(3):
        t = time.perf_counter()
        gc = wx.GraphicsContext.Create(dc)
        canvas._draw_base(gc, clip=canvas._view_clip(width, height))
        del gc
        base_times.append((time.perf_counter() - t) * 1000)
        t = time.perf_counter()
        gc = wx.GraphicsContext.Create(dc)
        canvas._draw_top(gc, clip=canvas._view_clip(width, height))
        del gc
        top_times.append((time.perf_counter() - t) * 1000)
    result['vector_base_fit_ms'] = round(statistics.median(base_times), 1)
    result['vector_top_fit_ms'] = round(statistics.median(top_times), 1)
    dc.SelectObject(wx.NullBitmap)

    print(f'world build: {result["world_build_ms"]}ms size={result["world_size"]} '
          f'({result["world_scale"]} px/mm at {result["fit_scale"]} fit)')
    print(f'path cache build: {result["path_cache_build_ms"]}ms; '
          f'fit frame cold/warm={result["fit_frame_cold_ms"]}/{result["fit_frame_warm_ms"]}ms; '
          f'16x vector frame cold/warm={result["vector_frame_cold_ms"]}/{result["vector_frame_warm_ms"]}ms')
    print(f'direct vector at fit: base={result["vector_base_fit_ms"]}ms top={result["vector_top_fit_ms"]}ms')
    return result


def run_wobble(canvas, width, height):
    """Pan a known pad one pixel per step and report tracking error (px)."""
    canvas.set_layout(fixture_layout())
    canvas._invalidate_world()
    canvas._ensure_world_bitmap()
    fit = canvas.scale
    rows = []
    for label, zoom in (('4x', 4.0), ('8x', 8.0), ('16x', 16.0), ('64x', 64.0)):
        scale = fit * zoom
        canvas.scale = scale
        canvas.offset = [width / 2 - 50.2 * scale, height / 2 - 40.2 * scale]
        canvas._cache_key = None
        canvas._bitmap = None
        bitmap = wx.Bitmap(width, height, 32)
        dc = wx.MemoryDC(bitmap)
        dc.SetBackground(wx.Brush(board_view.BACKGROUND))
        dc.Clear()
        t = time.perf_counter()
        canvas._render_frame(dc, width, height)  # build world or vector cache
        first_frame = (time.perf_counter() - t) * 1000
        mode = 'world' if canvas._world_is_sharp() else 'vector'
        errors = []
        for step in range(12):
            if step:
                canvas.offset[0] -= 1
            dc.SetBackground(wx.Brush(board_view.BACKGROUND))
            dc.Clear()
            canvas._render_frame(dc, width, height)
            dc.SelectObject(wx.NullBitmap)
            ix, iy = canvas.world_to_screen(50.2, 40.2)
            cx, _ = pad_centroid(snapshot(bitmap), (ix, iy))
            dc.SelectObject(bitmap)
            errors.append(cx - ix)
        p2p = max(errors) - min(errors)
        rows.append({'zoom': label, 'mode': mode, 'first_frame_ms': round(first_frame, 1),
                     'wobble_p2p_px': round(p2p, 2),
                     'max_abs_err_px': round(max(abs(e) for e in errors), 2)})
        print(f'  pan tracking {label:3s} ({mode:6s}): wobble p2p={p2p:.2f}px '
              f'max|err|={max(abs(e) for e in errors):.2f}px first_frame={first_frame:.1f}ms')
        dc.SelectObject(wx.NullBitmap)
    canvas.set_layout(None)
    return rows


def report_paints(label, paints, release=None, pause=None, last_motion=None, rebuilds=None):
    world = [p[1] for p in paints if p[2] == 'world']
    vector = [p[1] for p in paints if p[2] == 'vector']
    all_ms = [p[1] for p in paints]
    gaps = [(paints[i][0] - paints[i - 1][0]) * 1000 for i in range(1, len(paints))]
    summary = {
        'frames': len(paints),
        'world_frames': len(world),
        'vector_frames': len(vector),
        'median_ms': round(statistics.median(all_ms), 2) if all_ms else None,
        'max_ms': round(max(all_ms), 2) if all_ms else None,
        'world_median_ms': round(statistics.median(world), 2) if world else None,
        'vector_median_ms': round(statistics.median(vector), 2) if vector else None,
        'gap_median_ms': round(statistics.median(gaps), 1) if gaps else None,
        'gap_max_ms': round(max(gaps), 1) if gaps else None,
    }
    if rebuilds is not None:
        summary['vector_cache_rebuilds'] = rebuilds
    if pause is not None:
        summary['pause_wall_ms'] = round(pause * 1000, 1)
    if last_motion is not None:
        summary['paint_after_last_motion_ms'] = (
            round((paints[-1][0] - last_motion) * 1000, 1) if paints else None)
    if release is not None:
        after = [p for p in paints if p[0] >= release]
        summary['release_paints'] = len(after)
        summary['first_post_release_ms'] = round(after[0][1], 1) if after else None
    print(f'{label}: frames={summary["frames"]} world={summary["world_frames"]} '
          f'vector={summary["vector_frames"]} med={summary["median_ms"]}ms '
          f'max={summary["max_ms"]}ms gap_med={summary["gap_median_ms"]}ms '
          f'gap_max={summary["gap_max_ms"]}ms'
          + (f' rebuilds={rebuilds}' if rebuilds is not None else '')
          + (f' pause={summary["pause_wall_ms"]}ms' if pause is not None else '')
          + (f' paint_after_last_motion={summary["paint_after_last_motion_ms"]}ms'
             if last_motion is not None else '')
          + (f' post_release_paints={summary["release_paints"]}'
             if release is not None else ''))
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
    rebuilds = [0]
    original_rebuild = BoardCanvas._render_base_cache

    def timed_rebuild(self, *args, **kwargs):
        rebuilds[0] += 1
        return original_rebuild(self, *args, **kwargs)

    BoardCanvas._render_base_cache = timed_rebuild
    frame = wx.Frame(None, size=(width, height))
    canvas = BoardCanvas(frame)
    canvas.SetSize((width, height))
    sizer = wx.BoxSizer(wx.VERTICAL)
    sizer.Add(canvas, 1, wx.EXPAND)
    frame.SetSizer(sizer)
    frame.Layout()

    # Frames are rendered explicitly into an off-screen bitmap.  Relying on
    # EVT_PAINT from a mapped window made the benchmark environment-dependent
    # (an obscured/unmapped window can skip paint events entirely), while the
    # real main loop still drives the timers and measures frame gaps.
    bench_bitmap = wx.Bitmap(width, height, 32)
    bench_dc = wx.MemoryDC(bench_bitmap)

    def timed_frame():
        bench_dc.SetBackground(wx.Brush(board_view.BACKGROUND))
        bench_dc.Clear()
        start = time.perf_counter()
        canvas._render_frame(bench_dc, width, height)
        elapsed = (time.perf_counter() - start) * 1000
        mode = 'world' if (canvas.layout and canvas._world_is_sharp()) else 'vector'
        paints.append((time.perf_counter(), elapsed, mode))
        return elapsed

    results = {}
    state = {}

    def finish():
        bench_dc.SelectObject(wx.NullBitmap)
        frame.Destroy()
        app.ExitMainLoop()

    def grab():
        bench_dc.SetBackground(wx.Brush(board_view.BACKGROUND))
        bench_dc.Clear()
        canvas._render_frame(bench_dc, width, height)
        bench_dc.SelectObject(wx.NullBitmap)
        rgb = snapshot(bench_bitmap)
        bench_dc.SelectObject(bench_bitmap)
        return rgb

    def run_pan(next_action):
        def begin():
            paints.clear()
            rebuilds[0] = 0
            canvas._drag = (300, 400)
            canvas._pan_origin = (300, 400)
            canvas._pan_moved = False
            state.update(n=0, total=45, last_event=time.perf_counter(),
                         pause_start=None, pause_wall=None)
            state['timer'] = wx.Timer(frame)
            frame.Bind(wx.EVT_TIMER, tick, state['timer'])
            state['timer'].Start(8)  # 125 Hz input x two events = 250 Hz

        def tick(event):
            i = state['n']
            if i >= state['total']:
                state['timer'].Stop()
                state['timer'] = None
                last = state['last_event']
                before = grab()
                canvas._drag = None
                canvas._pan_moved = True
                release = time.perf_counter()
                canvas._pan_end(Motion((0, 0)))
                after = grab()
                wx.CallLater(150, lambda: done(release, last, before, after))
                return
            for k in range(2):
                pos = (300 + (i * 2 + k) * 3, 400 + (i * 2 + k))
                canvas._motion(Motion(pos))
                state['last_event'] = time.perf_counter()
            timed_frame()
            state['n'] = i + 1
            if i == PAUSE_TICKS and state['pause_start'] is None:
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

        def done(release, last, before, after):
            results['pan'] = report_paints(
                'pan 16x', paints, release=release, pause=state.get('pause_wall'),
                last_motion=last, rebuilds=rebuilds[0])
            results['pan']['release_frame_changed_pct'] = frame_diff(before, after)
            wx.CallLater(150, next_action)

        wx.CallLater(250, begin)

    def run_zoom(next_action):
        def begin():
            paints.clear()
            rebuilds[0] = 0
            canvas.fit_board()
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
                wx.CallLater(300, lambda: done(last))
                return
            # 20 ticks in (past the vector threshold), then 20 ticks out.
            factor = 1.12 if i < 20 else 1 / 1.12
            canvas.zoom_at(600 + (i % 5) * 8, 400 + (i % 3) * 4, factor)
            state['last_event'] = time.perf_counter()
            timed_frame()
            state['n'] = i + 1

        def done(last):
            results['zoom'] = report_paints('wheel zoom 60Hz', paints, last_motion=last,
                                            rebuilds=rebuilds[0])
            wx.CallLater(100, next_action)

        wx.CallLater(50, begin)

    def run_wobble_and_finish():
        canvas._drag = None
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
        results['static'] = measure_render(canvas, width, height)
        # Enter vector mode for the pan scenario, centred on the board.
        xmin, ymin, xmax, ymax = canvas._board_bounds()
        scale = canvas.scale * 16
        canvas.scale = scale
        canvas.offset = [width / 2 - (xmin + xmax) / 2 * scale,
                         height / 2 - (ymin + ymax) / 2 * scale]
        canvas._cache_key = None
        canvas._bitmap = None
        canvas._ensure_world_bitmap()
        wx.CallLater(300, lambda: run_pan(lambda: run_zoom(run_wobble_and_finish)))

    wx.CallLater(50, setup)
    app.MainLoop()


if __name__ == '__main__':
    main()
