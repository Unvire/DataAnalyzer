import base64
import json
import os
import re
import shutil
import tempfile
from typing import Any, Callable

from plotly.utils import PlotlyJSONEncoder
from PySide6.QtCore import QMarginsF, QObject, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QPageLayout, QPageSize
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView

from src.reportBuilder import BuiltReport, ReportBuilder, getCachedPlotlyJs


_SLOT_OPEN_RE = re.compile(
    r'<div\s+id="([^"]+)"\s+class="plotly-slot"([^>]*)>\s*<div class="chart-placeholder">.*?</div>\s*</div>',
    re.DOTALL,
)
_WIDTH_ATTR_RE = re.compile(r'data-pdf-width="(\d+)"')
_HEIGHT_STYLE_RE = re.compile(r'height\s*:\s*(\d+)px')


class ReportGenerationWorker(QThread):
    progressChanged = Signal(int, str)
    finishedBuild = Signal()
    errorOccurred = Signal(str)

    def __init__(self, buildCallable: Callable, htmlOutputPath: str = '', parent=None):
        super().__init__(parent)
        self._buildCallable = buildCallable
        self._htmlOutputPath = htmlOutputPath
        self._cancelled = False
        self.builtReport: BuiltReport | None = None

    def cancel(self):
        self._cancelled = True

    def isCancelled(self) -> bool:
        return self._cancelled

    def run(self):
        try:
            report: BuiltReport = self._buildCallable(
                progressCallback=lambda pct, msg: self.progressChanged.emit(pct, msg),
                cancelCheck=self.isCancelled,
            )
            if self._cancelled:
                return

            if self._htmlOutputPath:
                self.progressChanged.emit(96, 'Writing HTML file...')
                with open(self._htmlOutputPath, 'w', encoding='utf-8') as f:
                    f.write(report.htmlInteractive)

            self.builtReport = report
            self.progressChanged.emit(100, 'HTML build complete.')
            report.htmlInteractive = ''
            self.finishedBuild.emit()
        except InterruptedError:
            return
        except Exception as exc:
            self.errorOccurred.emit(str(exc))


class _HeadlessReportPage(QWebEnginePage):
    reportReady = Signal()
    reportProgress = Signal(int, int)
    reportError = Signal(str)

    def javaScriptConsoleMessage(self, level, message, lineNumber, sourceID):
        text = str(message)
        if '__REPORT_READY__' in text:
            self.reportReady.emit()
        elif '__REPORT_PROGRESS__:' in text:
            payload = text.split('__REPORT_PROGRESS__:', 1)[1].strip()
            parts = payload.split('/')
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                self.reportProgress.emit(int(parts[0]), int(parts[1]))
        elif '__REPORT_ERROR__:' in text:
            self.reportError.emit(text.split('__REPORT_ERROR__:', 1)[1].strip())


class _RasterWorkerPage(QWebEnginePage):
    batchReady = Signal(int, int)   # workerIdx, doneCount
    workerError = Signal(int, str)  # workerIdx, errorMessage

    def __init__(self, workerIdx: int, profile: QWebEngineProfile, parent=None):
        super().__init__(profile, parent)
        self._workerIdx = workerIdx

    def javaScriptConsoleMessage(self, level, message, lineNumber, sourceID):
        text = str(message)
        if '__WORKER_BATCH__:' in text:
            raw = text.split('__WORKER_BATCH__:', 1)[1].strip()
            if raw.isdigit():
                self.batchReady.emit(self._workerIdx, int(raw))
                
        elif '__WORKER_ERROR__:' in text:
            self.workerError.emit(self._workerIdx, text.split('__WORKER_ERROR__:', 1)[1].strip())


def _buildWorkerHtml(chunkJsFile: str, imgFormat: str, scale: float) -> str:
    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<script>
window.requestAnimationFrame=function(cb){{return setTimeout(function(){{cb(Date.now());}},0);}};
window.cancelAnimationFrame=function(id){{clearTimeout(id);}};
window.addEventListener("error",function(e){{
  console.log("__WORKER_ERROR__:" + ((e && e.message) ? e.message : String(e)));
}});
</script>
<script src="plotly.min.js"></script>
<script src="{chunkJsFile}"></script>
</head>
<body style="margin:0;padding:0;background:#ffffff;">
<script>
(function() {{
  const ITEMS = window.__CHUNK__ || [];
  const IMG_FORMAT = {json.dumps(imgFormat)};
  const SCALE = {scale};
  const DRAIN_EVERY = 8;
  let idx = 0;
  let out = [];

  function step() {{
    if (typeof Plotly === 'undefined') {{
      console.log('__WORKER_ERROR__:Plotly.js failed to load in worker.');
      return;
    }}
    if (idx >= ITEMS.length) {{
      console.log('__WORKER_BATCH__:' + idx);
      return;
    }}
    const item = ITEMS[idx++];
    const layout = Object.assign({{}}, item.spec.layout || {{}}, {{
      width: item.w,
      height: item.h,
      autosize: false
    }});
    const p = Plotly.toImage(
      {{ data: item.spec.data || [], layout: layout }},
      {{ format: IMG_FORMAT, width: item.w, height: item.h, scale: SCALE }}
    ).then(function(dataUrl) {{
      out.push([item.id, dataUrl]);
    }}).catch(function(err) {{
      out.push([item.id, 'ERR:' + String(err)]);
    }});
    const guard = new Promise(function(resolve) {{ setTimeout(resolve, 15000); }});
    Promise.race([p, guard]).then(function() {{
      if (out.length >= DRAIN_EVERY || idx >= ITEMS.length) {{
        console.log('__WORKER_BATCH__:' + idx);
      }} else {{
        setTimeout(step, 0);
      }}
    }});
  }}

  window.__TAKE_BATCH__ = function() {{
    const isDone = idx >= ITEMS.length;
    const payload = JSON.stringify({{ done: isDone, items: out }});
    out = [];
    if (!isDone) {{
      setTimeout(step, 0);
    }}
    return payload;
  }};

  setTimeout(step, 10);
}})();
</script>
</body>
</html>
"""


class PdfReportExporter(QObject):
    """
    Exports prepared Light-mode reports to A4 Landscape PDF using offscreen
    QWebEngineView. For large reports (> 40 charts), spawns a pool of isolated
    off-the-record QWebEngineProfile workers (separate OS renderer processes)
    to rasterize charts in parallel before printing a pure-static HTML page.
    Must live on the main Qt GUI thread.
    """
    progressChanged = Signal(int, str)
    finishedExport = Signal(bool, str)

    _WATCHDOG_MS = 60_000
    _PRINT_TIMEOUT_MS = 180_000
    _PARALLEL_THRESHOLD = 40

    def __init__(self, parent=None):
        super().__init__(parent)
        self._view: QWebEngineView | None = None
        self._page: _HeadlessReportPage | None = None
        self._tempDir: str | None = None
        self._tempHtmlPath: str | None = None
        self._outputPdfPath: str = ''
        self._readyHandled = False
        self._pageLoaded = False
        self._staticPrintMode = False
        self._lastDiag = 'initializing'
        self._retiredProfiles: list[QWebEngineProfile] = []

        # Parallel raster worker state
        self._workers: list[tuple[QWebEngineProfile, QWebEngineView, _RasterWorkerPage]] = []
        self._workerProgress: dict[int, int] = {}
        self._workersFinished: set[int] = set()
        self._totalCharts = 0
        self._imgExt = 'jpg'
        self._renderedFiles: dict[str, str] = {}
        self._pendingTitle = ''
        self._pendingBodyHtml = ''

        self._pollTimer = QTimer(self)
        self._pollTimer.setInterval(200)
        self._pollTimer.timeout.connect(self._pollReadyFlag)

        self._timeoutTimer = QTimer(self)
        self._timeoutTimer.setSingleShot(True)
        self._timeoutTimer.setInterval(self._WATCHDOG_MS)
        self._timeoutTimer.timeout.connect(self._onTimeout)

    def _ensureOffscreenView(self):
        if self._view is not None and self._page is not None:
            return

        self._view = QWebEngineView()
        self._view.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self._view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        self._view.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self._view.resize(1120, 800)

        self._page = _HeadlessReportPage(self._view)
        settings = self._page.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        self._view.setPage(self._page)

        self._page.reportReady.connect(self._onReportReady)
        self._page.reportProgress.connect(self._onChartProgress)
        self._page.reportError.connect(self._onReportError)
        self._page.loadFinished.connect(self._onLoadFinished)
        self._page.pdfPrintingFinished.connect(self._onPdfFinished)

        self._view.show()
        try:
            self._page.setLifecycleState(QWebEnginePage.LifecycleState.Active)
        except AttributeError:
            pass

    def exportReportToPdf(self, report: BuiltReport, outputPdfPath: str):
        specs = report.pdfChartSpecs or {}
        if len(specs) > self._PARALLEL_THRESHOLD and report.pdfBodyHtml:
            self._startParallelRasterExport(
                title=report.pdfTitle or 'Report',
                bodyHtml=report.pdfBodyHtml,
                chartSpecs=specs,
                outputPdfPath=outputPdfPath,
            )
            return

        if not report.htmlForPdf:
            self.finishedExport.emit(False, 'Missing print-ready HTML payload.')
            return

        self.exportHtmlToPdf(report.htmlForPdf, outputPdfPath)

    def exportHtmlToPdf(self, htmlForPdf: str, outputPdfPath: str):
        self._cleanupWorkers()
        self._cleanupTemp()
        self._outputPdfPath = outputPdfPath
        self._readyHandled = False
        self._pageLoaded = False
        self._staticPrintMode = False
        self._lastDiag = 'staging files'

        try:
            self._tempDir = tempfile.mkdtemp(prefix='da_report_')
            plotlyPath = os.path.join(self._tempDir, 'plotly.min.js')
            with open(plotlyPath, 'w', encoding='utf-8') as f:
                f.write(getCachedPlotlyJs())

            self._tempHtmlPath = os.path.join(self._tempDir, 'report_print.html')
            with open(self._tempHtmlPath, 'w', encoding='utf-8') as f:
                f.write(htmlForPdf)
        except OSError as exc:
            self.finishedExport.emit(False, f'Could not prepare temporary PDF staging files: {exc}')
            return

        self._ensureOffscreenView()
        self._lastDiag = 'loading HTML'
        self.progressChanged.emit(15, 'Loading HTML into Chromium for PDF...')
        self._timeoutTimer.start(self._WATCHDOG_MS)
        self._page.load(QUrl.fromLocalFile(self._tempHtmlPath))

    # ------------------------------------------------------------------
    # Parallel Raster Pool (> 40 charts)
    # ------------------------------------------------------------------
    def _startParallelRasterExport(
        self,
        title: str,
        bodyHtml: str,
        chartSpecs: dict[str, dict[str, Any]],
        outputPdfPath: str,
    ):
        self._cleanupWorkers()
        self._cleanupTemp()

        self._outputPdfPath = outputPdfPath
        self._pendingTitle = title
        self._pendingBodyHtml = bodyHtml
        self._readyHandled = False
        self._pageLoaded = False
        self._staticPrintMode = False
        self._workerProgress = {}
        self._workersFinished = set()
        self._renderedFiles = {}
        self._totalCharts = len(chartSpecs)

        # JPEG at 1.5x scale is crisp for white-bg charts and ~3x faster to encode & embed in PDF
        imgFormat = 'jpeg' if self._totalCharts > 120 else 'png'
        self._imgExt = 'jpg' if imgFormat == 'jpeg' else 'png'
        rasterScale = 1.45 if self._totalCharts > 250 else 1.65

        slotDims: dict[str, tuple[int, int]] = {}
        for match in _SLOT_OPEN_RE.finditer(bodyHtml):
            cid, attrs = match.group(1), match.group(2)
            wMatch = _WIDTH_ATTR_RE.search(attrs)
            hMatch = _HEIGHT_STYLE_RE.search(attrs)
            w = int(wMatch.group(1)) if wMatch else 996
            h = int(hMatch.group(1)) if hMatch else 320
            slotDims[cid] = (w, h)

        items: list[dict[str, Any]] = []
        for cid, spec in chartSpecs.items():
            defaultW, defaultH = slotDims.get(cid, (996, 320))
            layoutH = int((spec.get('layout') or {}).get('height') or defaultH)
            items.append({'id': cid, 'w': defaultW, 'h': layoutH, 'spec': spec})

        cpu = os.cpu_count() or 4
        workerCount = min(4, max(2, cpu // 2), len(items))

        try:
            self._tempDir = tempfile.mkdtemp(prefix='da_report_')
            with open(os.path.join(self._tempDir, 'plotly.min.js'), 'w', encoding='utf-8') as f:
                f.write(getCachedPlotlyJs())

            chunks: list[list[dict[str, Any]]] = [[] for _ in range(workerCount)]
            for idx, item in enumerate(items):
                chunks[idx % workerCount].append(item)

            workerUrls: list[QUrl] = []
            for wIdx, chunk in enumerate(chunks):
                chunkName = f'chunk_{wIdx}.js'
                chunkPath = os.path.join(self._tempDir, chunkName)
                chunkJson = json.dumps(chunk, cls=PlotlyJSONEncoder, separators=(',', ':')).replace('</', '<\\/')
                with open(chunkPath, 'w', encoding='utf-8') as f:
                    f.write(f'window.__CHUNK__={chunkJson};')

                htmlPath = os.path.join(self._tempDir, f'worker_{wIdx}.html')
                with open(htmlPath, 'w', encoding='utf-8') as f:
                    f.write(_buildWorkerHtml(chunkName, imgFormat, rasterScale))
                workerUrls.append(QUrl.fromLocalFile(htmlPath))
        except OSError as exc:
            self._cleanupTemp()
            self.finishedExport.emit(False, f'Could not stage parallel PDF workers: {exc}')
            return

        self._lastDiag = f'spawning {workerCount} Chromium workers'
        self.progressChanged.emit(10, f'Rendering {self._totalCharts} charts across {workerCount} workers...')
        self._timeoutTimer.start(self._WATCHDOG_MS)

        for wIdx, url in enumerate(workerUrls):
            self._workerProgress[wIdx] = 0
            profile = QWebEngineProfile(self)
            view = QWebEngineView()
            view.setWindowFlags(
                Qt.WindowType.Tool
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowDoesNotAcceptFocus
            )
            view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            view.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            view.resize(1040, 600)

            page = _RasterWorkerPage(wIdx, profile, view)
            settings = page.settings()
            settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
            settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
            view.setPage(page)

            page.batchReady.connect(self._onWorkerBatchReady)
            page.workerError.connect(self._onWorkerError)

            view.show()
            try:
                page.setLifecycleState(QWebEnginePage.LifecycleState.Active)
            except AttributeError:
                pass

            self._workers.append((profile, view, page))
            page.load(url)

    def _onWorkerBatchReady(self, workerIdx: int, doneInWorker: int):
        if self._readyHandled or workerIdx >= len(self._workers):
            return
        self._timeoutTimer.start(self._WATCHDOG_MS)
        self._workerProgress[workerIdx] = doneInWorker
        totalDone = sum(self._workerProgress.values())
        self._lastDiag = f'rasterized {totalDone}/{self._totalCharts} chart(s)'
        pct = 15 + int((totalDone / max(1, self._totalCharts)) * 65)
        self.progressChanged.emit(pct, f'Rendering charts for PDF ({totalDone}/{self._totalCharts})...')

        _, _, page = self._workers[workerIdx]
        page.runJavaScript(
            'window.__TAKE_BATCH__()',
            lambda payload, idx=workerIdx: self._saveWorkerBatch(idx, payload),
        )

    def _saveWorkerBatch(self, workerIdx: int, payload: Any):
        if self._readyHandled or not isinstance(payload, str) or not self._tempDir:
            return
        try:
            packet = json.loads(payload)
        except json.JSONDecodeError:
            return

        entries = packet.get('items', []) if isinstance(packet, dict) else packet
        isDone = bool(packet.get('done', False)) if isinstance(packet, dict) else False

        for cid, dataUrl in entries:
            if not isinstance(dataUrl, str) or not dataUrl.startswith('data:image/'):
                continue
            try:
                rawB64 = dataUrl.split(',', 1)[1]
                imgBytes = base64.b64decode(rawB64)
                fileName = f'{cid}.{self._imgExt}'
                with open(os.path.join(self._tempDir, fileName), 'wb') as f:
                    f.write(imgBytes)
                self._renderedFiles[cid] = fileName
            except (ValueError, OSError):
                continue

        if isDone:
            self._workersFinished.add(workerIdx)
            if len(self._workersFinished) >= len(self._workers) and self._workers:
                # Defer teardown to next event-loop tick — never destroy QWebEnginePage inside its own callback
                QTimer.singleShot(0, self._finalizeWorkersAndPrint)

    def _finalizeWorkersAndPrint(self):
        if self._readyHandled:
            return
        self._cleanupWorkers()
        self._printAssembledStaticHtml()

    def _onWorkerDone(self, workerIdx: int):
        if self._readyHandled:
            return
        self._workersFinished.add(workerIdx)
        if len(self._workersFinished) < len(self._workers):
            return

        # All parallel workers finished — release their RAM before final static PDF print
        self._cleanupWorkers()
        self._printAssembledStaticHtml()

    def _onWorkerError(self, workerIdx: int, errMsg: str):
        if self._readyHandled:
            return
        self._readyHandled = True
        self._stopTimers()
        self._cleanupWorkers()
        self._cleanupTemp()
        self.finishedExport.emit(False, f'Worker #{workerIdx + 1} chart rendering error:\n{errMsg}')

    def _printAssembledStaticHtml(self):
        if self._readyHandled or not self._tempDir:
            return

        def _replaceSlot(match: re.Match) -> str:
            cid, attrs = match.group(1), match.group(2)
            fileName = self._renderedFiles.get(cid)
            if fileName:
                return (
                    f'<div id="{cid}" class="plotly-slot"{attrs}>'
                    f'<img src="{fileName}" style="width:100%;height:100%;display:block;" />'
                    f'</div>'
                )
            return match.group(0)

        assembledBody = _SLOT_OPEN_RE.sub(_replaceSlot, self._pendingBodyHtml)
        staticHtml = ReportBuilder.wrapStaticPdfDocument(self._pendingTitle, assembledBody)

        try:
            self._tempHtmlPath = os.path.join(self._tempDir, 'report_print.html')
            with open(self._tempHtmlPath, 'w', encoding='utf-8') as f:
                f.write(staticHtml)
        except OSError as exc:
            self._stopTimers()
            self._cleanupTemp()
            self.finishedExport.emit(False, f'Could not write assembled PDF HTML: {exc}')
            return

        self._staticPrintMode = True
        self._lastDiag = 'loading static print document'
        self.progressChanged.emit(82, 'Printing PDF (A4 Landscape)...')
        self._ensureOffscreenView()
        self._timeoutTimer.start(self._PRINT_TIMEOUT_MS)
        self._page.load(QUrl.fromLocalFile(self._tempHtmlPath))

    # ------------------------------------------------------------------
    # Single-page & Print Callbacks
    # ------------------------------------------------------------------
    def cancel(self):
        self._readyHandled = True
        self._stopTimers()
        self._cleanupWorkers()
        if self._page is not None:
            self._page.load(QUrl('about:blank'))
        self._cleanupTemp()

    def _onLoadFinished(self, ok: bool):
        if self._readyHandled:
            return
        self._pageLoaded = ok
        if not ok:
            self._stopTimers()
            self._cleanupTemp()
            self.finishedExport.emit(False, 'Failed to load HTML report into Chromium engine.')
            return

        if self._staticPrintMode:
            # All <img> files are local; short delay ensures layout & decode complete before printToPdf
            QTimer.singleShot(120, self._onReportReady)
            return

        self._lastDiag = 'HTML loaded, rendering charts'
        self._timeoutTimer.start(self._WATCHDOG_MS)
        self._pollTimer.start()

    def _onChartProgress(self, done: int, total: int):
        if self._readyHandled or total <= 0:
            return
        self._timeoutTimer.start(self._WATCHDOG_MS)
        self._lastDiag = f'rendered {done}/{total} chart(s)'
        pct = 20 + int((done / total) * 55)
        self.progressChanged.emit(pct, f'Rendering charts for PDF ({done}/{total})...')

    def _pollReadyFlag(self):
        if self._page is None or self._readyHandled:
            self._pollTimer.stop()
            return
        self._page.runJavaScript(
            '(function(){'
            '  if (window.__REPORT_ERROR__) return "ERR:" + window.__REPORT_ERROR__;'
            '  if (window.__REPORT_READY__) return "READY";'
            '  return "WAIT:" + (window.__REPORT_STATE__ || "init") + ":" '
            '    + (window.__REPORT_DONE__ || 0) + "/" + (window.__REPORT_TOTAL__ || 0) '
            '    + ":plotly=" + (typeof Plotly !== "undefined");'
            '})()',
            self._handlePollResult,
        )

    def _handlePollResult(self, state):
        if self._readyHandled or not isinstance(state, str):
            return
        if state == 'READY':
            self._onReportReady()
        elif state.startswith('ERR:'):
            self._onReportError(state[4:])
        elif state.startswith('WAIT:'):
            self._lastDiag = state[5:]

    def _onReportError(self, errMsg: str):
        if self._readyHandled:
            return
        self._readyHandled = True
        self._stopTimers()
        self._cleanupTemp()
        self.finishedExport.emit(False, f'Chart rendering error during PDF export:\n{errMsg}')

    def _onReportReady(self):
        if self._readyHandled or self._page is None:
            return
        self._readyHandled = True
        self._pollTimer.stop()
        self._timeoutTimer.start(self._PRINT_TIMEOUT_MS)
        self._lastDiag = 'printing PDF'
        self.progressChanged.emit(85, 'Printing PDF (A4 Landscape)...')

        layout = QPageLayout(
            QPageSize(QPageSize.PageSizeId.A4),
            QPageLayout.Orientation.Landscape,
            QMarginsF(8.0, 8.0, 8.0, 8.0),
            QPageLayout.Unit.Millimeter,
        )
        self._page.printToPdf(self._outputPdfPath, layout)

    def _onPdfFinished(self, filePath: str, success: bool):
        if self._outputPdfPath and filePath != self._outputPdfPath:
            return
        self._stopTimers()
        self._cleanupTemp()
        if success:
            self.progressChanged.emit(100, 'PDF exported.')
            self.finishedExport.emit(True, filePath)
        else:
            self.finishedExport.emit(False, f'Chromium failed to write PDF file: {filePath}')

    def _onTimeout(self):
        self._stopTimers()
        self._readyHandled = True
        self._cleanupWorkers()
        self._cleanupTemp()
        self.finishedExport.emit(
            False,
            f'PDF export timed out while waiting for charts to render.\n'
            f'Diagnostics: pageLoaded={self._pageLoaded}, state={self._lastDiag}',
        )

    def _stopTimers(self):
        self._pollTimer.stop()
        self._timeoutTimer.stop()

    def _cleanupWorkers(self):
        workers = self._workers
        self._workers = []
        for profile, view, page in workers:
            try:
                page.batchReady.disconnect()
                page.workerError.disconnect()
            except (TypeError, RuntimeError):
                pass
            # view owns page; deleting only view avoids double-delete & profile-before-page crash
            view.close()
            view.deleteLater()
            self._retiredProfiles.append(profile)
        if self._retiredProfiles:
            QTimer.singleShot(1500, self._flushRetiredProfiles)
    
    def _flushRetiredProfiles(self):
        profiles = self._retiredProfiles
        self._retiredProfiles = []
        for profile in profiles:
            profile.deleteLater()

    def _cleanupTemp(self):
        if self._tempDir and os.path.isdir(self._tempDir):
            shutil.rmtree(self._tempDir, ignore_errors=True)
        self._tempDir = None
        self._tempHtmlPath = None

    def cleanup(self):
        self._stopTimers()
        self._cleanupWorkers()
        self._flushRetiredProfiles()
        self._cleanupTemp()

        if self._view is not None:
            self._view.close()
            self._view.deleteLater()
            self._view = None
        self._page = None