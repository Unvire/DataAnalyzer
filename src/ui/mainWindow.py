from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLabel, QMainWindow, QMessageBox, QProgressBar, QPushButton, QSplitter, QApplication

from src.measurementEngine import MeasurementEngine
from src.plotGenerator import PlotlyChartGenerator
from src.siFormatter import shouldAutoLogScale
from src.ui.widgets.folderBrowserDialog import FolderBrowserDialog
from src.ui.widgets.sidebarPanel import SidebarPanel
from src.ui.widgets.workspacePanel import WorkspacePanel
from src.ui.workers import LogLoaderWorker
from src.processCalculator import ProcessParameterCalculator
from src.limitSets import (
    LIMIT_SET_PREFIX,
    LimitSetOption,
    extractLimitSets,
    filterByLimitSet,
    filterEveryNthSample,
    filterRowsInLimits,
)
from src.ui.reportCoordinator import ReportCoordinator
from src.ui.widgets.reportDialogs import PivotReportDialog, PlotsReportDialog, YieldReportDialog
from src.ui.themeManager import ThemeManager
from src.ui.uiHelpers import ThemeSwitchOverlay

class DataAnalyzerWindow(QMainWindow):
    def __init__(self, version:str):
        super().__init__()
        self.setWindowTitle(f'Data Analyzer {version}')
        self.resize(1380, 820)

        self.engine = MeasurementEngine()
        self.plotGenerator = PlotlyChartGenerator()
        self.statsCalculator = ProcessParameterCalculator()

        self._loadedProcessorType = ''
        self._selectedProcessorType = ''
        self._isSearchInSubfolders = True
        self._selectedTestName = ''
        self._loaderWorker: LogLoaderWorker | None = None
        self._lastFolderPath = ''
        self._lastLoadWasAppend = False
        self._currentLimitSets: list[LimitSetOption] = []

        self._themeSwitching = False
        self._themeOverlay = ThemeSwitchOverlay(self)

        self.reportCoordinator = ReportCoordinator(self)

        self._buildUi()
        self._bindEvents()

    def _buildUi(self):
        processorNames = list(MeasurementEngine.PROCESSORS_DICT.keys())
        self.sidebar = SidebarPanel(processorNames)
        self.workspace = WorkspacePanel()

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.sidebar)
        self.splitter.addWidget(self.workspace)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([340, 1040])
        self.setCentralWidget(self.splitter)

        self.statusLabel = QLabel('Ready')
        self.progressBar = QProgressBar()
        self.progressBar.setFixedWidth(220)
        self.progressBar.setRange(0, 100)
        self.progressBar.setValue(0)
        self.progressBar.setVisible(False)

        self.abortLoadButton = QPushButton('Abort')
        self.abortLoadButton.setCursor(Qt.CursorShape.PointingHandCursor)
        self.abortLoadButton.setFixedHeight(22)
        self.abortLoadButton.setToolTip('Abort log loading')
        self.abortLoadButton.setVisible(False)

        self.statusBar().addWidget(self.statusLabel, 1)
        self.statusBar().addPermanentWidget(self.progressBar)
        self.statusBar().addPermanentWidget(self.abortLoadButton)

        self.themeToggleButton = QPushButton()
        self.themeToggleButton.setCursor(Qt.CursorShape.PointingHandCursor)
        self.themeToggleButton.setFixedHeight(22)
        self._syncThemeButton(ThemeManager.instance().theme)
        self.statusBar().addPermanentWidget(self.themeToggleButton)

    def _bindEvents(self):
        self.sidebar.processorChanged.connect(self._onProcessorChanged)
        self.sidebar.openFolderRequested.connect(self._onOpenFolder)
        self.sidebar.clearRequested.connect(self._onClear)
        self.sidebar.searchSubfoldersChanged.connect(self._onSearchSubfoldersChanged)
        self.sidebar.testSelected.connect(self._onTestSelected)
        self.workspace.plotOptionsChanged.connect(self._refreshCurrentView)
        self.workspace.dateRangeChanged.connect(self._onGlobalDateRangeChanged)
        self.workspace.statusMessageRequested.connect(self.statusLabel.setText)
        self.workspace.jumpToTestRequested.connect(self._onJumpToTest)

        self.workspace.generatePlotReportRequested.connect(self._onGeneratePlotReport)
        self.workspace.generateYieldReportRequested.connect(self._onGenerateYieldReport)
        self.workspace.generatePivotReportRequested.connect(self._onGeneratePivotReport)
        self.reportCoordinator.statusMessage.connect(self.statusLabel.setText)

        self.themeToggleButton.clicked.connect(self._onToggleThemeClicked)
        ThemeManager.instance().themeChanged.connect(self._syncThemeButton)
        self.abortLoadButton.clicked.connect(self._onAbortLoading)

    def _onProcessorChanged(self, processorName:str):
        self._selectedProcessorType = processorName
        self.engine.setProcessorType(processorName)
        isSameType = self._loadedProcessorType == processorName and bool(self.engine.getMeasurements())
        self.sidebar.setAppendMode(isSameType)

    def _onSearchSubfoldersChanged(self, checked:bool):
        self._isSearchInSubfolders = checked

    def _onOpenFolder(self):
        extensions = self.engine.processorClass.FILE_EXTENSIONS if self.engine.processorClass else []
        dialogTitle = (
            f'Select logs folder — {self._selectedProcessorType}'
            if self._selectedProcessorType
            else 'Select logs folder'
        )

        folderPath = FolderBrowserDialog.getExistingDirectory(
            parent=self,
            title=dialogTitle,
            initialDir=self._lastFolderPath,
            extensions=extensions,
            includeSubfoldersHint=self._isSearchInSubfolders,
        )
        if not folderPath:
            return

        self._lastFolderPath = folderPath
        isAppend = self._loadedProcessorType == self._selectedProcessorType and bool(self.engine.getMeasurements())
        self._startLoadingLogs(folderPath, isAppend)

    def _startLoadingLogs(self, folderPath:str, isAppend:bool):
        self._lastLoadWasAppend = isAppend
        self.sidebar.setBusy(True)
        self.progressBar.setValue(0)
        self.progressBar.setVisible(True)
        self.abortLoadButton.setText('Abort')
        self.abortLoadButton.setEnabled(True)
        self.abortLoadButton.setVisible(True)
        self.statusLabel.setText(f'Processing folder: {folderPath}...')

        self._loaderWorker = LogLoaderWorker(
            engine=self.engine,
            folderPath=folderPath,
            isAppendTests=isAppend,
            isSearchInSubfolders=self._isSearchInSubfolders,
            useMultiprocessing=True,
            parent=self,
        )
        self._loaderWorker.progressChanged.connect(self.progressBar.setValue)
        self._loaderWorker.finishedLoading.connect(self._onLoadingFinished)
        self._loaderWorker.abortedLoading.connect(self._onLoadingAborted)
        self._loaderWorker.errorOccurred.connect(self._onLoadingError)
        self._loaderWorker.start()

    def _onLoadingFinished(self):
        self.progressBar.setValue(100)
        self.progressBar.setVisible(False)
        self.sidebar.setBusy(False)

        self.abortLoadButton.setVisible(False)

        measurements = self.engine.getMeasurements()
        if not measurements:
            self.statusLabel.setText('No matching logs found')
            QMessageBox.warning(self, 'No Data', 'No measurements were found for the selected log format.')
            return

        self._loadedProcessorType = self._selectedProcessorType
        self.sidebar.setAppendMode(True)
        self.sidebar.setDataControlsEnabled(True)

        minTs, maxTs = self.engine.getDateBounds()
        self.workspace.setGlobalDateBounds(minTs, maxTs, resetSelection=not self._lastLoadWasAppend)
        startTs, endTs, _ = self.workspace.getDateRangeFilter()
        filteredBatch = self.engine.getMeasurementsFilteredByDate(startTs, endTs)

        testNames = list(measurements)
        self.sidebar.setTestNames(testNames)
        self._onTestSelected(testNames[0])
        self.workspace.setBatchMeasurements(filteredBatch, resetExcluded=not self._lastLoadWasAppend)

    def _onLoadingError(self, errorMessage:str):
        self.progressBar.setVisible(False)
        self.abortLoadButton.setVisible(False)
        self.sidebar.setBusy(False)
        self.statusLabel.setText('Error while loading logs')
        QMessageBox.critical(self, 'Processing Error', f'An error occurred while reading files:\n{errorMessage}')

    def _onTestSelected(self, testName:str, preferredLimitMode:str=''):
        df = self.engine.getTestDataFrame(testName)
        if df is None:
            return

        self._selectedTestName = testName
        sites = df['Site'].dropna().astype(str).unique().tolist()
        variants = (
            df['Variant'].dropna().astype(str).unique().tolist()
            if 'Variant' in df.columns
            else []
        )
        isCxCy = MeasurementEngine.isCxCyDataFrame(df)

        self.workspace.updateSites(sites)
        self.workspace.updateVariants(variants)
        self.workspace.setPlotControlsEnabled(True, isCxCy=isCxCy)

        startTs, endTs, _ = self.workspace.getDateRangeFilter()
        dateDf = self.engine.filterTestDataFrameByDateRange(testName, df, startTs, endTs)

        selectedVariant = self.workspace.getPlotOptions()['variant']
        variantDf = (
            dateDf[dateDf['Variant'].astype(str) == selectedVariant]
            if (selectedVariant != 'All variants' and 'Variant' in dateDf.columns)
            else dateDf
        )

        self._currentLimitSets = extractLimitSets(variantDf)
        prevMode = self.workspace.getSelectedLimitMode()
        preserveMode = not prevMode.startswith(LIMIT_SET_PREFIX)
        self.workspace.updateLimitSets(self._currentLimitSets, preserveMode=preserveMode)
        if preferredLimitMode:
            self.workspace.selectLimitMode(preferredLimitMode)

        evalDf, _ = filterByLimitSet(variantDf, self.workspace.getSelectedLimitMode(), self._currentLimitSets)
        if not isCxCy and not evalDf.empty and 'Value' in evalDf.columns:
            lsl = float(evalDf['LSL'].iloc[-1]) if 'LSL' in evalDf.columns else None
            usl = float(evalDf['USL'].iloc[-1]) if 'USL' in evalDf.columns else None
            vals = evalDf['Value'].dropna().to_numpy(dtype=float)

            autoLog = shouldAutoLogScale(vals, lsl, usl, ratioThreshold=1000.0)

            self.workspace.logScaleButton.blockSignals(True)
            self.workspace.logScaleButton.setChecked(autoLog)
            self.workspace.logScaleButton.blockSignals(False)

        self._refreshCurrentView()

    def _refreshCurrentView(self):
        if not self._selectedTestName:
            return

        df = self.engine.getTestDataFrame(self._selectedTestName)
        if df is None:
            return

        startTs, endTs, dateRangeLabel = self.workspace.getDateRangeFilter()
        dateDf = self.engine.filterTestDataFrameByDateRange(self._selectedTestName, df, startTs, endTs)

        options = self.workspace.getPlotOptions()
        selectedVariant = options['variant']
        variantDf = (
            dateDf[dateDf['Variant'].astype(str) == selectedVariant]
            if (selectedVariant != 'All variants' and 'Variant' in dateDf.columns)
            else dateDf
        )

        # Keep LimitSets in sync with the currently chosen variant
        newLimitSets = extractLimitSets(variantDf)
        if newLimitSets != self._currentLimitSets:
            self._currentLimitSets = newLimitSets
            self.workspace.updateLimitSets(self._currentLimitSets, preserveMode=True)

        selectedSite = options['site']
        filteredDf = variantDf if selectedSite == 'All sites' else variantDf[variantDf['Site'] == selectedSite]

        selectedLimitMode = self.workspace.getSelectedLimitMode()
        filteredDf, effectiveLimitsMode = filterByLimitSet(
            filteredDf,
            selectedLimitMode,
            self._currentLimitSets,
        )

        sampleStep = options.get('sampleStep', 1)
        sampleOffset = options.get('sampleOffset', 1)
        stepPerSite = options.get('stepPerSite', False) and (selectedSite == 'All sites')
        if sampleStep > 1 and not filteredDf.empty:
            filteredDf = filterEveryNthSample(
                filteredDf,
                step=sampleStep,
                offset=sampleOffset,
                perSite=stepPerSite,
            )

        snQuery = options['snQuery']
        onlySn = options['onlySn']
        highlightSn = ''

        if snQuery:
            snMask = PlotlyChartGenerator.getSerialMatchMask(filteredDf, snQuery)
            matchedCount = int(snMask.sum())
            matchedSites = int(filteredDf[snMask]['Site'].nunique()) if matchedCount > 0 else 0
            self.workspace.setSnMatchInfo(matchedCount, matchedSites, hasQuery=True)

            if onlySn:
                filteredDf = filteredDf[snMask]
            else:
                highlightSn = snQuery
        else:
            self.workspace.setSnMatchInfo(0, 0, hasQuery=False)

        self.workspace.setRawDataFrame(self._selectedTestName, filteredDf)

        valuesInLimits = options['valuesInLimits']
        statsDf = filteredDf
        excludedOutliers = 0
        rawYieldPct: float | None = None

        if valuesInLimits and not filteredDf.empty:
            rawMetrics = self.statsCalculator.calculate(
                filteredDf,
                limitsMode=effectiveLimitsMode,
                includeShapeStats=False,
            )
            rawYieldPct = rawMetrics.yieldPct
            statsDf, _, excludedOutliers = filterRowsInLimits(
                filteredDf,
                limitsMode=effectiveLimitsMode,
                calculator=self.statsCalculator,
            )

        if not statsDf.empty:
            metrics = self.statsCalculator.calculate(statsDf, limitsMode=effectiveLimitsMode)
            statValues, statStatuses, statTooltips = self.statsCalculator.formatForStatsPanel(metrics)
            if valuesInLimits and excludedOutliers > 0:
                rawYieldStr = f'{rawYieldPct:.2f}%' if rawYieldPct is not None else '—'
                trimNote = (
                    f'In-limits mode: {excludedOutliers:,} outlier(s) excluded '
                    f'(raw Yield before trimming: {rawYieldStr}).'
                )
                statTooltips['samples'] = f'{trimNote}\n\n{statTooltips.get("samples", "")}'.strip()
                if 'yield' in statTooltips:
                    statTooltips['yield'] = f'{trimNote}\n\n{statTooltips["yield"]}'
            self.sidebar.statsPanel.setTrimmedMode(valuesInLimits, excludedOutliers)
            self.sidebar.statsPanel.updateStats(statValues, statuses=statStatuses, tooltips=statTooltips)
        else:
            self.sidebar.statsPanel.clear()
            self.sidebar.statsPanel.setTrimmedMode(valuesInLimits, excludedOutliers)

        fig = self.plotGenerator.createPlot(
            df=filteredDf,
            testName=self._selectedTestName,
            plotType=options['plotType'],
            orderBy=options['orderBy'],
            limitsMode=effectiveLimitsMode,
            valuesInLimits=valuesInLimits,
            logScale=options['logScale'],
            highlightSn=highlightSn,
        )
        self.workspace.setFigure(fig)

        totalTests = len(self.engine.getMeasurements())
        varStatus = f', Variant: {selectedVariant}' if selectedVariant != 'All variants' else ''
        stepStatus = (
            f'  |  Part #{sampleOffset}/{sampleStep}{" (per site)" if stepPerSite else ""}'
            if sampleStep > 1 else ''
        )
        snStatus = f'  |  SN: {snQuery} ({"isolated" if onlySn else "highlighted"})' if snQuery else ''
        trimStatus = (
            f'  |  In-limits: {len(statsDf):,}/{len(filteredDf):,}'
            if valuesInLimits and excludedOutliers > 0
            else ''
        )
        dateStatus = f'  |  Time: {dateRangeLabel}' if dateRangeLabel else ''
        self.statusLabel.setText(
            f'Tests: {totalTests:,}  |  Selected: {self._selectedTestName}  |  '
            f'Samples: {len(filteredDf):,} (Site: {selectedSite}{varStatus}){dateStatus}{stepStatus}{trimStatus}{snStatus}'
        )

    def _onClear(self):
        reply = QMessageBox.question(
            self,
            'Clear Data',
            'Are you sure you want to clear all loaded data?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self.engine.clear()
        self._loadedProcessorType = ''
        self._selectedTestName = ''
        self.sidebar.reset()
        self.workspace.clear()
        self.statusLabel.setText('Data cleared')
        self._currentLimitSets = []

    def closeEvent(self, event):
        if self._loaderWorker is not None and self._loaderWorker.isRunning():
            self._loaderWorker.cancel()
            self._loaderWorker.wait(2000)

        self.reportCoordinator.cleanup()
        self.workspace.cleanup()
        super().closeEvent(event)

    def _onJumpToTest(self, testName:str, limitSetKey:str=''):
        if self.sidebar.selectTest(testName):
            self.workspace.resetSiteToAll()
            self.workspace.resetVariantToAll()
            self._onTestSelected(testName, preferredLimitMode=limitSetKey)
            self.workspace.switchToPlotsTab()

    def _onGeneratePlotReport(self):
        if not self.engine.getMeasurements():
            return

        startTs, endTs, dateRangeLabel = self.workspace.getDateRangeFilter()
        measurements = self.engine.getMeasurementsFilteredByDate(startTs, endTs)
        opts = self.workspace.getPlotOptions()
        opts['dateRangeLabel'] = dateRangeLabel

        dialog = PlotsReportDialog(
            measurements=measurements,
            currentTestName=self._selectedTestName,
            currentOptions=opts,
            currentLimitSets=self._currentLimitSets,
            processorType=self._loadedProcessorType,
            batchSummaryDf=self.workspace.yieldParetoTab.getSummaryDataFrame(),
            parent=self,
        )

        if dialog.exec() == PlotsReportDialog.DialogCode.Accepted:
            self.reportCoordinator.runPlotsReport(
                measurements=measurements,
                config=dialog.getConfig(),
                outputFormat=dialog.getOutputFormat(),
                openAfter=dialog.shouldOpenAfter(),
            )

    def _onGenerateYieldReport(self):
        ctx = self.workspace.yieldParetoTab.getReportContext()
        if ctx is None:
            QMessageBox.information(
                self,
                'Yield & Pareto Not Ready',
                'Wait for Yield & Pareto analysis to finish before generating the report.',
            )
            return

        startTs, endTs, dateRangeLabel = self.workspace.getDateRangeFilter()
        measurements = self.engine.getMeasurementsFilteredByDate(startTs, endTs)
        ctx['dateRangeLabel'] = dateRangeLabel

        dialog = YieldReportDialog(context=ctx, processorType=self._loadedProcessorType, parent=self)
        if dialog.exec() == YieldReportDialog.DialogCode.Accepted:
            self.reportCoordinator.runYieldReport(
                context=ctx,
                config=dialog.getConfig(),
                outputFormat=dialog.getOutputFormat(),
                openAfter=dialog.shouldOpenAfter(),
                measurements=measurements,
            )

    def _onGeneratePivotReport(self):
        ctx = self.workspace.pivotTab.getReportContext()
        if ctx is None:
            QMessageBox.information(
                self,
                'No Pivot Selection',
                'Select at least one homogeneous group of tests on the Pivot tab first.',
            )
            return

        _, _, dateRangeLabel = self.workspace.getDateRangeFilter()
        ctx['dateRangeLabel'] = dateRangeLabel

        dialog = PivotReportDialog(context=ctx, processorType=self._loadedProcessorType, parent=self)
        if dialog.exec() == PivotReportDialog.DialogCode.Accepted:
            self.reportCoordinator.runPivotReport(
                context=ctx,
                config=dialog.getConfig(),
                outputFormat=dialog.getOutputFormat(),
                openAfter=dialog.shouldOpenAfter(),
            )

    def _syncThemeButton(self, mode: str):
        if mode == 'light':
            self.themeToggleButton.setText('🌙 Dark')
            self.themeToggleButton.setToolTip('Switch to Dark mode')
        else:
            self.themeToggleButton.setText('☀ Light')
            self.themeToggleButton.setToolTip('Switch to Light mode')

        badColor = ThemeManager.instance().colors().bad
        self.abortLoadButton.setStyleSheet(
            f'QPushButton {{ color: {badColor}; border-color: {badColor}; padding: 1px 10px; font-weight: 600; }}'
        )

    def _onAbortLoading(self):
        if self._loaderWorker is not None and self._loaderWorker.isRunning():
            self._loaderWorker.cancel()
            self.abortLoadButton.setEnabled(False)
            self.abortLoadButton.setText('Aborting...')
            self.statusLabel.setText('Aborting log loading...')

    def _onLoadingAborted(self):
        self.progressBar.setVisible(False)
        self.abortLoadButton.setVisible(False)
        self.sidebar.setBusy(False)
        hasExistingData = bool(self.engine.getMeasurements())
        self.sidebar.setDataControlsEnabled(hasExistingData)
        self.statusLabel.setText('Log loading aborted')

    def _onToggleThemeClicked(self):
        if self._themeSwitching:
            return
        self._themeSwitching = True

        target = 'Light' if ThemeManager.instance().theme == 'dark' else 'Dark'
        self._themeOverlay.showOverlay(f'Switching to {target} theme...')
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()

        QTimer.singleShot(30, self._applyThemeSwitch)

    def _applyThemeSwitch(self):
        try:
            ThemeManager.instance().toggleTheme()
        finally:
            QTimer.singleShot(120, self._finishThemeSwitch)

    def _finishThemeSwitch(self):
        self._themeOverlay.hideOverlay()
        QApplication.restoreOverrideCursor()
        self._themeSwitching = False

    def _onGlobalDateRangeChanged(self):
        if not self.engine.getMeasurements():
            return
        self._refreshCurrentView()
        startTs, endTs, _ = self.workspace.getDateRangeFilter()
        filteredBatch = self.engine.getMeasurementsFilteredByDate(startTs, endTs)
        self.workspace.setBatchMeasurements(filteredBatch, resetExcluded=False)