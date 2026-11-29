"""Run: python -m pytest tests/test_llm_config.py -q"""
import pytest

from llm.config import OllamaSettings, is_cloud_model


@pytest.mark.parametrize("name", ["deepseek-v4-pro:cloud", "kimi-k2.6:cloud", "gpt-oss:120b-cloud",
                                  "library/qwen3-coder:480B-Cloud"])
def test_cloud_models_are_refused(name):
    assert is_cloud_model(name)
    with pytest.raises(ValueError, match="cloud model"):
        OllamaSettings(model=name)


@pytest.mark.parametrize("name", ["gemma4:e2b", "qwen3.5:9b", "mistral", "cloudy-llm:7b", "llama3:8b"])
def test_local_models_are_allowed(name):
    assert not is_cloud_model(name)
    assert OllamaSettings(model=name).model == name
