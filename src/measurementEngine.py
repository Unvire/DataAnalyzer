from multiprocessing import Pool, TimeoutError as MpTimeoutError, cpu_count
import os
from typing import Any, Callable

import pandas as pd

from src.dataProcessorAbstract import AbstractDataProcessor
from src.dataProcessorFwk import FwkDataProcessor
from src.dataProcessorGrugliasco import GrugliascoDataProcessor
from src.dataProcessorSpea import SpeaDataProcessor
from src.dataSchemas import (
    CXCY_COLUMNS,
    DEFAULT_VARIANT,
    SCALAR_COLUMNS,
    collectDateBounds,
    filterDataFrameByDateRange,
    parseTestDateSeries,
)


def _processSingleFileWorker(
    task: tuple[type[AbstractDataProcessor], str, str],
) -> tuple[dict[str, list[dict[str, Any]]], set[str], list[str]]:
    processorClass, fullFilePath, formattedTime = task

    processor: AbstractDataProcessor = processorClass()
    processor.processLogFile(fullFilePath, formattedTime)
    rawRows = processor.getRawRowsByTest()
    return rawRows, processor.getCxCyTests(), list(rawRows.keys())



def _processFileChunkWorker(
    chunk: list[tuple[type[AbstractDataProcessor], str, str]],
) -> list[tuple[dict[str, list[dict[str, Any]]], set[str], list[str]]]:
    
    return [_processSingleFileWorker(task) for task in chunk]


class MeasurementEngine:
    PROCESSORS_DICT: dict[str, type[AbstractDataProcessor]] = {
        'SPEA': SpeaDataProcessor,
        'FWK / Ipses / BEC': FwkDataProcessor,
        'TestStand Grugliasco': GrugliascoDataProcessor,
    }

    def __init__(self, numWorkers: int | None = None):
        self.processorClass: type[AbstractDataProcessor] | None = None
        self.numWorkers = numWorkers or max(1, (cpu_count() or 2) - 1)
        self.measurements: dict[str, pd.DataFrame] = {}
        self._rawRowsByTest: dict[str, list[dict[str, Any]]] = {}
        self._cxcyTests: set[str] = set()
        self._masterSequence: list[str] = []
        self._parsedDatesByTest: dict[str, pd.Series] = {}

    def setProcessorType(self, loaderType: str):
        if loaderType not in self.PROCESSORS_DICT:
            raise ValueError(f'Unknown processor type: {loaderType}')
        self.processorClass = self.PROCESSORS_DICT[loaderType]

    def clear(self):
        self.measurements = {}
        self._rawRowsByTest = {}
        self._cxcyTests = set()
        self._masterSequence = []
        self._parsedDatesByTest = {}

    def getMeasurements(self) -> dict[str, pd.DataFrame]:
        return self.measurements

    def getTestDataFrame(self, testName: str) -> pd.DataFrame | None:
        return self.measurements.get(testName)

    @staticmethod
    def isCxCyDataFrame(df: pd.DataFrame) -> bool:
        return 'CX' in df.columns and 'CY' in df.columns

    def processFolder(
        self,
        folderPath: str,
        isAppendTests: bool = False,
        isSearchInSubfolders: bool = True,
        progressCallback: Callable[[int], None] | None = None,
        useMultiprocessing: bool = True,
        cancelCheck: Callable[[], bool] | None = None,
    ):
        if self.processorClass is None:
            raise RuntimeError('Processor type has not been set')

        def _abortIfRequested():
            if cancelCheck and cancelCheck():
                raise InterruptedError('Log loading aborted by user.')

        _abortIfRequested()

        tempProcessor = self.processorClass()
        validExts = {ext.lower() for ext in tempProcessor.FILE_EXTENSIONS}
        candidateFiles = self._collectFiles(folderPath, isSearchInSubfolders, cancelCheck=cancelCheck)
        tasks: list[tuple[type[AbstractDataProcessor], str, str]] = []

        for idx, filePath in enumerate(candidateFiles):
            if idx % 250 == 0:
                _abortIfRequested()
            fileNameWithExt = os.path.basename(filePath)
            if '.' not in fileNameWithExt:
                continue

            fileNameNoExt, fileExt = fileNameWithExt.rsplit('.', 1)
            if fileExt.lower() not in validExts:
                continue

            formattedTime = tempProcessor.getLogDateTime(fileNameNoExt)
            tasks.append((self.processorClass, filePath, formattedTime))

        _abortIfRequested()

        totalTasks = len(tasks)
        if totalTasks == 0:
            if not isAppendTests:
                self.clear()
            self.buildDataFrames(cancelCheck=cancelCheck)
            if progressCallback:
                progressCallback(100)
            return self.measurements

        # Stage new batch separately so aborting never corrupts previously loaded data
        batchRows: dict[str, list[dict[str, Any]]] = {}
        batchCxCy: set[str] = set()
        batchSequence: list[str] = []
        lastPct = -1

        def _emitProgress(done: int):
            nonlocal lastPct
            if not progressCallback:
                return
            pct = int((done / totalTasks) * 95)
            if pct != lastPct:
                lastPct = pct
                progressCallback(pct)

        if useMultiprocessing and totalTasks > 1:
            numProc = min(self.numWorkers, totalTasks)
            chunkSize = max(1, min(8, totalTasks // (numProc * 4) or 1))
            taskChunks = [tasks[i:i + chunkSize] for i in range(0, totalTasks, chunkSize)]
            with Pool(processes=numProc) as pool:
                asyncResults = [
                    pool.apply_async(_processFileChunkWorker, (chunk,))
                    for chunk in taskChunks
                ]
                completed = 0
                for asyncRes in asyncResults:
                    while True:
                        if cancelCheck and cancelCheck():
                            pool.terminate()
                            pool.join()
                            raise InterruptedError('Log loading aborted by user.')
                        try:
                            chunkResults = asyncRes.get(timeout=0.15)
                            break
                        except MpTimeoutError:
                            continue

                    for rowsByTest, cxcySet, fileOrder in chunkResults:
                        completed += 1
                        batchSequence = self._mergeInto(
                            rowsByTest, cxcySet, fileOrder,
                            batchRows, batchCxCy, batchSequence,
                        )
                    _emitProgress(completed)
        else:
            for idx, task in enumerate(tasks, start=1):
                _abortIfRequested()
                rowsByTest, cxcySet, fileOrder = _processSingleFileWorker(task)
                batchSequence = self._mergeInto(
                    rowsByTest, cxcySet, fileOrder,
                    batchRows, batchCxCy, batchSequence,
                )
                _emitProgress(idx)

        _abortIfRequested()

        # Prepare final merged structures without mutating self until DataFrames succeed
        if isAppendTests:
            mergedRows = {k: list(v) for k, v in self._rawRowsByTest.items()}
            mergedCxCy = set(self._cxcyTests)
            mergedSequence = list(self._masterSequence)
            mergedSequence = self._mergeInto(
                batchRows, batchCxCy, batchSequence,
                mergedRows, mergedCxCy, mergedSequence,
            )
        else:
            mergedRows = batchRows
            mergedCxCy = batchCxCy
            mergedSequence = batchSequence

        built = self._buildDataFramesFromRaw(
            mergedRows,
            mergedCxCy,
            mergedSequence,
            cancelCheck=cancelCheck,
        )

        # Atomic commit
        self._rawRowsByTest = mergedRows
        self._cxcyTests = mergedCxCy
        self._masterSequence = mergedSequence
        self.measurements = built
        self._parsedDatesByTest = {}

        if progressCallback:
            progressCallback(100)
        return self.measurements

    @staticmethod
    def _mergeInto(
        rowsByTest: dict[str, list[dict[str, Any]]],
        cxcySet: set[str],
        fileOrder: list[str],
        targetRows: dict[str, list[dict[str, Any]]],
        targetCxCy: set[str],
        targetSequence: list[str],
    ) -> list[str]:
        targetCxCy.update(cxcySet)

        if len(fileOrder) > len(targetSequence):
            missingFromNew = [t for t in targetSequence if t not in fileOrder]
            targetSequence = list(fileOrder) + missingFromNew
        else:
            existing = set(targetSequence)
            for t in fileOrder:
                if t not in existing:
                    targetSequence.append(t)
                    existing.add(t)

        for testName, rows in rowsByTest.items():
            targetRows.setdefault(testName, []).extend(rows)

        return targetSequence

    @staticmethod
    def _buildDataFramesFromRaw(
        rawRowsByTest: dict[str, list[dict[str, Any]]],
        cxcyTests: set[str],
        masterSequence: list[str],
        cancelCheck: Callable[[], bool] | None = None,
    ) -> dict[str, pd.DataFrame]:
        built: dict[str, pd.DataFrame] = {}
        orderedKeys = masterSequence if masterSequence else list(rawRowsByTest.keys())

        for testName in orderedKeys:
            if cancelCheck and cancelCheck():
                raise InterruptedError('Log loading aborted by user.')
            if testName not in rawRowsByTest:
                continue
            rows = rawRowsByTest[testName]
            if testName in cxcyTests:
                df = pd.DataFrame(rows, columns=CXCY_COLUMNS)
                if not df.empty:
                    df['Site'] = df['Site'].astype(str)
                    df['Variant'] = df['Variant'].fillna(DEFAULT_VARIANT).astype(str)
                    df['CX'] = pd.to_numeric(df['CX'], errors='coerce')
                    df['CY'] = pd.to_numeric(df['CY'], errors='coerce')
                    df['SerialNumber'] = df['SerialNumber'].astype(str)
            else:
                df = pd.DataFrame(rows, columns=SCALAR_COLUMNS)
                if not df.empty:
                    df['Site'] = df['Site'].astype(str)
                    df['Variant'] = df['Variant'].fillna(DEFAULT_VARIANT).astype(str)
                    df['Value'] = pd.to_numeric(df['Value'], errors='coerce')
                    df['LSL'] = pd.to_numeric(df['LSL'], errors='coerce')
                    df['USL'] = pd.to_numeric(df['USL'], errors='coerce')
                    df['SerialNumber'] = df['SerialNumber'].astype(str)
            built[testName] = df

        return built

    def buildDataFrames(self, cancelCheck: Callable[[], bool] | None = None) -> dict[str, pd.DataFrame]:
        self.measurements = self._buildDataFramesFromRaw(
            self._rawRowsByTest,
            self._cxcyTests,
            self._masterSequence,
            cancelCheck=cancelCheck,
        )
        return self.measurements

    @staticmethod
    def _collectFiles(
        folderPath: str,
        isSearchInSubfolders: bool,
        cancelCheck: Callable[[], bool] | None = None,
    ) -> list[str]:
        if not isSearchInSubfolders:
            if cancelCheck and cancelCheck():
                raise InterruptedError('Log loading aborted by user.')
            return [
                os.path.join(folderPath, entry)
                for entry in os.listdir(folderPath)
                if os.path.isfile(os.path.join(folderPath, entry))
            ]

        collected: list[str] = []
        for root, _, files in os.walk(folderPath):
            if cancelCheck and cancelCheck():
                raise InterruptedError('Log loading aborted by user.')
            for fileName in files:
                collected.append(os.path.join(root, fileName))
        return collected

    def _getParsedDatesForTest(self, testName: str) -> pd.Series | None:
        df = self.measurements.get(testName)
        if df is None or df.empty or 'TestDate' not in df.columns:
            return None
        cached = self._parsedDatesByTest.get(testName)
        if cached is None or len(cached) != len(df):
            cached = parseTestDateSeries(df['TestDate'])
            self._parsedDatesByTest[testName] = cached
        return cached

    def getDateBounds(self) -> tuple[pd.Timestamp | None, pd.Timestamp | None]:
        return collectDateBounds(self.measurements)

    def filterTestDataFrameByDateRange(
        self,
        testName: str,
        df: pd.DataFrame,
        startTs: pd.Timestamp | None,
        endTs: pd.Timestamp | None,
    ) -> pd.DataFrame:
        if df is None or df.empty or (startTs is None and endTs is None):
            return df
        return filterDataFrameByDateRange(
            df,
            startTs,
            endTs,
            preparsedDates=self._getParsedDatesForTest(testName),
        )

    def getMeasurementsFilteredByDate(
        self,
        startTs: pd.Timestamp | None,
        endTs: pd.Timestamp | None,
    ) -> dict[str, pd.DataFrame]:
        if not self.measurements or (startTs is None and endTs is None):
            return self.measurements
        return {
            testName: self.filterTestDataFrameByDateRange(testName, df, startTs, endTs)
            for testName, df in self.measurements.items()
        }