"""The rebuild command gets past the questions a converter tool's folder raises.

A folder that a converter tool recognises is not mapped straight away: the
agent first asks whether to use the converter, and may then ask for what the
tool's files do not state. The command answers both and builds. Invented data.
"""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _script(name):
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Installation:
    """Answers as the API does for a folder that raises ``questions`` first."""

    def __init__(self, questions):
        self.open = list(questions)
        self.said = []

    def request(self, method, url, **kw):
        path = url.split("/api", 1)[1]
        if method == "GET":
            return self._reply(404, {})
        if path.endswith("/agent/session"):
            return self._reply(200, {"session_id": "s1"})
        if path.endswith("/agent/upload"):
            return self._turn()
        if path.endswith("/agent/message"):
            text = kw["json"]["text"]
            self.said.append(text)
            if text == "build":
                return self._reply(200, {"stage": "built" if not self.open else "start"})
            if self.open and text == self.open[0]:
                self.open.pop(0)
            return self._turn()
        return self._reply(200, {})

    def _turn(self):
        return self._reply(200, {"stage": "start" if self.open else "confirm",
                                 "new": [{"role": "assistant", "content": "a question"}]})

    @staticmethod
    def _reply(code, body):
        return SimpleNamespace(status_code=code, json=lambda: body, text=str(body))


def _rebuild(tmp_path, questions):
    rebuild, smoke = _script("rebuild_test_workspaces"), _script("smoke_check")
    folder = tmp_path / "03-pipe-network"
    folder.mkdir()
    (folder / "pipes.csv").write_text("id,length\np1,12\n", encoding="utf-8")
    there = Installation(questions)
    api = smoke.Api("http://invented", request=there.request)
    return rebuild.rebuild(api, folder, "workspace_uc03_pipe_network"), there.said


def test_a_folder_with_no_question_is_built_directly(tmp_path):
    result, said = _rebuild(tmp_path, [])
    assert result["status"] == "built"
    assert said == ["build"]


def test_the_converter_question_alone_is_answered(tmp_path):
    result, said = _rebuild(tmp_path, ["yes"])
    assert result["status"] == "built"
    assert said == ["yes", "build"]


def test_the_converter_question_and_its_unstated_settings_are_answered(tmp_path):
    result, said = _rebuild(tmp_path, ["yes", "go"])
    assert result["status"] == "built"
    assert said == ["yes", "go", "build"]


def test_a_question_it_cannot_answer_is_reported_not_built_over(tmp_path):
    result, said = _rebuild(tmp_path, ["yes", "go", "something else"])
    assert result["status"] == "failed"
    assert "no mapping to confirm" in result["detail"]
    assert "build" not in said
