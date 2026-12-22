from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

os.environ.setdefault('PCB_HEATMAP_HEADLESS', '1')
os.environ.setdefault('GSETTINGS_BACKEND', 'memory')
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import numpy as np  # noqa: E402
import wx  # noqa: E402

from pcb_heatmap import board_view as bv  # noqa: E402
from pcb_heatmap.board_view import BoardCanvas  # noqa: E402

# ---------------------------------------------------------------------------
# Fixture and small helpers (helpers are the bits worth adding to the test
# module next to render_fixture/RenderMotion).
# ---------------------------------------------------------------------------
def render_top_fixture():
    """Small board with markers, a selected/tinted pad, references, pad numbers."""
    def rect(x0, y0, x1, y1):
        return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]

    return {
        'bounds_mm': [0, 0, 100, 80],
        'outline': [[rect(0, 0, 100, 80)]],
        'holes': [],
        'layers': [{'name': 'F.Cu'}],
        'pads': [
            {'identifier': 'p1', 'label': 'P1', 'reference': 'U1', 'number': '1',
             'net': 'N', 'x_mm': 50.2, 'y_mm': 40.2, 'layers': [0],
             'polygons_by_layer': {'0': [[rect(49.4, 39.4, 51.0, 41.0)]]}},
            {'identifier': 'p2', 'label': 'P2', 'reference': 'U1', 'number': '2',
             'net': 'N', 'x_mm': 46.5, 'y_mm': 40.2, 'layers': [0],
             'polygons_by_layer': {'0': [[rect(46.1, 39.8, 46.9, 40.6)]]}},
            {'identifier': 'p3', 'label': 'P3', 'reference': 'R1', 'number': '3',
             'net': 'N', 'x_mm': 43.0, 'y_mm': 40.2, 'layers': [0],
             'polygons_by_layer': {'0': [[rect(42.6, 39.8, 43.4, 40.6)]]}},
            {'identifier': 'p4', 'label': 'P4', 'reference': 'U1', 'number': '4',
             'net': 'N', 'x_mm': 57.5, 'y_mm': 40.2, 'layers': [0],
             'polygons_by_layer': {'0': [[rect(57.1, 39.8, 57.9, 40.6)]]}},
        ],
        'copper_by_layer': [[]],
        'vias': [],
        'footprints': [
            {'reference': 'U1', 'value': 'X', 'x_mm': 50.2, 'y_mm': 41.5,
             'angle_deg': 0.0, 'layer_index': 0, 'box_mm': [44.0, 35.0, 60.0, 44.0]},
            {'reference': 'R1', 'value': 'Y', 'x_mm': 43.0, 'y_mm': 38.8,
             'angle_deg': 0.0, 'layer_index': 0, 'box_mm': [42.0, 37.0, 44.0, 42.0]},
        ],
        'drawings_by_layer': [],
    }


MARKERS = [
    dict(id='m1', kind='source', pad_ids=['p1'], label='5 V'),
    dict(id='m2', kind='load', pad_ids=['p2'], label='2 A'),
    dict(id='m3', kind='heat', pad_ids=['p3'], label='1.2 W'),
]


def hex_rgb(value):
    value = str(value).lstrip('#')
    return np.array([int(value[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.int16)


def rgb_of(bitmap):
    image = bitmap.ConvertToImage()
    return np.frombuffer(bytes(image.GetData()), dtype=np.uint8).reshape(
        image.GetHeight(), image.GetWidth(), 3).astype(np.int16)


def clip_box(box, width, height):
    x0, y0, x1, y1 = box
    return max(0, int(np.floor(x0))), max(0, int(np.floor(y0))), \
        min(width, int(np.ceil(x1))), min(height, int(np.ceil(y1)))


def colour_pixels(rgb, target, box, tol=30):
    height, width = rgb.shape[:2]
    x0, y0, x1, y1 = clip_box(box, width, height)
    if x1 <= x0 or y1 <= y0:
        return 0
    return int((np.abs(rgb[y0:y1, x0:x1] - target).sum(axis=2) <= tol).sum())


def changed_pixels(a, b, box=None, threshold=24):
    height, width = a.shape[:2]
    if box is None:
        x0, y0, x1, y1 = 0, 0, width, height
    else:
        x0, y0, x1, y1 = clip_box(box, width, height)
    sub_a, sub_b = a[y0:y1, x0:x1], b[y0:y1, x0:x1]
    return int(((np.abs(sub_a - sub_b).sum(axis=2)) > threshold).sum())


def changed_pct(a, b, threshold=24):
    diff = np.abs(a - b).sum(axis=2) > threshold
    return 100.0 * float(diff.mean())


def laplacian_ratio(a, b):
    def energy(rgb):
        lum = rgb.astype(np.float32) @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
        lap = np.abs(4.0 * lum[1:-1, 1:-1] - lum[:-2, 1:-1] - lum[2:, 1:-1] -
                     lum[1:-1, :-2] - lum[1:-1, 2:])
        return float(lap.mean())
    ref = energy(b)
    return energy(a) / ref if ref else 0.0


class RenderMotion:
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


class TracingGC:
    """Records overlay DrawBitmap interpolation quality."""
    def __init__(self, real):
        object.__setattr__(self, '_real', real)
        object.__setattr__(self, '_interp', None)

    def SetInterpolationQuality(self, quality):
        object.__setattr__(self, '_interp', int(quality))
        return object.__getattribute__(self, '_real').SetInterpolationQuality(quality)

    def DrawBitmap(self, *args, **kwargs):
        raw = object.__getattribute__(self, '_interp')
        try:
            size = args[0].GetSize()
            bmp_size = [int(size.width), int(size.height)]
        except Exception:
            bmp_size = None
        dst = [round(float(v), 2) for v in args[1:5]] if len(args) >= 5 else None
        _TRACE.append({'raw': raw, 'bmp_size': bmp_size, 'dst': dst})
        return object.__getattribute__(self, '_real').DrawBitmap(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, '_real'), name)


_TRACE = []


class _GCShim:
    @staticmethod
    def Create(dc):
        real = _REAL_GC.Create(dc)
        return TracingGC(real) if real is not None else None


_REAL_GC = wx.GraphicsContext


class CanvasRenderRegressionTests(unittest.TestCase):
    """Live top content, sharp high-zoom frames and a release with no repaint."""

    WIDTH, HEIGHT = 1200, 800

    @classmethod
    def setUpClass(cls):
        cls.app = wx.GetApp() or wx.App(False)

    def setUp(self):
        self.frame = wx.Frame(None)
        self.canvas = BoardCanvas(self.frame)
        self.canvas.SetSize((self.WIDTH, self.HEIGHT))
        self.canvas.set_layout(render_top_fixture())
        self.fit_scale = float(self.canvas.scale)
        xmin, ymin, xmax, ymax = 0, 0, 100, 80
        cell = 0.5
        cols = int(np.ceil((xmax - xmin) / cell))
        rows = int(np.ceil((ymax - ymin) / cell))
        values = np.random.default_rng(0).random((rows, cols)) * 100
        self.canvas.set_overlay(values, np.ones((rows, cols), bool), 'C',
                                (xmin, ymin), cell, scale=(0, 100), opacity=.68)
        self.canvas.set_markers(MARKERS)
        self.canvas.selected = ['p1']

    def tearDown(self):
        self.frame.Destroy()

    # ----- helpers ------------------------------------------------------
    def set_view(self, zoom):
        scale = self.fit_scale * zoom
        self.canvas.scale = scale
        self.canvas.offset = [self.WIDTH / 2. - 50.2 * scale,
                              self.HEIGHT / 2. - 40.2 * scale]

    def render(self):
        bitmap = wx.Bitmap(self.WIDTH, self.HEIGHT, 32)
        memory = wx.MemoryDC(bitmap)
        memory.SetBackground(wx.Brush(wx.Colour(bv.BACKGROUND)))
        memory.Clear()
        self.canvas._render_frame(memory, self.WIDTH, self.HEIGHT)
        memory.SelectObject(wx.NullBitmap)
        return bitmap

    def rgb(self, bitmap):
        return rgb_of(bitmap)

    def vector_reference(self):
        """Render the same view through the vector path (no world bitmap)."""
        canvas = self.canvas
        original_sharp = canvas._world_is_sharp
        canvas._world_is_sharp = lambda: False
        for attr in ('_cache_key', '_bitmap', '_bitmap_view'):
            setattr(canvas, attr, None)
        try:
            return self.render()
        finally:
            canvas._world_is_sharp = original_sharp

    def pan(self, total_dx, steps=8):
        canvas = self.canvas
        start = (self.WIDTH // 2, self.HEIGHT // 2)
        canvas._drag = start
        canvas._pan_origin = start
        canvas._pan_moved = False
        for step in range(1, steps + 1):
            canvas._motion(RenderMotion((start[0] + round(step * total_dx / steps),
                                         start[1])))
        return self.render()

    def release(self):
        self.canvas._pan_end(RenderMotion((0, 0)))
        return self.render()

    def pad_screen(self, pid):
        pad = self.canvas._pad_by_id[pid]
        return self.canvas.world_to_screen(pad['x_mm'], pad['y_mm'])

    def marker_pixels(self, rgb, kind, pid):
        x, y = self.pad_screen(pid)
        target = hex_rgb(bv.KIND_COLORS[kind])
        return colour_pixels(rgb, target, (x - 11, y - 11, x + 11, y + 11), 30)

    def selection_pixels(self, rgb):
        # Use the pad's own screen bounding box: the outline sits on its edge.
        box = self.canvas._pad_boxes['p1']
        x0, y0 = self.canvas.world_to_screen(box[0], box[1])
        x1, y1 = self.canvas.world_to_screen(box[2], box[3])
        return colour_pixels(rgb, hex_rgb(bv.SELECTION),
                              (min(x0, x1) - 8, min(y0, y1) - 8,
                               max(x0, x1) + 8, max(y0, y1) + 8), 24)

    def legend_pixels(self, rgb):
        total = 0
        for color in ('#c62224', '#f58020', '#f6e042', '#56d174',
                      '#1abecd', '#1e68cf', '#162a58'):
            total += colour_pixels(rgb, hex_rgb(color),
                                   (self.WIDTH - 132, 6, self.WIDTH - 2, 196), 30)
        return total

    def top_rois(self):
        """ROIs for the opaque top/chrome elements of render_top_fixture at this view."""
        W, H = self.WIDTH, self.HEIGHT
        canvas = self.canvas
        rois = {}
        marker = {}
        for marker_def, pid in zip(MARKERS, ('p1', 'p2', 'p3')):
            x, y = self.pad_screen(pid)
            marker[marker_def['id']] = (x - 12, y - 12, x + 12, y + 12)
            if marker_def['id'] == 'm1':
                rois['marker_label'] = (x + 8, y - 15, x + 60, y + 15)
        rois['markers'] = marker
        x, y = self.pad_screen('p1')
        rois['selection'] = (x - 55, y - 55, x + 55, y + 55)
        ux, uy = canvas.world_to_screen(50.2, 41.5)
        rx, ry = canvas.world_to_screen(43.0, 38.8)
        rois['reference_u1'] = (ux - 2, uy - 2, ux + 80, uy + 16)
        rois['reference_r1'] = (rx - 2, ry - 2, rx + 80, ry + 16)
        px, py = self.pad_screen('p4')
        rois['pad_number'] = (px - 14, py - 12, px + 14, py + 12)
        rois['help'] = (0, H - 38, 760, H - 4)
        rois['border'] = [(0, 0, W, 4), (0, H - 4, W, H), (0, 0, 4, H), (W - 4, 0, W, H)]
        rois['legend'] = (W - 132, 6, W - 2, 196)
        return rois

    def assert_top_pixel_parity(self, gesture, reference, rois=None):
        rois = rois or self.top_rois()
        for name, box_list in (('markers', list(rois['markers'].values())),
                               ('selection', [rois['selection']]),
                               ('reference_u1', [rois['reference_u1']]),
                               ('reference_r1', [rois['reference_r1']]),
                               ('pad_number', [rois['pad_number']]),
                               ('help', [rois['help']]),
                               ('border', rois['border']),
                               ('legend', [rois['legend']])):
            changed = sum(changed_pixels(gesture, reference, box) for box in box_list)
            self.assertLessEqual(changed, 4, f'{name} differs between preview and vector reference')

    # ----- tests ---------------------------------------------------------
    def test_preview_top_content_survives_every_drag_step(self):
        self.set_view(4.0)
        self.vector_reference()  # warm the caches like a settled frame
        canvas = self.canvas
        start = (self.WIDTH // 2, self.HEIGHT // 2)
        canvas._drag = start
        canvas._pan_origin = start
        canvas._pan_moved = False
        for step in range(1, 9):
            canvas._motion(RenderMotion((start[0] - 5 * step, start[1])))
            rgb = self.rgb(self.render())
            for marker, pid in zip(MARKERS, ('p1', 'p2', 'p3')):
                x, y = self.pad_screen(pid)
                if 8 <= x <= self.WIDTH - 8 and 8 <= y <= self.HEIGHT - 8:
                    self.assertGreaterEqual(
                        self.marker_pixels(rgb, marker['kind'], pid), 10,
                        f"{marker['id']} vanished during pan step {step}")
            self.assertGreaterEqual(self.selection_pixels(rgb), 20,
                                    f'selection outline vanished during pan step {step}')
            self.assertGreaterEqual(self.legend_pixels(rgb), 100,
                                    f'legend vanished during pan step {step}')

    def test_preview_matches_vector_reference_with_all_top_content(self):
        # 7x is past the world-bitmap range even with WORLD_SHARP_RATIO=1.0,
        # so this exercises the vector-cache path on the new renderer.
        self.set_view(7.0)
        gesture = self.rgb(self.pan(-40))
        reference = self.rgb(self.vector_reference())
        self.assertLessEqual(changed_pct(gesture, reference), 1.0,
                             'zoomed-in preview must match the vector frame')
        self.assert_top_pixel_parity(gesture, reference)
        # independent colour sampling: markers, labels, selection
        for marker, pid in zip(MARKERS, ('p1', 'p2', 'p3')):
            self.assertGreaterEqual(self.marker_pixels(gesture, marker['kind'], pid), 10)
        self.assertGreaterEqual(self.selection_pixels(gesture), 20)
        x, y = self.pad_screen('p1')
        label_px = colour_pixels(gesture, hex_rgb(bv.KIND_COLORS['source']),
                                 (x + 8, y - 15, x + 60, y + 15), 36)
        self.assertGreaterEqual(label_px, 5, 'marker label is missing from the preview')
        self.assertGreaterEqual(colour_pixels(gesture, hex_rgb(bv.MUTED),
                                              (0, self.HEIGHT - 38, 760, self.HEIGHT - 4), 60), 40,
                                'help text is missing from the preview')

    def test_release_frame_is_identical_and_does_not_rerender_vectors(self):
        self.set_view(5.0)
        self.vector_reference()
        gesture = self.rgb(self.pan(-40))
        canvas = self.canvas
        base_spy = Mock(wraps=canvas._render_base_cache)
        draw_spy = Mock(wraps=canvas._draw_base)
        canvas._render_base_cache = base_spy
        canvas._draw_base = draw_spy
        try:
            first = self.rgb(self.release())
            self.assertFalse(hasattr(canvas, '_full_render_timer'),
                             'releasing the mouse must not schedule a deferred vector frame')
            self.assertEqual(changed_pixels(gesture, first), 0,
                             'first post-release frame must equal the last gesture frame')
            self.assertEqual(base_spy.call_count, 0,
                             'release must not rebuild the vector base cache')
            self.assertEqual(draw_spy.call_count, 0,
                             'release must not redraw vector base geometry')
        finally:
            del canvas._render_base_cache
            del canvas._draw_base

    def test_far_pan_release_does_not_rebuild_base_or_jump(self):
        self.set_view(5.0)
        self.vector_reference()
        gesture = self.rgb(self.pan(-420, steps=20))
        canvas = self.canvas
        base_spy = Mock(wraps=canvas._render_base_cache)
        canvas._render_base_cache = base_spy
        try:
            first = self.rgb(self.release())
            self.assertEqual(changed_pixels(gesture, first), 0,
                             'far-pan release frame must equal the last gesture frame')
            self.assertEqual(base_spy.call_count, 0,
                             'far-pan release must not rebuild the vector base cache')
        finally:
            del canvas._render_base_cache

    def test_far_pan_at_high_zoom_is_vector_sharp(self):
        self.set_view(16.0)
        self.vector_reference()
        gesture = self.rgb(self.pan(-420, steps=20))
        reference = self.rgb(self.vector_reference())
        self.assertLessEqual(changed_pct(gesture, reference), 1.0,
                             'high-zoom pan must match the vector reference')
        self.assertGreaterEqual(laplacian_ratio(gesture, reference), 0.95,
                                'high-zoom preview is blurrier than the vector reference')
        self.assertFalse(self.canvas._world_is_sharp(),
                         'fixture should be past the world-bitmap range at 16x')
        rois = self.top_rois()
        self.assertGreaterEqual(self.marker_pixels(gesture, 'source', 'p1'), 10)
        self.assertGreaterEqual(self.selection_pixels(gesture), 20)
        self.assertLessEqual(changed_pixels(gesture, reference, rois['help']), 4)
        self.assertLessEqual(sum(changed_pixels(gesture, reference, b) for b in rois['border']), 4)

    def test_overlay_interpolation_is_none_in_preview_and_reference(self):
        self.set_view(5.0)
        canvas = self.canvas
        overlay_size = canvas._overlay_bitmap.GetSize()
        target_size = [int(overlay_size.width), int(overlay_size.height)]
        info = canvas._overlay
        rows, cols = info['values'].shape
        expected_dst_w = cols * info['cell'] * canvas.scale
        expected_dst_h = rows * info['cell'] * canvas.scale

        def trace(render_fn):
            global _REAL_GC
            _TRACE.clear()
            _REAL_GC = wx.GraphicsContext
            wx.GraphicsContext = _GCShim
            try:
                render_fn()
            finally:
                wx.GraphicsContext = _REAL_GC
            # The overlay may be drawn whole or cropped to the visible cells;
            # either way it is the only GraphicsContext.DrawBitmap in the frame.
            hits = [entry for entry in _TRACE
                    if entry['bmp_size'] and entry['dst'] and
                    entry['bmp_size'][0] <= target_size[0] and
                    entry['bmp_size'][1] <= target_size[1] and
                    entry['dst'][2] <= expected_dst_w + 2.0 and
                    entry['dst'][3] <= expected_dst_h + 2.0]
            self.assertTrue(hits, 'overlay DrawBitmap was not seen by the GraphicsContext shim')
            raw = hits[-1]['raw']
            return wx.INTERPOLATION_DEFAULT if raw is None else raw

        preview_q = trace(self.render)
        reference_q = trace(self.vector_reference)
        self.assertEqual(preview_q, wx.INTERPOLATION_NONE,
                         'preview overlay must use INTERPOLATION_NONE')
        self.assertEqual(reference_q, wx.INTERPOLATION_NONE,
                         'reference overlay must use INTERPOLATION_NONE')
        self.assertEqual(preview_q, reference_q)

    def test_no_overlay_preview_keeps_markers_selection_and_chrome(self):
        self.canvas.clear_overlay()
        self.set_view(7.0)
        gesture = self.rgb(self.pan(-40))
        reference = self.rgb(self.vector_reference())
        self.assertLessEqual(changed_pct(gesture, reference), 1.0,
                             'no-overlay zoomed-in preview must match the vector frame')
        for marker, pid in zip(MARKERS, ('p1', 'p2', 'p3')):
            self.assertGreaterEqual(self.marker_pixels(gesture, marker['kind'], pid), 10)
        self.assertGreaterEqual(self.selection_pixels(gesture), 20)
        rois = self.top_rois()
        self.assertLessEqual(changed_pixels(gesture, reference, rois['reference_u1']), 4)
        self.assertLessEqual(changed_pixels(gesture, reference, rois['pad_number']), 4)
        self.assertLessEqual(changed_pixels(gesture, reference, rois['help']), 4)
        self.assertLessEqual(sum(changed_pixels(gesture, reference, b) for b in rois['border']), 4)

    def test_zoom_ticks_keep_content_and_settle_without_jump(self):
        self.set_view(1.0)
        self.vector_reference()
        canvas = self.canvas
        last = None
        for tick in range(1, 7):
            canvas.zoom_at(self.WIDTH // 2, self.HEIGHT // 2, 1.22)
            rgb = self.rgb(self.render())
            last = rgb
            self.assertGreaterEqual(self.marker_pixels(rgb, 'source', 'p1'), 10,
                                    f'selected marker vanished on zoom tick {tick}')
            if tick >= 4:
                x, y = self.pad_screen('p1')
                pad_px = self.canvas._pad_boxes['p1']
                width_px = abs(pad_px[2] - pad_px[0]) * canvas.scale
                if width_px >= 20:
                    self.assertGreaterEqual(self.selection_pixels(rgb), 20,
                                            f'selection outline vanished on zoom tick {tick}')
        settled = self.rgb(self.release())
        self.assertEqual(changed_pixels(last, settled), 0,
                         'zoom settle must not change the last gesture frame')


if __name__ == '__main__':
    unittest.main(verbosity=2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
