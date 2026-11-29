"""Home page: one card per subject; choosing one opens it in the library window."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from . import icons
from .i18n import tr

CARD_WIDTH = 280  # Minimum card width; the grid fits as many columns as the window allows.


def _count(section):
    """(sections, pages) inside a section, nested ones included."""
    sections, pages = 0, len(section.pages)
    for nested in section.sections:
        inner_sections, inner_pages = _count(nested)
        sections, pages = sections + 1 + inner_sections, pages + inner_pages
    return sections, pages


def subject_summary(subject):
    sections, pages = 0, 0
    for section in subject.sections:
        inner_sections, inner_pages = _count(section)
        sections, pages = sections + 1 + inner_sections, pages + inner_pages
    return tr("{sections} sections · {pages} pages", sections=sections, pages=pages)


class SubjectCard(QPushButton):
    def __init__(self, subject, parent=None):
        super().__init__(parent)
        self.subject_id = subject.id
        self.setObjectName("subjectCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(150)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.addStretch(1)
        name = QLabel(subject.name)
        name.setObjectName("cardTitle")
        name.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name.setWordWrap(True)
        summary = QLabel(subject_summary(subject))
        summary.setObjectName("cardSummary")
        summary.setAlignment(Qt.AlignmentFlag.AlignCenter)
        for label in (name, summary):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout.addWidget(label)
        layout.addStretch(1)
        self.setAccessibleName(tr("Open {name}", name=subject.name))


class HomePage(QWidget):
    opened = Signal(str)  # subject id
    create_requested = Signal()
    rename_requested = Signal(str)
    delete_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("home")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.cards = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(40, 28, 40, 28)
        outer.setSpacing(24)
        head = QHBoxLayout()
        head.addStretch(1)
        logo = QLabel()
        logo.setObjectName("logo")
        logo.setFixedSize(32, 32)
        pixmap = icons.app_logo_pixmap(32 * 2)
        pixmap.setDevicePixelRatio(2)
        logo.setPixmap(pixmap)
        head.addWidget(logo)
        title = QLabel("Lapicero")
        title.setObjectName("homeTitle")
        head.addWidget(title)
        head.addStretch(1)
        outer.addLayout(head)
        hint = QLabel(tr("Choose a subject"))
        hint.setObjectName("homeHint")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(hint)

        scroll = QScrollArea()
        scroll.setObjectName("homeScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        holder = QWidget()
        holder.setObjectName("homeGrid")
        self.grid = QGridLayout(holder)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(20)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(holder)
        outer.addWidget(scroll, 1)

        self.new_card = QPushButton(tr("+  New subject"))
        self.new_card.setObjectName("newSubjectCard")
        self.new_card.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_card.setMinimumHeight(150)
        self.new_card.clicked.connect(self.create_requested.emit)
        self._columns = 0

    def set_subjects(self, subjects):
        for card in self.cards:
            card.deleteLater()
        self.cards = []
        for subject in subjects:
            card = SubjectCard(subject)
            card.clicked.connect(lambda checked=False, s=subject.id: self.opened.emit(s))
            card.customContextMenuRequested.connect(
                lambda position, c=card: self._card_menu(c, position))
            self.cards.append(card)
        self._columns = 0
        self._layout_cards()

    def _card_menu(self, card, position):
        menu = QMenu(self)
        menu.addAction(tr("Open"), lambda: self.opened.emit(card.subject_id))
        menu.addAction(tr("Rename…"), lambda: self.rename_requested.emit(card.subject_id))
        menu.addAction(tr("Delete subject…"), lambda: self.delete_requested.emit(card.subject_id))
        menu.exec(card.mapToGlobal(position))

    def _layout_cards(self):
        width = self.width() - 80
        columns = max(1, min(4, width // CARD_WIDTH)) if width > 0 else 3
        if columns == self._columns:
            return
        self._columns = columns
        while self.grid.count():
            self.grid.takeAt(0)
        for index, widget in enumerate([*self.cards, self.new_card]):
            self.grid.addWidget(widget, index // columns, index % columns)
        for column in range(4):
            self.grid.setColumnStretch(column, 1 if column < columns else 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._layout_cards()
