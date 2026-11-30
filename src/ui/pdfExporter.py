import os
import tempfile
from typing import Callable

from PySide6.QtCore import QMarginsF, QObject, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QPageLayout, QPageSize
from PySide6.QtWebEngineCore import QWebEnginePage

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

    def javaScriptConsoleMessage(self, level, message, lineNumber, sourceID):
        if '__REPORT_READY__' in str(message):
            self.reportReady.emit()


class PdfReportExporter(QObject):
    """
    Renders a prepared Light-mode HTML report in a hidden QWebEnginePage loaded
    via file:// (bypassing Qt's 2 MB setHtml limit) and prints A4 Landscape PDF.
    Must live on the main Qt GUI thread.
    """
    progressChanged = Signal(int, str)
    finishedExport = Signal(bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._page: _HeadlessReportPage | None = None
        self._tempDir: str | None = None
        self._tempHtmlPath: str | None = None
        self._outputPdfPath: str = ''
        self._readyHandled = False

        self._pollTimer = QTimer(self)
        self._pollTimer.setInterval(250)
        self._pollTimer.timeout.connect(self._pollReadyFlag)

        self._timeoutTimer = QTimer(self)
        self._timeoutTimer.setSingleShot(True)
        self._timeoutTimer.setInterval(90_000)
        self._timeoutTimer.timeout.connect(self._onTimeout)

    def exportHtmlToPdf(self, htmlForPdf: str, outputPdfPath: str):
        self._cleanupTemp()
        self._outputPdfPath = outputPdfPath
        self._readyHandled = False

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

        if self._page is None:
            self._page = _HeadlessReportPage(self)
            self._page.reportReady.connect(self._onReportReady)
            self._page.loadFinished.connect(self._onLoadFinished)
            self._page.pdfPrintingFinished.connect(self._onPdfFinished)

        self.progressChanged.emit(30, 'Rendering charts in Chromium for PDF...')
        self._timeoutTimer.start()
        self._page.load(QUrl.fromLocalFile(self._tempHtmlPath))

    def _onLoadFinished(self, ok: bool):
        if not ok:
            self._stopTimers()
            self._cleanupTemp()
            self.finishedExport.emit(False, 'Failed to load HTML report into Chromium engine.')
            return
        if not self._readyHandled:
            self._pollTimer.start()

    def _pollReadyFlag(self):
        if self._page is None or self._readyHandled:
            self._pollTimer.stop()
            return
        self._page.runJavaScript(
            'Boolean(window.__REPORT_READY__)',
            lambda ready: self._onReportReady() if ready else None,
        )

    def _onReportReady(self):
        if self._readyHandled or self._page is None:
            return
        self._readyHandled = True
        self._pollTimer.stop()
        self.progressChanged.emit(75, 'Printing vector PDF (A4 Landscape)...')

        layout = QPageLayout(
            QPageSize(QPageSize.PageSizeId.A4),
            QPageLayout.Orientation.Landscape,
            QMarginsF(8.0, 8.0, 8.0, 8.0),
            QPageLayout.Unit.Millimeter,
        )
        self._page.printToPdf(self._outputPdfPath, layout)

    def _onPdfFinished(self, filePath: str, success: bool):
        self._stopTimers()
        self._cleanupTemp()
        if success:
            self.progressChanged.emit(100, 'PDF exported.')
            self.finishedExport.emit(True, filePath)
        else:
            self.finishedExport.emit(False, f'Chromium failed to write PDF file: {filePath}')

    def _onTimeout(self):
        self._stopTimers()
        if not self._readyHandled and self._page is not None:
            # Fallback: print whatever finished rendering rather than hanging forever
            self._onReportReady()
        else:
            self._cleanupTemp()
            self.finishedExport.emit(False, 'PDF export timed out.')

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
        if self._page is not None:
            self._page.deleteLater()
            self._page = None