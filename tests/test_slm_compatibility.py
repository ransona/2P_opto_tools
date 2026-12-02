"""Guard the original SLM editors, save/load convention and tab structure."""

import ast
import subprocess
from pathlib import Path

import pytest


def test_original_slm_editor_code_is_unchanged():
    root = Path(__file__).resolve().parents[1]
    try:
        original = subprocess.check_output(
            [
                "git",
                "show",
                "5863ab0d203fb0a08ff91f26b12c523eab7f8d64:src/opto_schema_gui/app.py",
            ],
            cwd=root,
        ).decode("utf-8")
    except subprocess.CalledProcessError:
        pytest.skip("Original upstream revision is unavailable in this checkout")
    before = ast.parse(original)
    after = ast.parse((root / "src/opto_schema_gui/app.py").read_text(encoding="utf-8"))

    def classes(tree):
        return {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}

    old, new = classes(before), classes(after)
    for name in old:
        if name != "MainWindow":
            assert ast.dump(old[name]) == ast.dump(new[name]), f"{name} changed"
    main_old = {
        n.name: n for n in old["MainWindow"].body if isinstance(n, ast.FunctionDef)
    }
    main_new = {
        n.name: n for n in new["MainWindow"].body if isinstance(n, ast.FunctionDef)
    }
    # Main window additions are confined to adding the separate raster tab and
    # handling new raster UDP commands/state; all existing SLM handlers match.
    for name in main_old:
        if name not in {
            "_build_ui",
            "_remote_set_state",
            "_remote_state",
            "_remote_invoke",
        }:
            assert ast.dump(main_old[name]) == ast.dump(main_new[name]), (
                f"SLM window method {name} changed"
            )
    # Removing just the two new raster-tab statements reproduces the complete
    # upstream UI construction, including original SLM widgets/connections.
    import copy

    ui = copy.deepcopy(main_new["_build_ui"])
    ui.body = [
        statement for statement in ui.body if "raster_widget" not in ast.dump(statement)
    ]
    assert ast.dump(ui) == ast.dump(main_old["_build_ui"])
    original_model = subprocess.check_output(
        [
            "git",
            "show",
            "5863ab0d203fb0a08ff91f26b12c523eab7f8d64:src/opto_schema_gui/models.py",
        ],
        cwd=root,
    )
    assert original_model.replace(b"\r\n", b"\n") == (
        root / "src/opto_schema_gui/models.py"
    ).read_bytes().replace(b"\r\n", b"\n")
