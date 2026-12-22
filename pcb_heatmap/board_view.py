"""Read-only, directly interactive PCB canvas.

The canvas consumes plain, already transformed geometry exported by the worker;
it never imports pcbnew or changes a board. All coordinates remain millimetres
in board coordinates, including sample points and heatmap pixels.
"""
from __future__ import annotations

import math
import uuid

import numpy as np
import wx

from . import colormap

#: Longest edge of the whole-board bitmap used while panning/zooming. It is a
#: coarse level of detail only: below the sharpness threshold the board is
#: drawn from vectors instead so a zoomed-in gesture never shows an upscaled
#: bitmap or changes appearance when the gesture ends.
WORLD_BITMAP_LIMIT = 6144

#: Extra screen pixels rendered around the viewport in the cached sharp vector
#: base. Panning within this margin shifts that crisp bitmap by whole pixels,
#: so the board tracks the pointer exactly without re-rendering vectors.
VIEW_CACHE_MARGIN = 256

#: Extra screen pixels rendered around the viewport in the cached static top
#: layer (outlines, holes, via drills, pad outlines/numbers, references).
TOP_CACHE_MARGIN = 320

#: While the whole board at the current scale is small enough, its static top
#: layer is cached for the whole board so panning never re-renders it; that
#: covers fit / low zoom.  Larger views use a viewport+TOP_CACHE_MARGIN cache.
TOP_WHOLE_LIMIT_PIXELS = 24_000_000
TOP_WHOLE_MAX_EDGE = 8192
TOP_WHOLE_PAD = 48

#: Use the whole-board bitmap while it is at least as detailed as the screen
#: (``screen_scale <= world_scale * WORLD_SHARP_RATIO``).  There it is
#: downscaled or 1:1 and crisp; when zoomed in further the vector renderer
#: takes over, so the board never turns into a blurry upscaled bitmap and no
#: sharp frame has to replace it on release.
WORLD_SHARP_RATIO = 1.0

#: Above one screen pixel per whole-board-bitmap pixel the visible part of the
#: bitmap is copied with `GetSubBitmap` and placed at fractional coordinates so
#: it does not wobble by whole source pixels.  The default policy only reaches
#: this at the exact threshold (or if WORLD_SHARP_RATIO is raised above 1).
SUBPIXEL_MIN_RATIO = 1.0

BACKGROUND = '#15202d'
BOARD = '#253c3c'
OUTLINE = '#a5b9c5'
GRID = '#26313c'
SILK = '#efe9c4'
PAD = '#dce4d5'
VIA = '#a8bbae'
TEXT = '#e6eef5'
MUTED = '#b7c9d6'
BORDER = '#3d5264'
SELECTION = '#f6e56f'
LAYER_COLORS = ('#ef7373', '#71c28b', '#d49c5c', '#6ec5c8',
                '#bf94d5', '#cbcb69', '#7fa1eb', '#759df3')
KIND_COLORS = {'source': '#45dca3', 'load': '#ffb34c', 'heat': '#ff6c7d',
               'V': '#45dca3', 'A': '#ffb34c', 'W': '#ff6c7d'}


def set_palette(palette=None):
    """Adopt the resolved theme palette for the board canvas.

    Canvas colours come from the active KiCad PCB theme, so the board render
    matches pcbnew; markers and chrome accents come from the desktop palette.
    """
    global BACKGROUND, OUTLINE, GRID, SILK, PAD, VIA, TEXT, MUTED, BORDER
    global SELECTION, LAYER_COLORS, KIND_COLORS
    if palette is None:
        return
    BACKGROUND = palette.canvas_bg
    OUTLINE = palette.canvas_outline
    GRID = palette.canvas_grid
    SILK = palette.silk
    PAD = palette.pad
    VIA = palette.via
    TEXT = palette.text
    MUTED = palette.muted
    BORDER = palette.divider
    SELECTION = palette.accent
    LAYER_COLORS = tuple(palette.copper) or LAYER_COLORS
    KIND_COLORS = {'source': palette.source, 'load': palette.load, 'heat': palette.heat,
                   'V': palette.source, 'A': palette.load, 'W': palette.heat}


def _contours(polygon):
    """Accept the exporter contour representation, with a simple-ring fallback."""
    if not polygon:
        return []
    first = polygon[0]
    if first and isinstance(first[0], (int, float)):
        return [polygon]
    return polygon


def point_in_contour(x, y, contour):
    """Boundary-inclusive ray crossing, also used for precise copper picking."""
    if len(contour) < 3:
        return False
    inside = False
    ax, ay = contour[-1][:2]
    for point in contour:
        bx, by = point[:2]
        dx, dy = bx - ax, by - ay
        if abs(dx * (y - ay) - dy * (x - ax)) <= 1e-9 * max(1., abs(dx), abs(dy)):
            if min(ax, bx) - 1e-9 <= x <= max(ax, bx) + 1e-9 and min(ay, by) - 1e-9 <= y <= max(ay, by) + 1e-9:
                return True
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            inside = not inside
        ax, ay = bx, by
    return inside


def point_in_polygons(x, y, polygons):
    """Union of polygons; contours within one polygon use even-odd holes."""
    for polygon in polygons or []:
        count = sum(point_in_contour(x, y, ring) for ring in _contours(polygon))
        if count % 2:
            return True
    return False


def _bbox(polygons):
    points = [p for poly in polygons or [] for ring in _contours(poly) for p in ring]
    if not points:
        return (0., 0., 0., 0.)
    return (min(p[0] for p in points), min(p[1] for p in points),
            max(p[0] for p in points), max(p[1] for p in points))


def _near_box(x, y, box, margin=0.):
    return box[0] - margin <= x <= box[2] + margin and box[1] - margin <= y <= box[3] + margin


def _ring_bbox(ring):
    xs = [point[0] for point in ring]
    ys = [point[1] for point in ring]
    return (min(xs), min(ys), max(xs), max(ys))


def _box_in_clip(box, clip):
    """True when a world-space bounding box touches the visible world rect."""
    return not (box[2] < clip[0] or box[0] > clip[2] or box[3] < clip[1] or box[1] > clip[3])


def _pen(color, width=1):
    # wx.Pen accepts integer logical-pixel widths on bundled wxPython.
    return wx.Pen(color, max(1, round(width)))


class BoardCanvas(wx.Panel):
    """PCB graphics, direct terminal picking, markers and result overlay."""

    def __init__(self, parent, on_pick=None, on_marker=None, language=lambda: 'en',
                 on_context=None):
        super().__init__(parent, style=wx.BORDER_NONE | wx.WANTS_CHARS)
        self._heatmap_role = 'board'
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetOwnBackgroundColour(BACKGROUND)
        self.SetOwnForegroundColour('#e6eef5')
        self.layout = None
        self.layer = -1
        self.mode = 'select'
        self.on_pick = on_pick
        self.on_marker = on_marker
        self.on_context = on_context
        self._pan_origin = None
        self._pan_moved = False
        self._pad_roles = {}
        self._pad_role_names = {}
        self.language = language
        self.scale = 8.
        self.offset = [30., 30.]
        self.show_references = True
        self.show_pad_numbers = True
        self.show_drawings = True
        self.show_tracks = True
        self.show_zones = True
        self.show_vias = True
        self.show_markers = True
        self.preferred_net = ''
        self.selected = []
        self.markers = []
        self._pad_by_id = {}
        self._pad_boxes = {}
        self._pads_by_reference = {}
        self._copper = []
        self._bitmap = None
        self._bitmap_alt = None
        self._cache_key = None
        self._top_cache = None
        self._top_bitmap = None
        # GTK/Cairo composites a 32-bit alpha bitmap through dc.Blit; other
        # backends use GraphicsContext.DrawBitmap (or an opaque frame cache).
        self._top_alpha_blit = (wx.Platform == '__WXGTK__')
        self._top_alpha_ok = None
        self._drawing_cache = None
        self._revision = 0
        self._drag = None
        self._tooltip_text = ''
        self._overlay = None
        self._overlay_bitmap = None
        self._overlay_image = None
        self._overlay_rgb = None
        self._overlay_alpha = None
        self._overlay_sub = None
        self._overlay_sub_key = None
        self._ramp = colormap.DEFAULT_RAMP
        self._marquee = None
        self._marquee_add = False
        self._bitmap_view = None
        self._world_bitmap = None
        self._world_view = None
        self._world_key = None
        self._world_scale_value = None
        self._bounds_cache = None
        self._path_cache = None
        self._path_scratch = None
        self._path_sdc = None
        self._path_gc = None
        self._paths_usable = None
        self.world_limit = WORLD_BITMAP_LIMIT
        self._marker_hits = []
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_SIZE, self._size)
        self.Bind(wx.EVT_MOUSEWHEEL, self._wheel)
        self.Bind(wx.EVT_LEFT_DOWN, self._click)
        self.Bind(wx.EVT_MIDDLE_DOWN, self._pan_start)
        self.Bind(wx.EVT_RIGHT_DOWN, self._pan_start)
        self.Bind(wx.EVT_MIDDLE_UP, self._pan_end)
        self.Bind(wx.EVT_RIGHT_UP, self._pan_end)
        self.Bind(wx.EVT_MOTION, self._motion)
        self.Bind(wx.EVT_MOUSE_CAPTURE_LOST, self._capture_lost)
        self.Bind(wx.EVT_LEFT_UP, self._release)
        self.Bind(wx.EVT_LEFT_DCLICK, lambda event: self.fit_board())
        self.Bind(wx.EVT_KEY_DOWN, self._key)

    def _tr(self, english, turkish):
        return turkish if self.language() == 'tr' else english

    def set_layout(self, layout):
        self._invalidate_world()
        self.layout = layout
        self._drawing_cache = None
        self._path_cache = None
        self._top_cache = None
        self._world_scale_value = None
        self._bounds_cache = None
        self.preferred_net = ''
        if layout is None:
            self._pad_by_id = {}
            self._pad_boxes = {}
            self._pads_by_reference = {}
            self._copper = []
            self.selected = []
            self._revision += 1
            self.clear_overlay()
            return
        self._pad_by_id = {str(p['identifier']): p for p in layout.get('pads', [])}
        self._pad_boxes = {pid: _bbox([poly for shapes in pad.get('polygons_by_layer', {}).values()
                                     for poly in shapes]) for pid, pad in self._pad_by_id.items()}
        self._pads_by_reference = {}
        for pid, pad in self._pad_by_id.items():
            self._pads_by_reference.setdefault(str(pad.get('reference', '')), []).append(pid)
        self._copper = []
        layers = layout.get('copper_by_layer', [])
        if isinstance(layers, dict):
            layers = [layers.get(str(i), layers.get(i, [])) for i in range(len(layout.get('layers', [])))]
        for index, items in enumerate(layers):
            # Coarse boxes only accelerate precise polygon tests; never select
            # by bounding box, which would incorrectly select holes or cutouts.
            self._copper.append([(item, _bbox(item.get('polygons', []))) for item in items])
        self.selected = []
        self._revision += 1
        self.clear_overlay()
        self.fit_board()
        # Render the whole-board bitmap after the layout settles, so the first
        # drag does not pay for it.
        self._schedule_world_prebuild()

    def set_layer(self, index):
        index = int(index)
        if index != self.layer:
            self.layer = index
            self._invalidate_world()
            self._cache_key = None
            self._schedule_world_prebuild()
        self.Refresh(False)

    def set_mode(self, mode):
        if mode not in ('select', 'source', 'load', 'heat'):
            raise ValueError('Unknown PCB picking mode: ' + str(mode))
        self.mode = mode
        self.SetCursor(wx.Cursor(wx.CURSOR_ARROW if mode == 'select' else wx.CURSOR_CROSS))
        self.Refresh(False)

    def get_selection(self):
        return list(self.selected)

    def set_selection(self, pad_ids):
        self.selected = list(dict.fromkeys(str(pid) for pid in pad_ids if str(pid) in self._pad_by_id))
        self.Refresh(False)

    def clear_selection(self):
        self.selected = []
        self.Refresh(False)

    def set_markers(self, markers):
        self.markers = list(markers)
        self._pad_roles = {}
        self._pad_role_names = {}
        for marker in self.markers:
            colour = KIND_COLORS.get(marker.get('kind'))
            if not colour:
                continue
            for identifier in marker.get('pad_ids', []):
                self._pad_roles[identifier] = colour
                self._pad_role_names[identifier] = str(marker.get('kind', ''))
        self.Refresh(False)

    def set_show_references(self, show):
        self.set_visibility(references=show)

    def set_visibility(self, **flags):
        """Change drawing aids only; the exported/numerical PCB stays intact."""
        allowed = ('references', 'pad_numbers', 'drawings', 'tracks', 'zones',
                   'vias', 'markers')
        unknown = set(flags) - set(allowed)
        if unknown:
            raise ValueError('Unknown PCB visibility option: ' + ', '.join(sorted(unknown)))
        base_changed = False
        for key, value in flags.items():
            value = bool(value)
            if getattr(self, 'show_' + key) != value:
                setattr(self, 'show_' + key, value)
                # Overlays, references, pad numbers and markers are drawn on
                # top of the cached base; only base layers invalidate it.
                if key in ('zones', 'tracks', 'vias', 'drawings'):
                    base_changed = True
        if base_changed:
            self._invalidate_world()
            self._cache_key = None
            self._schedule_world_prebuild()
        self.Refresh(False)

    def get_visibility(self):
        return {key: bool(getattr(self, 'show_' + key))
                for key in ('references', 'pad_numbers', 'drawings', 'tracks', 'zones',
                            'vias', 'markers')}

    def set_preferred_net(self, net):
        """Enable source-net pad grouping on a component body; empty disables it."""
        self.preferred_net = str(net or '')
        self.Refresh(False)

    def focus_reference(self, reference):
        if not self.layout:
            return False
        footprints = [fp for fp in self.layout.get('footprints', [])
                      if str(fp.get('reference', '')).casefold() == str(reference).casefold()]
        if not footprints:
            return False
        fp = footprints[0]
        box = fp.get('box_mm')
        if box and len(box) == 4:
            cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            w, h = self.GetClientSize()
            self.scale = max(self.scale, min(w / max(box[2] - box[0] + 8, 8), h / max(box[3] - box[1] + 8, 8)))
        else:
            cx, cy = fp.get('x_mm', 0), fp.get('y_mm', 0)
            w, h = self.GetClientSize()
        self.offset = [w / 2 - cx * self.scale, h / 2 - cy * self.scale]
        self.Refresh(False)
        return True

    def fit_board(self):
        if not self.layout:
            self.Refresh(False)
            return
        box = self.layout.get('bounds_mm') or _bbox(self.layout.get('outline', []))
        # Connector lands can extend beyond Edge.Cuts. Include their actual
        # copper extents so fitting the PCB never clips selectable terminals.
        boxes = [box] + [bounds for bounds in self._pad_boxes.values() if bounds]
        xmin, ymin = min(b[0] for b in boxes), min(b[1] for b in boxes)
        xmax, ymax = max(b[2] for b in boxes), max(b[3] for b in boxes)
        w, h = self.GetClientSize()
        w, h = max(w, 100), max(h, 100)
        self.scale = max(.05, min((w - 64) / max(xmax - xmin, .1), (h - 64) / max(ymax - ymin, .1)))
        self.offset = [(w - (xmax - xmin) * self.scale) / 2 - xmin * self.scale,
                       (h - (ymax - ymin) * self.scale) / 2 - ymin * self.scale]
        self.Refresh(False)

    def world_to_screen(self, x, y):
        return x * self.scale + self.offset[0], y * self.scale + self.offset[1]

    def screen_to_world(self, x, y):
        return (x - self.offset[0]) / self.scale, (y - self.offset[1]) / self.scale

    def _board_bounds(self, margin=1.5):
        key = (self._revision, margin)
        cached = self._bounds_cache
        if cached is not None and cached[0] == key:
            return cached[1]
        box = (self.layout or {}).get('bounds_mm') or _bbox((self.layout or {}).get('outline', []))
        boxes = [box] + [bounds for bounds in self._pad_boxes.values() if bounds]
        value = (min(b[0] for b in boxes) - margin, min(b[1] for b in boxes) - margin,
                 max(b[2] for b in boxes) + margin, max(b[3] for b in boxes) + margin)
        self._bounds_cache = (key, value)
        return value

    def _world_scale(self):
        """Pixels per millimetre of the whole-board bitmap."""
        if self._world_scale_value is not None:
            return self._world_scale_value
        xmin, ymin, xmax, ymax = self._board_bounds()
        limit = getattr(self, 'world_limit', WORLD_BITMAP_LIMIT)
        self._world_scale_value = min(limit / max(xmax - xmin, 1e-6),
                                      limit / max(ymax - ymin, 1e-6))
        return self._world_scale_value

    def _world_is_sharp(self):
        """True while the whole-board bitmap is at least as detailed as the screen.

        The world bitmap is drawn with the same vector geometry, so when it has
        at least one pixel per screen pixel (scaled by WORLD_SHARP_RATIO) it is
        a crisp supersampled image and a gesture never has to switch to a vector frame
        on release.  Zoomed in further, the vector renderer takes over.
        """
        return self.scale <= self._world_scale() * WORLD_SHARP_RATIO

    def _ensure_world_bitmap(self):
        """Render the whole board once, independent of the current view.

        Used only while it is supersampled or 1:1 (see ``_world_is_sharp``), so
        zooming out never reveals an area the previous screen frame did not
        cover and panning stays sharp without a release redraw.  It is rebuilt
        only when the layer or the drawn object classes change.
        """
        if not self.layout:
            return None
        key = (self._revision, self.layer, bool(self._overlay), bool(self.show_zones),
               bool(self.show_tracks), bool(self.show_vias), bool(self.show_drawings),
               getattr(self, 'world_limit', WORLD_BITMAP_LIMIT))
        if self._world_bitmap is not None and self._world_key == key:
            return self._world_bitmap
        xmin, ymin, xmax, ymax = self._board_bounds()
        width_mm = max(xmax - xmin, 1e-6)
        height_mm = max(ymax - ymin, 1e-6)
        limit = getattr(self, 'world_limit', WORLD_BITMAP_LIMIT)
        scale = min(limit / width_mm, limit / height_mm)
        width = max(1, int(round(width_mm * scale)))
        height = max(1, int(round(height_mm * scale)))
        bitmap = wx.Bitmap(width, height, 32)
        memory = wx.MemoryDC(bitmap)
        memory.SetBackground(wx.Brush(BACKGROUND))
        memory.Clear()
        gc = wx.GraphicsContext.Create(memory)
        saved_scale, saved_offset = self.scale, list(self.offset)
        try:
            self.scale = scale
            self.offset = [-xmin * scale, -ymin * scale]
            gc.SetAntialiasMode(wx.ANTIALIAS_DEFAULT)
            self._draw_base(gc, clip=(xmin, ymin, xmax, ymax))
        finally:
            self.scale, self.offset = saved_scale, saved_offset
            del gc
            memory.SelectObject(wx.NullBitmap)
        self._world_bitmap = bitmap
        self._world_view = (xmin, ymin, xmax, ymax)
        self._world_key = key
        return bitmap

    def _prebuild_world_bitmap(self):
        try:
            if self.IsBeingDeleted():
                return
            self._ensure_world_bitmap()
        except RuntimeError:
            # The canvas can be gone before a queued prebuild runs.
            pass

    def _invalidate_world(self):
        self._world_bitmap = None
        self._world_key = None

    def _schedule_world_prebuild(self):
        wx.CallAfter(self._prebuild_world_bitmap)

    def _view_clip(self, w, h, margin_px=8):
        """World rectangle that can affect a w x h viewport, including strokes."""
        pad = margin_px / max(self.scale, 1e-9)
        return ((0 - self.offset[0]) / self.scale - pad,
                (0 - self.offset[1]) / self.scale - pad,
                (w - self.offset[0]) / self.scale + pad,
                (h - self.offset[1]) / self.scale + pad)

    def _base_key(self, w, h):
        return (self._revision, self.layer, bool(self._overlay), bool(self.show_zones),
                bool(self.show_tracks), bool(self.show_vias), bool(self.show_drawings),
                int(w), int(h), self.scale, self._world_is_sharp())

    def _render_base_cache(self, w, h):
        """Render the screen-resolution base cache around the current viewport.

        The cache covers the viewport plus VIEW_CACHE_MARGIN pixels on every
        side.  While zoomed out it is a fast downscale of the whole-board
        bitmap; zoomed in it is rendered from cached vectors.  Panning within
        the margin shifts the cached bitmap by whole pixels, and drawing it to
        the window is a 1:1 blit, avoiding slow vector/stretch drawing directly
        into the X11 window surface.
        """
        margin = VIEW_CACHE_MARGIN
        width, height = int(w) + 2 * margin, int(h) + 2 * margin
        world = None
        if self._world_is_sharp():
            world = self._ensure_world_bitmap()
            if world is None:
                self._cache_key = None
                return False
        bitmap = self._bitmap
        if bitmap is None or tuple(bitmap.GetSize()) != (width, height):
            bitmap = wx.Bitmap(width, height, 32)
            self._bitmap = bitmap
        memory = wx.MemoryDC(bitmap)
        memory.SetBackground(wx.Brush(BACKGROUND))
        memory.Clear()
        saved = self.offset
        anchor_x, anchor_y = saved[0], saved[1]
        try:
            self.offset = [anchor_x + margin, anchor_y + margin]
            if world is not None:
                self._blit_world(memory, width, height, world)
            else:
                gc = wx.GraphicsContext.Create(memory)
                if gc is not None:
                    gc.SetAntialiasMode(wx.ANTIALIAS_DEFAULT)
                    clip = ((-self.offset[0]) / self.scale, (-self.offset[1]) / self.scale,
                            (width - self.offset[0]) / self.scale,
                            (height - self.offset[1]) / self.scale)
                    self._draw_base(gc, clip=clip)
                    del gc
        finally:
            self.offset = saved
            memory.SelectObject(wx.NullBitmap)
        self._bitmap_view = (self.scale, anchor_x, anchor_y, int(w), int(h))
        self._cache_key = self._base_key(w, h)
        return True

    def _base_source(self, w, h, render=True):
        """Return (bitmap, source_x, source_y) for the cached sharp base.

        With render=False this only reports whether the existing cache already
        covers the current view, so the gesture path never renders vectors.
        """
        if not self.layout:
            return None
        if self._bitmap is None or self._bitmap_view is None or \
                self._cache_key != self._base_key(w, h):
            if not render:
                return None
            if not self._render_base_cache(w, h):
                return None
        old_scale, anchor_x, anchor_y, _, _ = self._bitmap_view
        dx = self.offset[0] - anchor_x
        dy = self.offset[1] - anchor_y
        if old_scale != self.scale or abs(dx - round(dx)) > 1e-6 or abs(dy - round(dy)) > 1e-6:
            if not render:
                return None
            if not self._render_base_cache(w, h):
                return None
            dx = dy = 0.
        dx, dy = int(round(dx)), int(round(dy))
        source_x = VIEW_CACHE_MARGIN - dx
        source_y = VIEW_CACHE_MARGIN - dy
        cache_w, cache_h = self._bitmap.GetSize()
        if source_x < 0 or source_y < 0 or source_x + w > cache_w or source_y + h > cache_h:
            if not render:
                return None
            if not self._scroll_base_cache(w, h, dx, dy):
                if not self._render_base_cache(w, h):
                    return None
            source_x = source_y = VIEW_CACHE_MARGIN
        return self._bitmap, source_x, source_y

    def _scroll_base_cache(self, w, h, dx, dy):
        """Reuse a vector base cache across a pan beyond its margin.

        The existing cache is shifted by whole pixels into the spare bitmap and
        only the newly exposed strips are re-rendered from cached vectors.  This
        keeps a long high-zoom pan smooth: a strip costs a few milliseconds,
        while a full base rebuild would cost two to three times more and drop a
        frame each time the view crosses the overscan margin.  Low-zoom frames
        and non-integer or unusually large pans fall back to a full rebuild.
        """
        if self._world_is_sharp() or self._bitmap is None or self._bitmap_view is None:
            return False
        old_scale, anchor_x, anchor_y, old_w, old_h = self._bitmap_view
        if old_scale != self.scale or int(old_w) != int(w) or int(old_h) != int(h):
            return False
        if abs(dx) > 2 * VIEW_CACHE_MARGIN or abs(dy) > 2 * VIEW_CACHE_MARGIN:
            return False
        old_bitmap = self._bitmap
        cw, ch = old_bitmap.GetSize()
        # Old content maps to new cache pixels shifted by (dx, dy).
        dst_x0, dst_x1 = max(0, dx), min(cw, cw + dx)
        dst_y0, dst_y1 = max(0, dy), min(ch, ch + dy)
        if dst_x1 - dst_x0 < int(w) // 2 or dst_y1 - dst_y0 < int(h) // 2:
            return False
        regions = []
        if dst_x0 > 0:
            regions.append((0, 0, dst_x0, ch))
        if dst_x1 < cw:
            regions.append((dst_x1, 0, cw, ch))
        if dst_y0 > 0:
            regions.append((dst_x0, 0, dst_x1, dst_y0))
        if dst_y1 < ch:
            regions.append((dst_x0, dst_y1, dst_x1, ch))
        alt = self._bitmap_alt
        if alt is None or tuple(alt.GetSize()) != (cw, ch):
            alt = wx.Bitmap(cw, ch, 32)
            self._bitmap_alt = alt
        new_anchor_x, new_anchor_y = anchor_x + dx, anchor_y + dy
        memory = wx.MemoryDC(alt)
        try:
            if dst_x1 > dst_x0 and dst_y1 > dst_y0:
                source = wx.MemoryDC(old_bitmap)
                try:
                    memory.Blit(dst_x0, dst_y0, dst_x1 - dst_x0, dst_y1 - dst_y0,
                                source, dst_x0 - dx, dst_y0 - dy)
                finally:
                    source.SelectObject(wx.NullBitmap)
            memory.SetPen(wx.TRANSPARENT_PEN)
            memory.SetBrush(wx.Brush(BACKGROUND))
            for px0, py0, px1, py1 in regions:
                memory.DrawRectangle(px0, py0, px1 - px0, py1 - py0)
            offset_x = new_anchor_x + VIEW_CACHE_MARGIN
            offset_y = new_anchor_y + VIEW_CACHE_MARGIN
            saved = self.offset
            self.offset = [offset_x, offset_y]
            try:
                gc = wx.GraphicsContext.Create(memory)
                if gc is None:
                    return False
                try:
                    gc.SetAntialiasMode(wx.ANTIALIAS_DEFAULT)
                    for px0, py0, px1, py1 in regions:
                        if px1 <= px0 or py1 <= py0:
                            continue
                        world = ((px0 - offset_x) / self.scale, (py0 - offset_y) / self.scale,
                                 (px1 - offset_x) / self.scale, (py1 - offset_y) / self.scale)
                        gc.PushState()
                        try:
                            gc.Clip(px0, py0, px1 - px0, py1 - py0)
                            self._draw_base(gc, clip=world)
                        finally:
                            gc.PopState()
                finally:
                    del gc
            finally:
                self.offset = saved
        finally:
            memory.SelectObject(wx.NullBitmap)
        self._bitmap = alt
        self._bitmap_alt = old_bitmap
        self._bitmap_view = (self.scale, new_anchor_x, new_anchor_y, int(w), int(h))
        return True

    def zoom_at(self, screen_x, screen_y, multiplier):
        x, y = self.screen_to_world(screen_x, screen_y)
        self.scale = min(5000., max(.05, self.scale * multiplier))
        self.offset = [screen_x - x * self.scale, screen_y - y * self.scale]
        self.Refresh(False)

    def set_overlay(self, values2D, valid2D, units, origin, cell, scale=None, opacity=.65,
                    ramp=None):
        values = np.asarray(values2D, dtype=float)
        valid = np.asarray(valid2D, dtype=bool) & np.isfinite(values)
        if values.ndim != 2 or valid.shape != values.shape:
            raise ValueError('Overlay values and validity must be equally sized 2D arrays.')
        if not math.isfinite(float(cell)) or float(cell) <= 0:
            raise ValueError('Heatmap cell size must be positive.')
        finite = values[valid]
        low, high = (tuple(float(v) for v in scale) if scale is not None else
                     (float(finite.min()), float(finite.max())) if finite.size else (0., 1.))
        self._ramp = colormap.valid_ramp(ramp or self._ramp)
        first_overlay = not self._overlay
        self._overlay = {'values': values.copy(), 'valid': valid.copy(), 'units': units,
                         'origin': tuple(origin), 'cell': float(cell),
                         'scale': (low, high), 'opacity': max(0., min(1., float(opacity))),
                         'ramp': self._ramp}
        self._rebuild_overlay()
        if first_overlay:
            # Pad fills differ under a map, so the board bitmap is rebuilt once
            # when a result first appears (not on every opacity change).
            self._invalidate_world()
            self._cache_key = None
            self._schedule_world_prebuild()

    def _rebuild_overlay(self):
        info = self._overlay
        if not info:
            self._overlay_bitmap = None
            self._overlay_image = None
            self._overlay_rgb = None
            self._overlay_alpha = None
            self._overlay_sub = None
            self._overlay_sub_key = None
            self.Refresh(False)
            return
        rgb = colormap.colorize(info['values'], info['valid'], info['scale'][0],
                                info['scale'][1], info['ramp'])
        alpha = np.ascontiguousarray(
            info['valid'] * round(255 * info['opacity']), dtype=np.uint8)
        image = wx.Image(rgb.shape[1], rgb.shape[0])
        image.SetData(rgb.tobytes())
        image.SetAlpha(alpha.tobytes())
        self._overlay_image = image
        self._overlay_rgb = rgb
        self._overlay_alpha = alpha
        self._overlay_sub = None
        self._overlay_sub_key = None
        self._overlay_bitmap = wx.Bitmap(image)
        self.Refresh(False)

    def set_ramp(self, ramp):
        """Recolour the stored overlay without repeating the solve."""
        self._ramp = colormap.valid_ramp(ramp)
        if self._overlay:
            self._overlay['ramp'] = self._ramp
            self._rebuild_overlay()

    def ApplyPalette(self, palette):
        set_palette(palette)
        self._invalidate_world()
        self.SetOwnBackgroundColour(BACKGROUND)
        self.SetOwnForegroundColour(TEXT)
        self._cache_key = None
        self._bitmap = None
        self._bitmap_view = None
        self._top_cache = None
        self._schedule_world_prebuild()
        if self._overlay:
            self._rebuild_overlay()
        self.Refresh(False)

    def clear_overlay(self):
        if self._overlay is not None:
            self._overlay = None
            self._overlay_bitmap = None
            self._overlay_image = None
            self._overlay_rgb = None
            self._overlay_alpha = None
            self._overlay_sub = None
            self._overlay_sub_key = None
            self._invalidate_world()
            self._cache_key = None
            self._schedule_world_prebuild()
        self.Refresh(False)

    def clear(self):
        """Reset layout/results without emitting a selection callback."""
        self.set_layout(None)

    def overlay_value(self, x, y):
        if not self._overlay:
            return None
        info = self._overlay
        col = math.floor((x - info['origin'][0]) / info['cell'])
        row = math.floor((y - info['origin'][1]) / info['cell'])
        values = info['values']
        if 0 <= row < values.shape[0] and 0 <= col < values.shape[1] and info['valid'][row, col]:
            return float(values[row, col]), info['units']
        return None

    def _visible_layers(self):
        if not self.layout:
            return []
        return list(range(len(self.layout.get('layers', [])))) if self.layer < 0 else [self.layer]

    def _pad_shapes(self, pad):
        shapes = pad.get('polygons_by_layer', {})
        return [poly for layer in self._visible_layers() for poly in shapes.get(str(layer), shapes.get(layer, []))]

    def _footprint_hit(self, x, y):
        """Prefer the smallest visible body under the pointer, never its neighbours."""
        if not self.preferred_net:
            return None
        last = len(self.layout.get('layers', [])) - 1
        # Component bodies live on outer layers. In an internal copper view a
        # broad footprint box must not steal clicks from an exposed trace/zone.
        if self.layer not in (-1, 0, last):
            return None
        candidates = []
        for fp in self.layout.get('footprints', []):
            side = int(fp.get('layer_index', 0))
            if self.layer >= 0 and side != self.layer:
                continue
            box = fp.get('box_mm')
            if not box or len(box) != 4 or not _near_box(x, y, box):
                continue
            area = max(0., box[2] - box[0]) * max(0., box[3] - box[1])
            candidates.append((area, side, str(fp.get('reference', '')), fp))
        if not candidates:
            return None
        _, _, reference, fp = min(candidates, key=lambda item: item[:3])
        pad_ids = [pid for pid in self._pads_by_reference.get(reference, [])
                   if self._pad_by_id[pid].get('net') == self.preferred_net
                   and self._pad_shapes(self._pad_by_id[pid])]
        return {'type': 'footprint', 'reference': reference, 'net': self.preferred_net,
                'pad_ids': pad_ids, 'x_mm': x, 'y_mm': y}

    def hit_test(self, x, y, heat=False):
        """Return a pad or a physically valid copper/board point, without mutation."""
        if not self.layout:
            return None
        candidates = self._pad_by_id.items()
        if self.layer < 0:
            candidates = sorted(candidates, key=lambda item: min(item[1].get('layers') or [999]))
        for pid, pad in candidates:
            shapes = self._pad_shapes(pad)
            # A plated pad is a logical terminal, including its displayed drill
            # centre. The solver uses its actual annular copper cells, not the
            # drill position. NPTH holes have no selectable pad record.
            if shapes and _near_box(x, y, self._pad_boxes[pid]) and (
                    point_in_polygons(x, y, shapes) or point_in_polygons(x, y, pad.get('hole_polygons', []))):
                return {'type': 'pad', 'pad': pad, 'pad_ids': [pid], 'x_mm': x, 'y_mm': y}
        if not heat:
            footprint = self._footprint_hit(x, y)
            if footprint is not None:
                return footprint
        visible = self._visible_layers()
        for via in self.layout.get('vias', []) if self.show_vias else []:
            layers = [int(v) for v in via.get('layers', []) if int(v) in visible]
            if not layers:
                continue
            dx, dy = x - via['x_mm'], y - via['y_mm']
            radius, hole = float(via.get('diameter_mm', 0)) / 2, float(via.get('drill_mm', 0)) / 2
            if dx * dx + dy * dy <= radius * radius:
                # A click in a displayed drill hole is anchored to the actual
                # plated annulus, never to a non-conductive centre grid cell.
                distance = math.hypot(dx, dy)
                if distance <= hole + 1e-9:
                    angle = math.atan2(dy, dx) if distance else 0.
                    anchor = (hole + radius) / 2
                    x, y = via['x_mm'] + anchor * math.cos(angle), via['y_mm'] + anchor * math.sin(angle)
                return {'type': 'point', 'net': via.get('net', ''), 'layer': layers[0],
                        'x_mm': x, 'y_mm': y, 'via': via}
        if point_in_polygons(x, y, self.layout.get('holes', [])):
            return None
        for layer in visible:
            if layer >= len(self._copper):
                continue
            for item, box in reversed(self._copper[layer]):
                if (item.get('kind') in ('zone', 'zone_outline') and not self.show_zones
                        or item.get('kind', 'track') not in ('zone', 'zone_outline') and not self.show_tracks):
                    continue
                if item.get('net') and _near_box(x, y, box) and point_in_polygons(x, y, item.get('polygons', [])):
                    return {'type': 'point', 'net': item['net'], 'layer': layer, 'x_mm': x, 'y_mm': y}
        if heat and point_in_polygons(x, y, self.layout.get('outline', [])):
            return {'type': 'point', 'net': '', 'layer': max(0, self.layer), 'x_mm': x, 'y_mm': y}
        return None

    def _make_point(self, hit):
        return {'identifier': 'point:' + uuid.uuid4().hex, 'net': hit.get('net', ''),
                'layer': hit.get('layer', max(0, self.layer)), 'x_mm': hit['x_mm'], 'y_mm': hit['y_mm']}

    def _click(self, event):
        self.SetFocus()
        sx, sy = event.GetPosition()
        shift = bool(getattr(event, 'ShiftDown', lambda: False)())
        if shift and self.mode == 'select' and self.layout:
            # Shift-drag is a marquee; panning stays on the middle/right buttons.
            self._marquee = (sx, sy, sx, sy)
            self._marquee_add = event.ControlDown()
            if not self.HasCapture():
                self.CaptureMouse()
            self.SetCursor(wx.Cursor(wx.CURSOR_CROSS))
            self.Refresh(False)
            return
        if self.on_marker and not event.ControlDown():
            for mx, my, marker in reversed(self._marker_hits):
                if math.hypot(sx - mx, sy - my) < 11:
                    self.on_marker(marker.get('id'))
                    return
        x, y = self.screen_to_world(sx, sy)
        hit = self.hit_test(x, y, heat=self.mode == 'heat')
        points = []
        if hit and hit['type'] in ('pad', 'footprint'):
            pad_ids = hit['pad_ids']
            if event.ControlDown():
                # A component body adds/removes its matching pads as one group.
                # Direct pad clicks still toggle exactly the clicked terminal.
                if pad_ids and all(pid in self.selected for pid in pad_ids):
                    self.selected = [pid for pid in self.selected if pid not in pad_ids]
                else:
                    self.selected.extend(pid for pid in pad_ids if pid not in self.selected)
            else:
                self.selected = list(pad_ids)
        elif event.ControlDown():
            # Empty space, copper and drill clicks are not pad group edits.
            # In particular do not replace an accumulated selection with a
            # newly created point terminal on an accidental Ctrl-click.
            return
        elif hit:
            self.selected = []
            points = [self._make_point(hit)]
        elif not event.ControlDown():
            self.selected = []
        self.Refresh(False)
        if self.on_pick:
            self.on_pick({'pad_ids': list(self.selected), 'points': points,
                          'kind': 'select' if event.ControlDown() else self.mode,
                          'reference': hit.get('reference') if hit else None,
                          'auto_matched': bool(hit and hit['type'] == 'footprint'),
                          'x_mm': x, 'y_mm': y})

    def _wheel(self, event):
        sx, sy = event.GetPosition()
        self.zoom_at(sx, sy, 1.22 ** (event.GetWheelRotation() / max(event.GetWheelDelta(), 1)))

    def _pan_start(self, event):
        self.SetFocus()
        self._drag = tuple(event.GetPosition())
        self._pan_origin = self._drag
        self._pan_moved = False
        if not self.HasCapture():
            self.CaptureMouse()
        self.SetCursor(wx.Cursor(wx.CURSOR_SIZING))

    def _pan_end(self, event):
        moved = self._pan_moved
        self._drag = None
        self._pan_origin = None
        self._pan_moved = False
        if self.HasCapture():
            self.ReleaseMouse()
        self.SetCursor(wx.Cursor(wx.CURSOR_ARROW if self.mode == 'select' else wx.CURSOR_CROSS))
        if not moved and self.on_context is not None:
            # A right click without dragging opens the pad actions; dragging
            # still pans, so the canvas keeps its existing gesture set.
            self.on_context(event)

    def _capture_lost(self, event):
        self._drag = None

    def _release(self, event):
        if not self._marquee:
            event.Skip()
            return
        sx, sy = event.GetPosition()
        x0, y0 = self.screen_to_world(*self._marquee[:2])
        x1, y1 = self.screen_to_world(sx, sy)
        left, right = sorted((x0, x1))
        bottom, top = sorted((y0, y1))
        hits = [identifier for identifier, pad in self._pad_by_id.items()
                if left <= pad.get('x_mm', 0) <= right and bottom <= pad.get('y_mm', 0) <= top
                and (self.layer < 0 or self.layer in pad.get('layers', []))]
        if self._marquee_add:
            self.selected = list(dict.fromkeys([*self.selected, *hits]))
        else:
            self.selected = hits
        self._marquee = None
        if self.HasCapture():
            self.ReleaseMouse()
        self.SetCursor(wx.Cursor(wx.CURSOR_ARROW if self.mode == 'select' else wx.CURSOR_CROSS))
        self.Refresh(False)
        if self.on_pick:
            self.on_pick({'pad_ids': list(self.selected), 'points': [], 'kind': 'select',
                          'reference': None, 'auto_matched': False, 'x_mm': x1, 'y_mm': y1})

    def _motion(self, event):
        sx, sy = event.GetPosition()
        if self._marquee is not None:
            start_x, start_y = self._marquee[:2]
            self._marquee = (start_x, start_y, sx, sy)
            self.Refresh(False)
            return
        if self._drag is not None:
            if self._pan_origin is not None and \
                    abs(sx - self._pan_origin[0]) + abs(sy - self._pan_origin[1]) > 3:
                self._pan_moved = True
            self.offset[0] += sx - self._drag[0]
            self.offset[1] += sy - self._drag[1]
            self._drag = (sx, sy)
            self.Refresh(False)
            return
        x, y = self.screen_to_world(sx, sy)
        hit = self.hit_test(x, y)
        text = f'X {x:.3f} mm   Y {y:.3f} mm'
        if hit and hit['type'] == 'pad':
            pad = hit['pad']
            parts = [pad.get('label', pad['identifier']),
                     pad.get('net') or self._tr('No net', 'Ağ yok')]
            role = self._pad_role_names.get(pad.get('identifier'))
            if role:
                parts.append(role)
            text = '   '.join(parts) + f'\nX {x:.3f} mm   Y {y:.3f} mm'
        elif hit:
            if hit['type'] == 'footprint':
                group = self._tr('matching pads', 'eşleşen pad')
                text = f"{hit['reference']} · {len(hit['pad_ids'])} {group} · {hit['net']}\n" + text
            else:
                text = f"{hit.get('net', '')}\n" + text
        value = self.overlay_value(x, y)
        if value:
            text += f'\n{value[0]:.4g} {value[1]}'
        if text != self._tooltip_text:
            self.SetToolTip(text)
            self._tooltip_text = text

    def _key(self, event):
        if event.GetKeyCode() in (ord('F'), wx.WXK_HOME):
            self.fit_board()
        elif event.GetKeyCode() == wx.WXK_ESCAPE:
            self.clear_selection()
            self.set_mode('select')
            if self.on_pick:
                self.on_pick({'pad_ids': [], 'points': [], 'kind': 'select', 'cancel_tool': True})
        else:
            event.Skip()

    def _size(self, event):
        self._cache_key = None
        self.Refresh(False)
        event.Skip()

    def _path(self, gc, polygons):
        path = gc.CreatePath()
        for polygon in polygons or []:
            for ring in _contours(polygon):
                if len(ring) < 3:
                    continue
                x, y = self.world_to_screen(*ring[0][:2])
                path.MoveToPoint(x, y)
                for point in ring[1:]:
                    x, y = self.world_to_screen(*point[:2])
                    path.AddLineToPoint(x, y)
                path.CloseSubpath()
        return path

    def _draw_polygons(self, gc, polygons, fill, stroke=None, width=.5):
        if not polygons:
            return
        if fill:
            gc.SetBrush(wx.Brush(fill))
        if stroke:
            gc.SetPen(_pen(stroke, width))
        # Holes use even/odd *within* each polygon; overlapping polygons are a
        # union. In particular a PTH pad repeated on eight layers must not
        # disappear by cancelling eight identical contours in all-layer view.
        for polygon in polygons:
            path = self._path(gc, [polygon])
            if fill:
                gc.FillPath(path, wx.ODDEVEN_RULE)
            if stroke:
                gc.StrokePath(path)

    def _scaled_pen(self, gc, color, width):
        """Pen whose rendered width matches `_pen` on screen at any zoom."""
        pixels = max(1, round(width))
        return gc.CreatePen(wx.GraphicsPenInfo(wx.Colour(color)).Width(pixels / max(self.scale, 1e-9)))

    def _fill_polygons(self, gc, polygons, stroke=False):
        """Fill world-space polygons with the active brush and (optionally) pen.

        Single-ring polygons use one native DrawLines call, which fills and
        strokes in one pass.  Polygons with holes keep a path so even/odd holes
        and union semantics stay identical to `_draw_polygons`; overlapping
        PTH copies on several layers are still drawn per polygon and never
        cancel each other in all-layer view.
        """
        for polygon in polygons or []:
            rings = _contours(polygon)
            if len(rings) == 1 and len(rings[0]) >= 3:
                gc.DrawLines(rings[0], wx.ODDEVEN_RULE)
            else:
                path = gc.CreatePath()
                for ring in rings:
                    if len(ring) < 3:
                        continue
                    path.MoveToPoint(ring[0][0], ring[0][1])
                    for point in ring[1:]:
                        path.AddLineToPoint(point[0], point[1])
                    path.CloseSubpath()
                gc.FillPath(path, wx.ODDEVEN_RULE)
                if stroke:
                    gc.StrokePath(path)

    def _drawing_by_layer(self):
        """Stroke rings grouped by layer, with bounding boxes, cached per layout."""
        cached = self._drawing_cache
        if cached is not None and cached[0] == self._revision:
            return cached[1]
        drawings = (self.layout or {}).get('drawings_by_layer', {})
        if isinstance(drawings, dict):
            sequences = []
            for key, shapes in drawings.items():
                try:
                    layer = int(key)
                except (TypeError, ValueError):
                    continue
                sequences.append((layer, shapes))
        else:
            sequences = list(enumerate(drawings or []))
        layers = {}
        for layer, shapes in sequences:
            if not shapes:
                continue
            items = shapes if isinstance(shapes[0], dict) else [{'polygons': shapes}]
            entries = []
            for item in items:
                for polygon in item.get('polygons', []):
                    for ring in _contours(polygon):
                        if len(ring) >= 3:
                            entries.append((_ring_bbox(ring), ring))
            if entries:
                layers[layer] = entries
        self._drawing_cache = (self._revision, layers)
        return layers

    def _ensure_path_gc(self):
        """Keep a scratch graphics context alive for the cached paths."""
        if self._path_gc is None:
            self._path_scratch = wx.Bitmap(8, 8, 32)
            self._path_sdc = wx.MemoryDC(self._path_scratch)
            self._path_gc = wx.GraphicsContext.Create(self._path_sdc)
        return self._path_gc

    def _paths_work(self):
        """One-time self-test: cached paths must draw from another context.

        wx documents ``wx.GraphicsPath`` as renderer-specific.  GTK/Cairo,
        Windows GDI+ and macOS CoreGraphics implement reuse across contexts,
        but a backend quirk should degrade to the direct vector path instead
        of breaking every paint.
        """
        if self._paths_usable is not None:
            return self._paths_usable
        ok = False
        try:
            source = self._ensure_path_gc()
            if source is not None:
                path = source.CreatePath()
                path.MoveToPoint(0.0, 0.0)
                path.AddLineToPoint(16.0, 0.0)
                path.AddLineToPoint(0.0, 16.0)
                path.CloseSubpath()
                bitmap = wx.Bitmap(24, 24, 32)
                memory = wx.MemoryDC(bitmap)
                memory.SetBackground(wx.Brush(wx.Colour('#000000')))
                memory.Clear()
                target = wx.GraphicsContext.Create(memory)
                if target is not None:
                    target.SetBrush(wx.Brush(wx.Colour('#ffffff')))
                    target.SetPen(wx.TRANSPARENT_PEN)
                    target.Translate(2.0, 2.0)
                    target.FillPath(path, wx.ODDEVEN_RULE)
                    del target
                memory.SelectObject(wx.NullBitmap)
                image = bitmap.GetSubBitmap(wx.Rect(0, 0, 24, 24)).ConvertToImage()
                data = bytes(image.GetData())
                offset = (4 * 24 + 4) * 3
                ok = data[offset] > 200 and data[offset + 1] > 200
        except Exception:
            ok = False
        self._paths_usable = ok
        return ok

    def _fill_path(self, gc, path, polygon=None):
        try:
            gc.FillPath(path, wx.ODDEVEN_RULE)
            return True
        except Exception:
            self._paths_usable = False
            if polygon is not None:
                self._fill_polygons(gc, [polygon])
            return False

    def _stroke_path(self, gc, path, polygon=None, ring=None):
        try:
            gc.StrokePath(path)
            return True
        except Exception:
            self._paths_usable = False
            if ring is not None:
                gc.StrokeLines(list(ring) + [ring[0]])
            elif polygon is not None:
                for contour in _contours(polygon):
                    if len(contour) >= 3:
                        gc.StrokeLines(contour + contour[:1])
            return False

    def _add_ring(self, path, ring):
        add = path.AddLineToPoint
        path.MoveToPoint(ring[0][0], ring[0][1])
        for point in ring[1:]:
            add(point[0], point[1])
        path.CloseSubpath()

    def _polygon_path(self, gc, polygon):
        path = gc.CreatePath()
        for ring in _contours(polygon):
            if len(ring) >= 3:
                self._add_ring(path, ring)
        return path

    def _draw_cache(self):
        """World-space paths and small lookups shared by every frame.

        A ``wx.GraphicsPath`` stores coordinates in world space and is
        transformed by the context that draws it, so one cache serves the
        whole-board bitmap, the overscan vector cache and direct vector frames
        at any zoom.  Building the native paths once avoids walking tens of
        thousands of vertices from Python on each mouse event.  Raw polygons
        stay beside each path so a backend failure can fall back to direct
        drawing.
        """
        if self._paths_usable is False:
            return None
        cached = self._path_cache
        if cached is not None and cached[0] == self._revision:
            return cached[1]
        if not self._paths_work():
            return None
        gc = self._path_gc
        try:
            cache = {'outline': [], 'holes': [], 'copper': [], 'pads': {}, 'silk': {},
                     'pad_extents': {}}
            layout = self.layout or {}
            for polygon in layout.get('outline', []):
                cache['outline'].append((_bbox([polygon]), self._polygon_path(gc, polygon), polygon))
            for polygon in layout.get('holes', []):
                cache['holes'].append((_bbox([polygon]), self._polygon_path(gc, polygon), polygon))
            for layer_items in self._copper:
                by_kind = {'zone': [], 'track': []}
                for item, box in layer_items:
                    kind = 'zone' if item.get('kind', 'track') in ('zone', 'zone_outline') else 'track'
                    polygons = [(_bbox([polygon]), self._polygon_path(gc, polygon), polygon)
                                for polygon in item.get('polygons', [])]
                    if polygons:
                        by_kind[kind].append((box, polygons))
                cache['copper'].append(by_kind)
            for pid, pad in self._pad_by_id.items():
                by_layer = {}
                shapes = pad.get('polygons_by_layer', {})
                for key, polygons in shapes.items():
                    try:
                        layer = int(key)
                    except (TypeError, ValueError):
                        continue
                    by_layer[layer] = [(_bbox([polygon]), self._polygon_path(gc, polygon), polygon)
                                       for polygon in polygons]
                cache['pads'][pid] = by_layer
            for layer, entries in self._drawing_by_layer().items():
                rings = []
                for box, ring in entries:
                    path = gc.CreatePath()
                    self._add_ring(path, ring)
                    rings.append((box, path, ring))
                cache['silk'][layer] = rings
        except Exception:
            self._paths_usable = False
            self._path_cache = None
            return None
        self._path_cache = (self._revision, cache)
        return cache

    def _draw_base(self, gc, clip=None):
        """Draw the static board layer.

        Geometry is built in world millimetres and transformed once by the
        graphics context, so no Python transform runs per vertex and each
        polygon costs one native call.  `clip` is an optional world rectangle:
        objects outside it are skipped, which makes zoomed-in sharp frames much
        cheaper while the whole-board render passes its full bounds.
        """
        if not self.layout:
            return
        gc.PushState()
        try:
            gc.Translate(self.offset[0], self.offset[1])
            gc.Scale(self.scale, self.scale)
            self._draw_base_world(gc, clip)
        finally:
            gc.PopState()

    def _draw_base_world(self, gc, clip):
        cache = self._draw_cache()
        if cache is None:
            return self._draw_base_world_direct(gc, clip)
        outline = cache['outline']
        if outline and (clip is None or any(_box_in_clip(box, clip) for box, _, _ in outline)):
            gc.SetBrush(wx.Brush(wx.Colour(BOARD)))
            gc.SetPen(self._scaled_pen(gc, OUTLINE, 1.2))
            for box, path, polygon in outline:
                if clip is not None and not _box_in_clip(box, clip):
                    continue
                self._fill_path(gc, path, polygon)
                self._stroke_path(gc, path, polygon)
        visible = self._visible_layers()
        visible_set = set(visible)
        for kind in ('zone', 'track'):
            if kind == 'zone' and not self.show_zones or kind == 'track' and not self.show_tracks:
                continue
            for layer in reversed(visible):
                if layer >= len(cache['copper']):
                    continue
                # Layer red/green must not resemble numerical hot/cold values
                # on copper outside the active result mask.
                c = wx.Colour('#687680' if self._overlay else LAYER_COLORS[layer % len(LAYER_COLORS)])
                c.Set(c.Red(), c.Green(), c.Blue(), (85 if self.layer < 0 else 130) if kind == 'zone' else 230)
                gc.SetBrush(wx.Brush(c))
                gc.SetPen(wx.TRANSPARENT_PEN)
                for box, polygons in cache['copper'][layer][kind]:
                    if clip is not None and not _box_in_clip(box, clip):
                        continue
                    for pbox, path, polygon in polygons:
                        if clip is not None and not _box_in_clip(pbox, clip):
                            continue
                        self._fill_path(gc, path, polygon)
        gc.SetBrush(wx.Brush(wx.Colour('#89969c' if self._overlay else '#b6c5ad')))
        gc.SetPen(self._scaled_pen(gc, '#bec8cd' if self._overlay else '#e2dab0', .4))
        for pid in self._pad_by_id:
            if clip is not None and not _box_in_clip(self._pad_boxes.get(pid, (0, 0, 0, 0)), clip):
                continue
            by_layer = cache['pads'].get(pid, {})
            for layer in visible:
                for pbox, path, polygon in by_layer.get(layer, ()):
                    if clip is not None and not _box_in_clip(pbox, clip):
                        continue
                    self._fill_path(gc, path, polygon)
                    self._stroke_path(gc, path, polygon)
        if self.show_drawings:
            gc.SetBrush(wx.TRANSPARENT_BRUSH)
            gc.SetPen(self._scaled_pen(gc, '#b5c6d0', .8))
            for layer in visible:
                for box, path, ring in cache['silk'].get(layer, ()):
                    if clip is not None and not _box_in_clip(box, clip):
                        continue
                    self._stroke_path(gc, path, ring=ring)
        # Vias are kept as real holes above copper rather than painted as solid
        # discs, retaining visible annuli on every connected layer.
        via_brush = wx.Colour('#89969c' if self._overlay else '#8cae96')
        if self.show_vias:
            annulus_pen = self._scaled_pen(gc, '#d0d6bc', .6)
            annulus_brush = wx.Brush(via_brush)
            hole_brush = wx.Brush(BACKGROUND)
            for via in self.layout.get('vias', []):
                if not any(int(layer) in visible_set for layer in via.get('layers', [])):
                    continue
                x_mm, y_mm = via['x_mm'], via['y_mm']
                diameter = max(1. / self.scale, via.get('diameter_mm', 0))
                drill = max(.6 / self.scale, via.get('drill_mm', 0))
                if clip is not None and (
                        x_mm + diameter / 2 < clip[0] or x_mm - diameter / 2 > clip[2] or
                        y_mm + diameter / 2 < clip[1] or y_mm - diameter / 2 > clip[3]):
                    continue
                gc.SetPen(annulus_pen)
                gc.SetBrush(annulus_brush)
                gc.DrawEllipse(x_mm - diameter / 2, y_mm - diameter / 2, diameter, diameter)
                gc.SetPen(wx.TRANSPARENT_PEN)
                gc.SetBrush(hole_brush)
                gc.DrawEllipse(x_mm - drill / 2, y_mm - drill / 2, drill, drill)
        gc.SetPen(wx.TRANSPARENT_PEN)
        gc.SetBrush(wx.Brush(wx.Colour(BACKGROUND)))
        for box, path, polygon in cache['holes']:
            if clip is not None and not _box_in_clip(box, clip):
                continue
            self._fill_path(gc, path, polygon)

    def _draw_top(self, gc, clip=None):
        """Draw the complete top layer directly (static + dynamic)."""
        self._marker_hits = []
        if not self.layout:
            return
        cache = self._draw_cache()
        if cache is None:
            return self._draw_top_direct(gc, clip)
        self._draw_top_static(gc, clip, cache)
        self._draw_top_dynamic(gc, clip, cache)

    def _draw_top_static(self, gc, clip, cache):
        """Draw top-layer objects that only change with layout, layer, zoom or visibility.

        Outline, holes, via drills, pad outlines (when a map is shown), pad
        numbers and references are rendered into a screen-resolution cache by
        ``_top_source``; role tints, selection outlines and markers stay live
        in ``_draw_top_dynamic``.
        """
        visible = self._visible_layers()
        overlay_on = bool(self._overlay)
        visible_pads = [pid for pid in self._pad_by_id
                        if clip is None or _box_in_clip(self._pad_boxes.get(pid, (0, 0, 0, 0)), clip)]

        # Cached paths are stored in board millimetres, so stroke them under the
        # same world transform as the base layer.
        gc.PushState()
        try:
            gc.Translate(self.offset[0], self.offset[1])
            gc.Scale(self.scale, self.scale)
            gc.SetBrush(wx.TRANSPARENT_BRUSH)
            gc.SetPen(self._scaled_pen(gc, OUTLINE, 1.2))
            for box, path, polygon in cache['outline']:
                if clip is not None and not _box_in_clip(box, clip):
                    continue
                self._stroke_path(gc, path, polygon)
            gc.SetBrush(wx.Brush(wx.Colour(BACKGROUND)))
            gc.SetPen(self._scaled_pen(gc, OUTLINE, .7))
            for box, path, polygon in cache['holes']:
                if clip is not None and not _box_in_clip(box, clip):
                    continue
                self._fill_path(gc, path, polygon)
                self._stroke_path(gc, path, polygon)
            if overlay_on and visible_pads:
                gc.SetBrush(wx.TRANSPARENT_BRUSH)
                gc.SetPen(self._scaled_pen(gc, PAD, .5))
                for pid in visible_pads:
                    by_layer = cache['pads'].get(pid, {})
                    for layer in visible:
                        for pbox, path, polygon in by_layer.get(layer, ()):
                            if clip is not None and not _box_in_clip(pbox, clip):
                                continue
                            self._stroke_path(gc, path, polygon)
        finally:
            gc.PopState()

        # Screen-space details are positioned with world_to_screen.
        visible_set = set(visible)
        if self.show_vias:
            via_pen = _pen(VIA, .6)
            hole_brush = wx.Brush(BACKGROUND)
            visible_vias = []
            for via in self.layout.get('vias', []):
                if not any(int(layer) in visible_set for layer in via.get('layers', [])):
                    continue
                if clip is not None:
                    radius = max(1., via.get('diameter_mm', 0) * self.scale) / self.scale
                    if not (clip[0] - radius <= via['x_mm'] <= clip[2] + radius and
                            clip[1] - radius <= via['y_mm'] <= clip[3] + radius):
                        continue
                x, y = self.world_to_screen(via['x_mm'], via['y_mm'])
                visible_vias.append((x, y, max(.6, via.get('drill_mm', 0) * self.scale)))
            gc.SetBrush(hole_brush)
            gc.SetPen(via_pen)
            if len(visible_vias) > 64:
                path = gc.CreatePath()
                for x, y, drill in visible_vias:
                    path.AddCircle(x, y, drill / 2)
                gc.FillPath(path, wx.WINDING_RULE)
                gc.StrokePath(path)
            else:
                for x, y, drill in visible_vias:
                    gc.DrawEllipse(x - drill / 2, y - drill / 2, drill, drill)
        if self.show_pad_numbers and self.scale >= 22:
            number_font = wx.Font(7, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD)
            extents = cache['pad_extents']
            numbers = []
            for pid in visible_pads:
                by_layer = cache['pads'].get(pid, {})
                if not any(by_layer.get(layer) for layer in visible):
                    continue
                pad = self._pad_by_id[pid]
                number = str(pad.get('number', ''))
                if not number:
                    continue
                in_hole = point_in_polygons(pad['x_mm'], pad['y_mm'], pad.get('hole_polygons', []))
                x, y = self.world_to_screen(pad['x_mm'], pad['y_mm'])
                extent = extents.get(number)
                if extent is None:
                    gc.SetFont(number_font, wx.Colour('#10202b'))
                    extent = gc.GetTextExtent(number)
                    extents[number] = extent
                numbers.append((number, x - extent[0] / 2, y - extent[1] / 2, bool(in_hole)))
            for in_hole, colour in ((False, '#10202b'), (True, '#f2f6ef')):
                subset = [item for item in numbers if item[3] is in_hole]
                if not subset:
                    continue
                gc.SetFont(number_font, wx.Colour(colour))
                for number, x, y, _ in subset:
                    gc.DrawText(number, x, y)
        if self.show_references:
            gc.SetFont(wx.Font(9, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD), wx.Colour(TEXT))
            for fp in self.layout.get('footprints', []):
                if self.layer in (0, len(self.layout.get('layers', [])) - 1) and fp.get('layer_index', 0) != self.layer:
                    continue
                if clip is not None:
                    box = fp.get('box_mm')
                    if box and len(box) == 4:
                        if not _box_in_clip(box, clip):
                            continue
                    elif not _near_box(fp.get('x_mm', 0), fp.get('y_mm', 0), clip, 1.):
                        continue
                x, y = self.world_to_screen(fp.get('x_mm', 0), fp.get('y_mm', 0))
                gc.DrawText(fp.get('reference', ''), x + 3, y + 3)

    def _draw_top_dynamic(self, gc, clip, cache):
        """Draw selection outlines, role tints and markers above the cached top."""
        self._marker_hits = []
        if not self.layout:
            return
        visible = self._visible_layers()
        role_pids = [pid for pid in self._pad_roles if pid in self._pad_by_id] if self.show_markers else []
        selected_pids = [pid for pid in self.selected if pid in self._pad_by_id]
        if role_pids or selected_pids:
            gc.PushState()
            try:
                gc.Translate(self.offset[0], self.offset[1])
                gc.Scale(self.scale, self.scale)
                selected_pen = self._scaled_pen(gc, SELECTION, 2.2)
                for pid in role_pids:
                    colour = self._pad_roles.get(pid)
                    if not colour:
                        continue
                    if clip is not None and not _box_in_clip(self._pad_boxes.get(pid, (0, 0, 0, 0)), clip):
                        continue
                    by_layer = cache['pads'].get(pid, {})
                    tint = wx.Colour(colour)
                    tint.Set(tint.Red(), tint.Green(), tint.Blue(), 95)
                    gc.SetBrush(wx.Brush(tint))
                    gc.SetPen(self._scaled_pen(gc, colour, 1.4))
                    for layer in visible:
                        for pbox, path, polygon in by_layer.get(layer, ()):
                            if clip is not None and not _box_in_clip(pbox, clip):
                                continue
                            self._fill_path(gc, path, polygon)
                            self._stroke_path(gc, path, polygon)
                for pid in selected_pids:
                    if clip is not None and not _box_in_clip(self._pad_boxes.get(pid, (0, 0, 0, 0)), clip):
                        continue
                    by_layer = cache['pads'].get(pid, {})
                    gc.SetBrush(wx.TRANSPARENT_BRUSH)
                    gc.SetPen(selected_pen)
                    for layer in visible:
                        for pbox, path, polygon in by_layer.get(layer, ()):
                            if clip is not None and not _box_in_clip(pbox, clip):
                                continue
                            self._stroke_path(gc, path, polygon)
            finally:
                gc.PopState()
        if not self.show_markers:
            return
        marker_outline_pen = _pen(BACKGROUND, 2.5)
        marker_plus_pen = _pen('#ffffff', 1.2)
        marker_selected_pen = _pen(SELECTION, 2)
        for marker in self.markers:
            positions = []
            for pid in marker.get('pad_ids', []):
                pad = self._pad_by_id.get(pid)
                if pad and (self.layer < 0 or self.layer in pad.get('layers', [])):
                    positions.append((pad['x_mm'], pad['y_mm']))
            for point in marker.get('points', []):
                if self.layer < 0 or int(point.get('layer', 0)) == self.layer:
                    positions.append((point['x_mm'], point['y_mm']))
            if not positions and 'x_mm' in marker:
                positions = [(marker['x_mm'], marker['y_mm'])]
            color = KIND_COLORS.get(marker.get('kind'), '#ffffff')
            for index, position in enumerate(positions):
                x, y = self.world_to_screen(*position)
                if marker.get('selected'):
                    gc.SetPen(marker_selected_pen)
                    gc.SetBrush(wx.TRANSPARENT_BRUSH)
                    gc.DrawEllipse(x - 10, y - 10, 20, 20)
                gc.SetPen(marker_outline_pen)
                gc.SetBrush(wx.Brush(color))
                gc.DrawEllipse(x - 7, y - 7, 14, 14)
                gc.SetPen(marker_plus_pen)
                gc.StrokeLine(x - 4, y, x + 4, y)
                if marker.get('kind') in ('source', 'V', 'heat', 'W'):
                    gc.StrokeLine(x, y - 4, x, y + 4)
                self._marker_hits.append((x, y, marker))
                if index == 0:
                    label = str(marker.get('label') or marker.get('value') or '')
                    if label:
                        gc.SetFont(wx.Font(10, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD), wx.Colour(color))
                        tw, th = gc.GetTextExtent(label)
                        gc.SetPen(wx.TRANSPARENT_PEN)
                        gc.SetBrush(wx.Brush(wx.Colour(16, 27, 39, 225)))
                        gc.DrawRoundedRectangle(x + 10, y - th / 2 - 3, tw + 10, th + 6, 3)
                        gc.DrawText(label, x + 15, y - th / 2)

    def _draw_base_world_direct(self, gc, clip):
        outline = self.layout.get('outline', [])
        if clip is None or _box_in_clip(_bbox(outline), clip):
            gc.SetBrush(wx.Brush(wx.Colour(BOARD)))
            gc.SetPen(self._scaled_pen(gc, OUTLINE, 1.2))
            self._fill_polygons(gc, outline, stroke=True)
        visible = self._visible_layers()
        visible_set = set(visible)
        for kind in ('zone', 'track'):
            if kind == 'zone' and not self.show_zones or kind == 'track' and not self.show_tracks:
                continue
            for layer in reversed(visible):
                if layer >= len(self._copper):
                    continue
                # Layer red/green must not resemble numerical hot/cold values
                # on copper outside the active result mask.
                c = wx.Colour('#687680' if self._overlay else LAYER_COLORS[layer % len(LAYER_COLORS)])
                c.Set(c.Red(), c.Green(), c.Blue(), (85 if self.layer < 0 else 130) if kind == 'zone' else 230)
                gc.SetBrush(wx.Brush(c))
                gc.SetPen(wx.TRANSPARENT_PEN)
                for item, box in self._copper[layer]:
                    if (item.get('kind', 'track') in ('zone', 'zone_outline')) != (kind == 'zone'):
                        continue
                    if clip is not None and not _box_in_clip(box, clip):
                        continue
                    self._fill_polygons(gc, item.get('polygons', []))
        gc.SetBrush(wx.Brush(wx.Colour('#89969c' if self._overlay else '#b6c5ad')))
        gc.SetPen(self._scaled_pen(gc, '#bec8cd' if self._overlay else '#e2dab0', .4))
        for pid, pad in self._pad_by_id.items():
            if clip is not None and not _box_in_clip(self._pad_boxes.get(pid, (0, 0, 0, 0)), clip):
                continue
            shapes = self._pad_shapes(pad)
            if shapes:
                self._fill_polygons(gc, shapes, stroke=True)
        if self.show_drawings:
            gc.SetBrush(wx.TRANSPARENT_BRUSH)
            gc.SetPen(self._scaled_pen(gc, '#b5c6d0', .8))
            by_layer = self._drawing_by_layer()
            for layer in visible:
                for box, ring in by_layer.get(layer, ()):
                    if clip is not None and not _box_in_clip(box, clip):
                        continue
                    gc.StrokeLines(ring + ring[:1])
        # Vias are kept as real holes above copper rather than painted as solid
        # discs, retaining visible annuli on every connected layer.
        via_brush = wx.Colour('#89969c' if self._overlay else '#8cae96')
        if self.show_vias:
            for via in self.layout.get('vias', []):
                if not any(int(layer) in visible_set for layer in via.get('layers', [])):
                    continue
                x_mm, y_mm = via['x_mm'], via['y_mm']
                diameter = max(1. / self.scale, via.get('diameter_mm', 0))
                drill = max(.6 / self.scale, via.get('drill_mm', 0))
                if clip is not None and (
                        x_mm + diameter / 2 < clip[0] or x_mm - diameter / 2 > clip[2] or
                        y_mm + diameter / 2 < clip[1] or y_mm - diameter / 2 > clip[3]):
                    continue
                gc.SetPen(self._scaled_pen(gc, '#d0d6bc', .6))
                gc.SetBrush(wx.Brush(via_brush))
                gc.DrawEllipse(x_mm - diameter / 2, y_mm - diameter / 2, diameter, diameter)
                gc.SetPen(wx.TRANSPARENT_PEN)
                gc.SetBrush(wx.Brush(BACKGROUND))
                gc.DrawEllipse(x_mm - drill / 2, y_mm - drill / 2, drill, drill)
        gc.SetPen(wx.TRANSPARENT_PEN)
        gc.SetBrush(wx.Brush(wx.Colour(BACKGROUND)))
        self._fill_polygons(gc, self.layout.get('holes', []))

    def _draw_top_direct(self, gc, clip=None):
        if not self.layout:
            return
        # Outlines and pad outlines stay visible above numerical results.
        self._draw_polygons(gc, self.layout.get('outline', []), None, wx.Colour(OUTLINE), 1.2)
        self._draw_polygons(gc, self.layout.get('holes', []), wx.Colour(BACKGROUND), wx.Colour(OUTLINE), .7)
        visible = self._visible_layers()
        for via in self.layout.get('vias', []) if self.show_vias else []:
            if not any(int(layer) in visible for layer in via.get('layers', [])):
                continue
            if clip is not None:
                radius = max(1., via.get('diameter_mm', 0) * self.scale) / self.scale
                if not (clip[0] - radius <= via['x_mm'] <= clip[2] + radius and
                        clip[1] - radius <= via['y_mm'] <= clip[3] + radius):
                    continue
            x, y = self.world_to_screen(via['x_mm'], via['y_mm'])
            drill = max(.6, via.get('drill_mm', 0) * self.scale)
            gc.SetBrush(wx.Brush(BACKGROUND))
            gc.SetPen(_pen(VIA, .6))
            gc.DrawEllipse(x - drill / 2, y - drill / 2, drill, drill)
        for pid, pad in self._pad_by_id.items():
            if clip is not None and not _box_in_clip(self._pad_boxes.get(pid, (0, 0, 0, 0)), clip):
                continue
            role_colour = self._pad_roles.get(pid) if self.show_markers else None
            if role_colour:
                tint = wx.Colour(role_colour)
                tint.Set(tint.Red(), tint.Green(), tint.Blue(), 95)
                self._draw_polygons(gc, self._pad_shapes(pad), tint,
                                    wx.Colour(role_colour), 1.4)
            if pid in self.selected or self._overlay:
                self._draw_polygons(gc, self._pad_shapes(pad), None,
                                    wx.Colour(SELECTION if pid in self.selected else PAD),
                                    2.2 if pid in self.selected else .5)
            if self.show_pad_numbers and self.scale >= 22 and self._pad_shapes(pad):
                number = str(pad.get('number', ''))
                if number:
                    in_hole = point_in_polygons(pad['x_mm'], pad['y_mm'], pad.get('hole_polygons', []))
                    gc.SetFont(wx.Font(7, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD),
                               wx.Colour('#f2f6ef' if in_hole else '#10202b'))
                    x, y = self.world_to_screen(pad['x_mm'], pad['y_mm'])
                    tw, th = gc.GetTextExtent(number)
                    gc.DrawText(number, x - tw / 2, y - th / 2)
        if self.show_references:
            gc.SetFont(wx.Font(9, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD), wx.Colour(TEXT))
            for fp in self.layout.get('footprints', []):
                if self.layer in (0, len(self.layout.get('layers', [])) - 1) and fp.get('layer_index', 0) != self.layer:
                    continue
                if clip is not None:
                    box = fp.get('box_mm')
                    if box and len(box) == 4:
                        if not _box_in_clip(box, clip):
                            continue
                    elif not _near_box(fp.get('x_mm', 0), fp.get('y_mm', 0), clip, 1.):
                        continue
                x, y = self.world_to_screen(fp.get('x_mm', 0), fp.get('y_mm', 0))
                gc.DrawText(fp.get('reference', ''), x + 3, y + 3)
        self._marker_hits = []
        if not self.show_markers:
            return
        for marker in self.markers:
            positions = []
            for pid in marker.get('pad_ids', []):
                pad = self._pad_by_id.get(pid)
                if pad and (self.layer < 0 or self.layer in pad.get('layers', [])):
                    positions.append((pad['x_mm'], pad['y_mm']))
            for point in marker.get('points', []):
                if self.layer < 0 or int(point.get('layer', 0)) == self.layer:
                    positions.append((point['x_mm'], point['y_mm']))
            if not positions and 'x_mm' in marker:
                positions = [(marker['x_mm'], marker['y_mm'])]
            color = KIND_COLORS.get(marker.get('kind'), '#ffffff')
            for index, position in enumerate(positions):
                x, y = self.world_to_screen(*position)
                if marker.get('selected'):
                    gc.SetPen(_pen(SELECTION, 2))
                    gc.SetBrush(wx.TRANSPARENT_BRUSH)
                    gc.DrawEllipse(x - 10, y - 10, 20, 20)
                gc.SetPen(_pen(BACKGROUND, 2.5))
                gc.SetBrush(wx.Brush(color))
                gc.DrawEllipse(x - 7, y - 7, 14, 14)
                gc.SetPen(_pen('#ffffff', 1.2))
                gc.StrokeLine(x - 4, y, x + 4, y)
                if marker.get('kind') in ('source', 'V', 'heat', 'W'):
                    gc.StrokeLine(x, y - 4, x, y + 4)
                self._marker_hits.append((x, y, marker))
                if index == 0:
                    label = str(marker.get('label') or marker.get('value') or '')
                    if label:
                        gc.SetFont(wx.Font(10, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD), wx.Colour(color))
                        tw, th = gc.GetTextExtent(label)
                        gc.SetPen(wx.TRANSPARENT_PEN)
                        gc.SetBrush(wx.Brush(wx.Colour(16, 27, 39, 225)))
                        gc.DrawRoundedRectangle(x + 10, y - th / 2 - 3, tw + 10, th + 6, 3)
                        gc.DrawText(label, x + 15, y - th / 2)

    def _draw_marquee(self, gc):
        if not self._marquee:
            return
        x0, y0, x1, y1 = self._marquee
        rect = wx.Rect(min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))
        if rect.width < 2 or rect.height < 2:
            return
        accent = wx.Colour(SELECTION)
        fill = wx.Colour(accent.Red(), accent.Green(), accent.Blue(), 40)
        gc.SetPen(_pen(SELECTION, 1))
        gc.SetBrush(wx.Brush(fill))
        gc.DrawRectangle(rect.x, rect.y, rect.width, rect.height)

    def _draw_legend(self, gc, width):
        if not self._overlay:
            return
        info = self._overlay
        low, high = info['scale']
        x, y = width - 118, 18
        gc.SetBrush(wx.Brush(wx.Colour(16, 27, 39, 230)))
        gc.SetPen(wx.TRANSPARENT_PEN)
        gc.DrawRoundedRectangle(x - 10, y - 7, 116, 178, 5)
        gc.SetFont(wx.Font(9, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_BOLD), wx.Colour('#e7eff6'))
        gc.DrawText(str(info['units']), x, y)
        colors = ['#c62224', '#f58020', '#f6e042', '#56d174', '#1abecd', '#1e68cf', '#162a58']
        for index, color in enumerate(colors):
            gc.SetBrush(wx.Brush(color))
            gc.DrawRectangle(x, y + 24 + index * 17, 14, 18)
        gc.DrawText(f'{high:.4g}', x + 23, y + 24)
        gc.DrawText(f'{low:.4g}', x + 23, y + 128)

    def _blit_world(self, dc, w, h, world):
        """Copy the visible part of the whole-board bitmap into `dc`."""
        if world is None or self._world_view is None:
            return False
        xmin, ymin, xmax, ymax = self._world_view
        world_scale = world.GetWidth() / max(xmax - xmin, 1e-9)
        left = (0 - self.offset[0]) / self.scale
        right = (w - self.offset[0]) / self.scale
        top = (0 - self.offset[1]) / self.scale
        bottom = (h - self.offset[1]) / self.scale
        ix0, ix1 = max(left, xmin), min(right, xmax)
        iy0, iy1 = max(top, ymin), min(bottom, ymax)
        if ix1 <= ix0 or iy1 <= iy0:
            return True
        if self.scale / world_scale >= SUBPIXEL_MIN_RATIO:
            # Safety net for configurations that raise WORLD_SHARP_RATIO above
            # one: move the visible source rectangle at fractional coordinates.
            source_x = max(0, int(math.floor((ix0 - xmin) * world_scale)))
            source_y = max(0, int(math.floor((iy0 - ymin) * world_scale)))
            source_x1 = min(world.GetWidth(), int(math.ceil((ix1 - xmin) * world_scale)))
            source_y1 = min(world.GetHeight(), int(math.ceil((iy1 - ymin) * world_scale)))
            if source_x1 > source_x and source_y1 > source_y:
                gc = wx.GraphicsContext.Create(dc)
                if gc is None:
                    return False
                gc.SetInterpolationQuality(wx.INTERPOLATION_DEFAULT)
                gc.DrawBitmap(
                    world.GetSubBitmap(wx.Rect(source_x, source_y,
                                               source_x1 - source_x, source_y1 - source_y)),
                    (xmin + source_x / world_scale) * self.scale + self.offset[0],
                    (ymin + source_y / world_scale) * self.scale + self.offset[1],
                    (source_x1 - source_x) * self.scale / world_scale,
                    (source_y1 - source_y) * self.scale / world_scale)
                del gc
            return True
        source = wx.MemoryDC(world)
        try:
            dc.StretchBlit(
                int(ix0 * self.scale + self.offset[0]),
                int(iy0 * self.scale + self.offset[1]),
                max(1, int((ix1 - ix0) * self.scale)),
                max(1, int((iy1 - iy0) * self.scale)),
                source,
                int((ix0 - xmin) * world_scale), int((iy0 - ymin) * world_scale),
                max(1, int((ix1 - ix0) * world_scale)),
                max(1, int((iy1 - iy0) * world_scale)))
        finally:
            source.SelectObject(wx.NullBitmap)
        return True

    def _paint(self, event):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(BACKGROUND))
        dc.Clear()
        w, h = self.GetClientSize()
        self._render_frame(dc, w, h)

    def _draw_overlay(self, gc, clip):
        if not (self._overlay and self._overlay_bitmap):
            return
        info = self._overlay
        origin_x, origin_y = info['origin']
        cell = info['cell']
        rows, cols = info['values'].shape
        gc.SetInterpolationQuality(wx.INTERPOLATION_NONE)
        x, y = self.world_to_screen(origin_x, origin_y)
        if clip is None:
            gc.DrawBitmap(self._overlay_bitmap, x, y,
                          cols * cell * self.scale, rows * cell * self.scale)
            return
        # Whole cells fully inside the viewport are drawn from one cached
        # sub-bitmap whose destination never exceeds the viewport.  Cells cut
        # by the viewport edge are drawn as rectangles; there are at most a
        # viewport border's worth of them.  This also keeps GDI+ away from
        # huge destination scales, which fail or stall on Windows.
        c0 = max(0, int(math.ceil((clip[0] - origin_x) / cell)))
        c1 = min(cols, int(math.floor((clip[2] - origin_x) / cell)))
        r0 = max(0, int(math.ceil((clip[1] - origin_y) / cell)))
        r1 = min(rows, int(math.floor((clip[3] - origin_y) / cell)))
        if c1 > c0 and r1 > r0:
            key = (c0, r0, c1, r1)
            if self._overlay_sub_key != key or self._overlay_sub is None:
                sub_image = self._overlay_image.GetSubImage(
                    wx.Rect(c0, r0, c1 - c0, r1 - r0))
                self._overlay_sub = wx.Bitmap(sub_image)
                self._overlay_sub_key = key
            sx, sy = self.world_to_screen(origin_x + c0 * cell, origin_y + r0 * cell)
            gc.DrawBitmap(self._overlay_sub, sx, sy,
                          (c1 - c0) * cell * self.scale, (r1 - r0) * cell * self.scale)
        vc0 = max(0, int(math.floor((clip[0] - origin_x) / cell)))
        vc1 = min(cols, int(math.ceil((clip[2] - origin_x) / cell)))
        vr0 = max(0, int(math.floor((clip[1] - origin_y) / cell)))
        vr1 = min(rows, int(math.ceil((clip[3] - origin_y) / cell)))
        if vc1 <= vc0 or vr1 <= vr0:
            return
        rgb = self._overlay_rgb
        alpha = self._overlay_alpha
        size = cell * self.scale

        def paint_cell(cc, rr):
            a = int(alpha[rr, cc])
            if not a:
                return
            colour = rgb[rr, cc]
            sx, sy = self.world_to_screen(origin_x + cc * cell, origin_y + rr * cell)
            gc.SetBrush(wx.Brush(wx.Colour(int(colour[0]), int(colour[1]), int(colour[2]), a)))
            gc.SetPen(wx.TRANSPARENT_PEN)
            gc.DrawRectangle(sx, sy, size, size)

        for rr in range(vr0, vr1):
            if r0 <= rr < r1:
                if c1 > c0:
                    for cc in range(vc0, min(c0, vc1)):
                        paint_cell(cc, rr)
                    for cc in range(max(c1, vc0), vc1):
                        paint_cell(cc, rr)
                else:
                    for cc in range(vc0, vc1):
                        paint_cell(cc, rr)
            else:
                for cc in range(vc0, vc1):
                    paint_cell(cc, rr)

    def _top_whole_geometry(self, w, h):
        """Screen-pixel bitmap size for a whole-board top cache, or None."""
        xmin, ymin, xmax, ymax = self._board_bounds()
        bw = int(math.ceil((xmax - xmin) * self.scale)) + 2 * TOP_WHOLE_PAD
        bh = int(math.ceil((ymax - ymin) * self.scale)) + 2 * TOP_WHOLE_PAD
        if bw * bh <= TOP_WHOLE_LIMIT_PIXELS and max(bw, bh) <= TOP_WHOLE_MAX_EDGE:
            return xmin, ymin, xmax, ymax, bw, bh
        return None

    def _top_key(self, w, h, whole):
        return (self._revision, self.layer, bool(self._overlay),
                bool(self.show_vias), bool(self.show_references), bool(self.show_pad_numbers),
                bool(whole), int(w), int(h), self.scale)

    def _top_cache_works(self):
        """Verify this backend composites a transparent cached top bitmap.

        GTK/Cairo does it with ``dc.Blit``; other backends use
        ``GraphicsContext.DrawBitmap``.  If neither preserves the pixels below
        the transparent areas, the canvas falls back to drawing the top layer
        directly instead of corrupting the frame.
        """
        if self._top_alpha_ok is not None:
            return self._top_alpha_ok
        modes = [True, False] if self._top_alpha_blit else [False, True]
        for mode in modes:
            self._top_alpha_blit = mode
            ok = False
            try:
                top = wx.Bitmap(8, 8, 32)
                tdc = wx.MemoryDC(top)
                tdc.SetBackground(wx.Brush(wx.Colour(0, 0, 0, 0)))
                tdc.Clear()
                gc = wx.GraphicsContext.Create(tdc)
                if gc is not None:
                    gc.SetBrush(wx.Brush(wx.Colour(255, 0, 0)))
                    gc.SetPen(wx.TRANSPARENT_PEN)
                    gc.DrawRectangle(0, 0, 4, 8)
                    del gc
                tdc.SelectObject(wx.NullBitmap)
                base = wx.Bitmap(8, 8, 32)
                bdc = wx.MemoryDC(base)
                bdc.SetBackground(wx.Brush(wx.Colour(0, 0, 255)))
                bdc.Clear()
                if mode:
                    mdc = wx.MemoryDC(top)
                    try:
                        bdc.Blit(0, 0, 8, 8, mdc, 0, 0)
                    finally:
                        mdc.SelectObject(wx.NullBitmap)
                else:
                    g = wx.GraphicsContext.Create(bdc)
                    if g is not None:
                        g.SetInterpolationQuality(wx.INTERPOLATION_NONE)
                        g.DrawBitmap(top, 0, 0, 8, 8)
                        del g
                bdc.SelectObject(wx.NullBitmap)
                image = base.GetSubBitmap(wx.Rect(0, 0, 8, 8)).ConvertToImage()
                data = np.frombuffer(bytes(image.GetData()), dtype=np.uint8).reshape(8, 8, 3)
                # Left half comes from the transparent top (red), right half
                # must remain the blue base.
                ok = (data[4, 2][0] > 180 and data[4, 2][2] < 80 and
                      data[4, 6][2] > 180 and data[4, 6][0] < 80)
            except Exception:
                ok = False
            if ok:
                self._top_alpha_ok = True
                return True
        self._top_alpha_ok = False
        return False

    def _top_source(self, w, h):
        """Return (cache, dx, dy) for the cached static top layer, or None.

        While the scaled board fits TOP_WHOLE_LIMIT_PIXELS (fit through 4x on
        Twin-GaN) the whole board's top layer is cached, so panning never
        re-renders it.  Zoomed in further, the cache covers the viewport plus
        TOP_CACHE_MARGIN and is shifted by whole pixels like the base cache.
        """
        if not self.layout or self._paths_usable is False:
            return None
        if not self._top_cache_works():
            return None
        cache = self._draw_cache()
        if cache is None:
            return None
        whole = self._top_whole_geometry(w, h)
        key = self._top_key(w, h, whole is not None)
        anchor_x, anchor_y = self.offset[0], self.offset[1]
        cached = self._top_cache
        if cached is not None and cached['key'] == key and self._top_bitmap is not None:
            dx = anchor_x - cached['anchor'][0]
            dy = anchor_y - cached['anchor'][1]
            if abs(dx - round(dx)) <= 1e-6 and abs(dy - round(dy)) <= 1e-6:
                dx, dy = int(round(dx)), int(round(dy))
                if cached['whole']:
                    return cached, dx, dy
                if (cached['sx0'] + dx <= 0 and cached['sy0'] + dy <= 0 and
                        cached['sx0'] + dx + cached['bw'] >= int(w) and
                        cached['sy0'] + dy + cached['bh'] >= int(h)):
                    return cached, dx, dy
        if whole is not None:
            xmin, ymin, xmax, ymax, bw, bh = whole
            sx0 = int(math.floor(xmin * self.scale + anchor_x)) - TOP_WHOLE_PAD
            sy0 = int(math.floor(ymin * self.scale + anchor_y)) - TOP_WHOLE_PAD
            render_dx, render_dy = anchor_x - sx0, anchor_y - sy0
            is_whole = True
        else:
            bw, bh = int(w) + 2 * TOP_CACHE_MARGIN, int(h) + 2 * TOP_CACHE_MARGIN
            sx0 = sy0 = -TOP_CACHE_MARGIN
            render_dx, render_dy = anchor_x + TOP_CACHE_MARGIN, anchor_y + TOP_CACHE_MARGIN
            is_whole = False
        bitmap = self._top_bitmap
        if bitmap is None or tuple(bitmap.GetSize()) != (bw, bh):
            bitmap = wx.Bitmap(bw, bh, 32)
            self._top_bitmap = bitmap
        memory = wx.MemoryDC(bitmap)
        # Transparent background: the top cache is composited over the base and
        # overlay.  An opaque clear would hide the board underneath.
        memory.SetBackground(wx.Brush(wx.Colour(0, 0, 0, 0)))
        memory.Clear()
        saved = self.offset
        try:
            self.offset = [render_dx, render_dy]
            clip = ((-render_dx) / self.scale, (-render_dy) / self.scale,
                    (bw - render_dx) / self.scale, (bh - render_dy) / self.scale)
            gc = wx.GraphicsContext.Create(memory)
            if gc is None:
                return None
            try:
                self._draw_top_static(gc, clip, cache)
            finally:
                del gc
        finally:
            self.offset = saved
            memory.SelectObject(wx.NullBitmap)
        if self._paths_usable is False:
            self._top_cache = None
            return None
        cached = {'key': key, 'whole': is_whole, 'sx0': sx0, 'sy0': sy0,
                  'bw': bw, 'bh': bh, 'anchor': (anchor_x, anchor_y)}
        self._top_cache = cached
        return cached, 0, 0

    def _blit_top_cache(self, dc, w, h, cached, dx, dy):
        bitmap = self._top_bitmap
        if bitmap is None:
            return
        dest_x = cached['sx0'] + dx
        dest_y = cached['sy0'] + dy
        x0 = max(0, dest_x)
        y0 = max(0, dest_y)
        x1 = min(int(w), dest_x + cached['bw'])
        y1 = min(int(h), dest_y + cached['bh'])
        if x1 <= x0 or y1 <= y0:
            return
        memory = wx.MemoryDC(bitmap)
        if self._top_alpha_blit:
            try:
                dc.Blit(x0, y0, x1 - x0, y1 - y0, memory, x0 - dest_x, y0 - dest_y)
            finally:
                memory.SelectObject(wx.NullBitmap)
            return
        memory.SelectObject(wx.NullBitmap)
        gc = wx.GraphicsContext.Create(dc)
        if gc is not None:
            gc.SetInterpolationQuality(wx.INTERPOLATION_NONE)
            gc.DrawBitmap(bitmap, dest_x, dest_y, cached['bw'], cached['bh'])
            del gc

    def _render_frame(self, dc, w, h):
        """Paint one complete frame into `dc`.

        Every frame draws the same content, so releasing the mouse never swaps
        in a different-looking frame or triggers a catch-up vector render.  The
        base and static top layer come from screen-resolution caches that are
        blitted 1:1 to the window; the overlay, markers, selection and chrome
        stay live.  Drawing vectors/text directly into the window DC is much
        slower than into a bitmap, so only the dynamic top items do that.
        """
        if w < 2 or h < 2:
            return
        if not self.layout:
            gc = wx.GraphicsContext.Create(dc)
            if not gc:
                return
            gc.SetFont(wx.Font(13, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL), wx.Colour(MUTED))
            message = self._tr('Open a saved PCB to place sources and loads directly on the board.',
                               'Kaynak ve yükleri kart üzerinde yerleştirmek için kayıtlı PCB aç.')
            tw, th = gc.GetTextExtent(message)
            gc.DrawText(message, max(18, (w - tw) / 2), h / 2)
            return
        clip = self._view_clip(w, h)
        gc = None
        source = self._base_source(w, h)
        if source is not None:
            base, source_x, source_y = source
            memory = wx.MemoryDC(base)
            try:
                dc.Blit(0, 0, w, h, memory, source_x, source_y)
            finally:
                memory.SelectObject(wx.NullBitmap)
        elif self._world_is_sharp():
            world = self._ensure_world_bitmap()
            if world is None or not self._blit_world(dc, w, h, world):
                gc = wx.GraphicsContext.Create(dc)
                if gc is not None:
                    self._draw_base(gc, clip=clip)
        else:
            gc = wx.GraphicsContext.Create(dc)
            if gc is not None:
                self._draw_base(gc, clip=clip)
        if gc is None:
            gc = wx.GraphicsContext.Create(dc)
        if not gc:
            return
        self._draw_overlay(gc, clip)
        del gc
        gc = None
        top = self._top_source(w, h) if self._paths_usable is not False else None
        if top is not None:
            cached, dx, dy = top
            self._blit_top_cache(dc, w, h, cached, dx, dy)
            gc = wx.GraphicsContext.Create(dc)
            if not gc:
                return
            cache = self._draw_cache()
            if cache is not None:
                self._draw_top_dynamic(gc, clip, cache)
            else:
                self._draw_top(gc, clip=clip)
        else:
            gc = wx.GraphicsContext.Create(dc)
            if not gc:
                return
            self._draw_top(gc, clip=clip)
        self._draw_marquee(gc)
        self._draw_legend(gc, w)
        gc.SetFont(wx.Font(9, wx.FONTFAMILY_SWISS, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL), wx.Colour(MUTED))
        controls = self._tr('Wheel: zoom · Middle/right drag: pan · F: fit · Ctrl+click: select pads',
                            'Tekerlek: yakınlaştır · Orta/sağ sürükle: kaydır · F: sığdır · Ctrl+tıkla: pad seç')
        gc.DrawText(controls, 12, h - 22)
        # Native dark KiCad themes may otherwise stroke transparent controls
        # over our explicit bitmap surface; our own border is always visible.
        gc.SetPen(_pen(BORDER, 1))
        # Avoid shared stock transparent brushes in KiCad's embedded wx.
        # Explicit strokes cannot fill over the PCB/heatmap bitmap.
        gc.StrokeLine(.5, .5, w - .5, .5)
        gc.StrokeLine(w - .5, .5, w - .5, h - .5)
        gc.StrokeLine(w - .5, h - .5, .5, h - .5)
        gc.StrokeLine(.5, h - .5, .5, .5)
