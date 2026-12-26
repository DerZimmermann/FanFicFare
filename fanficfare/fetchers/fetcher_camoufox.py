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

from contextlib import nullcontext
import urllib
from http import cookiejar as cj

from .. import exceptions

from .log import make_log
from .base_fetcher import FetcherResponse, Fetcher
from .camoufoxbrowser import CamoufoxBrowserSingleton

class CamoufoxFetcher(Fetcher):
    def __init__(self,getConfig_fn,getConfigList_fn):
        super(CamoufoxFetcher,self).__init__(getConfig_fn,getConfigList_fn)
        self.browser = None
        self._singleton = None

    def _snapshot_cookiejar(self, cookiejar):
        if not cookiejar:
            return []
        lock = getattr(cookiejar, '_cookies_lock', None)
        with (lock if lock is not None else nullcontext()):
            return list(cookiejar)

    def _sync_cookiejar_to_browser(self):
        if self.browser is None or not self.cookiejar:
            return
        cookies = self._snapshot_cookiejar(self.cookiejar)
        if not cookies:
            return
        if self._singleton is not None:
            cookies = self._singleton.take_unsynced_cookies(cookies)
        for c in cookies:
            # logger.debug(f'{c=}')
            self.browser.set_cookie(c.name,c.value,c.domain,c.path)

    def get_cookiejar(self,filename=None,mozilla=False):
        self.cookiejar = super(CamoufoxFetcher,self).get_cookiejar(filename,mozilla)
        singleton = self._singleton
        browser = self.browser
        if browser is None:
            # Don't cold-start Camoufox just to read an empty cookiejar
            # (e.g. during foreground queuing with bgmeta=True).
            singleton = CamoufoxBrowserSingleton.get_running_instance()
            if singleton is not None:
                browser = getattr(singleton, 'browser', None)
        if browser is not None:
            synced_keys = []
            for c in browser.cookies():
                # logger.debug(f'{c=}')
                ## session cookies come as -1, cookiejar treats that as
                ## long expired and doesn't send them.
                expires = c['expires'] if c['expires'] and c['expires'] > 0 else None
                synced_keys.append((c['name'], c['value'], c['domain'], c['path']))
                self.cookiejar.set_cookie(cj.Cookie(
                        version=0,
                        name=c['name'],
                        value=c['value'],
                        port=None,
                        port_specified=False,
                        domain=c['domain'],
                        domain_specified=False,
                        domain_initial_dot=False,
                        path=c['path'],
                        path_specified=True,
                        secure=c['secure'],
                        expires=expires,
                        discard=expires is None,
                        comment=None,
                        comment_url=None,
                        rest={'HttpOnly': c['httpOnly']},
                        rfc2109=False))
            if synced_keys and singleton is not None and hasattr(singleton, 'mark_cookies_synced'):
                singleton.mark_cookies_synced(synced_keys)
        return self.cookiejar

    def set_cookiejar(self,cookiejar):
        super(CamoufoxFetcher,self).set_cookiejar(cookiejar)
        # logger.debug("Camoufox set_cookiejar")
        # Defer pushing cookies until the browser is actually needed,
        # so skipped/cached/bgmeta books don't start Camoufox.
        if self.browser is not None:
            self._sync_cookiejar_to_browser()

    def get_browser(self):
        if self.browser is None:
            self._singleton = CamoufoxBrowserSingleton(
                self.getConfig("do_camoufox_warmup"))
            self.browser = self._singleton.clone_browser()
            self._sync_cookiejar_to_browser()
        return self.browser

    def request(self,method,url,headers=None,parameters=None):
        '''Returns a FetcherResponse regardless of mechanism'''
        if method not in ('GET','POST'):
            raise NotImplementedError()
        resp = None
        resp2 = None
        try:
            logger.debug(make_log('CamoufoxFetcher',method,url,hit='REQ',bar='-'))
            timeout = 60.0
            try:
                timeout = float(self.getConfig("connect_timeout",timeout))
            except Exception as e:
                logger.error("connect_timeout setting failed: %s -- Using default value(%s)"%(e,timeout))

            ## Nothing done with base_fetcher.make_headers().  I don't
            ## think we need to.

            data = b''
            retry = False
            ## data is None == GET, has data == POST
            try:
                resp = self.get_browser().open(url,
                                               data=parameters,
                                               timeout=timeout)
                logger.debug("response code:%s"%resp.status)
                data = resp.read()
                # logger.debug(data)
            except urllib.error.URLError as e:
                status = getattr(e,'code', 0)
                logger.debug(f"URLError status code:{status}")
                if status == 302:
                    logger.debug(f"URLError status code:{status} do retry")
                    retry = True
                else:
                    raise

            if b'<title>Making sure you\'re not a bot!</title>' in data:
                logger.debug(f"Anubis detected, do retry")
                retry = True

            if retry:
                sleepsec = 20
                logger.debug(f"sleep({sleepsec}) then retry with open_novisit()")
                import time
                time.sleep(sleepsec)
                ## as_document=False same as open_novisit()
                resp2 = self.get_browser().open_novisit(url,
                                                        data=parameters,
                                                        timeout=timeout)
                logger.debug("resp2 code:%s"%resp2.status)
                return FetcherResponse(resp2.read(),
                                       resp2.url)
            return FetcherResponse(data,
                                   resp.url)

        except urllib.error.URLError as e:
            ## not RequestsHTTPError(requests.exceptions.HTTPError) or
            ## urllib.error import HTTPError because we want code
            ## *and* content for that one trekfanfiction catch.
            raise exceptions.HTTPErrorFFF(
                url,
                getattr(e,'code', 'No status code'),
                getattr(e,'reason', 'No given reason'),
                None # don't have data here.
                )
        finally:
            if resp is not None:
                resp.close()
            if resp2 is not None:
                resp2.close()

    def close(self):
        if self.browser is not None:
            browser = self.browser
            self.browser = None
            logger.debug("browser clone released")
            try:
                browser.release()
            except Exception as e:
                logger.debug("Failed to release Camoufox browser clone: %s"%e)

    def __del__(self):
        self.close()
