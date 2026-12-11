import base64
import json
import os
import tempfile
from typing import Callable

import plotly.graph_objects as go
from plotly.offline import get_plotlyjs

from PySide6.QtCore import QSize, QTimer, QUrl, Signal
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget

from src.ui.themeManager import ThemeManager


class _PlotlyWebEnginePage(QWebEnginePage):
    _CLIPBOARD_PREFIX = '__PY_CLIPBOARD__:'
    _PLOT_CLICK_PREFIX = '__PY_PLOT_CLICK__:'
    plotClicked = Signal(dict)

    def javaScriptConsoleMessage(self, level, message, lineNumber, sourceID):
        if isinstance(message, str):
            if message.startswith(self._CLIPBOARD_PREFIX):
                payload = message[len(self._CLIPBOARD_PREFIX):]
                try:
                    text = json.loads(payload)
                except json.JSONDecodeError:
                    text = payload
                QGuiApplication.clipboard().setText(str(text))
                return
            if message.startswith(self._PLOT_CLICK_PREFIX):
                payload = message[len(self._PLOT_CLICK_PREFIX):]
                try:
                    data = json.loads(payload)
                    if isinstance(data, dict):
                        self.plotClicked.emit(data)
                except json.JSONDecodeError:
                    pass
                return
        super().javaScriptConsoleMessage(level, message, lineNumber, sourceID)


class PlotlyView(QWidget):
    _CACHE_DIR = os.path.join(tempfile.gettempdir(), 'data_analyzer_v2_plotly')
    _PLOTLY_JS_FILENAME = 'plotly.min.js'
    plotClicked = Signal(dict)

    def __init__(self, parent=None, enablePointCard: bool = True):
        super().__init__(parent)
        self._htmlPath = os.path.join(self._CACHE_DIR, f'chart_{id(self)}.html')
        self._shellReady = False
        self._rawFigure: go.Figure | None = None
        self._jsonCache: dict[str, str] = {}
        self._renderPending = False
        self._pendingMessage: str | None = 'Load logs in order to display plot.'
        self._enablePointCard = enablePointCard
        self._appliedTheme: str = ThemeManager.instance().theme
        

        self._ensurePlotlyJsCached()
        self._writeShellHtml()
        self._buildUi()

        ThemeManager.instance().themeChanged.connect(self._onThemeChanged)

    def _buildUi(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.webView = QWebEngineView(self)
        self._webPage = _PlotlyWebEnginePage(self.webView)
        self.webView.setPage(self._webPage)
        self._webPage.setBackgroundColor(ThemeManager.instance().colors().qcolor('plotPaperBg'))
        self._webPage.plotClicked.connect(self.plotClicked.emit)

        settings = self.webView.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanPaste, True)

        self.webView.loadFinished.connect(self._onShellLoaded)
        layout.addWidget(self.webView)

        self.webView.load(QUrl.fromLocalFile(self._htmlPath))

        self.webView.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.webView.setMinimumSize(180, 160)

    @classmethod
    def _ensurePlotlyJsCached(cls):
        os.makedirs(cls._CACHE_DIR, exist_ok=True)
        jsPath = os.path.join(cls._CACHE_DIR, cls._PLOTLY_JS_FILENAME)
        if not os.path.exists(jsPath):
            with open(jsPath, 'w', encoding='utf-8') as f:
                f.write(get_plotlyjs())

    def _writeShellHtml(self):
        initialTheme = ThemeManager.instance().theme
        htmlContent = f"""<!DOCTYPE html>
        <html data-theme="{initialTheme}">
        <head>
            <meta charset="utf-8" />
            <script src="{self._PLOTLY_JS_FILENAME}"></script>
            <style>
                :root {{
                    --bg: #1e1f22;
                    --card-bg: #26282e;
                    --border: #43454a;
                    --divider: #35373c;
                    --text: #dfe1e5;
                    --muted: #9da0a8;
                    --accent: #3574f0;
                    --accent-hover: #4682f5;
                    --btn-bg: #2b2d30;
                    --btn-hover: #393b40;
                    --btn-hover-border: #5a5d64;
                    --sn-bg: #1e1f22;
                    --sn-text: #ffffff;
                    --close-hover: #ffffff;
                    --shadow: rgba(0, 0, 0, 0.45);
                }}
                html[data-theme="light"] {{
                    --bg: #ffffff;
                    --card-bg: #ffffff;
                    --border: #d0d7de;
                    --divider: #e5e7eb;
                    --text: #1f2328;
                    --muted: #57606a;
                    --accent: #2563eb;
                    --accent-hover: #1d4ed8;
                    --btn-bg: #f3f5f8;
                    --btn-hover: #e5eaf0;
                    --btn-hover-border: #94a3b8;
                    --sn-bg: #eff6ff;
                    --sn-text: #1d4ed8;
                    --close-hover: #111827;
                    --shadow: rgba(15, 23, 42, 0.18);
                }}
                html, body {{
                    margin: 0;
                    padding: 0;
                    width: 100%;
                    height: 100%;
                    background-color: var(--bg);
                    overflow: hidden;
                    font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
                }}
                #plotly-container {{
                    width: 100%;
                    height: 100vh;
                    display: none;
                }}
                #message-overlay {{
                    width: 100%;
                    height: 100vh;
                    display: flex;
                    align-items: center;
                    justify-content: center;
                    color: var(--muted);
                    font-size: 15px;
                    text-align: center;
                }}
                #point-card {{
                    display: none;
                    position: absolute;
                    z-index: 9999;
                    background-color: var(--card-bg);
                    border: 1px solid var(--border);
                    border-radius: 6px;
                    box-shadow: 0 4px 18px var(--shadow);
                    color: var(--text);
                    width: 295px;
                    padding: 10px 12px;
                    font-size: 12px;
                    user-select: text !important;
                    -webkit-user-select: text !important;
                    cursor: default;
                }}
                #point-card-header {{
                    display: flex;
                    justify-content: space-between;
                    align-items: center;
                    border-bottom: 1px solid var(--divider);
                    padding-bottom: 6px;
                    margin-bottom: 8px;
                    font-weight: 600;
                    color: var(--accent);
                }}
                #point-card-close {{
                    background: none;
                    border: none;
                    color: var(--muted);
                    font-size: 16px;
                    cursor: pointer;
                    padding: 0 4px;
                    line-height: 1;
                }}
                #point-card-close:hover {{
                    color: var(--close-hover);
                }}
                .info-row {{
                    display: flex;
                    justify-content: space-between;
                    margin: 4px 0;
                    line-height: 1.4;
                }}
                .info-key {{
                    color: var(--muted);
                    font-weight: 500;
                }}
                .info-val {{
                    color: var(--text);
                    font-family: 'Consolas', monospace;
                    text-align: right;
                    user-select: text !important;
                    -webkit-user-select: text !important;
                }}
                .sn-highlight {{
                    color: var(--sn-text);
                    background: var(--sn-bg);
                    padding: 2px 5px;
                    border-radius: 3px;
                    border: 1px solid var(--divider);
                    font-weight: bold;
                }}
                #point-card-actions {{
                    display: flex;
                    gap: 6px;
                    margin-top: 10px;
                    padding-top: 8px;
                    border-top: 1px solid var(--divider);
                }}
                .card-btn {{
                    flex: 1;
                    background-color: var(--btn-bg);
                    border: 1px solid var(--border);
                    border-radius: 4px;
                    color: var(--text);
                    padding: 5px 8px;
                    font-size: 11px;
                    cursor: pointer;
                    text-align: center;
                }}
                .card-btn:hover {{
                    background-color: var(--btn-hover);
                    border-color: var(--btn-hover-border);
                }}
                .card-btn-accent {{
                    background-color: var(--accent);
                    border-color: var(--accent);
                    color: #ffffff;
                }}
                .card-btn-accent:hover {{
                    background-color: var(--accent-hover);
                    border-color: var(--accent-hover);
                }}
            </style>
        </head>
        <body>
            <div id="message-overlay">Load logs in order to display plot.</div>
            <div id="plotly-container"></div>

            <div id="point-card">
                <div id="point-card-header">
                    <span>Point Details</span>
                    <button id="point-card-close" title="Close">&times;</button>
                </div>
                <div id="point-card-body"></div>
                <div id="point-card-actions">
                    <button id="btn-copy-sn" class="card-btn card-btn-accent">Copy SN</button>
                    <button id="btn-copy-all" class="card-btn">Copy Summary</button>
                </div>
            </div>

            <script>
                (function() {{
                    var plotDiv = document.getElementById('plotly-container');
                    var msgOverlay = document.getElementById('message-overlay');
                    var card = document.getElementById('point-card');
                    var cardBody = document.getElementById('point-card-body');
                    var closeBtn = document.getElementById('point-card-close');
                    var copySnBtn = document.getElementById('btn-copy-sn');
                    var copyAllBtn = document.getElementById('btn-copy-all');

                    var plotConfig = {{
                        responsive: true,
                        displaylogo: false,
                        modeBarButtonsToRemove: ['lasso2d', 'select2d']
                    }};

                    var currentPointData = {{}};
                    var currentLayoutXTitle = '';
                    var enablePointCard = {'true' if self._enablePointCard else 'false'};
                    var enableScrollZoomY = false;
                    var pendingWheelRanges = {{ x: null, y: null }};
                    var wheelRafId = null;

                    window.setTheme = function(mode) {{
                        document.documentElement.setAttribute('data-theme', mode === 'light' ? 'light' : 'dark');
                    }};

                    card.addEventListener('mousedown', function(e) {{ e.stopPropagation(); }});
                    card.addEventListener('click', function(e) {{ e.stopPropagation(); }});

                    function copyTextToClipboard(text) {{
                        var strVal = String(text);
                        console.log('__PY_CLIPBOARD__:' + JSON.stringify(strVal));
                    }}

                    function escapeHtml(str) {{
                        return String(str)
                            .replace(/&/g, '&amp;')
                            .replace(/</g, '&lt;')
                            .replace(/>/g, '&gt;');
                    }}

                    function formatNum(val) {{
                        var num = Number(val);
                        if (val !== null && val !== '' && !isNaN(num)) {{
                            return Number(num.toPrecision(6)).toString();
                        }}
                        return String(val);
                    }}

                    closeBtn.addEventListener('click', function() {{
                        card.style.display = 'none';
                    }});

                    copySnBtn.addEventListener('click', function() {{
                        if (currentPointData.sn && currentPointData.sn !== '—') {{
                            copyTextToClipboard(currentPointData.sn);
                            copySnBtn.innerText = 'Copied!';
                            setTimeout(function() {{ copySnBtn.innerText = 'Copy SN'; }}, 1200);
                        }}
                    }});

                    copyAllBtn.addEventListener('click', function() {{
                        var lines = [
                            'SN: ' + (currentPointData.sn || '—'),
                            'Site: ' + (currentPointData.site || '—'),
                            'Variant: ' + (currentPointData.variant || '—'),
                            'Value: ' + (currentPointData.val || '—'),
                            'Date: ' + (currentPointData.date || '—')
                        ];
                        if (currentPointData.lsl && currentPointData.lsl !== '—') {{
                            lines.push('LSL: ' + currentPointData.lsl);
                            lines.push('USL: ' + currentPointData.usl);
                        }}
                        copyTextToClipboard(lines.join('\\n'));
                        copyAllBtn.innerText = 'Copied!';
                        setTimeout(function() {{ copyAllBtn.innerText = 'Copy Summary'; }}, 1200);
                    }});

                    function handlePointClick(data) {{
                        if (!data || !data.points || data.points.length === 0) return;
                        var pt = data.points[0];

                        console.log('__PY_PLOT_CLICK__:' + JSON.stringify({{
                            x: pt.x !== undefined ? pt.x : null,
                            y: pt.y !== undefined ? pt.y : null,
                            pointIndex: pt.pointIndex !== undefined ? pt.pointIndex : null,
                            pointNumber: pt.pointNumber !== undefined ? pt.pointNumber : null,
                            curveNumber: pt.curveNumber !== undefined ? pt.curveNumber : null,
                            traceName: (pt.data && pt.data.name) ? String(pt.data.name) : '',
                            traceType: (pt.data && pt.data.type) ? String(pt.data.type) : '',
                            customdata: pt.customdata !== undefined ? pt.customdata : null
                        }}));

                        if (!enablePointCard) return;

                        if (pt.data && (pt.data.name === 'LSL' || pt.data.name === 'USL')) return;
                        if (pt.data && pt.data.type === 'box' && !Array.isArray(pt.customdata)) return;

                        var sn = '—';
                        var date = '—';
                        var lsl = '—';
                        var usl = '—';
                        var variant = '—';
                        var siteName = (pt.data && pt.data.name) ? pt.data.name.split(' (')[0] : '—';
                        var valFormatted = '';

                        var cd = pt.customdata;
                        if (Array.isArray(cd) && cd.length > 0) {{
                            sn = (cd[0] !== undefined && cd[0] !== null && cd[0] !== '') ? String(cd[0]) : '—';
                            date = (cd[1] !== undefined && cd[1] !== null && cd[1] !== '') ? String(cd[1]) : '—';
                            if (cd.length >= 5) {{
                                lsl = String(cd[2]);
                                usl = String(cd[3]);
                                valFormatted = formatNum(cd[4]);
                                if (cd.length >= 6 && cd[5] !== undefined && cd[5] !== null && cd[5] !== '') {{
                                    siteName = 'Site ' + cd[5];
                                }}
                                if (cd.length >= 7 && cd[6] !== undefined && cd[6] !== null && cd[6] !== '') {{
                                    variant = String(cd[6]);
                                }}
                            }} else if (cd.length >= 3) {{
                                if (cd[2] !== undefined && cd[2] !== null && cd[2] !== '') {{
                                    siteName = 'Site ' + cd[2];
                                }}
                                if (cd.length >= 4 && cd[3] !== undefined && cd[3] !== null && cd[3] !== '') {{
                                    variant = String(cd[3]);
                                }}
                            }}
                        }}

                        if (!valFormatted) {{
                            if (currentLayoutXTitle === 'CX') {{
                                valFormatted = 'CX=' + formatNum(pt.x) + ', CY=' + formatNum(pt.y);
                            }} else if (pt.y === 0 && typeof pt.x === 'number' && currentLayoutXTitle.indexOf('Measured Value') === 0) {{
                                valFormatted = formatNum(pt.x);
                            }} else {{
                                valFormatted = formatNum(pt.y);
                            }}
                        }}

                        currentPointData = {{
                            sn: sn,
                            site: siteName,
                            variant: variant,
                            val: valFormatted,
                            date: date,
                            lsl: lsl,
                            usl: usl
                        }};

                        cardBody.innerHTML =
                            '<div class="info-row"><span class="info-key">Serial Number:</span><span class="info-val sn-highlight">' + escapeHtml(sn) + '</span></div>' +
                            '<div class="info-row"><span class="info-key">Site:</span><span class="info-val">' + escapeHtml(siteName) + '</span></div>' +
                            '<div class="info-row"><span class="info-key">Variant:</span><span class="info-val">' + escapeHtml(variant) + '</span></div>' +
                            '<div class="info-row"><span class="info-key">Value:</span><span class="info-val">' + escapeHtml(valFormatted) + '</span></div>' +
                            '<div class="info-row"><span class="info-key">Date:</span><span class="info-val">' + escapeHtml(date) + '</span></div>' +
                            (lsl !== '—' ? '<div class="info-row"><span class="info-key">Limits:</span><span class="info-val">[' + escapeHtml(lsl) + ', ' + escapeHtml(usl) + ']</span></div>' : '');

                        var evt = data.event;
                        var clickX = evt ? evt.clientX : (window.innerWidth / 2 - 145);
                        var clickY = evt ? evt.clientY : (window.innerHeight / 2 - 100);

                        var posX = clickX + 16;
                        var posY = clickY + 16;

                        if (posX + 305 > window.innerWidth) posX = clickX - 310;
                        if (posY + 255 > window.innerHeight) posY = clickY - 245;

                        card.style.left = Math.max(10, posX) + 'px';
                        card.style.top = Math.max(10, posY) + 'px';
                        card.style.display = 'block';
                    }}

                    function bindPlotClick() {{
                        if (!plotDiv || typeof plotDiv.on !== 'function') return;
                        if (typeof plotDiv.removeAllListeners === 'function') {{
                            plotDiv.removeAllListeners('plotly_click');
                        }}
                        plotDiv.on('plotly_click', handlePointClick);
                    }}

                    function isPlotDisplayed() {{
                        return (
                            plotDiv &&
                            plotDiv.style.display !== 'none' &&
                            plotDiv.offsetParent !== null &&
                            plotDiv.clientWidth > 0 &&
                            plotDiv.clientHeight > 0
                        );
                    }}

                    function safeResizePlot() {{
                        if (typeof Plotly === 'undefined' || !isPlotDisplayed() || !plotDiv._fullLayout) {{
                            return;
                        }}
                        try {{
                            var res = Plotly.Plots.resize(plotDiv);
                            if (res && typeof res.catch === 'function') {{
                                res.catch(function() {{}});
                            }}
                        }} catch (e) {{}}
                    }}

                    function flushWheelZoom() {{
                        wheelRafId = null;
                        var update = {{}};
                        if (pendingWheelRanges.x) {{
                            update['xaxis.range'] = pendingWheelRanges.x;
                        }}
                        if (pendingWheelRanges.y) {{
                            update['yaxis.range'] = pendingWheelRanges.y;
                        }}
                        pendingWheelRanges.x = null;
                        pendingWheelRanges.y = null;
                        if (Object.keys(update).length > 0 && typeof Plotly !== 'undefined') {{
                            Plotly.relayout(plotDiv, update);
                        }}
                    }}

                    function zoomAxisRange(curRange, frac, factor) {{
                        var r0 = Number(curRange[0]);
                        var r1 = Number(curRange[1]);
                        if (!isFinite(r0) || !isFinite(r1)) return null;
                        var anchor = r0 + frac * (r1 - r0);
                        var n0 = anchor - (anchor - r0) * factor;
                        var n1 = anchor + (r1 - anchor) * factor;
                        if (!isFinite(n0) || !isFinite(n1) || Math.abs(n1 - n0) < 1e-12) return null;
                        return [n0, n1];
                    }}

                    plotDiv.addEventListener('wheel', function(e) {{
                        if (!enableScrollZoomY || !isPlotDisplayed() || !plotDiv._fullLayout) return;
                        var fl = plotDiv._fullLayout;
                        var size = fl._size;
                        if (!size || size.w <= 0 || size.h <= 0) return;

                        var rect = plotDiv.getBoundingClientRect();
                        var mx = e.clientX - rect.left;
                        var my = e.clientY - rect.top;
                        if (mx < 0 || mx > (size.l + size.w) || my < size.t || my > (size.t + size.h)) {{
                            return;
                        }}

                        e.preventDefault();
                        e.stopPropagation();
                        card.style.display = 'none';

                        var normDelta = e.deltaMode === 1 ? e.deltaY * 33 : e.deltaY;
                        if (normDelta === 0) return;
                        var clamped = Math.max(-1.5, Math.min(1.5, normDelta / 100));
                        var factor = Math.pow(1.2, clamped);

                        if (e.shiftKey && fl.xaxis && fl.xaxis.range) {{
                            var xFrac = Math.max(0, Math.min(1, (mx - size.l) / size.w));
                            var nextX = zoomAxisRange(pendingWheelRanges.x || fl.xaxis.range, xFrac, factor);
                            if (nextX) pendingWheelRanges.x = nextX;
                        }} else if (fl.yaxis && fl.yaxis.range) {{
                            var yFrac = Math.max(0, Math.min(1, 1 - (my - size.t) / size.h));
                            var nextY = zoomAxisRange(pendingWheelRanges.y || fl.yaxis.range, yFrac, factor);
                            if (nextY) pendingWheelRanges.y = nextY;
                        }}

                        if ((pendingWheelRanges.x || pendingWheelRanges.y) && !wheelRafId) {{
                            wheelRafId = requestAnimationFrame(flushWheelZoom);
                        }}
                    }}, {{ passive: false }});

                    window.renderPlot = function(figObj) {{
                        card.style.display = 'none';
                        msgOverlay.style.display = 'none';
                        plotDiv.style.display = 'block';
                        pendingWheelRanges.x = null;
                        pendingWheelRanges.y = null;
                        if (wheelRafId) {{
                            cancelAnimationFrame(wheelRafId);
                            wheelRafId = null;
                        }}

                        var layout = figObj.layout || {{}};
                        enableScrollZoomY = Boolean(layout.meta && layout.meta.scrollZoomY);
                        currentLayoutXTitle = (layout.xaxis && layout.xaxis.title && layout.xaxis.title.text)
                            ? String(layout.xaxis.title.text)
                            : '';

                        Plotly.react(plotDiv, figObj.data || [], layout, plotConfig)
                            .then(function() {{
                                bindPlotClick();
                                safeResizePlot();
                            }})
                            .catch(function() {{}});
                    }};

                    window.showMessage = function(msg) {{
                        card.style.display = 'none';
                        enableScrollZoomY = false;
                        pendingWheelRanges.x = null;
                        pendingWheelRanges.y = null;
                        if (wheelRafId) {{
                            cancelAnimationFrame(wheelRafId);
                            wheelRafId = null;
                        }}
                        if (typeof Plotly !== 'undefined') {{
                            try {{ Plotly.purge(plotDiv); }} catch (e) {{}}
                        }}
                        plotDiv.style.display = 'none';
                        msgOverlay.textContent = msg;
                        msgOverlay.style.display = 'flex';
                    }};

                    if (typeof ResizeObserver !== 'undefined') {{
                        var resizeObserver = new ResizeObserver(function() {{
                            safeResizePlot();
                        }});
                        resizeObserver.observe(plotDiv);
                    }}

                    window.addEventListener('resize', safeResizePlot);
                }})();
            </script>
        </body>
        </html>"""

        with open(self._htmlPath, 'w', encoding='utf-8') as f:
            f.write(htmlContent)

    def _onShellLoaded(self, ok: bool):
        if not ok:
            return
        self._shellReady = True
        mode = ThemeManager.instance().theme
        self._appliedTheme = mode
        self._applyThemeJs(mode)

        if self._rawFigure is not None:
            if self.isVisible():
                self._renderCurrentFigure()
            else:
                self._renderPending = True
        elif self._pendingMessage is not None:
            msg = self._pendingMessage
            self._pendingMessage = None
            self._runShowMessage(msg)

    def _applyThemeJs(self, mode: str):
        self.webView.page().runJavaScript(f'window.setTheme({json.dumps(mode)});')

    def _onThemeChanged(self, mode: str):
        self._webPage.setBackgroundColor(ThemeManager.instance().colors().qcolor('plotPaperBg'))
        if not self._shellReady or mode == self._appliedTheme:
            return
        
        if not self.isVisible():
            return
        
        self._appliedTheme = mode
        self._applyThemeJs(mode)
        if self._rawFigure is not None:
            self._renderCurrentFigure()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._shellReady:
            return
        
        needsThemeSync = self._appliedTheme != ThemeManager.instance().theme
        needsRender = self._renderPending and self._rawFigure is not None
        if needsThemeSync or needsRender:
            QTimer.singleShot(0, self._syncOnShow)

    def _syncOnShow(self):
        if not self._shellReady or not self.isVisible():
            return
        
        mode = ThemeManager.instance().theme
        themeChanged = self._appliedTheme != mode
        if themeChanged:
            self._appliedTheme = mode
            self._applyThemeJs(mode)
        if self._rawFigure is not None and (themeChanged or self._renderPending):
            self._renderCurrentFigure()

    def _renderCurrentFigure(self):
        if self._rawFigure is None:
            return
        
        self._renderPending = False
        mode = ThemeManager.instance().theme
        if self._appliedTheme != mode:
            self._appliedTheme = mode
            self._applyThemeJs(mode)

        figJson = self._jsonCache.get(mode)
        if figJson is None:
            figJson = ThemeManager.instance().styleFigureToJson(self._rawFigure, mode=mode)
            self._jsonCache[mode] = figJson
        self._runRenderPlot(figJson)

    def _runRenderPlot(self, figJson: str):
        safeJson = figJson.replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')
        self.webView.page().runJavaScript(f'window.renderPlot({safeJson});')

    def _runShowMessage(self, message: str):
        self.webView.page().runJavaScript(f'window.showMessage({json.dumps(message)});')

    def setFigure(self, fig: go.Figure):
        self._rawFigure = fig
        self._jsonCache.clear()
        self._pendingMessage = None

        if not self._shellReady or not self.isVisible():
            self._renderPending = True
            return
        
        self._renderCurrentFigure()

    def showMessage(self, message: str):
        self._rawFigure = None
        self._jsonCache.clear()
        self._renderPending = False
        if not self._shellReady:
            self._pendingMessage = message
            return
        
        mode = ThemeManager.instance().theme
        if self._appliedTheme != mode:
            self._appliedTheme = mode
            self._applyThemeJs(mode)
            
        self._runShowMessage(message)

    def copyPlotToClipboard(self, onDone: Callable[[bool], None] | None = None):
        jsScript = """
        (function() {
            var gd = document.getElementById('plotly-container');
            if (!gd || gd.style.display === 'none' || typeof Plotly === 'undefined') return null;
            return Plotly.toImage(gd, {format: 'png', width: 1920, height: 1080});
        })();
        """

        def handleResult(dataUri):
            success = False
            if dataUri and isinstance(dataUri, str) and dataUri.startswith('data:image/png;base64,'):
                try:
                    rawBase64 = dataUri.split(',', 1)[1]
                    imgBytes = base64.b64decode(rawBase64)
                    qimg = QImage.fromData(imgBytes)
                    if not qimg.isNull():
                        QGuiApplication.clipboard().setImage(qimg)
                        success = True
                except Exception:
                    success = False

            if not success:
                pixmap = self.webView.grab()
                if not pixmap.isNull():
                    QGuiApplication.clipboard().setPixmap(pixmap)
                    success = True

            if onDone:
                onDone(success)

        self.webView.page().runJavaScript(jsScript, handleResult)

    def cleanup(self):
        try:
            ThemeManager.instance().themeChanged.disconnect(self._onThemeChanged)
        except (TypeError, RuntimeError):
            pass
        if os.path.exists(self._htmlPath):
            try:
                os.remove(self._htmlPath)
            except OSError:
                pass

    def sizeHint(self) -> QSize:
        return QSize(420, 300)

    def minimumSizeHint(self) -> QSize:
        return QSize(180, 160)