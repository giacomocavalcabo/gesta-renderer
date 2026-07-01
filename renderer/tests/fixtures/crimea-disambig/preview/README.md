# Crimea disambig — acceptance preview V0.3.0

I 4 PNG sono il deliverable visivo di V0.3.0 (Test 2 di Jack). Stessa fixture cambiando solo `disambiguation_state.crimea`, classe `gesta-core/continental-narrative@1.0`.

| File | Mode | Family rendering | Effetto visivo |
|---|---|---|---|
| [crimea-de_facto_post_2014.png](crimea-de_facto_post_2014.png) | `de_facto_post_2014` (sovrano: RU) | A pura | Crimea fill bordeaux pieno (#8B2E3F) |
| [crimea-de_jure_un.png](crimea-de_jure_un.png) | `de_jure_un` (sovrano: UA) | A pura | Crimea fill giallo pieno (#F7E07A) |
| [crimea-contested_neutral.png](crimea-contested_neutral.png) | `contested_neutral` | C ibrida | Hatch diagonale `///`, bordo dashed, label corsiva sul polygon |
| [crimea-dual_name.png](crimea-dual_name.png) | `dual_name` | C ibrida | Doppio hatch bicolore (`////` RU + `\\\\` UA), label compound |

Tutte e 4 le mappe condividono identico viewport (bbox `[28, 42, 40, 48]`), Lambert centered_on `[34, 45]`, basemap Natural Earth 110m, label paesi/mare, titolo, classe. L'unica variabile è `disambiguation_state.crimea`.

Legenda auto-generata (bottom-left): elenca per ogni decisione mode label + fonte (campo `source` di `disputed-territories.json`).

Riprodotti via:

```bash
gesta render renderer/tests/fixtures/crimea-disambig/<mode>.gesta.yaml \
  -o renderer/tests/fixtures/crimea-disambig/preview/crimea-<mode>.png --dpi 130
```

I PNG sono input al **screenshot gate** prima di V0.3.1 (generalizzazione altri 19 territori + contestation scanner).
