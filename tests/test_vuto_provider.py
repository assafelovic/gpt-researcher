import ast
import pathlib

BASE_PATH = pathlib.Path(__file__).resolve().parents[1] / "gpt_researcher/llm_provider/generic/base.py"


def test_vuto_provider_registered_in_generic_base():
    source = BASE_PATH.read_text()
    tree = ast.parse(source)
    assert tree is not None
    assert '"vuto"' in source
    assert 'https://vuto.ai/v2' in source
    assert 'VUTO_API_KEY' in source
    assert 'vuto-2' in source
