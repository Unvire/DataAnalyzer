import os
import re
from typing import Callable

from PySide6.QtCore import QObject, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QMessageBox, QProgressDialog, QWidget

from src.reportBuilder import (
    PivotReportConfig,
    PlotsReportConfig,
    ReportBuilder,
    YieldReportConfig,
)
from src.ui.pdfExporter import PdfReportExporter, ReportGenerationWorker


class ReportCoordinator(QObject):
    statusMessage = Signal(str)

    def __init__(self, parentWidget: QWidget):
        super().__init__(parentWidget)
        self._parentWidget = parentWidget
        self._builder = ReportBuilder()
        self._pdfExporter = PdfReportExporter(self)
        self._worker: ReportGenerationWorker | None = None
        self._progressDialog: QProgressDialog | None = None

        self._lastSaveDir = ''
        self._pendingHtmlPath = ''
        self._pendingPdfPath = ''
        self._openAfterExport = True

        self._pdfExporter.progressChanged.connect(self._onPdfProgress)
        self._pdfExporter.finishedExport.connect(self._onPdfFinished)

    def isBusy(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def runPlotsReport(self, measurements: dict, config: PlotsReportConfig, outputFormat: str, openAfter: bool):
        paths = self._askOutputPaths(config.title, outputFormat)
        if paths is None:
            return
        htmlPath, pdfPath = paths
        needHtml = bool(htmlPath)
        needPdf = bool(pdfPath)

        def _build(progressCallback, cancelCheck):
            return self._builder.buildPlotsReport(
                measurements=measurements,
                config=config,
                includePdfHtml=needPdf,
                includeInteractiveHtml=needHtml,
                progressCallback=progressCallback,
                cancelCheck=cancelCheck,
            )

        self._startPipeline(_build, htmlPath, pdfPath, openAfter)

    def runYieldReport(self, context:dict, config:YieldReportConfig, outputFormat:str, openAfter:bool,
            measurements:dict|None=None):

        paths = self._askOutputPaths(config.title, outputFormat)
        if paths is None:
            return
        htmlPath, pdfPath = paths
        needPdf = bool(pdfPath)

        def _build(progressCallback, cancelCheck):
            return self._builder.buildYieldReport(
                result=context['result'],
                visibleSummaryDf=context['visibleDf'],
                config=config,
                measurements=measurements,
                includePdfHtml=needPdf,
                progressCallback=progressCallback,
                cancelCheck=cancelCheck,
            )

        self._startPipeline(_build, htmlPath, pdfPath, openAfter)

    def runPivotReport(self, context:dict, config:PivotReportConfig, outputFormat:str, openAfter:bool):
        paths = self._askOutputPaths(config.title, outputFormat)
        if paths is None:
            return
        
        htmlPath, pdfPath = paths
        needPdf = bool(pdfPath)

        def _build(progressCallback, cancelCheck):
            return self._builder.buildPivotReport(
                activeMeasurements=context['activeMeasurements'],
                config=config,
                includePdfHtml=needPdf,
                progressCallback=progressCallback,
                cancelCheck=cancelCheck,
            )

        self._startPipeline(_build, htmlPath, pdfPath, openAfter)

    def _askOutputPaths(self, title:str, outputFormat:str) -> tuple[str, str]|None:
        safeName = re.sub(r'[\\/:*?"<>|\s]+', '_', title).strip('_')[:70] or 'report'

        if outputFormat == 'html':
            defaultPath = os.path.join(self._lastSaveDir, f'{safeName}.html') if self._lastSaveDir else f'{safeName}.html'
            filePath, _ = QFileDialog.getSaveFileName(
                self._parentWidget,
                'Save Interactive HTML Report',
                defaultPath,
                'HTML Report (*.html);;All Files (*)',
            )
            if not filePath:
                return None
            if not filePath.lower().endswith('.html'):
                filePath += '.html'
            self._lastSaveDir = os.path.dirname(filePath)
            return filePath, ''

        if outputFormat == 'pdf':
            defaultPath = os.path.join(self._lastSaveDir, f'{safeName}.pdf') if self._lastSaveDir else f'{safeName}.pdf'
            filePath, _ = QFileDialog.getSaveFileName(
                self._parentWidget,
                'Save PDF Report (A4 Landscape)',
                defaultPath,
                'PDF Document (*.pdf);;All Files (*)',
            )
            if not filePath:
                return None
            if not filePath.lower().endswith('.pdf'):
                filePath += '.pdf'
            self._lastSaveDir = os.path.dirname(filePath)
            return '', filePath

        # 'both': ask for base path and generate both .html and .pdf
        defaultPath = os.path.join(self._lastSaveDir, f'{safeName}.html') if self._lastSaveDir else f'{safeName}.html'
        filePath, _ = QFileDialog.getSaveFileName(
            self._parentWidget,
            'Save HTML + PDF Reports (pick base filename)',
            defaultPath,
            'HTML + PDF Report (*.html *.pdf);;All Files (*)',
        )
        if not filePath:
            return None
        basePath, ext = os.path.splitext(filePath)
        if ext.lower() not in ('.html', '.htm', '.pdf'):
            basePath = filePath
        self._lastSaveDir = os.path.dirname(basePath)
        return f'{basePath}.html', f'{basePath}.pdf'

    def _startPipeline(self, buildCallable:Callable, htmlPath:str, pdfPath:str, openAfter:bool):
        if self.isBusy():
            QMessageBox.information(self._parentWidget, 'Report Busy', 'A report is already being generated.')
            return

        self._pendingHtmlPath = htmlPath
        self._pendingPdfPath = pdfPath
        self._openAfterExport = openAfter

        self._progressDialog = QProgressDialog(
            'Preparing report data...',
            'Cancel',
            0,
            100,
            self._parentWidget,
        )
        self._progressDialog.setWindowTitle('Generating Report')
        self._progressDialog.setWindowModality(Qt.WindowModality.WindowModal)
        self._progressDialog.setMinimumDuration(0)
        self._progressDialog.setAutoClose(False)
        self._progressDialog.setAutoReset(False)
        self._progressDialog.setValue(0)
        self._progressDialog.canceled.connect(self._onCancelRequested)
        self._progressDialog.show()

        self._worker = ReportGenerationWorker(
            buildCallable=buildCallable,
            htmlOutputPath=htmlPath,
            parent=self,
        )
        self._worker.progressChanged.connect(self._onBuildProgress)
        self._worker.finishedBuild.connect(self._onBuildFinished)
        self._worker.errorOccurred.connect(self._onBuildError)
        self._worker.start()

    def _onCancelRequested(self):
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()

        self._pdfExporter.cancel()
        self._closeProgress()
        self.statusMessage.emit('Report generation cancelled.')

    def _onBuildProgress(self, pct: int, message: str):
        dialog = self._progressDialog
        if dialog is None:
            return
        
        scaled = int(pct * 0.6) if self._pendingPdfPath else pct
        dialog.setLabelText(message)
        dialog.setValue(min(99, scaled))

    def _onBuildFinished(self):
        if self._worker is None or self._worker.isCancelled():
            self._closeProgress()
            return

        report = self._worker.builtReport
        if report is None:
            self._closeProgress()
            return

        if self._pendingPdfPath:
            if not report.htmlForPdf and not report.pdfBodyHtml:
                self._closeProgress()
                QMessageBox.critical(self._parentWidget, 'PDF Error', 'Missing print-ready HTML payload.')
                return
            
            dialog = self._progressDialog
            if dialog is not None:
                dialog.setLabelText('Rendering charts for PDF export...')
                dialog.setValue(65)
            self._pdfExporter.exportReportToPdf(report, self._pendingPdfPath)
            return

        # HTML-only completed
        self._closeProgress()
        self._finishSuccess(
            f'Saved HTML report: {os.path.basename(self._pendingHtmlPath)} ({report.chartCount} chart(s))',
            openPath=self._pendingHtmlPath,
        )

    def _onBuildError(self, errorMsg: str):
        self._closeProgress()
        self.statusMessage.emit('Report generation failed')
        QMessageBox.critical(self._parentWidget, 'Report Error', f'Could not build report:\n{errorMsg}')

    def _onPdfProgress(self, pct: int, message: str):
        dialog = self._progressDialog
        if dialog is None:
            return
        
        scaled = 60 + int(pct * 0.4)
        dialog.setLabelText(message)
        dialog.setValue(min(99, scaled))

    def _onPdfFinished(self, success:bool, detail:str):
        self._closeProgress()
        if not success:
            self.statusMessage.emit('PDF export failed')
            QMessageBox.critical(self._parentWidget, 'PDF Export Error', detail)
            return

        if self._pendingHtmlPath:
            msg = (
                f'Saved HTML + PDF reports: '
                f'{os.path.basename(self._pendingHtmlPath)} & {os.path.basename(self._pendingPdfPath)}'
            )
        else:
            msg = f'Saved PDF report: {os.path.basename(self._pendingPdfPath)}'

        self._finishSuccess(msg, openPath=self._pendingPdfPath)

    def _finishSuccess(self, message:str, openPath:str):
        self.statusMessage.emit(message)
        if self._openAfterExport and openPath and os.path.exists(openPath):
            QDesktopServices.openUrl(QUrl.fromLocalFile(openPath))

    def _closeProgress(self):
        dialog = self._progressDialog
        if dialog is None:
            return
        
        self._progressDialog = None
        dialog.blockSignals(True)
        try:
            dialog.canceled.disconnect(self._onCancelRequested)
        except (TypeError, RuntimeError):
            pass
        
        dialog.close()
        dialog.deleteLater()

    def cleanup(self):
        if self._worker is not None and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(1500)
        self._pdfExporter.cleanup()
        self._closeProgress()