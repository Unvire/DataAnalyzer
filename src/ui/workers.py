import threading

from PySide6.QtCore import QThread, Signal

from src.measurementEngine import MeasurementEngine
from src.yieldParetoAnalyzer import BatchSummaryResult, YieldParetoAnalyzer


class LogLoaderWorker(QThread):
    progressChanged = Signal(int)
    finishedLoading = Signal()
    abortedLoading = Signal()
    errorOccurred = Signal(str)

    def __init__(
        self,
        engine: MeasurementEngine,
        folderPath: str,
        isAppendTests: bool,
        isSearchInSubfolders: bool,
        useMultiprocessing: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self.engine = engine
        self.folderPath = folderPath
        self.isAppendTests = isAppendTests
        self.isSearchInSubfolders = isSearchInSubfolders
        self.useMultiprocessing = useMultiprocessing
        self._cancelEvent = threading.Event()

    def cancel(self):
        self._cancelEvent.set()

    def isCancelled(self) -> bool:
        return self._cancelEvent.is_set()

    def run(self):
        try:
            self.engine.processFolder(
                folderPath=self.folderPath,
                isAppendTests=self.isAppendTests,
                isSearchInSubfolders=self.isSearchInSubfolders,
                progressCallback=self.progressChanged.emit,
                useMultiprocessing=self.useMultiprocessing,
                cancelCheck=self.isCancelled,
            )
            if self.isCancelled():
                self.abortedLoading.emit()
                return
            self.finishedLoading.emit()
        except InterruptedError:
            self.abortedLoading.emit()
        except Exception as exc:
            self.errorOccurred.emit(str(exc))


class YieldAnalysisWorker(QThread):
    finishedAnalysis = Signal(int)
    errorOccurred = Signal(str)

    def __init__(
        self,
        analyzer: YieldParetoAnalyzer,
        measurements: dict,
        site: str,
        limitsMode: str,
        requestId: int,
        splitMultiLimits: bool = False,
        variant: str = 'All variants',
        parent=None,
    ):
        super().__init__(parent)
        self.analyzer = analyzer
        self.measurements = measurements
        self.site = site
        self.limitsMode = limitsMode
        self.requestId = requestId
        self.splitMultiLimits = splitMultiLimits
        self.variant = variant
        self.result: BatchSummaryResult | None = None

    def run(self):
        try:
            self.result = self.analyzer.analyze(
                measurements=self.measurements,
                site=self.site,
                limitsMode=self.limitsMode,
                splitMultiLimits=self.splitMultiLimits,
                variant=self.variant,
            )
            self.finishedAnalysis.emit(self.requestId)
        except Exception as exc:
            self.errorOccurred.emit(str(exc))