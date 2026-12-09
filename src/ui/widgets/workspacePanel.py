import os
import re

import pandas as pd
import plotly.graph_objects as go
from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QPushButton, QSpinBox, QTableView, QTabWidget, QVBoxLayout, QWidget,
)

from src.limitSets import LimitSetOption
from src.ui.themeManager import ThemeManager
from src.ui.widgets.dataTableModel import PandasTableModel
from src.ui.widgets.exportActionsBar import ExportActionsBar
from src.ui.widgets.pivotTab import PivotTab
from src.ui.widgets.plotlyView import PlotlyView
from src.ui.widgets.yieldParetoTab import YieldParetoTab
from src.ui.uiHelpers import exportDataFrameToCsv, getSelectedVariant, populateVariantCombo


class WorkspacePanel(QWidget):
    plotOptionsChanged = Signal()
    statusMessageRequested = Signal(str)
    jumpToTestRequested = Signal(str, str)
    generatePlotReportRequested = Signal()
    generateYieldReportRequested = Signal()
    generatePivotReportRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._controlsEnabled = False
        self._isCxCy = False
        self._currentRawTestName = ''
        self._pendingRawData: tuple[str, pd.DataFrame] | None = None
        self._rawDataDirty = False
        self._snMatchState: tuple[int, int, bool] = (0, 0, False)

        self._rawFilterTimer = QTimer(self)
        self._rawFilterTimer.setSingleShot(True)
        self._rawFilterTimer.setInterval(150)
        self._rawFilterTimer.timeout.connect(self._applyRawDataFilter)

        self._snFilterTimer = QTimer(self)
        self._snFilterTimer.setSingleShot(True)
        self._snFilterTimer.setInterval(200)
        self._snFilterTimer.timeout.connect(self._emitOptionsChanged)

        self._buildUi()
        self._bindEvents()
        self.setPlotControlsEnabled(False)

        ThemeManager.instance().themeChanged.connect(self._onThemeChanged)

    def _buildUi(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.tabs = QTabWidget()
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setElideMode(Qt.TextElideMode.ElideNone)
        self._plotsTabIndex = self.tabs.addTab(self._buildPlotsTab(), 'Plots')
        self._yieldTabIndex = self.tabs.addTab(self._buildYieldParetoTab(), 'Yield && Pareto')
        self._pivotTabIndex = self.tabs.addTab(self._buildPivotTab(), 'Pivot && Multi-Test')
        self._rawTabIndex = self.tabs.addTab(self._buildRawDataTab(), 'Raw data')

        layout.addWidget(self.tabs)

    def _buildPlotsTab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        controlsRow = QHBoxLayout()
        controlsRow.setSpacing(8)

        self.plotTypeLabel = QLabel('Plot:')
        self.plotTypeComboBox = QComboBox()
        self.plotTypeComboBox.addItems(['Sequence', 'Capability (Histogram)', 'Boxplot'])
        self.plotTypeComboBox.setProperty('primary', True)
        self.plotTypeComboBox.setMinimumWidth(155)

        self.siteLabel = QLabel('Site:')
        self.siteComboBox = QComboBox()
        self.siteComboBox.addItem('All sites')
        self.siteComboBox.setMinimumWidth(100)

        self.variantLabel = QLabel('Variant:')
        self.variantComboBox = QComboBox()
        self.variantComboBox.addItem('All variants')
        self.variantComboBox.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.variantComboBox.setMinimumContentsLength(8)
        self.variantComboBox.view().setMinimumWidth(180)

        self.orderByLabel = QLabel('Sorting:')
        self.orderByComboBox = QComboBox()
        self.orderByComboBox.addItems(['Date', 'Sites'])

        self.limitsLabel = QLabel('Limits:')
        self.limitsComboBox = QComboBox()
        self.limitsComboBox.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.limitsComboBox.setMinimumContentsLength(8)
        self.limitsComboBox.view().setMinimumWidth(250)
        self.updateLimitSets([])

        for combo in (
            self.plotTypeComboBox,
            self.siteComboBox,
            self.orderByComboBox,
            self.limitsComboBox,
            self.variantComboBox,
        ):
            combo.setCursor(Qt.CursorShape.PointingHandCursor)

        self.valuesInLimitsButton = QPushButton('Only in limits')
        self.valuesInLimitsButton.setCheckable(True)
        self.valuesInLimitsButton.setCursor(Qt.CursorShape.PointingHandCursor)
        self.valuesInLimitsButton.setToolTip(
            'Zoom plot to specification limits and recalculate process statistics without out-of-limits outliers'
        )

        self.logScaleButton = QPushButton('Log scale')
        self.logScaleButton.setCheckable(True)
        self.logScaleButton.setCursor(Qt.CursorShape.PointingHandCursor)

        self.plotsExportBar = ExportActionsBar(
            showCsv=False,
            reportButtonText='Generate report...',
            reportTooltip='Generate MSA / Selected Tests / SN / In-Limits report (HTML / PDF)',
        )

        controlsRow.addWidget(self.plotTypeLabel)
        controlsRow.addWidget(self.plotTypeComboBox)
        controlsRow.addWidget(self.siteLabel)
        controlsRow.addWidget(self.siteComboBox)
        controlsRow.addWidget(self.variantLabel)
        controlsRow.addWidget(self.variantComboBox)
        controlsRow.addWidget(self.orderByLabel)
        controlsRow.addWidget(self.orderByComboBox)
        controlsRow.addWidget(self.limitsLabel)
        controlsRow.addWidget(self.limitsComboBox)
        controlsRow.addWidget(self.valuesInLimitsButton)
        controlsRow.addWidget(self.logScaleButton)
        controlsRow.addStretch(1)
        controlsRow.addWidget(self.plotsExportBar)

        snRow = QHBoxLayout()
        snRow.setSpacing(8)

        self.snFilterLabel = QLabel('Serial Number:')
        self.snFilterEdit = QLineEdit()
        self.snFilterEdit.setPlaceholderText('Track SN / golden unit (partial or comma-separated)...')
        self.snFilterEdit.setToolTip(
            'Highlight all measurements for the given Serial Number(s).\n'
            'Supports partial match and multiple SNs separated by commas.'
        )
        self.snFilterEdit.setClearButtonEnabled(True)

        self.onlySnButton = QPushButton('Only SN')
        self.onlySnButton.setCheckable(True)
        self.onlySnButton.setCursor(Qt.CursorShape.PointingHandCursor)
        self.onlySnButton.setToolTip('Show ONLY measurements matching the entered SN (isolates golden unit)')

        self.snMatchLabel = QLabel('')
        self.snMatchLabel.setProperty('muted', True)

        self.cyclicSplitFrame = QFrame()
        self.cyclicSplitFrame.setObjectName('cyclicSplitFrame')
        cyclicLayout = QHBoxLayout(self.cyclicSplitFrame)
        cyclicLayout.setContentsMargins(8, 2, 8, 2)
        cyclicLayout.setSpacing(6)

        self.sampleStepLabel = QLabel('Split (N):')
        self.sampleStepSpinBox = QSpinBox()
        self.sampleStepSpinBox.setRange(1, 999)
        self.sampleStepSpinBox.setSpecialValueText('Off')
        self.sampleStepSpinBox.setValue(1)
        self.sampleStepSpinBox.setToolTip(
            'Divide chronologically sorted measurements into N cyclic parts (1 = Off).'
        )

        self.sampleOffsetLabel = QLabel('Part:')
        self.sampleOffsetSpinBox = QSpinBox()
        self.sampleOffsetSpinBox.setRange(1, 1)
        self.sampleOffsetSpinBox.setPrefix('#')
        self.sampleOffsetSpinBox.setValue(1)
        self.sampleOffsetSpinBox.setToolTip('Select which cyclic part (1..N) to display.')

        self.stepPerSiteCheckBox = QCheckBox('Per site')
        self.stepPerSiteCheckBox.setToolTip(
            'Count 1..N independently inside each Site (active when Site = All sites).'
        )

        cyclicLayout.addWidget(self.sampleStepLabel)
        cyclicLayout.addWidget(self.sampleStepSpinBox)
        cyclicLayout.addWidget(self.sampleOffsetLabel)
        cyclicLayout.addWidget(self.sampleOffsetSpinBox)
        cyclicLayout.addWidget(self.stepPerSiteCheckBox)

        snRow.addWidget(self.snFilterLabel)
        snRow.addWidget(self.snFilterEdit, 1)
        snRow.addWidget(self.onlySnButton)
        snRow.addWidget(self.snMatchLabel)
        snRow.addSpacing(8)
        snRow.addWidget(self.cyclicSplitFrame)

        self._applyCyclicFrameStyle()

        self.plotView = PlotlyView()

        layout.addLayout(controlsRow)
        layout.addLayout(snRow)
        layout.addWidget(self.plotView, 1)
        return tab

    def _buildYieldParetoTab(self) -> QWidget:
        self.yieldParetoTab = YieldParetoTab()
        return self.yieldParetoTab

    def _buildPivotTab(self) -> QWidget:
        self.pivotTab = PivotTab()
        return self.pivotTab

    def _buildRawDataTab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        controlsRow = QHBoxLayout()
        controlsRow.setSpacing(8)

        self.rawSearchEdit = QLineEdit()
        self.rawSearchEdit.setPlaceholderText(
            'Filter: text/regex, >5.1, 4.9..5.1, 2025/01/01..2025/01/03, site>=2'
        )
        self.rawSearchEdit.setToolTip(
            'Supported filters (combine multiple terms with spaces):\n'
            '• Text / Regex (toggle "Regex"):  ^17025.*70$\n'
            '• Numeric (SI supported):  >5.05, <=33n, 4.9..5.1, val>1.2k, site>=2\n'
            '• Date / Time:  >2025/01/01, 2025/01/01..2025/01/03, >="2025/01/01 10:00"'
        )
        self.rawSearchEdit.setClearButtonEnabled(True)
        self.rawSearchEdit.setEnabled(False)

        self.rawRegexButton = QPushButton('Regex')
        self.rawRegexButton.setCheckable(True)
        self.rawRegexButton.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rawRegexButton.setToolTip('Interpret text tokens as regular expressions (case-insensitive)')
        self.rawRegexButton.setEnabled(False)

        self.rawColumnLabel = QLabel('Column:')
        self.rawColumnComboBox = QComboBox()
        self.rawColumnComboBox.addItem('All columns')
        self.rawColumnComboBox.setMinimumWidth(130)
        self.rawColumnComboBox.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rawColumnComboBox.setEnabled(False)

        self.exportCsvButton = QPushButton('Export CSV')
        self.exportCsvButton.setCursor(Qt.CursorShape.PointingHandCursor)
        self.exportCsvButton.setToolTip('Export currently filtered rows to CSV')
        self.exportCsvButton.setEnabled(False)

        controlsRow.addWidget(self.rawSearchEdit, 1)
        controlsRow.addWidget(self.rawRegexButton)
        controlsRow.addWidget(self.rawColumnLabel)
        controlsRow.addWidget(self.rawColumnComboBox)
        controlsRow.addWidget(self.exportCsvButton)

        self.tableInfoLabel = QLabel('No data loaded')
        self.tableInfoLabel.setProperty('muted', True)

        self.tableModel = PandasTableModel()
        self.tableView = QTableView()
        self.tableView.setModel(self.tableModel)
        self.tableView.setAlternatingRowColors(True)
        self.tableView.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.tableView.setSortingEnabled(True)
        self.tableView.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tableView.verticalHeader().setDefaultSectionSize(24)

        layout.addLayout(controlsRow)
        layout.addWidget(self.tableInfoLabel)
        layout.addWidget(self.tableView, 1)
        return tab

    def _bindEvents(self):
        self.tabs.currentChanged.connect(self._onTabChanged)

        self.plotTypeComboBox.currentTextChanged.connect(self._onPlotTypeChanged)
        self.siteComboBox.currentTextChanged.connect(self._onSiteChanged)
        self.variantComboBox.currentTextChanged.connect(self._emitOptionsChanged)
        self.orderByComboBox.currentTextChanged.connect(self._emitOptionsChanged)
        self.limitsComboBox.currentIndexChanged.connect(self._emitOptionsChanged)
        self.valuesInLimitsButton.toggled.connect(self._emitOptionsChanged)
        self.logScaleButton.toggled.connect(self._emitOptionsChanged)

        self.snFilterEdit.textChanged.connect(lambda _: self._snFilterTimer.start())
        self.snFilterEdit.returnPressed.connect(self._onSnReturnPressed)
        self.onlySnButton.toggled.connect(self._emitOptionsChanged)

        self.sampleStepSpinBox.valueChanged.connect(self._onSampleStepChanged)
        self.sampleOffsetSpinBox.valueChanged.connect(self._emitOptionsChanged)
        self.stepPerSiteCheckBox.toggled.connect(self._emitOptionsChanged)

        self.rawSearchEdit.textChanged.connect(lambda _: self._rawFilterTimer.start())
        self.rawRegexButton.toggled.connect(self._applyRawDataFilter)
        self.rawColumnComboBox.currentIndexChanged.connect(self._applyRawDataFilter)
        self.exportCsvButton.clicked.connect(self._onExportCsvClicked)

        self.yieldParetoTab.testActivated.connect(self.jumpToTestRequested.emit)
        self.yieldParetoTab.statusMessageRequested.connect(self.statusMessageRequested.emit)

        self.pivotTab.testActivated.connect(self.jumpToTestRequested.emit)
        self.pivotTab.statusMessageRequested.connect(self.statusMessageRequested.emit)

        self.plotsExportBar.copyPlotClicked.connect(self._onCopyPlotClicked)
        self.plotsExportBar.generateReportClicked.connect(self.generatePlotReportRequested.emit)
        self.yieldParetoTab.generateReportRequested.connect(self.generateYieldReportRequested.emit)
        self.pivotTab.generateReportRequested.connect(self.generatePivotReportRequested.emit)

    def _onSiteChanged(self, *_):
        self._updateSamplingControlStates()
        self._emitOptionsChanged()

    def _onSampleStepChanged(self, step: int):
        self.sampleOffsetSpinBox.blockSignals(True)
        self.sampleOffsetSpinBox.setMaximum(max(1, step))
        if self.sampleOffsetSpinBox.value() > step:
            self.sampleOffsetSpinBox.setValue(step)
        self.sampleOffsetSpinBox.blockSignals(False)
        self._updateSamplingControlStates()
        self._emitOptionsChanged()

    def _updateSamplingControlStates(self):
        stepActive = self._controlsEnabled and (self.sampleStepSpinBox.value() > 1)
        isAllSites = self.siteComboBox.currentText() == 'All sites'
        self.sampleStepLabel.setEnabled(self._controlsEnabled)
        self.sampleStepSpinBox.setEnabled(self._controlsEnabled)
        self.sampleOffsetLabel.setEnabled(stepActive)
        self.sampleOffsetSpinBox.setEnabled(stepActive)
        self.stepPerSiteCheckBox.setEnabled(stepActive and isAllSites)

    def _applyCyclicFrameStyle(self):
        c = ThemeManager.instance().colors()
        self.cyclicSplitFrame.setStyleSheet(
            f'#cyclicSplitFrame {{'
            f'  background-color: {c.surfaceBg};'
            f'  border: 1px solid {c.border};'
            f'  border-radius: 5px;'
            f'}}'
        )

    def _onThemeChanged(self, *_):
        self._applyCyclicFrameStyle()
        matchedCount, matchedSites, hasQuery = self._snMatchState
        self.setSnMatchInfo(matchedCount, matchedSites, hasQuery)

    def _onTabChanged(self, index: int):
        if index == self._rawTabIndex and self._rawDataDirty:
            self._flushPendingRawData()
        elif index == self._yieldTabIndex:
            self.yieldParetoTab.refreshIfNeeded()
        elif index == self._pivotTabIndex:
            self.pivotTab.refreshIfNeeded()

    def _onPlotTypeChanged(self, *_):
        self._updateControlStates()
        self._emitOptionsChanged()

    def _onSnReturnPressed(self):
        self._snFilterTimer.stop()
        self._emitOptionsChanged()

    def _emitOptionsChanged(self, *_):
        self.plotOptionsChanged.emit()

    def _onCopyPlotClicked(self):
        self.plotsExportBar.runCopyFeedback(
            self.plotView.copyPlotToClipboard,
            lambda: self.plotTypeComboBox.isEnabled(),
        )

    def _applyRawDataFilter(self, *_):
        query = self.rawSearchEdit.text()
        columnIdx = self.rawColumnComboBox.currentIndex() - 1
        regexEnabled = self.rawRegexButton.isChecked()

        self.tableModel.setFilterQuery(query, columnIdx, regexEnabled=regexEnabled)

        if self.tableModel.hasRegexError:
            self.rawSearchEdit.setStyleSheet(f'border: 1px solid {ThemeManager.instance().colors().bad};')
        else:
            self.rawSearchEdit.setStyleSheet('')

        self._updateRawTableInfo()

    def _updateRawTableInfo(self):
        totalRows = self.tableModel.totalRowCount()
        visibleRows = self.tableModel.rowCount()

        if not self._currentRawTestName or totalRows == 0:
            self.tableInfoLabel.setText('No data loaded')
            self.exportCsvButton.setEnabled(False)
            return

        if visibleRows == totalRows:
            self.tableInfoLabel.setText(f'Test: {self._currentRawTestName}  |  Rows: {totalRows:,}')
        else:
            self.tableInfoLabel.setText(
                f'Test: {self._currentRawTestName}  |  Showing: {visibleRows:,} / {totalRows:,} rows'
            )

        self.exportCsvButton.setEnabled(visibleRows > 0)

    def _onExportCsvClicked(self):
        if self._rawDataDirty:
            self._flushPendingRawData()

        exportDf = self.tableModel.getFilteredDataFrame()
        safeName = re.sub(r'[\\/:*?"<>|\s]+', '_', self._currentRawTestName).strip('_') or 'raw_data'
        filePath = exportDataFrameToCsv(
            self,
            exportDf,
            defaultFileName=f'{safeName}.csv',
            dialogTitle='Export filtered rows to CSV',
        )
        if not filePath:
            return

        origText = self.exportCsvButton.text()
        self.exportCsvButton.setText('Exported!')
        self.exportCsvButton.setEnabled(False)
        QTimer.singleShot(1200, lambda: (
            self.exportCsvButton.setText(origText),
            self.exportCsvButton.setEnabled(self.tableModel.rowCount() > 0),
        ))
        self.statusMessageRequested.emit(
            f'Exported {len(exportDf):,} rows to {os.path.basename(filePath)}'
        )

    def _flushPendingRawData(self):
        self._rawDataDirty = False
        if self._pendingRawData is None:
            return

        testName, df = self._pendingRawData
        self._currentRawTestName = testName
        self.tableModel.setDataFrame(df)

        previousColumn = self.rawColumnComboBox.currentText()
        self.rawColumnComboBox.blockSignals(True)
        self.rawColumnComboBox.clear()
        self.rawColumnComboBox.addItem('All columns')
        self.rawColumnComboBox.addItems(self.tableModel.getColumnNames())
        idx = self.rawColumnComboBox.findText(previousColumn)
        self.rawColumnComboBox.setCurrentIndex(idx if idx >= 0 else 0)
        self.rawColumnComboBox.blockSignals(False)

        hasRows = not df.empty
        self.rawSearchEdit.setEnabled(hasRows)
        self.rawRegexButton.setEnabled(hasRows)
        self.rawColumnComboBox.setEnabled(hasRows)

        self._applyRawDataFilter()

    def _updateControlStates(self):
        if not self._controlsEnabled:
            self.plotTypeLabel.setEnabled(False)
            self.plotTypeComboBox.setEnabled(False)
            self.siteLabel.setEnabled(False)
            self.siteComboBox.setEnabled(False)
            self.orderByLabel.setEnabled(False)
            self.orderByComboBox.setEnabled(False)
            self.limitsLabel.setEnabled(False)
            self.limitsComboBox.setEnabled(False)
            self.valuesInLimitsButton.setEnabled(False)
            self.logScaleButton.setEnabled(False)
            self.plotsExportBar.setActionsEnabled(False)
            self.snFilterLabel.setEnabled(False)
            self.snFilterEdit.setEnabled(False)
            self.onlySnButton.setEnabled(False)
            self.variantLabel.setEnabled(False)
            self.variantComboBox.setEnabled(False)
            return

        self.siteLabel.setEnabled(True)
        self.siteComboBox.setEnabled(True)
        self.limitsLabel.setEnabled(True)
        self.limitsComboBox.setEnabled(True)
        self.valuesInLimitsButton.setEnabled(True)
        self.plotsExportBar.setActionsEnabled(True)
        self.snFilterLabel.setEnabled(True)
        self.snFilterEdit.setEnabled(True)
        self.onlySnButton.setEnabled(True)
        self.variantLabel.setEnabled(True)
        self.variantComboBox.setEnabled(True)

        if self._isCxCy:
            self.plotTypeLabel.setEnabled(False)
            self.plotTypeComboBox.setEnabled(False)
            self.orderByLabel.setEnabled(False)
            self.orderByComboBox.setEnabled(False)
            self.logScaleButton.setEnabled(False)
            return

        self.plotTypeLabel.setEnabled(True)
        self.plotTypeComboBox.setEnabled(True)

        currType = self.plotTypeComboBox.currentText().strip().lower()
        if currType == 'sequence':
            self.orderByLabel.setEnabled(True)
            self.orderByComboBox.setEnabled(True)
            self.logScaleButton.setEnabled(True)
        elif currType in ('capability (histogram)', 'capability', 'histogram'):
            self.orderByLabel.setEnabled(False)
            self.orderByComboBox.setEnabled(False)
            self.logScaleButton.setEnabled(False)
        elif currType == 'boxplot':
            self.orderByLabel.setEnabled(False)
            self.orderByComboBox.setEnabled(False)
            self.logScaleButton.setEnabled(True)

    def setSnMatchInfo(self, matchedCount: int, matchedSites: int, hasQuery: bool):
        self._snMatchState = (matchedCount, matchedSites, hasQuery)
        colors = ThemeManager.instance().colors()

        if not hasQuery:
            self.snMatchLabel.setText('')
            self.snMatchLabel.setStyleSheet('')
            return

        if matchedCount == 0:
            self.snMatchLabel.setText('No matching SN')
            self.snMatchLabel.setStyleSheet(f'color: {colors.bad}; font-weight: 600;')
        else:
            siteWord = 'site' if matchedSites == 1 else 'sites'
            matchColor = colors.warn if colors.mode == 'light' else '#ffd600'
            self.snMatchLabel.setText(f'Matched: {matchedCount:,} pts ({matchedSites} {siteWord})')
            self.snMatchLabel.setStyleSheet(f'color: {matchColor}; font-weight: 600;')

    def setFigure(self, fig: go.Figure):
        self.plotView.setFigure(fig)

    def updateSites(self, sites: list[str]):
        current = self.siteComboBox.currentText()
        self.siteComboBox.blockSignals(True)
        self.siteComboBox.clear()
        self.siteComboBox.addItem('All sites')
        if len(sites) > 1:
            self.siteComboBox.addItems(sorted(sites))
        idx = self.siteComboBox.findText(current)
        self.siteComboBox.setCurrentIndex(idx if idx >= 0 else 0)
        self.siteComboBox.blockSignals(False)

    def setRawDataFrame(self, testName: str, df: pd.DataFrame):
        self._pendingRawData = (testName, df)
        self._rawDataDirty = True
        if self.tabs.currentIndex() == self._rawTabIndex:
            self._flushPendingRawData()

    def setPlotControlsEnabled(self, enabled: bool, isCxCy: bool = False):
        self._controlsEnabled = enabled
        self._isCxCy = isCxCy
        self._updateControlStates()

    def getPlotOptions(self) -> dict:
        limitMode = self.getSelectedLimitMode()
        return {
            'site': self.siteComboBox.currentText(),
            'plotType': self.plotTypeComboBox.currentText(),
            'variant': self.getSelectedVariant(),
            'orderBy': self.orderByComboBox.currentText(),
            'limits': limitMode,
            'limitsMode': limitMode,
            'valuesInLimits': self.valuesInLimitsButton.isChecked(),
            'logScale': self.logScaleButton.isChecked(),
            'snQuery': self.snFilterEdit.text().strip(),
            'onlySn': self.onlySnButton.isChecked(),
            'sampleStep': self.sampleStepSpinBox.value(),
            'sampleOffset': self.sampleOffsetSpinBox.value(),
            'stepPerSite': self.stepPerSiteCheckBox.isChecked() and self.stepPerSiteCheckBox.isEnabled(),
        }

    def clear(self):
        self._currentRawTestName = ''
        self._pendingRawData = None
        self._rawDataDirty = False
        self._rawFilterTimer.stop()
        self._snFilterTimer.stop()

        self.snFilterEdit.blockSignals(True)
        self.snFilterEdit.clear()
        self.snFilterEdit.blockSignals(False)

        self.onlySnButton.blockSignals(True)
        self.onlySnButton.setChecked(False)
        self.onlySnButton.blockSignals(False)
        self.setSnMatchInfo(0, 0, hasQuery=False)

        self.sampleStepSpinBox.blockSignals(True)
        self.sampleStepSpinBox.setValue(1)
        self.sampleStepSpinBox.blockSignals(False)

        self.sampleOffsetSpinBox.blockSignals(True)
        self.sampleOffsetSpinBox.setRange(1, 1)
        self.sampleOffsetSpinBox.setValue(1)
        self.sampleOffsetSpinBox.blockSignals(False)

        self.stepPerSiteCheckBox.blockSignals(True)
        self.stepPerSiteCheckBox.setChecked(False)
        self.stepPerSiteCheckBox.blockSignals(False)

        self.rawSearchEdit.blockSignals(True)
        self.rawSearchEdit.clear()
        self.rawSearchEdit.setStyleSheet('')
        self.rawSearchEdit.setEnabled(False)
        self.rawSearchEdit.blockSignals(False)

        self.rawRegexButton.blockSignals(True)
        self.rawRegexButton.setChecked(False)
        self.rawRegexButton.setEnabled(False)
        self.rawRegexButton.blockSignals(False)

        self.rawColumnComboBox.blockSignals(True)
        self.rawColumnComboBox.clear()
        self.rawColumnComboBox.addItem('All columns')
        self.rawColumnComboBox.setEnabled(False)
        self.rawColumnComboBox.blockSignals(False)

        self.tableView.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self.tableModel.clear()
        self.tableInfoLabel.setText('No data loaded')
        self.exportCsvButton.setEnabled(False)

        self.yieldParetoTab.clear()
        self.pivotTab.clear()

        self.updateSites([])
        self.updateVariants([])
        self.setPlotControlsEnabled(False)
        self.plotView.showMessage('Data cleared.')

        self.updateLimitSets([], preserveMode=False)

    def setBatchMeasurements(self, measurements: dict[str, pd.DataFrame], resetExcluded: bool = False):
        currentIdx = self.tabs.currentIndex()
        self.yieldParetoTab.setMeasurements(
            measurements,
            isTabActive=(currentIdx == self._yieldTabIndex),
            resetExcluded=resetExcluded,
        )
        self.pivotTab.setMeasurements(
            measurements,
            isTabActive=(currentIdx == self._pivotTabIndex),
            resetSelection=resetExcluded,
        )

    def switchToPlotsTab(self):
        self.tabs.setCurrentIndex(self._plotsTabIndex)

    def cleanup(self):
        try:
            ThemeManager.instance().themeChanged.disconnect(self._onThemeChanged)
        except (TypeError, RuntimeError):
            pass

        self.plotView.cleanup()
        self.yieldParetoTab.cleanup()
        self.pivotTab.cleanup()

    def resetSiteToAll(self):
        self.siteComboBox.blockSignals(True)
        self.siteComboBox.setCurrentIndex(0)
        self.siteComboBox.blockSignals(False)

    def updateLimitSets(self, limitSets: list[LimitSetOption], preserveMode: bool = True):
        previousKey = self.getSelectedLimitMode() if preserveMode else 'All'

        self.limitsComboBox.blockSignals(True)
        self.limitsComboBox.clear()
        for baseMode in ('All', 'Newest', 'Oldest'):
            self.limitsComboBox.addItem(baseMode, userData=baseMode)

        if limitSets:
            self.limitsComboBox.insertSeparator(self.limitsComboBox.count())
            for opt in limitSets:
                self.limitsComboBox.addItem(opt.label, userData=opt.key)

        targetIdx = self.limitsComboBox.findData(previousKey)
        if targetIdx < 0:
            targetIdx = 0
        self.limitsComboBox.setCurrentIndex(targetIdx)
        self.limitsComboBox.blockSignals(False)

        if limitSets:
            self.limitsComboBox.setToolTip(
                f'Detected {len(limitSets)} distinct limit sets in this test.\n'
                'Pick a specific Limit # to isolate rows recorded with those limits (e.g. LED ON vs OFF).'
            )
        else:
            self.limitsComboBox.setToolTip('Select how specification limits are evaluated.')

    def selectLimitMode(self, limitMode: str):
        if not limitMode:
            return

        idx = self.limitsComboBox.findData(limitMode)
        if idx >= 0:
            self.limitsComboBox.blockSignals(True)
            self.limitsComboBox.setCurrentIndex(idx)
            self.limitsComboBox.blockSignals(False)

    def getSelectedLimitMode(self) -> str:
        data = self.limitsComboBox.currentData()
        return str(data) if data else (self.limitsComboBox.currentText() or 'All')

    def updateVariants(self, variants: list[str]):
        populateVariantCombo(
            self.variantComboBox,
            variants,
            singleTooltipPrefix='Single variant in this test',
            multiTooltip='Filter by product variant.',
        )

    def getSelectedVariant(self) -> str:
        return getSelectedVariant(self.variantComboBox)

    def resetVariantToAll(self):
        self.variantComboBox.blockSignals(True)
        self.variantComboBox.setCurrentIndex(0)
        self.variantComboBox.blockSignals(False)