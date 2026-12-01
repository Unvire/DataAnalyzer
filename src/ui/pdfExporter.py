import os
import tempfile
from typing import Callable

from PySide6.QtCore import QMarginsF, QObject, QThread, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QPageLayout, QPageSize
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView

from src.reportBuilder import BuiltReport, getCachedPlotlyJs


class ReportGenerationWorker(QThread):
    progressChanged = Signal(int, str)
    finishedBuild = Signal()
    errorOccurred = Signal(str)

    def __init__(self, buildCallable:Callable, htmlOutputPath:str='', parent=None):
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


class PdfReportExporter(QObject):
    """
    Renders a prepared Light-mode HTML report in an offscreen QWebEngineView
    (WA_DontShowOnScreen, real 1120x800 viewport for SVG/Plotly layout) loaded
    via file:// (bypassing Qt's 2 MB setHtml limit) and prints A4 Landscape PDF.
    Must live on the main Qt GUI thread.
    """
    _WATCHDOG_MS = 90_000
    _PRINT_TIMEOUT_MS = 180_000
    progressChanged = Signal(int, str)
    finishedExport = Signal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._view: QWebEngineView | None = None
        self._page: _HeadlessReportPage | None = None
        self._tempDir: str | None = None
        self._tempHtmlPath: str | None = None
        self._outputPdfPath: str = ''
        self._readyHandled = False
        self._pageLoaded = False
        self._lastDiag = 'initializing'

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

        # Showing an offscreen WA_DontShowOnScreen view gives Chromium a live compositor without displaying a window
        self._view.show()
        try:
            self._page.setLifecycleState(QWebEnginePage.LifecycleState.Active)
        except AttributeError:
            pass

    def exportHtmlToPdf(self, htmlForPdf: str, outputPdfPath: str):
        self._cleanupTemp()
        self._outputPdfPath = outputPdfPath
        self._readyHandled = False
        self._pageLoaded = False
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
        self._timeoutTimer.start()
        self._page.load(QUrl.fromLocalFile(self._tempHtmlPath))

    def _onLoadFinished(self, ok: bool):
        if self._readyHandled:
            return
        
        self._pageLoaded = ok
        if not ok:
            self._stopTimers()
            self._cleanupTemp()
            self.finishedExport.emit(False, 'Failed to load HTML report into Chromium engine.')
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

    def _onReportError(self, errMsg:str):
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
        self.progressChanged.emit(80, 'Printing PDF (A4 Landscape)...')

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
        self._cleanupTemp()
        self.finishedExport.emit(
            False,
            f'PDF export timed out while waiting for charts to render.\n'
            f'Diagnostics: pageLoaded={self._pageLoaded}, state={self._lastDiag}',
        )

    def _stopTimers(self):
        self._pollTimer.stop()
        self._timeoutTimer.stop()

    def _cleanupTemp(self):
        if self._tempDir and os.path.isdir(self._tempDir):
            for fname in ('report_print.html', 'plotly.min.js'):
                fpath = os.path.join(self._tempDir, fname)
                if os.path.exists(fpath):
                    try:
                        os.remove(fpath)
                    except OSError:
                        pass
            try:
                os.rmdir(self._tempDir)
            except OSError:
                pass
        self._tempDir = None
        self._tempHtmlPath = None

    def cleanup(self):
        self._stopTimers()
        self._cleanupTemp()
        if self._view is not None:
            self._view.close()
            self._view.deleteLater()
            self._view = None
        self._page = None

    def cancel(self):
        self._readyHandled = True
        self._stopTimers()
        if self._page is not None:
            self._page.load(QUrl('about:blank'))
        self._cleanupTemp()