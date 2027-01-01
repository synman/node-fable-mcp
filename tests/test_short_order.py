"""A couple of keywords and a name are a whole order."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services"))

from node_fable import brief_prepare, short_order  # noqa: E402


@pytest.fixture
def desk(tmp_path, monkeypatch, fake_cli):
    """Two projects, a server and two skills, known by name."""
    for folder in ("alpha/export-tool", "alpha/bench", "beta/bench", "beta/.agent/skills/lane-bench", "beta/notes", "gamma-mcp/services", "start"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "beta/.agent/skills/lane-bench/SKILL.md").write_text("x")
    (tmp_path / "alpha/export-tool/results.json").write_text("{}")
    (tmp_path / "gamma-mcp/services/gamma.py").write_text("x")
    roots = tmp_path / "roots"
    roots.write_text(f"alpha={tmp_path}/alpha\nbeta={tmp_path}/beta\nbeta_tier=project\n")
    registry = tmp_path / "servers.json"
    registry.write_text(json.dumps({"mcpServers": {"gamma-mcp": {"command": "x", "args": [f"{tmp_path}/gamma-mcp/services/gamma.py"]}}}))
    for key, value in {"WORKSPACE_PATHS_PATH": str(roots), "MCP_REGISTRY_PATHS": json.dumps([str(registry)]),
                       "MODELS": json.dumps(["maker-saga-5", "maker-tale-6"]), "DEFAULT_MODEL": "maker-tale-6"}.items():
        monkeypatch.setenv("NODE_FABLE_" + key, value)
    monkeypatch.chdir(tmp_path / "start")
    return tmp_path


def test_three_words_give_the_advisor_the_role_the_work_and_the_full_answer(desk):
    out = brief_prepare.prepare(order="saga refactor export-tool")
    assert out["call"] == {"role": "adversarial_review", "material": [f"{desk}/alpha/export-tool"], "model": "maker-saga-5"}
    assert out["parts"] == ["verdict", "requirements", "results", "target_shape", "packets", "carry_over", "keep", "not_judged"]
    assert "> saga refactor export-tool\nIt is in short form." in out["brief"]
    assert "Nothing is built until" in out["brief"]
    assert "does not stand in for the run that was ordered" in out["next"]
    assert any(b.startswith('I took "export-tool" to mean') for b in out["before"]) and 'I took "saga" to be the advisor.' in out["before"]


@pytest.mark.parametrize("order, role", [
    ("tale review x", "adversarial_review"), ("tale x", "adversarial_review"), ("tale diagnose x", "diagnose"),
    ("tale plan x", "plan"), ("tale diff x", "review_diff"), ("tale refactor plan x", "adversarial_review"), ("tale implement x", "implement"),
    ("have your tale advisor attack build-pipeline", "adversarial_review"), ("tale review commit-gate", "adversarial_review"),
    ("have your tale advisor take a look at the design system", "adversarial_review"), ("tale root-cause x", "diagnose"),
])
def test_the_role_is_read_from_the_order(order, role):
    assert short_order.role(order) == role


@pytest.mark.parametrize("asks", [
    "have your {} advisor attack {}", "have your {} advisor review the {}", "have your {} advisor take a look at {}",
    "ask {} to roast {}", "{} {}", "get me a second opinion from your {} advisor on {}, please",
])
@pytest.mark.parametrize("advisor, model", [("saga", "maker-saga-5"), ("Tale", "maker-tale-6")])
@pytest.mark.parametrize("name, path", [("export-tool", "alpha/export-tool"), ("export tool", "alpha/export-tool"),
                                        ("notes", "beta/notes"), ("gamma-mcp", "gamma-mcp"), ("lane-bench", "beta/.agent/skills/lane-bench")])
def test_any_wording_any_advisor_any_name(desk, asks, advisor, model, name, path):
    call = brief_prepare.prepare(order=asks.format(advisor, name))["call"]
    assert call == {"role": "adversarial_review", "material": [f"{desk}/{path}"], "model": model}


def test_a_place_before_a_name_says_where_the_name_is(desk):
    assert brief_prepare.prepare(order="have your saga advisor attack the alpha bench")["call"]["material"] == [f"{desk}/alpha/bench"]


def test_two_names_are_both_the_work(desk):
    assert set(brief_prepare.prepare(order="saga review export-tool and notes")["call"]["material"]) == {f"{desk}/alpha/export-tool", f"{desk}/beta/notes"}


def test_this_repo_is_the_folder_the_caller_works_in(desk):
    for order in ("have your saga advisor attack this repo", "saga review this"):
        assert brief_prepare.prepare(order=order)["call"]["material"] == [str(desk / "start")]


def test_a_path_is_a_name_too(desk):
    assert brief_prepare.prepare(order=f"saga attack {desk}/beta/notes")["call"]["material"] == [f"{desk}/beta/notes"]


def test_each_kind_of_name_is_found(desk):
    assert short_order.find("beta") == ([f"{desk}/beta"], [])
    assert short_order.find("gamma-mcp") == ([f"{desk}/gamma-mcp"], [])
    assert short_order.find("mcp__gamma-mcp__run") == ([f"{desk}/gamma-mcp"], [])
    assert short_order.find("lane-bench") == ([f"{desk}/beta/.agent/skills/lane-bench"], [])
    assert short_order.find(f"{desk}/beta/notes") == ([f"{desk}/beta/notes"], [])


def test_a_shared_name_means_the_one_near_the_caller_and_the_others_are_named(desk, monkeypatch):
    everywhere = {f"{desk}/alpha/bench", f"{desk}/beta/bench", f"{desk}/beta/.agent/skills/lane-bench"}
    assert set(short_order.find("bench")[0]) == everywhere
    monkeypatch.chdir(desk / "beta")
    hits, others = short_order.find("bench")
    assert set(hits) == everywhere - {f"{desk}/alpha/bench"} and others == [f"{desk}/alpha/bench"]
    assert any(f"It could also mean {desk}/alpha/bench" in b for b in brief_prepare.prepare(order="saga review bench")["before"])


def test_a_name_nobody_has_is_asked_for_and_never_guessed(desk):
    out = brief_prepare.prepare(order="saga review export-tol")
    assert out["ready"] is False and out["brief"] is None and out["call"] is None
    assert [m["field"] for m in out["missing"]] == ["targets"]
    assert f"Choices: {desk}/alpha/export-tool" in out["missing"][0]["give"] and "tracker" in out["missing"][0]["give"]


def test_too_many_matches_are_choices(desk):
    for i in range(short_order.MOST_HITS + 1):
        (desk / "alpha" / f"many-{i}").mkdir()
    hits, others = short_order.find("many")
    assert hits == [] and len(others) == short_order.MOST_HITS + 1
    out = brief_prepare.prepare(order="have your saga advisor attack many")
    assert out["brief"] is None and "Choices: " in out["missing"][0]["give"]


def test_a_registered_name_comes_before_the_many_folders_that_share_its_word(desk):
    for i in range(short_order.MOST_HITS + 1):
        (desk / "alpha" / f"gamma-{i}").mkdir()
    hits, others = short_order.find("gamma")
    assert hits == [f"{desk}/gamma-mcp"] and len(others) == short_order.MOST_HITS


def test_a_long_order_with_no_target_asks_for_one(desk):
    out = brief_prepare.prepare(order="please look at the thing we made last week and tell me what is wrong with it")
    assert [m["field"] for m in out["missing"]] == ["targets"]


def test_a_forbidden_match_is_never_offered(desk, monkeypatch):
    monkeypatch.setenv("NODE_FABLE_FORBIDDEN_ROOTS", json.dumps([f"{desk}/beta/notes"]))
    assert short_order.find("notes")[0] == []
    assert short_order.find("beta")[0] == []  # it holds the forbidden folder


def test_two_advisors_in_one_order_are_not_chosen_between(desk):
    assert short_order.advisor("saga or tale review x") is None


def test_an_advisor_that_is_not_configured_is_asked_about_and_is_not_part_of_the_name(desk):
    out = brief_prepare.prepare(order="have your poem advisor attack export-tool")
    assert out["call"]["material"] == [f"{desk}/alpha/export-tool"]
    assert not out["ready"] and "model" in [m["field"] for m in out["missing"]]
    agreed = brief_prepare.prepare(order="have your poem advisor attack export-tool", model="maker-saga-5")
    assert "model" not in [m["field"] for m in agreed["missing"]]
    assert short_order.unknown_advisor("ask your best advisor, the saga advisor") is None


def test_a_word_that_named_nothing_is_said_out_loud(desk):
    out = brief_prepare.prepare(order="poem refactor export-tool")
    assert any(b.startswith("I read nothing from poem.") for b in out["before"])
    plain = brief_prepare.prepare(order="saga refactor export tool")
    assert not any(b.startswith("I read nothing") for b in plain["before"])


LONG = "have your saga advisor refactor {} adding any tangents we have opened here into it where they apply"


def test_a_full_name_or_a_path_in_a_long_order_is_read(desk):
    out = brief_prepare.prepare(order=LONG.format("export-tool"))
    assert out["call"]["material"] == [f"{desk}/alpha/export-tool"]
    assert any("longer than a name and a wish" in b for b in out["before"])
    assert brief_prepare.prepare(order=LONG.format(f"{desk}/beta/notes"))["call"]["material"] == [f"{desk}/beta/notes"]


def test_a_tracker_in_a_long_order_is_named_back_with_what_to_do(desk):
    out = brief_prepare.prepare(order=LONG.format("speech-dialect-tracker"))
    give = out["missing"][0]["give"]
    assert out["call"] is None and "named speech-dialect-tracker" in give and brief_prepare.TRACKER in give
    assert short_order.NO_ROOTS not in give


def test_a_machine_with_no_list_of_roots_says_so(desk, monkeypatch):
    monkeypatch.setenv("NODE_FABLE_WORKSPACE_PATHS_PATH", f"{desk}/none")
    for order in ("saga review export-tool", LONG.format("export-tool")):
        assert short_order.NO_ROOTS in brief_prepare.prepare(order=order)["missing"][0]["give"]


def test_the_word_that_set_the_job_is_said(desk):
    assert any('to be review_diff, from the word "patch"' in b for b in brief_prepare.prepare(order="review the patch export-tool")["before"])
    assert any('from the word "refactor"' in b for b in brief_prepare.prepare(order="saga refactor export-tool")["before"])
    assert any("no word asks for another" in b for b in brief_prepare.prepare(order="saga export-tool")["before"])
    assert not any("I took the job" in b for b in brief_prepare.prepare(order="saga export-tool", role="plan")["before"])


def test_a_bare_slash_or_home_in_a_long_order_is_not_the_work(desk):
    order = ("please look with great care at how we trade speed / accuracy and what lives under ~/ "
             "across the whole of export-tool and then tell us what to change")
    assert not short_order.is_short(order)
    assert [n for n, _h, _o in short_order.work(order, short_order.catalog())] == ["export-tool"]
    assert short_order._spelled_names(order.replace("export-tool", "gamma-mcp"), short_order.catalog()) == ["gamma-mcp"]
