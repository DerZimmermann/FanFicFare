"""Tests for headless parallel AO3 Camoufox downloads and login serialization."""

import builtins
import importlib.util
import os
import sys
import threading
import types
from contextlib import nullcontext
from unittest.mock import MagicMock

import pytest

from fanficfare import adapters, configurable
from fanficfare.adapters import base_otw_adapter
from fanficfare.adapters.adapter_archiveofourownorg import ArchiveOfOurOwnOrgAdapter
from fanficfare.configurable import Configuration, get_valid_set_options
from fanficfare.fetchers import camoufoxbrowser


def _make_ao3_config():
    cfg = Configuration(['base_otw', 'archiveofourown.org'], 'epub', lightweight=True)
    cfg.add_section('overrides')
    cfg.set('overrides', 'always_login', 'true')
    cfg.set('overrides', 'username', 'user')
    cfg.set('overrides', 'password', 'pass')
    return cfg


def test_camoufox_visible_option_removed(monkeypatch):
    monkeypatch.setattr(configurable, 'adapters', adapters, raising=False)
    cfg = Configuration(['archiveofourown.org'], 'epub', lightweight=True)
    assert cfg.test_config() == []
    assert 'camoufox_visible' not in get_valid_set_options()


def test_otw_parallel_login_runs_only_once(monkeypatch):
    """Multiple AO3 threads needing login concurrently only call performLogin once."""
    login_calls = []
    logged_in = threading.Event()
    fetch_barrier = threading.Barrier(4)

    class TestAO3Adapter(ArchiveOfOurOwnOrgAdapter):
        def get_request(self, url, usecache=True):
            if url.endswith('/navigate') and usecache:
                # All 4 threads see the unauthenticated page before any logs in.
                fetch_barrier.wait(timeout=5)
                return '<html><body><h4>With an AO3 account, you can:</h4></body></html>'
            if url.endswith('/navigate'):
                assert logged_in.is_set()
                wid = self.story.getMetadata('storyId')
                return (
                    '<html><body><a href="/users/logout">Log Out</a>'
                    '<ol class="chapter index group">'
                    f'<li><a href="/works/{wid}/chapters/10">Ch 1</a>'
                    '<span class="datetime">(2026-01-01)</span></li>'
                    '</ol></body></html>'
                )
            return (
                '<html><body><a href="/users/logout">Log Out</a>'
                '<h2 class="title heading">Test Work</h2>'
                '<h3 class="byline heading"><a rel="author" href="/users/a">Author</a></h3>'
                '<dl class="stats"><dd class="words">100</dd>'
                '<dd class="published">2026-01-01</dd>'
                '<dd class="chapters">1/1</dd></dl>'
                '<textarea id="bookmark_notes"></textarea></body></html>'
            )

        def performLogin(self, url, data):
            login_calls.append(url)
            logged_in.set()
            return True

    errors = []

    def worker(wid):
        try:
            adapter = TestAO3Adapter(_make_ao3_config(), f'https://archiveofourown.org/works/{wid}')
            adapter.extractChapterUrlsAndMetadata()
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(1, 5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)

    assert not errors
    assert len(login_calls) == 1


def _load_plugin_jobs(monkeypatch):
    """Import calibre-plugin/jobs.py with minimal Calibre stubs."""
    calibre_mod = types.ModuleType('calibre')
    utils_mod = types.ModuleType('calibre.utils')
    date_mod = types.ModuleType('calibre.utils.date')
    date_mod.local_tz = None
    debug_mod = types.ModuleType('calibre.debug')
    debug_mod.print_basic_debug_info = lambda stream: None

    plugins_mod = types.ModuleType('calibre_plugins')
    fff_pkg = types.ModuleType('calibre_plugins.fanficfare_plugin')

    class DummyBase:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    fff_pkg.FanFicFareBase = DummyBase

    monkeypatch.setitem(sys.modules, 'calibre', calibre_mod)
    monkeypatch.setitem(sys.modules, 'calibre.utils', utils_mod)
    monkeypatch.setitem(sys.modules, 'calibre.utils.date', date_mod)
    monkeypatch.setitem(sys.modules, 'calibre.debug', debug_mod)
    monkeypatch.setitem(sys.modules, 'calibre_plugins', plugins_mod)
    monkeypatch.setitem(sys.modules, 'calibre_plugins.fanficfare_plugin', fff_pkg)
    monkeypatch.setattr(builtins, '_', lambda s: s, raising=False)

    jobs_path = os.path.join(os.path.dirname(__file__), '..', 'calibre-plugin', 'jobs.py')
    spec = importlib.util.spec_from_file_location('fff_test_jobs', jobs_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_worker_runs_ao3_books_in_parallel_headless_tabs(monkeypatch):
    jobs = _load_plugin_jobs(monkeypatch)

    barrier = threading.Barrier(4)
    seen_threads = []
    other_active = []
    other_lock = threading.Lock()
    set_tabs_calls = []
    close_calls = []

    monkeypatch.setattr(camoufoxbrowser.CamoufoxBrowserSingleton, 'set_max_tabs',
                        classmethod(lambda cls, n: set_tabs_calls.append(n)))
    monkeypatch.setattr(camoufoxbrowser.CamoufoxBrowserSingleton, 'close_browser',
                        classmethod(lambda cls: close_calls.append(True)))

    def fake_worker(book, options, merge, notification=lambda x, y: x,
                    in_plugin_ctx=False, postproc_lock=None):
        assert in_plugin_ctx is True
        assert postproc_lock is not None
        if book['site'] == 'archiveofourown.org':
            # Proves all 4 AO3 books execute concurrently!
            barrier.wait(timeout=5)
            seen_threads.append(threading.get_ident())
        else:
            # Non-AO3 books must run strictly sequentially.
            assert other_lock.acquire(blocking=False), 'non-AO3 books ran concurrently'
            try:
                other_active.append(book['url'])
            finally:
                other_lock.release()
        notification(1.0, book['url'])
        book['comment'] = 'done'
        return book

    monkeypatch.setattr(jobs, 'do_download_for_worker', fake_worker)

    books = [
        {'url': f'https://archiveofourown.org/works/{i}', 'site': 'archiveofourown.org',
         'good': True, 'status': 'Update', 'comment': '', 'listorder': i}
        for i in range(4)
    ] + [
        {'url': 'https://archiveofourown.org/works/99', 'site': 'archiveofourown.org',
         'good': False, 'status': 'Bad', 'comment': 'already up to date', 'listorder': 4},
        {'url': 'https://example.com/1', 'site': 'example.com',
         'good': True, 'status': 'Update', 'comment': '', 'listorder': 5},
        {'url': 'https://example.com/2', 'site': 'example.com',
         'good': True, 'status': 'Update', 'comment': '', 'listorder': 6},
    ]

    options = {
        'version': 'test',
        'plugin_path': '',
        'ao3_camoufox': True,
        'ao3_camoufox_parallel': 4,
        'ao3_camoufox_stagger': 0,
    }
    notifs = []
    result = jobs.do_download_worker_single(
        None, books, options, False,
        notification=lambda pct, msg: notifs.append((pct, msg)))

    assert len(set(seen_threads)) == 4
    assert other_active == ['https://example.com/1', 'https://example.com/2']
    assert set_tabs_calls == [5]
    assert close_calls == [True]
    assert [b['listorder'] for b in result] == [0, 1, 2, 3, 4, 5, 6]
    assert result[4]['comment'] == 'already up to date'
    assert all(0.01 <= pct <= 1.0 for pct, _ in notifs)


def test_worker_sets_max_tabs_above_default_for_high_parallel(monkeypatch):
    jobs = _load_plugin_jobs(monkeypatch)
    set_tabs_calls = []
    close_calls = []

    monkeypatch.setattr(camoufoxbrowser.CamoufoxBrowserSingleton, 'set_max_tabs',
                        classmethod(lambda cls, n: set_tabs_calls.append(n)))
    monkeypatch.setattr(camoufoxbrowser.CamoufoxBrowserSingleton, 'close_browser',
                        classmethod(lambda cls: close_calls.append(True)))
    monkeypatch.setattr(jobs, 'do_download_for_worker',
                        lambda book, *a, **kw: book)

    books = [
        {'url': f'https://archiveofourown.org/works/{i}', 'site': 'archiveofourown.org',
         'good': True, 'status': 'Update', 'comment': '', 'listorder': i}
        for i in range(8)
    ]
    options = {
        'version': 'test',
        'plugin_path': '',
        'ao3_camoufox': True,
        'ao3_camoufox_parallel': 8,
        'ao3_camoufox_stagger': 0,
    }
    jobs.do_download_worker_single('archiveofourown.org', books, options, False)
    assert set_tabs_calls == [8]
    assert close_calls == [True]
