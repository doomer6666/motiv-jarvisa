from src.app.config import get_settings


def test_settings_read_environment(monkeypatch):
    monkeypatch.setenv('STAND_URL', 'https://mock-stand.example')
    monkeypatch.setenv('LLM_MODEL', 'mock-model')
    get_settings.cache_clear()
    try:
        settings = get_settings()
        assert settings.stand_url == 'https://mock-stand.example'
        assert settings.llm_model == 'mock-model'
        assert get_settings() is settings
    finally:
        get_settings.cache_clear()
