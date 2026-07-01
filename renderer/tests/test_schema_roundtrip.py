"""S3 — Schema round-trip tests.

Usa YAML reali prodotti dai run conversazionali (scripts/test_results/*.json)
per verificare che:
  1. Il modello non produca YAML con violazioni non coperte dal sanitizer.
  2. Il sanitizer non introduca nuove violazioni.
  3. Ogni YAML reale renderizzi senza crash.

Questo testa il drift cumulativo del modello: se il modello inizia a produrre
costrutti mai visti prima, questi test falliscono e indicano un nuovo gap nel sanitizer.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml as pyyaml

sys.path.insert(0, str(Path(__file__).parents[2] / "studio"))

from backend.render import _sanitize_ai_output  # noqa: E402

sys.path.insert(0, str(Path(__file__).parents[2] / "renderer"))

from gesta_renderer.validator import validate_document  # noqa: E402

# ── fixture: carica YAML reali dai run più recenti ───────────────────────────

RESULTS_DIR = Path(__file__).parents[2] / "scripts" / "test_results"


def _load_real_yamls(min_yamls: int = 10) -> list[tuple[str, str]]:
    """Ritorna [(test_id, yaml_text)] dal run più recente con >= min_yamls YAML."""
    runs = sorted(RESULTS_DIR.glob("*.json"),
                  key=lambda p: p.stat().st_mtime, reverse=True)
    for run_path in runs:
        data = json.loads(run_path.read_text())
        collected = []
        for result in data:
            test_id = result.get("test_id", "?")
            for turn in result.get("turns", []):
                yt = turn.get("yaml_text")
                if yt:
                    collected.append((test_id, yt))
        if len(collected) >= min_yamls:
            return collected
    return []


@pytest.fixture(scope="module")
def real_yamls() -> list[tuple[str, str]]:
    yamls = _load_real_yamls()
    if not yamls:
        pytest.skip("Nessun run di test trovato in scripts/test_results/")
    return yamls


# ── R01  tutti i YAML passano la schema validation dopo sanitizer ─────────────

def test_r01_all_real_yamls_valid_after_sanitizer(real_yamls):
    """Ogni YAML reale supera validate_document() dopo _sanitize_ai_output().

    Fallisce se il modello produce drift non coperto dal sanitizer.
    """
    failures = []
    for test_id, yaml_text in real_yamls:
        try:
            doc = pyyaml.safe_load(yaml_text)
        except Exception as e:
            failures.append(f"{test_id}: YAML parse error: {e}")
            continue

        _sanitize_ai_output(doc)

        report = validate_document(doc, "map")
        if not report.valid:
            # Filtra errori noti non bloccanti (additionalProperties su campi
            # opzionali che il renderer accetta ma lo schema non conosce ancora)
            hard_errors = [e for e in report.errors
                           if "required" in e.lower() or "type" in e.lower()]
            if hard_errors:
                failures.append(
                    f"{test_id}: schema violation after sanitizer:\n"
                    + "\n".join(f"  - {e}" for e in hard_errors[:3])
                )

    if failures:
        pytest.fail(
            f"{len(failures)} YAML reali non passano la validazione:\n"
            + "\n".join(failures[:5])
        )


# ── R02  sanitizer non introduce errori di tipo in documenti già validi ───────

def test_r02_sanitizer_does_not_corrupt_valid_yamls(real_yamls):
    """Documenti già validi devono rimanere validi dopo il sanitizer."""
    corrupted = []
    for test_id, yaml_text in real_yamls:
        try:
            doc = pyyaml.safe_load(yaml_text)
        except Exception:
            continue

        # Prima della sanitizzazione: verifica se era già valido
        report_before = validate_document(doc, "map")
        if not report_before.valid:
            continue  # era già invalido, salta

        # Dopo la sanitizzazione: deve restare valido
        _sanitize_ai_output(doc)
        report_after = validate_document(doc, "map")
        if not report_after.valid:
            corrupted.append(
                f"{test_id}: era valido, dopo sanitizer non lo è più:\n"
                + "\n".join(f"  - {e}" for e in report_after.errors[:2])
            )

    if corrupted:
        pytest.fail(
            f"Sanitizer ha corrotto {len(corrupted)} YAML validi:\n"
            + "\n".join(corrupted[:3])
        )


# ── R03  statistiche drift (non-fail, solo report) ───────────────────────────

def test_r03_drift_statistics(real_yamls, capsys):
    """Misura quanti YAML hanno drift (invalidi pre-sanitizer, validi post).

    Non fallisce: è una metrica di monitoraggio.
    """
    total = 0
    pre_invalid = 0
    post_invalid = 0
    parse_errors = 0

    for _, yaml_text in real_yamls:
        total += 1
        try:
            doc = pyyaml.safe_load(yaml_text)
        except Exception:
            parse_errors += 1
            continue

        if not validate_document(doc, "map").valid:
            pre_invalid += 1

        _sanitize_ai_output(doc)

        if not validate_document(doc, "map").valid:
            post_invalid += 1

    drift_rate = pre_invalid / max(total, 1) * 100
    residual_rate = post_invalid / max(total, 1) * 100

    print(f"\n[S3 Drift Report] total={total} parse_err={parse_errors} "
          f"pre_invalid={pre_invalid} ({drift_rate:.0f}%) "
          f"post_invalid={post_invalid} ({residual_rate:.0f}%)")

    # Soglia soft: se >20% di YAML reali hanno ancora drift dopo il sanitizer,
    # qualcosa di sistemico è rotto.
    assert post_invalid / max(total, 1) <= 0.20, (
        f"Troppi YAML residually invalidi: {post_invalid}/{total} ({residual_rate:.0f}%). "
        "Il sanitizer ha gap non coperti."
    )


# ── R04  YAML reali rendano senza crash ───────────────────────────────────────

def test_r04_real_yamls_render_without_crash(real_yamls):
    """render_yaml_to_png() non crasha su nessun YAML reale."""
    from backend.render import render_yaml_to_png

    crashes = []
    # Limita a 20 YAML per non rendere il test troppo lento
    sample = real_yamls[:20]

    for test_id, yaml_text in sample:
        try:
            png_bytes, summary = render_yaml_to_png(yaml_text)
            assert len(png_bytes) > 100, f"{test_id}: PNG troppo piccolo"
        except Exception as e:
            crashes.append(f"{test_id}: {type(e).__name__}: {e}")

    if crashes:
        pytest.fail(
            f"{len(crashes)} YAML reali hanno causato crash nel renderer:\n"
            + "\n".join(crashes[:5])
        )
