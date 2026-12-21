"""gemini-3.8-flash may be pointed at the other Gemini entry by an explicit variable (the
two entries are different Google projects with separate per-minute quotas)."""
import pytest

from caesrbench.agentpod import routes


def test_default_is_unchanged(monkeypatch):
    monkeypatch.delenv(routes.FLASH_KEY_ENTRY_ENV, raising=False)
    assert routes.route_auth('gemini', 'gemini-3.8-flash')[1] == 'GEMINI_API_KEY_2'
    assert routes.route_auth('gemini', 'gemini-4-argon')[1] == 'GEMINI_API_KEY'
    monkeypatch.setenv(routes.FLASH_KEY_ENTRY_ENV, '  ')            # empty: unchanged
    assert routes.route_auth('gemini', 'gemini-3.8-flash')[1] == 'GEMINI_API_KEY_2'


def test_explicit_selection_for_flash_only(monkeypatch):
    monkeypatch.setenv(routes.FLASH_KEY_ENTRY_ENV, 'GEMINI_API_KEY')
    model, entry, hosts = routes.route_auth('gemini', 'gemini-3.8-flash')
    assert (model, entry) == ('gemini-3.8-flash', 'GEMINI_API_KEY')
    assert hosts == routes.route_auth('gemini', 'gemini-4-argon')[2]          # same API host
    assert routes.route_auth('gemini', 'gemini-4-argon')[1] == 'GEMINI_API_KEY'  # other models untouched
    assert routes.route_auth('claude', None)[1] == 'ANTHROPIC_API_KEY'
    monkeypatch.setenv(routes.FLASH_KEY_ENTRY_ENV, 'GEMINI_API_KEY_2')
    assert routes.route_auth('gemini', 'gemini-3.8-flash')[1] == 'GEMINI_API_KEY_2'


def test_other_names_are_refused(monkeypatch):
    for bad in ('ANTHROPIC_API_KEY', 'gemini_api_key', 'GEMINI_API_KEY_3', 'x'):
        monkeypatch.setenv(routes.FLASH_KEY_ENTRY_ENV, bad)
        with pytest.raises(ValueError):
            routes.route_auth('gemini', 'gemini-3.8-flash')
        assert routes.route_auth('gemini', 'gemini-4-argon')[1] == 'GEMINI_API_KEY'   # not consulted for others
