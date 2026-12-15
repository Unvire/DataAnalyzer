import re
from typing import Any, Mapping

import pandas as pd

DEFAULT_VARIANT = 'Unknown'

SCALAR_COLUMNS = ['Site', 'Variant', 'Value', 'LSL', 'USL', 'TestDate', 'SerialNumber']
CXCY_COLUMNS = ['Site', 'Variant', 'CX', 'CY', 'Boundary', 'TestDate', 'SerialNumber']


def parseBoundaryString(boundaryString: str) -> list[tuple[float, float]]:
    parts = [float(p) for p in boundaryString.split('_')]
    if len(parts) < 8:
        raise ValueError(f'Invalid CxCy boundary string: {boundaryString}')
    x1, y1, x2, y2, x3, y3, x4, y4 = parts[:8]
    return [(x1, y1), (x2, y2), (x3, y3), (x4, y4), (x1, y1)]


def naturalSortKey(text: str) -> list[int | str]:
    parts = re.split(r'(\d+)', str(text))
    return [int(p) if p.isdigit() else p.lower() for p in parts]


def collectSortedVariants(measurements:Mapping[str, Any]|None, testNames:list[str]|None=None) -> list[str]:
    if not measurements:
        return []
    
    keys = testNames if testNames is not None else list(measurements.keys())
    found: set[str] = set()
    for name in keys:
        df = measurements.get(name)
        if df is not None and not df.empty and 'Variant' in df.columns:
            found.update(df['Variant'].dropna().astype(str).unique().tolist())
    return sorted(found, key=naturalSortKey)

def parseTestDateSeries(series: pd.Series) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(series):
        return series
    try:
        return pd.to_datetime(series, format='mixed', errors='coerce')
    except (TypeError, ValueError):
        return pd.to_datetime(series, errors='coerce')


def collectDateBounds(
    measurements: Mapping[str, pd.DataFrame] | None,
) -> tuple[pd.Timestamp | None, pd.Timestamp | None]:
    if not measurements:
        return None, None

    minTs: pd.Timestamp | None = None
    maxTs: pd.Timestamp | None = None
    for df in measurements.values():
        if df is None or df.empty or 'TestDate' not in df.columns:
            continue
        ts = parseTestDateSeries(df['TestDate']).dropna()
        if ts.empty:
            continue
        lo = ts.min()
        hi = ts.max()
        if minTs is None or lo < minTs:
            minTs = lo
        if maxTs is None or hi > maxTs:
            maxTs = hi

    return minTs, maxTs


def filterDataFrameByDateRange(
    df: pd.DataFrame,
    startTs: pd.Timestamp | None,
    endTs: pd.Timestamp | None,
    preparsedDates: pd.Series | None = None,
) -> pd.DataFrame:
    if df is None or df.empty or (startTs is None and endTs is None) or 'TestDate' not in df.columns:
        return df

    if preparsedDates is not None and df.index.isin(preparsedDates.index).all():
        ts = preparsedDates.loc[df.index]
    else:
        ts = parseTestDateSeries(df['TestDate'])

    mask = ts.notna()
    if startTs is not None:
        mask &= ts >= startTs
    if endTs is not None:
        mask &= ts <= endTs

    if bool(mask.all()):
        return df
    return df[mask]