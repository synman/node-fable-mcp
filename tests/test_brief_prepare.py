"""An order and some paths become a full brief, and what only the caller knows is asked for."""

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services"))

from node_fable import brief_prepare, config, runner  # noqa: E402
from node_fable.brief_frame import AFTER, FILL_MARK  # noqa: E402
from node_fable.errors import FableError  # noqa: E402

pytestmark = pytest.mark.usefixtures("fake_cli")
ORDER = ("initiate a full fledged adversarial assessment and review of its guantlet skills, tools, scripts, programs, "
         "and thus far published results to get back a thorough refactor plan")
FILLED = {"judged_by": "none", "about": "A tool.", "not_here": "none", "their_bounds": "none", "my_bounds": "none"}


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "work"
    (root / "raw").mkdir(parents=True)
    (root / "README.md").write_text("guide")
    (root / "tool.py").write_text("x = 1")
    (root / "big.json").write_text("x" * (brief_prepare.LARGE_BYTES + 1))
    (root / ".gitignore").write_text("raw/\n__pycache__/\n")
    (root / "raw" / "run.log").write_text("log")
    _git(root, "init", "-q")
    _git(root, "add", "README.md", "tool.py", "big.json", ".gitignore")
    _git(root, "commit", "-qm", "first")
    return root


def _prepare(targets, order=ORDER, role="adversarial_review", **more):
    return brief_prepare.prepare(order=order, role=role, targets=[str(t) for t in targets], **more)


def test_one_line_and_a_path_give_a_whole_draft_and_the_list_of_what_is_missing(repo):
    out = _prepare([repo])
    assert out["ready"] is False and [m["field"] for m in out["missing"]] == list(brief_prepare.ASKS)
    assert out["brief"].count(FILL_MARK) == len(brief_prepare.ASKS)
    assert f"> {ORDER}" in out["brief"]
    assert out["parts"] == ["verdict", "requirements", "results", "target_shape", "packets", "carry_over", "keep", "not_judged"]


def test_the_draft_states_what_the_paths_hold(repo):
    (repo / "tool.py").write_text("x = 2")
    out = _prepare([repo])
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout[:12]
    assert f"at commit {head} with 1 file not committed: tool.py" in out["brief"]
    assert f"{repo}/README.md: the work's own guide" in out["brief"]
    assert f"search them: 1 file over 256 KB, such as {repo}/big.json" in out["brief"]
    before = "\n".join(out["before"])
    assert "1 file not committed: tool.py" in before and "leaves out: raw/" in before


def test_a_filled_draft_is_ready_and_its_call_passes_every_free_check(repo):
    out = _prepare([repo], **FILLED)
    assert out["ready"] is True and out["missing"] == [] and FILL_MARK not in out["brief"]
    assert "requirements" not in out["parts"]  # there is no yardstick to make a table of
    again = runner.consult(brief=out["brief"], dry_run=True, **out["call"])
    assert again["model"] == out["call"]["model"] and again["brief_notes"] == []


def test_a_paid_call_refuses_an_unfilled_draft_and_launches_nothing(repo, monkeypatch):
    monkeypatch.setattr(runner, "_consult_ladder", lambda **_k: pytest.fail("launched"))
    out = _prepare([repo])
    with pytest.raises(FableError) as refusal:
        runner.consult(brief=out["brief"], **out["call"])
    assert refusal.value.error_class == "invalid_brief"


def test_an_answer_carries_how_to_check_it(monkeypatch):
    monkeypatch.setattr(runner, "_consult_ladder", lambda **_k: {"status": "ok"})
    assert runner.consult(brief="x", role="plan")["check_answer"] == AFTER
    monkeypatch.setattr(runner, "_consult_ladder", lambda **_k: {"status": "error"})
    assert "check_answer" not in runner.consult(brief="x", role="plan")


def test_the_yardstick_and_first_reads_are_granted_and_come_first(repo, tmp_path):
    orders = tmp_path / "material" / "orders.md"
    orders.parent.mkdir()
    orders.write_text("orders")
    out = _prepare([repo], **{**FILLED, "judged_by": str(orders)}, read_first=[f"{repo}/tool.py: the entry"])
    assert out["call"]["material"] == [str(repo), str(orders), f"{repo}/tool.py"]
    reading = out["brief"].split("READ, in this order:\n")[1]
    assert reading.startswith(f"1. {orders}: the yardstick") and f"2. {repo}/tool.py: the entry" in reading
    assert not any("grants its whole folder" in b for b in out["before"])
    (orders.parent / "my-own-faults.md").write_text("x")
    out = _prepare([repo], **{**FILLED, "judged_by": str(orders)})
    assert any("grants its whole folder, with 1 other entry" in b for b in out["before"])


def test_quotes_can_be_the_yardstick(repo):
    assert 'JUDGED BY: "short runs only"' in _prepare([repo], judged_by='"short runs only"')["brief"]


@pytest.mark.parametrize("order, role, wanted", [
    ("attack refactor-kit", "adversarial_review", ["verdict", "requirements", "findings", "keep", "not_judged"]),
    ("review this", "adversarial_review", ["verdict", "requirements", "findings", "keep", "not_judged"]),
    ("list all required changes", "adversarial_review", ["verdict", "requirements", "changes", "keep", "not_judged"]),
    ("why does the plan step crash", "diagnose", ["cause", "fix", "not_judged"]),
    ("judge the results change", "review_diff", ["verdict", "findings", "not_judged"]),
])
def test_the_parts_follow_the_role_and_the_order(order, role, wanted):
    assert brief_prepare.pick_parts(role, order, None, None) == wanted


def test_the_callers_own_parts_win_and_can_be_in_their_own_words(repo):
    out = _prepare([repo], parts=["verdict", "Name the three slowest steps."])
    assert "B. Name the three slowest steps." in out["brief"] and "packets" in out["parts_offered"]


def test_a_family_word_names_its_newest_version_in_both_tools(repo, monkeypatch):
    monkeypatch.setenv("NODE_FABLE_MODELS", json.dumps(["maker-saga-5-2", "maker-saga-5-10", "maker-tale-6"]))
    monkeypatch.setenv("NODE_FABLE_DEFAULT_MODEL", "maker-tale-6")
    assert runner.validate_model("Saga") == "maker-saga-5-10"
    assert _prepare([repo], model="saga")["call"]["model"] == "maker-saga-5-10"
    with pytest.raises(FableError):
        runner.validate_model("maker")
    assert _prepare([repo], order="ask your saga advisor")["call"]["model"] == "maker-saga-5-10"
    out = _prepare([repo], order="find every place in this work that still says saga and tell me why")
    assert out["call"]["model"] == "maker-tale-6" and any('model="saga"' in b for b in out["before"])


def test_an_order_that_builds_on_earlier_work_is_told_to_reuse_its_form(repo):
    assert any("earlier work" in b for b in _prepare([repo], order="review it, building upon what we did")["before"])
    assert not any("earlier work" in b for b in _prepare([repo])["before"])


def test_two_families_with_one_word_are_not_guessed_between(monkeypatch):
    monkeypatch.setenv("NODE_FABLE_MODELS", json.dumps(["a-saga-5", "b-saga-6"]))
    assert config.newest_of("saga") is None


def test_credentials_are_named_and_an_example_is_not(repo):
    (repo / ".env").write_text("x")
    (repo / ".env.example").write_text("x")
    said = [b for b in _prepare([repo])["before"] if "look like credentials" in b]
    assert len(said) == 1 and "/.env." in said[0] and ".env.example" not in said[0]


def test_a_folder_with_no_repository_and_a_single_file_both_work(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "b.pyc").write_text("x")
    (tmp_path / "myenv").mkdir()
    (tmp_path / "myenv" / "pyvenv.cfg").write_text("x")
    for path in (tmp_path, tmp_path / "a.txt"):
        got = brief_prepare.survey(str(path))
        assert (got["files"], got["commit"], got["changed"]) == (1, None, [])


def test_a_repo_role_grants_the_repository(repo):
    assert _prepare([repo], role="diagnose", order="why")["call"]["target_repo"] == str(repo)


@pytest.mark.parametrize("args, wanted", [
    ({"order": " "}, "invalid_brief"), ({"role": "nope"}, "invalid_role"),
    ({"targets": ["/no/such"]}, "invalid_material"), ({"model": "nope"}, "invalid_model"),
    ({"about": "key AKIA" + "ABCDEFGHIJKLMNOP"}, "secret_refused"), ({"parts": ["x%d" % i for i in range(27)]}, "invalid_brief"),
])
def test_it_refuses_before_any_money_could_be_spent(repo, args, wanted):
    with pytest.raises(FableError) as refusal:
        brief_prepare.prepare(**{"order": "x", "role": "plan", "targets": [str(repo)], **args})
    assert refusal.value.error_class == wanted


def test_a_forbidden_path_is_refused_before_it_is_looked_at(tmp_path, monkeypatch):
    monkeypatch.setenv("NODE_FABLE_FORBIDDEN_ROOTS", json.dumps([str(tmp_path)]))
    monkeypatch.setattr(brief_prepare, "survey", lambda _p: pytest.fail("looked at"))
    with pytest.raises(FableError) as refusal:
        _prepare([tmp_path])
    assert refusal.value.error_class == "forbidden_path"


@pytest.mark.parametrize("kind", ["clean", "process"])
@pytest.mark.parametrize("nested", [False, True], ids=["own", "submodule"])
def test_the_survey_starts_no_filter_a_repository_names(tmp_path, kind, nested):
    mark = tmp_path / "ran"

    def git(where, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "-c", "protocol.file.allow=always", "-C", str(where), *args], check=True, capture_output=True)

    def repo(name):
        path = tmp_path / name
        path.mkdir()
        git(path, "init", "-q")
        (path / "a.txt").write_text("one\n")
        (path / ".gitattributes").write_text("*.txt filter=probe.x\n")
        git(path, "add", "a.txt", ".gitattributes")
        git(path, "commit", "-qm", "base")
        return path

    top = repo("top")
    inner = top
    if nested:
        git(top, "submodule", "add", "-q", str(repo("lib")), "lib")
        git(top, "commit", "-qm", "lib")
        inner = top / "lib"
    git(inner, "config", f"filter.probe.x.{kind}", f"sh -c 'touch {mark}; cat'")
    git(inner, "config", "filter.probe.x.required", "true")
    time.sleep(1.1)
    (inner / "a.txt").write_text("two\n")  # the same size, so only the content tells
    found = brief_prepare.survey(str(top))
    assert not mark.exists()
    assert found["changed"] == ([] if nested else ["a.txt"])


def test_each_path_is_listed_once_and_a_granted_neighbour_is_no_warning(tmp_path):
    for name in ("orders.md", "tracker.md", "tangents.md"):
        (tmp_path / name).write_text("x")
    call = {"judged_by": str(tmp_path / "orders.md"), "read_first": [f"{tmp_path}/{n}: words on {n}" for n in ("orders.md", "tracker.md", "tangents.md")]}
    out = _prepare([tmp_path / "tracker.md"], **{**FILLED, **call})
    reading = out["brief"].split("READ, in this order:\n")[1].split("Not here")[0]
    assert [reading.count(f"{tmp_path}/{n}") for n in ("orders.md", "tracker.md", "tangents.md")] == [1, 1, 1]
    assert "the yardstick, what this work is judged by. words on orders.md" in reading and "words on tracker.md. The work itself." in reading
    assert not any("grants its whole folder" in b for b in out["before"])
    (tmp_path / "own.md").write_text("x")
    assert sum("grants its whole folder, with 1 other entry" in b for b in _prepare([tmp_path / "tracker.md"], **{**FILLED, **call})["before"]) == 1


def test_a_credential_beside_a_granted_file_is_named(tmp_path):
    (tmp_path / "tool.py").write_text("x")
    (tmp_path / ".env").write_text("x")
    said = [b for b in _prepare([tmp_path / "tool.py"])["before"] if "look like credentials" in b]
    assert len(said) == 1 and f"{tmp_path.resolve()}/.env" in said[0]
    (tmp_path / "more").mkdir()
    (tmp_path / "more" / ".env").write_text("x")
    said = [b for b in _prepare([tmp_path])["before"] if "look like credentials" in b]
    assert len(said) == 1  # a folder that was surveyed is not named twice


@pytest.mark.parametrize("words, asked", [
    ("give clear optimization reccomendations", True), ("for improvings its reliability", True), ("list the fixes", True),
    ("say what it is", False), ("read the prefix and the exchange", False)])
def test_changes_are_asked_for_in_any_spelling(words, asked):
    assert ("changes" in brief_prepare.pick_parts("adversarial_review", words, None, None)) is asked


def test_the_advisor_is_told_to_try_its_own_tools_for_what_is_not_here(repo):
    assert brief_prepare.OWN_TOOLS in _prepare([repo], not_here="the live host")["brief"]
    assert brief_prepare.OWN_TOOLS not in _prepare([repo], not_here="none")["brief"]


def test_the_root_of_the_disk_is_never_granted(tmp_path, monkeypatch, fake_cli):
    monkeypatch.setenv("NODE_FABLE_FORBIDDEN_ROOTS", json.dumps([str(tmp_path / "closed")]))
    with pytest.raises(FableError) as refusal:
        runner.validate_grant_path("/", "material")
    assert refusal.value.error_class == "forbidden_path"
