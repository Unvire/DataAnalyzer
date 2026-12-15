import math
import re

import pandas as pd
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from src.limitSets import LIMIT_SET_PREFIX, LimitSetOption, filterEveryNthSample
from src.measurementEngine import MeasurementEngine
from src.pivotAnalyzer import PivotAnalyzer
from src.processCalculator import ProcessParameterCalculator
from src.reportBuilder import PivotReportConfig, PlotsReportConfig, YieldReportConfig
from src.dataSchemas import collectSortedVariants
from src.ui.uiHelpers import CheckableRangeListWidget, getSelectedVariant, populateVariantCombo


class _ReportOutputSection(QGroupBox):
    """Shared report metadata & output format controls."""

    def __init__(self, defaultTitle:str, parent=None):
        super().__init__('Report details & output', parent)
        form = QFormLayout(self)
        form.setContentsMargins(10, 10, 10, 10)
        form.setSpacing(6)

        self.titleEdit = QLineEdit(defaultTitle)
        self.titleEdit.setPlaceholderText('Report title...')

        self.notesEdit = QPlainTextEdit()
        self.notesEdit.setPlaceholderText('Optional engineer comments / conclusions...')
        self.notesEdit.setFixedHeight(54)

        formatRow = QHBoxLayout()
        formatRow.setSpacing(10)

        self.formatCombo = QComboBox()
        self.formatCombo.addItem('HTML (Interactive)', userData='html')
        self.formatCombo.addItem('PDF (A4 Landscape)', userData='pdf')
        self.formatCombo.addItem('Both HTML + PDF', userData='both')
        self.formatCombo.setCurrentIndex(2)
        self.formatCombo.setCursor(Qt.CursorShape.PointingHandCursor)

        self.openAfterCheck = QCheckBox('Open after export')
        self.openAfterCheck.setChecked(True)

        formatRow.addWidget(self.formatCombo, 1)
        formatRow.addWidget(self.openAfterCheck)

        form.addRow('Title:', self.titleEdit)
        form.addRow('Notes:', self.notesEdit)
        form.addRow('Format:', formatRow)

    def getTitle(self, fallback: str) -> str:
        return self.titleEdit.text().strip() or fallback

    def getNotes(self) -> str:
        return self.notesEdit.toPlainText().strip()

    def getOutputFormat(self) -> str:
        return str(self.formatCombo.currentData() or 'html')

    def shouldOpenAfter(self) -> bool:
        return self.openAfterCheck.isChecked()


class PlotsReportDialog(QDialog):
    """
    Contextual report dialog for the Plots tab:
      - Customer MSA preset (Sequence + Capability + Cp/Cpk/Pp/Ppk)
      - Selected Tests multi-test report
      - Serial Number report (highlighted or isolated + measurements table)
      - In-Limits Only (trimmed stats recalculation)
      - Variant selection + Split by Variant / Per-Variant breakdown
    """

    def __init__(self, measurements:dict[str, pd.DataFrame], currentTestName:str, currentOptions:dict, currentLimitSets:list[LimitSetOption],
            processorType:str='', batchSummaryDf:pd.DataFrame|None=None, parent=None):

        super().__init__(parent)
        self.setWindowTitle('Generate Test Report (Plots)')
        self.resize(860, 660)

        self._measurements = measurements
        self._allTestNames = list(measurements.keys())
        self._allVariants = collectSortedVariants(measurements)
        self._cxcyTests = {
            name for name, df in measurements.items()
            if df is not None and MeasurementEngine.isCxCyDataFrame(df)
        }
        self._currentTestName = currentTestName
        self._currentOptions = currentOptions
        self._currentLimitSets = currentLimitSets
        self._processorType = processorType
        self._batchSummaryDf = batchSummaryDf
        self._checkedTests: set[str] = set(self._allTestNames)
        self._quickMetricsCache: dict[str, tuple[int, float | None]] | None = None

        self._buildUi()
        self._bindEvents()
        self._populateTestList()
        self._syncLimitOptions()
        self._updateVariantControls()
        self._updateSamplingControls()

    def _buildUi(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        presetRow = QHBoxLayout()
        presetRow.setSpacing(6)
        presetRow.addWidget(QLabel('Preset:'))

        self.presetMsaBtn = QPushButton('Customer MSA')
        self.presetMultiBtn = QPushButton('Selected Tests')
        self.presetSnBtn = QPushButton('Serial Number')
        self.presetInLimitsBtn = QPushButton('In-Limits Only')

        for btn in (self.presetMsaBtn, self.presetMultiBtn, self.presetSnBtn, self.presetInLimitsBtn):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            presetRow.addWidget(btn)
        presetRow.addStretch(1)
        root.addLayout(presetRow)

        columns = QHBoxLayout()
        columns.setSpacing(10)

        # Left column: Test selection
        testsGroup = QGroupBox('Tests to include')
        testsLayout = QVBoxLayout(testsGroup)
        testsLayout.setContentsMargins(8, 8, 8, 8)
        testsLayout.setSpacing(6)

        searchRow = QHBoxLayout()
        searchRow.setSpacing(4)
        self.searchEdit = QLineEdit()
        self.searchEdit.setPlaceholderText('Search test name or regex...')
        self.searchEdit.setClearButtonEnabled(True)
        self.regexBtn = QPushButton('Regex')
        self.regexBtn.setCheckable(True)
        self.regexBtn.setCursor(Qt.CursorShape.PointingHandCursor)
        searchRow.addWidget(self.searchEdit, 1)
        searchRow.addWidget(self.regexBtn)

        quickRow1 = QHBoxLayout()
        quickRow1.setSpacing(4)
        self.selCurrentBtn = QPushButton('Current')
        self.selFailingBtn = QPushButton('Failing')
        self.selLowPpkBtn = QPushButton('Ppk < 1.33')
        for btn in (self.selCurrentBtn, self.selFailingBtn, self.selLowPpkBtn):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            quickRow1.addWidget(btn, 1)

        quickRow2 = QHBoxLayout()
        quickRow2.setSpacing(4)
        self.selVisibleBtn = QPushButton('Check visible')
        self.clearSelBtn = QPushButton('Clear')
        for btn in (self.selVisibleBtn, self.clearSelBtn):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            quickRow2.addWidget(btn, 1)

        self.selInfoLabel = QLabel('')
        self.testList = CheckableRangeListWidget()
        self.testList.setAlternatingRowColors(True)

        testsLayout.addLayout(searchRow)
        testsLayout.addLayout(quickRow1)
        testsLayout.addLayout(quickRow2)
        testsLayout.addWidget(self.selInfoLabel)
        testsLayout.addWidget(self.testList, 1)

        # Right column: Charts, Metrics, Variant, SN, Output
        rightCol = QVBoxLayout()
        rightCol.setSpacing(8)

        chartsGroup = QGroupBox('Charts, metrics & filters')
        chartsLayout = QVBoxLayout(chartsGroup)
        chartsLayout.setContentsMargins(10, 8, 10, 8)
        chartsLayout.setSpacing(6)

        checksRow = QHBoxLayout()
        self.seqCheck = QCheckBox('Sequence')
        self.capCheck = QCheckBox('Capability (Histogram)')
        self.boxCheck = QCheckBox('Boxplot')
        self.seqCheck.setChecked(True)
        self.capCheck.setChecked(True)
        checksRow.addWidget(self.seqCheck)
        checksRow.addWidget(self.capCheck)
        checksRow.addWidget(self.boxCheck)
        checksRow.addStretch(1)
        chartsLayout.addLayout(checksRow)

        optsForm = QFormLayout()
        optsForm.setSpacing(6)

        self.metricsCombo = QComboBox()
        self.metricsCombo.addItem('Basic MSA (Yield, Limits, Mean, Sigma, Cp/Cpk/Pp/Ppk)', userData='msa')
        self.metricsCombo.addItem('Full Diagnostics (All StatsPanel indicators)', userData='full')

        self.variantCombo = QComboBox()
        populateVariantCombo(
            self.variantCombo,
            self._allVariants,
            singleTooltipPrefix='Single variant in loaded batch',
            preserveSelection=False,
        )
        initVar = self._currentOptions.get('variant', 'All variants')
        idxVar = self.variantCombo.findData(initVar)
        if idxVar >= 0:
            self.variantCombo.setCurrentIndex(idxVar)

        self.limitsCombo = QComboBox()
        self.orderByCombo = QComboBox()
        self.orderByCombo.addItems(['Date', 'Sites'])
        idxOrder = self.orderByCombo.findText(self._currentOptions.get('orderBy', 'Date'))
        if idxOrder >= 0:
            self.orderByCombo.setCurrentIndex(idxOrder)

        self.logScaleCombo = QComboBox()
        self.logScaleCombo.addItem('Auto (per test)', userData='auto')
        self.logScaleCombo.addItem('Force Linear', userData='off')
        self.logScaleCombo.addItem('Force Log Scale', userData='on')

        for combo in (self.metricsCombo, self.variantCombo, self.limitsCombo, self.orderByCombo, self.logScaleCombo):
            combo.setCursor(Qt.CursorShape.PointingHandCursor)

        self.splitByVariantCheck = QCheckBox('Split multi-variant tests into separate sections')
        self.splitByVariantCheck.setChecked(False)
        self.splitByVariantCheck.setToolTip(
            'Generate dedicated statistics & charts for each product variant instead of combining them.'
        )

        self.variantBreakdownCheck = QCheckBox('Include per-variant metrics table inside multi-variant cards')
        self.variantBreakdownCheck.setChecked(True)

        self.inLimitsCheck = QCheckBox('Only in-limits values (recalculate stats without outliers)')
        self.inLimitsCheck.setChecked(bool(self._currentOptions.get('valuesInLimits', False)))

        samplingRow = QHBoxLayout()
        samplingRow.setSpacing(6)

        initStep = max(1, int(self._currentOptions.get('sampleStep', 1)))
        initOffset = max(1, min(int(self._currentOptions.get('sampleOffset', 1)), initStep))

        self.sampleStepSpin = QSpinBox()
        self.sampleStepSpin.setRange(1, 999)
        self.sampleStepSpin.setSpecialValueText('Off')
        self.sampleStepSpin.setValue(initStep)
        self.sampleStepSpin.setToolTip('Number of cyclic parts to divide measurements into (1 = Off).')

        self.sampleOffsetSpin = QSpinBox()
        self.sampleOffsetSpin.setRange(1, initStep)
        self.sampleOffsetSpin.setPrefix('#')
        self.sampleOffsetSpin.setValue(initOffset)
        self.sampleOffsetSpin.setToolTip('Which cyclic part (1..N) to include in charts.')

        self.stepPerSiteCheck = QCheckBox('Per site')
        self.stepPerSiteCheck.setChecked(bool(self._currentOptions.get('stepPerSite', False)))
        self.stepPerSiteCheck.setToolTip('Count 1..N independently within each Site (active for All sites).')

        samplingRow.addWidget(QLabel('N:'))
        samplingRow.addWidget(self.sampleStepSpin)
        samplingRow.addWidget(QLabel('Part:'))
        samplingRow.addWidget(self.sampleOffsetSpin)
        samplingRow.addWidget(self.stepPerSiteCheck)
        samplingRow.addStretch(1)

        self.splitByPartCheck = QCheckBox('Split into separate report sections per part (1..N)')
        self.splitByPartCheck.setChecked(False)
        self.partBreakdownCheck = QCheckBox('Include per-part metrics table (1..N) inside test cards')
        self.partBreakdownCheck.setChecked(True)

        optsForm.addRow('Metrics:', self.metricsCombo)
        optsForm.addRow('Variant:', self.variantCombo)
        optsForm.addRow('Limits:', self.limitsCombo)
        optsForm.addRow('Sequence sort:', self.orderByCombo)
        optsForm.addRow('Y-axis scale:', self.logScaleCombo)
        chartsLayout.addLayout(optsForm)
        chartsLayout.addWidget(self.splitByVariantCheck)
        chartsLayout.addWidget(self.variantBreakdownCheck)
        chartsLayout.addWidget(self.inLimitsCheck)

        snGroup = QGroupBox('Serial Number tracking (optional)')
        snLayout = QVBoxLayout(snGroup)
        snLayout.setContentsMargins(10, 8, 10, 8)
        snLayout.setSpacing(6)

        self.snEdit = QLineEdit(self._currentOptions.get('snQuery', ''))
        self.snEdit.setPlaceholderText('SN or comma-separated list (e.g. SN1010, SN1055)...')
        self.snEdit.setClearButtonEnabled(True)

        snFlags = QHBoxLayout()
        self.onlySnCheck = QCheckBox('Only matching SN')
        self.onlySnCheck.setChecked(bool(self._currentOptions.get('onlySn', False)))
        self.snTableCheck = QCheckBox('Include SN measurement table')
        self.snTableCheck.setChecked(bool(self._currentOptions.get('snQuery', '')))
        snFlags.addWidget(self.onlySnCheck)
        snFlags.addWidget(self.snTableCheck)
        snFlags.addStretch(1)

        snLayout.addWidget(self.snEdit)
        snLayout.addLayout(snFlags)

        siteTxt = self._currentOptions.get('site', 'All sites')
        dateTxt = self._currentOptions.get('dateRangeLabel', '')
        dateSuffix = f'  |  Time filter: {dateTxt}' if dateTxt else ''
        filterInfo = QLabel(f'Active filters from Plots tab:  Site = {siteTxt}{dateSuffix}')
        filterInfo.setStyleSheet('font-size: 11px;')

        defaultTitle = (
            f'MSA Report — {self._currentTestName}'
            if len(self._allTestNames) == 1 and self._currentTestName
            else f'Test Analysis Report ({len(self._allTestNames)} tests)'
        )
        self.outputSection = _ReportOutputSection(defaultTitle)

        rightCol.addWidget(chartsGroup)
        rightCol.addWidget(snGroup)
        rightCol.addWidget(filterInfo)
        rightCol.addWidget(self.outputSection)
        rightCol.addStretch(1)

        columns.addWidget(testsGroup, 5)
        columns.addLayout(rightCol, 6)
        root.addLayout(columns, 1)

        self.buttonBox = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        okBtn = self.buttonBox.button(QDialogButtonBox.StandardButton.Ok)
        okBtn.setText('Generate Report')
        okBtn.setProperty('accent', True)
        okBtn.setCursor(Qt.CursorShape.PointingHandCursor)
        root.addWidget(self.buttonBox)

    def _bindEvents(self):
        self.presetMsaBtn.clicked.connect(lambda: self._applyPreset('msa'))
        self.presetMultiBtn.clicked.connect(lambda: self._applyPreset('multi'))
        self.presetSnBtn.clicked.connect(lambda: self._applyPreset('sn'))
        self.presetInLimitsBtn.clicked.connect(lambda: self._applyPreset('in_limits'))

        self.searchEdit.textChanged.connect(self._populateTestList)
        self.regexBtn.toggled.connect(self._populateTestList)
        self.testList.itemChanged.connect(self._onTestItemChanged)
        self.testList.rangeCheckApplied.connect(self._syncAllCheckedFromList)

        self.variantCombo.currentIndexChanged.connect(self._onVariantChanged)
        self.splitByVariantCheck.toggled.connect(self._updateVariantControls)

        self.sampleStepSpin.valueChanged.connect(self._onSamplingChanged)
        self.sampleOffsetSpin.valueChanged.connect(self._onSamplingChanged)
        self.stepPerSiteCheck.toggled.connect(self._onSamplingChanged)
        self.splitByPartCheck.toggled.connect(self._updateSamplingControls)

        self.selCurrentBtn.clicked.connect(self._selectCurrentOnly)
        self.selFailingBtn.clicked.connect(self._selectFailingTests)
        self.selLowPpkBtn.clicked.connect(self._selectLowPpkTests)
        self.selVisibleBtn.clicked.connect(self._checkVisibleTests)
        self.clearSelBtn.clicked.connect(self._clearSelection)

        self.buttonBox.accepted.connect(self._onAccept)
        self.buttonBox.rejected.connect(self.reject)

    def _onSamplingChanged(self, *_):
        self._quickMetricsCache = None
        self._updateSamplingControls()

    def _updateSamplingControls(self, *_):
        step = self.sampleStepSpin.value()
        active = step > 1

        self.sampleOffsetSpin.blockSignals(True)
        self.sampleOffsetSpin.setMaximum(max(1, step))
        if self.sampleOffsetSpin.value() > step:
            self.sampleOffsetSpin.setValue(step)
        self.sampleOffsetSpin.blockSignals(False)

        self.splitByPartCheck.setVisible(active)
        self.splitByPartCheck.setEnabled(active)
        if not active and self.splitByPartCheck.isChecked():
            self.splitByPartCheck.blockSignals(True)
            self.splitByPartCheck.setChecked(False)
            self.splitByPartCheck.blockSignals(False)

        isSplit = active and self.splitByPartCheck.isChecked()
        self.sampleOffsetSpin.setEnabled(active and not isSplit)

        isAllSites = self._currentOptions.get('site', 'All sites') == 'All sites'
        self.stepPerSiteCheck.setEnabled(active and isAllSites)

        self.partBreakdownCheck.setVisible(active)
        self.partBreakdownCheck.setEnabled(active and not isSplit)

    def _getSelectedVariant(self) -> str:
        return getSelectedVariant(self.variantCombo)

    def _onVariantChanged(self, *_):
        self._quickMetricsCache = None
        self._updateVariantControls()

    def _updateVariantControls(self, *_):
        hasMultiple = len(self._allVariants) > 1
        isAllSelected = self._getSelectedVariant() == 'All variants'
        canSplit = hasMultiple and isAllSelected

        self.splitByVariantCheck.setVisible(hasMultiple)
        self.splitByVariantCheck.setEnabled(canSplit)
        if not canSplit and self.splitByVariantCheck.isChecked():
            self.splitByVariantCheck.blockSignals(True)
            self.splitByVariantCheck.setChecked(False)
            self.splitByVariantCheck.blockSignals(False)

        canBreakdown = canSplit and not self.splitByVariantCheck.isChecked()
        self.variantBreakdownCheck.setVisible(hasMultiple)
        self.variantBreakdownCheck.setEnabled(canBreakdown)

    def _applyPreset(self, preset: str):
        if preset == 'msa':
            if not self._checkedTests:
                self._checkedTests = set(self._allTestNames)
                self._populateTestList()
                self._syncLimitOptions()
            self.seqCheck.setChecked(True)
            self.capCheck.setChecked(True)
            self.boxCheck.setChecked(False)
            self.metricsCombo.setCurrentIndex(0)
            self.inLimitsCheck.setChecked(False)
            self.onlySnCheck.setChecked(False)
            self.snTableCheck.setChecked(False)
            self.outputSection.titleEdit.setText(
                f'Customer MSA — {self._currentTestName}'
                if len(self._checkedTests) == 1 and self._currentTestName in self._checkedTests
                else 'Customer MSA Report'
            )

        elif preset == 'multi':
            self.seqCheck.setChecked(True)
            self.capCheck.setChecked(True)
            self.boxCheck.setChecked(False)
            self.metricsCombo.setCurrentIndex(1)
            self.outputSection.titleEdit.setText('Selected Tests Analysis Report')
            self.searchEdit.setFocus()

        elif preset == 'sn':
            self.seqCheck.setChecked(True)
            self.capCheck.setChecked(False)
            self.boxCheck.setChecked(False)
            self.metricsCombo.setCurrentIndex(1)
            self.onlySnCheck.setChecked(True)
            self.snTableCheck.setChecked(True)
            self.outputSection.titleEdit.setText('Serial Number Traceability Report')
            self.snEdit.setFocus()

        elif preset == 'in_limits':
            self.seqCheck.setChecked(True)
            self.capCheck.setChecked(True)
            self.boxCheck.setChecked(False)
            self.metricsCombo.setCurrentIndex(0)
            self.inLimitsCheck.setChecked(True)
            self.outputSection.titleEdit.setText(
                f'In-Limits Capability — {self._currentTestName}'
                if self._currentTestName else 'In-Limits Capability Report'
            )

    def _populateTestList(self, *_):
        query = self.searchEdit.text().strip()
        useRegex = self.regexBtn.isChecked()
        compiled = None
        if query and useRegex:
            try:
                compiled = re.compile(query, re.IGNORECASE)
                self.searchEdit.setStyleSheet('')
            except re.error:
                self.searchEdit.setStyleSheet('border: 1px solid #d9534f;')
                return
        else:
            self.searchEdit.setStyleSheet('')

        queryLow = query.lower()
        self.testList.blockSignals(True)
        self.testList.clear()
        for name in self._allTestNames:
            if query:
                if useRegex and compiled is not None:
                    if not compiled.search(name):
                        continue
                elif queryLow not in name.lower():
                    continue
            badge = '[CxCy] ' if name in self._cxcyTests else ''
            item = QListWidgetItem(f'{badge}{name}')
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setToolTip(name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if name in self._checkedTests else Qt.CheckState.Unchecked
            )
            self.testList.addItem(item)
        self.testList.blockSignals(False)
        self._updateSelectionInfo()

    def _onTestItemChanged(self, item:QListWidgetItem):
        name = item.data(Qt.ItemDataRole.UserRole)
        if not name:
            return
        
        if item.checkState() == Qt.CheckState.Checked:
            self._checkedTests.add(name)
        else:
            self._checkedTests.discard(name)
        self._updateSelectionInfo()
        self._syncLimitOptions()

    def _updateSelectionInfo(self):
        self.selInfoLabel.setText(
            f'Selected: {len(self._checkedTests):,} / {len(self._allTestNames):,}'
        )

    def _syncLimitOptions(self):
        prevKey = str(self.limitsCombo.currentData() or self._currentOptions.get('limitsMode', 'All'))
        singleCurrent = (
            len(self._checkedTests) == 1
            and self._currentTestName in self._checkedTests
            and bool(self._currentLimitSets)
        )

        self.limitsCombo.blockSignals(True)
        self.limitsCombo.clear()
        for mode in ('All', 'Newest', 'Oldest'):
            self.limitsCombo.addItem(mode, userData=mode)

        if singleCurrent:
            self.limitsCombo.insertSeparator(self.limitsCombo.count())
            for opt in self._currentLimitSets:
                self.limitsCombo.addItem(opt.label, userData=opt.key)

        idx = self.limitsCombo.findData(prevKey)
        self.limitsCombo.setCurrentIndex(idx if idx >= 0 else 0)
        self.limitsCombo.blockSignals(False)

    def _selectCurrentOnly(self):
        self._checkedTests = {self._currentTestName} if self._currentTestName in self._measurements else set()
        self._populateTestList()
        self._syncLimitOptions()

    def _checkVisibleTests(self):
        self.testList.blockSignals(True)
        for i in range(self.testList.count()):
            item = self.testList.item(i)
            item.setCheckState(Qt.CheckState.Checked)
            name = item.data(Qt.ItemDataRole.UserRole)
            if name:
                self._checkedTests.add(name)
        self.testList.blockSignals(False)
        self._updateSelectionInfo()
        self._syncLimitOptions()

    def _clearSelection(self):
        self._checkedTests.clear()
        self._populateTestList()
        self._syncLimitOptions()

    def _ensureQuickMetrics(self) -> dict[str, tuple[int, float|None]]:
        if self._quickMetricsCache is not None:
            return self._quickMetricsCache

        selectedVar = self._getSelectedVariant()
        sameAsTabVar = selectedVar == self._currentOptions.get('variant', 'All variants')
        step = self.sampleStepSpin.value()
        offset = self.sampleOffsetSpin.value()
        perSite = self.stepPerSiteCheck.isChecked() and (self._currentOptions.get('site', 'All sites') == 'All sites')

        cache: dict[str, tuple[int, float|None]] = {}
        if sameAsTabVar and step <= 1 and self._batchSummaryDf is not None and not self._batchSummaryDf.empty:
            for _, row in self._batchSummaryDf.iterrows():
                tName = str(row['TestName'])
                if tName in self._measurements:
                    fails = int(row['Fails']) if pd.notna(row['Fails']) else 0
                    ppk = float(row['Ppk']) if pd.notna(row['Ppk']) else None
                    cache[tName] = (fails, ppk)
            if cache:
                self._quickMetricsCache = cache
                return cache

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            calc = ProcessParameterCalculator()
            site = self._currentOptions.get('site', 'All sites')
            limits = self._currentOptions.get('limitsMode', 'All')
            if limits.startswith(LIMIT_SET_PREFIX):
                limits = 'All'

            for name, df in self._measurements.items():
                if df is None or df.empty:
                    continue
                sub = df
                if selectedVar != 'All variants' and 'Variant' in sub.columns:
                    sub = sub[sub['Variant'].astype(str) == selectedVar]
                if site != 'All sites' and 'Site' in sub.columns:
                    sub = sub[sub['Site'].astype(str) == site]
                if step > 1 and not self.splitByPartCheck.isChecked():
                    sub = filterEveryNthSample(sub, step=step, offset=offset, perSite=perSite)
                if sub.empty:
                    continue
                m = calc.calculate(sub, limitsMode=limits, includeShapeStats=False)
                cache[name] = (m.failTotal, m.ppk)
        finally:
            QApplication.restoreOverrideCursor()

        self._quickMetricsCache = cache
        return cache

    def _selectFailingTests(self):
        metricsMap = self._ensureQuickMetrics()
        failing = {name for name, (fails, _) in metricsMap.items() if fails > 0}
        if not failing:
            QMessageBox.information(self, 'No Failing Tests', 'No tests with failures found for the active filters.')
            return
        self._checkedTests = failing
        self._populateTestList()
        self._syncLimitOptions()

    def _selectLowPpkTests(self):
        metricsMap = self._ensureQuickMetrics()
        weak = {
            name for name, (_, ppk) in metricsMap.items()
            if ppk is not None and math.isfinite(ppk) and ppk < 1.33
        }
        if not weak:
            QMessageBox.information(self, 'Capability OK', 'No tests with Ppk < 1.33 found for the active filters.')
            return
        self._checkedTests = weak
        self._populateTestList()
        self._syncLimitOptions()

    def _onAccept(self):
        if not self._checkedTests:
            QMessageBox.warning(self, 'No Tests Selected', 'Select at least one test to include in the report.')
            return

        hasScalar = any(t not in self._cxcyTests for t in self._checkedTests)
        if hasScalar and not (self.seqCheck.isChecked() or self.capCheck.isChecked() or self.boxCheck.isChecked()):
            QMessageBox.warning(self, 'No Chart Selected', 'Select at least one chart type for scalar tests.')
            return

        if self.onlySnCheck.isChecked() and not self.snEdit.text().strip():
            QMessageBox.warning(self, 'Missing Serial Number', 'Enter at least one Serial Number or uncheck "Only matching SN".')
            return

        self.accept()

    def getConfig(self) -> PlotsReportConfig:
        orderedSelected = [t for t in self._allTestNames if t in self._checkedTests]
        chartTypes: list[str] = []
        if self.seqCheck.isChecked():
            chartTypes.append('Sequence')
        if self.capCheck.isChecked():
            chartTypes.append('Capability (Histogram)')
        if self.boxCheck.isChecked():
            chartTypes.append('Boxplot')

        return PlotsReportConfig(
            title=self.outputSection.getTitle('Test Analysis Report'),
            notes=self.outputSection.getNotes(),
            selectedTests=orderedSelected,
            chartTypes=chartTypes or ['Sequence'],
            metricsMode=str(self.metricsCombo.currentData() or 'msa'),
            site=self._currentOptions.get('site', 'All sites'),
            variant=self._getSelectedVariant(),
            splitByVariant=self.splitByVariantCheck.isChecked() and self.splitByVariantCheck.isEnabled(),
            includeVariantBreakdown=self.variantBreakdownCheck.isChecked() and self.variantBreakdownCheck.isEnabled(),
            limitsMode=str(self.limitsCombo.currentData() or 'All'),
            orderBy=self.orderByCombo.currentText(),
            logScaleMode=str(self.logScaleCombo.currentData() or 'auto'),
            inLimitsOnly=self.inLimitsCheck.isChecked(),
            snQuery=self.snEdit.text().strip(),
            onlySn=self.onlySnCheck.isChecked(),
            includeSnTable=self.snTableCheck.isChecked(),
            processorType=self._processorType,
            sampleStep=self.sampleStepSpin.value(),
            sampleOffset=self.sampleOffsetSpin.value(),
            stepPerSite=self.stepPerSiteCheck.isChecked() and self.stepPerSiteCheck.isEnabled(),
            splitBySamplePart=self.splitByPartCheck.isChecked() and self.splitByPartCheck.isEnabled(),
            includeSamplePartBreakdown=self.partBreakdownCheck.isChecked() and self.partBreakdownCheck.isEnabled(),
            dateRangeFilter=self._currentOptions.get('dateRangeLabel', ''),
        )

    def getOutputFormat(self) -> str:
        return self.outputSection.getOutputFormat()

    def shouldOpenAfter(self) -> bool:
        return self.outputSection.shouldOpenAfter()

    

    def _syncAllCheckedFromList(self):
        for i in range(self.testList.count()):
            it = self.testList.item(i)
            name = it.data(Qt.ItemDataRole.UserRole)
            if not name:
                continue

            if it.checkState() == Qt.CheckState.Checked:
                self._checkedTests.add(name)
            else:
                self._checkedTests.discard(name)
                
        self._updateSelectionInfo()
        self._syncLimitOptions()


class YieldReportDialog(QDialog):
    """Contextual report dialog for the Yield & Pareto tab."""

    def __init__(self, context:dict, processorType:str='', parent=None):
        super().__init__(parent)
        self.setWindowTitle('Generate Yield & Pareto Report')
        self.resize(520, 480)

        self._context = context
        self._processorType = processorType
        self._buildUi()

    def _buildUi(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        result = self._context['result']
        visibleCount = len(self._context['visibleDf'])
        failingCount = int((result.summaryDf['Fails'] > 0).sum()) if not result.summaryDf.empty else 0
        excludedCount = len(self._context['excludedTests'])
        varDisplay = self._context.get('variantDisplay', self._context['variant'])

        dateTxt = self._context.get('dateRangeLabel', '')
        dateSuffix = f'  |  Time: {dateTxt}' if dateTxt else ''
        summaryLbl = QLabel(
            f'Site: {self._context["site"]}  |  Variant: {varDisplay}  |  '
            f'Active tests: {result.totalTests:,}  |  Excluded: {excludedCount:,}{dateSuffix}'
        )
        summaryLbl.setStyleSheet('font-size: 11px;')
        root.addWidget(summaryLbl)

        chartsGroup = QGroupBox('Charts to include')
        chartsLayout = QVBoxLayout(chartsGroup)
        chartsLayout.setContentsMargins(10, 8, 10, 8)
        chartsLayout.setSpacing(6)

        currentChart = self._context['chartMode']
        self._chartChecks: dict[str, QCheckBox] = {}
        for mode in (
            'Defect Pareto (Fails)',
            'Weakest Capability (Ppk)',
            'Highest Site Delta (%)',
        ):
            cb = QCheckBox(mode)
            cb.setChecked(mode == currentChart)
            self._chartChecks[mode] = cb
            chartsLayout.addWidget(cb)

        optsForm = QFormLayout()
        optsForm.setSpacing(6)

        self.topNCombo = QComboBox()
        self.topNCombo.addItems(['15', '20', '30', '50', 'All'])
        topNVal = self._context['topN']
        self.topNCombo.setCurrentText('All' if topNVal is None else str(topNVal))
        self.topNCombo.setCursor(Qt.CursorShape.PointingHandCursor)

        self.tableScopeCombo = QComboBox()
        self.tableScopeCombo.addItem(f'Currently visible filtered rows ({visibleCount:,})', userData='visible')
        self.tableScopeCombo.addItem(f'Failing tests only ({failingCount:,})', userData='failing')
        self.tableScopeCombo.addItem(f'All active tests ({result.totalTests:,})', userData='all')
        self.tableScopeCombo.addItem('Do not include summary table', userData='none')
        self.tableScopeCombo.setCursor(Qt.CursorShape.PointingHandCursor)

        optsForm.addRow('Pareto Top N:', self.topNCombo)
        optsForm.addRow('Summary table:', self.tableScopeCombo)
        chartsLayout.addLayout(optsForm)
        root.addWidget(chartsGroup)

        self.outputSection = _ReportOutputSection('Yield & Pareto Batch Report')
        root.addWidget(self.outputSection)

        buttonBox = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        okBtn = buttonBox.button(QDialogButtonBox.StandardButton.Ok)
        okBtn.setText('Generate Report')
        okBtn.setProperty('accent', True)
        okBtn.setCursor(Qt.CursorShape.PointingHandCursor)
        buttonBox.accepted.connect(self._onAccept)
        buttonBox.rejected.connect(self.reject)
        root.addWidget(buttonBox)

    def _onAccept(self):
        if not any(cb.isChecked() for cb in self._chartChecks.values()) and self.tableScopeCombo.currentData() == 'none':
            QMessageBox.warning(self, 'Nothing Selected', 'Select at least one chart or summary table.')
            return
        self.accept()

    def getConfig(self) -> YieldReportConfig:
        chartModes = [m for m, cb in self._chartChecks.items() if cb.isChecked()]
        topNText = self.topNCombo.currentText()
        topN = None if topNText == 'All' else int(topNText)

        return YieldReportConfig(
            title=self.outputSection.getTitle('Yield & Pareto Batch Report'),
            notes=self.outputSection.getNotes(),
            chartModes=chartModes,
            topN=topN,
            tableScope=str(self.tableScopeCombo.currentData() or 'visible'),
            site=self._context['site'],
            variant=self._context['variant'],
            limitsMode=self._context['limitsMode'],
            splitMultiLimits=bool(self._context['splitMultiLimits']),
            excludedTests=list(self._context['excludedTests']),
            processorType=self._processorType,
            dateRangeFilter=self._context.get('dateRangeLabel', ''),
        )

    def getOutputFormat(self) -> str:
        return self.outputSection.getOutputFormat()

    def shouldOpenAfter(self) -> bool:
        return self.outputSection.shouldOpenAfter()


class PivotReportDialog(QDialog):
    """Contextual report dialog for the Pivot & Multi-Test tab."""

    def __init__(self, context:dict, processorType:str='', parent=None):
        super().__init__(parent)
        self.setWindowTitle('Generate Pivot & Multi-Test Report')
        self.resize(520, 540)

        self._context = context
        self._processorType = processorType
        self._buildUi()

    def _buildUi(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        nTests = len(self._context['selectedTests'])
        rowMode = self._context['rowMode']
        varDisplay = self._context.get('variantDisplay', self._context['variant'])
        dateTxt = self._context.get('dateRangeLabel', '')
        dateSuffix = f'  |  Time: {dateTxt}' if dateTxt else ''
        infoLbl = QLabel(
            f'Matrix: {rowMode} × {nTests:,} test(s)  |  Variant: {varDisplay}  |  '
            f'Min n: {self._context["minSamples"]}{dateSuffix}'
        )
        infoLbl.setStyleSheet('font-size: 11px;')
        root.addWidget(infoLbl)

        viewsGroup = QGroupBox('Heatmaps & views to include')
        viewsLayout = QVBoxLayout(viewsGroup)
        viewsLayout.setContentsMargins(10, 8, 10, 8)
        viewsLayout.setSpacing(6)

        metricsList = PivotAnalyzer.CXCY_METRICS if self._context['isCxCy'] else PivotAnalyzer.SCALAR_METRICS
        isOverlayActive = 'Overlay' in self._context['viewMode']
        currentMetric = self._context['metric']

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMaximumHeight(165)
        inner = QWidget()
        innerLayout = QVBoxLayout(inner)
        innerLayout.setContentsMargins(4, 4, 4, 4)
        innerLayout.setSpacing(4)

        self._metricChecks: dict[str, QCheckBox] = {}
        for metric in metricsList:
            cb = QCheckBox(f'Heatmap: {metric}')
            cb.setChecked((not isOverlayActive) and (metric == currentMetric))
            self._metricChecks[metric] = cb
            innerLayout.addWidget(cb)
        innerLayout.addStretch(1)
        scroll.setWidget(inner)
        viewsLayout.addWidget(scroll)

        self.overlayCheck = QCheckBox('Include Overlay Comparison chart')
        self.overlayCheck.setChecked(isOverlayActive)
        self.tablesCheck = QCheckBox('Include Pivot data table under each heatmap')
        self.tablesCheck.setChecked(True)

        viewsLayout.addWidget(self.overlayCheck)
        viewsLayout.addWidget(self.tablesCheck)
        root.addWidget(viewsGroup)

        self.outputSection = _ReportOutputSection(f'Pivot Report ({rowMode} × Test)')
        root.addWidget(self.outputSection)

        buttonBox = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        okBtn = buttonBox.button(QDialogButtonBox.StandardButton.Ok)
        okBtn.setText('Generate Report')
        okBtn.setProperty('accent', True)
        okBtn.setCursor(Qt.CursorShape.PointingHandCursor)
        buttonBox.accepted.connect(self._onAccept)
        buttonBox.rejected.connect(self.reject)
        root.addWidget(buttonBox)

    def _onAccept(self):
        if not any(cb.isChecked() for cb in self._metricChecks.values()) and not self.overlayCheck.isChecked():
            QMessageBox.warning(self, 'No View Selected', 'Select at least one heatmap metric or Overlay Comparison.')
            return
        self.accept()

    def getConfig(self) -> PivotReportConfig:
        metrics = [m for m, cb in self._metricChecks.items() if cb.isChecked()]
        return PivotReportConfig(
            title=self.outputSection.getTitle('Pivot & Multi-Test Report'),
            notes=self.outputSection.getNotes(),
            selectedTests=list(self._context['selectedTests']),
            heatmapMetrics=metrics,
            includeOverlay=self.overlayCheck.isChecked(),
            overlayColorBy=self._context['overlayColorBy'],
            includeTables=self.tablesCheck.isChecked(),
            rowMode=self._context['rowMode'],
            variant=self._context['variant'],
            limitsMode=self._context['limitsMode'],
            minSamples=int(self._context['minSamples']),
            splitMultiLimits=bool(self._context['splitMultiLimits']),
            processorType=self._processorType,
            dateRangeFilter=self._context.get('dateRangeLabel', ''),
        )

    def getOutputFormat(self) -> str:
        return self.outputSection.getOutputFormat()

    def shouldOpenAfter(self) -> bool:
        return self.outputSection.shouldOpenAfter()