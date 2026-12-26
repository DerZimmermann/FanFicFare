# -*- coding: utf-8 -*-

# Copyright 2026 FanFicFare team
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

import logging
logger = logging.getLogger(__name__)

from contextlib import contextmanager
from importlib.util import find_spec
import threading

from .camoufoxbrowser_cli import Browser as CliCamoufoxBrowser

## Singleton code from:
## https://medium.com/analytics-vidhya/how-to-create-a-thread-safe-singleton-class-in-python-822e1170a7f6
class CamoufoxBrowserSingleton:
    _instance = None
    _lock = threading.Lock()
    _max_tabs = None

    def __new__(cls,*args,**kwargs):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self,warmup,max_tabs=None):
        # Hold the lock across initialization so concurrent threads
        # don't launch multiple browsers or clone before self.browser exists.
        with self._lock:
            if not self._initialized:
                tabs = max_tabs if max_tabs is not None else self._max_tabs
                logger.debug("Initializing Camoufox singleton browser(max_tabs=%s)"%tabs)
                if find_spec('calibre') is not None:
                    from calibre.web.automate.recipes import Browser as CamoufoxBrowser
                else:
                    CamoufoxBrowser = CliCamoufoxBrowser
                kwargs = {'warmup': warmup}
                if tabs is not None:
                    kwargs['max_tabs'] = tabs
                try:
                    self.browser = CamoufoxBrowser(
                        **kwargs,
                        # user_agent=kwargs['user_agent'],
                        # verify_ssl_certificates=kwargs.get('verify_ssl_certificates', False),
                        # warmup_excluded_domains=self.warmup_excluded_domains(),
                        )
                except BaseException:
                    type(self)._instance = None
                    raise
                self._synced_cookies = set()
                self._initialized = True

    def clone_browser(self):
        """A browser sharing this one's Camoufox instance but with a tab of its own."""
        logger.debug("Cloning Camoufox singleton browser")
        return self.browser.clone_browser()

    def mark_cookies_synced(self, cookie_keys):
        """Record cookie tuples already present in this browser instance."""
        with self._lock:
            self._synced_cookies.update(cookie_keys)

    def take_unsynced_cookies(self, cookies):
        """Return cookies not yet synced with this browser and mark them synced."""
        unsynced = []
        with self._lock:
            for c in cookies:
                key = (c.name, c.value, c.domain, c.path)
                if key not in self._synced_cookies:
                    self._synced_cookies.add(key)
                    unsynced.append(c)
        return unsynced

    @classmethod
    def set_max_tabs(cls, max_tabs):
        """Configure max_tabs to use when the singleton browser starts."""
        with cls._lock:
            cls._max_tabs = max_tabs

    @classmethod
    def get_running_instance(cls):
        """Return the singleton instance if initialized, without starting a browser."""
        with cls._lock:
            instance = cls._instance
            if instance is not None and instance._initialized:
                return instance
            return None

    @classmethod
    def get_running_browser(cls):
        """Return the underlying browser if already initialized, without starting one."""
        instance = cls.get_running_instance()
        if instance is not None:
            return getattr(instance, 'browser', None)
        return None

    @classmethod
    def close_browser(cls):
        """Close and discard the singleton's browser, if there is one."""
        with cls._lock:
            instance = cls._instance
            cls._instance = None
            cls._max_tabs = None
        if instance is not None and instance._initialized:
            browser = getattr(instance,'browser',None)
            if browser is not None:
                try:
                    if hasattr(browser,'shutdown'):
                        browser.shutdown()
                    elif hasattr(browser,'close'):
                        browser.close()
                except Exception as e:
                    logger.debug("Failed to close Camoufox browser: %s"%e)


@contextmanager
def cli_browser_session():
    """Bound standalone browser lifetime to one CLI invocation, even on error.

    Calibre owns its browser's lifetime; leave it running for plugin jobs.
    """
    try:
        yield
    finally:
        instance = CamoufoxBrowserSingleton._instance
        if (instance is not None and instance._initialized and
                isinstance(instance.browser, CliCamoufoxBrowser)):
            try:
                instance.browser.close()
            finally:
                CamoufoxBrowserSingleton._instance = None

