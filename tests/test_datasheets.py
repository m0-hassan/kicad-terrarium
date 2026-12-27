import json
import random
from itertools import combinations, product

import pytest

from kicad_terrarium.core import datasheets
from kicad_terrarium.core.datasheets import PartNames, written_name
from kicad_terrarium.core.models import PlacedSymbol, SymbolId

GOOD = {"source": "ds.pdf, page 4", "pins": {"1": "OUT", "2": "GND"}}


def write(folder, name, content):
    (folder / "datasheets").mkdir(exist_ok=True)
    text = content if isinstance(content, str) else json.dumps(content)
    (folder / "datasheets" / name).write_text(text, encoding="utf-8")


def read_datasheets(folder):
    return datasheets.read_datasheets(folder, parts={"x"})


def test_a_project_without_datasheet_files_has_none(tmp_path):
    assert read_datasheets(tmp_path) == ({}, [])


def test_files_are_found_by_part_in_any_letter_case(tmp_path):
    write(tmp_path, "OPA320.json", {**GOOD, "package": "Package_TO_SOT_SMD:SOT-23-5"})
    write(tmp_path, "._OPA320.json", "left by macOS")
    write(tmp_path, ".._Odd.json", GOOD)
    write(tmp_path, "opa320.pdf", "a PDF may be here too")
    found, problems = read_datasheets(tmp_path)
    assert problems == [] and list(found) == [".._odd", "opa320"]
    sheet = found["opa320"]
    assert sheet.pins == GOOD["pins"] and str(sheet.package) == "Package_TO_SOT_SMD:SOT-23-5"
    assert sheet.shown == "datasheets/OPA320.json"


def test_the_folder_may_be_written_in_any_letter_case(tmp_path):
    (tmp_path / "Datasheets").mkdir()
    (tmp_path / "Datasheets/OPA320.json").write_text(json.dumps(GOOD))
    found, problems = read_datasheets(tmp_path)
    assert problems == [] and found["opa320"].shown == "Datasheets/OPA320.json"


def test_two_files_for_one_part_are_a_problem(tmp_path):
    write(tmp_path, "OPA320.json", GOOD)
    write(tmp_path, "opa320.json", GOOD)
    if len(list((tmp_path / "datasheets").iterdir())) == 1:
        pytest.skip("this disk takes both names for one file")
    found, [problem] = read_datasheets(tmp_path)
    assert found["opa320"].shown == "datasheets/OPA320.json"
    assert problem.code == "invalid-datasheet-file"
    assert problem.message.endswith("opa320.json: datasheets/OPA320.json is for the same part")


def placed(symbol, value, **fields):
    return PlacedSymbol("X1", SymbolId.parse(symbol), value, fields=fields)


@pytest.mark.parametrize(
    ("parts", "files"),
    [
        pytest.param(
            [
                placed("Mine:NMOS", "NMOS", mpn="AO3400A"),
                placed("Mine:NMOS", "NMOS", mpn="IRLZ44N"),
            ],
            [["ao3400a"], ["irlz44n"]],
            id="two transistors with one symbol and one value",
        ),
        pytest.param(
            [
                placed("Mine:NMOS", "NMOS", mpn="AO3400A", lcsc="C20917"),
                placed("Mine:NMOS", "NMOS", lcsc="C20917"),
                placed("Mine:NMOS", "NMOS"),
            ],
            [["ao3400a", "nmos", "c20917"]] * 3,
            id="one part whose symbols say more or less about it",
        ),
        pytest.param(
            [placed("Mine:NMOS", "NMOS", mpn=number) for number in ("AO3400A", "IRLZ44N")]
            + [placed("Mine:NMOS", "NMOS")],
            [["ao3400a"], ["irlz44n"], ["nmos_nmos"]],
            id="a third one that could be each of them",
        ),
        pytest.param(
            [placed("Mine:LM317", "LM317"), placed("Mine:LM317_SO8", "LM317")],
            [["lm317_lm317"], ["lm317_so8", "lm317_lm317_so8"]],
            id="two packages with one value",
        ),
        pytest.param(
            [placed("T:Q_NPN_EBC", "S8050"), placed("T:Q_NPN_BEC", "S8050")],
            [["s8050_q_npn_ebc"], ["s8050_q_npn_bec"]],
            id="two of KiCad's general symbols with one value",
        ),
        pytest.param(
            [placed("Mine:NMOS", "NMOS"), placed("Mine:NMOS", "IRLZ44N")],
            [["nmos", "nmos_nmos"], ["irlz44n", "irlz44n_nmos"]],
            id="the name of the symbol is the value of only one of them",
        ),
        pytest.param(
            [
                placed("Mine:NMOS", "NMOS", mpn="AO3400A", lcsc="C20917"),
                placed("Mine:NMOS", "NMOS", mpn="IRLZ44N", lcsc="C20917"),
            ],
            [["ao3400a"], ["irlz44n"]],
            id="somebody forgot to change the number of the shop",
        ),
        pytest.param(
            [
                placed("Mine:LS", "Low side", mpn="AO3400A"),
                placed("Mine:HS", "High", mpn="AO3400A"),
            ],
            [
                ["ao3400a", "low side", "ls"],
                ["ao3400a", "high", "hs"],
            ],
            id="one order number for two values",
        ),
        pytest.param(
            [placed("T:Q_NMOS_GSD", "~"), placed("T:Q_NMOS_GSD", "BSS138")],
            [["q_nmos_gsd", "q_nmos_gsd_q_nmos_gsd"], ["bss138", "bss138_q_nmos_gsd"]],
            id="a symbol without a value has its own name as the value",
        ),
    ],
)
def test_a_name_that_could_mean_two_parts_counts_for_neither(parts, files):
    names = PartNames(parts)
    assert [names.of(part) for part in parts] == files
    assert [names.new(part).casefold() for part in parts] == [best for best, *_others in files]


@pytest.mark.parametrize(
    "field",
    [
        {"jlc_audit_status": "IN_CART_15NOV2026"},
        {"jlcpcb_package": "SOT-23-3"},
        {"jlc": "0402"},
        {"order_quantity": "1000"},
        {"mpn_alt": "BSS138"},
        {"alternate_manufacturer_part_number": "BSS138"},
        {"previous_mpn_v1": "BSS138"},
        {"lcsc part name": "100nF 16V"},
        {"digikey description": "MOSFET N-CH 30V"},
        {"mouser price/stock": "https://www.mouser.com/ProductDetail/12345"},
    ],
)
def test_a_field_that_says_something_else_is_no_order_number(field):
    """Two parts that share it stay two parts."""
    parts = [placed("Mine:A", "NMOS", **field), placed("Mine:B", "NMOS", **field)]
    names = PartNames(parts)
    assert [names.of(part) for part in parts] == [["a", "nmos_a"], ["b", "nmos_b"]]


def test_no_file_counts_for_parts_with_different_numbers_of_the_maker():
    """Parts out of so few names that most of them have some in common."""
    makers, shops = (
        ({}, {"mpn": "M100"}, {"mpn": "M200"}),
        ({}, {"lcsc": "C1000"}, {"sku": "C2000"}),
    )
    symbols, values = ("Mine:M100", "T:Q_NPN_EBC", "T:Q_NPN_BEC"), ("M100", "S8050")
    known = [
        placed(symbol, value, **maker, **shop)
        for symbol, value, maker, shop in product(symbols, values, makers, shops)
    ]
    chooser = random.Random(1)
    for _ in range(1500):
        parts = chooser.sample(known, 4)
        names = PartNames(parts)
        for part in parts:
            assert names.new(part).casefold() in names.of(part)
        for one, other in combinations(parts, 2):
            if set(names.of(one)) & set(names.of(other)):
                numbers = {part.fields.get("mpn") for part in (one, other)} - {None}
                assert len(numbers) < 2, (one, other)


def test_a_value_that_two_symbols_share_still_says_which_part_it_is():
    """One of the two symbols may be the wrong one for it. LCSC's numbers say nothing here."""
    parts = [placed("Mine:BC161", "BC338", lcsc="C713613"), placed("Mine:BC337", "BC338")]
    names = PartNames(parts)
    assert [sorted(names.alone(part)) for part in parts] == [["bc161", "bc338"], ["bc337", "bc338"]]
    assert "bc338" not in names.of(parts[0]) + names.of(parts[1])


def test_part_names_become_file_names():
    assert written_name("LM358/NS:A") == "LM358_NS_A"


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("{", "isn't valid JSON"),
        ("[1]", "should start with"),
        ('{"pins": {"1": "A", "1": "B"}, "source": "x"}', "'1' is there twice"),
        ({**GOOD, "pin": {}}, "'pin' isn't one of its fields"),
        ({"pins": {"1": "A"}}, "source should say"),
        ({**GOOD, "source": " "}, "source should say"),
        ({"source": "x"}, "pins should list"),
        ({**GOOD, "pins": {}}, "pins should list"),
        ({**GOOD, "pins": ["OUT", "GND"]}, "pins should list"),
        ({**GOOD, "pins": {"1": ""}}, "pin '1' has no name"),
        ({**GOOD, "pins": {"1": None}}, "pin '1' has no name"),
        ({**GOOD, "pins": {"1": "~"}}, "pin '1' has no name"),
        ({**GOOD, "pins": {" ": "OUT"}}, "pin ' ' has no name"),
        ({**GOOD, "package": 5}, "package should name"),
        ({**GOOD, "package": None}, "package should name"),
        ({**GOOD, "package": "SOT-23-5"}, "doesn't say which library"),
        ({**GOOD, "package": ""}, "package should name"),
        ({**GOOD, "package": "Package:../../secret"}, "no name that KiCad can look up"),
        ({**GOOD, "package": "../../secret:Package"}, "no name that KiCad can look up"),
        ({**GOOD, "pins": {"1": "\ud800"}}, r"'\ud800', which is only half of a character"),
        ({**GOOD, "pins": {"\udc00": "OUT"}}, "only half of a character"),
        ({**GOOD, "package": "Package:\ud800"}, "only half of a character"),
    ],
)
def test_a_file_that_cannot_be_used_says_why(tmp_path, content, reason):
    write(tmp_path, "X.json", content)
    found, [problem] = read_datasheets(tmp_path)
    assert found == {"x": None}
    assert (problem.level, problem.code) == ("error", "invalid-datasheet-file")
    assert problem.message.startswith("datasheets/X.json: ") and reason in problem.message


def test_a_file_with_endless_brackets_is_a_problem_and_not_a_crash(tmp_path):
    write(tmp_path, "X.json", "[" * 100_000)
    assert [item.code for item in read_datasheets(tmp_path)[1]] == ["invalid-datasheet-file"]


def test_a_file_in_another_encoding_is_a_problem_and_not_a_crash(tmp_path):
    write(tmp_path, "X.json", "")
    (tmp_path / "datasheets/X.json").write_bytes(json.dumps(GOOD).encode("utf-16"))
    [problem] = read_datasheets(tmp_path)[1]
    assert problem.code == "invalid-datasheet-file" and "isn't UTF-8 text" in problem.message


def test_the_mark_that_windows_editors_put_first_does_no_harm(tmp_path):
    write(tmp_path, "X.json", "\ufeff" + json.dumps({**GOOD, "pins": {"1": "\u03a9 \U0001f4a1"}}))
    found, problems = read_datasheets(tmp_path)
    assert problems == [] and found["x"].pins == {"1": "\u03a9 \U0001f4a1"}


@pytest.mark.parametrize("content", ["{", "[1]", '{"source": "x"}', '{"opa320.pdf": 51200}'])
def test_the_json_files_of_other_programs_are_left_alone(tmp_path, content):
    write(tmp_path, "manifest.json", content)
    assert read_datasheets(tmp_path) == ({"manifest": None}, [])
    write(tmp_path, "X.json", content)
    assert [item.path.name for item in read_datasheets(tmp_path)[1]] == ["X.json"]
    write(tmp_path, "manifest.json", content + '"pins"')
    assert len(read_datasheets(tmp_path)[1]) == 2
