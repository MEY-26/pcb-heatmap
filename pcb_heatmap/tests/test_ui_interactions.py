"""List keyboard actions, undo/redo, inline values and the adaptive card."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import wx
import numpy as np

os.environ['PCB_HEATMAP_HEADLESS'] = '1'
from pcb_heatmap import board_view as _board_view
from pcb_heatmap.visual_gui import VisualFrame

_PALETTE_KEYS = ('BACKGROUND', 'OUTLINE', 'GRID', 'SILK', 'PAD', 'VIA', 'TEXT',
                 'MUTED', 'BORDER', 'SELECTION', 'LAYER_COLORS', 'KIND_COLORS')
_DEFAULT_PALETTE = {name: getattr(_board_view, name) for name in _PALETTE_KEYS}


def terminal(identifier, kind, *pad_ids, value=1):
    return dict(identifier=identifier, kind=kind, pad_ids=list(pad_ids), value=value)


class EditEvent:
    def __init__(self, text='', cancelled=False, column=2, index=0):
        self.text, self.cancelled, self.column, self.index = text, cancelled, column, index
        self.vetoed = False

    def GetColumn(self):
        return self.column

    def GetText(self):
        return self.text

    def IsEditCancelled(self):
        return self.cancelled

    def GetIndex(self):
        return self.index

    def Veto(self):
        self.vetoed = True


class InteractionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = wx.GetApp() or wx.App(False)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.frame = VisualFrame(preferences_path=str(Path(self.directory.name) / 'prefs.json'))
        self.frame.error = Mock()
        self.frame.start_worker = Mock()
        self.frame.pad_by_id = {
            name: dict(identifier=name, label=name, net='VBUS', layers=[0],
                       reference=name.split('.')[0], x_mm=index, y_mm=0)
            for index, name in enumerate(('J1.1', 'J1.2', 'U1.1', 'U1.2'))
        }
        self.frame.canvas._pad_by_id = dict(self.frame.pad_by_id)

    def tearDown(self):
        self.frame.process = None
        self.frame._settings_timer.Stop()
        self.frame.Destroy()
        wx.Yield()
        self.directory.cleanup()

    def rows(self, *records):
        self.frame.rows = list(records)
        self.frame.refresh_rows()

    def select(self, *indices):
        for index in range(self.frame.terminals.GetItemCount()):
            self.frame.terminals.Select(index, False)
        for index in indices:
            self.frame.terminals.Select(index)

    def test_delete_key_removes_selected_rows(self):
        self.rows(terminal('a', 'heat', 'J1.1'), terminal('b', 'heat', 'J1.2'),
                  terminal('c', 'heat', 'U1.1'))
        self.select(0, 2)
        event = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        event.SetKeyCode(wx.WXK_DELETE)
        self.frame._list_key(event)
        self.assertEqual([row['identifier'] for row in self.frame.rows], ['b'])

    def test_many_rows_ask_before_removing(self):
        self.rows(*(terminal(name, 'heat', pad) for name, pad in
                    (('a', 'J1.1'), ('b', 'J1.2'), ('c', 'U1.1'), ('d', 'U1.2'))))
        self.select(0, 1, 2, 3)
        with patch('pcb_heatmap.visual_gui.wx.MessageBox', return_value=wx.NO):
            self.frame.remove_group()
        self.assertEqual(len(self.frame.rows), 4)
        with patch('pcb_heatmap.visual_gui.wx.MessageBox', return_value=wx.YES):
            self.frame.remove_group()
        self.assertEqual(self.frame.rows, [])

    def test_undo_and_redo_restore_rows(self):
        self.rows(terminal('a', 'heat', 'J1.1'), terminal('b', 'heat', 'J1.2'))
        self.select(1)
        self.frame.remove_group()
        self.assertEqual(len(self.frame.rows), 1)
        self.frame.undo()
        self.assertEqual([row['identifier'] for row in self.frame.rows], ['a', 'b'])
        self.frame.redo()
        self.assertEqual([row['identifier'] for row in self.frame.rows], ['a'])

    def test_inline_value_edit_updates_the_row(self):
        self.rows(terminal('a', 'load', 'J1.1', value=1.0))
        event = EditEvent('2,5')
        with patch('pcb_heatmap.visual_gui.wx.CallAfter', lambda fn, *a: fn(*a)):
            self.frame._end_label_edit(event)
        self.assertFalse(event.vetoed)
        self.assertAlmostEqual(self.frame.rows[0]['value'], 2.5)

    def test_inline_edit_rejects_zero_load_and_text(self):
        self.rows(terminal('a', 'load', 'J1.1', value=1.0))
        for text in ('0', 'nonsense'):
            event = EditEvent(text)
            with patch('pcb_heatmap.visual_gui.wx.CallAfter', lambda fn, *a: fn(*a)):
                self.frame._end_label_edit(event)
            self.assertTrue(event.vetoed, text)
            self.assertEqual(self.frame.rows[0]['value'], 1.0)

    def test_selection_card_is_group_only_for_several_pads(self):
        self.frame.canvas.selected = ['J1.1']
        self.frame.update_selection_info()
        self.assertEqual(self.frame.selection_info.GetLabel(), 'J1.1')
        self.assertFalse(self.frame.group_note.IsShown())
        self.frame.canvas.selected = ['J1.1', 'J1.2']
        self.frame.update_selection_info()
        self.assertIn('2', self.frame.selection_info.GetLabel())
        self.assertTrue(self.frame.group_note.IsShown())
        self.frame.canvas.selected = []
        self.frame.update_selection_info()
        self.assertEqual(self.frame.selection_info.GetLabel(), 'No pads selected')
        self.assertFalse(self.frame.group_note.IsShown())

    def test_preset_sets_cell_and_tolerance(self):
        self.frame.preset_choice.SetSelection(0)   # Fast
        self.frame.apply_preset()
        self.assertAlmostEqual(self.frame.setting_controls['cell_mm'].GetValue(), 0.5)
        self.assertAlmostEqual(
            self.frame.setting_controls['solver_tolerance'].GetValue(), 1e-6)
        self.frame.preset_choice.SetSelection(2)   # Fine
        self.frame.apply_preset()
        self.assertAlmostEqual(self.frame.setting_controls['cell_mm'].GetValue(), 0.25)

    def test_copper_override_shows_up_in_the_scenario(self):
        self.frame.inspection = dict(sha256='abc', nets=['VBUS'], pads=[], stats={},
                                     layers=[dict(name='F.Cu', thickness_mm=0.035),
                                             dict(name='B.Cu', thickness_mm=0.035)])
        self.frame.rebuild_copper_rows()
        self.assertIsNone(self.frame.copper_thickness())
        self.frame.copper_spins[0].SetValue(70)
        self.assertEqual(self.frame.copper_thickness(), [70, 35])
        data = self.frame.scenario()
        self.assertEqual(data['settings']['copper_um'], [70, 35])

    def test_assign_ids_and_add_to_selection(self):
        self.frame.verified = lambda **kwargs: True
        self.frame.ask_value = Mock(return_value=3.0)
        self.frame.canvas.selected = ['J1.1']
        self.frame.add_to_selection(['J1.2', 'J1.1'])
        self.assertEqual(self.frame.canvas.get_selection(), ['J1.1', 'J1.2'])
        self.frame.assign_ids('heat', ['U1.1'])
        self.assertEqual(self.frame.rows[0]['pad_ids'], ['U1.1'])
        self.assertEqual(self.frame.rows[0]['kind'], 'heat')

    def test_marker_toggle_hides_markers_and_is_remembered(self):
        self.assertTrue(self.frame.canvas.get_visibility()['markers'])
        self.frame.canvas.set_markers([dict(id='a', kind='source', pad_ids=['J1.1'],
                                            value=5, label='5 V')])
        self.frame.toggle_markers()
        self.assertFalse(self.frame.canvas.show_markers)
        self.assertFalse(self.frame.markers_button.active)
        self.assertFalse(self.frame.ui_state['markers'])
        self.frame.canvas.set_visibility(markers=True)
        self.assertEqual(set(self.frame.canvas.get_visibility()),
                         {'references', 'pad_numbers', 'drawings', 'tracks', 'zones',
                          'vias', 'markers'})
        self.frame.toggle_markers()
        self.assertFalse(self.frame.canvas.show_markers)
        self.frame.toggle_markers()
        self.assertTrue(self.frame.canvas.show_markers)
        self.assertTrue(self.frame.markers_button.active)

    def test_zoom_out_uses_the_whole_board_bitmap(self):
        from pcb_heatmap.board_view import BoardCanvas, WORLD_BITMAP_LIMIT
        canvas = BoardCanvas(self.frame)
        canvas.set_layout(dict(bounds_mm=(0, 0, 100, 80),
                               outline=[[[0, 0], [100, 0], [100, 80], [0, 80]]],
                               pads=[], layers=[{'name': 'F.Cu'}], copper_by_layer=[],
                               vias=[], footprints=[], holes=[], drawings_by_layer={},
                               nets=[]))
        canvas.SetSize((600, 400))
        canvas.fit_board()
        world = canvas._ensure_world_bitmap()
        self.assertIsNotNone(world)
        self.assertLessEqual(max(world.GetSize()), WORLD_BITMAP_LIMIT)
        xmin, ymin, xmax, ymax = canvas._world_view
        self.assertLessEqual(xmin, 0)
        self.assertGreaterEqual(xmax, 100)
        self.assertTrue(canvas._world_is_sharp())
        before = canvas.scale
        canvas.zoom_at(300, 200, 0.4)
        self.assertLess(canvas.scale, before)
        self.assertTrue(canvas._world_is_sharp())
        bitmap = wx.Bitmap(600, 400)
        memory = wx.MemoryDC(bitmap)
        memory.SetBackground(wx.Brush(wx.Colour('#15202d')))
        memory.Clear()
        canvas._cache_key = None
        try:
            with patch.object(type(canvas), '_draw_base',
                              side_effect=AssertionError('zoom-out must use the board bitmap')):
                canvas._render_frame(memory, 600, 400)
        finally:
            memory.SelectObject(wx.NullBitmap)
        self.assertIsNotNone(canvas._bitmap,
                             'A zoomed-out frame builds its screen cache from the board bitmap')
        self.assertIsNotNone(canvas._base_source(600, 400, render=False))
        self.assertFalse(hasattr(canvas, '_paint_fast'))
        canvas.Destroy()

    def test_history_lists_completed_runs(self):
        self.frame.result = dict(summaries=dict(
            max_temperature_c=41.5, nets={'VBUS': dict(max_delta_v=0.02,
                                                       copper_area_mm2=12.5)}))
        self.frame.record_history()
        self.assertEqual(len(self.frame.run_history), 1)
        self.assertIn('41.50', self.frame.history_label.GetLabel())
        self.assertIn('12.5', self.frame.history_label.GetLabel())


def render_fixture():
    """A tiny board with one known pad so pan tracking can be measured."""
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


class CanvasRenderTests(unittest.TestCase):
    """Board LOD, pan cache, live overlay/top and release behaviour."""

    WIDTH, HEIGHT = 1200, 800
    PAD_RGB = (0xb6, 0xc5, 0xad)
    BACKGROUND = (0x15, 0x20, 0x2d)
    BORDER = (0x3d, 0x52, 0x64)
    MUTED = (0xb7, 0xc9, 0xd6)

    @classmethod
    def setUpClass(cls):
        cls.app = wx.GetApp() or wx.App(False)
        cls._saved_palette = {name: getattr(_board_view, name) for name in _PALETTE_KEYS}
        for name, value in _DEFAULT_PALETTE.items():
            setattr(_board_view, name, value)

    @classmethod
    def tearDownClass(cls):
        for name, value in cls._saved_palette.items():
            setattr(_board_view, name, value)

    def setUp(self):
        from pcb_heatmap.board_view import BoardCanvas
        for name, value in _DEFAULT_PALETTE.items():
            setattr(_board_view, name, value)
        self.frame = wx.Frame(None)
        self.canvas = BoardCanvas(self.frame)
        self.canvas.SetSize((self.WIDTH, self.HEIGHT))
        self.canvas.set_layout(render_fixture())
        self.fit = self.canvas.scale

    def tearDown(self):
        self.frame.Destroy()

    def set_view(self, zoom, dx=0, dy=0):
        scale = self.fit * zoom
        self.canvas.scale = scale
        self.canvas.offset = [self.WIDTH / 2 - 50.0 * scale + dx,
                              self.HEIGHT / 2 - 40.0 * scale + dy]
        return scale

    def render(self):
        bitmap = wx.Bitmap(self.WIDTH, self.HEIGHT, 32)
        memory = wx.MemoryDC(bitmap)
        memory.SetBackground(wx.Brush(wx.Colour(*self.BACKGROUND)))
        memory.Clear()
        self.canvas._render_frame(memory, self.WIDTH, self.HEIGHT)
        memory.SelectObject(wx.NullBitmap)
        return bitmap

    def rgb(self, bitmap):
        # Copy before converting: on wxGTK a bitmap queried while/after being
        # selected into a MemoryDC can return stale pixels.
        copy = bitmap.GetSubBitmap(wx.Rect(0, 0, bitmap.GetWidth(), bitmap.GetHeight()))
        image = copy.ConvertToImage()
        import numpy as np
        data = np.frombuffer(bytes(image.GetData()), dtype=np.uint8)
        return data.reshape(bitmap.GetHeight(), bitmap.GetWidth(), 3).astype(int)

    def frame_rgb(self, zoom, dx=0, dy=0):
        self.set_view(zoom, dx, dy)
        return self.rgb(self.render())

    def pad_centroid(self, rgb, near=None, radius=40):
        hits = np.abs(rgb - np.array(self.PAD_RGB)).sum(axis=2) < 12
        if near is not None:
            height, width = hits.shape
            grid_y, grid_x = np.ogrid[:height, :width]
            hits &= (grid_x - near[0]) ** 2 + (grid_y - near[1]) ** 2 <= radius * radius
        ys, xs = np.nonzero(hits)
        self.assertTrue(len(xs), 'Fixture pad must be rendered')
        return float(xs.mean()), float(ys.mean())

    def count_colour(self, rgb, colour, tolerance=40):
        import numpy as np
        return int((np.abs(rgb - np.array(colour)).sum(axis=2) < tolerance).sum())

    def pan_tracking(self, zoom, steps=8):
        """Pan one pixel per step and return (p2p, max abs) x tracking error."""
        self.set_view(zoom)
        self.render()  # build the vector cache for this view
        rgb = self.rgb(self.render())
        ix, iy = self.canvas.world_to_screen(50.2, 40.2)
        cx, _ = self.pad_centroid(rgb, (ix, iy))
        errors = [cx - ix]
        for _ in range(steps):
            self.canvas.offset[0] -= 1
            rgb = self.rgb(self.render())
            ix, iy = self.canvas.world_to_screen(50.2, 40.2)
            cx, _ = self.pad_centroid(rgb, (ix, iy))
            errors.append(cx - ix)
        return max(errors) - min(errors), max(abs(error) for error in errors)

    def test_fit_zoom_uses_supersampled_world_bitmap(self):
        from pcb_heatmap.board_view import WORLD_BITMAP_LIMIT
        self.canvas.fit_board()
        self.assertTrue(self.canvas._world_is_sharp())
        self.canvas._ensure_world_bitmap()
        self.canvas._cache_key = None
        with patch.object(type(self.canvas), '_draw_base',
                          side_effect=AssertionError('fit zoom must not render vectors')):
            rgb = self.rgb(self.render())
        self.assertIsNotNone(self.canvas._world_bitmap)
        self.assertLessEqual(max(self.canvas._world_bitmap.GetSize()), WORLD_BITMAP_LIMIT)
        self.assertIsNotNone(self.canvas._bitmap)
        self.assertIsNotNone(self.canvas._base_source(self.WIDTH, self.HEIGHT, render=False))
        xmin, ymin, xmax, ymax = self.canvas._world_view
        self.assertLessEqual(xmin, 0)
        self.assertGreaterEqual(xmax, 100)
        self.assertFalse((rgb[400, 600] == np.array(self.BACKGROUND)).all(),
                         'The board must be visible at fit zoom')

    def test_high_zoom_uses_vector_cache_without_touching_world_bitmap(self):
        self.set_view(16)
        self.assertFalse(self.canvas._world_is_sharp())
        with patch.object(type(self.canvas), '_ensure_world_bitmap',
                          side_effect=AssertionError('world bitmap must not be used when zoomed in')):
            first = self.rgb(self.render())
            second = self.rgb(self.render())
        self.assertIsNotNone(self.canvas._bitmap)
        self.assertGreater(self.canvas._bitmap.GetWidth(), self.WIDTH,
                           'The vector base cache must include an overscan margin')
        self.assertTrue((first == second).all(),
                        'A repeated frame at the same view must be identical')

    def test_pan_within_overscan_reuses_crisp_base_and_tracks_pointer(self):
        self.set_view(16)
        self.render()
        base = self.canvas._bitmap
        self.assertIsNotNone(base)
        self.assertIsNotNone(self.canvas._base_source(self.WIDTH, self.HEIGHT, render=False))
        p2p, worst = self.pan_tracking(16, steps=12)
        self.assertIs(self.canvas._bitmap, base,
                      'A short pan must reuse the cached vector base')
        self.assertLessEqual(p2p, 1.0, 'A short pan must move in exact one-pixel steps')
        self.assertLessEqual(worst, 1.5)

    def test_pan_beyond_overscan_scrolls_vectors_never_world_fallback(self):
        self.set_view(16)
        self.render()
        base = self.canvas._bitmap
        self.canvas.offset[0] -= 400
        self.assertIsNone(self.canvas._base_source(self.WIDTH, self.HEIGHT, render=False),
                          'A pan beyond the margin leaves the cached base')
        with (patch.object(type(self.canvas), '_render_base_cache',
                           side_effect=AssertionError('a pan should scroll, not rebuild')),
              patch.object(type(self.canvas), '_blit_world',
                           side_effect=AssertionError('world bitmap is blurry at 16x'))):
            self.render()
        self.assertIsNot(self.canvas._bitmap, base,
                         'The scrolled cache swaps in the spare bitmap')
        self.assertIs(self.canvas._bitmap_alt, base,
                      'The previous cache bitmap becomes the scroll scratch buffer')
        self.assertIsNotNone(self.canvas._base_source(self.WIDTH, self.HEIGHT, render=False))
        self.assertFalse(self.canvas._world_is_sharp())
        p2p, worst = self.pan_tracking(16, steps=200)
        self.assertLessEqual(p2p, 1.5,
                             'The cache scroll must not introduce a pan jump')
        self.assertLessEqual(worst, 1.5)

    def test_scrolled_base_matches_a_full_rebuild(self):
        self.set_view(16)
        self.render()
        self.canvas.offset[0] -= 400
        scrolled = self.rgb(self.render())
        # Force a fresh full render at the identical view and compare pixels.
        self.canvas._cache_key = None
        self.canvas._bitmap = None
        self.canvas._bitmap_view = None
        self.canvas._bitmap_alt = None
        self.canvas._top_cache = None
        rebuilt = self.rgb(self.render())
        diff = np.abs(scrolled.astype(int) - rebuilt.astype(int))
        self.assertLessEqual(int(diff.max()), 2,
                             'Incremental cache scrolling must preserve exact detail')

    def test_mouse_release_does_not_repaint_or_render_vectors(self):
        self.set_view(16)
        self.render()
        canvas = self.canvas
        canvas._drag = (600, 400)
        canvas._pan_origin = (600, 400)
        canvas._pan_moved = False
        canvas._motion(RenderMotion((620, 410)))
        before = self.rgb(self.render())
        base = canvas._bitmap
        with patch.object(type(canvas), '_render_base_cache',
                          side_effect=AssertionError('release must not render vectors')):
            canvas._pan_end(RenderMotion((0, 0)))
            after = self.rgb(self.render())
        self.assertIs(canvas._bitmap, base)
        self.assertTrue((before == after).all(),
                        'Releasing the mouse must not change the frame')
        self.assertFalse(hasattr(canvas, '_full_render_timer'),
                         'No deferred sharp-frame timer should exist')
        self.assertFalse(hasattr(canvas, '_fast_view'),
                         'No separate gesture preview mode should exist')

    def test_markers_selection_overlay_and_chrome_are_live_during_drag(self):
        import numpy as np
        from pcb_heatmap import colormap
        self.canvas.set_markers([
            {'id': 'm1', 'kind': 'source', 'pad_ids': ['p'], 'label': '5 V'},
            {'id': 'm2', 'kind': 'load', 'pad_ids': [],
             'points': [{'layer': 0, 'x_mm': 53.0, 'y_mm': 40.2}], 'label': '2 A'},
            {'id': 'm3', 'kind': 'heat', 'pad_ids': [],
             'points': [{'layer': 0, 'x_mm': 50.2, 'y_mm': 42.0}], 'label': '1.2 W'},
        ])
        self.canvas.set_selection(['p'])
        self.canvas.set_overlay(np.full((2, 2), 20.),
                                np.ones((2, 2), bool), 'C', (44., 36.), 8.,
                                scale=(0., 100.), opacity=1.0)
        self.set_view(16)
        rgb = self.rgb(self.render())
        expected = colormap.colorize(np.array([[20.]]), np.ones((1, 1), bool),
                                     0., 100., self.canvas._ramp)[0, 0]
        sx, sy = self.canvas.world_to_screen(48.0, 40.0)  # centre of overlay cell
        self.assertLessEqual(np.abs(rgb[int(sy), int(sx)] - expected).max(), 10,
                              'The overlay must be painted during a gesture')
        for colour in ((0x45, 0xdc, 0xa3), (0xff, 0xb3, 0x4c), (0xff, 0x6c, 0x7d)):
            self.assertGreater(self.count_colour(rgb, colour), 20,
                               'Every marker must be painted live')
        self.assertGreater(self.count_colour(rgb, (0xf6, 0xe5, 0x6f)), 10,
                           'Selection outline must be painted live')
        self.assertGreater(int((np.abs(rgb[0] - np.array(self.BACKGROUND)).sum(axis=1) > 20).sum()), 500,
                           'Canvas border must be painted live')
        self.assertGreater(self.count_colour(rgb, self.MUTED, tolerance=60), 100,
                           'Help text must be painted live')
        self.canvas._drag = (600, 400)
        self.canvas._pan_origin = (600, 400)
        self.canvas._pan_moved = False
        self.canvas._motion(RenderMotion((630, 405)))
        moved = self.rgb(self.render())
        for colour in ((0x45, 0xdc, 0xa3), (0xff, 0xb3, 0x4c), (0xff, 0x6c, 0x7d)):
            self.assertGreater(self.count_colour(moved, colour), 20,
                               'Markers must stay visible while dragging')
        self.assertGreater(self.count_colour(moved, (0xf6, 0xe5, 0x6f)), 10)
        self.assertGreater(int((np.abs(moved[0] - np.array(self.BACKGROUND)).sum(axis=1) > 20).sum()), 500)
        self.assertGreater(self.count_colour(moved, self.MUTED, tolerance=60), 100)

    def test_overlay_is_painted_in_world_and_vector_frames(self):
        from pcb_heatmap import colormap
        values = np.array([[100., 0., 100., 0.],
                           [0., 100., 0., 100.],
                           [100., 0., 100., 0.],
                           [0., 100., 0., 100.]])
        self.canvas.set_overlay(values, np.ones((4, 4), bool), 'C', (44., 36.), 8.,
                                scale=(0., 100.), opacity=1.0)
        low = colormap.colorize(np.array([[0.]]), np.ones((1, 1), bool),
                                0., 100., self.canvas._ramp)[0, 0]
        high = colormap.colorize(np.array([[100.]]), np.ones((1, 1), bool),
                                 0., 100., self.canvas._ramp)[0, 0]
        # Cell centres sit at x = 48, 56, ... and y = 40, 48, ...; (48, 40) is
        # visible at every zoom and holds 100, while (56, 40) holds 0 at 1x/2x.
        samples = {1: ((48., 40.), (56., 40.)),
                   2: ((48., 40.), (56., 40.)),
                   16: ((48., 40.), None)}
        for zoom, (high_world, low_world) in samples.items():
            self.set_view(zoom)
            self.assertEqual(self.canvas._world_is_sharp(), zoom < 4,
                             'Low zoom uses the world bitmap; 16x uses vectors')
            rgb = self.rgb(self.render())
            checks = [(high_world, high)]
            if low_world is not None:
                checks.append((low_world, low))
            for world, expected in checks:
                sx, sy = self.canvas.world_to_screen(*world)
                self.assertLessEqual(np.abs(rgb[int(sy), int(sx)] - expected).max(), 10,
                                     f'Overlay cell must be painted at zoom {zoom}x')

    def test_top_layer_cache_is_reused_for_low_zoom_pans(self):
        if not self.canvas._top_cache_works():
            self.skipTest('this backend cannot composite a transparent top cache')
        self.canvas.fit_board()
        self.canvas.set_markers([{'id': 'm1', 'kind': 'source', 'pad_ids': [],
                                  'points': [{'layer': 0, 'x_mm': 53.0, 'y_mm': 40.2}],
                                  'label': '5 V'}])
        self.canvas.set_selection(['p'])
        self.render()
        top = self.canvas._top_cache
        bitmap = self.canvas._top_bitmap
        self.assertIsNotNone(top)
        self.assertTrue(self.canvas._top_cache_works(),
                        'This backend must composite a transparent cached top layer')
        self.canvas.offset[0] -= 30
        moved = self.rgb(self.render())
        self.assertIs(self.canvas._top_cache, top,
                      'A low-zoom pan must reuse the whole-board top cache')
        self.assertIs(self.canvas._top_bitmap, bitmap)
        self.assertGreater(self.count_colour(moved, (0x45, 0xdc, 0xa3)), 20,
                           'Markers stay live above the cached top')
        self.assertGreater(self.count_colour(moved, (0xf6, 0xe5, 0x6f)), 10,
                           'Selection outline stays live above the cached top')

    def test_top_cache_tracks_layer_visibility_and_overlay_not_markers(self):
        if not self.canvas._top_cache_works():
            self.skipTest('this backend cannot composite a transparent top cache')
        self.canvas.fit_board()
        self.canvas.set_markers([{'id': 'm1', 'kind': 'source', 'pad_ids': ['p'], 'label': '5 V'}])
        self.render()
        first = self.canvas._top_cache
        self.assertIsNotNone(first)
        self.canvas.set_markers([{'id': 'm1', 'kind': 'source', 'pad_ids': ['p'], 'label': '9 V'}])
        self.render()
        self.assertIs(self.canvas._top_cache, first,
                      'Marker/role changes are drawn dynamically and keep the static top cache')
        self.canvas.set_visibility(references=False)
        self.render()
        self.assertIsNot(self.canvas._top_cache, first)
        second = self.canvas._top_cache
        self.assertNotEqual(second['key'], first['key'])
        self.canvas.set_layer(0)
        self.render()
        self.assertIsNot(self.canvas._top_cache, second)
        third = self.canvas._top_cache
        self.assertNotEqual(third['key'], second['key'])
        self.canvas.set_overlay(np.array([[20., 30.], [40., 50.]]), np.ones((2, 2), bool),
                                'C', (40., 30.), 20., scale=(0., 100.), opacity=1.0)
        self.render()
        self.assertIsNot(self.canvas._top_cache, third)

    def test_geometry_path_cache_is_reused_and_reset_with_layout(self):
        self.set_view(16)
        self.render()
        first = self.canvas._path_cache
        self.assertIsNotNone(first)
        self.render()
        self.assertIs(self.canvas._path_cache, first)
        self.canvas.set_layout(render_fixture())
        self.assertIsNone(self.canvas._path_cache)
        self.canvas.fit_board()
        self.render()
        self.assertIsNotNone(self.canvas._path_cache)
        self.assertIsNot(self.canvas._path_cache, first)

    def test_direct_fallback_matches_cached_paths(self):
        self.set_view(16)
        cached = self.rgb(self.render())
        self.assertTrue(self.canvas._paths_usable)
        self.canvas._paths_usable = False
        self.canvas._path_cache = None
        fallback = self.rgb(self.render())
        self.assertLessEqual(np.abs(cached - fallback).mean(), 1.0,
                             'The no-path fallback must draw the same board')
        visible = int((np.abs(fallback - np.array(self.BACKGROUND)).sum(axis=2) > 20).sum())
        self.assertGreater(visible, 1000)

    def test_top_only_visibility_keeps_preview_bitmaps(self):
        self.set_view(16)
        self.render()
        base, key = self.canvas._bitmap, self.canvas._cache_key
        world = self.canvas._ensure_world_bitmap()
        self.canvas.set_visibility(markers=False, references=False, pad_numbers=False)
        self.assertIs(self.canvas._ensure_world_bitmap(), world)
        self.assertIs(self.canvas._bitmap, base)
        self.assertEqual(self.canvas._cache_key, key)
        self.canvas.set_visibility(zones=False)
        self.assertIsNone(self.canvas._world_bitmap)
        self.assertIsNone(self.canvas._cache_key)

    def test_same_layer_refresh_keeps_preview_bitmaps(self):
        self.set_view(16)
        self.render()
        world = self.canvas._ensure_world_bitmap()
        base, key = self.canvas._bitmap, self.canvas._cache_key
        self.assertEqual(self.canvas.layer, -1)
        self.canvas.set_layer(-1)
        self.assertIs(self.canvas._ensure_world_bitmap(), world,
                      'Re-selecting the same layer must not rebuild the preview bitmap')
        self.assertIs(self.canvas._bitmap, base)
        self.assertEqual(self.canvas._cache_key, key)
        self.canvas.set_layer(0)
        self.assertIsNone(self.canvas._world_bitmap)
        self.assertIsNone(self.canvas._cache_key)
