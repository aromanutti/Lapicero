"""Page tile cache for InkCanvas.

Paper, pictures and settled ink are pre-rendered in TILE-sized squares of the
zoomed document. Repainting a page of pressure ink took ~200 ms, so scrolling,
erasing and the toolbar fade lagged.
"""

import math

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap

from .model import Stroke


class TileCache:
    """Tiles of one canvas, kept in step with its note by identity of the items.

    The canvas supplies the view (zoom, offset, paper, selection and drag) and
    the painting helpers; the cache decides which tiles to keep, draw or drop.
    """

    TILE = 256  # Side of a cached page tile, in widget pixels.
    MAX_TILES = 128  # Cached tiles kept; the farthest from the view are dropped first.

    def __init__(self, canvas):
        self.canvas = canvas
        self.tiles = {}
        self.key = None
        self.strokes = ()
        self.images = ()
        self.excluded = frozenset()
        self._lists = ()  # Note lists (and their last items) at the last sync.
        self._sizes = None

    def origin(self):
        """Whole-pixel view offset in the zoomed document, so tiles blit exactly."""
        canvas = self.canvas
        return round(canvas._ox * canvas.zoom), round(canvas._oy * canvas.zoom)

    def _tile_rect(self, tx, ty):
        size = self.TILE / self.canvas.zoom
        return QRectF(tx * size, ty * size, size, size)

    def _tile_painter(self, device, tx, ty):
        painter = QPainter(device)
        painter.translate(-tx * self.TILE, -ty * self.TILE)
        painter.scale(self.canvas.zoom, self.canvas.zoom)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        return painter

    def _cached_items(self):
        """Ink and pictures drawn live instead: selected ink (its halo lies under
        it) and, while dragging, the whole selection."""
        canvas = self.canvas
        dragging = canvas._drag_transform is not None
        return frozenset(id(item) for item in canvas.selection if dragging or isinstance(item, Stroke))

    def _render_tile(self, tx, ty, dpr):
        canvas = self.canvas
        pixmap = QPixmap(round(self.TILE * dpr), round(self.TILE * dpr))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.white)
        painter = self._tile_painter(pixmap, tx, ty)
        rect = self._tile_rect(tx, ty)
        if canvas.paper == "grid":
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            canvas._paint_grid(painter, rect)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        excluded = self.excluded
        canvas._paint_images(painter, rect, [i for i in self.images if id(i) not in excluded])
        for stroke in self.strokes:
            if id(stroke) not in excluded and canvas._box(stroke).intersects(rect):
                canvas._paint_stroke(painter, stroke, canvas._entry(stroke)[0])
        painter.end()
        return pixmap

    def _tiles_over(self, rect):
        """Keys of cached tiles intersecting a document rectangle."""
        zoom = self.canvas.zoom
        size = self.TILE / zoom
        pad = 2 / zoom  # Antialiased edges.
        xs = range(math.floor((rect.left() - pad) / size), math.floor((rect.right() + pad) / size) + 1)
        ys = range(math.floor((rect.top() - pad) / size), math.floor((rect.bottom() + pad) / size) + 1)
        return [key for key in self.tiles if key[0] in xs and key[1] in ys]

    def _item_bounds(self, item):
        canvas = self.canvas
        return canvas._box(item) if isinstance(item, Stroke) else canvas._item_rect(item)

    def sync(self, dpr):
        """Bring cached tiles up to date with the note, by identity of its items.

        Appended ink is drawn onto existing tiles; any other change drops only
        the tiles under the items that came, went or changed live/cached side.
        """
        canvas = self.canvas
        note = canvas.note
        key = (canvas.zoom, canvas.paper, dpr, id(note), id(canvas.image_store))
        excluded = self._cached_items()
        # Note edits swap in new lists, so the very same list objects (with the same
        # length and last item, against in-place edits) mean nothing changed. This
        # skips copying and comparing every stroke on each repaint while writing.
        lists = (note.strokes, note.strokes[-1] if note.strokes else None,
                 note.images, note.images[-1] if note.images else None)
        sizes = (len(note.strokes), len(note.images))
        if (key == self.key and excluded == self.excluded and sizes == self._sizes
                and all(a is b for a, b in zip(lists, self._lists))):
            return
        self._lists, self._sizes = lists, sizes
        strokes, images = tuple(note.strokes), tuple(note.images)
        old_strokes, old_images = self.strokes, self.images
        same = lambda a, b: len(a) == len(b) and all(x is y for x, y in zip(a, b))
        if key != self.key:
            self.tiles.clear()
        elif same(strokes, old_strokes) and same(images, old_images) and excluded == self.excluded:
            return
        elif (excluded == self.excluded and same(images, old_images)
              and same(strokes[:len(old_strokes)], old_strokes)):
            added = [s for s in strokes[len(old_strokes):] if id(s) not in excluded]
            for stroke in added:
                path, bounds = canvas._entry(stroke)
                for tx, ty in self._tiles_over(bounds.adjusted(-5, -5, 5, 5)):
                    painter = self._tile_painter(self.tiles[tx, ty], tx, ty)
                    canvas._paint_stroke(painter, stroke, path)
                    painter.end()
        else:
            old = {id(item): item for item in (*old_strokes, *old_images)}
            new = {id(item): item for item in (*strokes, *images)}
            changed = (old.keys() ^ new.keys()) | (excluded ^ self.excluded)
            if not changed:
                self.tiles.clear()  # Same items, new order.
            for identity in changed:
                item = new.get(identity, old.get(identity))
                if item is not None:
                    for tile in self._tiles_over(self._item_bounds(item)):
                        del self.tiles[tile]
        self.key, self.strokes, self.images = key, strokes, images
        self.excluded = excluded

    def paint(self, painter, area):
        """Blit (rendering when missing) the tiles under a widget rectangle."""
        canvas = self.canvas
        dpr = canvas.devicePixelRatioF()
        self.sync(dpr)
        bx, by = self.origin()
        size = self.TILE
        xs = range((area.left() + bx) // size, (area.right() + bx) // size + 1)
        ys = range((area.top() + by) // size, (area.bottom() + by) // size + 1)
        for ty in ys:
            for tx in xs:
                tile = self.tiles.get((tx, ty))
                if tile is None:
                    tile = self.tiles[tx, ty] = self._render_tile(tx, ty, dpr)
                painter.drawPixmap(tx * size - bx, ty * size - by, tile)
        if len(self.tiles) > self.MAX_TILES:
            cx, cy = (bx + canvas.width() / 2) / size, (by + canvas.height() / 2) / size
            far = sorted(self.tiles, key=lambda k: (k[0] + .5 - cx) ** 2 + (k[1] + .5 - cy) ** 2)
            for tile in far[self.MAX_TILES:]:
                del self.tiles[tile]
