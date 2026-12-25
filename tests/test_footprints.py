from kicad_terrarium.core.footprints import (
    board_footprint_ids,
    is_embedded_model_path,
    is_stock_model_path,
    repoint_schematic_footprints,
    rewrite_board_assets,
)


def test_repoint_schematic_footprints_touches_only_placed_properties():
    text = """(kicad_sch
      (lib_symbols (symbol "Parts:Widget" (property "Footprint" "Parts:Cached")))
      (symbol (lib_id "Local:A")
        (property "Description" "Parts:Widget")
        (property "Footprint" "Parts:Widget")))"""

    output = repoint_schematic_footprints(text, {"Parts": "Terrarium__Parts"})

    assert output.count('"Terrarium__Parts:Widget"') == 1
    assert '"Parts:Cached"' in output
    assert '"Parts:Widget"' in output


def test_board_discovery_and_rewrite_are_scoped_to_footprint_forms():
    text = """(kicad_pcb (version 20241229)
      (property "note" "Parts:Untouched")
      (footprint "Parts:Widget"
        (property "Value" "Parts:Untouched")
        (model "/models/widget.step")))"""

    assert board_footprint_ids(text) == ["Parts:Widget"]
    output = rewrite_board_assets(
        text,
        {"Parts": "Terrarium__Parts"},
        lambda footprint, model: (
            "${KIPRJMOD}/library/widget.step"
            if footprint == "Parts:Widget" and model == "/models/widget.step"
            else model
        ),
    )

    assert output.count('"Terrarium__Parts:Widget"') == 1
    assert output.count('"Parts:Untouched"') == 2
    assert '(model "${KIPRJMOD}/library/widget.step")' in output


def test_only_models_below_kicads_own_folder_are_stock_models():
    assert is_stock_model_path("${KICAD10_3DMODEL_DIR}/b.wrl")
    for path in (
        "${KIPRJMOD}/library/3dmodels/a.step",
        "${KICAD_PERSONAL_MODELS}/custom.step",
        "/Users/someone/Downloads/c.step",
    ):
        assert not is_stock_model_path(path)
    assert is_embedded_model_path("kicad-embed://custom.step")
