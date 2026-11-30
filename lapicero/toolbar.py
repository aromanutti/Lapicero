"""The floating toolbar: its card widget, pen presets, and which items it can show."""

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import QFrame, QHBoxLayout, QWidget

from . import theme


HIGHLIGHTER_ALPHA = "80"
# Pen presets in toolbar order; clicking the active pen opens its color/width panel.
PEN_PRESETS = (("Black pen", "#202020", 3, False), ("Blue pen", "#205bb5", 3, False),
               ("Red pen", "#b73535", 3, False), ("Green pen", "#237346", 3, False),
               ("Yellow highlighter", "#ffe600", 16, True),
               ("Pink highlighter", "#e8559b", 16, True))
TOOLBAR_SIZES = {"small": 26, "medium": 34, "large": 44}  # Icon pixels, in cycle order.
# Every item the toolbar can show: (id, label, group). Separators fall between groups.
TOOLBAR_ITEMS = (("sidebar", "Show/hide sidebar", "view"),
                 ("undo", "Undo", "history"), ("redo", "Redo", "history"),
                 ("lasso", "Lasso select", "tools"), ("hand", "Hand select", "tools"),
                 ("eraser", "Eraser", "tools"),
                 *((name.lower().replace(" ", "_"), name, "tools") for name, *_ in PEN_PRESETS),
                 ("shapes", "Shapes", "tools"), ("engineering", "Engineering elements", "insert"),
                 ("ask", "Ask Claude", "ai"),
                 ("new_page", "New page", "extras"), ("paste", "Paste", "extras"),
                 ("settings", "Settings", "extras"))
TOOLBAR_GROUPS = {item: group for item, _, group in TOOLBAR_ITEMS}
# Items added after toolbars could be saved, with the item they first appear after.
# A saved toolbar that never knew one gets it beside that item, if that item is shown.
ADDED_TOOLBAR_ITEMS = (("hand", "lasso"),)
DEFAULT_TOOLBAR = tuple(item for item, _, group in TOOLBAR_ITEMS if group != "extras")


def saved_toolbar_items(data):
    items = data.get("toolbar_items", list(DEFAULT_TOOLBAR))
    if not isinstance(items, list):
        return items
    known = data.get("toolbar_known")
    if not isinstance(known, list):  # Saved before this list existed.
        known = [item for item in TOOLBAR_GROUPS if item not in dict(ADDED_TOOLBAR_ITEMS)]
    items = list(items)
    for item, neighbor in ADDED_TOOLBAR_ITEMS:
        if item not in known and item not in items and neighbor in items:
            items.insert(items.index(neighbor) + 1, item)
    return items


def clean_toolbar_items(items):
    """Known ids, each once, in the given order; anything unusable means the defaults."""
    if not isinstance(items, list):
        return list(DEFAULT_TOOLBAR)
    clean = []
    for item in items:
        if isinstance(item, str) and item in TOOLBAR_GROUPS and item not in clean:
            clean.append(item)
    return clean


class FloatingToolbar(QFrame):
    """Floating card of tools over the page, with its own soft shadow.

    The card and shadow are painted here rather than with a QGraphicsEffect, which
    would re-render the whole strip on every repaint below it.
    """

    SHADOW = (8, 2, 8, 12)  # Left, top, right and bottom room for the shadow.
    RADIUS = 14

    def __init__(self, parent, name="floatingToolbar"):
        super().__init__(parent)
        self.setObjectName(name)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._layout = QHBoxLayout(self)
        left, top, right, bottom = self.SHADOW
        self._layout.setContentsMargins(left + 5, top + 5, right + 5, bottom + 5)
        self._layout.setSpacing(2)
        self._separators = []

    def card(self):
        left, top, right, bottom = self.SHADOW
        return QRectF(self.rect()).adjusted(left + .5, top + .5, -right - .5, -bottom - .5)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = self.card()
        painter.setPen(Qt.PenStyle.NoPen)
        # A soft, slightly lowered shadow: stacked translucent rounded rects.
        for spread, alpha in ((7, 5), (5, 7), (3, 10), (1.5, 14)):
            painter.setBrush(QColor(28, 28, 30, alpha))
            painter.drawRoundedRect(card.adjusted(-spread, -spread + 3, spread, spread + 3),
                                    self.RADIUS + spread, self.RADIUS + spread)
        painter.setBrush(QColor(theme.SURFACE))
        painter.setPen(QColor(theme.BORDER))
        painter.drawRoundedRect(card, self.RADIUS, self.RADIUS)

    def addWidget(self, widget):
        self._layout.addWidget(widget)

    def widgets(self):
        """Widgets in the strip, left to right, separators excluded."""
        items = (self._layout.itemAt(i).widget() for i in range(self._layout.count()))
        return [widget for widget in items if widget is not None and widget not in self._separators]

    def set_widgets(self, entries):
        """Lay out entries left to right; None draws a separator."""
        while self._layout.count():
            self._layout.takeAt(0)
        for line in self._separators:
            line.deleteLater()
        self._separators = []
        for widget in entries:
            if widget is None:
                line = QFrame(self)
                line.setObjectName("separator")
                line.setFixedSize(1, 20)
                self._separators.append(line)
                self._layout.addSpacing(5)
                self._layout.addWidget(line, 0, Qt.AlignmentFlag.AlignVCenter)
                self._layout.addSpacing(5)
            else:
                self._layout.addWidget(widget)


class ToolbarGhost(QWidget):
    """A faded picture of a toolbar, shown in its place while the pen is down.

    A QGraphicsOpacityEffect re-rendered the whole toolbar off-screen on every
    repaint below it, so ink drawn near the toolbar lagged. The picture is taken
    once and blitted with one translucent draw.
    """

    entered = Signal()  # The pointer reached the faded toolbar: show the real one.

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.opacity = 1.0
        self._picture = QPixmap()
        self.hide()

    def cover(self, toolbar, opacity):
        """Take a picture of the toolbar and stand in for it, faded to opacity."""
        dpr = toolbar.devicePixelRatioF()
        picture = QPixmap(toolbar.size() * dpr)
        picture.setDevicePixelRatio(dpr)
        picture.fill(Qt.GlobalColor.transparent)
        toolbar.render(picture, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
        self._picture, self.opacity = picture, opacity
        self.setGeometry(toolbar.geometry())
        self.show()
        self.raise_()
        toolbar.hide()

    def uncover(self, toolbar):
        if self.isVisible():
            toolbar.show()
            self.hide()
            self._picture = QPixmap()

    def enterEvent(self, event):
        self.entered.emit()

    def mousePressEvent(self, event):
        self.entered.emit()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setOpacity(self.opacity)
        painter.drawPixmap(0, 0, self._picture)


class PenPreset:
    def __init__(self, name, color, width, highlighter):
        self.name, self.color, self.width, self.highlighter = name, color, width, highlighter

    @property
    def ink(self):
        return self.color + (HIGHLIGHTER_ALPHA if self.highlighter else "")
