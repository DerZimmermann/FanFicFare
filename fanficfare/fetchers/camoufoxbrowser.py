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

    def __new__(cls,*args,**kwargs):
        if cls._instance is None:
            with cls._lock:
                # Another thread could have created the instance
                # before we acquired the lock. So check that the
                # instance is still nonexistent.
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self,warmup,headless=True):
        # Only initialize once
        if not self._initialized:
            logger.debug("Initializing Camoufox singleton browser(headless=%s)"%headless)
            if find_spec('calibre') is not None:
                from calibre.web.automate.recipes import Browser as CamoufoxBrowser
            else:
                CamoufoxBrowser = CliCamoufoxBrowser
            self.browser = CamoufoxBrowser(
                warmup=warmup,
                headless=headless,
                # user_agent=kwargs['user_agent'],
                # verify_ssl_certificates=kwargs.get('verify_ssl_certificates', False),
                # # A tab per download thread, so that the images of an article
                # # are taken from the tab that rendered it
                # max_tabs=self.simultaneous_downloads,
                # warmup_excluded_domains=self.warmup_excluded_domains(),
                )
            self.headless = headless
            self._initialized = True
        elif getattr(self,'headless',True) != headless:
            logger.debug("Camoufox browser already started with headless=%s;"
                         " ignoring headless=%s"%(self.headless,headless))

    def clone_browser(self):
        """A browser sharing this one's Camoufox instance but with a tab of its own."""
        logger.debug("Cloning Camoufox singleton browser")
        return self.browser.clone_browser()

    @classmethod
    def close_browser(cls):
        """Close and discard the singleton's browser, if there is one.

        Used so a visible(hed) browser window doesn't linger after the
        foreground metadata pass in the calibre GUI process.  BG worker
        processes close their browsers by exiting.
        """
        instance = cls._instance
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
            cls._instance = None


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

