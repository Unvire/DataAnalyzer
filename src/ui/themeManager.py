import copy
from dataclasses import dataclass
import json
from typing import Any

import plotly.graph_objects as go
from plotly.utils import PlotlyJSONEncoder
from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication

from src.reportTheme import (
    LIGHT_GRID,
    LIGHT_MUTED,
    LIGHT_PALETTE_MAP,
    LIGHT_PAPER_BG,
    LIGHT_PLOT_BG,
    LIGHT_TEXT,
    LIGHT_TITLE,
)


@dataclass(frozen=True)
class ThemeColors:
    mode: str
    windowBg: str
    surfaceBg: str
    elevatedBg: str
    border: str
    text: str
    mutedText: str
    accent: str
    accentHover: str
    ok: str
    warn: str
    bad: str
    blue: str
    summaryBg: str
    plotPaperBg: str
    plotAreaBg: str

    def qcolor(self, attr: str) -> QColor:
        return QColor(getattr(self, attr))


DARK_COLORS = ThemeColors(
    mode='dark',
    windowBg='#1e1f22',
    surfaceBg='#26282e',
    elevatedBg='#2b2d30',
    border='#3c3f45',
    text='#dfe1e5',
    mutedText='#9da0a8',
    accent='#3574f0',
    accentHover='#4682fa',
    ok='#66bb6a',
    warn='#ffa726',
    bad='#ef5350',
    blue='#4c8dff',
    summaryBg='#2d3038',
    plotPaperBg='#1e1f22',
    plotAreaBg='#26282e',
)

LIGHT_COLORS = ThemeColors(
    mode='light',
    windowBg='#f3f5f8',
    surfaceBg='#ffffff',
    elevatedBg='#f8fafc',
    border='#d0d7de',
    text='#1f2328',
    mutedText='#57606a',
    accent='#2563eb',
    accentHover='#1d4ed8',
    ok='#15803d',
    warn='#b45309',
    bad='#dc2626',
    blue='#1d4ed8',
    summaryBg='#eef2f6',
    plotPaperBg='#ffffff',
    plotAreaBg='#fafbfc',
)


def _remapColor(color: Any) -> Any:
    if isinstance(color, str):
        return LIGHT_PALETTE_MAP.get(color.strip().lower(), color)
    if isinstance(color, (list, tuple)):
        return [_remapColor(c) for c in color]
    return color


def _remapHeatmapColorscale(cs: Any) -> Any:
    if not isinstance(cs, (list, tuple)):
        return cs
    updated = []
    for stop in cs:
        if isinstance(stop, (list, tuple)) and len(stop) == 2:
            pos, col = stop
            colLow = str(col).strip().lower()
            if colLow == '#2b2d30':
                updated.append([pos, '#f1f5f9'])
            elif colLow == '#1e88e5':
                updated.append([pos, '#2563eb'])
            elif colLow == '#4c8dff':
                updated.append([pos, '#93c5fd'])
            elif colLow == '#ffa726':
                updated.append([pos, '#fdba74'])
            elif colLow == '#ef5350':
                updated.append([pos, '#dc2626'])
            elif colLow == '#66bb6a':
                updated.append([pos, '#22c55e'])
            else:
                updated.append([pos, col])
        else:
            updated.append(stop)
    return updated


def _restyleHeatmapText(textVal: Any) -> Any:
    if not isinstance(textVal, (list, tuple)):
        return textVal
    return [
        [
            cell.replace('rgba(255,255,255,0.75)', 'rgba(17,24,39,0.72)').replace('#8b8f99', '#6b7280')
            if isinstance(cell, str) else cell
            for cell in row
        ]
        if isinstance(row, (list, tuple)) else row
        for row in textVal
    ]


def buildPalette(mode: str) -> QPalette:
    isLight = mode == 'light'
    c = LIGHT_COLORS if isLight else DARK_COLORS
    disabledCol = QColor('#94a3b8' if isLight else '#6f737a')
    baseCol = QColor('#ffffff' if isLight else '#26282e')
    altBaseCol = QColor('#f8fafc' if isLight else '#2b2d30')
    btnCol = QColor('#ffffff' if isLight else '#2b2d30')

    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(c.windowBg))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(c.text))
    palette.setColor(QPalette.ColorRole.Base, baseCol)
    palette.setColor(QPalette.ColorRole.AlternateBase, altBaseCol)
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(c.elevatedBg))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(c.text))
    palette.setColor(QPalette.ColorRole.Text, QColor(c.text))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(c.mutedText))
    palette.setColor(QPalette.ColorRole.Button, btnCol)
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(c.text))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(c.accent))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor('#ffffff'))
    palette.setColor(QPalette.ColorRole.Link, QColor(c.blue))

    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabledCol)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabledCol)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabledCol)
    return palette


def buildStylesheet(mode: str) -> str:
    isLight = mode == 'light'
    c = LIGHT_COLORS if isLight else DARK_COLORS

    btnBg = '#ffffff' if isLight else '#2b2d30'
    btnHover = '#eef2f6' if isLight else '#393b40'
    btnPressed = '#e2e8f0' if isLight else '#25272a'
    btnCheckedBg = '#dbeafe' if isLight else '#2e436e'
    btnCheckedBorder = '#2563eb' if isLight else '#3574f0'
    btnCheckedText = '#1d4ed8' if isLight else '#ffffff'
    disabledBg = '#eef1f5' if isLight else '#242528'
    disabledText = '#94a3b8' if isLight else '#6f737a'
    inputBg = '#ffffff' if isLight else '#2b2d30'
    listBg = '#ffffff' if isLight else '#26282e'
    altRowBg = '#f8fafc' if isLight else '#2b2d30'
    hoverRowBg = '#f1f5f9' if isLight else '#32353d'
    selectionBg = '#dbeafe' if isLight else '#2e436e'
    selectionText = '#111827' if isLight else '#ffffff'
    headerBg = '#eef2f6' if isLight else '#2b2d30'
    tabInactiveBg = '#e8ecf1' if isLight else '#26282e'
    scrollHandle = '#cbd5e1' if isLight else '#43454a'
    scrollHandleHover = '#94a3b8' if isLight else '#5a5d64'
    tooltipBg = '#ffffff' if isLight else '#2b2d30'
    arrowCol = '#57606a' if isLight else '#bcbec4'
    arrowDisabled = '#cbd5e1' if isLight else '#5a5d64'
    statValBg = '#f8fafc' if isLight else '#26282e'
    exportBarBg = '#eef2f6' if isLight else '#23252a'

    return f"""
QMainWindow, QDialog {{
    background-color: {c.windowBg};
    color: {c.text};
}}
QWidget {{
    color: {c.text};
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 12px;
}}
QLabel {{
    background-color: transparent;
}}
QLabel[muted="true"] {{
    color: {c.mutedText};
}}
QGroupBox {{
    background-color: {c.surfaceBg};
    border: 1px solid {c.border};
    border-radius: 6px;
    margin-top: 10px;
    padding: 10px 8px 8px 8px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 6px;
    background-color: {c.windowBg};
    color: {c.text};
}}
QFrame#exportActionsBar {{
    background-color: {exportBarBg};
    border: 1px solid {c.border};
    border-radius: 5px;
}}
QFrame#exportActionsBar QPushButton {{
    padding: 3px 9px;
    font-size: 12px;
}}
QTabWidget::pane {{
    background-color: {c.surfaceBg};
    border: 1px solid {c.border};
    border-radius: 6px;
    top: -1px;
}}
QTabBar::tab {{
    background-color: {tabInactiveBg};
    color: {c.mutedText};
    border: 1px solid {c.border};
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 6px 14px;
    margin-right: 3px;
    font-weight: 500;
}}
QTabBar::tab:selected {{
    background-color: {c.surfaceBg};
    color: {c.text};
    font-weight: 600;
    border-top: 2px solid {c.accent};
}}
QTabBar::tab:hover:!selected {{
    background-color: {btnHover};
    color: {c.text};
}}
QPushButton {{
    background-color: {btnBg};
    color: {c.text};
    border: 1px solid {c.border};
    border-radius: 5px;
    padding: 5px 11px;
    min-height: 20px;
}}
QPushButton:hover {{
    background-color: {btnHover};
    border-color: {c.accent};
}}
QPushButton:pressed {{
    background-color: {btnPressed};
}}
QPushButton:checked {{
    background-color: {btnCheckedBg};
    border: 1px solid {btnCheckedBorder};
    color: {btnCheckedText};
    font-weight: 600;
}}
QPushButton:disabled {{
    background-color: {disabledBg};
    color: {disabledText};
    border-color: {c.border};
}}
QPushButton[accent="true"] {{
    background-color: {c.accent};
    color: #ffffff;
    border: 1px solid {c.accent};
    font-weight: 600;
}}
QPushButton[accent="true"]:hover {{
    background-color: {c.accentHover};
    border-color: {c.accentHover};
}}
QPushButton[accent="true"]:disabled {{
    background-color: {disabledBg};
    color: {disabledText};
    border-color: {c.border};
}}
QComboBox, QLineEdit, QPlainTextEdit, QTextEdit {{
    background-color: {inputBg};
    color: {c.text};
    border: 1px solid {c.border};
    border-radius: 5px;
    padding: 4px 8px;
    selection-background-color: {selectionBg};
    selection-color: {selectionText};
}}
QComboBox {{
    padding-right: 26px;
    min-height: 20px;
}}
QComboBox[primary="true"] {{
    font-weight: 600;
    border: 1px solid {c.accent};
    padding: 4px 26px 4px 10px;
}}
QComboBox:hover {{
    border-color: {c.accent};
}}
QComboBox:focus, QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{
    border: 1px solid {c.accent};
}}
QComboBox:disabled, QLineEdit:disabled, QPlainTextEdit:disabled {{
    background-color: {disabledBg};
    color: {disabledText};
}}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 22px;
    border-left: 1px solid {c.border};
    border-top-right-radius: 5px;
    border-bottom-right-radius: 5px;
}}
QComboBox::down-arrow {{
    width: 0px;
    height: 0px;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid {arrowCol};
}}
QComboBox::down-arrow:disabled {{
    border-top-color: {arrowDisabled};
}}
QComboBox QAbstractItemView {{
    background-color: {c.surfaceBg};
    color: {c.text};
    border: 1px solid {c.border};
    selection-background-color: {selectionBg};
    selection-color: {selectionText};
    outline: 0;
}}
QListWidget, QTableView, QTreeView {{
    background-color: {listBg};
    alternate-background-color: {altRowBg};
    color: {c.text};
    border: 1px solid {c.border};
    border-radius: 6px;
    gridline-color: {c.border};
    selection-background-color: {selectionBg};
    selection-color: {selectionText};
    outline: 0;
}}
QListWidget::item, QTreeView::item {{
    padding: 3px 6px;
}}
QListWidget::item:hover, QTreeView::item:hover {{
    background-color: {hoverRowBg};
}}
QListWidget::item:selected, QTableView::item:selected, QTreeView::item:selected {{
    background-color: {selectionBg};
    color: {selectionText};
}}
QHeaderView::section {{
    background-color: {headerBg};
    color: {c.text};
    border: none;
    border-right: 1px solid {c.border};
    border-bottom: 1px solid {c.border};
    padding: 5px 8px;
    font-weight: 600;
}}
QTableCornerButton::section {{
    background-color: {headerBg};
    border-right: 1px solid {c.border};
    border-bottom: 1px solid {c.border};
}}
QCheckBox {{
    spacing: 6px;
    color: {c.text};
}}
QCheckBox:disabled {{
    color: {disabledText};
}}
QSplitter::handle {{
    background-color: {c.border};
}}
QSplitter::handle:hover {{
    background-color: {c.accent};
}}
QSplitter::handle:horizontal {{
    width: 3px;
}}
QSplitter::handle:vertical {{
    height: 3px;
}}
QStatusBar {{
    background-color: {c.elevatedBg};
    color: {c.text};
    border-top: 1px solid {c.border};
}}
QStatusBar::item {{
    border: none;
}}
QProgressBar {{
    background-color: {inputBg};
    border: 1px solid {c.border};
    border-radius: 4px;
    text-align: center;
    color: {c.text};
    min-height: 16px;
}}
QProgressBar::chunk {{
    background-color: {c.accent};
    border-radius: 3px;
}}
QScrollArea {{
    border: none;
    background-color: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: {scrollHandle};
    border-radius: 5px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: {scrollHandleHover};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 0;
}}
QScrollBar::handle:horizontal {{
    background: {scrollHandle};
    border-radius: 5px;
    min-width: 24px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {scrollHandleHover};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}
QToolTip {{
    background-color: {tooltipBg};
    color: {c.text};
    border: 1px solid {c.border};
    padding: 4px 7px;
    border-radius: 4px;
}}
QMenu {{
    background-color: {c.surfaceBg};
    color: {c.text};
    border: 1px solid {c.border};
}}
QMenu::item:selected {{
    background-color: {selectionBg};
    color: {selectionText};
}}
QLabel[role="statKey"] {{
    color: {c.mutedText};
    font-size: 11px;
}}
QLabel[role="statValue"] {{
    background-color: {statValBg};
    border: 1px solid {c.border};
    border-radius: 4px;
    padding: 2px 6px;
    color: {c.text};
    font-size: 11px;
    font-weight: 600;
    font-family: "Consolas", "Cascadia Mono", monospace;
}}
QLabel[role="statValue"][status="ok"],
QLabel[role="statValue"][status="good"] {{
    color: {c.ok};
}}
QLabel[role="statValue"][status="warn"],
QLabel[role="statValue"][status="warning"] {{
    color: {c.warn};
}}
QLabel[role="statValue"][status="bad"],
QLabel[role="statValue"][status="fail"] {{
    color: {c.bad};
}}
QFrame[kpiCard="true"] {{
    background-color: {c.surfaceBg};
    border: 1px solid {c.border};
    border-radius: 6px;
}}
QLabel[kpiTitle="true"] {{
    color: {c.mutedText};
    font-size: 11px;
    border: none;
}}
QLabel[kpiValue="true"] {{
    color: {c.text};
    font-size: 13px;
    font-weight: 600;
    font-family: "Consolas", "Cascadia Mono", monospace;
    border: none;
}}
QLabel[kpiValue="true"][status="ok"] {{
    color: {c.ok};
}}
QLabel[kpiValue="true"][status="warn"] {{
    color: {c.warn};
}}
QLabel[kpiValue="true"][status="bad"] {{
    color: {c.bad};
}}
"""


def _applyLightThemeToFigDict(rawFigDict: dict[str, Any]) -> dict[str, Any]:
    """
    Fast shallow-copy Light theme conversion operating directly on Plotly's JSON
    dict without copying data arrays (x/y/z/customdata) or running schema validation.
    Never mutates the source figure.
    """
    newTraces: list[dict[str, Any]] = []
    for trace in rawFigDict.get('data', []):
        t = dict(trace)
        tType = str(t.get('type', 'scatter')).lower()

        if tType == 'heatmap':
            if 'colorscale' in t:
                t['colorscale'] = _remapHeatmapColorscale(t['colorscale'])

            tf = dict(t.get('textfont') or {})
            tf['color'] = '#111827'
            t['textfont'] = tf

            if 'text' in t and t['text'] is not None:
                t['text'] = _restyleHeatmapText(t['text'])

            if isinstance(t.get('colorbar'), dict):
                cb = copy.deepcopy(t['colorbar'])
                if isinstance(cb.get('title'), dict):
                    cb['title'].setdefault('font', {})['color'] = LIGHT_TEXT
                cb.setdefault('tickfont', {})['color'] = LIGHT_TEXT
                t['colorbar'] = cb
        else:
            if isinstance(t.get('marker'), dict):
                m = dict(t['marker'])
                mColor = m.get('color')
                if isinstance(mColor, str) and mColor.strip().lower() in ('#ffd600', '#ffe600'):
                    m['color'] = '#f59e0b'
                    m['line'] = {'color': '#111827', 'width': 1.1}
                elif mColor is not None:
                    m['color'] = _remapColor(mColor)

                if isinstance(m.get('line'), dict) and 'color' in m['line']:
                    ml = dict(m['line'])
                    ml['color'] = _remapColor(ml['color'])
                    m['line'] = ml
                t['marker'] = m

            if isinstance(t.get('line'), dict) and 'color' in t['line']:
                ln = dict(t['line'])
                ln['color'] = _remapColor(ln['color'])
                t['line'] = ln

            if 'fillcolor' in t and t['fillcolor'] is not None:
                t['fillcolor'] = _remapColor(t['fillcolor'])

        newTraces.append(t)

    layout = copy.deepcopy(rawFigDict.get('layout') or {})
    layout['paper_bgcolor'] = LIGHT_PAPER_BG
    layout['plot_bgcolor'] = LIGHT_PLOT_BG

    font = layout.setdefault('font', {})
    font['color'] = LIGHT_TEXT

    title = layout.get('title')
    if isinstance(title, dict) and title.get('text'):
        title.setdefault('font', {})['color'] = LIGHT_TITLE

    legend = layout.get('legend')
    if isinstance(legend, dict):
        legend['bgcolor'] = 'rgba(255, 255, 255, 0.92)'
        legend['bordercolor'] = '#d1d5db'
        legend.setdefault('font', {})['color'] = LIGHT_TEXT

    for key, val in layout.items():
        if (key.startswith('xaxis') or key.startswith('yaxis')) and isinstance(val, dict):
            val['gridcolor'] = LIGHT_GRID
            val['zerolinecolor'] = '#cbd5e1'
            val['linecolor'] = '#cbd5e1'
            val.setdefault('tickfont', {})['color'] = LIGHT_TEXT
            if isinstance(val.get('title'), dict):
                val['title'].setdefault('font', {})['color'] = LIGHT_TEXT

    for ann in layout.get('annotations') or []:
        if isinstance(ann, dict):
            aFont = ann.setdefault('font', {})
            aFont['color'] = _remapColor(aFont['color']) if 'color' in aFont else LIGHT_TEXT
            if 'bgcolor' in ann and str(ann['bgcolor']).lower().startswith('rgba(38'):
                ann['bgcolor'] = 'rgba(255, 255, 255, 0.92)'
            if 'bordercolor' in ann:
                ann['bordercolor'] = _remapColor(ann['bordercolor'])

    for shp in layout.get('shapes') or []:
        if isinstance(shp, dict):
            sLine = shp.get('line')
            if isinstance(sLine, dict) and 'color' in sLine:
                sLine['color'] = _remapColor(sLine['color'])

    return {'data': newTraces, 'layout': layout}


def applyLightThemeToDesktopFigure(fig: go.Figure) -> go.Figure:
    """Returns a Light-mode copy of a desktop dark-mode Plotly Figure."""
    return go.Figure(_applyLightThemeToFigDict(fig.to_plotly_json()))


class ThemeManager(QObject):
    """Application-wide singleton managing Dark / Light theme state, QPalette, and QSS."""
    themeChanged = Signal(str)

    _instance: 'ThemeManager | None' = None
    _SETTINGS_ORG = 'Bitron'
    _SETTINGS_APP = 'DataAnalyzer'
    _SETTINGS_KEY = 'ui/theme'

    def __init__(self):
        super().__init__()
        settings = QSettings(self._SETTINGS_ORG, self._SETTINGS_APP)
        saved = str(settings.value(self._SETTINGS_KEY, 'dark')).strip().lower()
        self._theme = 'light' if saved == 'light' else 'dark'
        self._styleInitialized = False

    @classmethod
    def instance(cls) -> 'ThemeManager':
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @property
    def theme(self) -> str:
        return self._theme

    def isLight(self) -> bool:
        return self._theme == 'light'

    def colors(self) -> ThemeColors:
        return LIGHT_COLORS if self._theme == 'light' else DARK_COLORS

    def getStylesheet(self) -> str:
        return buildStylesheet(self._theme)

    def applyToApp(self, app: QApplication | None = None):
        target = app or QApplication.instance()
        if target is None:
            return
        if not self._styleInitialized:
            target.setStyle('Fusion')
            target.setFont(QFont('Segoe UI', 10))
            self._styleInitialized = True

        topWindows = [w for w in target.topLevelWidgets() if w.isVisible()]
        for w in topWindows:
            w.setUpdatesEnabled(False)
        try:
            target.setPalette(buildPalette(self._theme))
            target.setStyleSheet(self.getStylesheet())
        finally:
            for w in topWindows:
                w.setUpdatesEnabled(True)

    def setTheme(self, mode: str, persist: bool = True):
        normalized = 'light' if str(mode).strip().lower() == 'light' else 'dark'
        if normalized == self._theme:
            return
        self._theme = normalized
        if persist:
            settings = QSettings(self._SETTINGS_ORG, self._SETTINGS_APP)
            settings.setValue(self._SETTINGS_KEY, self._theme)
        self.applyToApp()
        self.themeChanged.emit(self._theme)

    def toggleTheme(self):
        self.setTheme('light' if self._theme == 'dark' else 'dark')

    def styleFigure(self, fig: go.Figure) -> go.Figure:
        if self._theme == 'light':
            return applyLightThemeToDesktopFigure(fig)
        return fig

    def styleFigureToJson(self, fig: go.Figure, mode: str | None = None) -> str:
        targetMode = mode or self._theme
        if targetMode == 'light':
            figDict = _applyLightThemeToFigDict(fig.to_plotly_json())
            return json.dumps(figDict, cls=PlotlyJSONEncoder, separators=(',', ':'))
        return fig.to_json()