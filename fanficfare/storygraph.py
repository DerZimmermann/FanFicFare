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

'''
Site independent model for the Calibre plugin's Story Map: the
library's books of one site plus works found on author and search
list pages, connected by series, author and tag similarity.

No network access and no Qt here.  The plugin fetches the list pages
(GetURLs.get_urls_from_page()), keeps them in a cache (functions at
the end of this module) and builds the graph with build_graph().
'''

import datetime
import html
import json
import logging
import math
import re
from collections import defaultdict, namedtuple
from urllib.parse import urlparse

from . import adapters
from .adapters.base_otw_adapter import BaseOTWAdapter
from .discover import (TAG_KIND_WEIGHTS, ao3_author_works_url, get_tags,
                       to_int, make_ao3_search_urls)

logger = logging.getLogger(__name__)

## tag kinds kept separately when known (list page blurbs or story
## metadata).  Calibre's tags have them all merged.
KINDS = ('fandoms', 'ships', 'characters', 'freeformtags')

## Normalized tags that say nothing about what a story is about.
STOP_TAGS = frozenset([
        'complete', 'completed', 'in-progress', 'in progress',
        'f/f', 'f/m', 'm/m', 'gen', 'multi', 'other',
        'fanfiction', 'fff story gone', 'fff frozen url',
        'no archive warnings apply',
        'creator chose not to use archive warnings',
        'choose not to use archive warnings',
        'graphic depictions of violence', 'major character death',
        'rape/non-con', 'underage', 'underage sex',
        'general audiences', 'teen and up audiences', 'mature',
        'explicit', 'not rated',
        ])

## Author names that aren't one author.
SKIP_AUTHOR_NAMES = frozenset(['anonymous', 'orphan_account'])
SKIP_AUTHOR_RE = re.compile(r'/users/orphan_account(/|$)', re.I)

OTW_WORK_RE = re.compile(r'^https?://[^/]+(?:/collections/[^/]+)?/works/0*(\d+)', re.I)
SERIES_RE = re.compile(r'^(.*?)\s*\[([\d.]+)\]$')

EDGE_KINDS = ('series', 'author', 'tag')
EDGE_PRIORITY = {'series': 3, 'author': 2, 'tag': 1}
## how strongly each kind of edge pulls in the layout.
EDGE_LAYOUT_WEIGHT = {'series': 1.0, 'author': 0.8, 'tag': 0.4}

DEFAULT_PARAMS = {
    ## tag similarity edges between library books, per book.
    'tag_edges_per_book': 2,
    ## minimum weighted Jaccard similarity for tag edges.
    'min_similarity': 0.1,
    ## minimum similarity to attach a search result to a library
    ## book other than the search's own seed books.
    'attach_min': 0.05,
    ## search results kept per search page.
    'similar_per_book': 10,
    ## attach to a second book when it's almost as similar.
    'second_anchor_ratio': 0.85,
    ## tags on more stories than this aren't used to find
    ## candidates (they still count in the similarity).
    'max_postings': 200,
    }

## ---------------- keys ----------------

_classify_cache = {}

def classify_url(url):
    '''
    (key, site, is_otw) for a story URL, None if no adapter takes
    it.  key is the normalized story URL for OTW sites (any host
    variant, collection or chapter URL) and the URL itself for other
    sites, whose library identifiers FFF stores normalized already.
    '''
    if not url:
        return None
    if url in _classify_cache:
        return _classify_cache[url]
    result = None
    try:
        cls = adapters.get_site_class(url)
    except Exception as e:
        logger.debug("classify_url(%s) failed: %s" % (url, e))
        cls = None
    if cls:
        site = cls.getSiteDomain()
        is_otw = issubclass(cls, BaseOTWAdapter)
        key = url.strip()
        if is_otw:
            key = otw_work_key(key, site) or key
        result = (key, site, is_otw)
    if len(_classify_cache) > 100000:
        _classify_cache.clear()
    _classify_cache[url] = result
    return result

def otw_work_key(url, site):
    m = OTW_WORK_RE.match(url or '')
    if not m:
        return None
    return 'https://%s/works/%s' % (site, m.group(1))

def author_works_url(author_url, site=None):
    '''
    The author's (or pseud's) works list URL, on site if given, None
    for Anonymous, orphan_account and non-OTW author URLs.
    '''
    works = ao3_author_works_url(author_url)
    if not works or SKIP_AUTHOR_RE.search(works):
        return None
    if site:
        parsed = urlparse(works)
        works = 'https://%s%s' % (site, parsed.path)
    return works

def author_key(url=None, name=None, site=None):
    works = author_works_url(url, site) if url else None
    if works:
        parsed = urlparse(works)
        return 'u:%s%s' % (parsed.netloc.lower(), parsed.path.lower())
    name = norm_text(name)
    if name and name not in SKIP_AUTHOR_NAMES:
        return 'n:' + name
    return None

def series_key(url=None, name=None):
    if url:
        return url.strip().rstrip('/').lower()
    name = norm_text(name)
    if name:
        return 'n:' + name
    return None

def split_series(text):
    '''"Name [3]" -> ("Name", 3.0), "Name" -> ("Name", None)'''
    text = (text or '').strip()
    m = SERIES_RE.match(text)
    if m:
        try:
            return (m.group(1), float(m.group(2)))
        except ValueError:
            pass
    return (text, None)

def norm_text(text):
    return re.sub(r'\s+', ' ', text or '').strip().casefold()

def norm_tag(tag):
    return norm_text(tag)

def strip_html(text):
    text = re.sub(r'<[^>]+>', ' ', text or '')
    return re.sub(r'\s+', ' ', html.unescape(text)).strip()

def as_list(val):
    '''Calibre and metadata values: None, str (comma list), list or tuple.'''
    if val is None:
        return []
    if isinstance(val, (list, tuple, set, frozenset)):
        return [ str(x).strip() for x in val if x is not None and str(x).strip() ]
    return get_tags({'v': str(val)}, 'v')

## ---------------- work records ----------------

def date_str(val):
    if isinstance(val, (datetime.date, datetime.datetime)):
        return val.strftime('%Y-%m-%d')
    return str(val or '')[:10]

def work_from_metadata(md, key=None, summary_limit=300):
    '''
    JSON safe record of a story from a list page blurb or story
    metadata dict.  key: the story's key (normalized URL), from
    classify_url(storyUrl) if not given.
    '''
    url = md.get('storyUrl') or ''
    if not key:
        c = classify_url(url)
        key = c[0] if c else url
    series = []
    for i in range(10):
        name = md.get('series%02d' % i)
        if not name:
            continue
        (name, index) = split_series(name)
        series.append([name, md.get('series%02dUrl' % i) or None, index])
    if not series and md.get('series'):
        (name, index) = split_series(md.get('series'))
        series.append([name, md.get('seriesUrl') or None, index])
    summary = strip_html(md.get('description'))
    if summary_limit and len(summary) > summary_limit:
        summary = summary[:summary_limit].rstrip() + '…'
    return {
        'url': key,
        'title': strip_html(str(md.get('title') or '')) or key,
        'authors': as_list(md.get('author')),
        'author_urls': as_list(md.get('authorUrl')),
        'fandoms': as_list(md.get('fandoms')),
        'ships': as_list(md.get('ships')),
        'characters': as_list(md.get('characters')),
        'freeformtags': as_list(md.get('freeformtags')),
        'rating': str(md.get('rating') or ''),
        'words': to_int(md.get('numWords') or 0),
        'kudos': to_int(md.get('kudos') or 0),
        'chapters': str(md.get('chapterslashtotal') or md.get('numChapters') or ''),
        'status': str(md.get('status') or ''),
        'updated': date_str(md.get('dateUpdated')),
        'series': series,
        'summary': summary,
        }

_META_DIV_RE = re.compile(r'<div\b([^>]*)>(.*?)</div>', re.S | re.I)
_ATTR_RE = re.compile(r'''([\w-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')''')
_LI_RE = re.compile(r'<li\b[^>]*>(.*?)</li>', re.S | re.I)
SAVED_META_KEYS = frozenset(['title', 'author', 'authorUrl', 'fandoms',
                             'ships', 'characters', 'freeformtags',
                             'numWords', 'kudos', 'status',
                             'chapterslashtotal', 'series', 'seriesUrl',
                             'rating'])
SAVED_SERIES_RE = re.compile(r'^series\d\d(Url)?$')

def parse_saved_metadata(text):
    '''
    Selected metadata from a story's dump_html_metadata(), as saved
    in the plugin's "save metadata" column.  A light regexp parser,
    Story.load_html_metadata() is much too slow for a whole library.
    '''
    md = {}
    for m in _META_DIV_RE.finditer(text or ''):
        attrs = {}
        for a in _ATTR_RE.finditer(m.group(1)):
            attrs[a.group(1).lower()] = a.group(2) if a.group(2) is not None else a.group(3)
        key = attrs.get('id')
        classes = (attrs.get('class') or '').split()
        if 'metadata' not in classes or not key:
            continue
        if key not in SAVED_META_KEYS and not SAVED_SERIES_RE.match(key):
            continue
        body = m.group(2)
        if 'list' in classes:
            md[key] = [ x for x in (strip_html(li) for li in _LI_RE.findall(body)) if x ]
        else:
            md[key] = strip_html(body)
    return md

## ---------------- graph ----------------

Edge = namedtuple('Edge', 'a b kind weight shared')

class StoryNode(object):
    __slots__ = ('key', 'url', 'site', 'title', 'authors', 'author_urls',
                 'author_keys', 'series', 'kinded', 'merged', 'tags',
                 'rating', 'words', 'kudos', 'chapters', 'status', 'updated',
                 'summary', 'calibre_ids', 'in_library', 'rejected', 'queued',
                 'gone', 'sources')

    def __init__(self, key, site):
        self.key = key
        self.url = key
        self.site = site
        self.title = ''
        self.authors = []
        self.author_urls = []
        self.author_keys = []
        ## [(series key, name, index or None)]
        self.series = []
        ## {kind:[tags]} when known, else None.
        self.kinded = None
        ## Calibre's tags, kinds unknown.
        self.merged = []
        ## normalized tags without STOP_TAGS, set by StoryGraph.
        self.tags = frozenset()
        self.rating = ''
        self.words = 0
        self.kudos = 0
        self.chapters = ''
        self.status = ''
        self.updated = ''
        self.summary = ''
        self.calibre_ids = []
        self.in_library = False
        self.rejected = False
        self.queued = False
        self.gone = False
        ## pages the story was found on, dicts with kind, page, name.
        self.sources = []

    @property
    def fandoms(self):
        if self.kinded:
            return self.kinded.get('fandoms', [])
        return []

    def kind_metadata(self, vocab=None):
        '''
        {kind:[tags]} for discover.build_tag_profile(), with kinds
        guessed from vocab {normalized tag:(kind, display tag)} for
        Calibre's merged tags.
        '''
        md = dict( (kind, list((self.kinded or {}).get(kind) or [])) for kind in KINDS )
        have = set( norm_tag(t) for kind in KINDS for t in md[kind] )
        for tag in self.merged:
            ntag = norm_tag(tag)
            known = (vocab or {}).get(ntag)
            if known and ntag not in have:
                have.add(ntag)
                md[known[0]].append(known[1])
        return md

    def has_kinds(self, vocab=None):
        md = self.kind_metadata(vocab)
        return any(md.get(kind) for kind in KINDS)

    def __repr__(self):
        return '<StoryNode %s %r%s>' % (self.key, self.title,
                                        ' lib' if self.in_library else '')

class StoryGraph(object):
    def __init__(self, site, params=None):
        self.site = site
        self.params = dict(DEFAULT_PARAMS)
        self.params.update(params or {})
        self.nodes = {}
        ## {(a,b):Edge} with a < b
        self.edges = {}
        self.adj = defaultdict(set)
        ## {normalized tag:weight}
        self.weights = {}
        ## {normalized tag:(kind, display tag)} from kinded nodes.
        self.vocab = {}
        ## {normalized tag:display tag}
        self.display = {}
        self._totals = {}

    ## -- nodes

    def add_library_book(self, book):
        '''
        book: dict with key, calibre_id, title, authors, author_urls
        (aligned with authors, None for unknown), series name,
        series_index, series_url, tags (Calibre's), optional kinded
        {kind:[tags]}, words, kudos, status, gone.
        '''
        key = book['key']
        node = self.nodes.get(key)
        if node is None:
            node = StoryNode(key, self.site)
            self.nodes[key] = node
        if book.get('calibre_id') is not None and book['calibre_id'] not in node.calibre_ids:
            node.calibre_ids.append(book['calibre_id'])
        if node.in_library:
            ## same story twice in library, keep the first's data.
            return node
        node.in_library = True
        node.url = book.get('url') or key
        node.title = book.get('title') or key
        node.authors = as_list(book.get('authors'))
        author_urls = list(book.get('author_urls') or [])
        node.author_urls = [ x for x in author_urls if x ]
        for i, name in enumerate(node.authors):
            url = author_urls[i] if i < len(author_urls) else None
            self._add_author_key(node, author_key(url, name, self.site))
        for url in node.author_urls:
            self._add_author_key(node, author_key(url, None, self.site))
        if book.get('series'):
            (name, index) = split_series(book['series'])
            if book.get('series_index') is not None:
                index = book['series_index']
            self._add_series(node, name, book.get('series_url'), index)
        node.merged = as_list(book.get('tags'))
        kinded = book.get('kinded')
        if kinded and any(kinded.get(kind) for kind in KINDS):
            node.kinded = dict( (kind, as_list(kinded.get(kind))) for kind in KINDS )
        node.words = to_int(book.get('words') or 0)
        node.kudos = to_int(book.get('kudos') or 0)
        node.status = book.get('status') or ''
        node.chapters = str(book.get('chapters') or '')
        node.gone = bool(book.get('gone'))
        return node

    def add_work(self, work, source=None):
        '''
        Add a work record (work_from_metadata()) found on a list page,
        or merge it into the library book it is.
        '''
        key = work['url']
        node = self.nodes.get(key)
        if node is None:
            node = StoryNode(key, self.site)
            self.nodes[key] = node
            node.title = work.get('title') or key
            node.authors = list(work.get('authors') or [])
        if source is not None and source not in node.sources:
            node.sources.append(source)
        ## list page data is newer and has tag kinds, library data
        ## stays for what the list page doesn't have.
        kinded = dict( (kind, list(work.get(kind) or [])) for kind in KINDS )
        if any(kinded.values()):
            node.kinded = kinded
        for url in work.get('author_urls') or []:
            if url not in node.author_urls:
                node.author_urls.append(url)
            self._add_author_key(node, author_key(url, None, self.site))
        if not node.author_keys:
            for name in node.authors:
                self._add_author_key(node, author_key(None, name, self.site))
        for (name, url, index) in work.get('series') or []:
            self._add_series(node, name, url, index)
        for attr in ('words', 'kudos'):
            if work.get(attr):
                setattr(node, attr, work[attr])
        for attr in ('rating', 'chapters', 'status', 'updated', 'summary'):
            if work.get(attr):
                setattr(node, attr, work[attr])
        return node

    def _add_author_key(self, node, akey):
        if akey and akey not in node.author_keys:
            node.author_keys.append(akey)

    def _add_series(self, node, name, url, index):
        skey = series_key(url, name)
        if not skey:
            return
        if index is not None:
            try:
                index = float(index)
            except (TypeError, ValueError):
                index = None
        for i, (oldkey, oldname, oldindex) in enumerate(node.series):
            if oldkey == skey or (url and oldkey == series_key(None, name)):
                ## same series, URL known now.
                node.series[i] = (skey, name or oldname,
                                  index if index is not None else oldindex)
                return
        node.series.append((skey, name, index))

    def remove_node(self, key):
        self.nodes.pop(key, None)
        for other in self.adj.pop(key, set()):
            self.adj[other].discard(key)
            self.edges.pop(pair(key, other), None)

    def library_keys(self):
        return sorted( k for k, n in self.nodes.items() if n.in_library )

    def discovered_keys(self):
        return sorted( k for k, n in self.nodes.items() if not n.in_library )

    ## -- tags and similarity

    def compute_tags(self):
        self.vocab = {}
        self.display = {}
        counts = defaultdict(lambda : defaultdict(int))
        for key in sorted(self.nodes):
            node = self.nodes[key]
            if node.kinded:
                for kind in KINDS:
                    for tag in node.kinded.get(kind, []):
                        ntag = norm_tag(tag)
                        counts[ntag][kind] += 1
                        self.display.setdefault(ntag, tag)
        for ntag, kinds in counts.items():
            kind = sorted(kinds.items(), key=lambda x : (-x[1], x[0]))[0][0]
            self.vocab[ntag] = (kind, self.display[ntag])
        for key in sorted(self.nodes):
            node = self.nodes[key]
            ## library books can have both, kinded ones only partly
            ## (custom columns) or from a list page.
            tags = list(node.merged)
            if node.kinded:
                tags.extend( t for kind in KINDS for t in node.kinded.get(kind, []) )
            ntags = set()
            for tag in tags:
                ntag = norm_tag(tag)
                if ntag and ntag not in STOP_TAGS:
                    ntags.add(ntag)
                    self.display.setdefault(ntag, tag)
            node.tags = frozenset(ntags)
        self.weights = tag_weights([ n.tags for n in self.nodes.values() ],
                                   self.vocab)
        self._totals = dict( (k, sum( self.weights.get(t, 0.0) for t in n.tags ))
                             for k, n in self.nodes.items() )

    def similarity(self, a, b):
        '''(score, [shared display tags, heaviest first])'''
        (score, shared) = similarity(self.nodes[a].tags, self.nodes[b].tags,
                                     self.weights)
        return (score, [ self.display.get(t, t) for t in shared ])

    def score(self, a, b):
        return self.similarity(a, b)[0]

    def similar(self, sources, targets):
        '''
        {source key:[(score, target key)]} best first, for targets
        sharing a tag with source.  Uses an inverted index of the
        targets' tags, tags on more than max_postings targets aren't
        used to find candidates.
        '''
        weights = self.weights
        index = defaultdict(list)
        for key in sorted(targets):
            for tag in self.nodes[key].tags:
                if weights.get(tag, 0.0) > 0:
                    index[tag].append(key)
        max_postings = max(self.params['max_postings'], len(targets) // 5)
        result = {}
        for skey in sorted(sources):
            snode = self.nodes[skey]
            inter = defaultdict(float)
            for tag in snode.tags:
                postings = index.get(tag)
                if postings and len(postings) <= max_postings:
                    w = weights[tag]
                    for tkey in postings:
                        inter[tkey] += w
            inter.pop(skey, None)
            stotal = self._totals.get(skey, 0.0)
            scored = []
            for tkey, shared in inter.items():
                union = stotal + self._totals.get(tkey, 0.0) - shared
                if union > 0:
                    scored.append((shared / union, tkey))
            scored.sort(key=lambda x : (-x[0], x[1]))
            result[skey] = scored
        return result

    ## -- edges

    def add_edge(self, a, b, kind, weight=1.0, shared=()):
        if a == b:
            return False
        p = pair(a, b)
        old = self.edges.get(p)
        if old is not None and EDGE_PRIORITY[old.kind] >= EDGE_PRIORITY[kind]:
            return False
        self.edges[p] = Edge(p[0], p[1], kind, weight, list(shared))
        self.adj[a].add(b)
        self.adj[b].add(a)
        return True

    def connected(self, a, b):
        return b in self.adj.get(a, ())

    def neighbors(self, key):
        return sorted(self.adj.get(key, ()))

    def node_edges(self, key):
        return [ self.edges[pair(key, other)] for other in self.neighbors(key) ]

    def layout_edges(self):
        '''[(a, b, weight)] for graphlayout.'''
        return [ (e.a, e.b, EDGE_LAYOUT_WEIGHT[e.kind] * (0.5 + e.weight if e.kind == 'tag' else 1.0))
                 for p, e in sorted(self.edges.items()) ]

    def build_edges(self):
        self.edges = {}
        self.adj = defaultdict(set)
        self._series_edges()
        self._author_edges()
        self._tag_edges()
        self._anchor_discovered()

    def _resolve_series_names(self):
        '''Series known by name only (no link in Calibre) take the URL
        key another story has for the same name.'''
        byname = {}
        for key in sorted(self.nodes):
            for (skey, name, index) in self.nodes[key].series:
                if not skey.startswith('n:'):
                    byname.setdefault(series_key(None, name), skey)
        for node in self.nodes.values():
            node.series = [ (byname.get(skey, skey) if skey.startswith('n:') else skey, name, index)
                            for (skey, name, index) in node.series ]

    def series_groups(self):
        groups = defaultdict(list)
        for key in sorted(self.nodes):
            for (skey, name, index) in self.nodes[key].series:
                groups[skey].append((index if index is not None else float('inf'),
                                     norm_text(self.nodes[key].title), key))
        return dict( (skey, [ x[2] for x in sorted(members) ])
                     for skey, members in groups.items() )

    def _series_edges(self):
        self._resolve_series_names()
        for skey, members in sorted(self.series_groups().items()):
            for a, b in zip(members, members[1:]):
                self.add_edge(a, b, 'series', 1.0)

    def author_groups(self, library_only=True):
        groups = defaultdict(list)
        for key in sorted(self.nodes):
            node = self.nodes[key]
            if library_only and not node.in_library:
                continue
            for akey in node.author_keys:
                groups[akey].append(key)
        return dict(groups)

    def _author_edges(self):
        '''Maximum similarity spanning tree of each author's library
        books, k-1 edges instead of all k*(k-1)/2 pairs.'''
        for akey, members in sorted(self.author_groups().items()):
            if len(members) < 2:
                continue
            intree = [members[0]]
            rest = set(members[1:])
            best = dict( (m, (self.score(members[0], m), members[0])) for m in rest )
            while rest:
                m = sorted(rest, key=lambda x : (-best[x][0], x))[0]
                (score, other) = best[m]
                rest.discard(m)
                intree.append(m)
                self.add_edge(m, other, 'author', max(score, 0.5))
                for r in rest:
                    s = self.score(m, r)
                    if s > best[r][0] or (s == best[r][0] and m < best[r][1]):
                        best[r] = (s, m)

    def _tag_edges(self):
        per_book = self.params['tag_edges_per_book']
        min_sim = self.params['min_similarity']
        lib = self.library_keys()
        if per_book <= 0 or len(lib) < 2:
            return
        similar = self.similar(lib, lib)
        for key in lib:
            for (score, other) in similar[key][:per_book]:
                if score < min_sim:
                    break
                if not self.connected(key, other):
                    self.add_edge(key, other, 'tag', score,
                                  self.similarity(key, other)[1][:5])

    def _anchor_discovered(self):
        '''Each discovered story attaches to the library book(s) it's
        most related to, discovered stories aren't connected to each
        other (except in series).'''
        lib = set(self.library_keys())
        if not lib:
            return
        series_with_lib = set( skey for skey, members in self.series_groups().items()
                               if any(m in lib for m in members) )
        authors = self.author_groups()
        attach_min = self.params['attach_min']
        disc = self.discovered_keys()
        similar = self.similar(disc, lib) if disc else {}
        for key in disc:
            node = self.nodes[key]
            if any(skey in series_with_lib for (skey, n, i) in node.series):
                ## the series chain holds it to the library.
                continue
            kinds = set( s.get('kind') for s in node.sources )
            if 'author' in kinds:
                ## the library books the author page was fetched for,
                ## and others by the same author.
                cands = set()
                for s in node.sources:
                    if s.get('kind') == 'author':
                        cands.update( x for x in s.get('seeds', []) if x in lib )
                for akey in node.author_keys:
                    cands.update(authors.get(akey, []))
                if cands:
                    self._add_anchor(key, sorted( ((self.score(key, c), c) for c in cands),
                                                  key=lambda x : (-x[0], x[1]) ),
                                     'author')
            if kinds - set(['author']) or not self.adj.get(key):
                ## the most similar library books, else the search's seeds.
                best = [ (score, other) for (score, other) in similar.get(key, [])
                         if score >= attach_min ][:2]
                if not best:
                    seeds = set()
                    for s in node.sources:
                        seeds.update( x for x in s.get('seeds', []) if x in lib )
                    best = sorted( ((self.score(key, x), x) for x in seeds),
                                   key=lambda x : (-x[0], x[1]) )[:2]
                if best:
                    self._add_anchor(key, best, 'tag')

    def _add_anchor(self, key, scored, kind):
        ratio = self.params['second_anchor_ratio']
        min_sim = self.params['min_similarity']
        (score, other) = scored[0]
        self.add_edge(key, other, kind, max(score, 0.3) if kind == 'author' else score,
                      self.similarity(key, other)[1][:5])
        if len(scored) > 1:
            (score2, other2) = scored[1]
            if score2 >= min_sim and score2 >= ratio * score:
                self.add_edge(key, other2, kind,
                              max(score2, 0.3) if kind == 'author' else score2,
                              self.similarity(key, other2)[1][:5])

    ## -- summary

    def counts(self):
        c = {'library': 0, 'discovered': 0, 'rejected': 0, 'queued': 0}
        for node in self.nodes.values():
            if node.in_library:
                c['library'] += 1
            elif node.rejected:
                c['rejected'] += 1
            else:
                c['discovered'] += 1
                if node.queued:
                    c['queued'] += 1
        for kind in EDGE_KINDS:
            c[kind] = sum( 1 for e in self.edges.values() if e.kind == kind )
        return c

def pair(a, b):
    return (a, b) if a < b else (b, a)

def tag_weights(tagsets, vocab=None, max_df_ratio=0.5, min_n=10):
    '''
    {normalized tag:weight}: the kind's weight in TAG_KIND_WEIGHTS
    times a smoothed inverse document frequency.  Tags on more than
    max_df_ratio of the stories weigh nothing once there are min_n
    stories, so one fandom libraries aren't all connected.  Tags of
    unknown kind that look like ships (A/B, A & B) count as ships.
    '''
    tagsets = [ t for t in tagsets if t ]
    n = len(tagsets)
    df = defaultdict(int)
    for tags in tagsets:
        for tag in tags:
            df[tag] += 1
    vocab = vocab or {}
    weights = {}
    for tag, count in df.items():
        if n >= min_n and count > max_df_ratio * n:
            weights[tag] = 0.0
            continue
        kind = vocab.get(tag, (None,))[0]
        if kind is None and ('/' in tag or ' & ' in tag):
            kind = 'ships'
        weights[tag] = TAG_KIND_WEIGHTS.get(kind, 1.0) * math.log(1.0 + float(n) / count)
    return weights

def similarity(a, b, weights):
    '''Weighted Jaccard: (score 0..1, [shared tags, heaviest first])'''
    if not a or not b:
        return (0.0, [])
    shared = a & b
    if not shared:
        return (0.0, [])
    inter = sum( weights.get(t, 0.0) for t in shared )
    union = sum( weights.get(t, 0.0) for t in (a | b) )
    if union <= 0:
        return (0.0, [])
    tags = sorted( (t for t in shared if weights.get(t, 0.0) > 0),
                   key=lambda t : (-weights[t], t) )
    return (inter / union, tags)

def build_graph(site, library_books, section=None, params=None, is_rejected=None):
    '''
    The Story Map of site: library_books (see
    StoryGraph.add_library_book()) plus the works on the cached
    pages in section (see site_section()).  is_rejected(url) marks
    discovered stories on the reject list.
    '''
    graph = StoryGraph(site, params)
    for book in library_books:
        graph.add_library_book(book)
    if section:
        pages = sorted(section.get('pages', {}).items(),
                       key=lambda x : (x[1].get('fetched') or '', x[0]))
        works = section.get('works', {})
        for url, page in pages:
            source = {'kind': page.get('kind'), 'page': url,
                      'name': page.get('name') or url,
                      'seeds': list(page.get('seeds') or [])}
            for key in page.get('urls') or []:
                work = works.get(key)
                if work:
                    graph.add_work(work, source)
    ## stories only seen as story pages (books since removed from the
    ## library) aren't discoveries.
    for key in graph.discovered_keys():
        if all( s.get('kind') == 'story' for s in graph.nodes[key].sources ):
            graph.remove_node(key)
    if is_rejected:
        for key in graph.discovered_keys():
            try:
                graph.nodes[key].rejected = bool(is_rejected(graph.nodes[key].url))
            except Exception as e:
                logger.debug("is_rejected(%s) failed: %s" % (key, e))
    graph.compute_tags()
    _trim_search_results(graph)
    graph.build_edges()
    return graph

def _trim_search_results(graph):
    '''Keep the similar_per_book most similar new stories of each
    search page, by similarity to the page's seed books.'''
    keep = graph.params['similar_per_book']
    bypage = defaultdict(list)
    for key in graph.discovered_keys():
        node = graph.nodes[key]
        for source in node.sources:
            if source.get('kind') == 'search':
                bypage[source['page']].append((key, source))
    for page, members in sorted(bypage.items()):
        candidates = [ (k, s) for (k, s) in members if not graph.nodes[k].rejected ]
        seeds = [ x for x in members[0][1].get('seeds', []) if x in graph.nodes ]
        def best(k):
            if not seeds:
                return 0.0
            return max( graph.score(k, s) for s in seeds )
        ranked = sorted(candidates, key=lambda x : (-best(x[0]), x[0]))
        kept = set( k for (k, s) in ranked[:keep] )
        for (k, s) in members:
            if k not in kept:
                node = graph.nodes[k]
                node.sources = [ x for x in node.sources if x is not s ]
                if not node.sources:
                    graph.remove_node(k)

## ---------------- discovery planning ----------------

def author_targets(graph, section, now, max_authors, max_age_days,
                   selected=None, force=False):
    '''
    Author works pages to fetch for the library books (or the
    selected keys' library books).  Returns (targets, info), targets
    [{'url','name','author','seeds'}] never fetched first, then oldest,
    then most library books; info {'total','fresh','no_link'}.
    '''
    pages = (section or {}).get('pages', {})
    found = {}
    no_link = 0
    keys = sorted(selected) if selected is not None else graph.library_keys()
    for key in keys:
        node = graph.nodes.get(key)
        if node is None or not node.in_library:
            continue
        urls = [ author_works_url(u, graph.site) for u in node.author_urls ]
        urls = [ u for u in urls if u ]
        if not urls:
            no_link += 1
            continue
        for url in urls:
            lurl = url.lower()
            if lurl not in found:
                name = ''
                for i, u in enumerate(node.author_urls):
                    if author_works_url(u, graph.site) == url and i < len(node.authors):
                        name = node.authors[i]
                name = name or url.split('/users/')[-1].split('/')[0]
                found[lurl] = {'url': url, 'name': name,
                               'author': author_key(url, None, graph.site),
                               'seeds': []}
            found[lurl]['seeds'].append(key)
    targets = []
    fresh = 0
    for lurl, target in found.items():
        page = pages.get(target['url'])
        if page and not force and not page.get('error') and page_is_fresh(page, now, max_age_days):
            fresh += 1
            continue
        target['fetched'] = (page or {}).get('fetched') or ''
        targets.append(target)
    targets.sort(key=lambda t : (1 if t['fetched'] else 0, t['fetched'],
                                 -len(t['seeds']), norm_text(t['name']), t['url']))
    info = {'total': len(found), 'fresh': fresh, 'no_link': no_link,
            'skipped': max(0, len(targets) - max_authors)}
    return (targets[:max_authors], info)

def ordered_profile(md):
    '''Tag profile of one story keeping the site's tag order (first
    ship is the main ship) instead of build_tag_profile's alphabetic
    ties.'''
    return dict( (kind, dict( (tag, 1.0 - i * 0.001) for i, tag in enumerate(md.get(kind) or []) ))
                 for kind in TAG_KIND_WEIGHTS )

def group_profile(mds):
    profile = {}
    for kind in TAG_KIND_WEIGHTS:
        weights = defaultdict(float)
        for md in mds:
            for i, tag in enumerate(md.get(kind) or []):
                weights[tag] += 1.0 - i * 0.001
        profile[kind] = dict( (t, w / max(1, len(mds))) for t, w in weights.items() )
    return profile

def plan_similar_searches(graph, seeds, max_searches, domain=None):
    '''
    AO3 search URLs for stories similar to the seed stories, one per
    seed when there are few, else one per group of seeds sharing top
    fandom and ship (or character).  Returns ([{'url','seeds','name'}],
    [seed keys without tags]).
    '''
    domain = domain or graph.site
    withtags = []
    notags = []
    for key in sorted(seeds):
        node = graph.nodes.get(key)
        if node is None:
            continue
        md = node.kind_metadata(graph.vocab)
        if any(md.get(k) for k in KINDS):
            withtags.append((key, md))
        else:
            notags.append(key)
    groups = []
    if len(withtags) <= max_searches:
        for key, md in withtags:
            groups.append(([key], ordered_profile(md), graph.nodes[key].title))
    else:
        bygroup = defaultdict(list)
        for key, md in withtags:
            top = (md.get('ships') or md.get('characters') or md.get('freeformtags') or [''])[0]
            fandom = (md.get('fandoms') or [''])[0]
            bygroup[(fandom, top)].append((key, md))
        for (fandom, top), members in sorted(bygroup.items(),
                                             key=lambda x : (-len(x[1]), x[0])):
            name = ' / '.join( x for x in (fandom, top) if x )
            groups.append(([ k for k, md in members ],
                           group_profile([ md for k, md in members ]), name))
    searches = []
    seen = {}
    for keys, profile, name in groups:
        urls = make_ao3_search_urls(profile, domain=domain, max_queries=1)
        if not urls:
            notags.extend(keys)
            continue
        url = urls[0]
        if url in seen:
            seen[url]['seeds'].extend(keys)
            continue
        search = {'url': url, 'seeds': list(keys), 'name': name}
        seen[url] = search
        searches.append(search)
        if len(searches) >= max_searches:
            break
    return (searches, sorted(set(notags)))

## ---------------- cache ----------------

CACHE_VERSION = 1
TIME_FORMAT = '%Y-%m-%dT%H:%M:%S'

def new_cache():
    return {'version': CACHE_VERSION, 'sites': {}}

def load_cache(text):
    '''The cache from JSON text, a new one if it's broken or another
    version.'''
    try:
        cache = json.loads(text) if text else None
    except ValueError as e:
        logger.warning("Story map cache unreadable, starting over: %s" % e)
        cache = None
    if (not isinstance(cache, dict) or cache.get('version') != CACHE_VERSION
            or not isinstance(cache.get('sites'), dict)):
        return new_cache()
    return cache

def dump_cache(cache):
    return json.dumps(cache, sort_keys=True, ensure_ascii=False,
                      separators=(',', ':'))

def site_section(cache, site):
    section = cache['sites'].setdefault(site, {})
    for k in ('works', 'pages', 'positions'):
        section.setdefault(k, {})
    return section

def format_time(when):
    return when.strftime(TIME_FORMAT)

def parse_time(text):
    try:
        return datetime.datetime.strptime(text or '', TIME_FORMAT)
    except ValueError:
        return None

def record_page(cache, site, url, kind, works, now, seeds=(), name=None, error=None):
    '''
    Store a fetched page: kind 'author', 'search' or 'story', works
    the work records found on it.  Replaces an earlier fetch of the
    same page.
    '''
    section = site_section(cache, site)
    keys = []
    for work in works:
        section['works'][work['url']] = work
        if work['url'] not in keys:
            keys.append(work['url'])
    section['pages'][url] = {'kind': kind, 'fetched': format_time(now),
                             'name': name, 'seeds': sorted(set(seeds)),
                             'urls': keys, 'error': error}
    return section['pages'][url]

def page_is_fresh(page, now, max_age_days):
    '''Fetched within max_age_days and no stories of it forgotten
    since (see forget_found()).'''
    if page.get('stale'):
        return False
    fetched = parse_time(page.get('fetched'))
    return bool(fetched) and now - fetched < datetime.timedelta(days=max_age_days)

def prune_works(section):
    '''Drop works no page refers to.'''
    used = set()
    for page in section.get('pages', {}).values():
        used.update(page.get('urls') or [])
    for key in list(section.get('works', {})):
        if key not in used:
            del section['works'][key]

def forget_found(section, library_keys, keys=None):
    '''
    Forget stories found on author and search pages without rejecting
    them, so they're off the map until found again.  keys: only these
    stories, their pages stay but aren't fresh anymore.  Else all of
    them and their pages.  Either way the next run fetches the pages
    again.  Records of library books on those pages stay as story
    pages, for their tags and author links.
    '''
    library_keys = set(library_keys)
    pages = section.setdefault('pages', {})
    works = section.setdefault('works', {})
    if keys is not None:
        drop = set(keys) - library_keys
        for page in pages.values():
            if page.get('kind') != 'story' and drop.intersection(page.get('urls') or []):
                page['urls'] = [ k for k in page['urls'] if k not in drop ]
                ## record_page() replaces it, without the mark.
                page['stale'] = True
    else:
        kept = set( k for p in pages.values() if p.get('kind') == 'story'
                    for k in p.get('urls') or [] )
        for url, page in sorted(pages.items()):
            if page.get('kind') == 'story':
                continue
            for key in page.get('urls') or []:
                if key in library_keys and key in works and key not in kept:
                    kept.add(key)
                    pages[key] = {'kind': 'story', 'fetched': page.get('fetched'),
                                  'name': works[key].get('title') or key,
                                  'seeds': [key], 'urls': [key], 'error': None}
            del pages[url]
    prune_works(section)

def get_positions(section):
    return dict( (k, (float(v[0]), float(v[1])))
                 for k, v in (section or {}).get('positions', {}).items()
                 if isinstance(v, (list, tuple)) and len(v) == 2 )

def set_positions(section, positions):
    section['positions'] = dict( (k, [round(x, 1), round(y, 1)])
                                 for k, (x, y) in positions.items() )

def cache_summary(section):
    pages = (section or {}).get('pages', {}).values()
    times = sorted( p.get('fetched') for p in pages if p.get('fetched') )
    return {'authors': sum( 1 for p in pages if p.get('kind') == 'author' ),
            'searches': sum( 1 for p in pages if p.get('kind') == 'search' ),
            'works': len((section or {}).get('works', {})),
            'oldest': times[0][:10] if times else None,
            'newest': times[-1][:10] if times else None}
