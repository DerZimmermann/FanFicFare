"""Tests for fanficfare/storygraph.py, the Story Map model (no network)."""
import datetime
import json
import os
import random
import sys

import pytest

from fanficfare import storygraph as sg
from fanficfare.configurable import Configuration
from fanficfare.story import Story

AO3 = 'archiveofourown.org'
NOW = datetime.datetime(2026, 11, 29, 12, 0, 0)


def W(n):
    return 'https://archiveofourown.org/works/%d' % n


def AU(name):
    return 'https://archiveofourown.org/users/%s/pseuds/%s' % (name, name)


def lib(n, title=None, authors=('auth',), author_urls=None, tags=(), kinded=None,
        series=None, series_index=None, series_url=None, words=1000):
    return {'key': W(n), 'url': W(n), 'calibre_id': n, 'title': title or 'Lib %d' % n,
            'authors': list(authors),
            'author_urls': list(author_urls) if author_urls is not None
            else [AU(a) for a in authors],
            'tags': list(tags), 'kinded': kinded, 'series': series,
            'series_index': series_index, 'series_url': series_url, 'words': words}


def work(n, title=None, authors=('auth',), fandoms=('Fandom A',), ships=(), characters=(),
         freeforms=(), series=(), kudos=10):
    return {'url': W(n), 'title': title or 'Work %d' % n, 'authors': list(authors),
            'author_urls': [AU(a) for a in authors], 'fandoms': list(fandoms),
            'ships': list(ships), 'characters': list(characters),
            'freeformtags': list(freeforms), 'rating': '', 'words': 1000, 'kudos': kudos,
            'chapters': '1/1', 'status': 'Completed', 'updated': '2026-07-10',
            'series': [list(s) for s in series], 'summary': ''}


## ---------------- keys ----------------

@pytest.mark.parametrize('url,key', [
    ('https://archiveofourown.org/works/123', W(123)),
    ('http://archiveofourown.org/works/123', W(123)),
    ('https://archiveofourown.com/works/0123', W(123)),
    ('https://archiveofourown.gay/works/123/chapters/456', W(123)),
    ('https://download.archiveofourown.org/works/123', W(123)),
    ('https://archiveofourown.org/collections/coll/works/123', W(123)),
])
def test_classify_otw(url, key):
    assert sg.classify_url(url) == (key, AO3, True)


def test_classify_other_sites():
    (key, site, is_otw) = sg.classify_url('https://www.fanfiction.net/s/1234/1/')
    assert site == 'www.fanfiction.net'
    assert not is_otw
    assert key == 'https://www.fanfiction.net/s/1234/1/'
    assert sg.classify_url('https://unknown.example.com/story/1') is None
    assert sg.classify_url('') is None


def test_author_keys():
    assert sg.author_key(AU('Bob')) == 'u:archiveofourown.org/users/bob/pseuds/bob/works'
    assert sg.author_key('https://archiveofourown.org/users/Bob') == \
        'u:archiveofourown.org/users/bob/works'
    ## other host variant, same key on the site.
    assert sg.author_key('https://archiveofourown.com/users/Bob/pseuds/Bob', site=AO3) == \
        sg.author_key(AU('Bob'))
    ## Anonymous (site root) and orphan_account aren't authors.
    assert sg.author_key('https://archiveofourown.org/', 'Anonymous') is None
    assert sg.author_key('https://archiveofourown.org/users/orphan_account/pseuds/x',
                         'orphan_account') is None
    assert sg.author_works_url('https://archiveofourown.org/users/orphan_account') is None
    assert sg.author_key(None, ' Some  Name ') == 'n:some name'


def test_split_series():
    assert sg.split_series('Name [3]') == ('Name', 3.0)
    assert sg.split_series('Name [2.5]') == ('Name', 2.5)
    assert sg.split_series('Name') == ('Name', None)


## ---------------- work records ----------------

def test_work_from_metadata():
    md = {'storyUrl': 'https://archiveofourown.org/works/7',
          'title': 'A &amp; B', 'author': ['x', 'y'],
          'authorUrl': [AU('x'), AU('y')],
          'fandoms': ['F'], 'ships': ['A/B'], 'characters': 'A, B',
          'freeformtags': ['Fluff'], 'numWords': '1,234', 'kudos': '56',
          'chapterslashtotal': '2/?', 'status': 'In-Progress',
          'dateUpdated': datetime.datetime(2026, 7, 10),
          'dateCreated': datetime.datetime(2026, 11, 1, 3, 4),
          'description': '<div class="userstuff"><p>Some <b>bold</b>\n summary</p></div>',
          'series00': 'Series One [2]', 'series00Url': 'https://archiveofourown.org/series/9',
          'series01': 'Other [1]', 'series01Url': 'https://archiveofourown.org/series/10'}
    w = sg.work_from_metadata(md)
    assert w['url'] == W(7)
    assert w['title'] == 'A & B'
    assert w['authors'] == ['x', 'y']
    assert w['characters'] == ['A', 'B']
    assert w['words'] == 1234 and w['kudos'] == 56
    assert w['updated'] == '2026-07-10'
    assert w['summary'] == 'Some bold summary'
    assert w['series'] == [['Series One', 'https://archiveofourown.org/series/9', 2.0],
                           ['Other', 'https://archiveofourown.org/series/10', 1.0]]
    json.dumps(w)
    md['description'] = 'x' * 500
    assert len(sg.work_from_metadata(md, summary_limit=100)['summary']) == 101


def test_work_from_listing_page(monkeypatch):
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'adapters'))
    from test_ao3_listing import blurb, page, run_listing
    configuration = Configuration([AO3], 'EPUB', lightweight=True)
    configuration.read(os.path.join(os.path.dirname(__file__), '..', 'fanficfare', 'defaults.ini'))
    url = 'https://archiveofourown.org/users/auth/works'
    html = page([blurb(1, 'One', ships=['A/B'], characters=['A'], freeforms=['Fluff']),
                 blurb(2, 'Two', ships=['C/D'])], url, 1)
    (result, requested) = run_listing(monkeypatch, configuration, url, {1: html})
    works = [sg.work_from_metadata(sd) for sd in result['storydata']]
    assert [w['url'] for w in works] == [W(1), W(2)]
    assert works[0]['ships'] == ['A/B']
    assert works[0]['author_urls'] == [AU('auth')]
    assert works[0]['fandoms'] == ['Fandom A']
    assert works[0]['words'] == 1000 and works[0]['kudos'] == 50
    json.dumps(works)


def test_parse_saved_metadata():
    configuration = Configuration([AO3], 'EPUB', lightweight=True)
    story = Story(configuration)
    story.setMetadata('title', 'T & T')
    story.addToList('author', 'auth')
    story.addToList('authorUrl', AU('auth'))
    story.addToList('ships', 'A/B')
    story.addToList('ships', 'C & D')
    story.addToList('fandoms', 'F')
    story.setMetadata('numWords', '1,000')
    story.setMetadata('series00', 'S [2]')
    story.setMetadata('series00Url', 'https://archiveofourown.org/series/5')
    story.setMetadata('description', '<div class="userstuff"><p>x</p></div>')
    md = sg.parse_saved_metadata(story.dump_html_metadata())
    assert md['ships'] == ['A/B', 'C & D']
    assert md['fandoms'] == ['F']
    assert md['author'] == ['auth']
    assert md['authorUrl'] == [AU('auth')]
    assert md['numWords'] == '1,000'
    assert md['series00'] == 'S [2]'
    assert md['series00Url'] == 'https://archiveofourown.org/series/5'
    assert 'description' not in md
    ## double quotes, other attribute order.
    md = sg.parse_saved_metadata('<div id="ships" class="metadata list"><ul><li>X/Y</li></ul></div>')
    assert md == {'ships': ['X/Y']}
    assert sg.parse_saved_metadata('garbage <div>') == {}
    assert sg.parse_saved_metadata(None) == {}


## ---------------- similarity ----------------

def test_similarity_basics():
    w = {'a': 1.0, 'b': 2.0, 'c': 1.0}
    a = frozenset(['a', 'b'])
    assert sg.similarity(a, a, w)[0] == pytest.approx(1.0)
    assert sg.similarity(a, frozenset(['c']), w) == (0.0, [])
    s1 = sg.similarity(a, frozenset(['b', 'c']), w)
    s2 = sg.similarity(frozenset(['b', 'c']), a, w)
    assert s1 == s2
    assert s1[0] == pytest.approx(2.0 / 4.0)
    assert s1[1] == ['b']


def test_tag_weights():
    tagsets = [frozenset(['common', 'x%d' % i]) for i in range(10)] + [frozenset(['common', 'a/b'])]
    w = sg.tag_weights(tagsets)
    ## on all stories: says nothing.
    assert w['common'] == 0.0
    ## looks like a ship: ship weight.
    assert w['a/b'] == pytest.approx(3.0 * w['x1'])
    w = sg.tag_weights(tagsets, vocab={'x1': ('characters', 'X1')})
    assert w['x1'] == pytest.approx(2.0 * w['x2'])


def test_stop_tags_and_merged_tags():
    g = sg.StoryGraph(AO3)
    g.add_library_book(lib(1, tags=['Completed', 'A/B', 'Fluff', 'F/M']))
    g.add_library_book(lib(2, kinded={'ships': ['A/B'], 'freeformtags': ['Fluff'],
                                      'fandoms': ['Fandom']}))
    g.compute_tags()
    assert g.nodes[W(1)].tags == frozenset(['a/b', 'fluff'])
    assert g.nodes[W(2)].tags == frozenset(['a/b', 'fluff', 'fandom'])
    (score, shared) = g.similarity(W(1), W(2))
    assert 0 < score < 1
    assert shared[0] == 'A/B'


def test_similar_matches_brute_force():
    rng = random.Random(5)
    g = sg.StoryGraph(AO3)
    for n in range(60):
        g.add_library_book(lib(n, tags=['t%d' % rng.randrange(25) for i in range(6)]))
    g.compute_tags()
    keys = g.library_keys()
    similar = g.similar(keys, keys)
    for key in keys:
        brute = sorted(((g.score(key, o), o) for o in keys if o != key and g.score(key, o) > 0),
                       key=lambda x: (-x[0], x[1]))
        assert [o for s, o in similar[key]] == [o for s, o in brute]
        for (s, o), (bs, bo) in zip(similar[key], brute):
            assert s == pytest.approx(bs)


## ---------------- edges ----------------

def edge_kinds(g):
    return dict(((e.a, e.b), e.kind) for e in g.edges.values())


def test_series_is_a_chain():
    surl = 'https://archiveofourown.org/series/1'
    books = [lib(n, authors=('a%d' % n,), series='S', series_index=n, series_url=surl)
             for n in (1, 2, 4)]
    section = sg.site_section(sg.new_cache(), AO3)
    w3 = work(3, authors=('other',), series=[('S', surl, 3.0)])
    sg.record_page({'version': 1, 'sites': {AO3: section}}, AO3,
                   'https://archiveofourown.org/series/1', 'author', [w3], NOW, seeds=[W(1)])
    g = sg.build_graph(AO3, books, section)
    kinds = edge_kinds(g)
    assert kinds == {(W(1), W(2)): 'series', (W(2), W(3)): 'series',
                     (W(3), W(4)): 'series'}
    ## the missing part is in the chain, not attached elsewhere.
    assert not g.nodes[W(3)].in_library


def test_series_name_only_takes_url():
    surl = 'https://archiveofourown.org/series/1'
    books = [lib(1, authors=('a',), series='S', series_index=1),
             lib(2, authors=('b',), series='S', series_index=2, series_url=surl)]
    g = sg.build_graph(AO3, books)
    assert edge_kinds(g) == {(W(1), W(2)): 'series'}


def test_author_spanning_tree():
    books = [lib(n, tags=['t%d' % n, 'shared']) for n in range(1, 6)]
    books.append(lib(10, authors=('other',), tags=['zzz']))
    g = sg.build_graph(AO3, books, params={'tag_edges_per_book': 0})
    author_edges = [e for e in g.edges.values() if e.kind == 'author']
    assert len(author_edges) == 4
    ## connected
    seen = set([W(1)])
    todo = [W(1)]
    while todo:
        k = todo.pop()
        for o in g.neighbors(k):
            if o not in seen:
                seen.add(o)
                todo.append(o)
    assert seen == set(W(n) for n in range(1, 6))
    assert g.neighbors(W(10)) == []


def test_tag_edges_cap_and_threshold():
    books = []
    for n in range(1, 12):
        books.append(lib(n, authors=('a%d' % n,),
                         tags=['common', 'grp%d' % (n % 3), 'x%d' % n]))
    books.append(lib(50, authors=('lonely',), tags=['nothing', 'alike']))
    g = sg.build_graph(AO3, books, params={'tag_edges_per_book': 2, 'min_similarity': 0.1})
    for e in g.edges.values():
        assert e.kind == 'tag'
        assert e.weight >= 0.1
    ## each book starts at most 2 edges, so at most 2*n edges.
    assert len(g.edges) <= 2 * len(books)
    assert g.neighbors(W(50)) == []
    ## pairs unique, a < b
    assert all(a < b for (a, b) in g.edges)


def test_edge_priority():
    g = sg.StoryGraph(AO3)
    g.add_library_book(lib(1))
    g.add_library_book(lib(2))
    assert g.add_edge(W(1), W(2), 'tag', 0.5)
    assert g.add_edge(W(2), W(1), 'author', 1.0)
    assert not g.add_edge(W(1), W(2), 'tag', 0.9)
    assert g.add_edge(W(1), W(2), 'series', 1.0)
    assert len(g.edges) == 1
    assert g.edges[(W(1), W(2))].kind == 'series'


def author_section(pages):
    cache = sg.new_cache()
    for (url, works, seeds) in pages:
        sg.record_page(cache, AO3, url, 'author', works, NOW, seeds=seeds)
    return sg.site_section(cache, AO3)


def test_author_page_works_anchor_to_most_similar_book():
    books = [lib(1, tags=['A/B', 'Fluff']), lib(2, tags=['C/D', 'Angst'])]
    section = author_section([
        ('https://archiveofourown.org/users/auth/pseuds/auth/works',
         [work(1, ships=['A/B'], freeforms=['Fluff']),  # the library book itself
          work(2, ships=['C/D'], freeforms=['Angst']),
          work(3, ships=['C/D'], freeforms=['Angst', 'Hurt']),
          work(4, ships=['X/Y'])],
         [W(1), W(2)])])
    g = sg.build_graph(AO3, books, section)
    ## library books got their kinded tags from the blurbs, no new nodes.
    assert g.nodes[W(1)].in_library and g.nodes[W(1)].kinded['ships'] == ['A/B']
    assert g.nodes[W(1)].calibre_ids == [1]
    assert sorted(g.nodes) == [W(1), W(2), W(3), W(4)]
    assert g.edges[(W(2), W(3))].kind == 'author'
    ## discovered stories are leaves of library books.
    for key in (W(3), W(4)):
        assert all(g.nodes[o].in_library for o in g.neighbors(key))
        assert 1 <= len(g.neighbors(key)) <= 2


def test_search_results_trimmed_and_anchored():
    books = [lib(1, authors=('a',), kinded={'fandoms': ['F'], 'ships': ['A/B'],
                                            'freeformtags': ['Fluff']}),
             lib(2, authors=('b',), kinded={'fandoms': ['G'], 'ships': ['C/D']})]
    cache = sg.new_cache()
    found = [work(10 + n, authors=('w%d' % n,), fandoms=['F'], ships=['A/B'],
                  freeforms=['Fluff'] if n < 3 else ['Other%d' % n]) for n in range(8)]
    sg.record_page(cache, AO3, 'https://archiveofourown.org/works/search?x', 'search',
                   found, NOW, seeds=[W(1)])
    section = sg.site_section(cache, AO3)
    g = sg.build_graph(AO3, books, section, params={'similar_per_book': 4})
    disc = g.discovered_keys()
    assert len(disc) == 4
    ## the most similar ones kept.
    assert set([W(10), W(11), W(12)]) <= set(disc)
    for key in disc:
        assert g.neighbors(key) == [W(1)]
        assert g.edges[sg.pair(key, W(1))].kind == 'tag'


def test_rejected_and_story_pages():
    books = [lib(1, tags=['A/B'])]
    cache = sg.new_cache()
    sg.record_page(cache, AO3, 'https://archiveofourown.org/users/auth/pseuds/auth/works',
                   'author', [work(2, ships=['A/B']), work(3, ships=['A/B'])], NOW, seeds=[W(1)])
    ## a story page of a book since removed from the library.
    sg.record_page(cache, AO3, W(9), 'story', [work(9)], NOW)
    g = sg.build_graph(AO3, books, sg.site_section(cache, AO3),
                       is_rejected=lambda url: url == W(3))
    assert W(9) not in g.nodes
    assert g.nodes[W(3)].rejected and not g.nodes[W(2)].rejected
    c = g.counts()
    assert (c['library'], c['discovered'], c['rejected']) == (1, 1, 1)


def test_build_graph_deterministic():
    rng = random.Random(3)
    books = [lib(n, authors=('a%d' % (n % 4),),
                 tags=['t%d' % rng.randrange(12) for i in range(5)]) for n in range(30)]
    cache = sg.new_cache()
    for a in range(4):
        sg.record_page(cache, AO3, AU('a%d' % a) + '/works', 'author',
                       [work(100 + a * 10 + i, authors=('a%d' % a,),
                             freeforms=['t%d' % rng.randrange(12)]) for i in range(5)],
                       NOW, seeds=[W(n) for n in range(30) if n % 4 == a])
    section = sg.site_section(cache, AO3)
    g1 = sg.build_graph(AO3, books, section)
    shuffled = list(books)
    random.Random(9).shuffle(shuffled)
    g2 = sg.build_graph(AO3, shuffled, json.loads(json.dumps(section)))
    assert sorted(g1.edges.items()) == sorted(g2.edges.items())
    assert g1.layout_edges() == g2.layout_edges()


## ---------------- planning ----------------

def test_author_targets():
    books = [lib(1, authors=('a',)), lib(2, authors=('a',)), lib(3, authors=('b',)),
             lib(4, authors=('c',)), lib(5, authors=('Anonymous',),
                                         author_urls=['https://archiveofourown.org/'])]
    g = sg.build_graph(AO3, books)
    cache = sg.new_cache()
    old = NOW - datetime.timedelta(days=30)
    sg.record_page(cache, AO3, AU('c') + '/works', 'author', [], old)
    sg.record_page(cache, AO3, AU('b') + '/works', 'author', [], NOW - datetime.timedelta(days=1))
    section = sg.site_section(cache, AO3)
    (targets, info) = sg.author_targets(g, section, NOW, 10, 14)
    ## a: never fetched, c: old, b: fresh skipped.
    assert [t['url'] for t in targets] == [AU('a') + '/works', AU('c') + '/works']
    assert targets[0]['seeds'] == [W(1), W(2)]
    assert targets[0]['name'] == 'a'
    assert info == {'total': 3, 'fresh': 1, 'no_link': 1, 'skipped': 0}
    (targets, info) = sg.author_targets(g, section, NOW, 1, 14, force=True)
    assert [t['url'] for t in targets] == [AU('a') + '/works']
    assert info['skipped'] == 2
    (targets, info) = sg.author_targets(g, section, NOW, 10, 14, selected=[W(3)], force=True)
    assert [t['url'] for t in targets] == [AU('b') + '/works']


def test_plan_similar_searches():
    books = [lib(n, authors=('a%d' % n,), kinded={'fandoms': ['F'], 'ships': ['S%d' % (n % 2)]})
             for n in range(1, 7)]
    books.append(lib(20, authors=('z',), tags=['nothing']))
    g = sg.build_graph(AO3, books)
    (searches, notags) = sg.plan_similar_searches(g, [W(1), W(2), W(20)], 5)
    assert notags == [W(20)]
    assert [s['seeds'] for s in searches] == [[W(1)], [W(2)]]
    assert 'work_search%5Bfandom_names%5D=F' in searches[0]['url']
    assert 'relationship_names%5D=S1' in searches[0]['url']
    ## many seeds: grouped by fandom and ship.
    (searches, notags) = sg.plan_similar_searches(g, [W(n) for n in range(1, 7)], 2)
    assert len(searches) == 2
    assert sorted(sorted(s['seeds']) for s in searches) == \
        [[W(1), W(3), W(5)], [W(2), W(4), W(6)]]
    (searches, notags) = sg.plan_similar_searches(g, [W(n) for n in range(1, 7)], 1)
    assert len(searches) == 1


def test_plan_similar_searches_uses_vocab():
    books = [lib(1, tags=['F', 'A/B'])]
    cache = sg.new_cache()
    sg.record_page(cache, AO3, AU('auth') + '/works', 'author',
                   [work(5, fandoms=['F'], ships=['A/B'])], NOW, seeds=[W(1)])
    g = sg.build_graph(AO3, books, sg.site_section(cache, AO3))
    ## library book 1 isn't on the page, its merged tags get kinds from the vocab.
    assert g.nodes[W(1)].kinded is None
    (searches, notags) = sg.plan_similar_searches(g, [W(1)], 5)
    assert notags == []
    assert 'relationship_names%5D=A%2FB' in searches[0]['url']


## ---------------- cache ----------------

def test_cache_roundtrip_and_prune():
    cache = sg.new_cache()
    sg.record_page(cache, AO3, 'p1', 'author', [work(1), work(2)], NOW, seeds=[W(5)], name='a')
    sg.record_page(cache, AO3, 'p2', 'search', [work(2), work(3)], NOW)
    section = sg.site_section(cache, AO3)
    sg.set_positions(section, {W(1): (1.234, 5.0)})
    loaded = sg.load_cache(sg.dump_cache(cache))
    assert loaded == json.loads(json.dumps(cache))
    lsection = sg.site_section(loaded, AO3)
    assert sg.get_positions(lsection) == {W(1): (1.2, 5.0)}
    ## refetch of p2 finds only 2.
    sg.record_page(loaded, AO3, 'p2', 'search', [work(2)], NOW)
    sg.prune_works(lsection)
    assert sorted(lsection['works']) == [W(1), W(2)]
    summary = sg.cache_summary(lsection)
    assert summary == {'authors': 1, 'searches': 1, 'works': 2,
                       'oldest': '2026-11-29', 'newest': '2026-11-29'}
    sg.forget_found(lsection, [])
    assert lsection['pages'] == {} and lsection['works'] == {}
    assert sg.get_positions(lsection) == {W(1): (1.2, 5.0)}


def test_forget_found_all_keeps_library_records():
    books = [lib(1, tags=['F']), lib(2)]
    cache = sg.new_cache()
    ## library book 1 and found 5 on the author page, 2 has a story page.
    sg.record_page(cache, AO3, AU('auth') + '/works', 'author',
                   [work(1, ships=['A/B']), work(5), work(6)], NOW, seeds=[W(1)])
    sg.record_page(cache, AO3, 'search1', 'search', [work(7), work(2)], NOW, seeds=[W(1)])
    sg.record_page(cache, AO3, W(2), 'story', [work(2, ships=['C/D'])], NOW, seeds=[W(2)])
    section = sg.site_section(cache, AO3)
    g = sg.build_graph(AO3, books, section)
    assert g.discovered_keys() == [W(5), W(6), W(7)]
    sg.forget_found(section, g.library_keys())
    assert sorted(section['pages']) == [W(1), W(2)]
    assert all(p['kind'] == 'story' for p in section['pages'].values())
    assert sorted(section['works']) == [W(1), W(2)]
    assert sg.cache_summary(section)['authors'] == 0
    g = sg.build_graph(AO3, books, section)
    assert g.discovered_keys() == []
    ## tags from the list pages stay.
    assert g.nodes[W(1)].kinded['ships'] == ['A/B']
    assert g.nodes[W(2)].kinded['ships'] == ['C/D']
    ## a library book removed later isn't a discovery.
    assert sg.build_graph(AO3, books[1:], section).discovered_keys() == []


def test_forget_found_selected():
    books = [lib(1)]
    cache = sg.new_cache()
    url = AU('auth') + '/works'
    sg.record_page(cache, AO3, url, 'author', [work(1), work(5), work(6)], NOW, seeds=[W(1)])
    sg.record_page(cache, AO3, 'search1', 'search', [work(6), work(7)], NOW)
    sg.record_page(cache, AO3, 'search2', 'search', [work(8)], NOW)
    section = sg.site_section(cache, AO3)
    ## library keys are never forgotten.
    sg.forget_found(section, [W(1)], keys=[W(6), W(1)])
    assert section['pages'][url]['urls'] == [W(1), W(5)]
    assert section['pages']['search1']['urls'] == [W(7)]
    assert sorted(section['works']) == [W(1), W(5), W(7), W(8)]
    assert sg.build_graph(AO3, books, section).discovered_keys() == [W(5), W(7), W(8)]
    ## pages that had them are fetched again next time, others not.
    assert not sg.page_is_fresh(section['pages'][url], NOW, 7)
    assert not sg.page_is_fresh(section['pages']['search1'], NOW, 7)
    assert sg.page_is_fresh(section['pages']['search2'], NOW, 7)
    (targets, info) = sg.author_targets(sg.build_graph(AO3, books, section), section,
                                        NOW, 10, 7)
    assert [t['url'] for t in targets] == [url] and info['fresh'] == 0
    ## fetching again clears the mark and finds them again.
    sg.record_page(cache, AO3, url, 'author', [work(1), work(5), work(6)], NOW, seeds=[W(1)])
    assert sg.page_is_fresh(section['pages'][url], NOW, 7)
    assert W(6) in sg.build_graph(AO3, books, section).discovered_keys()


@pytest.mark.parametrize('text', ['', 'not json', '[]', '{"version": 99, "sites": {}}',
                                  '{"version": 1, "sites": []}'])
def test_load_cache_broken(text):
    assert sg.load_cache(text) == sg.new_cache()


def test_page_is_fresh():
    page = {'fetched': sg.format_time(NOW - datetime.timedelta(days=3))}
    assert sg.page_is_fresh(page, NOW, 7)
    assert not sg.page_is_fresh(page, NOW, 2)
    assert not sg.page_is_fresh({}, NOW, 7)
