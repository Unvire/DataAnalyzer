# Data Analyzer

A PySide6 desktop application for analyzing manufacturing tester log files, evaluating statistical process capability (SPC/MSA), conducting batch yield and defect analysis (Yield & Pareto), performing multi-test cross-site comparisons (Pivot), and generating interactive HTML and vector PDF reports.

## Requirements

* Python 3.11+
* PySide6 (including PySide6-Addons / QtWebEngine)
* pandas
* numpy
* plotly
* pytest (for executing test suites)

## Launching

Run the application:

```bash
python main.pyw
```

Run test suite:

```bash
pytest
```

## Architecture and Data Flow

The project is structured into three primary layers: data ingestion & processing (`src/`), reporting engine (`src/report*.py`, `src/ui/pdfExporter.py`, `src/ui/reportCoordinator.py`), and the user interface (`src/ui/`).

### 1. Log Ingestion & Data Management

* `src/dataSchemas.py` — Column schemas for scalar measurements (`SCALAR_COLUMNS`), chromaticity coordinates (`CXCY_COLUMNS`), and the fallback product variant string (`DEFAULT_VARIANT`).
* `src/dataProcessorAbstract.py` — Base interface for log file parsers.
* `src/dataProcessorSpea.py`, `src/dataProcessorFwk.py`, `src/dataProcessorGrugliasco.py` — Dedicated log parsers for supported test platforms.
* `src/measurementEngine.py` — Core ingestion engine. Orchestrates worker processes (`multiprocessing.Pool`), handles user-initiated abort requests without corrupting previously loaded data, and compiles the global test map: `dict[testName, pd.DataFrame]`.
* `src/limitSets.py` — Detects, segments, and isolates distinct limit sets within a single test step (e.g., LED ON vs. OFF states), and performs in-limits row filtering.

### 2. Analytics & Plot Generation

* `src/siFormatter.py` — Automatic metric SI unit scaling (n, u, m, k, M) and dynamic logarithmic scale ratio detection.
* `src/processCalculator.py` — Core SPC calculations (Yield, DPMO, Fail L/H, Mean, Sigma Overall/Within, Cp, Cpk, Pp, Ppk, Ppk NP, Tol. Util., Centering, Site Delta, Skewness, Kurtosis) and presentation formatting.
* `src/plotGenerator.py` — Plotly figure generation for individual test analyses (Sequence, Capability/Histogram, Boxplot, CxCy chromaticity) with serial number highlighting and isolation.
* `src/yieldParetoAnalyzer.py` — Batch-level yield analysis (Board Yield, Measurement Yield, test summary tables, Pareto bar/cumulative defect curves, and test exclusion logic).
* `src/pivotAnalyzer.py` — Computes `Site x Test` and `Variant x Test` matrix aggregations, deviation metrics, and renders heatmaps alongside overlay comparison charts.

### 3. Reporting Engine (HTML & PDF)

* `src/reportTheme.py` — Restyles dark desktop figures into print-ready light-mode documents, converts WebGL `scattergl` traces to vector SVG `scatter`, applies Min-Max decimation preserving 100% of out-of-spec failures, and formats container-anchored legends to prevent layout collisions.
* `src/reportBuilder.py` — Multi-threaded builder compiling self-contained interactive HTML documents for Plots, Yield & Pareto, and Pivot tabs (supporting customer MSA layouts, variant breakdowns, SN traceability tables, and A4 Landscape Bento grids).
* `src/ui/pdfExporter.py` — Headless report generation worker (`ReportGenerationWorker`) and vector PDF printer (`PdfReportExporter`) using an offscreen `QWebEngineView`.
* `src/ui/reportCoordinator.py` — Orchestrates file save dialogs, modal progress indicators, cancellation signals, and sequential HTML-to-PDF export pipelines.

### 4. User Interface (`src/ui/`)

* `mainWindow.py` — Central application window (`DataAnalyzerWindow`). Integrates `MeasurementEngine`, `SidebarPanel`, `WorkspacePanel`, `ReportCoordinator`, `ThemeManager`, and the bottom status bar containing loading progress, the Abort button, and the Dark/Light theme toggle.
* `themeManager.py` — Application-wide theme singleton managing persistent Dark/Light states via `QSettings`, system `QPalette`, centralized QSS rules, and live desktop Plotly figure restyling.
* `workers.py` — Background `QThread` workers for log ingestion (`LogLoaderWorker`) and batch yield calculation (`YieldAnalysisWorker`).
* `widgets/sidebarPanel.py` — Platform selector, directory picker, test list navigation, and embedded `StatsPanel`.
* `widgets/statsPanel.py` — Grid displaying process metrics with dynamic status thresholds and the diagnostic documentation modal (`StatsGuideDialog`).
* `widgets/workspacePanel.py` — Workspace tab container: `Plots`, `Yield & Pareto`, `Pivot & Multi-Test`, and `Raw data`.
* `widgets/plotlyView.py` — Embedded `QWebEngineView` chart component with interactive point-inspection cards, clipboard PNG export, and lazy theme re-rendering for background tabs.
* `widgets/yieldParetoTab.py` — Yield dashboard featuring KPI summary cards, interactive Pareto charts, noise-test exclusion controls, and direct drill-downs to the `Plots` tab.
* `widgets/pivotTab.py` — Multi-test matrix dashboard featuring Heatmap and Overlay views with Shift+Click multi-selection.
* `widgets/reportDialogs.py` — Tab-specific configuration dialogs for report exports, supporting range selection (`Shift + Click`).
* `widgets/dataTableModel.py` — Generic `QAbstractTableModel` supporting text search, regex expressions, SI numeric ranges, and timestamp filtering.
* `widgets/exportActionsBar.py` — Unified toolbar providing "Copy plot", "Export CSV", and "Generate report" actions.
* `widgets/folderBrowserDialog.py` — Custom directory selector with real-time file matching validation.

## Key Features

* Multiple log formats supported (SPEA + different Teststand types) with incremental directory appending and safe, non-blocking loading aborts.
* Multi-dimensional filtering by Test Site, Product Variant, Specification Limit Set, and Serial Number (golden unit isolation).
* Deep single-test diagnostics (Sequence run charts, Capability histograms, Boxplots, and LED CxCy bin diagrams) plus interactive raw data filtering and CSV exports.
* Batch yield monitoring with noise-step exclusions and instant test drill-down.
* Multi-test matrix analytics (Site/Variant heatmaps, deviation metrics, and overlay comparison traces).
* Report generation producing standalone interactive HTML files and vector-based A4 Landscape PDFs.
* Real-time Dark and Light theme switching with complete state persistence.

## Testing

The `tests/` directory contains unit and integration test suites covering calculations, batch analyzers, the reporting pipeline, modal dialogs, and the theme management system.