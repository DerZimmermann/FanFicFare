"""Browser ownership tests that do not require Calibre or Camoufox installed."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fanficfare import cli
from fanficfare.fetchers import camoufoxbrowser
from fanficfare.fetchers.camoufoxbrowser_cli import Browser


@pytest.mark.parametrize('failure', [None, RuntimeError, KeyboardInterrupt])
def test_cli_closes_its_browser_on_completion_or_failure(monkeypatch, failure):
    browser = Browser.__new__(Browser)
    browser.close = Mock()
    instance = SimpleNamespace(_initialized=True, browser=browser)

    def dispatch(*args):
        monkeypatch.setattr(camoufoxbrowser.CamoufoxBrowserSingleton, '_instance', instance)
        if failure:
            raise failure()

    monkeypatch.setattr(cli, 'dispatch', dispatch)
    monkeypatch.setattr(camoufoxbrowser.CamoufoxBrowserSingleton, '_instance', None)
    if failure:
        with pytest.raises(failure):
            cli.main(['https://www.royalroad.com/fiction/203028'])
    else:
        cli.main(['https://www.royalroad.com/fiction/203028'])
    browser.close.assert_called_once_with()
    assert camoufoxbrowser.CamoufoxBrowserSingleton._instance is None


def test_cli_leaves_calibre_browser_running(monkeypatch):
    browser = Mock()
    instance = SimpleNamespace(_initialized=True, browser=browser)
    monkeypatch.setattr(camoufoxbrowser.CamoufoxBrowserSingleton, '_instance', instance)
    with camoufoxbrowser.cli_browser_session():
        pass
    browser.close.assert_not_called()
    assert camoufoxbrowser.CamoufoxBrowserSingleton._instance is instance


def test_startup_failure_is_not_masked_by_cleanup(monkeypatch):
    # __new__ can have created the singleton before browser setup fails.
    instance = SimpleNamespace(_initialized=False)
    monkeypatch.setattr(camoufoxbrowser.CamoufoxBrowserSingleton, '_instance', instance)
    with pytest.raises(RuntimeError, match='startup failed'):
        with camoufoxbrowser.cli_browser_session():
            raise RuntimeError('startup failed')


def test_singleton_init_is_thread_safe_and_passes_max_tabs(monkeypatch):
    import threading
    import time

    created = []

    class FakeBrowser:
        def __init__(self, **kwargs):
            time.sleep(0.05)
            created.append(kwargs)
            self.closed = False

        def clone_browser(self):
            return SimpleNamespace(owner=self)

        def shutdown(self):
            self.closed = True

    monkeypatch.setattr(camoufoxbrowser.CamoufoxBrowserSingleton, '_instance', None)
    monkeypatch.setattr(camoufoxbrowser.CamoufoxBrowserSingleton, '_max_tabs', None)
    monkeypatch.setattr(camoufoxbrowser, 'find_spec', lambda name: None)
    monkeypatch.setattr(camoufoxbrowser, 'CliCamoufoxBrowser', FakeBrowser)

    camoufoxbrowser.CamoufoxBrowserSingleton.set_max_tabs(8)
    assert camoufoxbrowser.CamoufoxBrowserSingleton.get_running_browser() is None

    barrier = threading.Barrier(6)
    clones = []
    errors = []

    def worker():
        try:
            barrier.wait(timeout=5)
            clones.append(camoufoxbrowser.CamoufoxBrowserSingleton(False).clone_browser())
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)

    assert not errors
    assert len(created) == 1
    assert created[0] == {'warmup': False, 'max_tabs': 8}
    assert 'headless' not in created[0]
    assert len(clones) == 6
    running = camoufoxbrowser.CamoufoxBrowserSingleton.get_running_browser()
    assert running is not None
    assert all(c.owner is running for c in clones)

    camoufoxbrowser.CamoufoxBrowserSingleton.close_browser()
    assert running.closed is True
    assert camoufoxbrowser.CamoufoxBrowserSingleton._instance is None
    assert camoufoxbrowser.CamoufoxBrowserSingleton._max_tabs is None


def test_singleton_init_failure_resets_instance(monkeypatch):
    calls = 0

    class FlakyBrowser:
        def __init__(self, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError('launch failed')

    monkeypatch.setattr(camoufoxbrowser.CamoufoxBrowserSingleton, '_instance', None)
    monkeypatch.setattr(camoufoxbrowser.CamoufoxBrowserSingleton, '_max_tabs', None)
    monkeypatch.setattr(camoufoxbrowser, 'find_spec', lambda name: None)
    monkeypatch.setattr(camoufoxbrowser, 'CliCamoufoxBrowser', FlakyBrowser)

    with pytest.raises(RuntimeError, match='launch failed'):
        camoufoxbrowser.CamoufoxBrowserSingleton(False)

    assert camoufoxbrowser.CamoufoxBrowserSingleton._instance is None
    inst = camoufoxbrowser.CamoufoxBrowserSingleton(False)
    assert inst._initialized is True
    camoufoxbrowser.CamoufoxBrowserSingleton.close_browser()
