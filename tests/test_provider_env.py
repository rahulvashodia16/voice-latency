import pytest

from control.with_keys import load_keys


def test_only_selected_names_and_no_command_evaluation(tmp_path):
    path = tmp_path / ".env"
    path.write_text(
        "OPENAI_API_KEY='sample' # comment\nexport DEEPGRAM_API_KEY=other\nUNRELATED=never\n"
    )
    env = {"OPENAI_API_KEY": "different"}
    load_keys(path, env)
    assert env == {"OPENAI_API_KEY": "sample", "DEEPGRAM_API_KEY": "other"}
    missing = tmp_path / "missing"
    load_keys(missing, env)
    assert env["OPENAI_API_KEY"] == "sample"


@pytest.mark.parametrize(
    "value", ["'private", "private value", "$(private)", "`private`", "private\nOPENAI_API_KEY=second"]
)
def test_malformed_field_never_exposes_secret(value, tmp_path):
    path = tmp_path / ".env"
    path.write_text("OPENAI_API_KEY=" + value)
    with pytest.raises(ValueError) as e:
        load_keys(path, {})
    assert "private" not in str(e.value)
