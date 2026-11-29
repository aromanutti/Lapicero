# Split canvas and window modules (tech debt)
Objective: break the two god files (`lapicero/qt_canvas.py` ~1658 lines, `lapicero/app.py` ~1487 lines) into focused modules with zero behavior change.
Branch: refactor/split-canvas-and-window · Delivery: ask-on-risk, no commits without explicit user authorization (standing user constraint) · Runner: `.venv/Scripts/python -m pytest -q` with `QT_QPA_PLATFORM=offscreen`.

## Specs
- S1 "Deuda técnica" — chosen from the proposal: "app.py (~1.500 líneas) y qt_canvas.py (~1.650) son god files. Antes de sumar features grandes, separar el canvas en herramientas (pen, lasso, hand, shapes) + un índice espacial para hit-testing." Scope: pure structural refactor; no user-visible behavior, persisted format, or output changes.
- S2 Canvas split: pure pressure/outline geometry, tile cache rendering, and selection geometry/transform move out of `qt_canvas.py` into their own modules; `InkCanvas` keeps input dispatch and paint orchestration. `lapicero.qt_canvas` still exports `InkCanvas`, `CanvasView`, `pressure_samples`, `outline_polygon`, `OUTLINE_TOLERANCE`, `pressure_outline`.
- S3 Window split: `FloatingToolbar` and toolbar constants (`DEFAULT_TOOLBAR`, `TOOLBAR_ITEMS`, `TOOLBAR_GROUPS`) and the Ask Claude / chat orchestration move out of `app.py`; `lapicero.app` still exports `LapiceroWindow`, `DEFAULT_TOOLBAR`, `TOOLBAR_ITEMS`, `TOOLBAR_GROUPS`.
- S4 The existing test suite passes unchanged apart from patch targets that must follow moved functions; private members tests use (`_press`, `_move`, `_release`, `_snapped`, `_path`, `_band`, `_geometry`, `_handle_at`, `_paint_stroke`, `_tablet_time`, `_points`, `_page_id`, `_selected`, `_escape`, `_refresh`, `_chat_record`) stay reachable on the same objects.
- Assumption: the spatial index from the proposal is deferred — there is no measured hit-testing slowdown, and the tile cache already bounds painting; it would change behavior-adjacent code without evidence.

## Tasks
- [x] T1 S2,S4 — canvas split. Route: delegated (Writer trigger (a): parallel with T2, disjoint surfaces, several hundred lines each). qt_canvas.py 1658→1266; new ink_outline.py (178), canvas_tiles.py (147, TileCache), canvas_selection.py (147). No test edits. Worker: 116 canvas tests passed; full 283 passed / 1 known failure. No commit (not authorized).
- [x] T2 S3,S4 — window split. Route: delegated (Writer trigger (a): parallel with T1). app.py 1487→1233; new toolbar.py (131), ask_controller.py (206, AskController owned by the window; thin window methods kept). No test edits. No commit (not authorized).
- [x] T3 S1-S4 — seam check: full suite once, line counts. Route: inline. 283 passed / 1 known failure (same as baseline); `import main` ok.

## Log
- L1 (2026-11-29) "que le puedo meter a este proyectito pa llevarlo a otro level?" → proposal; user picked: "Deuda tecnica."
- L2 Baseline at 2f7f0ef: 283 passed, 1 failed — `tests/test_app.py::test_floating_compact_toolbar_and_no_status_bar` (toolbar 887px > 80% of 1100px), pre-existing, out of scope.
- L3 (2026-11-29) "Confirma los cambios del árbol de trabajo con un mensaje razonable." — T1-T3 committed as 75ad99e.
