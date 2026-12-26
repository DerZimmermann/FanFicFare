"""Offline tests for FlareSolverr/Camoufox fetcher cookie and error
handling, and the FlareSolverr include_images override."""
import time
import unittest
from http.cookiejar import Cookie, CookieJar
from unittest.mock import MagicMock, patch

import requests

from fanficfare.configurable import Configuration
from fanficfare.exceptions import HTTPErrorFFF
from fanficfare.fetchers.fetcher_camoufox import CamoufoxFetcher
from fanficfare.fetchers.fetcher_flaresolverr_proxy import (
    FlareSolverr_ProxyFetcher, cookiejson_to_jarable, filter_cookies)


def default_config(key, default=None):
    return default


def default_config_list(key, default=None):
    return []


def fs_cookie(name, domain, **kwargs):
    cookie = {'name': name, 'value': 'v', 'domain': domain, 'path': '/',
              'secure': True}
    cookie.update(kwargs)
    return cookie


def cookie_header(cookies, url):
    jar = CookieJar()
    for cookie in cookies:
        jar.set_cookie(cookie)
    request = requests.Request('GET', url).prepare()
    return requests.cookies.get_cookie_header(jar, request) or ''


class FlareSolverrCookieTest(unittest.TestCase):
    def test_filter_cookies_matches_host_and_parent_domains(self):
        jar = CookieJar()
        for cookie in cookiejson_to_jarable([
                fs_cookie('dot', '.archiveofourown.org', expires=2000000000),
                fs_cookie('host', 'archiveofourown.org', expires=2000000000),
                fs_cookie('other', 'example.com', expires=2000000000)]):
            jar.set_cookie(cookie)

        def names(url):
            return sorted(c.name for c in filter_cookies(jar, url))

        self.assertEqual(names('https://archiveofourown.org/works/1'),
                         ['dot', 'host'])
        self.assertEqual(names('https://www.archiveofourown.org/works/1'),
                         ['dot', 'host'])
        # Cookie domain only in the query or as the end of another
        # domain name must not send the cookie there.
        self.assertEqual(
            names('https://evil.example/?ref=archiveofourown.org'), [])
        self.assertEqual(names('https://notarchiveofourown.org/'), [])

    def test_session_cookies_are_kept(self):
        now = time.time()
        cookies = cookiejson_to_jarable([
            fs_cookie('session', '.example.com', expires=-1),
            fs_cookie('noexpiry', 'example.com'),
            fs_cookie('persistent', 'example.com', expires=now + 3600),
            fs_cookie('far', 'example.com', expires=253402300799)])
        byname = {c.name: c for c in cookies}

        for cookie in cookies:
            self.assertFalse(cookie.is_expired(now), cookie.name)
        self.assertIsNone(byname['session'].expires)
        self.assertTrue(byname['session'].discard)
        self.assertFalse(byname['persistent'].discard)
        self.assertEqual(byname['far'].expires, 30000000000)
        self.assertTrue(byname['persistent'].path_specified)

        header = cookie_header(cookies, 'https://www.example.com/')
        for name in ('session', 'noexpiry', 'persistent', 'far'):
            self.assertIn('%s=v' % name, header)


class FlareSolverrErrorTest(unittest.TestCase):
    def make_fetcher(self, data):
        fetcher = FlareSolverr_ProxyFetcher(default_config,
                                            default_config_list)

        def fs_error(*args, **kwargs):
            raise HTTPErrorFFF('http://localhost:8191/v1', 500,
                               'Server Error', data)
        fetcher.super_request = fs_error
        return fetcher

    def test_flaresolverr_json_error_message(self):
        fetcher = self.make_fetcher(
            b'{"status": "error", "message": "Timeout after 59.0 seconds."}')
        with self.assertRaises(HTTPErrorFFF) as cm:
            fetcher.request('GET', 'https://example.com/')
        self.assertEqual(cm.exception.error_msg,
                         'Flaresolverr says: Timeout after 59.0 seconds.')

    def test_non_json_error_passes_http_error_on(self):
        fetcher = self.make_fetcher(b'<html>502 Bad Gateway</html>')
        with self.assertRaises(HTTPErrorFFF) as cm:
            fetcher.request('GET', 'https://example.com/')
        self.assertEqual(cm.exception.status_code, 500)
        self.assertEqual(cm.exception.error_msg, 'Server Error')


class FlareSolverrIncludeImagesTest(unittest.TestCase):
    def make_configuration(self, use_flaresolverr_proxy):
        configuration = Configuration(['test1.com'], 'EPUB')
        configuration.read_string(
            '[defaults]\ninclude_images:true\n'
            '[overrides]\nuse_flaresolverr_proxy:%s\n' % use_flaresolverr_proxy)
        configuration.get_fetcher()
        return configuration

    def test_include_images_turned_off(self):
        configuration = self.make_configuration('true')
        self.assertFalse(configuration.getConfig('include_images'))

    def test_include_images_kept_withimages(self):
        configuration = self.make_configuration('withimages')
        self.assertEqual(configuration.getConfig('include_images'), 'true')


class CamoufoxCookieTest(unittest.TestCase):
    def test_session_cookies_are_kept(self):
        now = time.time()
        fetcher = CamoufoxFetcher(default_config, default_config_list)
        fetcher.browser = MagicMock()
        fetcher.browser.cookies.return_value = [
            {'name': 'session', 'value': 'v', 'domain': '.example.com',
             'path': '/', 'secure': True, 'expires': -1, 'httpOnly': True},
            {'name': 'persistent', 'value': 'v', 'domain': '.example.com',
             'path': '/', 'secure': True, 'expires': now + 3600,
             'httpOnly': True}]

        cookies = list(fetcher.get_cookiejar())
        for cookie in cookies:
            self.assertFalse(cookie.is_expired(now), cookie.name)

        header = cookie_header(cookies, 'https://www.example.com/')
        self.assertIn('session=v', header)
        self.assertIn('persistent=v', header)

    def test_get_cookiejar_does_not_start_browser_when_idle(self):
        from fanficfare.fetchers import camoufoxbrowser
        with patch.object(camoufoxbrowser.CamoufoxBrowserSingleton, '_instance', None):
            fetcher = CamoufoxFetcher(default_config, default_config_list)
            with patch.object(fetcher, 'get_browser', side_effect=AssertionError('should not start browser')):
                jar = fetcher.get_cookiejar()
            self.assertEqual(list(jar), [])

    def test_set_cookiejar_is_lazy_and_avoids_redundant_sync(self):
        from fanficfare.fetchers import camoufoxbrowser
        sent = []

        class FakeClone:
            def __init__(self):
                self.released = False
                self._cookies = []

            def cookies(self):
                return list(self._cookies)

            def set_cookie(self, name, value, domain, path):
                sent.append((name, value, domain, path))

            def release(self):
                self.released = True

        class FakeBrowser:
            def __init__(self, **kwargs):
                self.clones = []

            def clone_browser(self):
                clone = FakeClone()
                self.clones.append(clone)
                return clone

            def shutdown(self):
                pass

        with patch.object(camoufoxbrowser.CamoufoxBrowserSingleton, '_instance', None), \
             patch.object(camoufoxbrowser.CamoufoxBrowserSingleton, '_max_tabs', None), \
             patch.object(camoufoxbrowser, 'find_spec', return_value=None), \
             patch.object(camoufoxbrowser, 'CliCamoufoxBrowser', FakeBrowser):
            try:
                jar = CookieJar()
                jar.set_cookie(Cookie(
                    version=0, name='_otwarchive_session', value='v1',
                    port=None, port_specified=False,
                    domain='archiveofourown.org', domain_specified=False,
                    domain_initial_dot=False, path='/', path_specified=True,
                    secure=True, expires=None, discard=True,
                    comment=None, comment_url=None, rest={}, rfc2109=False))

                f1 = CamoufoxFetcher(default_config, default_config_list)
                f1.set_cookiejar(jar)
                # Setting cookiejar must NOT start Camoufox eagerly.
                self.assertIsNone(camoufoxbrowser.CamoufoxBrowserSingleton._instance)

                # First get_browser() pushes the cookie once.
                clone1 = f1.get_browser()
                self.assertEqual(sent, [('_otwarchive_session', 'v1', 'archiveofourown.org', '/')])

                # Browser rotates the session cookie; reading it marks v2 synced too.
                clone1._cookies = [{
                    'name': '_otwarchive_session', 'value': 'v2',
                    'domain': 'archiveofourown.org', 'path': '/',
                    'secure': True, 'expires': -1, 'httpOnly': True,
                }]
                f1.get_cookiejar()

                # A second fetcher with the shared jar must NOT re-send v1 or v2.
                f2 = CamoufoxFetcher(default_config, default_config_list)
                f2.set_cookiejar(jar)
                clone2 = f2.get_browser()
                self.assertEqual(sent, [('_otwarchive_session', 'v1', 'archiveofourown.org', '/')])

                # Explicit close() releases immediately and is idempotent.
                f1.close()
                f1.close()
                self.assertTrue(clone1.released)
                f2.close()
                self.assertTrue(clone2.released)
            finally:
                camoufoxbrowser.CamoufoxBrowserSingleton.close_browser()

    def test_302_retry_logs_resp2_status_without_attribute_error(self):
        import urllib.error
        from io import BytesIO

        class FakeResp(BytesIO):
            def __init__(self, data, url, status):
                super().__init__(data)
                self.url = url
                self.status = status

        fetcher = CamoufoxFetcher(default_config, default_config_list)
        fetcher.browser = MagicMock()
        fetcher.browser.open.side_effect = urllib.error.HTTPError(
            'https://archiveofourown.org/works/1', 302, 'Found', {}, None)
        fetcher.browser.open_novisit.return_value = FakeResp(
            b'<html>ok</html>', 'https://archiveofourown.org/works/1', 200)

        with patch('time.sleep'):
            resp = fetcher.request('GET', 'https://archiveofourown.org/works/1')
        self.assertEqual(resp.content, b'<html>ok</html>')
        self.assertEqual(resp.redirecturl, 'https://archiveofourown.org/works/1')


if __name__ == '__main__':
    unittest.main()
