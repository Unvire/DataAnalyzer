from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
import html
import json
import math
import os
from typing import Any, Callable

import numpy as np
import pandas as pd
from plotly.offline import get_plotlyjs
from plotly.utils import PlotlyJSONEncoder

from src.limitSets import (
    LIMIT_SET_PREFIX,
    extractLimitSets,
    filterByLimitSet,
    filterEveryNthSample,
    filterRowsInLimits,
    splitBySamplePart,
)
from src.measurementEngine import MeasurementEngine
from src.pivotAnalyzer import PivotAnalyzer, PivotMatrixResult
from src.plotGenerator import PlotlyChartGenerator
from src.processCalculator import ProcessParameterCalculator
from src.reportTheme import prepareFigureForReport, syncFigureHeight
from src.siFormatter import formatSiValue, getSiScale, shouldAutoLogScale
from src.yieldParetoAnalyzer import BatchSummaryResult, YieldParetoAnalyzer
from src.dataSchemas import collectSortedVariants, naturalSortKey


_PLOTLY_JS_CACHE: str | None = None

STATUS_LABELS: dict[str, str] = {
    'samples': 'Samples',
    'yield': 'Yield',
    'failLow': 'Fail Low',
    'failHigh': 'Fail High',
    'dpmo': 'DPMO',
    'lsl': 'LSL',
    'usl': 'USL',
    'mean': 'Mean',
    'median': 'Median',
    'sigma': 'Sigma (Overall)',
    'sigmaWithin': 'Sigma (Within)',
    'cp': 'Cp',
    'cpk': 'Cpk',
    'pp': 'Pp',
    'ppk': 'Ppk',
    'ppkNp': 'Ppk (NP)',
    'tolUtil': 'Tol. Util.',
    'centering': 'Centering',
    'siteDelta': 'Site Δ',
    'skewness': 'Skewness',
    'kurtosis': 'Kurtosis',
    'cxMean': 'CX Mean',
    'cyMean': 'CY Mean',
    'cxSigma': 'CX Sigma',
    'cySigma': 'CY Sigma',
}


def getCachedPlotlyJs() -> str:
    global _PLOTLY_JS_CACHE
    if _PLOTLY_JS_CACHE is None:
        _PLOTLY_JS_CACHE = get_plotlyjs()
    return _PLOTLY_JS_CACHE


@dataclass
class PlotsReportConfig:
    title: str = 'Test Analysis Report'
    notes: str = ''
    selectedTests: list[str] = field(default_factory=list)
    chartTypes: list[str] = field(default_factory=lambda: ['Sequence', 'Capability (Histogram)'])
    metricsMode: str = 'msa'  # 'msa' | 'full'
    site: str = 'All sites'
    variant: str = 'All variants'
    splitByVariant: bool = False
    includeVariantBreakdown: bool = True
    limitsMode: str = 'All'
    orderBy: str = 'Date'
    logScaleMode: str = 'auto'  # 'auto' | 'on' | 'off'
    inLimitsOnly: bool = False
    snQuery: str = ''
    onlySn: bool = False
    includeSnTable: bool = False
    maxSnTableRows: int = 250
    maxPointsPerTrace: int = 1800
    processorType: str = ''
    sampleStep: int = 1
    sampleOffset: int = 1
    stepPerSite: bool = False
    splitBySamplePart: bool = False
    includeSamplePartBreakdown: bool = False
    dateRangeFilter: str = ''


@dataclass
class YieldReportConfig:
    title: str = 'Yield & Pareto Report'
    notes: str = ''
    chartModes: list[str] = field(default_factory=lambda: ['Defect Pareto (Fails)'])
    topN: int | None = 20
    tableScope: str = 'visible'  # 'visible' | 'failing' | 'all' | 'none'
    site: str = 'All sites'
    variant: str = 'All variants'
    limitsMode: str = 'All'
    splitMultiLimits: bool = False
    excludedTests: list[str] = field(default_factory=list)
    processorType: str = ''
    dateRangeFilter: str = ''


@dataclass
class PivotReportConfig:
    title: str = 'Pivot & Multi-Test Report'
    notes: str = ''
    selectedTests: list[str] = field(default_factory=list)
    heatmapMetrics: list[str] = field(default_factory=list)
    includeOverlay: bool = False
    overlayColorBy: str = 'Test (Position)'
    includeTables: bool = True
    rowMode: str = 'Site'
    variant: str = 'All variants'
    limitsMode: str = 'All'
    minSamples: int = 1
    splitMultiLimits: bool = True
    processorType: str = ''
    dateRangeFilter: str = ''


@dataclass
class BuiltReport:
    htmlInteractive: str
    htmlForPdf: str | None = None
    chartCount: int = 0
    sectionCount: int = 0
    pdfTitle: str = ''
    pdfBodyHtml: str | None = None
    pdfChartSpecs: dict[str, dict[str, Any]] | None = None


def _esc(text:Any) -> str:
    return html.escape('' if text is None else str(text))


def _formatFloat(val:float|None, fmt:str='.2f', suffix:str='') -> str:
    if val is None or not math.isfinite(val):
        return '—'
    return f'{val:{fmt}}{suffix}'


def _statusCssClass(status: str | None) -> str:
    s = (status or '').strip().lower()
    if s in ('ok', 'good', 'pass', 'green'):
        return 'st-ok'
    if s in ('warn', 'warning', 'amber', 'orange'):
        return 'st-warn'
    if s in ('bad', 'fail', 'error', 'red'):
        return 'st-bad'
    if s == 'blue':
        return 'st-blue'
    return ''


def _capabilityStatus(val: float | None) -> str:
    if val is None or not math.isfinite(val):
        return ''
    return _statusCssClass(ProcessParameterCalculator.gradeCapability(val))


def _yieldStatus(val:float|None) -> str:
    if val is None or not math.isfinite(val):
        return ''
    return _statusCssClass(ProcessParameterCalculator.gradeYield(val))


def _siteDeltaStatus(val: float | None) -> str:
    if val is None or not math.isfinite(val):
        return ''
    return _statusCssClass(ProcessParameterCalculator.gradeSiteDelta(val))


def _formatVariantDisplay(selectedVariant:str, detectedVariants:list[str]) -> str:
    if selectedVariant and selectedVariant != 'All variants':
        return selectedVariant
    
    if not detectedVariants:
        return '—'
    
    if len(detectedVariants) == 1:
        return detectedVariants[0]
    
    if len(detectedVariants) <= 4:
        return f'All ({", ".join(detectedVariants)})'
    
    return f'All ({len(detectedVariants)} variants)'


def _dateRangeFromMeasurements(measurements:dict[str, pd.DataFrame], testNames:list[str]) -> str:
    minDate: str | None = None
    maxDate: str | None = None
    for name in testNames:
        df = measurements.get(name)
        if df is None or df.empty or 'TestDate' not in df.columns:
            continue

        col = df['TestDate'].dropna().astype(str)
        if col.empty:
            continue

        lo = col.min()
        hi = col.max()
        if minDate is None or lo < minDate:
            minDate = lo
        if maxDate is None or hi > maxDate:
            maxDate = hi
    if minDate and maxDate:
        return minDate if minDate == maxDate else f'{minDate} — {maxDate}'
    
    return '—'


class ReportBuilder:
    def __init__(self, maxWorkers:int|None=None):
        cpu = os.cpu_count() or 2
        self._maxWorkers = maxWorkers or max(1, min(6, cpu - 1))


    # ------------------------------------------------------------------
    # 1. Plots Report (Customer MSA / Selected Tests / SN / In-Limits)
    # ------------------------------------------------------------------
    def buildPlotsReport(
        self,
        measurements: dict[str, pd.DataFrame],
        config: PlotsReportConfig,
        includePdfHtml: bool = False,
        includeInteractiveHtml: bool = True,
        pdfPlotlySrc: str = 'plotly.min.js',
        progressCallback: Callable[[int, str], None] | None = None,
        cancelCheck: Callable[[], bool] | None = None,
    ) -> BuiltReport:
        validTests = [t for t in config.selectedTests if t in measurements and measurements[t] is not None]
        if not validTests:
            raise ValueError('No valid tests selected for report generation.')

        buildInteractive = includeInteractiveHtml or (not includePdfHtml)
        detectedVariants = collectSortedVariants(measurements, validTests)

        # Build work items — optionally splitting by variant and/or cyclic sample part (1..N)
        baseJobs: list[tuple[str, str | None, str]] = []
        for testName in validTests:
            df = measurements[testName]
            if (
                config.splitByVariant
                and config.variant == 'All variants'
                and 'Variant' in df.columns
                and not df.empty
            ):
                testVars = sorted(df['Variant'].dropna().astype(str).unique().tolist(), key=naturalSortKey)
                if len(testVars) > 1:
                    for varName in testVars:
                        baseJobs.append((testName, varName, f'{testName} [{varName}]'))
                    continue
            baseJobs.append((testName, None, testName))

        cardJobs: list[tuple[int, str, str | None, int | None, str]] = []
        cardIdx = 0
        for testName, varOverride, baseTitle in baseJobs:
            if config.sampleStep > 1 and config.splitBySamplePart:
                for partNum in range(1, config.sampleStep + 1):
                    cardJobs.append((
                        cardIdx,
                        testName,
                        varOverride,
                        partNum,
                        f'{baseTitle} [Part {partNum}/{config.sampleStep}]',
                    ))
                    cardIdx += 1
            else:
                cardJobs.append((cardIdx, testName, varOverride, None, baseTitle))
                cardIdx += 1

        total = len(cardJobs)
        estPdfCharts = total * max(1, len(config.chartTypes))
        if estPdfCharts > 300:
            pdfMaxPoints = min(config.maxPointsPerTrace, 250)
        elif estPdfCharts > 80:
            pdfMaxPoints = min(config.maxPointsPerTrace, 400)
        else:
            pdfMaxPoints = config.maxPointsPerTrace

        if progressCallback:
            progressCallback(2, f'Preparing {total} report section(s)...')

        cardResults: list[tuple[str, list[tuple[str, dict[str, Any]]], list[tuple[str, dict[str, Any]]]]] = []

        def _workerTask(job: tuple[int, str, str | None, int | None, str]):
            idx, testName, varOverride, partOverride, displayTitle = job
            if cancelCheck and cancelCheck():
                return None

            return self._buildSingleTestCard(
                testIndex=idx,
                displayTitle=displayTitle,
                rawDf=measurements[testName],
                config=config,
                variantOverride=varOverride,
                partOverride=partOverride,
                buildInteractiveSpecs=buildInteractive,
                buildPdfSpecs=includePdfHtml,
                pdfMaxPoints=pdfMaxPoints,
            )

        if total >= 3 and self._maxWorkers > 1:
            with ThreadPoolExecutor(max_workers=min(self._maxWorkers, total)) as executor:
                for done, item in enumerate(executor.map(_workerTask, cardJobs), start=1):
                    if cancelCheck and cancelCheck():
                        raise InterruptedError('Report generation cancelled.')
                    if item is not None:
                        cardResults.append(item)
                    if progressCallback:
                        pct = 5 + int((done / total) * 85)
                        progressCallback(pct, f'Processed {done}/{total}: {cardJobs[done - 1][4]}')
        else:
            for done, job in enumerate(cardJobs, start=1):
                if cancelCheck and cancelCheck():
                    raise InterruptedError('Report generation cancelled.')
                item = _workerTask(job)
                if item is not None:
                    cardResults.append(item)
                if progressCallback:
                    pct = 5 + int((done / total) * 85)
                    progressCallback(pct, f'Processed {done}/{total}: {job[4]}')

        if progressCallback:
            progressCallback(92, 'Assembling report HTML...')

        bodyParts: list[str] = []
        interactiveSpecs: dict[str, dict[str, Any]] = {}
        pdfSpecs: dict[str, dict[str, Any]] = {}

        modeLabel = 'Customer MSA' if config.metricsMode == 'msa' else 'Full Diagnostics'
        if config.inLimitsOnly:
            modeLabel += ' (In-Limits Only)'
        if config.splitByVariant and config.variant == 'All variants' and len(detectedVariants) > 1:
            modeLabel += ' • Split by Variant'
        if config.snQuery:
            snMode = 'Isolated SN' if config.onlySn else 'Highlighted SN'
            modeLabel += f' • {snMode}: {config.snQuery}'

        variantDisplay = _formatVariantDisplay(config.variant, detectedVariants)
        metaItems = [
            ('Mode', modeLabel),
            ('Tests included', f'{len(validTests):,}' + (f' ({total:,} sections)' if total != len(validTests) else '')),
            ('Site', config.site),
            ('Variant', variantDisplay),
            ('Limits mode', self._readableLimitMode(config.limitsMode, measurements, validTests)),
            (
                'Date range',
                f'{config.dateRangeFilter} (filtered)'
                if config.dateRangeFilter
                else _dateRangeFromMeasurements(measurements, validTests),
            ),
        ]
        if config.sampleStep > 1:
            perSiteTag = ' (per site)' if config.stepPerSite and config.site == 'All sites' else ''
            if config.splitBySamplePart:
                samplingText = f'Split into {config.sampleStep} cyclic parts (1..{config.sampleStep}){perSiteTag}'
            else:
                partNum = max(1, min(config.sampleOffset, config.sampleStep))
                samplingText = f'Cyclic split: Part {partNum}/{config.sampleStep}{perSiteTag}'
            metaItems.append(('Sampling', samplingText))
        if config.processorType:
            metaItems.insert(0, ('Log format', config.processorType))

        bodyParts.append(self._renderHeader(config.title, metaItems, config.notes))

        if len(cardJobs) > 1:
            tocLinks = [
                f'<a href="#test-{idx}" class="toc-chip">{idx + 1}. {_esc(dispTitle)}</a>'
                for idx, _, _, _, dispTitle in cardJobs
            ]
            bodyParts.append(
                '<section class="toc-box no-print">'
                '<div class="toc-title">Jump to section</div>'
                f'<div class="toc-list">{"".join(tocLinks)}</div>'
                '</section>'
            )

        sectionCount = len(cardResults)
        for cardHtml, interCharts, pCharts in cardResults:
            bodyParts.append(cardHtml)
            for cid, spec in interCharts:
                interactiveSpecs[cid] = spec
            for cid, spec in pCharts:
                pdfSpecs[cid] = spec
        cardResults.clear()

        chartCount = len(interactiveSpecs) if buildInteractive else len(pdfSpecs)
        bodyHtml = '\n'.join(bodyParts)
        bodyParts.clear()

        htmlInteractive = ''
        if buildInteractive:
            htmlInteractive = self._wrapDocument(
                title=config.title,
                bodyHtml=bodyHtml,
                chartSpecs=interactiveSpecs,
                renderMode='lazy',
                embedPlotlyJs=True,
            )
        interactiveSpecs.clear()

        htmlForPdf = None
        if includePdfHtml and len(pdfSpecs) <= 40:
            htmlForPdf = self._wrapDocument(
                title=config.title,
                bodyHtml=bodyHtml,
                chartSpecs=pdfSpecs,
                renderMode='eager',
                embedPlotlyJs=False,
                plotlyScriptSrc=pdfPlotlySrc,
            )

        if progressCallback:
            progressCallback(100, 'Report assembled.')

        return BuiltReport(
            htmlInteractive=htmlInteractive,
            htmlForPdf=htmlForPdf,
            chartCount=chartCount,
            sectionCount=sectionCount,
            pdfTitle=config.title,
            pdfBodyHtml=bodyHtml if includePdfHtml else None,
            pdfChartSpecs=pdfSpecs if includePdfHtml else None,
        )

    def _buildSingleTestCard(
        self,
        testIndex: int,
        displayTitle: str,
        rawDf: pd.DataFrame,
        config: PlotsReportConfig,
        variantOverride: str | None = None,
        partOverride: int | None = None,
        buildInteractiveSpecs: bool = True,
        buildPdfSpecs: bool = False,
        pdfMaxPoints: int | None = None,
    ) -> tuple[str, list[tuple[str, dict[str, Any]]], list[tuple[str, dict[str, Any]]]]:
        calculator = ProcessParameterCalculator()
        plotGen = PlotlyChartGenerator()

        df = rawDf
        activeVariantFilter = variantOverride if variantOverride is not None else config.variant
        if activeVariantFilter != 'All variants' and 'Variant' in df.columns:
            df = df[df['Variant'].astype(str) == activeVariantFilter]

        if config.site != 'All sites' and 'Site' in df.columns:
            df = df[df['Site'].astype(str) == config.site]

        limitSets = extractLimitSets(df)
        effectiveLimitsMode = config.limitsMode
        selectedLimitLabel = ''
        if config.limitsMode.startswith(LIMIT_SET_PREFIX):
            matchedOpt = next((o for o in limitSets if o.key == config.limitsMode), None)
            if matchedOpt is not None:
                selectedLimitLabel = matchedOpt.label
                df, effectiveLimitsMode = filterByLimitSet(df, config.limitsMode, limitSets)
            else:
                effectiveLimitsMode = 'All'

        activePart: int | None = None
        partBreakdownHtml = ''
        if config.sampleStep > 1 and not df.empty:
            usePerSite = config.stepPerSite and config.site == 'All sites'
            activePart = partOverride if partOverride is not None else max(1, min(config.sampleOffset, config.sampleStep))

            if config.includeSamplePartBreakdown and partOverride is None:
                partBreakdownHtml = self._renderPerPartMetricsTable(
                    baseDf=df,
                    step=config.sampleStep,
                    perSite=usePerSite,
                    activePart=activePart,
                    limitsMode=effectiveLimitsMode,
                    inLimitsOnly=config.inLimitsOnly,
                    calculator=calculator,
                )

            df = filterEveryNthSample(df, step=config.sampleStep, offset=activePart, perSite=usePerSite)

        highlightSn = ''
        snNote = ''
        if config.snQuery and not df.empty:
            snMask = PlotlyChartGenerator.getSerialMatchMask(df, config.snQuery)
            matchedCnt = int(snMask.sum())
            if config.onlySn:
                df = df[snMask]
                snNote = f'Isolated SN "{config.snQuery}": {matchedCnt:,} rows'
            else:
                highlightSn = config.snQuery
                snNote = f'Highlighted SN "{config.snQuery}": {matchedCnt:,} pts'

        inLimitsBanner = ''
        evalDf = df
        if config.inLimitsOnly and not df.empty:
            rawMetrics = calculator.calculate(df, limitsMode=effectiveLimitsMode, includeShapeStats=False)
            evalDf, totalBefore, excludedOutliers = filterRowsInLimits(
                df, limitsMode=effectiveLimitsMode, calculator=calculator
            )

            rawYieldStr = _formatFloat(rawMetrics.yieldPct, '.2f', '%')
            inLimitsBanner = (
                f'<div class="banner banner-info">'
                f'<strong>In-Limits Evaluation:</strong> statistics recalculated on '
                f'<strong>{len(evalDf):,} / {totalBefore:,}</strong> in-limits measurements '
                f'({excludedOutliers:,} outlier(s) excluded; raw Yield before trimming: <strong>{rawYieldStr}</strong>).'
                f'</div>'
            )

        isCxCy = MeasurementEngine.isCxCyDataFrame(evalDf)

        if evalDf.empty:
            emptyHtml = (
                f'<section id="test-{testIndex}" class="test-card">'
                f'<div class="card-header"><h2>{testIndex + 1}. {_esc(displayTitle)}</h2></div>'
                f'<div class="banner banner-warn">No measurements match the selected filters.</div>'
                f'</section>'
            )
            return emptyHtml, [], []

        metrics = calculator.calculate(evalDf, limitsMode=effectiveLimitsMode)
        metricsHtml = self._renderTestMetricsTable(metrics, calculator, config.metricsMode, isCxCy)

        cardVariants = (
            sorted(evalDf['Variant'].dropna().astype(str).unique().tolist(), key=naturalSortKey)
            if 'Variant' in evalDf.columns
            else []
        )
        variantBreakdownHtml = ''
        if config.includeVariantBreakdown and len(cardVariants) > 1:
            variantBreakdownHtml = self._renderPerVariantMetricsTable(
                evalDf=evalDf,
                variants=cardVariants,
                isCxCy=isCxCy,
                limitsMode=effectiveLimitsMode,
                calculator=calculator,
            )

        if config.logScaleMode == 'on':
            useLogScale = True
        elif config.logScaleMode == 'off':
            useLogScale = False
        elif not isCxCy and 'Value' in evalDf.columns:
            vals = evalDf['Value'].dropna().to_numpy(dtype=float)
            useLogScale = shouldAutoLogScale(vals, metrics.lsl, metrics.usl, ratioThreshold=1000.0)
        else:
            useLogScale = False

        lslScaled: float | None = None
        uslScaled: float | None = None
        if not isCxCy and 'Value' in evalDf.columns:
            vals = evalDf['Value'].dropna().to_numpy(dtype=float)
            if vals.size > 0:
                _, scaleFactor = getSiScale(vals, metrics.lsl, metrics.usl)
                if metrics.lsl is not None and math.isfinite(metrics.lsl):
                    lslScaled = metrics.lsl * scaleFactor
                if metrics.usl is not None and math.isfinite(metrics.usl):
                    uslScaled = metrics.usl * scaleFactor

        chartList = ['CxCy'] if isCxCy else (config.chartTypes or ['Sequence'])
        nCharts = len(chartList)

        if nCharts == 3:
            gridClass = 'charts-grid three-bento'
            slotConfigs = [
                (996, 232, True),
                (486, 245, False),
                (486, 245, False),
            ]
            syncPairs = [(1, 2)]
        elif nCharts == 2:
            gridClass = 'charts-grid two-col'
            slotConfigs = [
                (486, 310, False),
                (486, 310, False),
            ]
            syncPairs = [(0, 1)]
        else:
            gridClass = 'charts-grid one-col'
            slotConfigs = [(996, 360, False)]
            syncPairs = []

        interCharts: list[tuple[str, dict[str, Any]]] = []
        pdfCharts: list[tuple[str, dict[str, Any]]] = []
        slotMeta: list[tuple[str, int, bool]] = []

        for cIdx, chartType in enumerate(chartList):
            expectedWidth, baseHeight, spanFull = slotConfigs[cIdx]
            fig = plotGen.createPlot(
                df=evalDf,
                testName=displayTitle,
                plotType=chartType,
                orderBy=config.orderBy,
                limitsMode=effectiveLimitsMode,
                valuesInLimits=config.inLimitsOnly,
                logScale=useLogScale if chartType in ('Sequence', 'Boxplot') else False,
                highlightSn=highlightSn,
            )
            chartId = f'plot_{testIndex}_{cIdx}'

            if buildInteractiveSpecs:
                interSpec = prepareFigureForReport(
                    fig,
                    maxPointsPerTrace=config.maxPointsPerTrace,
                    stripHoverData=False,
                    height=baseHeight,
                    expectedWidth=expectedWidth,
                    lslScaled=lslScaled if chartType == 'Sequence' else None,
                    uslScaled=uslScaled if chartType == 'Sequence' else None,
                )
                interCharts.append((chartId, interSpec))

            if buildPdfSpecs:
                pdfSpec = prepareFigureForReport(
                    fig,
                    maxPointsPerTrace=pdfMaxPoints if pdfMaxPoints is not None else config.maxPointsPerTrace,
                    stripHoverData=True,
                    height=baseHeight,
                    expectedWidth=expectedWidth,
                    lslScaled=lslScaled if chartType == 'Sequence' else None,
                    uslScaled=uslScaled if chartType == 'Sequence' else None,
                )
                pdfCharts.append((chartId, pdfSpec))

            slotMeta.append((chartId, expectedWidth, spanFull))

        refCharts = interCharts if buildInteractiveSpecs else pdfCharts

        for idxA, idxB in syncPairs:
            hA = int(refCharts[idxA][1]['layout'].get('height', 300))
            hB = int(refCharts[idxB][1]['layout'].get('height', 300))
            targetH = max(hA, hB)
            if buildInteractiveSpecs:
                syncFigureHeight(interCharts[idxA][1], targetH)
                syncFigureHeight(interCharts[idxB][1], targetH)
            if buildPdfSpecs:
                syncFigureHeight(pdfCharts[idxA][1], targetH)
                syncFigureHeight(pdfCharts[idxB][1], targetH)

        plotDivs: list[str] = []
        for idx, (chartId, pdfWidth, spanFull) in enumerate(slotMeta):
            actualHeight = int(refCharts[idx][1]['layout'].get('height', 300))
            boxCls = 'chart-box span-2' if spanFull else 'chart-box'
            plotDivs.append(
                f'<div class="{boxCls}">'
                f'<div id="{chartId}" class="plotly-slot" '
                f'data-pdf-width="{pdfWidth}" style="height:{actualHeight}px;">'
                f'<div class="chart-placeholder">Rendering chart...</div>'
                f'</div></div>'
            )

        chartsHtml = f'<div class="{gridClass}">{"".join(plotDivs)}</div>'

        snTableHtml = ''
        if config.includeSnTable and config.snQuery:
            snMask = PlotlyChartGenerator.getSerialMatchMask(evalDf, config.snQuery)
            snDf = evalDf[snMask]
            if not snDf.empty:
                snTableHtml = self._renderSnMeasurementsTable(
                    snDf,
                    isCxCy=isCxCy,
                    limitsMode=effectiveLimitsMode,
                    calculator=calculator,
                    maxRows=config.maxSnTableRows,
                )

        badges: list[str] = [f'<span class="badge">n = {len(evalDf):,}</span>']
        if len(cardVariants) == 1:
            badges.append(f'<span class="badge badge-purple">Variant: {_esc(cardVariants[0])}</span>')
        elif len(cardVariants) > 1:
            badges.append(f'<span class="badge badge-purple">{len(cardVariants)} variants</span>')
        if isCxCy:
            badges.append('<span class="badge badge-blue">CxCy</span>')
        if selectedLimitLabel:
            badges.append(f'<span class="badge badge-blue">{_esc(selectedLimitLabel)}</span>')
        if config.sampleStep > 1 and activePart is not None:
            psTag = ' • per site' if (config.stepPerSite and config.site == 'All sites') else ''
            badges.append(f'<span class="badge badge-blue">Part {activePart}/{config.sampleStep}{psTag}</span>')
        if snNote:
            badges.append(f'<span class="badge badge-amber">{_esc(snNote)}</span>')

        cardCls = 'test-card allow-break' if (snTableHtml or variantBreakdownHtml or partBreakdownHtml) else 'test-card'
        cardHtml = (
            f'<section id="test-{testIndex}" class="{cardCls}">'
            f'<div class="card-header">'
            f'<h2>{testIndex + 1}. {_esc(displayTitle)}</h2>'
            f'<div class="badge-row">{"".join(badges)}</div>'
            f'</div>'
            f'{inLimitsBanner}'
            f'{metricsHtml}'
            f'{variantBreakdownHtml}'
            f'{partBreakdownHtml}'
            f'{chartsHtml}'
            f'{snTableHtml}'
            f'</section>'
        )
        return cardHtml, interCharts, pdfCharts

    @staticmethod
    def _renderPerPartMetricsTable(
        baseDf: pd.DataFrame,
        step: int,
        perSite: bool,
        activePart: int | None,
        limitsMode: str,
        inLimitsOnly: bool,
        calculator: ProcessParameterCalculator,
    ) -> str:
        parts = splitBySamplePart(baseDf, step=step, perSite=perSite)
        if not parts:
            return ''

        isCxCy = MeasurementEngine.isCxCyDataFrame(baseDf)
        rowsHtml: list[str] = []

        if isCxCy:
            headers = ['Part', 'Samples', 'Fails', 'Yield', 'CX Mean', 'CY Mean']
            for partNum, sub in parts:
                evalSub = (
                    filterRowsInLimits(sub, limitsMode=limitsMode, calculator=calculator)[0]
                    if inLimitsOnly else sub
                )
                m = calculator.calculate(evalSub, limitsMode=limitsMode, includeShapeStats=False)
                failCls = 'st-bad' if m.failTotal > 0 else 'st-ok'
                rowCls = ' class="summary-row"' if partNum == activePart else ''
                rowsHtml.append(
                    f'<tr{rowCls}>'
                    f'<td class="row-head">Part #{partNum}/{step}</td>'
                    f'<td class="num">{m.validSamples:,}</td>'
                    f'<td class="num {failCls}">{m.failTotal:,}</td>'
                    f'<td class="num {_yieldStatus(m.yieldPct)}">{_formatFloat(m.yieldPct, ".2f", "%")}</td>'
                    f'<td class="num">{_formatFloat(m.cxMean, ".5f")}</td>'
                    f'<td class="num">{_formatFloat(m.cyMean, ".5f")}</td>'
                    f'</tr>'
                )
        else:
            headers = ['Part', 'Samples', 'Fails', 'Yield', 'Mean', 'Sigma', 'Ppk', 'Cpk']
            for partNum, sub in parts:
                evalSub = (
                    filterRowsInLimits(sub, limitsMode=limitsMode, calculator=calculator)[0]
                    if inLimitsOnly else sub
                )
                m = calculator.calculate(evalSub, limitsMode=limitsMode, includeShapeStats=False)
                failCls = 'st-bad' if m.failTotal > 0 else 'st-ok'
                meanStr = formatSiValue(m.mean, precision=4) if m.mean is not None else '—'
                sigStr = formatSiValue(m.sigmaOverall, precision=4) if m.sigmaOverall is not None else '—'
                rowCls = ' class="summary-row"' if partNum == activePart else ''
                rowsHtml.append(
                    f'<tr{rowCls}>'
                    f'<td class="row-head">Part #{partNum}/{step}</td>'
                    f'<td class="num">{m.validSamples:,}</td>'
                    f'<td class="num {failCls}">{m.failTotal:,}</td>'
                    f'<td class="num {_yieldStatus(m.yieldPct)}">{_formatFloat(m.yieldPct, ".2f", "%")}</td>'
                    f'<td class="num">{_esc(meanStr)}</td>'
                    f'<td class="num">{_esc(sigStr)}</td>'
                    f'<td class="num {_capabilityStatus(m.ppk)}">{_formatFloat(m.ppk, ".2f")}</td>'
                    f'<td class="num {_capabilityStatus(m.cpk)}">{_formatFloat(m.cpk, ".2f")}</td>'
                    f'</tr>'
                )

        headHtml = ''.join(
            f'<th class="{"num" if i > 0 else ""}">{_esc(h)}</th>'
            for i, h in enumerate(headers)
        )
        modeSuffix = ' (per site)' if perSite else ''
        return (
            f'<div class="subtable-block" style="margin-bottom:10px;">'
            f'<div class="subtable-title">Per-Part Breakdown ({step} cyclic parts{modeSuffix})</div>'
            f'<table class="data-table compact"><thead><tr>{headHtml}</tr></thead>'
            f'<tbody>{"".join(rowsHtml)}</tbody></table>'
            f'</div>'
        )

    @staticmethod
    def _renderPerVariantMetricsTable(evalDf:pd.DataFrame, variants:list[str], isCxCy:bool, limitsMode:str, calculator:ProcessParameterCalculator) -> str:
        varArr = evalDf['Variant'].astype(str).to_numpy()
        rowsHtml: list[str] = []

        if isCxCy:
            headers = ['Variant', 'Samples', 'Fails', 'Yield', 'CX Mean', 'CY Mean']
            for varName in variants:
                sub = evalDf[varArr == varName]
                m = calculator.calculate(sub, limitsMode=limitsMode, includeShapeStats=False)
                failCls = 'st-bad' if m.failTotal > 0 else 'st-ok'
                rowsHtml.append(
                    f'<tr>'
                    f'<td class="row-head">{_esc(varName)}</td>'
                    f'<td class="num">{m.validSamples:,}</td>'
                    f'<td class="num {failCls}">{m.failTotal:,}</td>'
                    f'<td class="num {_yieldStatus(m.yieldPct)}">{_formatFloat(m.yieldPct, ".2f", "%")}</td>'
                    f'<td class="num">{_formatFloat(m.cxMean, ".5f")}</td>'
                    f'<td class="num">{_formatFloat(m.cyMean, ".5f")}</td>'
                    f'</tr>'
                )
        else:
            headers = ['Variant', 'Samples', 'Fails', 'Yield', 'Mean', 'Sigma', 'Ppk', 'Cpk']
            for varName in variants:
                sub = evalDf[varArr == varName]
                m = calculator.calculate(sub, limitsMode=limitsMode, includeShapeStats=False)
                failCls = 'st-bad' if m.failTotal > 0 else 'st-ok'
                meanStr = formatSiValue(m.mean, precision=4) if m.mean is not None else '—'
                sigStr = formatSiValue(m.sigmaOverall, precision=4) if m.sigmaOverall is not None else '—'
                rowsHtml.append(
                    f'<tr>'
                    f'<td class="row-head">{_esc(varName)}</td>'
                    f'<td class="num">{m.validSamples:,}</td>'
                    f'<td class="num {failCls}">{m.failTotal:,}</td>'
                    f'<td class="num {_yieldStatus(m.yieldPct)}">{_formatFloat(m.yieldPct, ".2f", "%")}</td>'
                    f'<td class="num">{_esc(meanStr)}</td>'
                    f'<td class="num">{_esc(sigStr)}</td>'
                    f'<td class="num {_capabilityStatus(m.ppk)}">{_formatFloat(m.ppk, ".2f")}</td>'
                    f'<td class="num {_capabilityStatus(m.cpk)}">{_formatFloat(m.cpk, ".2f")}</td>'
                    f'</tr>'
                )

        headHtml = ''.join(
            f'<th class="{"num" if i > 0 else ""}">{_esc(h)}</th>'
            for i, h in enumerate(headers)
        )
        return (
            f'<div class="subtable-block" style="margin-bottom:10px;">'
            f'<div class="subtable-title">Per-Variant Breakdown ({len(variants)} variants)</div>'
            f'<table class="data-table compact"><thead><tr>{headHtml}</tr></thead>'
            f'<tbody>{"".join(rowsHtml)}</tbody></table>'
            f'</div>'
        )

    def _renderTestMetricsTable(self, metrics:Any, calculator:ProcessParameterCalculator, metricsMode:str, isCxCy:bool) -> str:
        statValues, statStatuses, _ = calculator.formatForStatsPanel(metrics)

        if metricsMode == 'msa':
            if isCxCy:
                items = [
                    ('Samples', f'{metrics.validSamples:,}', ''),
                    ('Yield', _formatFloat(metrics.yieldPct, '.2f', '%'), _yieldStatus(metrics.yieldPct)),
                    ('Fails', f'{metrics.failTotal:,}', 'st-bad' if metrics.failTotal > 0 else 'st-ok'),
                    ('CX Mean', _formatFloat(metrics.cxMean, '.5f'), ''),
                    ('CY Mean', _formatFloat(metrics.cyMean, '.5f'), ''),
                    ('CX Sigma', statValues.get('cxSigma', '—'), ''),
                    ('CY Sigma', statValues.get('cySigma', '—'), ''),
                ]
            else:
                cpVal = getattr(metrics, 'cp', None)
                ppVal = getattr(metrics, 'pp', None)
                sigmaW = getattr(metrics, 'sigmaWithin', None)
                lslStr = formatSiValue(metrics.lsl, precision=4) if metrics.lsl is not None else '—'
                uslStr = formatSiValue(metrics.usl, precision=4) if metrics.usl is not None else '—'
                meanStr = formatSiValue(metrics.mean, precision=4) if metrics.mean is not None else '—'
                sigOStr = formatSiValue(metrics.sigmaOverall, precision=4) if metrics.sigmaOverall is not None else '—'
                sigWStr = (
                    formatSiValue(sigmaW, precision=4)
                    if sigmaW is not None
                    else statValues.get('sigmaWithin', '—')
                )
                items = [
                    ('Samples', f'{metrics.validSamples:,}', ''),
                    ('Yield', _formatFloat(metrics.yieldPct, '.2f', '%'), _yieldStatus(metrics.yieldPct)),
                    ('Fail L / H', f'{metrics.failLow:,} / {metrics.failHigh:,}', 'st-bad' if metrics.failTotal > 0 else 'st-ok'),
                    ('LSL', lslStr, ''),
                    ('USL', uslStr, ''),
                    ('Mean', meanStr, ''),
                    ('Sigma (O)', sigOStr, ''),
                    ('Sigma (W)', sigWStr, ''),
                    ('Cp', _formatFloat(cpVal, '.2f') if cpVal is not None else statValues.get('cp', '—'), _capabilityStatus(cpVal)),
                    ('Cpk', _formatFloat(metrics.cpk, '.2f'), _capabilityStatus(metrics.cpk)),
                    ('Pp', _formatFloat(ppVal, '.2f') if ppVal is not None else statValues.get('pp', '—'), _capabilityStatus(ppVal)),
                    ('Ppk', _formatFloat(metrics.ppk, '.2f'), _capabilityStatus(metrics.ppk)),
                ]
        else:
            items = []
            for key, valText in statValues.items():
                if not valText or valText == '—':
                    continue
                label = STATUS_LABELS.get(key, key)
                cssCls = _statusCssClass(statStatuses.get(key, ''))
                items.append((label, valText, cssCls))

        cells = [
            f'<div class="metric-cell">'
            f'<div class="m-lbl">{_esc(lbl)}</div>'
            f'<div class="m-val {cssCls}">{_esc(val)}</div>'
            f'</div>'
            for lbl, val, cssCls in items
        ]
        return f'<div class="metrics-strip">{"".join(cells)}</div>'

    @staticmethod
    def _renderSnMeasurementsTable(df:pd.DataFrame, isCxCy:bool, limitsMode:str, calculator:ProcessParameterCalculator, maxRows:int=250) -> str:
        _, failMask = calculator.calculateWithFailMask(df, limitsMode=limitsMode, includeShapeStats=False)
        totalRows = len(df)
        displayDf = df.iloc[:maxRows]
        displayFail = failMask[:maxRows]

        if isCxCy:
            headers = ['SerialNumber', 'Site', 'Variant', 'CX', 'CY', 'TestDate', 'Status']
        else:
            headers = ['SerialNumber', 'Site', 'Variant', 'Value', 'LSL', 'USL', 'TestDate', 'Status']

        rowsHtml: list[str] = []
        for idx in range(len(displayDf)):
            row = displayDf.iloc[idx]
            failed = bool(displayFail[idx])
            statusCell = '<td class="num st-bad">FAIL</td>' if failed else '<td class="num st-ok">PASS</td>'
            variantVal = row['Variant'] if 'Variant' in displayDf.columns else '—'
            if isCxCy:
                rowsHtml.append(
                    f'<tr>'
                    f'<td>{_esc(row.get("SerialNumber", ""))}</td>'
                    f'<td class="num">{_esc(row.get("Site", ""))}</td>'
                    f'<td>{_esc(variantVal)}</td>'
                    f'<td class="num">{float(row["CX"]):.5f}</td>'
                    f'<td class="num">{float(row["CY"]):.5f}</td>'
                    f'<td>{_esc(row.get("TestDate", ""))}</td>'
                    f'{statusCell}'
                    f'</tr>'
                )
            else:
                rowsHtml.append(
                    f'<tr>'
                    f'<td>{_esc(row.get("SerialNumber", ""))}</td>'
                    f'<td class="num">{_esc(row.get("Site", ""))}</td>'
                    f'<td>{_esc(variantVal)}</td>'
                    f'<td class="num">{formatSiValue(float(row["Value"]), precision=5)}</td>'
                    f'<td class="num">{formatSiValue(float(row["LSL"]), precision=4)}</td>'
                    f'<td class="num">{formatSiValue(float(row["USL"]), precision=4)}</td>'
                    f'<td>{_esc(row.get("TestDate", ""))}</td>'
                    f'{statusCell}'
                    f'</tr>'
                )

        truncNote = (
            f'<div class="table-note">Showing first {maxRows:,} of {totalRows:,} matching rows.</div>'
            if totalRows > maxRows else ''
        )
        headHtml = ''.join(f'<th>{_esc(h)}</th>' for h in headers)
        return (
            f'<div class="subtable-block">'
            f'<div class="subtable-title">Tracked Serial Numbers ({totalRows:,} matching row(s))</div>'
            f'<table class="data-table"><thead><tr>{headHtml}</tr></thead>'
            f'<tbody>{"".join(rowsHtml)}</tbody></table>'
            f'{truncNote}'
            f'</div>'
        )

    @staticmethod
    def _readableLimitMode(limitMode:str, measurements:dict[str, pd.DataFrame], validTests:list[str]) -> str:
        if limitMode.startswith(LIMIT_SET_PREFIX) and len(validTests) == 1:
            sets = extractLimitSets(measurements[validTests[0]])
            opt = next((o for o in sets if o.key == limitMode), None)
            if opt is not None:
                return opt.label
        return limitMode


    @classmethod
    def wrapStaticPdfDocument(cls, title: str, bodyHtml: str) -> str:
        # Reuses _wrapDocument CSS shell with empty specs and no Plotly script
        doc = cls._wrapDocument(
            title=title,
            bodyHtml=bodyHtml,
            chartSpecs={},
            renderMode='eager',
            embedPlotlyJs=False,
            plotlyScriptSrc='',
        )

        # Strip empty plotly script tag & eager render script for pure-static print
        doc = doc.replace('<script src=""></script>', '')
        scriptIdx = doc.rfind('<script>\n(function()')
        if scriptIdx != -1:
            endIdx = doc.find('</script>', scriptIdx)
            if endIdx != -1:
                doc = doc[:scriptIdx] + doc[endIdx + len('</script>'):]
        return doc


    # ------------------------------------------------------------------
    # 2. Yield & Pareto Report
    # ------------------------------------------------------------------
    def buildYieldReport(
        self,
        result: BatchSummaryResult,
        visibleSummaryDf: pd.DataFrame,
        config: YieldReportConfig,
        measurements: dict[str, pd.DataFrame] | None = None,
        includePdfHtml: bool = False,
        pdfPlotlySrc: str = 'plotly.min.js',
        progressCallback: Callable[[int, str], None] | None = None,
        cancelCheck: Callable[[], bool] | None = None,
    ) -> BuiltReport:
        if cancelCheck and cancelCheck():
            raise InterruptedError('Report generation cancelled.')

        if progressCallback:
            progressCallback(10, 'Generating Yield & Pareto charts...')

        analyzer = YieldParetoAnalyzer()
        chartModes = config.chartModes or ['Defect Pareto (Fails)']

        interactiveSpecs: dict[str, dict[str, Any]] = {}
        pdfSpecs: dict[str, dict[str, Any]] = {}
        chartBlocks: list[str] = []

        for idx, metricMode in enumerate(chartModes):
            if cancelCheck and cancelCheck():
                raise InterruptedError('Report generation cancelled.')

            fig = analyzer.createParetoFigure(result.summaryDf, metric=metricMode, topN=config.topN)
            cid = f'yield_chart_{idx}'
            interSpec = prepareFigureForReport(
                fig,
                maxPointsPerTrace=0,
                stripHoverData=False,
                height=390,
                expectedWidth=996,
            )
            actualHeight = int(interSpec['layout'].get('height', 390))
            interactiveSpecs[cid] = interSpec

            if includePdfHtml:
                pdfSpecs[cid] = prepareFigureForReport(
                    fig,
                    maxPointsPerTrace=0,
                    stripHoverData=True,
                    height=390,
                    expectedWidth=996,
                )

            chartBlocks.append(
                f'<section class="report-section">'
                f'<h2>{_esc(metricMode)}</h2>'
                f'<div class="chart-box">'
                f'<div id="{cid}" class="plotly-slot" data-pdf-width="996" style="height:{actualHeight}px;">'
                f'<div class="chart-placeholder">Rendering chart...</div>'
                f'</div></div>'
                f'</section>'
            )
            if progressCallback:
                pct = 15 + int(((idx + 1) / max(1, len(chartModes))) * 50)
                progressCallback(pct, f'Prepared chart: {metricMode}')

        detectedVariants = collectSortedVariants(measurements) if measurements else []
        variantDisplay = _formatVariantDisplay(config.variant, detectedVariants)

        variantSummaryHtml = ''
        if measurements and config.variant == 'All variants' and len(detectedVariants) > 1:
            if progressCallback:
                progressCallback(72, 'Computing per-variant Board Yield breakdown...')

            variantSummaryHtml = self._renderYieldByVariantSection(
                measurements=measurements,
                variants=detectedVariants,
                config=config,
                cancelCheck=cancelCheck,
            )

        if cancelCheck and cancelCheck():
            raise InterruptedError('Report generation cancelled.')

        metaItems = [
            ('Site', config.site),
            ('Variant', variantDisplay),
            ('Limits mode', 'Split multi-limit' if config.splitMultiLimits else config.limitsMode),
            ('Top N', 'All' if config.topN is None else str(config.topN)),
            ('Active tests', f'{result.totalTests:,}'),
            ('Evaluated runs', f'{result.totalRuns:,}'),
            (
                'Date range',
                f'{config.dateRangeFilter} (filtered)'
                if config.dateRangeFilter
                else (_dateRangeFromMeasurements(measurements, list(measurements.keys())) if measurements else '—'),
            ),
        ]
        if config.processorType:
            metaItems.insert(0, ('Log format', config.processorType))

        kpiHtml = self._renderYieldKpiCards(result)

        excludedHtml = ''
        if config.excludedTests:
            preview = ', '.join(_esc(t) for t in sorted(config.excludedTests)[:20])
            more = f' (+{len(config.excludedTests) - 20} more)' if len(config.excludedTests) > 20 else ''
            excludedHtml = (
                f'<div class="banner banner-warn">'
                f'<strong>Excluded tests ({len(config.excludedTests)}):</strong> {preview}{more}'
                f'</div>'
            )

        tableHtml = ''
        if config.tableScope != 'none':
            if config.tableScope == 'visible':
                tableDf = visibleSummaryDf
                tableTitle = f'Batch Test Summary (Filtered view: {len(tableDf):,} tests)'
            elif config.tableScope == 'failing':
                tableDf = result.summaryDf[result.summaryDf['Fails'] > 0].reset_index(drop=True)
                tableTitle = f'Failing Tests Summary ({len(tableDf):,} tests)'
            else:
                tableDf = result.summaryDf
                tableTitle = f'Batch Test Summary (All active: {len(tableDf):,} tests)'
            tableHtml = self._renderYieldSummaryTable(tableDf, tableTitle)

        bodyHtml = '\n'.join([
            self._renderHeader(config.title, metaItems, config.notes),
            kpiHtml,
            excludedHtml,
            variantSummaryHtml,
            *chartBlocks,
            tableHtml,
        ])

        htmlInteractive = self._wrapDocument(
            title=config.title,
            bodyHtml=bodyHtml,
            chartSpecs=interactiveSpecs,
            renderMode='lazy',
            embedPlotlyJs=True,
        )
        htmlForPdf = None
        if includePdfHtml and len(pdfSpecs) <= 40:
            htmlForPdf = self._wrapDocument(
                title=config.title,
                bodyHtml=bodyHtml,
                chartSpecs=pdfSpecs,
                renderMode='eager',
                embedPlotlyJs=False,
                plotlyScriptSrc=pdfPlotlySrc,
            )

        if progressCallback:
            progressCallback(100, 'Yield & Pareto report assembled.')

        return BuiltReport(
            htmlInteractive=htmlInteractive,
            htmlForPdf=htmlForPdf,
            chartCount=len(interactiveSpecs),
            sectionCount=len(chartBlocks) + (1 if tableHtml else 0) + (1 if variantSummaryHtml else 0),
            pdfTitle=config.title,
            pdfBodyHtml=bodyHtml if includePdfHtml else None,
            pdfChartSpecs=pdfSpecs if includePdfHtml else None,
        )

    def _renderYieldByVariantSection(
        self,
        measurements: dict[str, pd.DataFrame],
        variants: list[str],
        config: YieldReportConfig,
        cancelCheck: Callable[[], bool] | None = None,
    ) -> str:
        excludedSet = set(config.excludedTests)
        analyzer = YieldParetoAnalyzer(maxWorkers=self._maxWorkers)
        rowsHtml: list[str] = []

        for varName in variants:
            if cancelCheck and cancelCheck():
                raise InterruptedError('Report generation cancelled.')

            rawRes = analyzer.analyze(
                measurements=measurements,
                site=config.site,
                limitsMode=config.limitsMode,
                splitMultiLimits=config.splitMultiLimits,
                variant=varName,
            )

            varRes = YieldParetoAnalyzer.applyExclusions(rawRes, excludedSet)
            if varRes.totalRuns == 0 and varRes.totalMeasurements == 0:
                continue

            failCls = 'st-bad' if varRes.totalFails > 0 else 'st-ok'
            worstTxt = (
                f'{varRes.worstYieldTest} ({varRes.worstYieldPct:.2f}%)'
                if varRes.worstYieldPct is not None and varRes.worstYieldTest
                else '—'
            )
            rowsHtml.append(
                f'<tr>'
                f'<td class="row-head">{_esc(varName)}</td>'
                f'<td class="num">{varRes.totalRuns:,}</td>'
                f'<td class="num {failCls}">{varRes.failedRuns:,}</td>'
                f'<td class="num {_yieldStatus(varRes.boardYieldPct)}">{_formatFloat(varRes.boardYieldPct, ".2f", "%")}</td>'
                f'<td class="num {failCls}">{varRes.totalFails:,}</td>'
                f'<td class="num">{varRes.failingTestsCount:,} / {varRes.totalTests:,}</td>'
                f'<td class="num {_capabilityStatus(varRes.worstPpkValue)}">{_formatFloat(varRes.worstPpkValue, ".2f")}</td>'
                f'<td>{_esc(worstTxt)}</td>'
                f'</tr>'
            )

        if not rowsHtml:
            return ''

        return (
            f'<section class="report-section">'
            f'<h2>Yield &amp; Failures by Variant ({len(rowsHtml)} variants)</h2>'
            f'<div class="table-wrap">'
            f'<table class="data-table compact"><thead><tr>'
            f'<th>Variant</th><th class="num">Runs</th><th class="num">Failed Runs</th>'
            f'<th class="num">Board Yield</th><th class="num">Total Fails</th>'
            f'<th class="num">Failing Tests</th><th class="num">Worst Ppk</th>'
            f'<th>Lowest Yield Test</th>'
            f'</tr></thead><tbody>{"".join(rowsHtml)}</tbody></table>'
            f'</div></section>'
        )

    @staticmethod
    def _renderYieldKpiCards(result:BatchSummaryResult) -> str:
        cards = [
            (
                'Board Yield (Runs)',
                _formatFloat(result.boardYieldPct, '.2f', '%'),
                f'Passed: {result.totalRuns - result.failedRuns:,} / {result.totalRuns:,}',
                _yieldStatus(result.boardYieldPct),
            ),
            (
                'Failing Tests',
                f'{result.failingTestsCount:,} / {result.totalTests:,}',
                'Tests with ≥ 1 fail',
                'st-bad' if result.failingTestsCount > 0 else 'st-ok',
            ),
            (
                'Total Fails',
                f'{result.totalFails:,}',
                f'Meas. Yield: {_formatFloat(result.measurementYieldPct, ".2f", "%")}',
                'st-bad' if result.totalFails > 0 else 'st-ok',
            ),
            (
                'Lowest Yield Test',
                _formatFloat(result.worstYieldPct, '.2f', '%'),
                result.worstYieldTest or '—',
                _yieldStatus(result.worstYieldPct),
            ),
            (
                'Lowest Ppk Test',
                _formatFloat(result.worstPpkValue, '.2f'),
                result.worstPpkTest or '—',
                _capabilityStatus(result.worstPpkValue),
            ),
        ]
        items = [
            f'<div class="kpi-card">'
            f'<div class="kpi-title">{_esc(title)}</div>'
            f'<div class="kpi-value {cssCls}">{_esc(val)}</div>'
            f'<div class="kpi-sub" title="{_esc(sub)}">{_esc(sub)}</div>'
            f'</div>'
            for title, val, sub, cssCls in cards
        ]
        return f'<div class="kpi-grid">{"".join(items)}</div>'

    @staticmethod
    def _renderYieldSummaryTable(df:pd.DataFrame, title:str) -> str:
        if df is None or df.empty:
            return (
                f'<section class="report-section"><h2>{_esc(title)}</h2>'
                f'<div class="banner banner-info">No tests match this table filter.</div></section>'
            )

        cols = [
            ('TestName', 'Test Name', False),
            ('Samples', 'Samples', True),
            ('Fails', 'Fails', True),
            ('FailLow', 'Fail L', True),
            ('FailHigh', 'Fail H', True),
            ('YieldPct', 'Yield', True),
            ('DPMO', 'DPMO', True),
            ('Ppk', 'Ppk', True),
            ('Cpk', 'Cpk', True),
            ('SiteDeltaPct', 'Site Δ', True),
            ('LSL', 'LSL', True),
            ('USL', 'USL', True),
            ('Mean', 'Mean', True),
            ('Sigma', 'Sigma', True),
        ]
        activeCols = [(c, lbl, isNum) for c, lbl, isNum in cols if c in df.columns]
        headHtml = ''.join(
            f'<th class="{"num" if isNum else ""}">{_esc(lbl)}</th>'
            for _, lbl, isNum in activeCols
        )

        rowsHtml: list[str] = []
        for _, row in df.iterrows():
            cells: list[str] = []
            for colName, _, isNum in activeCols:
                val = row[colName]
                isMissing = val is None or (isinstance(val, (float, np.floating)) and math.isnan(float(val)))
                if isMissing:
                    cells.append(f'<td class="{"num" if isNum else ""}">—</td>')
                    continue

                cssCls = ''
                if colName == 'TestName':
                    txt = str(val)
                elif colName in ('Samples', 'Fails', 'FailLow', 'FailHigh'):
                    iv = int(val)
                    txt = f'{iv:,}'
                    if colName == 'Fails':
                        cssCls = 'st-bad' if iv > 0 else 'st-ok'
                elif colName == 'YieldPct':
                    fv = float(val)
                    txt = f'{fv:.2f}%'
                    cssCls = _yieldStatus(fv)
                elif colName == 'DPMO':
                    fv = float(val)
                    txt = '0' if fv == 0 else (f'{fv:.1f}' if fv < 10 else f'{fv:,.0f}')
                elif colName in ('Ppk', 'Cpk'):
                    fv = float(val)
                    txt = f'{fv:.2f}'
                    cssCls = _capabilityStatus(fv)
                elif colName == 'SiteDeltaPct':
                    fv = float(val)
                    txt = f'{fv:.1f}%'
                    cssCls = _siteDeltaStatus(fv)
                elif colName in ('LSL', 'USL', 'Mean', 'Sigma'):
                    txt = formatSiValue(float(val), precision=4)
                else:
                    txt = str(val)

                clsAttr = f' class="{"num " if isNum else ""}{cssCls}"'.strip()
                cells.append(f'<td {clsAttr}>{_esc(txt)}</td>')
            rowsHtml.append(f'<tr>{"".join(cells)}</tr>')

        return (
            f'<section class="report-section">'
            f'<h2>{_esc(title)}</h2>'
            f'<div class="table-wrap">'
            f'<table class="data-table"><thead><tr>{headHtml}</tr></thead>'
            f'<tbody>{"".join(rowsHtml)}</tbody></table>'
            f'</div></section>'
        )


    # ------------------------------------------------------------------
    # 3. Pivot & Multi-Test Report
    # ------------------------------------------------------------------
    def buildPivotReport(self, activeMeasurements:dict[str, pd.DataFrame], config:PivotReportConfig, includePdfHtml:bool=False,
            pdfPlotlySrc:str = 'plotly.min.js', progressCallback:Callable[[int, str], None]|None=None,
            cancelCheck:Callable[[], bool]|None=None) -> BuiltReport:

        validTests = [t for t in config.selectedTests if t in activeMeasurements]
        if not validTests:
            raise ValueError('No valid tests selected for Pivot report.')

        analyzer = PivotAnalyzer()
        interactiveSpecs: dict[str, dict[str, Any]] = {}
        pdfSpecs: dict[str, dict[str, Any]] = {}
        sections: list[str] = []

        totalSteps = len(config.heatmapMetrics) + (1 if config.includeOverlay else 0)
        doneSteps = 0

        for idx, metric in enumerate(config.heatmapMetrics):
            if cancelCheck and cancelCheck():
                raise InterruptedError('Report generation cancelled.')

            res = analyzer.analyzeMatrix(
                measurements=activeMeasurements,
                selectedTests=validTests,
                metric=metric,
                limitsMode=config.limitsMode,
                minSamples=config.minSamples,
                splitMultiLimits=False,
                rowMode=config.rowMode,
                variant=config.variant,
            )
            fig = analyzer.createHeatmapFigure(res)
            cid = f'pivot_hm_{idx}'
            hmHeight = max(320, min(620, 180 + len(res.rowLabels) * 34))

            interSpec = prepareFigureForReport(
                fig,
                maxPointsPerTrace=0,
                stripHoverData=False,
                height=hmHeight,
                expectedWidth=996,
            )
            actualHmHeight = int(interSpec['layout'].get('height', hmHeight))
            interactiveSpecs[cid] = interSpec
            if includePdfHtml:
                pdfSpecs[cid] = prepareFigureForReport(
                    fig,
                    maxPointsPerTrace=0,
                    stripHoverData=True,
                    height=hmHeight,
                    expectedWidth=996,
                )

            tableHtml = self._renderPivotTable(res) if config.includeTables else ''
            sections.append(
                f'<section class="report-section">'
                f'<h2>Heatmap ({_esc(config.rowMode)} × Test) — {_esc(metric)}</h2>'
                f'<div class="chart-box">'
                f'<div id="{cid}" class="plotly-slot" data-pdf-width="996" style="height:{actualHmHeight}px;">'
                f'<div class="chart-placeholder">Rendering heatmap...</div>'
                f'</div></div>'
                f'{tableHtml}'
                f'</section>'
            )
            doneSteps += 1
            if progressCallback and totalSteps > 0:
                progressCallback(int((doneSteps / totalSteps) * 90), f'Built heatmap: {metric}')

        if config.includeOverlay:
            if cancelCheck and cancelCheck():
                raise InterruptedError('Report generation cancelled.')

            overlayFig = analyzer.createOverlayFigure(
                measurements=activeMeasurements,
                selectedTests=validTests,
                limitsMode=config.limitsMode,
                colorBy=config.overlayColorBy,
                splitMultiLimits=False,
                variant=config.variant,
            )
            cid = 'pivot_overlay'
            interOverlay = prepareFigureForReport(
                overlayFig,
                maxPointsPerTrace=1500,
                stripHoverData=False,
                height=420,
                expectedWidth=996,
            )
            actualOverlayHeight = int(interOverlay['layout'].get('height', 420))
            interactiveSpecs[cid] = interOverlay
            if includePdfHtml:
                pdfSpecs[cid] = prepareFigureForReport(
                    overlayFig,
                    maxPointsPerTrace=1500,
                    stripHoverData=True,
                    height=420,
                    expectedWidth=996,
                )
            sections.append(
                f'<section class="report-section">'
                f'<h2>Overlay Comparison ({len(validTests)} tests)</h2>'
                f'<div class="chart-box">'
                f'<div id="{cid}" class="plotly-slot" data-pdf-width="996" style="height:{actualOverlayHeight}px;">'
                f'<div class="chart-placeholder">Rendering overlay...</div>'
                f'</div></div>'
                f'</section>'
            )

        detectedVariants = collectSortedVariants(activeMeasurements, validTests)
        variantDisplay = (
            _formatVariantDisplay('All variants', detectedVariants)
            if config.rowMode.lower() == 'variant'
            else _formatVariantDisplay(config.variant, detectedVariants)
        )

        metaItems = [
            ('Row axis', f'{config.rowMode} × Test'),
            ('Tests in matrix', f'{len(validTests):,}'),
            ('Variant', variantDisplay),
            ('Limits mode', 'Split multi-limit' if config.splitMultiLimits else config.limitsMode),
            ('Min n threshold', str(config.minSamples)),
            (
                'Date range',
                f'{config.dateRangeFilter} (filtered)'
                if config.dateRangeFilter
                else _dateRangeFromMeasurements(activeMeasurements, validTests),
            ),
        ]
        if config.processorType:
            metaItems.insert(0, ('Log format', config.processorType))

        bodyHtml = '\n'.join([
            self._renderHeader(config.title, metaItems, config.notes),
            *sections,
        ])

        htmlInteractive = self._wrapDocument(
            title=config.title,
            bodyHtml=bodyHtml,
            chartSpecs=interactiveSpecs,
            renderMode='lazy',
            embedPlotlyJs=True,
        )
        htmlForPdf = None
        if includePdfHtml and len(pdfSpecs) <= 40:
            htmlForPdf = self._wrapDocument(
                title=config.title,
                bodyHtml=bodyHtml,
                chartSpecs=pdfSpecs,
                renderMode='eager',
                embedPlotlyJs=False,
                plotlyScriptSrc=pdfPlotlySrc,
            )

        if progressCallback:
            progressCallback(100, 'Pivot report assembled.')

        return BuiltReport(
            htmlInteractive=htmlInteractive,
            htmlForPdf=htmlForPdf,
            chartCount=len(interactiveSpecs),
            sectionCount=len(sections),
            pdfTitle=config.title,
            pdfBodyHtml=bodyHtml if includePdfHtml else None,
            pdfChartSpecs=pdfSpecs if includePdfHtml else None,
        )

    @staticmethod
    def _renderPivotTable(result:PivotMatrixResult) -> str:
        if result.pivotDf is None or result.pivotDf.empty:
            return ''

        df = result.pivotDf
        nRows = len(df)
        nCols = len(df.columns)
        headers: list[str] = []
        for idx, colName in enumerate(df.columns):
            if 1 <= idx <= len(result.shortColLabels):
                headers.append(f'<th class="num" title="{_esc(colName)}">{_esc(result.shortColLabels[idx - 1])}</th>')
            elif idx == 0:
                headers.append(f'<th>{_esc(colName)}</th>')
            else:
                headers.append(f'<th class="num">{_esc(colName)}</th>')

        rowsHtml: list[str] = []
        for r in range(nRows):
            isSummaryRow = r == (nRows - 1)
            rowCls = ' class="summary-row"' if isSummaryRow else ''
            cells: list[str] = []
            for c in range(nCols):
                rawVal = df.iat[r, c]
                if c == 0:
                    text = str(rawVal)
                    if not isSummaryRow and result.rowMode.lower() == 'site':
                        text = f'Site {text}'
                    cells.append(f'<td class="row-head">{_esc(text)}</td>')
                    continue

                isTestCell = (not isSummaryRow) and (1 <= c <= len(result.colLabels))
                cellCnt = int(result.countMatrix[r, c - 1]) if isTestCell else 0
                isMasked = isTestCell and (0 < cellCnt < result.minSamples)

                if isMasked:
                    cells.append(f'<td class="num st-muted">— (n={cellCnt})</td>')
                    continue

                try:
                    num = float(rawVal)
                except (TypeError, ValueError):
                    cells.append('<td class="num">—</td>')
                    continue

                formatted = PivotAnalyzer.formatMetricValue(num, result.metricName, result.unitPrefix)
                cssCls = _statusCssClass(
                    ProcessParameterCalculator.gradePivotCell(num, result.metricName)
                )

                summaryColCls = ' summary-col' if c == (nCols - 1) else ''
                cells.append(f'<td class="num {cssCls}{summaryColCls}">{_esc(formatted)}</td>')
            rowsHtml.append(f'<tr{rowCls}>{"".join(cells)}</tr>')

        return (
            f'<div class="table-wrap">'
            f'<table class="data-table compact"><thead><tr>{"".join(headers)}</tr></thead>'
            f'<tbody>{"".join(rowsHtml)}</tbody></table>'
            f'</div>'
        )


    # ------------------------------------------------------------------
    # Shared HTML / CSS / JS Document Shell
    # ------------------------------------------------------------------
    @staticmethod
    def _renderHeader(title:str, metaItems:list[tuple[str, str]], notes:str) -> str:
        generatedAt = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        metaCells = [
            f'<div class="meta-item"><span class="meta-k">{_esc(k)}:</span> '
            f'<span class="meta-v">{_esc(v)}</span></div>'
            for k, v in metaItems
        ]
        notesHtml = (
            f'<div class="notes-box"><div class="notes-label">Engineer Notes</div>'
            f'<div class="notes-body">{_esc(notes).replace(chr(10), "<br>")}</div></div>'
            if notes.strip() else ''
        )
        return (
            f'<header class="report-header">'
            f'<div class="header-top">'
            f'<h1>{_esc(title)}</h1>'
            f'<div class="gen-stamp">Generated: {generatedAt}</div>'
            f'</div>'
            f'<div class="meta-grid">{"".join(metaCells)}</div>'
            f'{notesHtml}'
            f'</header>'
        )

    @staticmethod
    def _wrapDocument(title:str, bodyHtml:str, chartSpecs:dict[str, dict[str, Any]], renderMode:str='lazy', embedPlotlyJs:bool=True,
            plotlyScriptSrc:str='plotly.min.js') -> str:

        specsJson = json.dumps(
            chartSpecs,
            cls=PlotlyJSONEncoder,
            separators=(',', ':'),
        ).replace('</', '<\\/')

        plotlyTag = (
            f'<script>{getCachedPlotlyJs()}</script>'
            if embedPlotlyJs
            else f'<script src="{_esc(plotlyScriptSrc)}"></script>'
        )

        isEager = renderMode == 'eager'
        configJson = (
            '{"displayModeBar":false,"staticPlot":true,"responsive":false}'
            if isEager
            else '{"displaylogo":false,"responsive":true,"modeBarButtonsToRemove":["lasso2d","select2d"]}'
        )
        eagerBodyCss = (
            'body { background: #ffffff; padding: 0; } '
            '.page-wrap { width: 1040px; max-width: 1040px; margin: 0 auto; } '
            '.chart-box, .plotly-slot { contain: layout style; }'
            if isEager else ''
        )

        # Shim requestAnimationFrame BEFORE plotly.min.js loads so offscreen Chromium never stalls on vsync
        eagerHeadShim = (
            '<script>'
            'window.__REPORT_STATE__="boot";'
            'window.__REPORT_ERROR__="";'
            'window.__REPORT_DONE__=0;'
            'window.__REPORT_TOTAL__=0;'
            'window.addEventListener("error",function(e){'
            '  var m=(e&&e.message)?e.message:String(e);'
            '  window.__REPORT_ERROR__=m;'
            '  console.log("__REPORT_ERROR__:"+m);'
            '});'
            'window.addEventListener("unhandledrejection",function(e){'
            '  var m=(e&&e.reason)?String(e.reason):String(e);'
            '  window.__REPORT_ERROR__=m;'
            '  console.log("__REPORT_ERROR__:"+m);'
            '});'
            'window.requestAnimationFrame=function(cb){return setTimeout(function(){cb(Date.now());},0);};'
            'window.cancelAnimationFrame=function(id){clearTimeout(id);};'
            '</script>'
            if isEager else ''
        )

        renderScript = f"""
<script>
(function() {{
  const CHART_SPECS = {specsJson};
  const PLOT_CONFIG = {configJson};
  const IS_EAGER = {'true' if isEager else 'false'};
  const RENDERED = new Set();
  const allIds = Object.keys(CHART_SPECS);
  const USE_RASTER = IS_EAGER && allIds.length > 50;
  const RASTER_SCALE = allIds.length > 250 ? 1.35 : 1.75;
  const pageWrap = document.querySelector('.page-wrap');

  function renderOne(id) {{
    if (RENDERED.has(id)) return Promise.resolve();
    const spec = CHART_SPECS[id];
    const el = document.getElementById(id);
    if (!spec || !el) return Promise.resolve();
    if (typeof Plotly === 'undefined') {{
      const msg = 'Plotly.js library failed to load.';
      el.innerHTML = '<div class="chart-placeholder">' + msg + '</div>';
      window.__REPORT_ERROR__ = msg;
      return Promise.reject(new Error(msg));
    }}
    RENDERED.add(id);
    const layout = Object.assign({{}}, spec.layout || {{}});

    if (IS_EAGER) {{
      const explicitW = parseInt(el.getAttribute('data-pdf-width') || '0', 10);
      const isTwoCol = Boolean(el.closest('.two-col')) || (Boolean(el.closest('.three-bento')) && !Boolean(el.closest('.span-2')));
      const w = explicitW >= 260 ? explicitW : (isTwoCol ? 486 : 996);
      const h = parseInt(layout.height || el.style.height || '320', 10) || 320;
      el.style.width = w + 'px';
      layout.width = w;
      layout.height = h;
      layout.autosize = false;

      try {{
        let jobPromise;
        if (USE_RASTER) {{
          jobPromise = Plotly.toImage(
            {{ data: spec.data || [], layout: layout }},
            {{ format: 'png', width: w, height: h, scale: RASTER_SCALE }}
          ).then(function(dataUrl) {{
            el.innerHTML = '<img src="' + dataUrl + '" style="width:100%;height:100%;display:block;" />';
          }}).catch(function(err) {{
            el.innerHTML = '<div class="chart-placeholder">Chart render error: ' + err + '</div>';
          }});
        }} else {{
          el.innerHTML = '';
          jobPromise = Plotly.newPlot(el, spec.data || [], layout, PLOT_CONFIG).catch(function(err) {{
            el.innerHTML = '<div class="chart-placeholder">Chart render error: ' + err + '</div>';
          }});
        }}
        const guard = new Promise(function(resolve) {{ setTimeout(resolve, 15000); }});
        return Promise.race([jobPromise, guard]);
      }} catch (err) {{
        el.innerHTML = '<div class="chart-placeholder">Chart render error: ' + err + '</div>';
        return Promise.resolve();
      }}
    }}

    el.innerHTML = '';
    try {{
      return Plotly.newPlot(el, spec.data || [], layout, PLOT_CONFIG).catch(function(err) {{
        el.innerHTML = '<div class="chart-placeholder">Chart render error: ' + err + '</div>';
      }});
    }} catch (err) {{
      el.innerHTML = '<div class="chart-placeholder">Chart render error: ' + err + '</div>';
      return Promise.resolve();
    }}
  }}

  if (IS_EAGER) {{
    window.__REPORT_TOTAL__ = allIds.length;
    window.__REPORT_STATE__ = 'queued';
    let started = false;
    let cursor = 0;
    const BATCH_SIZE = 4;

    function finishEager() {{
      if (USE_RASTER && pageWrap) {{
        pageWrap.style.display = '';
        const imgs = Array.prototype.slice.call(pageWrap.querySelectorAll('.plotly-slot img'));
        const decodeAll = Promise.all(imgs.map(function(img) {{
          return img.decode ? img.decode().catch(function() {{}}) : Promise.resolve();
        }}));
        const guard = new Promise(function(resolve) {{ setTimeout(resolve, 5000); }});
        Promise.race([decodeAll, guard]).then(function() {{
          window.__REPORT_STATE__ = 'done';
          setTimeout(function() {{
            window.__REPORT_READY__ = true;
            console.log('__REPORT_READY__');
          }}, 60);
        }});
      }} else {{
        window.__REPORT_STATE__ = 'done';
        setTimeout(function() {{
          window.__REPORT_READY__ = true;
          console.log('__REPORT_READY__');
        }}, 80);
      }}
    }}

    function runNextBatch() {{
      if (typeof Plotly === 'undefined') {{
        window.__REPORT_ERROR__ = 'Plotly.js failed to load in PDF renderer.';
        console.log('__REPORT_ERROR__:' + window.__REPORT_ERROR__);
        return;
      }}
      if (cursor >= allIds.length) {{
        finishEager();
        return;
      }}
      window.__REPORT_STATE__ = 'rendering';
      const slice = allIds.slice(cursor, cursor + BATCH_SIZE);
      cursor += BATCH_SIZE;
      Promise.all(slice.map(renderOne)).then(function() {{
        window.__REPORT_DONE__ = Math.min(cursor, allIds.length);
        console.log('__REPORT_PROGRESS__:' + window.__REPORT_DONE__ + '/' + allIds.length);
        setTimeout(runNextBatch, 0);
      }}, function(err) {{
        window.__REPORT_ERROR__ = String(err);
        console.log('__REPORT_ERROR__:' + window.__REPORT_ERROR__);
      }});
    }}

    function kickOff() {{
      if (started) return;
      started = true;
      if (USE_RASTER && pageWrap) {{
        pageWrap.style.display = 'none';
      }}
      setTimeout(runNextBatch, 10);
    }}

    if (document.readyState === 'complete' || document.readyState === 'interactive') {{
      kickOff();
    }} else {{
      window.addEventListener('DOMContentLoaded', kickOff);
      window.addEventListener('load', kickOff);
    }}
  }} else {{
    if ('IntersectionObserver' in window) {{
      const observer = new IntersectionObserver(function(entries) {{
        entries.forEach(function(entry) {{
          if (entry.isIntersecting) {{
            const id = entry.target.id;
            observer.unobserve(entry.target);
            renderOne(id);
          }}
        }});
      }}, {{ rootMargin: '450px 0px' }});

      allIds.forEach(function(id) {{
        const el = document.getElementById(id);
        if (el) observer.observe(el);
      }});
    }} else {{
      allIds.forEach(renderOne);
    }}

    window.addEventListener('beforeprint', function() {{
      allIds.forEach(renderOne);
    }});
  }}
}})();
</script>
"""

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{_esc(title)}</title>
{eagerHeadShim}
{plotlyTag}
<style>
  @page {{
    size: A4 landscape;
    margin: 8mm;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 18px 22px 28px;
    background: #f4f6f9;
    color: #1f2328;
    font-family: "Segoe UI", -apple-system, BlinkMacSystemFont, Arial, sans-serif;
    font-size: 13px;
    line-height: 1.45;
  }}
  .page-wrap {{
    max-width: 1380px;
    margin: 0 auto;
  }}
  {eagerBodyCss}
  .report-header {{
    background: #ffffff;
    border: 1px solid #d8dee4;
    border-top: 4px solid #2563eb;
    border-radius: 6px;
    padding: 14px 18px;
    margin-bottom: 14px;
  }}
  .header-top {{
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    gap: 12px;
    border-bottom: 1px solid #eaeef2;
    padding-bottom: 8px;
    margin-bottom: 10px;
  }}
  .header-top h1 {{
    margin: 0;
    font-size: 20px;
    color: #111827;
  }}
  .gen-stamp {{
    color: #57606a;
    font-size: 11px;
    white-space: nowrap;
  }}
  .meta-grid {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px 20px;
    font-size: 12px;
  }}
  .meta-k {{ color: #57606a; font-weight: 600; }}
  .meta-v {{ color: #111827; }}
  .notes-box {{
    margin-top: 10px;
    padding: 8px 12px;
    background: #f8fafc;
    border-left: 3px solid #2563eb;
    border-radius: 3px;
  }}
  .notes-label {{
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    color: #2563eb;
    margin-bottom: 2px;
  }}
  .toc-box {{
    background: #ffffff;
    border: 1px solid #d8dee4;
    border-radius: 6px;
    padding: 10px 14px;
    margin-bottom: 14px;
  }}
  .toc-title {{
    font-size: 11px;
    font-weight: 700;
    color: #57606a;
    text-transform: uppercase;
    margin-bottom: 6px;
  }}
  .toc-list {{
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }}
  .toc-chip {{
    display: inline-block;
    padding: 3px 8px;
    background: #f1f5f9;
    border: 1px solid #d8dee4;
    border-radius: 4px;
    color: #1f2328;
    text-decoration: none;
    font-size: 11px;
  }}
  .toc-chip:hover {{ background: #e2e8f0; border-color: #2563eb; }}
  .test-card, .report-section {{
    background: #ffffff;
    border: 1px solid #d8dee4;
    border-radius: 6px;
    padding: 12px 16px;
    margin-bottom: 14px;
    break-inside: avoid;
    page-break-inside: avoid;
  }}
  .card-header {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    border-bottom: 1px solid #eaeef2;
    padding-bottom: 6px;
    margin-bottom: 10px;
  }}
  .card-header h2, .report-section h2 {{
    margin: 0 0 6px 0;
    font-size: 15px;
    color: #111827;
  }}
  .card-header h2 {{ margin: 0; }}
  .badge-row {{ display: flex; flex-wrap: wrap; gap: 6px; }}
  .badge {{
    display: inline-block;
    padding: 2px 8px;
    border-radius: 10px;
    font-size: 11px;
    font-weight: 600;
    background: #f1f5f9;
    color: #334155;
    border: 1px solid #cbd5e1;
  }}
  .badge-blue {{ background: #eff6ff; color: #1d4ed8; border-color: #bfdbfe; }}
  .badge-amber {{ background: #fffbeb; color: #b45309; border-color: #fde68a; }}
  .badge-purple {{ background: #f5f3ff; color: #6d28d9; border-color: #ddd6fe; }}
  .banner {{
    padding: 7px 11px;
    border-radius: 4px;
    font-size: 12px;
    margin-bottom: 10px;
  }}
  .banner-info {{ background: #eff6ff; border: 1px solid #bfdbfe; color: #1e3a8a; }}
  .banner-warn {{ background: #fffbeb; border: 1px solid #fde68a; color: #92400e; }}
  .metrics-strip {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(74px, 1fr));
    gap: 5px;
    margin-bottom: 8px;
  }}
  .metric-cell {{
    background: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 4px;
    padding: 4px 6px;
  }}
  .m-lbl {{
    font-size: 9.5px;
    color: #57606a;
    text-transform: uppercase;
    letter-spacing: 0.02em;
    white-space: nowrap;
  }}
  .m-val {{
    font-size: 12px;
    font-weight: 700;
    font-family: "Consolas", "Cascadia Mono", monospace;
    color: #111827;
    white-space: nowrap;
  }}
  .kpi-grid {{
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 10px;
    margin-bottom: 14px;
  }}
  .kpi-card {{
    background: #ffffff;
    border: 1px solid #d8dee4;
    border-radius: 6px;
    padding: 10px 12px;
  }}
  .kpi-title {{ font-size: 11px; color: #57606a; margin-bottom: 4px; }}
  .kpi-value {{
    font-size: 18px;
    font-weight: 700;
    font-family: "Consolas", "Cascadia Mono", monospace;
    color: #111827;
  }}
  .kpi-sub {{
    font-size: 11px;
    color: #57606a;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    margin-top: 2px;
  }}
  .charts-grid {{
    display: grid;
    gap: 8px;
  }}
  .charts-grid.two-col {{ grid-template-columns: 1fr 1fr; }}
  .charts-grid.one-col {{ grid-template-columns: 1fr; }}
  .charts-grid.three-bento {{ grid-template-columns: 1fr 1fr; }}
  .charts-grid.three-bento .chart-box.span-2 {{ grid-column: 1 / -1; }}
  .chart-box {{
    border: 1px solid #e5e7eb;
    border-radius: 4px;
    background: #ffffff;
    padding: 3px;
    overflow: hidden;
    break-inside: avoid;
    page-break-inside: avoid;
  }}
  .plotly-slot {{ width: 100%; }}
  .chart-placeholder {{
    height: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
    color: #94a3b8;
    font-size: 12px;
  }}
  .table-wrap {{
    overflow-x: auto;
    margin-top: 10px;
  }}
  .subtable-block {{ margin-top: 10px; }}
  .subtable-title {{
    font-size: 12px;
    font-weight: 700;
    color: #334155;
    margin-bottom: 5px;
  }}
  .table-note {{
    font-size: 11px;
    color: #64748b;
    margin-top: 4px;
  }}
  .data-table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 11.5px;
  }}
  .data-table th {{
    background: #f1f5f9;
    color: #1f2328;
    text-align: left;
    padding: 6px 8px;
    border: 1px solid #d8dee4;
    font-weight: 700;
    white-space: nowrap;
  }}
  .data-table td {{
    padding: 4px 8px;
    border: 1px solid #e5e7eb;
    white-space: nowrap;
  }}
  .data-table tbody tr:nth-child(even) {{ background: #fafbfc; }}
  .data-table.compact td, .data-table.compact th {{ padding: 4px 6px; font-size: 11px; }}
  .data-table .num {{
    text-align: right;
    font-family: "Consolas", "Cascadia Mono", monospace;
  }}
  .data-table .row-head {{ font-weight: 700; }}
  .data-table .summary-row td {{ background: #eef2f6 !important; font-weight: 700; }}
  .data-table .summary-col {{ background: #eef2f6; font-weight: 700; }}
  .st-ok {{ color: #15803d !important; font-weight: 700; }}
  .st-warn {{ color: #b45309 !important; font-weight: 700; }}
  .st-bad {{ color: #dc2626 !important; font-weight: 700; }}
  .st-blue {{ color: #1d4ed8 !important; font-weight: 700; }}
  .st-muted {{ color: #94a3b8 !important; }}

  @media print {{
    body {{ background: #ffffff; padding: 0; }}
    .no-print {{ display: none !important; }}
    .test-card, .report-section {{
      border: 1px solid #cbd5e1;
      padding: 9px 12px;
      margin-bottom: 8px;
    }}
    .test-card.allow-break,
    .report-section:has(.table-wrap) {{
      break-inside: auto;
      page-break-inside: auto;
    }}
    thead {{ display: table-header-group; }}
    tr {{ break-inside: avoid; page-break-inside: avoid; }}
  }}
</style>
</head>
<body>
<div class="page-wrap">
{bodyHtml}
</div>
{renderScript}
</body>
</html>
"""