# Third-party notices

This repository contains only the original WarReport mod (C#), its local
Python service/scripts, and documentation. It does not vendor third-party
code or game content.

The original code in this repository is licensed under MIT; see `LICENSE`.

## SpireMentor

- Project: <https://github.com/tfriedel/spire-mentor>
- License: MIT (Copyright (c) 2025-2026 Thomas Friedel; the `sts2-pycli`
  license also carries Copyright (c) 2025 Hao Wu).
- Role: runtime dependency, not bundled here.
  - The Rust simulator's MCTS and scenario builder (`sts2_rs`) are imported
    by `war_report.py`.
  - The local workbench HTTP sweep API is used for simulations.
  - The in-game SpireMentor MOD's `SpireMentor.SimStateCopy.BuildState` is
    called via reflection to read the current run state.
  - The workbench startup wrapper scripts in `scripts/spire-mentor/` are
    generic launchers written for this project; they do not contain
    SpireMentor code.

Install SpireMentor separately and keep its LICENSE/NOTICE with it.

## BaseLib

- Project: <https://github.com/Alchyr/BaseLib-StS2>
- License: MIT (Alchyr).
- Role: runtime dependency of the SpireMentor MOD (installs alongside the
  Workshop version); not bundled here. SpireMentor at the pinned commit
  requires BaseLib >= 3.4.7; this project was validated with the Workshop
  BaseLib 3.4.10.

## Slay the Spire 2

- Slay the Spire 2 is (c) Mega Crit.
- No game assemblies, art, audio, `.pck`, decompiled code, or extracted game
  text (including the optionally generated `localization_zhs_*` files) are
  included in this repository. Use your own game copy.
