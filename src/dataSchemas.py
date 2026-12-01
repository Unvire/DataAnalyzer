import re
from typing import Any, Mapping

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