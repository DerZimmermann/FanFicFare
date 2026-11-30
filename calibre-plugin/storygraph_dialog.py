# -*- coding: utf-8 -*-

__license__   = 'GPL v3'
__copyright__ = '2026, FanFicFare team'
__docformat__ = 'restructuredtext en'

'''
Story Map: a mind map like view of the library's books of one site,
other works of their authors and similar stories, each node a book,
colored by whether it's in the library.  The model and layout are in
fanficfare/storygraph.py and fanficfare/graphlayout.py.
'''

import os
import re
import math
import time
import html
import logging
from datetime import datetime
from functools import partial
from collections import defaultdict

logger = logging.getLogger(__name__)

from PyQt5.Qt import (QApplication, QVBoxLayout, QHBoxLayout, QLabel,
                      QPushButton, QToolButton, QMenu, QComboBox, QLineEdit,
                      QCheckBox, QGraphicsView, QGraphicsScene, QGraphicsItem,
                      QGraphicsLineItem, QPainter, QPainterPath, QPen, QBrush,
                      QColor, QFont, QFontMetricsF, QRectF, QPointF, QLineF,
                      QTimer, Qt, QUrl, QSize, QPalette, QEvent, QEventLoop,
                      QProgressDialog)

from calibre.gui2 import gprefs, info_dialog, question_dialog, open_url

try:
    load_translations()
except NameError:
    pass # load_translations() added in calibre 1.9

from fanficfare import storygraph as sg
from fanficfare.graphlayout import ForceLayout
from fanficfare.exceptions import HTTPErrorFFF

from calibre_plugins.fanficfare_plugin.common_utils import (
    SizePersistedDialog, get_icon, busy_cursor)
from calibre_plugins.fanficfare_plugin.prefs import prefs, GONE_TAG
from calibre_plugins.fanficfare_plugin.config import rejecturllist
from calibre_plugins.fanficfare_plugin.dialogs import (
    LoopProgressDialog, RejectListDialog, RejectUrlEntry)

def qenum(cls, scoped):
    '''Qt6 scoped enum value, else the Qt5 short name.'''
    try:
        val = cls
        for part in scoped.split('.'):
            val = getattr(val, part)
        return val
    except AttributeError:
        return getattr(cls, scoped.split('.')[-1])

ANTIALIASING = qenum(QPainter, 'RenderHint.Antialiasing')
TEXT_ANTIALIASING = qenum(QPainter, 'RenderHint.TextAntialiasing')
RUBBER_BAND_DRAG = qenum(QGraphicsView, 'DragMode.RubberBandDrag')
ANCHOR_UNDER_MOUSE = qenum(QGraphicsView, 'ViewportAnchor.AnchorUnderMouse')
ANCHOR_VIEW_CENTER = qenum(QGraphicsView, 'ViewportAnchor.AnchorViewCenter')
SMART_UPDATE = qenum(QGraphicsView, 'ViewportUpdateMode.SmartViewportUpdate')
ITEM_SELECTABLE = qenum(QGraphicsItem, 'GraphicsItemFlag.ItemIsSelectable')
ITEM_MOVABLE = qenum(QGraphicsItem, 'GraphicsItemFlag.ItemIsMovable')
ITEM_SENDS_GEOMETRY = qenum(QGraphicsItem, 'GraphicsItemFlag.ItemSendsGeometryChanges')
ITEM_POSITION_CHANGED = qenum(QGraphicsItem, 'GraphicsItemChange.ItemPositionHasChanged')
ITEM_IGNORES_TRANSFORMATIONS = qenum(QGraphicsItem, 'GraphicsItemFlag.ItemIgnoresTransformations')
NO_BUTTON = qenum(Qt, 'MouseButton.NoButton')
NO_INDEX = qenum(QGraphicsScene, 'ItemIndexMethod.NoIndex')
BSP_INDEX = qenum(QGraphicsScene, 'ItemIndexMethod.BspTreeIndex')
SOLID_LINE = qenum(Qt, 'PenStyle.SolidLine')
DASH_LINE = qenum(Qt, 'PenStyle.DashLine')
DOT_LINE = qenum(Qt, 'PenStyle.DotLine')
NO_PEN = qenum(Qt, 'PenStyle.NoPen')
ROUND_CAP = qenum(Qt, 'PenCapStyle.RoundCap')
LEFT_BUTTON = qenum(Qt, 'MouseButton.LeftButton')
MIDDLE_BUTTON = qenum(Qt, 'MouseButton.MiddleButton')
ELIDE_RIGHT = qenum(Qt, 'TextElideMode.ElideRight')
ALIGN_CENTER = qenum(Qt, 'AlignmentFlag.AlignCenter')
WINDOW_FLAGS = (qenum(Qt, 'WindowType.Window') |
                qenum(Qt, 'WindowType.WindowMinMaxButtonsHint') |
                qenum(Qt, 'WindowType.WindowCloseButtonHint'))
MENU_BUTTON_POPUP = qenum(QToolButton, 'ToolButtonPopupMode.MenuButtonPopup')
INSTANT_POPUP = qenum(QToolButton, 'ToolButtonPopupMode.InstantPopup')
CLOSED_HAND = qenum(Qt, 'CursorShape.ClosedHandCursor')
KEY_PLUS = qenum(Qt, 'Key.Key_Plus')
KEY_EQUAL = qenum(Qt, 'Key.Key_Equal')
KEY_MINUS = qenum(Qt, 'Key.Key_Minus')
KEY_0 = qenum(Qt, 'Key.Key_0')
KEY_SPACE = qenum(Qt, 'Key.Key_Space')
KEY_ESCAPE = qenum(Qt, 'Key.Key_Escape')
KEY_RETURN = qenum(Qt, 'Key.Key_Return')
KEY_ENTER = qenum(Qt, 'Key.Key_Enter')
KEY_F5 = qenum(Qt, 'Key.Key_F5')
ACTIVATION_CHANGE = qenum(QEvent, 'Type.ActivationChange')
PALETTE_TEXT = qenum(QPalette, 'ColorRole.Text')
PALETTE_BASE = qenum(QPalette, 'ColorRole.Base')
PALETTE_HIGHLIGHT = qenum(QPalette, 'ColorRole.Highlight')
NO_ANCHOR = qenum(QGraphicsView, 'ViewportAnchor.NoAnchor')
CONTROL_MODIFIER = qenum(Qt, 'KeyboardModifier.ControlModifier')
NO_SCROLL_PHASE = qenum(Qt, 'ScrollPhase.NoScrollPhase')
NATIVE_GESTURE = qenum(QEvent, 'Type.NativeGesture')
GESTURE_BEGIN = qenum(Qt, 'NativeGestureType.BeginNativeGesture')
GESTURE_ZOOM = qenum(Qt, 'NativeGestureType.ZoomNativeGesture')
try:
    ## Qt 6.2 and later.
    GESTURE_PAN = qenum(Qt, 'NativeGestureType.PanNativeGesture')
except AttributeError:
    GESTURE_PAN = None

def event_pos(event):
    '''Mouse event position as QPoint, Qt6 and Qt5.'''
    if hasattr(event, 'position'):
        return event.position().toPoint()
    return event.pos()

COLOR_LIBRARY = QColor('#2e9d4f')
COLOR_DISCOVERED = QColor('#e8871e')
COLOR_REJECTED = QColor('#9a9a9a')
COLOR_QUEUED = QColor('#2f6fd6')
COLOR_GONE = QColor('#d0312d')

## story titles under the nodes, in screen pixels.
LABEL_WIDTH = 160.0
LABEL_PIXELS = 11
## HTTP status codes of sites asking to slow down, and how long to
## wait before each new try.  AO3's "bot servers" are often busy for
## a short while only.
SLOW_DOWN_CODES = (429, 503, 525)
SLOW_DOWN_WAITS = (30, 60, 120)
## AO3 can take a minute or more for a list page when busy.  Wait
## for it instead of giving up after connect_timeout and sending the
## same slow request again (which gets HTTP 429).
LIST_PAGE_INI = 'connect_timeout:%d\nmax_request_retries:0'

def site_message(e):
    '''Short text of an error page, like AO3's "The bot servers are
    currently overloaded...".'''
    data = getattr(e, 'data', None) or b''
    if isinstance(data, bytes):
        data = data.decode('utf-8', 'replace')
    if not data or len(data) > 5000:
        return ''
    text = sg.strip_html(data)
    return text[:400] + ('\u2026' if len(text) > 400 else '')

def is_timeout(e):
    '''requests/urllib3 read and connect timeouts.'''
    while e is not None:
        if 'timeout' in type(e).__name__.lower() or 'timed out' in str(e).lower():
            return True
        e = e.__cause__ or e.__context__
    return False

## sizes, layout and edges ------------------------------------------

def node_radius(node, size_by):
    if size_by == 'kudos':
        val = node.kudos
        return 6.0 + 3.0 * math.log10(1.0 + val / 10.0) if val else 7.0
    val = node.words
    return 6.0 + 4.0 * math.log10(1.0 + val / 1000.0) if val else 7.0

def edge_pen(edge, discovered, text_color, highlight=None):
    color = QColor(highlight or text_color)
    if edge.kind == 'series':
        width, style, alpha = 3.0, SOLID_LINE, 200
    elif edge.kind == 'author':
        width, style, alpha = 1.6, SOLID_LINE, 150
    else:
        width, style, alpha = 1.2, DASH_LINE, int(60 + 140 * min(1.0, edge.weight * 2))
    if discovered:
        alpha = int(alpha * 0.7)
    if highlight:
        width *= 1.6
        alpha = 230
    color.setAlpha(alpha)
    pen = QPen(color, width, style)
    pen.setCapStyle(ROUND_CAP)
    return pen

class EdgeItem(QGraphicsLineItem):
    def __init__(self, edge, a, b, dialog):
        QGraphicsLineItem.__init__(self)
        self.edge = edge
        self.a = a
        self.b = b
        self.dialog = dialog
        self.highlighted = False
        self.setZValue(0)
        a.edges.append(self)
        b.edges.append(self)
        self.set_pen()
        self.update_line()

    def set_pen(self):
        discovered = not (self.a.node.in_library and self.b.node.in_library)
        self.setPen(edge_pen(self.edge, discovered, self.dialog.text_color,
                             self.dialog.highlight_color if self.highlighted else None))

    def update_line(self):
        self.setLine(QLineF(self.a.pos(), self.b.pos()))

    def other(self, item):
        return self.b if item is self.a else self.a

class LabelItem(QGraphicsItem):
    '''
    A story's title under its node, the same size on screen at any
    zoom.  StoryGraphDialog.update_labels() shows only labels that
    don't overlap others.
    '''
    def __init__(self, node_item):
        QGraphicsItem.__init__(self, node_item)
        self.node_item = node_item
        dialog = node_item.dialog
        metrics = dialog.label_metrics
        self.text = metrics.elidedText(node_item.node.title or node_item.node.key,
                                       ELIDE_RIGHT, LABEL_WIDTH)
        advance = getattr(metrics, 'horizontalAdvance', None) or metrics.width
        self.w = advance(self.text) + 8.0
        self.h = metrics.height() + 2.0
        self.setFlag(ITEM_IGNORES_TRANSFORMATIONS, True)
        self.setAcceptedMouseButtons(NO_BUTTON)
        self.setVisible(False)
        self.place()

    def place(self):
        self.setPos(0, self.node_item.r + 2)

    def boundingRect(self):
        return QRectF(-self.w / 2, 0, self.w, self.h)

    def paint(self, painter, option, widget=None):
        dialog = self.node_item.dialog
        rect = self.boundingRect()
        background = QColor(dialog.base_color)
        background.setAlpha(200)
        painter.setPen(QPen(NO_PEN))
        painter.setBrush(QBrush(background))
        painter.drawRoundedRect(rect, 3, 3)
        painter.setFont(dialog.label_font)
        painter.setPen(QPen(dialog.text_color))
        painter.drawText(rect, ALIGN_CENTER, self.text)

class NodeItem(QGraphicsItem):
    def __init__(self, node, radius, dialog):
        QGraphicsItem.__init__(self)
        self.node = node
        self.r = radius
        self.dialog = dialog
        self.edges = []
        self.hovered = False
        self.match = False
        self._tooltip = False
        self.setFlag(ITEM_SELECTABLE, True)
        self.setFlag(ITEM_MOVABLE, True)
        self.setFlag(ITEM_SENDS_GEOMETRY, True)
        self.setAcceptHoverEvents(True)
        self.z = 3 if node.in_library else 2
        self.setZValue(self.z)
        self.label = LabelItem(self)

    def set_radius(self, radius):
        self.prepareGeometryChange()
        self.r = radius
        self.label.place()

    def boundingRect(self):
        r = self.r + 5
        return QRectF(-r, -r, 2 * r, 2 * r)

    def shape(self):
        path = QPainterPath()
        path.addEllipse(QPointF(0, 0), self.r + 2, self.r + 2)
        return path

    def fill_color(self):
        if self.node.in_library:
            return COLOR_LIBRARY
        if self.node.rejected:
            return COLOR_REJECTED
        return COLOR_DISCOVERED

    def paint(self, painter, option, widget=None):
        node = self.node
        r = self.r
        fill = QColor(self.fill_color())
        if self.hovered:
            fill = fill.lighter(120)
        selected = self.isSelected()
        if selected:
            painter.setPen(QPen(self.dialog.highlight_color, 4.0))
            painter.setBrush(QBrush())
            painter.drawEllipse(QPointF(0, 0), r + 3.5, r + 3.5)
        outline = QColor(fill).darker(150)
        painter.setPen(QPen(outline, 1.2))
        painter.setBrush(QBrush(fill))
        painter.drawEllipse(QPointF(0, 0), r, r)
        if not node.in_library and not node.rejected:
            ## not downloaded: hollow center as a second cue besides color.
            painter.setPen(QPen(QColor(255, 255, 255, 200), max(1.0, r * 0.25)))
            painter.setBrush(QBrush())
            painter.drawEllipse(QPointF(0, 0), r * 0.45, r * 0.45)
        if node.queued and not node.in_library:
            pen = QPen(COLOR_QUEUED, 2.0, DOT_LINE)
            painter.setPen(pen)
            painter.setBrush(QBrush())
            painter.drawEllipse(QPointF(0, 0), r + 2.5, r + 2.5)
        if node.gone:
            painter.setPen(QPen(COLOR_GONE, 2.0))
            d = r * 0.6
            painter.drawLine(QPointF(-d, -d), QPointF(d, d))
            painter.drawLine(QPointF(-d, d), QPointF(d, -d))

    def itemChange(self, change, value):
        if change == ITEM_POSITION_CHANGED:
            for edge in self.edges:
                edge.update_line()
        return QGraphicsItem.itemChange(self, change, value)

    def hoverEnterEvent(self, event):
        self.hovered = True
        if not self._tooltip:
            self._tooltip = True
            self.setToolTip(self.dialog.node_tooltip(self.node))
        ## title on top of everything while hovered.
        self.setZValue(10)
        self.label.setVisible(True)
        self.update()
        QGraphicsItem.hoverEnterEvent(self, event)

    def hoverLeaveEvent(self, event):
        self.hovered = False
        self.setZValue(self.z)
        self.update()
        self.dialog.schedule_labels()
        QGraphicsItem.hoverLeaveEvent(self, event)

    def mouseReleaseEvent(self, event):
        QGraphicsItem.mouseReleaseEvent(self, event)
        self.dialog.positions_dirty = True
        self.dialog.schedule_labels()

class GraphView(QGraphicsView):
    def __init__(self, scene, dialog):
        QGraphicsView.__init__(self, scene, dialog)
        self.dialog = dialog
        self.setRenderHints(ANTIALIASING | TEXT_ANTIALIASING)
        self.setDragMode(RUBBER_BAND_DRAG)
        self.setTransformationAnchor(ANCHOR_UNDER_MOUSE)
        self.setResizeAnchor(ANCHOR_VIEW_CENTER)
        self.setViewportUpdateMode(SMART_UPDATE)
        self._pan = None
        ## fractions of pixels of touchpad moves not scrolled yet.
        self._pan_rest = [0.0, 0.0]
        ## this pinch also sends pan events.
        self._gesture_pans = False
        self.space_down = False
        ## user zoomed or panned, don't fit the view automatically.
        self.user_moved = False

    def zoom_by(self, factor, pos=None):
        '''Zoom by factor, keeping the map point at viewport position
        pos (else under the mouse) in place.'''
        cur = self.transform().m11() or 1.0
        new = min(8.0, max(0.02, cur * factor))
        factor = new / cur
        if pos is None:
            self.scale(factor, factor)
        else:
            point = self.mapToScene(pos)
            anchor = self.transformationAnchor()
            self.setTransformationAnchor(NO_ANCHOR)
            self.scale(factor, factor)
            self.setTransformationAnchor(anchor)
            moved = self.mapFromScene(point) - pos
            self.pan_by(-moved.x(), -moved.y())
        self.user_moved = True
        self.dialog.schedule_labels()

    def pan_by(self, dx, dy):
        '''Move the map dx, dy pixels on screen.'''
        rest = self._pan_rest
        rest[0] += dx
        rest[1] += dy
        (ix, iy) = (int(rest[0]), int(rest[1]))
        rest[0] -= ix
        rest[1] -= iy
        if ix:
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - ix)
        if iy:
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - iy)
        self.user_moved = True

    def from_touchpad(self, event):
        '''Wheel event from two fingers on a touchpad, not a mouse
        wheel.  Touchpads send scroll phases and pixels on Wayland and
        macOS, X11 marks the device.'''
        try:
            if event.phase() != NO_SCROLL_PHASE or not event.pixelDelta().isNull():
                return True
            device = event.pointingDevice()
            return device is not None and device.type() == device.DeviceType.TouchPad
        except Exception:
            return False

    def wheelEvent(self, event):
        if self.from_touchpad(event) and not event.modifiers() & CONTROL_MODIFIER:
            ## two fingers move the map, pinching zooms.
            delta = event.pixelDelta()
            if delta.isNull():
                ## X11: 120 per 15 pixels.
                angle = event.angleDelta()
                self.pan_by(angle.x() / 8.0, angle.y() / 8.0)
            else:
                self.pan_by(delta.x(), delta.y())
        else:
            delta = event.angleDelta().y()
            if delta:
                self.zoom_by(1.0015 ** delta, event_pos(event))
        event.accept()

    def viewportEvent(self, event):
        if event.type() == NATIVE_GESTURE:
            self.native_gesture(event)
            event.accept()
            return True
        return QGraphicsView.viewportEvent(self, event)

    def native_gesture(self, event):
        '''Touchpad pinch: zoom at the fingers and move the map with
        them at the same time.'''
        kind = event.gestureType()
        if kind == GESTURE_BEGIN:
            self._gesture_pans = False
        elif kind == GESTURE_PAN:
            ## X11 sends the fingers' move as a pan event.
            self._gesture_pans = True
            self.gesture_pan(event)
        elif kind == GESTURE_ZOOM:
            if event.value():
                self.zoom_by(1.0 + event.value(), event_pos(event))
            if not self._gesture_pans:
                self.gesture_pan(event)

    def gesture_pan(self, event):
        delta = getattr(event, 'delta', None)
        if delta is not None:
            delta = delta()
            if not delta.isNull():
                self.pan_by(delta.x(), delta.y())

    def mousePressEvent(self, event):
        if event.button() == MIDDLE_BUTTON or (event.button() == LEFT_BUTTON and self.space_down):
            self._pan = event_pos(event)
            self.viewport().setCursor(CLOSED_HAND)
            event.accept()
            return
        QGraphicsView.mousePressEvent(self, event)

    def mouseMoveEvent(self, event):
        if self._pan is not None:
            pos = event_pos(event)
            delta = pos - self._pan
            self._pan = pos
            self.pan_by(delta.x(), delta.y())
            event.accept()
            return
        QGraphicsView.mouseMoveEvent(self, event)

    def mouseReleaseEvent(self, event):
        if self._pan is not None:
            self._pan = None
            self.viewport().unsetCursor()
            event.accept()
            return
        QGraphicsView.mouseReleaseEvent(self, event)

    def node_at(self, pos):
        for item in self.items(pos):
            if isinstance(item, NodeItem):
                return item
        return None

    def mouseDoubleClickEvent(self, event):
        item = self.node_at(event_pos(event))
        if item is not None:
            self.dialog.activate_node(item.node)
            event.accept()
            return
        QGraphicsView.mouseDoubleClickEvent(self, event)

    def contextMenuEvent(self, event):
        item = self.node_at(event.pos())
        if item is None:
            self.dialog.show_map_menu(event.globalPos())
            event.accept()
            return
        if not item.isSelected():
            self.scene().clearSelection()
            item.setSelected(True)
        self.dialog.show_context_menu(event.globalPos())
        event.accept()

    def keyPressEvent(self, event):
        key = event.key()
        if key in (KEY_PLUS, KEY_EQUAL):
            self.zoom_by(1.25)
        elif key == KEY_MINUS:
            self.zoom_by(0.8)
        elif key == KEY_0:
            self.dialog.fit_view()
        elif key == KEY_SPACE and not event.isAutoRepeat():
            self.space_down = True
        else:
            QGraphicsView.keyPressEvent(self, event)

    def keyReleaseEvent(self, event):
        if event.key() == KEY_SPACE and not event.isAutoRepeat():
            self.space_down = False
        QGraphicsView.keyReleaseEvent(self, event)

## library reading ----------------------------------------------------

def scan_library(db):
    '''
    Story URLs of all library books, without opening any book.
    Returns {'bysite':{site:[ids]}, 'keys':{key:[ids]},
    'urls':{id:(key, url)}, 'otw':{site:bool}, 'nourl':count}.
    '''
    start = time.time()
    api = db.new_api
    ids = sorted(api.all_book_ids())
    idents = api.all_field_for('identifiers', ids)
    result = {'bysite':defaultdict(list), 'keys':defaultdict(list),
              'urls':{}, 'otw':{}, 'nourl':0}
    for book_id in ids:
        ident = idents.get(book_id) or {}
        url = (ident.get('url') or ident.get('uri') or '').replace('|',':')
        found = sg.classify_url(url) if url else None
        if not found:
            result['nourl'] += 1
            continue
        (key, site, otw) = found
        result['bysite'][site].append(book_id)
        result['keys'][key].append(book_id)
        result['urls'][book_id] = (key, url)
        result['otw'][site] = otw
    logger.debug("Story Map: scanned %d books in %.2fs"%(len(ids),time.time()-start))
    return result

def read_site_books(plugin, db, ids, library):
    '''Book dicts for StoryGraph.add_library_book(), all fields read
    in bulk.'''
    start = time.time()
    api = db.new_api
    def field(name):
        return api.all_field_for(name, ids)
    titles = field('title')
    authors = field('authors')
    tags = field('tags')
    series = field('series')
    series_index = field('series_index')
    author_links = plugin.get_link_map('authors')
    series_links = plugin.get_link_map('series')

    custom_columns = plugin.gui.library_view.model().custom_columns
    colvals = {}
    for col, meta in prefs['custom_cols'].items():
        if col in custom_columns and meta in sg.KINDS + ('numWords','kudos','status','chapterslashtotal'):
            try:
                colvals[meta] = field(col)
            except Exception as e:
                logger.debug("Story Map: reading column %s failed: %s"%(col,e))
    saved = None
    if prefs['savemetacol'] and prefs['savemetacol'] in custom_columns:
        try:
            saved = field(prefs['savemetacol'])
        except Exception as e:
            logger.debug("Story Map: reading column %s failed: %s"%(prefs['savemetacol'],e))

    books = []
    for book_id in ids:
        (key, url) = library['urls'][book_id]
        names = list(authors.get(book_id) or ())
        booktags = list(tags.get(book_id) or ())
        sname = series.get(book_id)
        book = {'key':key, 'url':url, 'calibre_id':book_id,
                'title':titles.get(book_id),
                'authors':names,
                'author_urls':[ author_links.get(name) for name in names ],
                'series':sname,
                'series_index':series_index.get(book_id) if sname else None,
                'series_url':series_links.get(sname) if sname else None,
                'tags':booktags,
                'gone':GONE_TAG in booktags}
        kinded = {}
        for meta, vals in colvals.items():
            val = vals.get(book_id)
            if meta in sg.KINDS:
                kinded[meta] = sg.as_list(val)
            elif meta == 'numWords':
                book['words'] = val
            elif meta == 'chapterslashtotal':
                book['chapters'] = val
            elif val is not None:
                book[meta] = val
        if saved and saved.get(book_id):
            md = sg.parse_saved_metadata(saved.get(book_id))
            for kind in sg.KINDS:
                if md.get(kind):
                    kinded[kind] = md[kind]
            if md.get('authorUrl') and not any(book['author_urls']):
                book['author_urls'] = sg.as_list(md['authorUrl'])
            if md.get('numWords'):
                book['words'] = md['numWords']
            if md.get('kudos'):
                book['kudos'] = md['kudos']
            if md.get('seriesUrl') and sname and not book['series_url']:
                book['series_url'] = md['seriesUrl']
        if kinded:
            book['kinded'] = kinded
        books.append(book)
    logger.debug("Story Map: read %d books in %.2fs"%(len(books),time.time()-start))
    return books

def cache_file_path(db):
    from calibre.utils.config import config_dir
    library_id = str(getattr(db, 'library_id', None) or 'default')
    library_id = re.sub(r'[^\w.-]', '_', library_id)
    return os.path.join(config_dir, 'plugins', 'fanficfare_storygraph', library_id+'.json')

## the dialog ---------------------------------------------------------

class StoryGraphDialog(SizePersistedDialog):

    def __init__(self, gui, plugin):
        ## no parent so the library window can come to the front.
        SizePersistedDialog.__init__(self, None, 'fff:story graph dialog')
        self.gui = gui
        self.plugin = plugin
        self.setWindowFlags(WINDOW_FLAGS)
        self.setModal(False)
        self.setWindowTitle(_('FanFicFare Story Map'))
        self.setWindowIcon(plugin.qaction.icon())

        self.text_color = self.palette().color(PALETTE_TEXT)
        self.base_color = self.palette().color(PALETTE_BASE)
        self.highlight_color = self.palette().color(PALETTE_HIGHLIGHT)
        self.label_font = QFont(self.font())
        self.label_font.setPixelSize(LABEL_PIXELS)
        self.label_metrics = QFontMetricsF(self.label_font)

        self.db = None
        self.library = None
        self.cache = None
        self.cache_path = None
        self.graph = None
        self.site = None
        self.items = {}
        self.edge_items = []
        self.highlighted = []
        ## keys sent to the Add dialog, until they're in the library.
        self.queued = set()
        self.fetch_options = {}
        self.fetching = False
        ## seconds a list page took, for estimates.
        self.page_seconds = 30.0
        self.forces = None
        self.fit_pending = False
        self.positions_dirty = False
        self.library_dirty = False
        self.last_modified = None
        self.last_check = 0

        self.layout_timer = QTimer(self)
        self.layout_timer.setInterval(30)
        self.layout_timer.timeout.connect(self.layout_tick)
        self.label_timer = QTimer(self)
        self.label_timer.setSingleShot(True)
        self.label_timer.setInterval(120)
        self.label_timer.timeout.connect(self.update_labels)

        self.build_ui()
        self.plugin.download_finished_signal.connect(self.on_download_finished)
        self.resize_dialog()

    def sizeHint(self):
        return QSize(1150, 800)

    ## -- UI

    def build_ui(self):
        main = QVBoxLayout(self)
        self.setLayout(main)

        row = QHBoxLayout()
        main.addLayout(row)
        row.addWidget(QLabel(_('Site:')))
        self.site_combo = QComboBox(self)
        self.site_combo.setMinimumWidth(220)
        self.site_combo.currentIndexChanged.connect(self.site_changed)
        row.addWidget(self.site_combo)
        row.addSpacing(12)
        row.addWidget(QLabel(_('Filter:')))
        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText(_('Title, author or fandom'))
        self.filter_edit.setToolTip(_('Highlight matching stories.  Enter selects them, Esc clears.'))
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self.filter_changed)
        self.filter_edit.returnPressed.connect(self.select_matches)
        row.addWidget(self.filter_edit, 1)
        row.addSpacing(12)
        fit = QPushButton(_('Fit'), self)
        fit.setToolTip(_('Show the whole map (key 0).  Zoom with the mouse wheel, Ctrl+scrolling or pinching the touchpad, '
                         'pan with two fingers on the touchpad, the middle mouse button or Space+drag.'))
        fit.setAutoDefault(False)
        fit.clicked.connect(partial(self.fit_view, True))
        row.addWidget(fit)
        relayout = QPushButton(_('Re-layout'), self)
        relayout.setToolTip(_('Arrange all stories anew.'))
        relayout.setAutoDefault(False)
        relayout.clicked.connect(self.relayout)
        row.addWidget(relayout)
        reload_button = QToolButton(self)
        reload_button.setText(_('Reload'))
        reload_button.setPopupMode(MENU_BUTTON_POPUP)
        reload_button.setToolTip(_('Read the library again (F5).'))
        reload_button.clicked.connect(self.refresh_library)
        menu = QMenu(reload_button)
        menu.addAction(_('Read Library Again'), self.refresh_library)
        menu.addSeparator()
        self.forget_action = self.add_forget_all(menu)
        menu.aboutToShow.connect(self.update_forget_action)
        reload_button.setMenu(menu)
        row.addWidget(reload_button)

        row = QHBoxLayout()
        main.addLayout(row)
        self.authors_button = QToolButton(self)
        self.authors_button.setText(_('Load Author Works'))
        self.authors_button.setPopupMode(MENU_BUTTON_POPUP)
        self.authors_button.clicked.connect(partial(self.load_author_works, True))
        menu = QMenu(self.authors_button)
        menu.addAction(_('Of Selected Stories'), partial(self.load_author_works, True))
        menu.addAction(_('Of All Library Books'), partial(self.load_author_works, False))
        menu.addSeparator()
        menu.addAction(_('Of Selected Stories, Fetch Again'), partial(self.load_author_works, True, True))
        self.authors_button.setMenu(menu)
        row.addWidget(self.authors_button)
        self.similar_button = QToolButton(self)
        self.similar_button.setText(_('Find Similar'))
        self.similar_button.setPopupMode(MENU_BUTTON_POPUP)
        self.similar_button.clicked.connect(partial(self.find_similar, True))
        menu = QMenu(self.similar_button)
        menu.addAction(_('To Selected Stories'), partial(self.find_similar, True))
        menu.addAction(_('To All Library Books'), partial(self.find_similar, False))
        menu.addSeparator()
        menu.addAction(_('To Selected Stories, Search Again'), partial(self.find_similar, True, True))
        self.similar_button.setMenu(menu)
        row.addWidget(self.similar_button)
        row.addSpacing(12)
        self.show_discovered = QCheckBox(_('Show not downloaded'), self)
        self.show_discovered.setChecked(gprefs.get('fff:story graph:show discovered', True))
        self.show_discovered.toggled.connect(self.visibility_changed)
        row.addWidget(self.show_discovered)
        self.show_rejected = QCheckBox(_('Show rejected'), self)
        self.show_rejected.setChecked(gprefs.get('fff:story graph:show rejected', False))
        self.show_rejected.toggled.connect(self.visibility_changed)
        row.addWidget(self.show_rejected)
        row.addSpacing(12)
        row.addWidget(QLabel(_('Size by:')))
        self.size_combo = QComboBox(self)
        self.size_combo.addItem(_('Words'), 'words')
        self.size_combo.addItem(_('Kudos'), 'kudos')
        self.size_combo.setCurrentIndex(1 if gprefs.get('fff:story graph:size by', 'words') == 'kudos' else 0)
        self.size_combo.currentIndexChanged.connect(self.size_changed)
        row.addWidget(self.size_combo)
        row.addStretch(1)

        self.scene = QGraphicsScene(self)
        self.scene.selectionChanged.connect(self.selection_changed)
        self.view = GraphView(self.scene, self)
        self.view.setBackgroundBrush(QBrush(self.palette().color(PALETTE_BASE)))
        main.addWidget(self.view, 1)

        row = QHBoxLayout()
        main.addLayout(row)
        self.legend = QLabel(self)
        row.addWidget(self.legend)
        row.addSpacing(16)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        row.addWidget(self.status, 1)
        self.add_button = QPushButton(get_icon('plus.png'), '', self)
        self.add_button.setAutoDefault(False)
        self.add_button.clicked.connect(self.add_selected)
        row.addWidget(self.add_button)
        self.update_add_button()

    def keyPressEvent(self, event):
        key = event.key()
        if key == KEY_ESCAPE and self.filter_edit.text():
            self.filter_edit.clear()
            return
        if key in (KEY_RETURN, KEY_ENTER):
            ## don't close the window.
            return
        if key == KEY_F5:
            self.refresh_library()
            return
        SizePersistedDialog.keyPressEvent(self, event)

    def changeEvent(self, event):
        SizePersistedDialog.changeEvent(self, event)
        if event.type() == ACTIVATION_CHANGE and self.isActiveWindow() and self.graph is not None:
            ## books added or removed elsewhere.
            QTimer.singleShot(200, self.check_library_changed)

    ## -- open, close

    def show_map(self):
        self.show()
        self.raise_()
        self.activateWindow()
        if self.graph is None:
            ## paint the window first.
            QTimer.singleShot(50, self.load_library)
        elif self.library_dirty:
            QTimer.singleShot(50, self.refresh_library)

    def dialog_closing(self, result):
        self.stop_layout()
        try:
            self.save_cache()
        except Exception as e:
            logger.warning("Story Map: saving failed: %s"%e)
        SizePersistedDialog.dialog_closing(self, result)

    def closeEvent(self, event):
        if self.fetching:
            event.ignore()
            return
        SizePersistedDialog.closeEvent(self, event)

    def cleanup(self):
        '''Before the plugin drops the dialog.'''
        self.stop_layout()
        try:
            self.plugin.download_finished_signal.disconnect(self.on_download_finished)
        except Exception:
            pass

    ## -- library and cache

    def load_library(self):
        self.db = self.gui.current_db
        with busy_cursor():
            self.library = scan_library(self.db)
            self.last_modified = self.library_last_modified()
            self.load_cache()
            self.fill_sites()
        if not self.library['bysite']:
            self.set_status(_('No books with story URLs in this library.'))
            return
        self.rebuild(fit=True)

    def library_last_modified(self):
        try:
            return self.db.new_api.last_modified()
        except Exception:
            return None

    def check_library_changed(self, force=False):
        if self.fetching or self.graph is None or (not force and time.time() - self.last_check < 3):
            return
        self.last_check = time.time()
        if self.library_last_modified() != self.last_modified:
            self.refresh_library()

    def on_download_finished(self):
        if self.isVisible():
            QTimer.singleShot(500, self.refresh_library)
        else:
            self.library_dirty = True

    def refresh_library(self, *args):
        if self.fetching or self.db is None:
            return
        self.library_dirty = False
        with busy_cursor():
            self.library = scan_library(self.db)
            self.last_modified = self.library_last_modified()
            rejecturllist.clear_cache()
            self.fill_sites()
        self.rebuild()

    def load_cache(self):
        self.cache_path = cache_file_path(self.db)
        text = None
        try:
            if os.path.exists(self.cache_path):
                with open(self.cache_path, 'r', encoding='utf-8') as f:
                    text = f.read()
        except Exception as e:
            logger.warning("Story Map: reading %s failed: %s"%(self.cache_path,e))
        self.cache = sg.load_cache(text)

    def save_cache(self):
        if self.cache is None or not self.cache_path:
            return
        self.store_positions()
        os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
        tmp = self.cache_path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(sg.dump_cache(self.cache))
        os.replace(tmp, self.cache_path)
        self.positions_dirty = False

    def section(self, site=None):
        return sg.site_section(self.cache, site or self.site)

    def store_positions(self):
        '''Remember where the stories shown are, for the graph's site.'''
        if self.graph is None or not self.items or self.cache is None:
            return
        section = self.section(self.graph.site)
        positions = sg.get_positions(section)
        for key, item in self.items.items():
            pos = item.pos()
            positions[key] = (pos.x(), pos.y())
        ## keep only stories still on the map, plus library books
        ## (hidden ones too).
        keep = set(self.items) | set(self.library['keys'])
        sg.set_positions(section, dict( (k, v) for k, v in positions.items() if k in keep ))

    def fill_sites(self):
        counts = sorted( ((len(ids), site) for site, ids in self.library['bysite'].items()),
                         key=lambda x : (-x[0], x[1]) )
        want = self.site or gprefs.get('fff:story graph:site', 'archiveofourown.org')
        self.site_combo.blockSignals(True)
        self.site_combo.clear()
        index = 0
        for i, (count, site) in enumerate(counts):
            self.site_combo.addItem('%s (%d)'%(site,count), site)
            if site == want:
                index = i
        if counts:
            self.site_combo.setCurrentIndex(index)
            self.site = self.site_combo.itemData(index)
        self.site_combo.blockSignals(False)
        self.update_buttons()

    def site_changed(self, index):
        site = self.site_combo.itemData(index)
        if not site or site == self.site:
            return
        self.store_positions()
        self.site = site
        gprefs['fff:story graph:site'] = site
        self.update_buttons()
        self.view.user_moved = False
        self.rebuild(fit=True)

    def is_otw(self):
        return bool(self.library and self.library['otw'].get(self.site))

    def update_buttons(self):
        otw = self.is_otw()
        self.authors_button.setEnabled(otw)
        self.similar_button.setEnabled(otw)
        if otw:
            self.authors_button.setToolTip(_('Fetch the works lists of the authors of the selected stories (or of all library books).'))
            self.similar_button.setToolTip(_('Search the site for stories with tags like the selected stories (or all library books).'))
        else:
            for button in (self.authors_button, self.similar_button):
                button.setToolTip(_('Finding stories on the web is only available for AO3 and other OTW archives.'))

    def params(self):
        return {'tag_edges_per_book':prefs['graph_tag_edges_per_book'],
                'min_similarity':prefs['graph_min_similarity'],
                'similar_per_book':prefs['graph_similar_per_book']}

    def rebuild(self, fit=False, relayout=False):
        '''Build the graph of the current site from the library and
        cache, keeping positions of stories already shown.'''
        if self.library is None or self.site is None:
            return
        self.stop_layout()
        self.store_positions()
        start = time.time()
        with busy_cursor():
            ids = self.library['bysite'].get(self.site, [])
            books = read_site_books(self.plugin, self.db, ids, self.library)
            section = self.section()
            graph = sg.build_graph(self.site, books, section, self.params(),
                                   is_rejected=rejecturllist.check)
            for key in list(self.queued):
                node = graph.nodes.get(key)
                if node is None or node.in_library:
                    self.queued.discard(key)
                else:
                    node.queued = True
            self.graph = graph
            positions = {} if relayout else sg.get_positions(section)
            logger.debug("Story Map: built graph %s in %.2fs"%(graph.counts(),time.time()-start))
            self.populate_scene(positions, fit)

    def populate_scene(self, positions, fit=False):
        graph = self.graph
        size_by = self.size_combo.currentData()
        self.scene.blockSignals(True)
        selected = set( item.node.key for item in self.selected_items() )
        self.scene.clear()
        self.scene.blockSignals(False)
        self.items = {}
        self.edge_items = []
        self.highlighted = []
        self.scene.setItemIndexMethod(NO_INDEX)
        for key in sorted(graph.nodes):
            node = graph.nodes[key]
            item = NodeItem(node, node_radius(node, size_by), self)
            if key in positions:
                item.setPos(QPointF(*positions[key]))
            self.scene.addItem(item)
            self.items[key] = item
        for pair, edge in sorted(graph.edges.items()):
            item = EdgeItem(edge, self.items[edge.a], self.items[edge.b], self)
            self.scene.addItem(item)
            self.edge_items.append(item)
        self.apply_filter()
        self.apply_visibility()
        for key in selected:
            if key in self.items:
                self.items[key].setSelected(True)
        known = dict( (k, positions[k]) for k in graph.nodes if k in positions )
        self.fit_pending = fit or not known
        if len(known) == len(graph.nodes):
            self.layout_finished(save=False)
        else:
            self.start_layout(known)
        self.update_legend()
        self.update_status()
        self.update_add_button()
        self.schedule_labels()

    ## -- layout

    def start_layout(self, known):
        radii = dict( (k, item.r) for k, item in self.items.items() )
        order = dict( (k, (sg.norm_text((n.fandoms or [''])[0]), sg.norm_text(n.title)))
                      for k, n in self.graph.nodes.items() )
        self.forces = ForceLayout(list(self.graph.nodes), self.graph.layout_edges(),
                                  radii=radii, seed=1, positions=known or None, order=order)
        for key, (x, y) in self.forces.positions.items():
            self.items[key].setPos(QPointF(x, y))
        self.set_status(_('Arranging %d stories...')%len(self.forces.moving_positions))
        if self.fit_pending:
            self.fit_view(user=False)
        self.layout_timer.start()

    def layout_tick(self):
        if self.forces is None:
            self.layout_timer.stop()
            return
        start = time.time()
        done = False
        while time.time() - start < 0.04:
            done = self.forces.step(1)
            if done:
                break
        for key, (x, y) in self.forces.moving_positions.items():
            self.items[key].setPos(QPointF(x, y))
        if self.fit_pending and not self.view.user_moved:
            self.fit_view(user=False)
        self.schedule_labels()
        if done:
            self.layout_timer.stop()
            self.forces = None
            self.layout_finished()

    def layout_finished(self, save=True):
        self.scene.setItemIndexMethod(BSP_INDEX)
        rect = self.scene.itemsBoundingRect()
        self.scene.setSceneRect(rect.adjusted(-300, -300, 300, 300))
        if self.fit_pending and not self.view.user_moved:
            self.fit_view(user=False)
        self.fit_pending = False
        self.update_status()
        if save:
            ## reopening shows the map without arranging it again.
            try:
                self.save_cache()
            except Exception as e:
                logger.warning("Story Map: saving failed: %s"%e)

    def stop_layout(self):
        if self.forces is not None:
            self.layout_timer.stop()
            ## keep where the nodes are now.
            self.forces = None
            self.scene.setItemIndexMethod(BSP_INDEX)

    def relayout(self, *args):
        if self.graph is None:
            return
        self.view.user_moved = False
        self.stop_layout()
        self.fit_pending = True
        self.start_layout({})

    def fit_view(self, user=True, *args):
        items = [ i for i in self.items.values() if i.isVisible() ]
        if not items:
            return
        rect = QRectF()
        for item in items:
            rect = rect.united(item.sceneBoundingRect())
        self.fit_rect(rect)
        if user:
            self.view.user_moved = False

    def fit_rect(self, rect):
        rect = rect.adjusted(-40, -40, 40, 40)
        self.view.fitInView(rect, qenum(Qt, 'AspectRatioMode.KeepAspectRatio'))
        ## not too close for a few stories.
        if self.view.transform().m11() > 2.0:
            self.view.resetTransform()
            self.view.scale(2.0, 2.0)
            self.view.centerOn(rect.center())
        self.schedule_labels()

    def schedule_labels(self):
        '''Update which titles show, at most a few times a second.'''
        if not self.label_timer.isActive():
            self.label_timer.start()

    def update_labels(self):
        '''
        Show the titles that fit: hovered, selected and filter matches
        first, then library books with most connections, then the
        rest, each only where it doesn't cover another title or node.
        Zooming in shows more of them.
        '''
        if not self.items:
            return
        scale = self.view.transform().m11() or 1.0
        visible = [ i for i in self.items.values() if i.isVisible() ]
        def priority(item):
            node = item.node
            return (0 if item.hovered else 1,
                    0 if item.isSelected() else 1,
                    0 if item.match else 1,
                    0 if node.in_library else 1,
                    -len(item.edges), -item.r, node.key)
        cell = (LABEL_WIDTH + 10.0) / scale
        grid = {}
        def cells(x1, y1, x2, y2):
            for cx in range(int(math.floor(x1 / cell)), int(math.floor(x2 / cell)) + 1):
                for cy in range(int(math.floor(y1 / cell)), int(math.floor(y2 / cell)) + 1):
                    yield (cx, cy)
        def add(rect):
            for c in cells(*rect[:4]):
                grid.setdefault(c, []).append(rect)
        def hits(rect):
            (x1, y1, x2, y2, owner) = rect
            for c in cells(x1, y1, x2, y2):
                for (a1, b1, a2, b2, other) in grid.get(c, ()):
                    if other is not owner and a1 < x2 and x1 < a2 and b1 < y2 and y1 < b2:
                        return True
            return False
        ## nodes big enough to see are in the way of titles.
        for item in visible:
            if item.r * scale >= 3:
                p = item.pos()
                add((p.x() - item.r, p.y() - item.r, p.x() + item.r, p.y() + item.r, item))
        for item in sorted(visible, key=priority):
            label = item.label
            p = item.pos()
            w = label.w / scale
            top = p.y() + item.r + 2
            rect = (p.x() - w / 2, top, p.x() + w / 2, top + label.h / scale, item)
            show = item.hovered or not hits(rect)
            if show:
                add(rect)
            label.setVisible(show)

    ## -- display

    def size_changed(self, index):
        size_by = self.size_combo.itemData(index)
        gprefs['fff:story graph:size by'] = size_by
        for item in self.items.values():
            item.set_radius(node_radius(item.node, size_by))
        self.schedule_labels()

    def visibility_changed(self, checked=False):
        gprefs['fff:story graph:show discovered'] = self.show_discovered.isChecked()
        gprefs['fff:story graph:show rejected'] = self.show_rejected.isChecked()
        self.apply_visibility()
        self.update_add_button()

    def node_visible(self, node):
        if node.in_library:
            return True
        if node.rejected:
            return self.show_rejected.isChecked() and self.show_discovered.isChecked()
        return self.show_discovered.isChecked()

    def apply_visibility(self):
        for item in self.items.values():
            visible = self.node_visible(item.node)
            item.setVisible(visible)
            if not visible and item.isSelected():
                item.setSelected(False)
        for edge in self.edge_items:
            edge.setVisible(edge.a.isVisible() and edge.b.isVisible())
        self.schedule_labels()

    def filter_changed(self, text):
        self.apply_filter()

    def apply_filter(self):
        text = sg.norm_text(self.filter_edit.text())
        for item in self.items.values():
            node = item.node
            if text:
                hay = sg.norm_text(' '.join([node.title] + node.authors + node.fandoms))
                item.match = text in hay
                item.setOpacity(1.0 if item.match else 0.2)
            else:
                item.match = False
                item.setOpacity(1.0)
            item.update()
        for edge in self.edge_items:
            edge.setOpacity(1.0 if not text else 0.2)
        self.schedule_labels()

    def select_matches(self):
        matches = [ i for i in self.items.values() if i.match and i.isVisible() ]
        if not matches:
            return
        self.scene.clearSelection()
        rect = QRectF()
        for item in matches:
            item.setSelected(True)
            rect = rect.united(item.sceneBoundingRect())
        self.fit_rect(rect)
        self.view.user_moved = True

    def selected_items(self):
        try:
            return [ i for i in self.scene.selectedItems() if isinstance(i, NodeItem) ]
        except RuntimeError:
            return []

    def selected_nodes(self):
        return [ i.node for i in self.selected_items() ]

    def addable(self, nodes):
        return [ n for n in nodes if not n.in_library and not n.rejected ]

    def selection_changed(self):
        for edge in self.highlighted:
            edge.highlighted = False
            edge.set_pen()
        self.highlighted = []
        for item in self.selected_items():
            for edge in item.edges:
                if not edge.highlighted:
                    edge.highlighted = True
                    edge.set_pen()
                    self.highlighted.append(edge)
        self.update_add_button()
        self.schedule_labels()

    def update_add_button(self):
        count = len(self.addable(self.selected_nodes()))
        self.add_button.setText(_('Add Selected to Library (%d)')%count)
        self.add_button.setEnabled(count > 0)
        self.add_button.setToolTip(_('Download the selected stories that are not in your library yet.'))

    def update_legend(self):
        c = self.graph.counts() if self.graph else {}
        def dot(color):
            return '<span style="color:%s;font-size:large">&#9679;</span>'%color.name()
        parts = [ '%s %s'%(dot(COLOR_LIBRARY), _('In library (%d)')%c.get('library',0)),
                  '%s %s'%(dot(COLOR_DISCOVERED), _('Not downloaded (%d)')%c.get('discovered',0)) ]
        if c.get('rejected'):
            parts.append('%s %s'%(dot(COLOR_REJECTED), _('Rejected (%d)')%c.get('rejected',0)))
        parts.append(_('Lines: thick = series, solid = same author, dashed = similar tags'))
        self.legend.setText(' &nbsp; '.join(parts))

    def update_status(self):
        if self.graph is None:
            return
        if not self.is_otw():
            self.set_status(_('Only your library\'s books for this site.'))
            return
        summary = sg.cache_summary(self.section())
        if not summary['authors'] and not summary['searches']:
            self.set_status(_('Select stories and use Load Author Works or Find Similar to find more.'))
            return
        self.set_status(_('Found so far: %(authors)d authors, %(searches)d searches, %(works)d stories, last %(newest)s.')%summary)

    def set_status(self, text):
        self.status.setText(text)

    def node_tooltip(self, node):
        esc = html.escape
        lines = [ '<b>%s</b>'%esc(node.title) ]
        if node.authors:
            lines.append(_('by %s')%esc(', '.join(node.authors)))
        meta = node.kind_metadata(self.graph.vocab if self.graph else None)
        for kind, label in (('fandoms',_('Fandoms')),('ships',_('Relationships')),('characters',_('Characters'))):
            vals = meta.get(kind) or []
            if vals:
                more = ' …' if len(vals) > 4 else ''
                lines.append('%s: %s%s'%(label, esc(', '.join(vals[:4])), more))
        stats = []
        if node.words:
            stats.append(_('Words: %s')%'{:,}'.format(node.words))
        if node.kudos:
            stats.append(_('Kudos: %s')%'{:,}'.format(node.kudos))
        if node.chapters:
            stats.append(_('Chapters: %s')%esc(node.chapters))
        if node.status:
            stats.append(esc(node.status))
        if node.updated:
            stats.append(_('Updated: %s')%esc(node.updated))
        if stats:
            lines.append(' &middot; '.join(stats))
        if node.in_library:
            state = _('In your library')
            if node.gone:
                state += ' &mdash; '+esc(_('Story gone from the site'))
        elif node.rejected:
            state = _('On your reject list')
        elif node.queued:
            state = _('Sent to download')
        else:
            state = _('Not downloaded')
        lines.append('<i>%s</i>'%state)
        why = []
        for source in ([] if node.in_library else node.sources):
            if source.get('kind') == 'author':
                why.append(_('Author works: %s')%esc(source.get('name') or ''))
            elif source.get('kind') == 'search':
                why.append(_('Search: %s')%esc(source.get('name') or ''))
        if self.graph:
            for edge in self.graph.node_edges(node.key)[:6]:
                other = self.graph.nodes[edge.b if edge.a == node.key else edge.a]
                if edge.kind == 'series':
                    why.append(_('Series with: %s')%esc(other.title))
                elif edge.kind == 'author':
                    why.append(_('Same author as: %s')%esc(other.title))
                else:
                    why.append(_('Similar to: %(title)s (%(tags)s)')%{'title':esc(other.title),
                                                                     'tags':esc(', '.join(edge.shared[:4]))})
        if why:
            lines.append('<br>'.join(why[:8]))
        if node.summary:
            lines.append('<span style="font-size:small">%s</span>'%esc(node.summary))
        return '<p style="white-space:normal;max-width:420px">'+'<br>'.join(lines)+'</p>'

    ## -- actions

    def activate_node(self, node):
        if node.in_library:
            self.plugin.show_books_in_library(node.calibre_ids)
        else:
            open_url(QUrl(node.url))

    def show_context_menu(self, global_pos):
        nodes = self.selected_nodes()
        if not nodes:
            return
        addable = self.addable(nodes)
        lib = [ n for n in nodes if n.in_library ]
        lib_ids = [ i for n in lib for i in n.calibre_ids ]
        rejected = [ n for n in nodes if n.rejected and not n.in_library ]
        found = [ n for n in nodes if not n.in_library ]
        menu = QMenu(self)
        action = menu.addAction(get_icon('plus.png'), _('Add to Library (%d)')%len(addable), self.add_selected)
        action.setEnabled(bool(addable))
        menu.addAction(get_icon('store.png'), _('Open in Browser'), self.open_selected)
        action = menu.addAction(get_icon('library.png'), _('Show in Library'),
                                partial(self.plugin.show_books_in_library, lib_ids))
        action.setEnabled(bool(lib))
        action = menu.addAction(get_icon('trash.png'), _('Remove from Library (%d)...')%len(lib_ids),
                                self.remove_from_library)
        action.setEnabled(bool(lib_ids) and not self.fetching)
        if self.is_otw():
            menu.addSeparator()
            menu.addAction(_('Load Their Authors\' Works'), partial(self.load_author_works, True))
            menu.addAction(_('Find Similar Stories'), partial(self.find_similar, True))
        menu.addSeparator()
        action = menu.addAction(get_icon('rotate-right.png'), _('Reject...'), self.reject_selected)
        action.setEnabled(bool([ n for n in nodes if not n.in_library and not n.rejected ]))
        action = menu.addAction(_('Remove from Reject List'), self.unreject_selected)
        action.setEnabled(bool(rejected))
        action = menu.addAction(get_icon('list_remove.png'), _('Forget Found Stories (%d)')%len(found),
                                partial(self.forget_found, True))
        action.setToolTip(_('Take them off the map without rejecting them.'))
        action.setEnabled(bool(found) and not self.fetching)
        self.add_forget_all(menu)
        menu.addSeparator()
        menu.addAction(get_icon('edit-copy.png'), _('Copy URLs'), self.copy_urls)
        menu.exec_(global_pos)

    def show_map_menu(self, global_pos):
        '''Right click on the map, not on a story.'''
        if self.graph is None:
            return
        menu = QMenu(self)
        menu.addAction(_('Fit'), partial(self.fit_view, True))
        menu.addAction(_('Re-layout'), self.relayout)
        menu.addSeparator()
        self.add_forget_all(menu)
        menu.exec_(global_pos)

    def add_forget_all(self, menu):
        action = menu.addAction(get_icon('list_remove.png'), _('Forget All Found Stories...'),
                                partial(self.forget_found, False))
        action.setToolTip(_('Take all stories found on this site off the map without rejecting them.  Your library is not changed.'))
        action.setEnabled(self.has_found())
        menu.setToolTipsVisible(True)
        return action

    def update_forget_action(self):
        self.forget_action.setEnabled(self.has_found())

    def has_found(self):
        '''Found stories on the map, or fetched author and search pages.'''
        if self.graph is None or self.cache is None or self.fetching:
            return False
        return bool(self.graph.discovered_keys()) or \
            any( p.get('kind') != 'story' for p in self.section()['pages'].values() )

    def add_selected(self, *args):
        nodes = self.addable(self.selected_nodes())
        if not nodes:
            return
        self.plugin.add_dialog(False, "\n".join([ n.url for n in nodes ]), merge=False)
        try:
            self.plugin.add_new_dialog.raise_()
            self.plugin.add_new_dialog.activateWindow()
        except Exception:
            pass
        for node in nodes:
            node.queued = True
            self.queued.add(node.key)
            self.items[node.key].update()

    def open_selected(self, *args):
        nodes = self.selected_nodes()
        if len(nodes) > 10 and not question_dialog(self, _('Open in Browser'),
                                                    _('Open %d stories in your browser?')%len(nodes)):
            return
        for node in nodes:
            open_url(QUrl(node.url))

    def copy_urls(self, *args):
        QApplication.clipboard().setText('\n'.join([ n.url for n in self.selected_nodes() ]))

    def reject_selected(self, *args):
        nodes = [ n for n in self.selected_nodes() if not n.in_library and not n.rejected ]
        if not nodes:
            return
        entries = [ RejectUrlEntry(n.url, None, n.title, ', '.join(n.authors)) for n in nodes ]
        d = RejectListDialog(self, entries, rejectreasons=rejecturllist.get_reject_reasons(),
                             show_delete=False)
        d.exec_()
        if d.result() != d.Accepted:
            return
        rejecturllist.add(d.get_reject_list())
        for node in nodes:
            node.rejected = rejecturllist.check(node.url)
            node.queued = False
            self.queued.discard(node.key)
            self.items[node.key].update()
        self.apply_visibility()
        self.update_legend()
        self.update_add_button()

    def unreject_selected(self, *args):
        for node in self.selected_nodes():
            if node.rejected:
                rejecturllist.remove(node.url)
                node.rejected = False
                self.items[node.key].update()
        self.apply_visibility()
        self.update_legend()
        self.update_add_button()

    def forget_found(self, selected_only, checked=False):
        '''Take found stories off the map without rejecting them,
        selected ones or all of the site's.'''
        if self.graph is None or self.fetching:
            return
        keys = None
        if selected_only:
            keys = [ n.key for n in self.selected_nodes() if not n.in_library ]
            if not keys:
                return
        elif not question_dialog(self, _('Forget All Found Stories'),
                                 '<p>'+_('Take all %(count)d stories found on %(site)s off the map?')%
                                 {'count':len(self.graph.discovered_keys()), 'site':self.site}+'</p><p>'+
                                 _('They are not rejected, Load Author Works and Find Similar fetch their pages again.  '
                                   'Your library is not changed.')+'</p>'):
            return
        sg.forget_found(self.section(), self.graph.library_keys(), keys)
        self.rebuild()
        try:
            self.save_cache()
        except Exception as e:
            logger.warning("Story Map: saving failed: %s"%e)
        if keys:
            self.set_status(_('%d stories taken off the map, they come back when their author or search pages are fetched again.')%len(keys))

    def remove_from_library(self, checked=False):
        '''Delete the selected library books the way Calibre's Remove
        Books does: it asks first and keeps them in the recycle bin.'''
        ids = [ i for n in self.selected_nodes() if n.in_library for i in n.calibre_ids ]
        if not ids or self.fetching:
            return
        self.gui.iactions['Remove Books'].do_library_delete(ids)
        ## Calibre deletes many books in the background.
        for delay in (100, 2000, 6000, 15000):
            QTimer.singleShot(delay, self.recheck_library)

    def recheck_library(self):
        self.check_library_changed(force=True)

    ## -- fetching from the site

    def selected_keys(self):
        return [ n.key for n in self.selected_nodes() ]

    def load_author_works(self, selected_only, force=False, checked=False):
        if not self.is_otw() or self.graph is None:
            return
        title = _('Load Author Works')
        keys = self.selected_keys() if selected_only else None
        if selected_only and not keys:
            info_dialog(self, title, _('Select some stories first, or use Of All Library Books.'),
                        show=True, show_copy_button=False)
            return
        if keys is not None:
            ## selected library books without author link: get it
            ## from the story first.
            nolink = [ k for k in keys if self.graph.nodes[k].in_library and
                       not any( sg.author_works_url(u, self.site) for u in self.graph.nodes[k].author_urls ) and
                       not self.story_page_known(k) ]
            if nolink:
                self.fetch_stories(nolink, title)
        now = datetime.now()
        def targets_info(force):
            return sg.author_targets(self.graph, self.section(), now,
                                     prefs['graph_max_authors_per_run'],
                                     prefs['graph_cache_days'],
                                     selected=keys, force=force)
        (targets, info) = targets_info(force)
        if not targets and info['fresh'] and not force:
            if not self.ask_fetch_again(title, _('All %(fresh)d authors were fetched within the last %(days)d days.')%
                                        {'fresh':info['fresh'],'days':prefs['graph_cache_days']}):
                return
            (targets, info) = targets_info(True)
        if not targets:
            msgl = [ _('No author pages to fetch.') ]
            if info['fresh']:
                msgl.append(_('%(fresh)d authors were fetched within the last %(days)d days.')%
                            {'fresh':info['fresh'],'days':prefs['graph_cache_days']})
            if info['no_link']:
                msgl.append(_('%d books have no author link.  Calibre 6.15 or later and the "Set Calibre Author URL" setting are needed, or select those books and try again.')%info['no_link'])
            info_dialog(self, title, '<p>'+'</p><p>'.join(msgl)+'</p>', show=True, show_copy_button=False)
            return
        pages = prefs['graph_author_pages']
        if not self.confirm_fetch(title, len(targets) * pages, info['skipped'],
                                  _('authors')):
            return
        items = [ {'url':t['url'], 'title':t['name'], 'name':t['name'], 'kind':'author',
                   'seeds':t['seeds'], 'good':True, 'comment':''} for t in targets ]
        self.run_fetch(items, title, 'max_listing_pages:%d'%pages)

    def find_similar(self, selected_only, force=False, checked=False):
        if not self.is_otw() or self.graph is None:
            return
        title = _('Find Similar Stories')
        if selected_only:
            seeds = self.selected_keys()
            if not seeds:
                info_dialog(self, title, _('Select some stories first, or use To All Library Books.'),
                            show=True, show_copy_button=False)
                return
            notags = [ k for k in seeds if self.graph.nodes[k].in_library and
                       not self.graph.nodes[k].has_kinds(self.graph.vocab) and
                       not self.story_page_known(k) ]
            if notags:
                self.fetch_stories(notags, title)
        else:
            seeds = self.graph.library_keys()
        (searches, notags) = sg.plan_similar_searches(self.graph, seeds,
                                                      prefs['graph_max_searches_per_run'])
        now = datetime.now()
        fresh = 0
        if not force:
            pages = self.section()['pages']
            todo = []
            for search in searches:
                page = pages.get(search['url'])
                if page and not page.get('error') and sg.page_is_fresh(page, now, prefs['graph_cache_days']):
                    fresh += 1
                else:
                    todo.append(search)
            if not todo and fresh:
                if not self.ask_fetch_again(title, _('All %(fresh)d searches were run within the last %(days)d days.')%
                                            {'fresh':fresh,'days':prefs['graph_cache_days']}):
                    return
                todo = searches
            searches = todo
        if not searches:
            msgl = [ _('No searches to run.') ]
            if fresh:
                msgl.append(_('%(fresh)d searches were run within the last %(days)d days.')%
                            {'fresh':fresh,'days':prefs['graph_cache_days']})
            if notags:
                msgl.append(_('No tags are known for %d books.  Load their authors\' works first, author pages also have your own books\' tags.')%len(notags))
            info_dialog(self, title, '<p>'+'</p><p>'.join(msgl)+'</p>', show=True, show_copy_button=False)
            return
        pages = prefs['graph_search_pages']
        if not self.confirm_fetch(title, len(searches) * pages, 0, _('searches')):
            return
        items = [ {'url':s['url'], 'title':s['name'], 'name':s['name'], 'kind':'search',
                   'seeds':s['seeds'], 'good':True, 'comment':''} for s in searches ]
        self.run_fetch(items, title, 'max_listing_pages:%d'%pages)

    def ask_fetch_again(self, title, why):
        return question_dialog(self, title, '<p>'+why+'</p><p>'+
                               _('Fetch them again anyway?  Forgotten stories on them come back on the map.')+'</p>')

    def story_page_known(self, key):
        return key in self.section()['pages']

    def fetch_stories(self, keys, title):
        '''Story metadata of library books, for their author links and
        tags.'''
        items = []
        for key in keys:
            node = self.graph.nodes[key]
            items.append({'url':node.url, 'key':key, 'title':node.title, 'name':node.title,
                          'kind':'story', 'seeds':[key], 'good':True, 'comment':'',
                          'book':{'url':node.url, 'site':self.site, 'title':node.title,
                                  'calibre_id':(node.calibre_ids or [None])[0]}})
        self.run_fetch(items, title, None, label=_('Fetching story metadata...'))

    def site_sleep(self):
        '''The site's slow_down_sleep_time.'''
        try:
            from calibre_plugins.fanficfare_plugin.fff_util import get_fff_config
            config = get_fff_config('https://%s/works/1'%self.site)
            return float(config.getConfig('slow_down_sleep_time') or 0)
        except Exception as e:
            logger.debug("Story Map: no sleep time: %s"%e)
            return 0.0

    def confirm_fetch(self, title, pages, skipped, what):
        seconds = pages * (self.site_sleep() + self.page_seconds)
        if not skipped and seconds <= 120:
            return True
        msg = _('Fetch up to %(pages)d pages from %(site)s, about %(minutes)d minutes?')%\
            {'pages':pages, 'site':self.site, 'minutes':max(1, int(round(seconds / 60.0)))}
        if skipped:
            msg += '<br>'+_('%(skipped)d more %(what)s are left for the next run.')%{'skipped':skipped,'what':what}
        return question_dialog(self, title, '<p>'+msg+'</p>')

    def run_fetch(self, items, title, ini_snippet, label=None):
        self.stop_layout()
        self.store_positions()
        self.fetching = True
        self.plugin.question_cache = {}
        self.fetch_options.setdefault('site_counts', defaultdict(lambda : 100))
        run = {'rate_limited':False, 'timeout':False, 'slowed':0, 'message':'',
               'ini':ini_snippet, 'sleep':self.site_sleep()}
        before = len(self.graph.discovered_keys()) if self.graph else 0
        try:
            LoopProgressDialog(self,
                               items,
                               partial(self.fetch_loop, run=run),
                               lambda item_list : None,
                               init_label=label or _('Fetching story lists...'),
                               win_title=title,
                               status_prefix=_('Pages fetched'))
        finally:
            self.fetching = False
        ## LoopProgressDialog skips its finish function when
        ## canceled, whatever was fetched stays.
        self.finish_fetch(items, title, before, run)

    def fetch_loop(self, item, run=None, quit_fn=None):
        if run['rate_limited'] or run['timeout']:
            item['good'] = False
            item['comment'] = _('Skipped, the site asked to slow down.') if run['rate_limited'] \
                else _('Skipped, the site is not answering.')
            return
        progress = QApplication.activeModalWidget()
        if isinstance(progress, QProgressDialog):
            ## pages can take long, say which.
            progress.setLabelText(progress.labelText().split('\n')[0]+'\n'+
                                  _('Waiting for %(site)s: %(name)s')%{'site':self.site, 'name':item['name']})
        waits = list(SLOW_DOWN_WAITS)
        while True:
            try:
                self.fetch_item(item, run, quit_fn)
                return
            except Exception as e:
                if not isinstance(e, HTTPErrorFFF):
                    if is_timeout(e):
                        ## the site didn't answer in connect_timeout,
                        ## more requests won't help now.
                        run['timeout'] = True
                    raise
                if e.status_code not in SLOW_DOWN_CODES:
                    raise
                run['message'] = site_message(e) or run['message']
                if not waits:
                    run['rate_limited'] = True
                    raise
                ## busy: wait, go slower and try again.
                run['slowed'] += 1
                run['sleep'] = min(30.0, max(run['sleep'] * 1.5, 8.0))
                if not self.wait_for_site(waits.pop(0), e.status_code, quit_fn):
                    run['rate_limited'] = True
                    raise

    def wait_for_site(self, seconds, code, quit_fn=None):
        '''Wait for a site that asked to slow down, counting down in
        the progress dialog.  False if canceled.'''
        logger.info("Story Map: %s answered %s, waiting %ds."%(self.site,code,seconds))
        progress = QApplication.activeModalWidget()
        if not isinstance(progress, QProgressDialog):
            progress = None
        label = progress.labelText() if progress else None
        end = time.time() + seconds
        try:
            while time.time() < end:
                if quit_fn and quit_fn():
                    return False
                if progress:
                    progress.setLabelText(_('%(site)s is busy (HTTP %(code)s).  Trying again in %(seconds)d seconds...')%
                                          {'site':self.site, 'code':code, 'seconds':int(end - time.time())})
                loop = QEventLoop()
                QTimer.singleShot(500, loop.quit)
                loop.exec_()
        finally:
            if progress and label is not None:
                progress.setLabelText(label)
        return True

    def fetch_item(self, item, run, quit_fn=None):
        now = datetime.now()
        ini = (run['ini'] or '') + '\n' + LIST_PAGE_INI%prefs['graph_page_timeout']
        if run['slowed']:
            ini += '\nslow_down_sleep_time:%s'%run['sleep']
        if item['kind'] == 'story':
            story = self.plugin.discover_fetch_metadata(item['book'], self.fetch_options, quit_fn)
            work = sg.work_from_metadata(dict(story.metadata), key=item['key'])
            sg.record_page(self.cache, self.site, item['url'], 'story', [work], now,
                           seeds=item['seeds'], name=item['name'])
            item['found'] = 0
            return
        start = time.time()
        frompage = self.plugin.discover_get_urls(item['url'], self.fetch_options,
                                                 quit_fn=quit_fn, ini_snippet=ini.strip())
        ## for estimates of later runs.
        self.page_seconds = 0.5 * self.page_seconds + 0.5 * (time.time() - start - run['sleep'])
        works = []
        for sd in frompage.get('storydata') or []:
            if not sd.get('storyUrl'):
                continue
            found = sg.classify_url(sd['storyUrl'])
            if found and found[1] == self.site:
                works.append(sg.work_from_metadata(sd, key=found[0]))
        sg.record_page(self.cache, self.site, item['url'], item['kind'], works, now,
                       seeds=item['seeds'], name=item['name'])
        item['found'] = len(works)

    def finish_fetch(self, items, title, before, run):
        section = self.section()
        sg.prune_works(section)
        try:
            self.save_cache()
        except Exception as e:
            logger.warning("Story Map: saving failed: %s"%e)
        self.rebuild()
        failed = [ x for x in items if not x.get('good', True) ]
        fetched = len([ x for x in items if 'found' in x ])
        new = max(0, len(self.graph.discovered_keys()) - before)
        msg = _('%(fetched)d of %(pages)d pages fetched, %(new)d more stories on the map.')%\
            {'fetched':fetched, 'pages':len(items), 'new':new}
        if failed:
            more = ''
            if run['rate_limited'] or run['timeout']:
                if run['rate_limited']:
                    why = _('%s is busy and asked to try again later (HTTP 429/503).')%self.site
                    if run['message']:
                        why += '</p><p>'+_('The site says: %s')%html.escape(run['message'])+'</p><p>'
                else:
                    why = _('%(site)s did not answer within %(seconds)d seconds, it is probably very busy.')%\
                        {'site':self.site, 'seconds':prefs['graph_page_timeout']}
                more = '<p>'+why+' '+_('What was fetched is kept.  Try again later, pages fetched already are skipped.')+'</p>'
            info_dialog(self, title, '<p>'+msg+'</p><p>'+_('Pages that could not be fetched: %d')%len(failed)+'</p>'+more,
                        det_msg='\n'.join([ '%s: %s'%(x['url'],x.get('comment')) for x in failed ]),
                        show=True, show_copy_button=True)
        self.set_status(msg)
