"""Selection geometry: bounds, frame, handles and the transforms handles drive.

Pure functions of items and document points; InkCanvas keeps the gesture state
and passes it in.
"""

import math

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QTransform

from .model import PlacedImage, Stroke


HANDLE_REACH = 9.0  # Pointer distance that grabs a handle, in screen pixels.
FRAME_PAD = 4.0  # Gap between the ink and its selection frame, in screen pixels.
ROTATE_OFFSET = 24.0  # Rotate handle distance above the frame, in screen pixels.
MIN_EXTENT = 4.0  # Smallest width/height a handle can squeeze a selection to.
SNAP_DEGREES = 15.0  # Shift-rotation step.
# Edge/corner handle -> (horizontal direction, vertical direction).
HANDLES = {"nw": (-1, -1), "n": (0, -1), "ne": (1, -1), "e": (1, 0),
           "se": (1, 1), "s": (0, 1), "sw": (-1, 1), "w": (-1, 0)}


def image_corners(image):
    """Corners of a picture after its rotation about the center."""
    cx, cy = image.x + image.width / 2, image.y + image.height / 2
    a = math.radians(image.angle)
    cos, sin = math.cos(a), math.sin(a)
    return [(cx + dx * cos - dy * sin, cy + dx * sin + dy * cos)
            for dx, dy in ((-image.width / 2, -image.height / 2), (image.width / 2, -image.height / 2),
                           (image.width / 2, image.height / 2), (-image.width / 2, image.height / 2))]


def image_contains(image, x, y):
    cx, cy = image.x + image.width / 2, image.y + image.height / 2
    a = -math.radians(image.angle)
    dx, dy = x - cx, y - cy
    ux, uy = dx * math.cos(a) - dy * math.sin(a), dx * math.sin(a) + dy * math.cos(a)
    return abs(ux) <= image.width / 2 and abs(uy) <= image.height / 2


def shifted(item, dx, dy):
    if isinstance(item, PlacedImage):
        return item.moved(dx, dy)
    return item.with_points((x + dx, y + dy) for x, y in item.points)


def item_geometry(items):
    """Bounds of the stroke points and picture corners (no pen width)."""
    points = [p for item in items for p in (
        image_corners(item) if isinstance(item, PlacedImage) else item.points)]
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return QRectF(QPointF(min(xs), min(ys)), QPointF(max(xs), max(ys)))


def frame_rect(items, zoom, drag_geometry=None, drag_transform=None):
    """Dashed selection frame, following the selection while it is dragged."""
    pad = max([i.width / 2 for i in items if isinstance(i, Stroke)], default=0) + FRAME_PAD / zoom
    geometry = drag_geometry if drag_geometry is not None else item_geometry(items)
    if drag_transform is not None:
        geometry = drag_transform.mapRect(geometry)
    return geometry.adjusted(-pad, -pad, pad, pad)


def handle_positions(frame, zoom):
    """Document positions of the eight resize handles and the rotate handle."""
    center = frame.center()
    handles = {name: (center.x() + dx * frame.width() / 2, center.y() + dy * frame.height() / 2)
               for name, (dx, dy) in HANDLES.items()}
    handles["rotate"] = (center.x(), frame.top() - ROTATE_OFFSET / zoom)
    return handles


def handle_at(items, frame, point, zoom):
    """Handle under a document point. The core of the selection belongs to
    moving, so small shapes stay draggable while handles win near the edges."""
    reach = HANDLE_REACH / zoom
    rect = item_geometry(items)
    dx, dy = min(reach, rect.width() / 4), min(reach, rect.height() / 4)
    if rect.adjusted(dx, dy, -dx, -dy).contains(QPointF(*point)):
        return None
    handles = handle_positions(frame, zoom)
    distance, name = min((math.dist(position, point), name) for name, position in handles.items())
    return name if distance <= reach else None


def transformed(item, fn, angle=0.0, scale=(1.0, 1.0)):
    """Map an item through a point transform; pictures keep their own axes."""
    if isinstance(item, PlacedImage):
        cx, cy = fn((item.x + item.width / 2, item.y + item.height / 2))
        a = math.radians(item.angle)
        # Scale along the picture's own axes (exact for multiples of 90 degrees).
        sw = math.hypot(scale[0] * math.cos(a), scale[1] * math.sin(a))
        sh = math.hypot(scale[0] * math.sin(a), scale[1] * math.cos(a))
        w, h = item.width * sw, item.height * sh
        return PlacedImage(item.key, cx - w / 2, cy - h / 2, w, h, item.angle + angle)
    return item.with_points(fn(p) for p in item.points)


def drag_params(rect, handle, start, point, shift, items):
    """(QTransform, point function, angle, scale) for dragging a handle (or,
    with handle None, the selection itself) of rect from start to point."""
    transform = QTransform()
    if handle is None:
        dx, dy = point[0] - start[0], point[1] - start[1]
        transform.translate(dx, dy)
        return transform, lambda p: (p[0] + dx, p[1] + dy), 0.0, (1.0, 1.0)
    if handle == "rotate":
        cx, cy = rect.center().x(), rect.center().y()
        begin = math.atan2(start[1] - cy, start[0] - cx)
        degrees = math.degrees(math.atan2(point[1] - cy, point[0] - cx) - begin)
        if shift:
            degrees = round(degrees / SNAP_DEGREES) * SNAP_DEGREES
        a = math.radians(degrees)
        cos, sin = math.cos(a), math.sin(a)
        transform.translate(cx, cy)
        transform.rotate(degrees)
        transform.translate(-cx, -cy)
        return transform, (lambda p: (cx + (p[0] - cx) * cos - (p[1] - cy) * sin,
                                      cy + (p[0] - cx) * sin + (p[1] - cy) * cos)), degrees, (1.0, 1.0)
    hx, hy = HANDLES[handle]
    scales = []
    for direction, extent, moved in ((hx, rect.width(), point[0] - start[0]),
                                     (hy, rect.height(), point[1] - start[1])):
        if not direction or extent < 1e-6:
            scales.append(1.0)
        else:
            scales.append(max(extent + direction * moved, MIN_EXTENT) / extent)
    sx, sy = scales
    pictures_only = all(isinstance(item, PlacedImage) for item in items)
    if hx and hy and (shift != pictures_only):
        # Keep proportions: project the drag onto the frame's diagonal. A flat
        # line or a dot has no proportion to keep, so follow its own extent.
        w, h = rect.width(), rect.height()
        if w > 1e-6 and h > 1e-6:
            sx = sy = max((sx * w * w + sy * h * h) / (w * w + h * h), MIN_EXTENT / min(w, h))
        elif w > 1e-6:
            sy = sx
        elif h > 1e-6:
            sx = sy
    ax = rect.right() if hx < 0 else rect.left()
    ay = rect.bottom() if hy < 0 else rect.top()
    transform.translate(ax, ay)
    transform.scale(sx, sy)
    transform.translate(-ax, -ay)
    return transform, lambda p: (ax + (p[0] - ax) * sx, ay + (p[1] - ay) * sy), 0.0, (sx, sy)
