# Example criteria

A criterion written on the server is a folder `<criteria_dir>/<slug>/` (docs/ARCHITECTURE-K.md §12.2.2) holding:

- `criterion.toml`: the definition (label, answer type, curve or values, `[params]`, and up to six `[[ask]]`
  questions put to the core analyzers `field`, `keyword`, `poi`, `text`, `photos`, `plan`);
- `evaluate.py` (optional): a module that combines the answers into the criterion's value;
- `cases.toml` (optional): hand-written cases replayed by `criteria check`, without any model call.

These examples show the mechanisms, not anyone's tastes: every weight, threshold and coefficient is a neutral
placeholder to adjust. All ship with `state = "off"`.

| Example | Mechanism it shows |
|---|---|
| `sol_des_pieces/` | `photos` analyzer, answer `enum`, `[values]` with default notes, no module |
| `wc_separes/` | `field` analyzer, yes/no (`op`, `value`), no module |
| `grand_sejour/` | `field` analyzer, answer `number` with `unit` and `[curve]`, no module |
| `chambre_principale/` | `field` analyzer, answer `number`, `mode = "info"` (shown, outside the score) |
| `boulangerie_a_pied/` | `poi` analyzer (place grids, no model), yes within `max_walk_min` |
| `piece_bureau/` | module combining a field of the listing with one `text` question, `[params]` |
| `surface_ponderee/` | module computing a number from field questions and the plan, coefficients in `[params]` |
| `exterieur_clos/` | module combining a `text` question with `field` questions that can rule it out |
| `confort_ete/` | module with no model question at all (`keyword` and `field`), answer `scale`, `[params]` |
| `pas_de_vis_a_vis/` | `text` first, `photos` only when the text did not answer (`unless_known`) |
| `interieur_soigne/` | `photos` score with a module defining `evaluate` and `consolidate` (spreads the scores) |

## Starting from an example

```
python -m appart criteria new <slug> --from examples/criteria/<example>   # copies it, inactive
# edit <criteria_dir>/<slug>/criterion.toml (and evaluate.py, cases.toml)
python -m appart criteria check            # validates, replays cases.toml, no call
python -m appart criteria bench <slug>     # twenty results on your listings, no call by default
# set state = "active" in criterion.toml
python -m appart criteria sync             # folders to the page; the evaluation job follows
```

## Security

A module is your own code, run by your server with the rights of the scheduled tasks: it is not a sandbox, and
whoever can write in `criteria_dir` can run code on the server. Keep the folder `root:affut` with modes `750`
(folders) and `640` (files), so the process that runs the code cannot rewrite it. Review what a Claude session (or
anyone else) wrote before activating it: `criteria check` and `criteria bench` show the file, its fingerprint and
its results.
