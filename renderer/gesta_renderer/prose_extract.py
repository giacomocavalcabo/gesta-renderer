"""Prose → editable DSL draft (C2 / §12.2).

The extractor does NOT produce a finished, accurate map — it produces a **valid
DSL draft** whose nodes carry their confidence and source span in the existing
`source` field, so the draft *renders* and the user corrects it conversationally
through the typed operations (ADR 0015). This drops the bar from "accurate
historical GIS" to "honest, correctable first draft" (docs/punti-aperti §12.2).

Three constraints (by design):
  1. Output is a draft DSL doc, not a map — every generated layer is provenance-
     stamped with `source: {note: "estratto da prosa (confidenza N%) — '<span>'"}`.
  2. Place names resolve via the entity layer (`entity:geo:name:` online, or
     `entity:whg:name:` for historical) — the extractor does NOT invent coordinates.
  3. Everything uncertain is explicitly low-confidence, never silently authoritative.

The `extractor` is pluggable: an LLM-backed one (Studio/Gemini) or the built-in
`keyword_extractor` heuristic (offline, deterministic — used for tests and as a
zero-dependency baseline). Both return a list of RawNode dicts; the assembler
turns them into the DSL.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import re
from typing import Any, Callable

# A RawNode is a plain dict the extractor emits:
#   {"kind": "marker"|"line", "confidence": 0..1, "span": "<source sentence>",
#    marker: "place": str, "label": str?
#    line:   "from": str, "to": str, "label": str? }
RawNode = dict[str, Any]
Extractor = Callable[[str], list[RawNode]]

# Parole comuni che NON sono toponimi anche se capitalizzate (inizio frase, ecc.).
_STOP = {
    "Il", "La", "Lo", "Le", "Gli", "I", "Un", "Una", "Uno", "Durante", "Dopo", "Prima",
    "Mentre", "Quando", "Nel", "Nella", "Nei", "Negli", "Questa", "Questo", "Ogni",
    "Poi", "Infine", "Quindi", "Allora", "Inoltre", "Tuttavia", "Anche", "Così", "Ora",
    "Successivamente", "Intanto", "Oggi", "Ieri", "Domani", "Qui", "Là", "Secondo",
    "Da", "Verso", "Presso", "Tra", "Fra", "Per", "Con", "Su", "Di", "Vicino",
    "The", "A", "An", "In", "On", "During", "After", "Before", "While", "When", "From", "To",
    "Then", "Finally", "Later", "Meanwhile", "Today", "Also", "However", "Thus",
}
# Verbi/relazioni direzionali → una `line` (sorgente → destinazione).
_REL = re.compile(
    r"\b([A-Z][\w'àèéìòù-]+(?:\s+[A-Z][\w'àèéìòù-]+)*)\s+"
    r"(?:→|->|sostiene|rifornisce|attacca|verso|collega(?:\s+a)?|"
    r"supports|supplies|attacks|towards?|links?\s+to)\s+"
    r"([A-Z][\w'àèéìòù-]+(?:\s+[A-Z][\w'àèéìòù-]+)*)"
)
# "da X a/verso Y" / "from X to Y"
_FROM_TO = re.compile(
    r"\b(?:da|from)\s+([A-Z][\w'àèéìòù-]+(?:\s+[A-Z][\w'àèéìòù-]+)*)\s+"
    r"(?:a|verso|fino a|to)\s+([A-Z][\w'àèéìòù-]+(?:\s+[A-Z][\w'àèéìòù-]+)*)"
)
_PLACE = re.compile(r"\b([A-Z][\w'àèéìòù-]+(?:\s+[A-Z][\w'àèéìòù-]+)*)")


def _sentences(prose: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?;\n])\s+", prose) if s.strip()]


def _clean_place(name: str) -> str | None:
    """Toglie stopword in testa a un toponimo multi-parola (es. 'Infine Babilonia'
    → 'Babilonia', 'Da Pella' → 'Pella'). None se resta vuoto o un articolo+apostrofo."""
    if re.match(r"^[A-Za-z]{1,4}'", name):
        return None
    words = name.split()
    while words and words[0] in _STOP:
        words.pop(0)
    return " ".join(words) if words else None


def keyword_extractor(prose: str) -> list[RawNode]:
    """Heuristic, offline baseline: capitalized toponyms → markers; directional
    relations → lines. Confidence is modest by construction (it's a heuristic).

    NOT accurate — it's the zero-dependency draft generator; an LLM extractor
    replaces it for quality, same RawNode contract.
    """
    nodes: list[RawNode] = []
    seen_places: set[str] = set()
    for sent in _sentences(prose):
        # 1) relations → lines (higher-signal than bare place mentions)
        for rx, conf in ((_FROM_TO, 0.55), (_REL, 0.5)):
            for m in rx.finditer(sent):
                a, b = _clean_place(m.group(1)), _clean_place(m.group(2))
                if not a or not b:
                    continue
                nodes.append({"kind": "line", "from": a, "to": b, "confidence": conf, "span": sent})
                seen_places.update((a, b))
        # 2) remaining capitalized toponyms → markers (lower confidence)
        for m in _PLACE.finditer(sent):
            name = _clean_place(m.group(1))
            if not name or name in seen_places:
                continue
            seen_places.add(name)
            nodes.append({"kind": "marker", "place": name, "confidence": 0.4, "span": sent})
    return nodes


# ── LLM extractor (drop-in per qualità; usato dallo Studio con Gemini/Claude) ──

EXTRACTION_PROMPT = """Sei un estrattore di entità geografiche da prosa geopolitica/storica.
Dato il TESTO, emetti SOLO un array JSON di nodi (niente prosa, niente markdown).
Ogni nodo è uno di:
  {"kind":"marker","place":"<toponimo reale>","confidence":<0..1>,"span":"<frase fonte>"}
  {"kind":"line","from":"<toponimo>","to":"<toponimo>","label":"<relazione, opz>","confidence":<0..1>,"span":"<frase fonte>"}
Regole:
- Un marker è un luogo PUNTUALE: città, paese (town), base militare, porto, stretto, sito specifico.
- NON emettere marker per AREE: stati/paesi (Russia, Siria, Turchia), regioni (Mediterraneo orientale),
  mari/oceani/golfi (Mar Nero, Mediterraneo, Golfo Persico). Sono superfici, non punti.
- NON concetti astratti ("Guerra Fredda", "influenza", "NATO").
- Una relazione direzionale ("X sostiene/attacca/rifornisce Y", "da X a Y") → un nodo line, ancorato a
  luoghi PUNTUALI. Se la relazione cita un paese, ancórala alla città/capitale pertinente nel testo
  (es. "la Russia sostiene…" da una città russa citata, altrimenti Mosca).
- `confidence` onesta: bassa (0.3-0.5) se incerto o inferito. NON inventare coordinate.

TESTO:
{prose}
"""


def _parse_json_nodes(text: str) -> list[RawNode]:
    """Estrae l'array JSON dei nodi dalla risposta LLM, tollerante a fence/prosa."""
    import json
    t = text.strip()
    if "```" in t:  # rimuovi eventuali fence
        m = re.search(r"```(?:json)?\s*(.+?)\s*```", t, re.DOTALL)
        if m:
            t = m.group(1).strip()
    start = t.find("[")
    if start == -1:
        return []
    try:
        data = json.loads(t[start:])
    except Exception:  # noqa: BLE001
        return []
    return [n for n in data if isinstance(n, dict) and n.get("kind") in ("marker", "line")]


def llm_extractor(generate: Callable[[str], str]) -> Extractor:
    """Avvolge una callable LLM (`generate(prompt) -> testo`) in un Extractor.

    Lo Studio passa il proprio client (Gemini/Claude); il contratto RawNode è lo
    stesso dell'euristico, quindi è un drop-in di qualità per `extract_to_draft`.
    """
    def _extract(prose: str) -> list[RawNode]:
        return _parse_json_nodes(generate(EXTRACTION_PROMPT.replace("{prose}", prose)))
    return _extract


# ── Robustness layers (literature-grounded) ───────────────────────────────────
# Recognition false-positives ("BRIEFING", "Presenza") and LLM non-determinism are
# the weak link (GPT-NER arXiv:2304.10428; self-consistency Wang et al.). These run
# only once, at the extraction snapshot — never at render time — so the extra LLM
# cost is paid once and baked into the draft (ADR 0019).

def _node_key(node: RawNode) -> tuple:
    """Canonical identity for voting/dedup: marker by place, line by (from, to)."""
    if node.get("kind") == "marker":
        return ("m", str(node.get("place", "")).strip().lower())
    return ("l", str(node.get("from", "")).strip().lower(), str(node.get("to", "")).strip().lower())


def self_consistent_extractor(base: Extractor, *, runs: int = 3, min_votes: int = 2) -> Extractor:
    """Run `base` `runs` times, keep only nodes appearing in ≥ `min_votes` runs
    (self-consistency / majority vote). Tames LLM non-determinism: a title word grabbed
    in 1/3 runs is dropped, a real toponym in 3/3 survives. Confidence is scaled by the
    vote fraction so flakier nodes read as less certain. runs=1 → no-op (deterministic).
    """
    if runs <= 1:
        return base

    def _extract(prose: str) -> list[RawNode]:
        votes: dict[tuple, int] = {}
        best: dict[tuple, RawNode] = {}
        order: list[tuple] = []
        for _ in range(runs):
            seen: set[tuple] = set()
            for nd in base(prose):
                k = _node_key(nd)
                if k not in best:
                    order.append(k)
                    best[k] = nd
                elif nd.get("confidence", 0) > best[k].get("confidence", 0):
                    best[k] = nd
                if k not in seen:
                    votes[k] = votes.get(k, 0) + 1
                    seen.add(k)
        out: list[RawNode] = []
        for k in order:
            if votes[k] < min_votes:
                continue
            nd = dict(best[k])
            nd["confidence"] = round(float(nd.get("confidence", 0.5)) * votes[k] / runs, 3)
            out.append(nd)
        return out
    return _extract


_VERIFY_PROMPT = """Sei un revisore di un'estrazione geografica. Dato il TESTO e una lista
numerata di CANDIDATI estratti, per OGNI candidato decidi se è davvero un LUOGO GEOGRAFICO
nominato nel testo (città, paese, stato, regione, base, porto, stretto, mare, fiume) — NON un
titolo/intestazione del documento, un nome comune, un concetto astratto, una sigla o un errore.
Rispondi SOLO con un array JSON di booleani, stesso ordine e stessa lunghezza dei candidati,
es. [true, false, true].

TESTO:
{prose}

CANDIDATI:
{candidates}
"""


def _parse_json_bools(text: str) -> list[bool]:
    import json
    t = text.strip()
    if "```" in t:
        m = re.search(r"```(?:json)?\s*(.+?)\s*```", t, re.DOTALL)
        if m:
            t = m.group(1).strip()
    start = t.find("[")
    if start == -1:
        return []
    try:
        data = json.loads(t[start:])
    except Exception:  # noqa: BLE001
        return []
    return [bool(x) for x in data] if isinstance(data, list) else []


def llm_verifier(generate: Callable[[str], str]) -> Callable[[list[RawNode], str], list[RawNode]]:
    """A verification pass (GPT-NER self-verification): ask the LLM yes/no whether each
    extracted candidate is really a place named in the text, drop the no's. One batched
    call for all candidates. Best-effort: on any parse/length mismatch it keeps all nodes
    (verification must never silently empty a draft).
    """
    def _verify(nodes: list[RawNode], prose: str) -> list[RawNode]:
        if not nodes:
            return nodes
        cands = []
        for nd in nodes:
            if nd.get("kind") == "marker":
                cands.append(str(nd.get("place", "")))
            else:
                cands.append(f'{nd.get("from", "")} → {nd.get("to", "")}')
        listing = "\n".join(f"{i + 1}. {c}" for i, c in enumerate(cands))
        prompt = _VERIFY_PROMPT.replace("{prose}", prose[:8000]).replace("{candidates}", listing)
        try:
            verdicts = _parse_json_bools(generate(prompt))
        except Exception:  # noqa: BLE001
            return nodes
        if len(verdicts) != len(nodes):
            return nodes
        return [nd for nd, ok in zip(nodes, verdicts) if ok]
    return _verify


def source_fingerprint(text: str) -> dict[str, Any]:
    """Hash + conteggio caratteri di una fonte — per pinning/provenienza/storage.

    La fonte è content-addressed: stesso testo → stesso hash → riproducibilità.
    """
    h = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return {"hash": f"sha256:{h[:32]}", "char_count": len(text)}


def _iter_coordinates(doc: dict[str, Any]):
    """Yield ogni [lon, lat] materializzato nel documento (marker e ancore di linea)."""
    def _ok(c):
        return (
            isinstance(c, (list, tuple)) and len(c) == 2
            and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in c)
        )

    for layer in ((doc.get("map_region") or {}).get("layers")) or []:
        if not isinstance(layer, dict):
            continue
        pos = layer.get("position")
        if isinstance(pos, dict) and _ok(pos.get("coordinates")):
            yield list(pos["coordinates"])
        geom = layer.get("geometry")
        if isinstance(geom, dict):
            for k in ("anchor_start", "anchor_end"):
                a = geom.get(k)
                if isinstance(a, dict) and _ok(a.get("coordinates")):
                    yield list(a["coordinates"])
            for c in geom.get("coordinates") or []:
                if _ok(c):
                    yield list(c)


def fit_extent_to_coordinates(
    doc: dict[str, Any], *, pad_frac: float = 0.15, min_pad: float = 1.5
) -> dict[str, Any]:
    """Inquadra il basemap sul bounding box dei punti materializzati (+ padding).

    Mutates and returns `doc`. No-op finché i toponimi non sono geocodati (nessuna
    coordinata da cui calcolare il riquadro): è pensata per girare DOPO il geocoding.
    Il padding è una frazione dello span (min `min_pad` gradi) così un punto singolo
    o un cluster stretto non risultano iper-zoomati.
    """
    pts = list(_iter_coordinates(doc))
    if not pts:
        return doc
    lons = [p[0] for p in pts]
    lats = [p[1] for p in pts]
    pad_lon = max((max(lons) - min(lons)) * pad_frac, min_pad)
    pad_lat = max((max(lats) - min(lats)) * pad_frac, min_pad)
    bbox = [
        round(max(min(lons) - pad_lon, -180.0), 4),
        round(max(min(lats) - pad_lat, -90.0), 4),
        round(min(max(lons) + pad_lon, 180.0), 4),
        round(min(max(lats) + pad_lat, 90.0), 4),
    ]
    extent = ((doc.setdefault("map_region", {})).setdefault("basemap", {})).setdefault("extent", {})
    extent["bbox"] = bbox
    return doc


def chunk_text(text: str, max_chars: int = 8000) -> list[str]:
    """Spezza un testo lungo in chunk <= max_chars, sui confini di paragrafo
    (e, se serve, di frase) — per scalare l'estrazione su fonti grandi.
    """
    if len(text) <= max_chars:
        return [text] if text.strip() else []
    units = re.split(r"\n\s*\n", text)  # paragrafi
    chunks: list[str] = []
    buf = ""
    for u in units:
        u = u.strip()
        if not u:
            continue
        if len(u) > max_chars:  # paragrafo enorme → spezza per frase
            for s in _sentences(u):
                if len(buf) + len(s) + 1 > max_chars and buf:
                    chunks.append(buf); buf = ""
                buf = (buf + " " + s).strip()
        elif len(buf) + len(u) + 2 > max_chars and buf:
            chunks.append(buf); buf = u
        else:
            buf = (buf + "\n\n" + u).strip()
    if buf:
        chunks.append(buf)
    return chunks


def _dedup(nodes: list[RawNode]) -> list[RawNode]:
    """Unisce nodi duplicati tra chunk: marker per `place`, line per `(from,to)`,
    tenendo la confidenza più alta. Preserva l'ordine di prima apparizione."""
    best_m: dict[str, RawNode] = {}
    best_l: dict[tuple[str, str], RawNode] = {}
    order: list[Any] = []
    for nd in nodes:
        if nd["kind"] == "marker":
            k = nd["place"]
            if k not in best_m:
                order.append(("m", k))
            if k not in best_m or nd.get("confidence", 0) > best_m[k].get("confidence", 0):
                best_m[k] = nd
        else:
            k = (nd["from"], nd["to"])
            if k not in best_l:
                order.append(("l", k))
            if k not in best_l or nd.get("confidence", 0) > best_l[k].get("confidence", 0):
                best_l[k] = nd
    return [best_m[k] if t == "m" else best_l[k] for t, k in order]


def _source(confidence: float, span: str, source_hash: str | None = None) -> dict[str, Any]:
    pct = int(round(confidence * 100))
    short = (span[:80] + "…") if len(span) > 80 else span
    note = f"estratto automaticamente (confidenza {pct}%) — «{short}»"
    if source_hash:
        note += f" [fonte {source_hash}]"
    return {
        "name": "estrazione da prosa (bozza)",
        "note": note,
        "accessed": _dt.date.today().isoformat(),
    }


def _entity_ref(place: str, historical: bool) -> str:
    prefix = "entity:whg:name:" if historical else "entity:geo:name:"
    return prefix + place


def extract_to_draft(
    prose: str,
    *,
    extractor: Extractor = keyword_extractor,
    class_id: str = "gesta-core/continental-narrative@1.0",
    title: str = "Bozza da prosa",
    historical: bool = False,
    doc_id: str = "draft-from-prose",
    max_chars_per_chunk: int = 8000,
    source_name: str | None = None,
    min_confidence: float | None = None,
    verifier: Callable[[list[RawNode], str], list[RawNode]] | None = None,
) -> dict[str, Any]:
    """Return a DRAFT DSL map document (dict) extracted from `prose`.

    Long sources are chunked (paragraph/sentence boundaries) and the extracted
    nodes deduped, so the same engine scales from a sentence to a long document.
    Each layer is provenance-stamped (`source`) with its confidence, source span,
    and the source content hash. Place names become `entity:geo:name:` (or
    `entity:whg:name:` if historical) — materialised by `gesta geocode`/WHG. The
    draft is valid DSL: it renders, and the user corrects it via typed operations.
    """
    source_hash = source_fingerprint(prose)["hash"] if prose.strip() else None
    raw: list[RawNode] = []
    for chunk in chunk_text(prose, max_chars_per_chunk):
        raw.extend(extractor(chunk))
    raw = _dedup(raw)
    # Confidence gate (cheap): drop low-confidence nodes before the costly verify pass.
    if min_confidence is not None:
        raw = [nd for nd in raw if float(nd.get("confidence", 0)) >= min_confidence]
    # Self-verification pass (GPT-NER): drop candidates that aren't really places.
    if verifier is not None:
        raw = verifier(raw, prose)
    layers: list[dict[str, Any]] = []
    n = 0
    for node in raw:
        n += 1
        conf = float(node.get("confidence", 0.3))
        span = node.get("span", "")
        if node["kind"] == "marker":
            layers.append({
                "id": f"m-{n}",
                "type": "marker",
                "subtype": node.get("subtype") or "city-other",
                "label": node.get("label") or node["place"],
                "position": {"entity_ref": _entity_ref(node["place"], historical)},
                "source": _source(conf, span, source_hash),
            })
        elif node["kind"] == "line":
            line_layer = {
                "id": f"l-{n}",
                "type": "line",
                "subtype": "movement-arrow",
                "geometry": {
                    "anchor_start": _entity_ref(node["from"], historical),
                    "anchor_end": _entity_ref(node["to"], historical),
                },
                "source": _source(conf, span, source_hash),
            }
            if node.get("label"):
                line_layer["label"] = node["label"]
            layers.append(line_layer)
    doc = {
        "gesta_version": "1.0",
        "format_type": "map",
        "id": doc_id,
        "class": class_id,
        "metadata": {
            "title": title,
            "authors": ["estrattore-prosa"],
            "language": "it",
            "publication_date": _dt.date.today().isoformat(),
            "temporal_reference": {"type": "instant", "value": _dt.date.today().isoformat()},
            # Document-level provenance (lineage): the source this draft was extracted
            # from. Node-level `source` already carries the per-node span + hash.
            **({"sources": [{"name": source_name, "type": "personal-research"}]} if source_name else {}),
        },
        "map_region": {
            "basemap": {"extent": {"bbox": [-180, -60, 180, 85]}, "projection": {"type": "robinson"}},
            "layers": layers,
        },
    }
    # Inquadra se ci sono già coordinate (bozze storiche/WHG). Per i `geo:name`
    # contemporanei è un no-op finché non si geocoda (poi lo rifà il geocode).
    return fit_extent_to_coordinates(doc)
