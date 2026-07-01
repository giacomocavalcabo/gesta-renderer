"""Theme resolver: estrae i render_hints della classe + palette per applicarli al rendering.

V0.2 minimo: risolve palette named colors + render_hints per (type, subtype).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# Fallback colors per la classe `bare` o per quando un named color non esiste
_FALLBACK_COLORS = {
    "background": "#FFFFFF",
    "foreground": "#000000",
    "foreground_secondary": "#666666",
    "primary": "#888888",
    "secondary": "#AAAAAA",
    "tertiary": "#CCCCCC",
    "warning": "#AA0000",
    "neutral": "#888888",
    "state_default": "#E8E8E8",
    "water_default": "#D8E4ED",
    "border_default": "#888888",
}

# Render hints minimi di fallback per ogni (type, subtype)
_FALLBACK_RENDER_HINTS: dict[str, dict[str, dict[str, Any]]] = {
    "zone": {
        "_default": {
            "fill": "state_default",
            "fill_opacity": 0.4,
            "outline_color": "border_default",
            "outline_width": 0.5,
        }
    },
    "line": {
        "_default": {
            "stroke": "border_default",
            "stroke_width": 1.0,
        }
    },
    "marker": {
        "_default": {
            "icon": "circle",
            "size": "small",
            "color": "foreground",
        }
    },
    "label": {
        "_default": {
            "typography": {"size": "secondary", "color": "foreground"}
        }
    },
}


@dataclass
class Theme:
    """Theme risolto dalla classe (palette + render_hints + typography + layout).

    API stabile per il renderer: il renderer chiede `theme.color('primary')`,
    `theme.render_hint('zone', 'political-de-jure')`, ecc.
    """

    class_id: str  # qualified id della classe
    palette: dict[str, str] = field(default_factory=dict)
    custom_colors: dict[str, str] = field(default_factory=dict)
    typography: dict[str, Any] = field(default_factory=dict)
    render_hints: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    layout_rules: dict[str, Any] = field(default_factory=dict)

    def color(self, name_or_hex: str) -> str:
        """Risolve un riferimento a colore (named o hex) a stringa hex.

        Se è già hex (`#XXXXXX`), restituisce così com'è.
        Se è named (es. 'primary'), cerca prima in custom, poi in palette,
        poi in fallback.
        """
        if name_or_hex is None:
            return _FALLBACK_COLORS["neutral"]
        if name_or_hex.startswith("#"):
            return name_or_hex
        # Lookup in custom prima (può override base palette)
        if name_or_hex in self.custom_colors:
            return self.custom_colors[name_or_hex]
        if name_or_hex in self.palette:
            return self.palette[name_or_hex]
        if name_or_hex in _FALLBACK_COLORS:
            return _FALLBACK_COLORS[name_or_hex]
        logger.warning(f"Color '{name_or_hex}' non risolto. Fallback grigio.")
        return _FALLBACK_COLORS["neutral"]

    def render_hint(self, layer_type: str, subtype: str) -> dict[str, Any]:
        """Restituisce il render_hint per un (type, subtype).

        Fallback in cascata:
        1. render_hints[type][subtype] (specifico)
        2. _FALLBACK_RENDER_HINTS[type]["_default"]
        3. {} (vuoto, il renderer userà i suoi defaults)
        """
        per_type = self.render_hints.get(layer_type, {})
        if subtype in per_type:
            return per_type[subtype]
        fallback = _FALLBACK_RENDER_HINTS.get(layer_type, {}).get("_default", {})
        if fallback:
            logger.debug(
                f"Render hint {layer_type}/{subtype} non in classe, uso fallback minimo"
            )
        return fallback

    @property
    def background(self) -> str:
        return self.color("background")

    @property
    def density(self) -> str:
        return self.layout_rules.get("density", "medium")

    @property
    def preferred_size(self) -> tuple[int, int]:
        size = self.layout_rules.get("preferred_size", {})
        return (size.get("width", 1920), size.get("height", 1080))

    @property
    def hand_drawn(self) -> bool:
        features = self.typography.get("features", {})
        return bool(features.get("hand_drawn_filter", False))


def resolve_theme(
    class_doc: dict[str, Any],
    overrides: dict[str, Any] | None = None,
    theme_doc: dict[str, Any] | None = None,
) -> Theme:
    """Costruisce un Theme dalla classe (+ tema esplicito + override del documento).

    Args:
        class_doc: documento classe risolta (porta il tema di default).
        overrides: `overrides` del documento mappa (può sovrascrivere palette/theme).
        theme_doc: tema esplicito (`apply_theme`, campo `theme` del documento). Se dato,
            il suo skin (palette/tipografia/density) sovrascrive quello della classe.

    Returns:
        Theme.
    """
    class_id = f"{class_doc.get('namespace', '?')}/{class_doc.get('id', '?')}@{class_doc.get('version', '?')}"

    palette_data = class_doc.get("palette") or {}
    palette = {k: v for k, v in palette_data.items() if k != "custom" and isinstance(v, str)}
    custom_colors = palette_data.get("custom", {}) if isinstance(palette_data, dict) else {}

    typography = class_doc.get("typography") or {}
    render_hints = class_doc.get("render_hints") or {}
    layout_rules = class_doc.get("layout_rules") or {}

    # v0.6 — NB: il filtro hand-drawn (set_sketch_params) NON viene piu' derivato
    # automaticamente dall'asse di enunciazione. Faceva ondulare uniformemente ogni
    # bordo (zone/linee) a prescindere dalla geometria reale — comportamento non
    # voluto (Jack: "non vorrei mai quell'ondulato; le linee in base alla situazione
    # reale"). Resta attivabile SOLO esplicitamente: tema con
    # `typography.features.hand_drawn_filter: true` (es. `brace`) o override del
    # documento. Default = linee fedeli alla geometria.
    _defaults = class_doc.get("enunciation_defaults") or {}
    _over_enun = (overrides or {}).get("enunciation") or {}
    # rhetorical_economy → density (docs/themes.md §4): concentrated/accumulative maps
    # tolerate more labels; neutral ones fewer. Overrides the class static value,
    # yields to an explicit document override (applied below).
    _econ = _over_enun.get("rhetorical_economy", _defaults.get("rhetorical_economy"))
    _econ_density = {"neutral": "medium", "concentrated": "dense", "accumulative": "dense"}.get(_econ)
    if _econ_density:
        layout_rules["density"] = _econ_density

    # apply_theme: un tema esplicito (campo `theme` del documento) è lo skin scelto —
    # sovrascrive palette/tipografia/density (stile separato dal contenuto). Vince sui
    # default derivati dagli assi; cede agli override puntuali del documento (sotto).
    if theme_doc:
        _tp = theme_doc.get("palette") or {}
        if _tp:
            palette = {k: v for k, v in _tp.items() if k != "custom" and isinstance(v, str)}
            if isinstance(_tp.get("custom"), dict):
                custom_colors = _tp["custom"]
        if theme_doc.get("typography"):
            # Deep-merge: theme cosmetics (family, features, weights) win over the
            # class values, but class `sizes`/`case_*`/`letter_spacing` are preserved
            # unless the theme explicitly defines them. This prevents a theme that only
            # specifies a different font family from silently stripping all the
            # carefully-calibrated size values from the class doc.
            theme_typo = theme_doc["typography"]
            for k, v in theme_typo.items():
                if k == "sizes" and isinstance(v, dict):
                    typography.setdefault("sizes", {}).update(v)
                else:
                    typography[k] = v
        if theme_doc.get("density"):
            layout_rules["density"] = theme_doc["density"]

    # Apply overrides
    if overrides:
        theme_over = overrides.get("theme", {})
        if "accent_color" in theme_over:
            palette["primary"] = theme_over["accent_color"]
        if "background_color" in theme_over:
            palette["background"] = theme_over["background_color"]
        if "hand_drawn_filter" in theme_over:
            typography.setdefault("features", {})["hand_drawn_filter"] = theme_over["hand_drawn_filter"]
        if "density" in theme_over:
            layout_rules["density"] = theme_over["density"]
        palette_over = overrides.get("palette", {})
        if isinstance(palette_over, dict):
            palette.update({k: v for k, v in palette_over.items() if isinstance(v, str)})

    return Theme(
        class_id=class_id,
        palette=palette,
        custom_colors=custom_colors,
        typography=typography,
        render_hints=render_hints,
        layout_rules=layout_rules,
    )
