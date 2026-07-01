"""Rendering utilities: color math, geometry simplification, typography helpers."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, TYPE_CHECKING

import matplotlib.font_manager as fm
import numpy as np
from shapely.geometry.base import BaseGeometry

if TYPE_CHECKING:
    from gesta_renderer.theme_resolver import Theme

logger = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────

# Palette qualitativa per l'encoding `color` categoriale del data-layer (Bertin
# §B.12: il colore è selettivo fino a ~7-8 tinte). Hue mute, coerenti con
# l'estetica continentale. Assegnate per ordine di apparizione (deterministico).
_QUALITATIVE_PALETTE = [
    "#8B2E3F",  # muted red
    "#3A5A8B",  # muted blue
    "#5A8B5A",  # muted green
    "#B5852A",  # ochre
    "#6B4A7A",  # muted purple
    "#2A7A7A",  # teal
    "#A0552A",  # terracotta
    "#4A4A4A",  # graphite
]

# Intervallo di area (punti²) per il graduated-symbol dell'encoding `size`.
_GRADUATED_AREA_MIN = 40.0
_GRADUATED_AREA_MAX = 420.0

# Intervallo di stroke-width (pt) per le linee graduate dell'encoding `size`.
_GRADUATED_STROKE_MIN = 0.8
_GRADUATED_STROKE_MAX = 4.5

_SIMPLIFY_AUTO_THRESHOLD = 15  # feature count oltre cui la semplificazione scatta in auto


# ── Font registration ─────────────────────────────────────────────────────────

def _register_bundled_fonts() -> None:
    """Registra i font OFL bundled in matplotlib.

    Le classi gesta-core fanno riferimento a Inter, Cormorant Garamond, Cinzel
    (alternative open-source a Trajan Pro). Senza bundle, matplotlib fa fallback
    silenzioso al primo font di sistema disponibile (Helvetica/Georgia su macOS,
    DejaVu su Linux), rendendo il render *non riproducibile cross-platform* e
    annullando la distintività visiva delle classi. Bundling + registrazione
    al module load garantiscono lo stesso rendering ovunque.
    """
    fonts_dir = Path(__file__).parent / "fonts"
    if not fonts_dir.exists():
        return
    for font_path in fonts_dir.glob("*.ttf"):
        try:
            fm.fontManager.addfont(str(font_path))
        except Exception as e:  # noqa: BLE001
            logger.debug(f"Skip font {font_path.name}: {e}")


_register_bundled_fonts()


# ── Color math ────────────────────────────────────────────────────────────────

def _graduated_area(value: float, vmin: float, vmax: float) -> float:
    """Mappa lineare value∈[vmin,vmax] → area∈[MIN,MAX] (proportional symbol)."""
    if vmax <= vmin:
        return (_GRADUATED_AREA_MIN + _GRADUATED_AREA_MAX) / 2
    t = (value - vmin) / (vmax - vmin)
    return _GRADUATED_AREA_MIN + t * (_GRADUATED_AREA_MAX - _GRADUATED_AREA_MIN)


def _graduated_stroke(value: float, vmin: float, vmax: float) -> float:
    """Mappa lineare value∈[vmin,vmax] → stroke_width∈[MIN,MAX] (graduated line)."""
    if vmax <= vmin:
        return (_GRADUATED_STROKE_MIN + _GRADUATED_STROKE_MAX) / 2
    t = (value - vmin) / (vmax - vmin)
    return _GRADUATED_STROKE_MIN + t * (_GRADUATED_STROKE_MAX - _GRADUATED_STROKE_MIN)


def _hex_to_rgb(h: str) -> tuple[float, float, float]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _lerp_rgb(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def _sequential_color(value: float, vmin: float, vmax: float, base_hex: str) -> str:
    """Rampa sequenziale chiaro→scuro su una tinta base (choropleth quantitativo).

    Bertin §B.12: il VALORE (chiaro→scuro) è la variabile corretta per dati
    quantitativi/ordinati. value∈[vmin,vmax] → tinta da una versione molto chiara
    (t=0) a una leggermente scurita (t=1) della base.
    """
    t = 0.5 if vmax <= vmin else (value - vmin) / (vmax - vmin)
    base = _hex_to_rgb(base_hex)
    light = _lerp_rgb(base, (255, 255, 255), 0.82)
    dark = _lerp_rgb(base, (0, 0, 0), 0.15)
    rgb = _lerp_rgb(light, dark, t)
    return "#%02x%02x%02x" % tuple(int(round(c)) for c in rgb)


# Rampa sequenziale calda "editoriale" — DEFAULT del choropleth quantitativo.
# crema → ocra → ruggine. Scelta di Jack (2026-06-17): massimo contrasto sul fondo
# continentale crema e coerenza con i fill categoriali terrosi (palette Vienna/Caucaso).
# La monocromia blu/viola derivata da theme.primary impastava i gradini → questa
# rampa a 3 ancore separa nettamente low/mid/high.
_WARM_RAMP: list[tuple[float, str]] = [
    (0.00, "#efe2c4"),  # crema (low) — quasi il background, "poco/zero"
    (0.50, "#cf9a3a"),  # ocra (mid)
    (1.00, "#8a2f24"),  # ruggine profonda (high) — massimo "ink"
]


def _warm_sequential_color(value: float, vmin: float, vmax: float) -> str:
    """Rampa sequenziale calda crema→ocra→ruggine (default choropleth quantitativo).

    Bertin §B.12: il valore (chiaro→scuro) resta la variabile corretta; qui la
    progressione passa anche per la tinta (giallo→rosso) per allargare il contrasto
    percepito tra le classi su fondo crema. Lerp lineare a tratti tra gli anchor.
    """
    t = 0.5 if vmax <= vmin else (value - vmin) / (vmax - vmin)
    t = max(0.0, min(1.0, t))
    for (t0, c0), (t1, c1) in zip(_WARM_RAMP, _WARM_RAMP[1:]):
        if t <= t1:
            seg = 0.0 if t1 <= t0 else (t - t0) / (t1 - t0)
            rgb = _lerp_rgb(_hex_to_rgb(c0), _hex_to_rgb(c1), seg)
            return "#%02x%02x%02x" % tuple(int(round(c)) for c in rgb)
    return _WARM_RAMP[-1][1]


# Palette canoniche per bipolar (freddo-neutro-caldo).
# Neutro = crema chiara (fa da "zero" visivo senza essere bianco puro).
_BIPOLAR_COLD_HEX = "#4477bb"   # blu-acciaio
_BIPOLAR_NEUTRAL_HEX = "#f5f0e8"  # crema (≈ background continentale)
_BIPOLAR_WARM_HEX = "#cc4444"   # rosso-mattone


def _bipolar_color(
    value: float,
    vmin: float,
    vmax: float,
    midpoint: float,
    cold_hex: str = _BIPOLAR_COLD_HEX,
    neutral_hex: str = _BIPOLAR_NEUTRAL_HEX,
    warm_hex: str = _BIPOLAR_WARM_HEX,
) -> str:
    """Rampa divergente (bipolare) freddo→neutro→caldo.

    Bertin §B.12: il valore (chiaro→scuro) è adatto a dati quantitativi con un
    punto di equilibrio naturale (es. bilancia commerciale, crescita GDP rispetto
    alla media, indice di coesione politica con punto zero).

    value < midpoint → lerp(cold, neutral, t) con t = (value-vmin)/(midpoint-vmin)
    value > midpoint → lerp(neutral, warm, t) con t = (value-midpoint)/(vmax-midpoint)
    value == midpoint → neutral
    """
    cold = _hex_to_rgb(cold_hex)
    neutral = _hex_to_rgb(neutral_hex)
    warm = _hex_to_rgb(warm_hex)

    if vmax <= vmin:
        rgb = neutral
    elif value <= midpoint:
        span = midpoint - vmin
        t = 0.0 if span <= 0 else (value - vmin) / span
        rgb = _lerp_rgb(cold, neutral, t)
    else:
        span = vmax - midpoint
        t = 0.0 if span <= 0 else (value - midpoint) / span
        rgb = _lerp_rgb(neutral, warm, t)

    return "#%02x%02x%02x" % tuple(int(round(c)) for c in rgb)


# ── Choropleth classification (§B.10) ─────────────────────────────────────────

#: Metodi di classificazione supportati nativamente (no dep esterne).
_CHOROPLETH_METHODS = frozenset(
    {"natural-breaks", "equal-interval", "quantile", "manual", "unclassified"}
)


def _jenks_breaks(data: list[float], n_classes: int) -> list[float]:
    """Fisher-Jenks natural breaks (DP esatta che minimizza la SSD intra-classe).

    Equivalente all'ottimo di Jenks senza dipendere da `jenkspy`/`mapclassify`.
    O(k·n²) — adatto a choropleth di authoring (decine di membri), non a tabelle
    da migliaia di righe (per quelle c'è il path `data-layer` con `quantile`).

    Returns:
        Lista di `k` upper-bound di classe ordinati; l'ultimo è max(data).
    """
    import numpy as np

    vals = sorted(float(x) for x in data)
    n = len(vals)
    k = max(2, min(int(n_classes), n))
    if n <= k:
        return vals[:]  # ogni valore è la sua classe

    a = np.asarray(vals, dtype=float)
    pref = np.concatenate([[0.0], np.cumsum(a)])
    pref2 = np.concatenate([[0.0], np.cumsum(a * a)])

    def ssd(i: int, j: int) -> float:
        """Sum of squared deviations del segmento half-open data[i:j]."""
        cnt = j - i
        if cnt <= 0:
            return 0.0
        s = pref[j] - pref[i]
        s2 = pref2[j] - pref2[i]
        return float(s2 - s * s / cnt)

    inf = float("inf")
    dp = [[inf] * (n + 1) for _ in range(k + 1)]
    arg = [[0] * (n + 1) for _ in range(k + 1)]
    dp[0][0] = 0.0
    for c in range(1, k + 1):
        for j in range(c, n + 1):
            for i in range(c - 1, j):
                cost = dp[c - 1][i] + ssd(i, j)
                if cost < dp[c][j]:
                    dp[c][j] = cost
                    arg[c][j] = i

    breaks: list[float] = []
    j = n
    for c in range(k, 0, -1):
        i = arg[c][j]
        breaks.append(vals[j - 1])
        j = i
    breaks.reverse()
    return breaks


def _class_breaks(
    values: list[float],
    method: str,
    n_classes: int,
    manual_breaks: list[float] | None = None,
) -> list[float]:
    """Upper-bound delle classi per un choropleth quantitativo classificato.

    `method`: natural-breaks | equal-interval | quantile | manual | unclassified.
    `manual` usa `manual_breaks` (campo `scheme.breaks`) come upper-bound espliciti;
    se assenti, ricade su equal-interval. Metodi ignoti → equal-interval.
    Tutti i valori uguali → una sola classe.
    """
    import numpy as np

    vals = sorted(float(v) for v in values)
    if not vals:
        return []
    vmin, vmax = vals[0], vals[-1]
    k = max(2, min(int(n_classes), 9))
    if vmin == vmax:
        return [vmax]

    if method == "manual" and manual_breaks:
        b = sorted(float(x) for x in manual_breaks)
        # Garantisce che l'ultima classe copra il massimo (upper-bound aperto in alto).
        if b[-1] < vmax:
            b = b + [vmax]
        return b
    if method == "quantile":
        return [float(np.quantile(vals, (i + 1) / k)) for i in range(k)]
    if method == "natural-breaks":
        return _jenks_breaks(vals, k)
    # equal-interval, manual-senza-breaks, unclassified-binned, fallback
    step = (vmax - vmin) / k
    return [vmin + step * (i + 1) for i in range(k)]


def _class_index(value: float, breaks: list[float]) -> int:
    """Indice di classe (0-based) del `value` dati gli upper-bound `breaks`."""
    for i, b in enumerate(breaks):
        if value <= b:
            return i
    return len(breaks) - 1




# ── Geometry simplification ───────────────────────────────────────────────────

def _simplify_zone_geometries(
    geoms: dict[str, BaseGeometry],
    tolerance: float = 1.0,
    algorithm: str = "vw",
) -> dict[str, BaseGeometry]:
    """Semplificazione topology-preserving di una collezione di geometrie zone (§A.5).

    Usa `topojson` (VW pesato di default) per preservare i confini condivisi tra
    poligoni adiacenti — requisito critico per choropleth a molti paesi.
    Fallback a Shapely `simplify()` (non topology-preserving) se topojson non è
    disponibile. Fallback a input invariato in caso di eccezione.
    """
    if not geoms:
        return geoms

    try:
        import geopandas as gpd  # già dep del renderer
        import topojson  # noqa: F401 — import check
    except ImportError:
        logger.debug("topojson non disponibile: fallback a Shapely simplify (non topology-preserving).")
        return {k: g.simplify(tolerance, preserve_topology=True) for k, g in geoms.items()}

    try:
        keys = list(geoms.keys())
        gdf = gpd.GeoDataFrame({"_id": keys, "geometry": [geoms[k] for k in keys]}, crs="EPSG:4326")
        topo = topojson.Topology(gdf, prequantize=200)
        simplified = topo.toposimplify(
            epsilon=tolerance,
            simplify_algorithm=algorithm,
            simplify_with="simplification",
            prevent_oversimplify=True,
        )
        result_gdf = simplified.to_gdf()
        if "_id" not in result_gdf.columns and result_gdf.index.name == "_id":
            result_gdf = result_gdf.reset_index()
        result = {}
        for _, row in result_gdf.iterrows():
            row_id = row.get("_id")
            if row_id in geoms and row.geometry is not None and not row.geometry.is_empty:
                result[row_id] = row.geometry
            elif row_id in geoms:
                result[row_id] = geoms[row_id]
        for k in keys:
            if k not in result:
                result[k] = geoms[k]
        return result
    except Exception as e:  # noqa: BLE001
        logger.warning("Semplificazione topologica fallita (%s): uso geometrie originali.", e)
        return geoms


# ── Legend formatting ─────────────────────────────────────────────────────────

def _format_legend_value(v: float) -> str:
    """Formatta un valore numerico per l'etichetta della colorbar."""
    if v == round(v):
        return f"{int(round(v))}"
    if abs(v) < 10:
        return f"{v:.1f}"
    return f"{v:.0f}"


# ── Typography helpers ────────────────────────────────────────────────────────

def _parse_font_family(spec: str) -> list[str]:
    """Parse di una CSS-like font family string in lista per matplotlib."""
    if not spec:
        return ["serif"]
    return [f.strip().strip("'\"") for f in spec.split(",") if f.strip()]


def _text_halo(theme: "Theme", fontsize: float = 10.0) -> list:
    """Path-effects "alone" (halo/casing) per ogni label map-proper.

    Onora cartographic-canon §B.8 (contrasto / leggibilità). L'alone è del
    colore di sfondo del tema, scalato sulla font-size. Pattern stabilito
    empiricamente in D8.1-fix4-quater (alone bianco sottile, niente shape,
    continental-editorial-style).
    """
    from matplotlib.patheffects import Normal, withStroke

    if not theme.layout_rules.get("label_halo", True):
        return []

    linewidth = max(1.6, fontsize * 0.22)
    return [
        withStroke(linewidth=linewidth, foreground=theme.color("background")),
        Normal(),
    ]
