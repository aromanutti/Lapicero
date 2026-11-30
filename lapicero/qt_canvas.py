"""Infinite ink surface; stored coordinates are logical document units.

The view shows the document from ``offset`` (top-left, never negative) at
``zoom``. The document grows right and down without limit.
"""

import functools
import json
import math
import time

from PySide6.QtCore import QBuffer, QIODevice, QMimeData, QPointF, QRectF, Qt, QEvent, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QImage, QPainter, QPainterPath, QPainterPathStroker, QPen, QTransform,
                           QPixmap, QPointingDevice, QPolygonF)
from PySide6.QtWidgets import QApplication, QGridLayout, QScrollBar, QWidget

from .canvas_selection import (HANDLE_REACH, ROTATE_OFFSET, drag_params, frame_rect, handle_at, handle_positions,
                               image_contains, image_corners, item_geometry, shifted, transformed)
from .canvas_tiles import TileCache
from .ink_outline import (OUTLINE_TOLERANCE, add_outline, clamp_pressure, ink_width, new_outline_path,
                          outline_polygon, pressure_outline, pressure_samples)
from .model import Note, NoteFormatError, PlacedImage, Stroke, pressure_width
from .shapes import DIAGRAM_KINDS, SHAPE_KINDS, diagram_strokes, edit_shape, normalize_shape, shape_points


GRID_COLOR = "#cfe2f3"
CLIPBOARD_MIME = "application/x-lapicero-strokes"
PASTE_STEP = 20.0
PASTE_MARGIN = 40.0  # Distance from the view's top-left corner for pasted pictures.
HANDLE = 4.0  # Half-size of a selection handle, in screen pixels.
HALO_COLOR = QColor(150, 150, 150, 140)
FRAME_COLOR = "#7a7a7a"
HANDLE_CURSORS = {"nw": Qt.CursorShape.SizeFDiagCursor, "se": Qt.CursorShape.SizeFDiagCursor,
                  "ne": Qt.CursorShape.SizeBDiagCursor, "sw": Qt.CursorShape.SizeBDiagCursor,
                  "n": Qt.CursorShape.SizeVerCursor, "s": Qt.CursorShape.SizeVerCursor,
                  "e": Qt.CursorShape.SizeHorCursor, "w": Qt.CursorShape.SizeHorCursor,
                  "rotate": Qt.CursorShape.PointingHandCursor}
PLACEHOLDER_COLOR = "#e6e6e6"
CURSOR_ALPHA = 110  # Pen-tip cursor: a translucent dot in the ink color, like OneNote.
MIN_CURSOR_DOT = 4.0  # Pixels, so thin pens and far zoom still show a tip.
MAX_CURSOR = 128


@functools.lru_cache(maxsize=32)  # Switching tools reuses the cursor instead of redrawing it.
def tip_cursor(color, diameter, ring=False):
    """A dot (pens, shapes) or ring (eraser) of ``diameter`` screen pixels, hotspot in the center."""
    diameter = max(MIN_CURSOR_DOT, min(float(diameter), MAX_CURSOR - 4))
    side = math.ceil(diameter) + 4
    pixmap = QPixmap(side, side)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    center = QPointF(side / 2, side / 2)
    if ring:
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 200), 3))
        painter.drawEllipse(center, diameter / 2, diameter / 2)
        painter.setPen(QPen(QColor(60, 60, 60, 220), 1.2))
        painter.drawEllipse(center, diameter / 2, diameter / 2)
    else:
        tint = qcolor(color[:7])
        tint.setAlpha(CURSOR_ALPHA)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tint)
        painter.drawEllipse(center, diameter / 2, diameter / 2)
    painter.end()
    return QCursor(pixmap, side // 2, side // 2)
SELECTION_COLOR = "#2f7de1"
ASK_COLOR = "#2f4fd8"  # The theme accent: the region a question is about.


def qcolor(color):
    """Convert stored #RRGGBB or #RRGGBBAA to QColor (Qt reads 9 digits as #AARRGGBB)."""
    result = QColor(color[:7])
    if len(color) == 9:
        result.setAlpha(int(color[7:], 16))
    return result


class InkCanvas(QWidget):
    """Render vector notes and accept one mouse or tablet stream per gesture.

    Synthesized mouse events are always ignored. Native mouse events immediately
    after a tablet gesture are ignored too, for platforms reporting both streams.
    A mouse gesture already underway is discarded if a tablet press takes over.
    A tablet eraser tip erases regardless of the selected tool.
    """

    changed = Signal()
    view_changed = Signal()
    gesture_changed = Signal(bool)  # True while a pen/eraser/lasso/shape gesture is down.
    region_requested = Signal(QRectF)  # Ask tool: a document rectangle the user dragged.
    HOLD_MS = 500
    MOUSE_SUPPRESSION_SECONDS = .15
    ERASER_RADIUS = 10
    GRID = 24
    MIN_ZOOM, MAX_ZOOM = .25, 4.0
    WHEEL_STEP = 60
    MODES = ("pen", "eraser", "select", "hand", "shape", "ask")
    MIN_ASK_SIDE = 8.0  # Smallest ask rectangle side, in screen pixels.
    SHAPES = SHAPE_KINDS
    DIAGRAMS = DIAGRAM_KINDS  # Engineering elements: drawn like shapes, as several strokes.
    EDGE_MARGIN = 48  # Widget pixels from an edge where dragging scrolls the view.
    EDGE_SPEED = 900  # Widget pixels per second at the very edge (or beyond it).

    def __init__(self, note=None, parent=None):
        super().__init__(parent)
        self.setMinimumSize(200, 150)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)  # Hover cursors over selection handles.
        self.setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents, False)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.note = note if note is not None else Note()
        self.mode = "pen"
        self.shape = "rectangle"
        self.paper = "grid"
        self.pen_color = "#202020"
        self.pen_width = 3.0
        self.zoom = 1.0
        self.selection = []
        self._ox = self._oy = 0.0
        self._gesture = None  # Mode of the gesture in progress.
        self._points = None
        self._pressures = None  # Pen pressure per point, for tablet pen strokes.
        self._live = None  # Outline cache of the stroke being drawn (see _live_outline).
        self.pressure_enabled = True  # Pens use pressure; highlighters turn it off.
        self._ink_color = None
        self._ink_width = None
        self._snapped = None
        self._snap = None  # (kind, clean points, pen point) while a snapped shape is held.
        self._source = None
        self._last_erase = None
        self._erase_shapes = {}  # Eraser hit areas per stroke, for the gesture in progress.
        self._erase_changed = False
        self._lasso = None
        self._band = None  # Hand tool: (start, end) of the selection box being dragged.
        self._move_from = None
        self._shape_start = None
        self._shape_end = None
        self._shape_extra = []  # Strokes after the first of a multi-stroke diagram.
        self.pending_region = None  # Ask tool: region kept marked while its question is typed.
        self._pan_from = None
        self._cache = {}
        self._centerlines = {}  # Halo paths of pressure strokes (see _centerline).
        self._boxes = {}  # Culling bounds per stroke (see _box), without building outlines.
        self._paste_count = 0
        self._handle = None  # Grabbed selection handle (see canvas_selection.HANDLES, or "rotate").
        # While dragging a selection, its cached ink is drawn through _drag_transform;
        # transformed strokes are only built once, on release.
        self._drag_point = None
        self._drag_transform = None
        self._drag_geometry = None
        self._drag_frame = None
        self._shift = False
        # Items whose preview must match the result exactly: pictures always, and
        # pressure ink while scaling (a mapped outline would scale its thickness).
        self._drag_rebuilt = {}
        self._drag_scaling = False
        # Optional Library-like object: store_image(bytes) -> key, image_path(key) -> Path.
        self.image_store = None
        self._pixmaps = {}
        # Paper, pictures and settled ink, pre-rendered in tiles (see TileCache).
        self._tiles = TileCache(self)
        self._tablet_time = float("-inf")
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.timeout.connect(self._hold_end)
        # Dragging a selection or a lasso near an edge scrolls the view that way (see _edge_tick).
        self._edge_pos = None
        self._edge_time = 0.0
        self._edge_timer = QTimer(self)
        self._edge_timer.setInterval(16)
        self._edge_timer.timeout.connect(self._edge_tick)
        self._apply_cursor()

    # Settings ---------------------------------------------------------------

    def set_note(self, note):
        if not isinstance(note, Note):
            raise TypeError("Expected a Note")
        self.finalize_current_gesture()
        self.note = note
        self.selection = []
        self._cache.clear()
        self.update()
        self.view_changed.emit()

    def set_mode(self, mode):
        if mode not in self.MODES:
            raise ValueError("Unknown tool")
        self.finalize_current_gesture()
        self.mode = mode
        if mode not in ("select", "hand", "shape"):
            self.clear_selection()
        self._apply_cursor()

    def _apply_cursor(self):
        if self.mode == "hand":
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        elif self.mode in ("select", "ask"):
            self.setCursor(Qt.CursorShape.ArrowCursor)
        elif self.mode == "eraser":
            self.setCursor(tip_cursor(None, self.ERASER_RADIUS * 2 * self.zoom, ring=True))
        else:  # Pen and shapes: the tip, in the ink color and roughly the ink width.
            self.setCursor(tip_cursor(self.pen_color, self.pen_width * self.zoom))

    def set_shape(self, shape):
        if shape not in self.SHAPES + self.DIAGRAMS:
            raise ValueError("Unknown shape")
        self.shape = shape

    def _shape_polylines(self, start, end):
        if self.shape in self.DIAGRAMS:
            return diagram_strokes(self.shape, start, end)
        return (shape_points(self.shape, start, end),)

    def set_paper(self, paper):
        if paper not in ("plain", "grid"):
            raise ValueError("Unknown paper")
        self.paper = paper
        self.update()

    def set_pen_color(self, color):
        # Use Stroke's strict JSON-compatible color validation.
        Stroke(((0, 0),), color, 1)
        self.pen_color = color
        self._apply_cursor()

    def set_pen_width(self, width):
        Stroke(((0, 0),), "#202020", width)
        if not 1 <= width <= 40:
            raise ValueError("Pen width must be between 1 and 40")
        self.pen_width = float(width)
        self._apply_cursor()

    @property
    def gesture_active(self):
        return self._gesture is not None

    # View -------------------------------------------------------------------

    def offset(self):
        return (self._ox, self._oy)

    def to_widget(self, rect):
        """Widget rectangle of a document rectangle at the current scroll and zoom."""
        return QRectF((rect.x() - self._ox) * self.zoom, (rect.y() - self._oy) * self.zoom,
                      rect.width() * self.zoom, rect.height() * self.zoom)

    def set_pending_region(self, region):
        self.pending_region = QRectF(region) if region is not None else None
        self.update()

    def scroll_to(self, x, y):
        x, y = max(0.0, float(x)), max(0.0, float(y))
        if (x, y) != (self._ox, self._oy):
            self._ox, self._oy = x, y
            self.update()
            self.view_changed.emit()

    def scroll_by(self, dx, dy):
        self.scroll_to(self._ox + dx, self._oy + dy)

    def set_zoom(self, zoom, anchor=None):
        """Zoom around a widget position, keeping the document point under it fixed."""
        zoom = max(self.MIN_ZOOM, min(self.MAX_ZOOM, zoom))
        anchor = anchor if anchor is not None else QPointF(self.width() / 2, self.height() / 2)
        fixed = self.to_document(anchor)
        self.zoom = zoom
        self._apply_cursor()  # The tip follows the zoomed ink width.
        self._ox = self._oy = None
        self.scroll_to(fixed[0] - anchor.x() / zoom, fixed[1] - anchor.y() / zoom)
        self.update()
        self.view_changed.emit()

    def reset_zoom(self):
        self.set_zoom(1.0)

    def to_document(self, position):
        return (position.x() / self.zoom + self._ox, position.y() / self.zoom + self._oy)

    def visible_rect(self):
        return QRectF(self._ox, self._oy, self.width() / self.zoom, self.height() / self.zoom)

    def content_rect(self):
        """Bounds of all ink in document units (empty at the origin when blank)."""
        rect = QRectF()
        for item in (*self.note.strokes, *self.note.images):
            rect = rect.united(self._item_rect(item))
        return rect

    def wheelEvent(self, event):
        delta = event.angleDelta()
        modifiers = event.modifiers()
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            if delta.y():
                self.set_zoom(self.zoom * 1.1 ** (delta.y() / 120), event.position())
        else:
            dx, dy = delta.x(), delta.y()
            if modifiers & Qt.KeyboardModifier.ShiftModifier:
                dx, dy = dy, dx
            self.scroll_by(-dx / 120 * self.WHEEL_STEP / self.zoom,
                           -dy / 120 * self.WHEEL_STEP / self.zoom)
        event.accept()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.view_changed.emit()

    # History ----------------------------------------------------------------

    def undo(self):
        self.finalize_current_gesture()
        self.clear_selection()
        if self.note.undo():
            self.changed.emit()
            self.update()
            return True
        return False

    def redo(self):
        self.finalize_current_gesture()
        self.clear_selection()
        if self.note.redo():
            self.changed.emit()
            self.update()
            return True
        return False

    # Selection --------------------------------------------------------------

    def clear_selection(self):
        if self.selection:
            self.selection = []
            self.update()

    def delete_selection(self):
        chosen = {id(item) for item in self.selection}
        self.selection = []
        if chosen and self.note.replace([s for s in self.note.strokes if id(s) not in chosen],
                                        [i for i in self.note.images if id(i) not in chosen]):
            self.changed.emit()
        self.update()

    def copy_selection(self):
        """Put selected strokes and pictures on the system clipboard.

        Pictures are copied by key, so they paste within the same library.
        Returns False when nothing is selected.
        """
        self.finalize_current_gesture()
        if not self.selection:
            return False
        payload = {"strokes": [i.to_data() for i in self.selection if isinstance(i, Stroke)],
                   "images": [i.to_data() for i in self.selection if isinstance(i, PlacedImage)]}
        data = QMimeData()
        data.setData(CLIPBOARD_MIME, json.dumps(payload).encode("utf-8"))
        QApplication.clipboard().setMimeData(data)
        self._paste_count = 0
        return True

    def paste(self):
        """Paste copied ink/pictures, a clipboard picture (screenshots, browser
        images) or a copied image file, as one undo step, and select it."""
        self.finalize_current_gesture()
        mime = QApplication.clipboard().mimeData()
        if mime is None:
            return False
        if mime.hasFormat(CLIPBOARD_MIME):
            return self._paste_items(bytes(mime.data(CLIPBOARD_MIME)))
        if mime.hasImage():
            return self._paste_image(QImage(mime.imageData()))
        for url in mime.urls() if mime.hasUrls() else ():
            if url.isLocalFile():
                image = QImage(url.toLocalFile())
                if not image.isNull():
                    return self._paste_image(image)
        return False

    def _paste_items(self, raw):
        try:
            payload = json.loads(raw.decode("utf-8"))
            strokes = [Stroke(e["points"], e["color"], e["width"], e.get("pressures"))
                       for e in payload["strokes"]]
            images = [PlacedImage(e["key"], e["x"], e["y"], e["width"], e["height"], e.get("angle", 0))
                      for e in payload["images"]]
        except (ValueError, TypeError, KeyError, NoteFormatError):
            return False
        if not strokes and not images:
            return False
        self._paste_count += 1
        dx = dy = PASTE_STEP * self._paste_count
        left = min([x for s in strokes for x, _ in s.points] + [i.x for i in images])
        top = min([y for s in strokes for _, y in s.points] + [i.y for i in images])
        visible = self.visible_rect()
        if not visible.contains(QPointF(left + dx, top + dy)):
            dx = visible.left() + 2 * PASTE_STEP * self._paste_count - left
            dy = visible.top() + 2 * PASTE_STEP * self._paste_count - top
        pasted = [shifted(item, dx, dy) for item in (*strokes, *images)]
        self.set_mode("select")
        self.note.replace([*self.note.strokes, *pasted[:len(strokes)]],
                          [*self.note.images, *pasted[len(strokes):]])
        self.selection = pasted
        self.changed.emit()
        self.update()
        return True

    def _paste_image(self, image):
        if self.image_store is None or image.isNull():
            return False
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        try:
            key = self.image_store.store_image(bytes(buffer.data()))
        except (OSError, ValueError):
            return False
        visible = self.visible_rect()
        ratio = image.devicePixelRatio() or 1.0
        width, height = image.width() / ratio, image.height() / ratio
        scale = min(1.0, (visible.width() - 2 * PASTE_MARGIN) / width,
                    (visible.height() - 2 * PASTE_MARGIN) / height)
        placed = PlacedImage(key, visible.left() + PASTE_MARGIN, visible.top() + PASTE_MARGIN,
                             width * scale, height * scale)
        self._pixmaps[key] = QPixmap.fromImage(image)
        self.set_mode("select")
        self.note.add_image(placed)
        self.selection = [placed]
        self.changed.emit()
        self.update()
        return True

    def _item_rect(self, item):
        """Painted bounds: ink includes its pen width; pictures include rotation."""
        if isinstance(item, PlacedImage):
            return QPolygonF([QPointF(*c) for c in image_corners(item)]).boundingRect()
        return self._entry(item)[1]

    def _geometry(self, items):
        return item_geometry(items)

    def _frame(self):
        return frame_rect(self.selection, self.zoom, self._drag_geometry, self._drag_transform)

    def _selection_rect(self):
        return self._frame()

    def selection_handles(self):
        """Document positions of the eight resize handles and the rotate handle."""
        if not self.selection:
            return {}
        return handle_positions(self._frame(), self.zoom)

    def _handle_at(self, point):
        if not self.selection:
            return None
        return handle_at(self.selection, self._frame(), point, self.zoom)

    def _drag_params(self, point):
        """(QTransform, point function, angle, scale) for dragging the grabbed
        handle (or the selection itself) from where it was pressed to point."""
        return drag_params(self._drag_geometry, self._handle, self._move_from, point, self._shift, self.selection)

    def _begin_drag(self, point, handle):
        self._handle, self._move_from = handle, point
        self._drag_geometry = self._geometry(self.selection)
        self._drag_frame = self._frame()

    def _drag_area(self, transform=None, items=()):
        """Document area covered by the dragged selection, its frame, handles,
        halo, and any exactly rebuilt items."""
        transform = transform if transform is not None else self._drag_transform
        rect = self._drag_frame if transform is None else transform.mapRect(self._drag_frame)
        for item in items:
            rect = rect.united(self._item_rect(item))
        ink = max([ink_width(i) for i in self.selection if isinstance(i, Stroke)], default=0)
        margin = (ROTATE_OFFSET + 2 * HANDLE_REACH) / self.zoom + ink + 8
        return rect.adjusted(-margin, -margin, margin, margin)

    def _rebuild_for_preview(self, params):
        transform, fn, angle, scale = params
        self._drag_scaling = scale != (1.0, 1.0)
        return {id(item): transformed(item, fn, angle, scale) for item in self.selection
                if isinstance(item, PlacedImage)}

    def _paint_pressure_preview(self, painter, stroke, transform):
        """Scaled pressure ink while dragging: each segment at its own pressure
        width. Mapping the outline would scale its thickness too, and rebuilding
        outlines on every pointer move made scaling a sentence lag."""
        points = [transform.map(QPointF(*p)) for p in stroke.points]
        color = qcolor(stroke.color)
        for a, b, pa, pb in zip(points, points[1:], stroke.pressures, stroke.pressures[1:]):
            painter.setPen(QPen(color, pressure_width(stroke.width, (pa + pb) / 2), Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawLine(a, b)

    def _update_area(self, area):
        self.update(QRectF((area.x() - self._ox) * self.zoom, (area.y() - self._oy) * self.zoom,
                           area.width() * self.zoom, area.height() * self.zoom).toAlignedRect())

    def _drag_to(self, point):
        before = self._drag_area(items=self._drag_rebuilt.values())
        params = self._drag_params(point)
        self._drag_point = point
        self._drag_transform = params[0]
        self._drag_rebuilt = self._rebuild_for_preview(params)
        self._update_area(before.united(self._drag_area(items=self._drag_rebuilt.values())))

    def _commit_drag(self):
        """Transformed copies of the selection; reuse cached ink for exact maps."""
        transform, fn, angle, scale = self._drag_params(self._drag_point)
        items = []
        for item in self.selection:
            new = transformed(item, fn, angle, scale)
            if isinstance(item, Stroke) and (item.pressures is None or scale == (1.0, 1.0)):
                # Affine maps keep centre-line curves exact; pressure outlines stay
                # exact only for moves and rotations (scaling would stretch thickness).
                path, bounds = self._entry(item)
                self._cache[id(new)] = (new, transform.map(path), transform.mapRect(bounds))
            items.append(new)
        return items

    def keyPressEvent(self, event):
        if self.selection and event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_selection()
            event.accept()
        elif self.selection and event.key() == Qt.Key.Key_Escape:
            self.clear_selection()
            event.accept()
        else:
            super().keyPressEvent(event)

    # Gestures ---------------------------------------------------------------

    def finalize_current_gesture(self):
        """Commit pending ink, shape or move to its original note, or end an eraser group."""
        note = self.note
        stroke = None
        if self._points is not None:
            stroke = (Stroke(self._snapped, self._ink_color, self._ink_width) if self._snapped is not None
                      else self._ink_stroke(self._points))
        moved = None
        dragged_area = None
        if self._drag_point is not None:
            # Where the selection was, was last shown, and lands: nothing else changes.
            dragged_area = self._drag_area(QTransform()).united(
                self._drag_area(items=self._drag_rebuilt.values()))
            dragged = self._commit_drag()
            # Cover where everything lands, not only the mapped frame.
            dragged_area = dragged_area.united(self._drag_area(QTransform(), dragged))
            mapping = {id(old): new for old, new in zip(self.selection, dragged)}
            moved = ([mapping.get(id(s), s) for s in note.strokes],
                     [mapping.get(id(i), i) for i in note.images])
            self.selection = dragged
        new_shape = self._gesture == "shape"
        extra = [self._ink_stroke(points) for points in self._shape_extra] if stroke is not None else []
        ink_only = self._gesture == "pen" and moved is None
        # The live preview may differ from the committed ink (a snapped shape).
        drawn = (QPolygonF([QPointF(*q) for q in self._points]).boundingRect()
                 if ink_only and self._points else QRectF())
        self._stop_gesture(repaint=not ink_only and dragged_area is None)
        if dragged_area is not None:
            self._update_area(dragged_area)
        if stroke is not None and (note.replace([*note.strokes, stroke, *extra]) if extra
                                   else note.add_stroke(stroke)):
            if new_shape and note is self.note:
                self.selection = [stroke, *extra]  # Show the frame and handles right away.
            self.changed.emit()
        if ink_only:
            # Only the new ink changed; repainting a full page per stroke lagged.
            if stroke is not None:
                drawn = drawn.united(self._entry(stroke)[1])
            self._update_doc(drawn)
            return
        if moved is not None and note.replace(*moved):
            self.changed.emit()
        if dragged_area is None:
            self.update()

    def _edge_velocity(self, position):
        """(-1..1, -1..1): how hard a drag at position pushes past each edge of the view."""

        def axis(value, size):
            margin = min(self.EDGE_MARGIN, size / 4)
            if margin <= 0:
                return 0.0
            if value < margin:
                return -min(1.0, (margin - value) / margin)
            if value > size - margin:
                return min(1.0, (value - (size - margin)) / margin)
            return 0.0

        return axis(position.x(), self.width()), axis(position.y(), self.height())

    def _edge_follow(self, position):
        """Remember the drag position; scroll while it stays near an edge."""
        self._edge_pos = QPointF(position)
        if self._edge_velocity(position) == (0.0, 0.0):
            self._edge_timer.stop()
        elif not self._edge_timer.isActive():
            self._edge_time = time.monotonic()
            self._edge_timer.start()

    def _edge_tick(self):
        if self._gesture != "select" or self._edge_pos is None:
            self._edge_timer.stop()
            return
        vx, vy = self._edge_velocity(self._edge_pos)
        now = time.monotonic()
        step = self.EDGE_SPEED * min(now - self._edge_time, .05) / self.zoom
        self._edge_time = now
        before = self.offset()
        self.scroll_by(vx * step, vy * step)
        if self.offset() != before:
            # The pointer stayed put but the page moved under it: the drag follows.
            self._move(self._edge_pos, self._source, edge=True)

    def _stop_gesture(self, repaint=True):
        was_active = self._gesture is not None
        self._hold.stop()
        self._edge_timer.stop()
        self._edge_pos = None
        self.note.end_erase()
        self._gesture = None
        self._points = None
        self._pressures = None
        self._live = None
        self._snapped = None
        self._snap = None
        self._source = None
        self._last_erase = None
        self._erase_shapes = {}
        self._lasso = None
        self._band = None
        self._move_from = None
        self._handle = None
        self._drag_point = None
        self._drag_transform = None
        self._drag_geometry = None
        self._drag_frame = None
        self._drag_rebuilt = {}
        self._drag_scaling = False
        self._shape_start = None
        self._shape_end = None
        self._shape_extra = []
        if self._erase_changed:
            self._erase_changed = False
            self.changed.emit()
        if was_active:
            self.gesture_changed.emit(False)
        if repaint:
            self.update()

    def _ink_stroke(self, points):
        pressures = self._pressures if self._pressures is not None and len(self._pressures) == len(points) else None
        return Stroke(tuple(points), self._ink_color, self._ink_width, pressures)

    def _live_outline(self):
        """Outline of the stroke being drawn, built incrementally.

        Every curve segment except the last is final once the next point exists,
        so it is added to a cached path once; only the last segment is rebuilt
        per repaint. Rebuilding the whole outline on each pen sample made long
        strokes lag.
        """
        points, pressures, width = self._points, self._pressures, self._ink_width
        final = len(points) - 2
        if self._live is None:
            first = (points[0], pressure_width(width, pressures[0]) / 2)
            self._live = [0, add_outline(new_outline_path(), [first])]
        if self._live[0] < final:
            add_outline(self._live[1], pressure_samples(points, pressures, width, self._live[0] + 1, final))
            self._live[0] = final
        tail = pressure_samples(points, pressures, width, final + 1, len(points) - 1)
        return self._live[1], add_outline(new_outline_path(), tail)

    def _add_point(self, point, pressure):
        self._points.append(point)
        if self._pressures is not None:
            pressure = clamp_pressure(pressure)
            self._pressures.append(self._pressures[-1] if pressure is None else pressure)

    def _press(self, position, source, eraser_tip=False, pressure=None):
        if not self.rect().contains(position.toPoint()):
            return
        self.finalize_current_gesture()
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        self._source = source
        self._gesture = "eraser" if eraser_tip else self.mode
        self.gesture_changed.emit(True)
        point = self.to_document(position)
        hand = self._gesture == "hand"
        if hand:
            self._gesture = "select"  # Same moves and handles as the lasso; only picking differs.
        if self._gesture == "shape" and self.selection and (
                self._handle_at(point) is not None or self._frame().contains(QPointF(*point))):
            self._gesture = "select"  # Like OneNote: a just-drawn shape is grabbed, not redrawn.
        if self._gesture == "eraser":
            self.clear_selection()  # Erased strokes must not linger in a lasso selection.
            self.note.begin_erase()
            self._erase(point)
        elif self._gesture == "select":
            handle = self._handle_at(point)
            if handle is not None:
                self._begin_drag(point, handle)
            elif self.selection and self._frame().contains(QPointF(*point)):
                self._begin_drag(point, None)
            elif hand and (item := self._item_at(*point)) is not None:
                self.selection = [item]  # Like a pointer: press on an item to grab and move it.
                self._begin_drag(point, None)
                self.update()
            elif hand:
                self.clear_selection()
                self._band = (point, point)
            else:
                self.clear_selection()
                self._lasso = [point]
        elif self._gesture in ("shape", "ask"):
            self.clear_selection()
            self._shape_start = point
            self._ink_color, self._ink_width = self.pen_color, self.pen_width
        else:
            self._points = [point]
            pressure = clamp_pressure(pressure)
            self._pressures = [pressure] if pressure is not None and self.pressure_enabled else None
            self._live = None
            self._ink_color, self._ink_width = self.pen_color, self.pen_width
            self._hold.start(self.HOLD_MS)
            self._update_doc(QRectF(*point, 0, 0))

    def _move(self, position, source, pressure=None, edge=False):
        if source != self._source or self._gesture is None:
            return
        point = self.to_document(position)
        if self._gesture == "eraser":
            if self._last_erase is not None:
                self._erase(point)
        elif self._gesture == "select":
            if self._move_from is not None:
                self._drag_to(point)
            elif self._lasso is not None:
                self._lasso.append(point)
                self.update()
            elif self._band is not None:
                self._band = (self._band[0], point)
                self.update()
            if not edge:
                self._edge_follow(position)
        elif self._gesture in ("shape", "ask"):
            self._shape_end = point
            self.update()
        elif self._snap is not None:
            self._edit_snap(point)
        elif self._points is not None and point != self._points[-1]:
            previous = self._points[-1]
            self._add_point(point, pressure)
            self._hold.start(self.HOLD_MS)
            self._update_doc(QRectF(QPointF(*previous), QPointF(*point)).normalized())

    def _release(self, position, source, pressure=None):
        if source != self._source or self._gesture is None:
            return
        point = self.to_document(position)
        if self._gesture == "eraser":
            self._move(position, source)
        elif self._gesture == "select":
            if self._lasso is not None:
                self._lasso.append(point)
                self._select_in(self._lasso)
            elif self._band is not None:
                (x0, y0), (x1, y1) = self._band[0], point
                self._select_in([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)])
            elif self._move_from is not None:
                self._drag_point = point
        elif self._gesture == "ask":
            start = self._shape_start
            region = QRectF(QPointF(*start), QPointF(*point)).normalized()
            self._stop_gesture()
            side = self.MIN_ASK_SIDE / self.zoom
            if region.width() >= side and region.height() >= side:
                self.region_requested.emit(region)
            return
        elif self._gesture == "shape":
            start = self._shape_start
            if math.dist(start, point) > 2:
                first, *rest = self._shape_polylines(start, point)
                self._points = list(first)
                self._shape_extra = rest
                self._snapped = None
        elif self._snap is not None:
            self._edit_snap(point)
        elif self._points is not None and point != self._points[-1]:
            self._add_point(point, pressure)
        self.finalize_current_gesture()

    def _select_in(self, lasso):
        """Select strokes mostly inside the loop and pictures whose center is inside.

        A tap (a loop that never left its start) selects the topmost item under it.
        """
        if all(math.dist(lasso[0], p) <= 3 / self.zoom for p in lasso):
            item = self._item_at(*lasso[0])
            self.selection = [] if item is None else [item]
            return
        polygon = QPolygonF([QPointF(*p) for p in lasso])
        def inside(stroke):
            count = sum(polygon.containsPoint(QPointF(*p), Qt.FillRule.OddEvenFill) for p in stroke.points)
            return count * 2 > len(stroke.points)
        self.selection = [stroke for stroke in self.note.strokes if inside(stroke)] + [
            image for image in self.note.images
            if polygon.containsPoint(self._item_rect(image).center(), Qt.FillRule.OddEvenFill)]

    def _item_at(self, x, y):
        """The topmost stroke under the point, else the topmost picture, else None."""
        for stroke in reversed(self.note.strokes):
            if self._hits_rendered(stroke, x, y, 3 / self.zoom):
                return stroke
        for image in reversed(self.note.images):
            if image_contains(image, x, y):
                return image
        return None

    def _hold_end(self):
        if self._points is not None and self._gesture == "pen":
            result = normalize_shape(self._points, self.zoom)
            if result is not None:
                self._snapped = result[1]
                # Keep holding to edit: the shape now follows the pen instead of new ink.
                self._snap = (result[0], result[1], self._points[-1])
                self.update()

    def _edit_snap(self, point):
        kind, clean, anchor = self._snap
        self._snapped = edit_shape(kind, clean, anchor, point)
        self.update()

    # Erasing ----------------------------------------------------------------

    @classmethod
    def _hits_rendered(cls, stroke, x, y, radius):
        # Cover the round pen (or dot) and the antialiased edge of its pixels.
        reach = radius + ink_width(stroke) / 2 + .5
        if len(stroke.points) == 1:
            px, py = stroke.points[0]
            return math.hypot(x - px, y - py) <= reach
        return cls._erase_area(stroke, reach).contains(QPointF(x, y))

    @classmethod
    def _erase_area(cls, stroke, reach):
        stroker = QPainterPathStroker()
        stroker.setWidth(2 * reach)
        stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
        stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        return stroker.createStroke(cls._path(stroke))

    def _erase_hits(self, stroke, x, y, reach):
        """_hits_rendered, keeping each stroke's hit area for the rest of the gesture."""
        if len(stroke.points) == 1:
            return self._hits_rendered(stroke, x, y, reach)
        reach += ink_width(stroke) / 2 + .5
        entry = self._erase_shapes.get(id(stroke))
        if entry is None or entry[0] is not stroke or entry[1] != reach:
            entry = self._erase_shapes[id(stroke)] = (stroke, reach, self._erase_area(stroke, reach))
        return entry[2].contains(QPointF(x, y))

    def _erase(self, point):
        start = self._last_erase or point
        dx, dy = point[0] - start[0], point[1] - start[1]
        steps = max(1, math.ceil(max(abs(dx), abs(dy)) / 5))
        reach = self.ERASER_RADIUS / self.zoom
        samples = [(start[0] + dx * i / steps, start[1] + dy * i / steps) for i in range(steps + 1)]
        # One cheap pass over plain numbers picks the strokes near this move; only
        # those are tested exactly. Testing every stroke per 5-unit step through
        # QRectF calls made erasing on a full page lag.
        left, right = min(start[0], point[0]) - reach, max(start[0], point[0]) + reach
        top, bottom = min(start[1], point[1]) - reach, max(start[1], point[1]) + reach
        hit = set()
        boxes = self._boxes
        for stroke in self.note.strokes:
            entry = boxes.get(id(stroke))  # Inlined _extent: this loop runs per pointer move.
            if entry is None or entry[0] is not stroke:
                entry = self._box_entry(stroke)
            x0, y0, x1, y1 = entry[2]
            if x0 > right or x1 < left or y0 > bottom or y1 < top:
                continue
            if any(x0 - reach <= x <= x1 + reach and y0 - reach <= y <= y1 + reach
                   and self._erase_hits(stroke, x, y, reach) for x, y in samples):
                hit.add(id(stroke))
        changed = bool(hit) and self.note.erase_where(lambda stroke: id(stroke) in hit)
        self._last_erase = point
        if changed:
            self._erase_changed = True
            self.update()

    # Painting ---------------------------------------------------------------

    @staticmethod
    def _path(stroke):
        points = stroke.points
        path = QPainterPath(QPointF(*points[0]))
        if len(points) == 1:
            return path
        # Normalized polygons and arrows must keep their exact straight edges.
        exact = (len(points) in (4, 5) and points[0] == points[-1]
                 or len(points) == 5 and points[1] == points[3])
        if exact:
            for point in points[1:]:
                path.lineTo(QPointF(*point))
        else:
            for index in range(1, len(points) - 1):
                x, y = points[index]
                nx, ny = points[index + 1]
                path.quadTo(QPointF(x, y), QPointF((x + nx) / 2, (y + ny) / 2))
            path.quadTo(QPointF(*points[-1]), QPointF(*points[-1]))
        return path

    def _entry(self, stroke):
        """Cached (path, bounds) per stroke object; strokes are immutable."""
        entry = self._cache.get(id(stroke))
        if entry is None or entry[0] is not stroke:
            pressured = stroke.pressures is not None and len(stroke.points) > 1
            path = pressure_outline(stroke) if pressured else self._path(stroke)
            half = 1 if pressured else stroke.width / 2 + 1
            bounds = path.boundingRect().adjusted(-half, -half, half, half)
            entry = (stroke, path, bounds)
            self._cache[id(stroke)] = entry
        return entry[1:]

    def _box_entry(self, stroke):
        entry = self._boxes.get(id(stroke))
        if entry is None or entry[0] is not stroke:
            xs, ys = [p[0] for p in stroke.points], [p[1] for p in stroke.points]
            reach = ink_width(stroke) / 2 + 6  # Antialiased edge plus the usual 5 unit margin.
            x0, y0, x1, y1 = min(xs) - reach, min(ys) - reach, max(xs) + reach, max(ys) + reach
            entry = (stroke, QRectF(x0, y0, x1 - x0, y1 - y0), (x0, y0, x1, y1))
            self._boxes[id(stroke)] = entry
        return entry

    def _box(self, stroke):
        """Generous bounds for culling, from the points alone: the smoothed curve
        stays inside their box. Opening a page no longer builds every outline."""
        return self._box_entry(stroke)[1]

    def _extent(self, stroke):
        """_box as plain (left, top, right, bottom) numbers, for fast loops."""
        return self._box_entry(stroke)[2]

    def _centerline(self, stroke):
        """Simple centre-line path for the halo. Stroking a pressure outline
        (hundreds of discs) with a wide pen cost milliseconds per stroke and
        made dragging a selected sentence lag."""
        if stroke.pressures is None or len(stroke.points) == 1:
            return self._entry(stroke)[0]
        entry = self._centerlines.get(id(stroke))
        if entry is None or entry[0] is not stroke:
            entry = (stroke, self._path(stroke))
            self._centerlines[id(stroke)] = entry
        return entry[1]

    def _paint_stroke(self, painter, stroke, path=None):
        color = qcolor(stroke.color)
        if len(stroke.points) == 1:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            radius = ink_width(stroke) / 2
            painter.drawEllipse(QPointF(*stroke.points[0]), radius, radius)
            return
        if stroke.pressures is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawPath(path if path is not None else pressure_outline(stroke))
            return
        painter.setPen(QPen(color, stroke.width, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path if path is not None else self._path(stroke))

    def _pixmap(self, key):
        """Load each picture once; None when its file is missing or unreadable."""
        if key not in self._pixmaps:
            pixmap = None
            if self.image_store is not None:
                try:
                    loaded = QPixmap(str(self.image_store.image_path(key)))
                except (OSError, ValueError):
                    loaded = QPixmap()
                pixmap = None if loaded.isNull() else loaded
            self._pixmaps[key] = pixmap
        return self._pixmaps[key]

    def _paint_images(self, painter, exposed, images):
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        for image in images:
            if exposed is not None and not self._item_rect(image).intersects(exposed):
                continue
            painter.save()
            painter.translate(image.x + image.width / 2, image.y + image.height / 2)
            painter.rotate(image.angle)
            rect = QRectF(-image.width / 2, -image.height / 2, image.width, image.height)
            pixmap = self._pixmap(image.key)
            if pixmap is not None:
                painter.drawPixmap(rect, pixmap, QRectF(pixmap.rect()))
            else:
                pen = QPen(QColor("#9a9a9a"), 1, Qt.PenStyle.DashLine)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.setBrush(QColor(PLACEHOLDER_COLOR))
                painter.drawRect(rect)
                painter.drawLine(rect.topLeft(), rect.bottomRight())
                painter.drawLine(rect.topRight(), rect.bottomLeft())
            painter.restore()

    def _paint_halo(self, painter, stroke, path):
        """OneNote-style gray glow under selected ink."""
        if len(stroke.points) == 1:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(HALO_COLOR)
            radius = ink_width(stroke) / 2 + 4
            painter.drawEllipse(QPointF(*stroke.points[0]), radius, radius)
            return
        painter.setPen(QPen(HALO_COLOR, ink_width(stroke) + 8, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

    def _paint_frame(self, painter):
        frame = self._frame()
        pen = QPen(QColor(FRAME_COLOR), 1, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(frame)
        if self._drag_transform is not None and self._handle is not None:
            return  # Handles would jump around while transforming.
        handles = self.selection_handles()
        rotate = QPointF(*handles.pop("rotate"))
        painter.drawLine(QPointF(frame.center().x(), frame.top()), rotate)
        solid = QPen(QColor(FRAME_COLOR), 1)
        solid.setCosmetic(True)
        painter.setPen(solid)
        painter.setBrush(Qt.GlobalColor.white)
        size = HANDLE / self.zoom
        for x, y in handles.values():
            painter.drawRect(QRectF(x - size, y - size, 2 * size, 2 * size))
        # Rotate handle: a circular arrow, like OneNote's.
        radius = 1.6 * size
        painter.drawEllipse(rotate, radius + size * .6, radius + size * .6)
        arc = QRectF(rotate.x() - radius, rotate.y() - radius, 2 * radius, 2 * radius)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(arc, 90 * 16, 280 * 16)
        tip = QPointF(rotate.x(), rotate.y() - radius)
        painter.drawLine(tip, tip + QPointF(-size * .8, -size * .6))
        painter.drawLine(tip, tip + QPointF(-size * .8, size * .6))

    def _update_doc(self, rect):
        """Repaint only the widget area covering a document rectangle."""
        margin = (self._ink_width or self.pen_width) + 2
        rect = rect.adjusted(-margin, -margin, margin, margin)
        self.update(QRectF((rect.x() - self._ox) * self.zoom, (rect.y() - self._oy) * self.zoom,
                           rect.width() * self.zoom, rect.height() * self.zoom).toAlignedRect())

    def _paint_grid(self, painter, visible):
        pen = QPen(QColor(GRID_COLOR))
        pen.setCosmetic(True)
        painter.setPen(pen)
        step = self.GRID
        x = math.floor(visible.left() / step) * step
        while x <= visible.right():
            painter.drawLine(QPointF(x, visible.top()), QPointF(x, visible.bottom()))
            x += step
        y = math.floor(visible.top() / step) * step
        while y <= visible.bottom():
            painter.drawLine(QPointF(visible.left(), y), QPointF(visible.right(), y))
            y += step

    def paintEvent(self, event):
        painter = QPainter(self)
        area = event.rect()
        # Prune only when the caches clearly outgrew the note: building the set of
        # live ids on every repaint cost ~O(strokes) per pen sample.
        if max(len(self._cache), len(self._boxes)) > len(self.note.strokes) + 256:
            live = {id(s) for s in self.note.strokes}
            self._cache = {key: value for key, value in self._cache.items() if key in live}
            self._centerlines = {key: value for key, value in self._centerlines.items() if key in live}
            self._boxes = {key: value for key, value in self._boxes.items() if key in live}
        self._tiles.paint(painter, area)
        bx, by = self._tiles.origin()
        painter.translate(-bx, -by)
        painter.scale(self.zoom, self.zoom)
        exposed = QRectF((area.x() + bx) / self.zoom, (area.y() + by) / self.zoom,
                         area.width() / self.zoom, area.height() / self.zoom)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        drag = self._drag_transform
        selected = {id(item) for item in self.selection}
        if drag is not None:
            # Pictures preview exactly as they will be committed (a skewing
            # transform would slant a rotated picture).
            self._paint_images(painter, exposed, [self._drag_rebuilt[id(i)] for i in self.selection
                                                  if isinstance(i, PlacedImage) and id(i) in self._drag_rebuilt])
        elif selected:
            for stroke in self.note.strokes:  # Selected ink is live: its halo lies under it.
                if id(stroke) in selected and self._box(stroke).intersects(exposed):
                    self._paint_halo(painter, stroke, self._centerline(stroke))
                    self._paint_stroke(painter, stroke, self._entry(stroke)[0])
        if drag is not None:
            # Cached ink mapped through the drag: no stroke is rebuilt per pointer move.
            for stroke in self.selection:
                if isinstance(stroke, Stroke) and len(stroke.points) == 1:
                    dot = drag.map(QPointF(*stroke.points[0]))
                    moved = stroke.with_points([(dot.x(), dot.y())])  # A dot has no path to map.
                    self._paint_halo(painter, moved, None)
                    self._paint_stroke(painter, moved)
                elif isinstance(stroke, Stroke) and self._drag_scaling and stroke.pressures is not None:
                    self._paint_halo(painter, stroke, drag.map(self._centerline(stroke)))
                    self._paint_pressure_preview(painter, stroke, drag)
                elif isinstance(stroke, Stroke):
                    path, bounds = self._entry(stroke)
                    if drag.mapRect(bounds).adjusted(-5, -5, 5, 5).intersects(exposed):
                        self._paint_halo(painter, stroke, drag.map(self._centerline(stroke)))
                        self._paint_stroke(painter, stroke, drag.map(path))
        if self._points is not None:
            if self._snapped is None and self._pressures is not None and len(self._points) > 1:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(qcolor(self._ink_color))
                for path in self._live_outline():
                    painter.drawPath(path)
            else:
                self._paint_stroke(painter, self._ink_stroke(self._snapped or self._points))
        elif self._gesture == "ask" and self._shape_start is not None and self._shape_end is not None:
            dash = QPen(QColor(SELECTION_COLOR), 1.5, Qt.PenStyle.DashLine)
            dash.setCosmetic(True)
            painter.setPen(dash)
            painter.setBrush(QColor(47, 125, 225, 30))
            painter.drawRect(QRectF(QPointF(*self._shape_start), QPointF(*self._shape_end)).normalized())
        elif self._shape_start is not None and self._shape_end is not None:
            for points in self._shape_polylines(self._shape_start, self._shape_end):
                self._paint_stroke(painter, self._ink_stroke(points))
        if self.pending_region is not None:
            dash = QPen(QColor(ASK_COLOR), 2, Qt.PenStyle.DashLine)
            dash.setCosmetic(True)
            painter.setPen(dash)
            painter.setBrush(QColor(47, 79, 216, 18))
            painter.drawRoundedRect(self.pending_region, 6 / self.zoom, 6 / self.zoom)
        if self.selection:
            self._paint_frame(painter)
        if self._lasso is not None and len(self._lasso) > 1:
            dash = QPen(QColor(SELECTION_COLOR), 1, Qt.PenStyle.DashLine)
            dash.setCosmetic(True)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(dash)
            painter.drawPolyline(QPolygonF([QPointF(*p) for p in self._lasso]))
        if self._band is not None:
            dash = QPen(QColor(SELECTION_COLOR), 1, Qt.PenStyle.DashLine)
            dash.setCosmetic(True)
            painter.setPen(dash)
            painter.setBrush(QColor(47, 79, 216, 18))
            painter.drawRect(QRectF(QPointF(*self._band[0]), QPointF(*self._band[1])).normalized())

    def render_region(self, rect, scale=1.0):
        """Paint paper, pictures and ink inside a document rectangle into a new image.

        Selection frames, halos and live gestures are left out: the image shows
        the page as stored. ``scale`` is image pixels per document unit.
        """
        rect = QRectF(rect)
        if rect.width() <= 0 or rect.height() <= 0 or not scale > 0:
            raise ValueError("Render needs a non-empty rectangle and a positive scale")
        width = max(1, math.ceil(rect.width() * scale))
        height = max(1, math.ceil(rect.height() * scale))
        image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        try:
            painter.scale(scale, scale)
            painter.translate(-rect.x(), -rect.y())
            if self.paper == "grid" and self.GRID * scale >= 3:  # Denser lines would be a gray wash.
                self._paint_grid(painter, rect)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            self._paint_images(painter, rect, self.note.images)
            for stroke in self.note.strokes:
                path, bounds = self._entry(stroke)
                if bounds.adjusted(-5, -5, 5, 5).intersects(rect):
                    self._paint_stroke(painter, stroke, path)
        finally:
            painter.end()
        return image

    # Input events -----------------------------------------------------------

    def _mouse_ignored(self, event):
        return event.source() != Qt.MouseEventSource.MouseEventNotSynthesized or (
            time.monotonic() - self._tablet_time < self.MOUSE_SUPPRESSION_SECONDS)

    def _track_modifiers(self, event):
        modifiers = getattr(event, "modifiers", None)
        self._shift = bool(modifiers is not None and modifiers() & Qt.KeyboardModifier.ShiftModifier)

    def _hover(self, position):
        """Show resize/rotate/move cursors over a selection, like OneNote."""
        if self.mode not in ("select", "hand", "shape") or self._gesture is not None:
            return
        point = self.to_document(position)
        handle = self._handle_at(point)
        if handle is not None:
            self.setCursor(HANDLE_CURSORS[handle])
        elif self.selection and self._frame().contains(QPointF(*point)):
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self._apply_cursor()

    def mousePressEvent(self, event):
        self._track_modifiers(event)
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_from = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self._mouse_ignored(event):
            pass
        elif event.button() == Qt.MouseButton.LeftButton:
            self._press(event.position(), "mouse")
        event.accept()

    def mouseMoveEvent(self, event):
        self._track_modifiers(event)
        if self._pan_from is not None:
            delta = event.position() - self._pan_from
            self._pan_from = event.position()
            self.scroll_by(-delta.x() / self.zoom, -delta.y() / self.zoom)
        elif not self._mouse_ignored(event) and event.buttons() & Qt.MouseButton.LeftButton:
            self._move(event.position(), "mouse")
        elif not event.buttons():
            self._hover(event.position())
        event.accept()

    def mouseReleaseEvent(self, event):
        self._track_modifiers(event)
        if event.button() == Qt.MouseButton.MiddleButton and self._pan_from is not None:
            self._pan_from = None
            self._apply_cursor()
        elif not self._mouse_ignored(event) and event.button() == Qt.MouseButton.LeftButton:
            self._release(event.position(), "mouse")
        event.accept()

    def tabletEvent(self, event):
        if event.type() not in (QEvent.Type.TabletPress, QEvent.Type.TabletMove,
                                QEvent.Type.TabletRelease):
            return
        self._tablet_time = time.monotonic()
        self._track_modifiers(event)
        reader = getattr(event, "pressure", None)
        pressure = reader() if reader is not None else None
        if event.type() == QEvent.Type.TabletPress:
            if self._source == "mouse":
                self._stop_gesture()
            pointer = getattr(event, "pointerType", None)
            eraser_tip = pointer is not None and pointer() == QPointingDevice.PointerType.Eraser
            self._press(event.position(), "tablet", eraser_tip, pressure)
        elif event.type() == QEvent.Type.TabletMove:
            self._move(event.position(), "tablet", pressure)
        else:
            self._release(event.position(), "tablet", pressure)
        event.accept()


class CanvasView(QWidget):
    """InkCanvas with scrollbars that always allow scrolling past the ink."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.canvas = InkCanvas()
        self.vertical = QScrollBar(Qt.Orientation.Vertical)
        self.horizontal = QScrollBar(Qt.Orientation.Horizontal)
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.canvas, 0, 0)
        layout.addWidget(self.vertical, 0, 1)
        layout.addWidget(self.horizontal, 1, 0)
        self._syncing = False
        self.canvas.view_changed.connect(self._sync)
        self.vertical.valueChanged.connect(self._scrolled)
        self.horizontal.valueChanged.connect(self._scrolled)
        self._sync()

    def _sync(self):
        canvas = self.canvas
        zoom = canvas.zoom
        content = canvas.content_rect()
        ox, oy = canvas.offset()
        width, height = canvas.width(), canvas.height()
        self._syncing = True
        try:
            for bar, origin, extent, view in ((self.horizontal, ox, content.right(), width),
                                              (self.vertical, oy, content.bottom(), height)):
                # Keep half a screen of empty paper beyond the ink and the view.
                limit = max(extent * zoom, (origin * zoom) + view) + view / 2 - view
                bar.setRange(0, max(0, math.ceil(limit)))
                bar.setPageStep(view)
                bar.setSingleStep(InkCanvas.WHEEL_STEP)
                bar.setValue(round(origin * zoom))
        finally:
            self._syncing = False

    def _scrolled(self):
        if not self._syncing:
            zoom = self.canvas.zoom
            self.canvas.scroll_to(self.horizontal.value() / zoom, self.vertical.value() / zoom)
