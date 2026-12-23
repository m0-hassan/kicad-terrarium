import json

import pytest

from kicad_terrarium.core import datasheets
from kicad_terrarium.core.datasheets import file_name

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
    assert problems == [] and list(found) == [file_name("../Odd"), file_name("Opa320")]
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


def test_part_names_become_file_names():
    assert file_name("LM358/NS:A") == "lm358_ns_a"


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
        ({**GOOD, "package": "SOT-23-5"}, "invalid footprint ID"),
        ({**GOOD, "package": ""}, "package should name"),
        ({**GOOD, "package": "Package:../../secret"}, "invalid footprint ID"),
        ({**GOOD, "package": "../../secret:Package"}, "invalid footprint ID"),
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
