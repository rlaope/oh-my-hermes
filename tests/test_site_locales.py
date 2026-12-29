"""Static locale fixtures and reviewed fallback-patch regression tests.

Fixture builds use temporary translations; reviewed patches are read-only inputs.
No fabricated translation is written to site/, and no byte-freshness gate is used.
"""
from __future__ import annotations

from _assertions import assert_contains, assert_excludes, assert_fields
import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


def renderer():
    path = ROOT / "tools/render_site_locales.py"
    spec = importlib.util.spec_from_file_location("render_site_locales", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class PhaseBPatchTests(unittest.TestCase):
    def test_attribute_only_patch_preserves_svg_and_boolean_attributes(self):
        mod = renderer()
        source = '<svg data-graph viewBox="0 0 20 20" aria-label="Source"><path d="M0,0Z"/></svg>'
        patch = {'selector': '[data-graph=""]', 'expect': {'text': ''}, 'attrs': {'aria-label': '그래프'}}
        result = mod.apply_patches(source, [patch], 1)
        assert_contains(self, result, '<path d="M0,0Z"/>', 'aria-label="그래프"')
        self.assertNotIn('>그래프<', result)
        self.assertEqual(mod.Document(result).one('svg').attrs['viewbox'], '0 0 20 20')

    def test_attribute_only_generated_values_keep_pinned_expectations(self):
        mod = renderer()
        old = '<nav id="nav"><b data-stars="20">20</b></nav><p>A claim.</p>'
        new = old.replace('"20">20', '"200">200')
        patch = {'selector': '#nav', 'expect': {'text': '20'}, 'attrs': {'aria-label': '내비게이션'}}
        result = mod.apply_patches(new, [patch], 1, reference_source=old)
        self.assertIn('data-stars="200">200', result)
        with self.assertRaises(mod.LocaleError):
            mod.apply_patches(new.replace('A claim.', 'A changed claim.'), [patch], 1, reference_source=old)

    def test_chrome_stays_in_header_and_breadcrumb_in_article(self):
        mod = renderer()
        source = '<html><head></head><body><header><nav><a href="/docs/">Docs</a></nav></header><main class="docs-shell"><aside>Menu</aside><article><h1>Source</h1><p>Body</p></article></main></body></html>'
        entry = {'metadata': {'title': '제목', 'description': '설명', 'breadcrumb_name': '메모리', 'image_alt': '그림', 'jsonld_strings': {}}, 'faq': []}
        common = {'home_label': '홈', 'language_label': '언어', 'english_fallback_label': '영문'}
        result = mod.set_head(source, '/docs/memory/', 'ko', entry, common)
        doc = mod.Document(result)
        self.assertEqual([n.tag for n in doc.one('main').children], ['aside', 'article'])
        self.assertEqual(len(doc.select('article .locale-breadcrumb')), 1)
        picker = next(n for n in doc.nodes if 'data-locale-picker' in n.attrs)
        self.assertTrue(any(n.tag == 'header' for n in mod.ancestors(picker)))
        linked = mod.Document(mod.normalize_links('<a href="/docs/">문서</a>', '/', 'ko', '영문'))
        self.assertEqual(len(linked.select('a .locale-fallback')), 1)

    def test_blog_metadata_and_navigation_follow_the_translated_page(self):
        mod = renderer()
        common = {'home_label': '홈', 'docs_label': '문서', 'language_label': '언어'}
        for path, kind, key in [('/blog/', 'Blog', 'name'), ('/blog/first-memory-save/', 'BlogPosting', 'headline')]:
            with self.subTest(path=path):
                url = mod.ORIGIN + path
                canonical = mod.ORIGIN + '/ko' + path
                entity = {'@type': kind, 'url': url, '@id': url + '#entry', key: 'Source',
                          'description': 'English', 'inLanguage': 'en', 'mainEntityOfPage': url,
                          'author': {'name': 'OMH', 'url': mod.ORIGIN + '/'}}
                if kind == 'BlogPosting':
                    entity['isPartOf'] = mod.ORIGIN + '/blog/'
                source = (
                    '<html><head><script type="application/ld+json">' + json.dumps(entity) + '</script></head><body>'
                    '<a class="skip-link" href="#content">Skip to content</a><header aria-label="Primary">'
                    '<nav aria-label="Primary navigation"><a class="nav-blog" href="/blog/">Blog</a></nav></header>'
                    '<main id="content"><nav class="crumb"></nav><h1>번역한 제목</h1></main></body></html>'
                )
                entry = {'metadata': {'title': '제목', 'description': '번역한 설명', 'breadcrumb_name': '경로',
                                      'image_alt': '그림', 'jsonld_strings': {}}, 'faq': []}
                source = mod.translate_chrome(source, 'ko', common, {}, path=path)
                source = mod.normalize_links(source, path, 'ko', '영문')
                doc = mod.Document(mod.set_head(source, path, 'ko', entry, common))
                self.assertEqual(doc.text(doc.one('.skip-link')), '본문으로 건너뛰기')
                self.assertEqual(doc.one('header').attrs['aria-label'], '기본 메뉴')
                self.assertEqual(doc.text(doc.one('.nav-blog')), '블로그')
                self.assertEqual(doc.one('.nav-blog').attrs['href'], '/ko/blog/')
                links = [n.attrs['href'] for n in doc.select('.locale-picker a')]
                self.assertEqual(links, [prefix + path for prefix in ('', '/ko', '/ja', '/zh')])
                page, crumbs = [json.loads(doc.contents(n)) for n in doc.select('[type="application/ld+json"]')]
                self.assertEqual(page['@id'], canonical + '#entry')
                self.assertEqual(page['url'], canonical)
                self.assertEqual(page['mainEntityOfPage'], canonical)
                self.assertEqual(page[key], '번역한 제목')
                assert_fields(self, page, description='번역한 설명', inLanguage='ko')
                self.assertEqual(page['author'], entity['author'])
                parents = ['/ko/']
                if kind == 'BlogPosting':
                    parents.append('/ko/blog/')
                    self.assertEqual(page['isPartOf'], mod.ORIGIN + '/ko/blog/')
                self.assertEqual([n.attrs['href'] for n in doc.select('.crumb a')], parents)
                self.assertEqual([i['item'] for i in crumbs['itemListElement']], [mod.ORIGIN + p for p in parents] + [canonical])

    def test_head_removal_clears_only_standalone_tag_indentation(self):
        mod = renderer()
        entry = {'metadata': {'title': '제목', 'description': '설명', 'breadcrumb_name': '홈', 'image_alt': '그림', 'jsonld_strings': {}}, 'faq': []}
        common = {'home_label': '홈', 'language_label': '언어', 'english_fallback_label': '영문'}
        for tag in ['<title>Source</title>', '<meta name="description" content="Source">', '<link rel="canonical" href="https://omher.app/">', '<link rel="alternate" href="https://omher.app/ko/">', '<script type="application/ld+json">{\n  "@type": "WebPage"\n}</script>']:
            with self.subTest(tag=tag):
                source = '<html><head>\n \t' + tag + '\t \n<meta charset="utf-8">\n</head><body><main>Body</main></body></html>'
                result = mod.set_head(source, '/', 'ko', entry, common)
                self.assertIn('<head>\n\n<meta charset="utf-8">\n', result)

    def test_head_removal_preserves_unrelated_and_inline_whitespace(self):
        mod = renderer()
        entry = {'metadata': {'title': '제목', 'description': '설명', 'breadcrumb_name': '홈', 'image_alt': '그림', 'jsonld_strings': {}}, 'faq': []}
        common = {'home_label': '홈', 'language_label': '언어', 'english_fallback_label': '영문'}
        script = '<script>const sample = `first  \n \t\nlast\t `;</script>'
        style = '<style>/* first  \n \t\nlast */</style>'
        main = '<main><pre><code>first  \n \t\nlast\t </code></pre><p> spaced  </p></main>'
        source = '<html><head>\n \t\n' + script + style + '\n<meta charset="utf-8"> \t<title>Source</title>\t \n  <meta name="description" content="Source"> <meta name="viewport" content="width=device-width">\n</head><body> \t\n' + main + script + '\n \t</body></html>'
        result = mod.set_head(source, '/', 'ko', entry, common)
        self.assertIn('<head>\n \t\n' + script + style, result)
        assert_contains(self, result, '<meta charset="utf-8"> \t\t \n', '\n   <meta name="viewport"')
        self.assertIn(main + script + '\n \t</body>', result)
        self.assertEqual(result.count(script), 2)

    def test_attribute_only_patch_rejects_unsafe_empty_ambiguous_and_stale(self):
        mod = renderer()
        source = '<main><svg data-graph aria-label="Source"></svg><svg data-other></svg></main>'
        for attrs in [{}, {'href': '/bad'}, {'id': 'new'}, {'aria-controls': 'missing'}, {'onclick': 'x()'}, {'aria-label': ''}]:
            with self.subTest(attrs=attrs), self.assertRaises(mod.LocaleError):
                mod.apply_patches(source, [{'selector': '[data-graph=""]', 'expect': {'text': ''}, 'attrs': attrs}], 1)
        for selector,expect in [('svg', ''),('[data-missing=""]',''),('[data-graph=""]','stale')]:
            with self.subTest(selector=selector), self.assertRaises(mod.LocaleError):
                mod.apply_patches(source, [{'selector': selector, 'expect': {'text': expect}, 'attrs': {'aria-label': '그래프'}}], 1)


class ReviewedModelPatchTests(unittest.TestCase):
    """Exercise reviewed patches, without imposing generated-byte CI gates."""

    def home_skill_count(self, mod):
        home = mod.Document((ROOT / 'site/index.html').read_text(encoding='utf-8'))
        counters = [int(node.attrs['data-skn']) for node in home.nodes if 'data-skn' in node.attrs]
        self.assertEqual(len(counters), 1)
        self.assertGreater(counters[0], 0)
        return counters[0]

    def test_reviewed_fallbacks_keep_updated_model_order_values_and_effort(self):
        import render_site_guide as producer
        mod = renderer()
        skill_count = self.home_skill_count(mod)
        source = mod.strip_owned((ROOT / 'site/guide/index.html').read_text(encoding='utf-8'), '/guide/')
        dictionary = {**mod.read_dictionary((ROOT / 'site/i18n.js').read_text(encoding='utf-8')), **mod.read_dictionary((ROOT / 'site/guide/guide-i18n.js').read_text(encoding='utf-8'))}
        for variant in ['order', 'value-effort', 'addition']:
            updated = copy.deepcopy(producer.SHIPPED_MODEL_RECOMMENDATIONS)
            chain = updated['categories']['deep']
            if variant == 'order':
                chain[0], chain[1] = chain[1], chain[0]
            elif variant == 'value-effort':
                chain[0] = copy.deepcopy(updated['categories']['quick'][0])
                chain[0]['reasoning_effort'] = 'low'
                chain[1]['reasoning_effort'] = ''
            else:
                chain.append(copy.deepcopy(chain[0]))
            with patch.object(producer, 'SHIPPED_MODEL_RECOMMENDATIONS', updated):
                changed = producer.apply(source)
                expected = mod.Document(changed)
                models = [expected.outer(n) for n in expected.select('.g-model')]
                for locale in ['ko', 'ja', 'zh']:
                    with self.subTest(variant=variant, locale=locale):
                        catalog = json.loads((ROOT / 'tools/site_locales' / locale / 'catalog.json').read_text(encoding='utf-8'))
                        strings = {k: dict(v) for k, v in dictionary.items()}
                        for key, value in catalog['i18n_overrides'].items():
                            strings[key][locale] = value
                        reference = mod.git_blob(ROOT, catalog['source_commit'], 'site/guide/index.html').decode()
                        localized = mod.bake_i18n(changed, strings, locale)
                        result = mod.apply_patches(localized, catalog['pages']['/guide/']['patches'], skill_count, expected_source=changed, reference_source=reference, page_path='/guide/')
                        doc = mod.Document(result)
                        self.assertEqual([doc.outer(n) for n in doc.select('.g-model')], models)
                        for key in ['guide.route.no', 'guide.route.runs']:
                            self.assertEqual(doc.text(doc.one('[data-i18n="' + key + '"]')), strings[key][locale])


    def test_fallback_attribute_exception_keeps_pinned_expect_and_semantic_guards(self):
        import render_site_guide as producer
        mod = renderer()
        skill_count = self.home_skill_count(mod)
        source = mod.strip_owned((ROOT / 'site/guide/index.html').read_text(encoding='utf-8'), '/guide/')
        updated = copy.deepcopy(producer.SHIPPED_MODEL_RECOMMENDATIONS)
        chain = updated['categories']['deep']
        chain[0], chain[1] = chain[1], chain[0]
        with patch.object(producer, 'SHIPPED_MODEL_RECOMMENDATIONS', updated):
            changed = producer.apply(source)
            for locale in ['ko', 'ja', 'zh']:
                catalog = json.loads((ROOT / 'tools/site_locales' / locale / 'catalog.json').read_text(encoding='utf-8'))
                fallback = next(p for p in catalog['pages']['/guide/']['patches'] if p['selector'] in {'.g-fall', '[data-fall=""]'})
                assert_excludes(self, fallback, 'inner_html', 'text')
                reference = mod.git_blob(ROOT, catalog['source_commit'], 'site/guide/index.html').decode()
                stale = copy.deepcopy(fallback)
                stale['expect']['text'] = 'An unpinned expectation'
                for label, value, item in [
                    ('stale-expect', changed, stale),
                    ('prose', changed.replace('Provider said no', 'Unapproved new claim'), fallback),
                    ('node', changed.replace('<ol class="g-chain">', '<ol class="g-chain"><p>Another claim.</p>', 1), fallback),
                    ('url', changed.replace('../assets/models/openai.svg', '../assets/models/changed.svg', 1), fallback),
                ]:
                    with self.subTest(locale=locale, case=label), self.assertRaisesRegex(mod.LocaleError, 'stale patch'):
                        mod.apply_patches(value, [item], skill_count, expected_source=value, reference_source=reference, page_path='/guide/')
                with self.subTest(locale=locale, case='missing-reference'), self.assertRaisesRegex(mod.LocaleError, 'stale patch'):
                    mod.apply_patches(changed, [fallback], skill_count, expected_source=changed, page_path='/guide/')

    def test_reviewed_patches_follow_any_baked_star_count(self):
        from stamp_site_counts import compact, stamp
        mod = renderer()
        skill_count = self.home_skill_count(mod)
        dictionary = {**mod.read_dictionary((ROOT / 'site/i18n.js').read_text(encoding='utf-8')), **mod.read_dictionary((ROOT / 'site/guide/guide-i18n.js').read_text(encoding='utf-8'))}
        for path, rel in [('/', 'index.html'), ('/guide/', 'guide/index.html')]:
            source = mod.strip_owned((ROOT / 'site' / rel).read_text(encoding='utf-8'), path)
            for locale in ['ko', 'ja', 'zh']:
                catalog = json.loads((ROOT / 'tools/site_locales' / locale / 'catalog.json').read_text(encoding='utf-8'))
                patches = catalog['pages'][path]['patches']
                reference = mod.git_blob(ROOT, catalog['source_commit'], 'site/' + rel).decode()
                for stars in [6600, 12345]:
                    stamped, n = stamp(source, stars)
                    self.assertGreater(n, 0)
                    with self.subTest(path=path, locale=locale, stars=stars):
                        localized = mod.bake_i18n(stamped, dictionary, locale)
                        result = mod.apply_patches(localized, patches, skill_count, expected_source=stamped, reference_source=reference, page_path=path)
                        self.assertIn(f'data-stars="{stars}">{compact(stars)}<', result)
                        if path == '/':
                            self.assertIn(f'data-skn="{skill_count}">{skill_count}<', result)
                        self.assertNotIn('>5.3k<', result)
                if path == '/':
                    continue  # The dictionary covers the home header; test_router_content compares it with the page.
                drifted = stamp(source, 6600)[0].replace('>Start Guide<', '>Quick Start<', 1)
                self.assertNotEqual(drifted, stamp(source, 6600)[0])
                with self.subTest(path=path, locale=locale, case='nav-drift'), self.assertRaisesRegex(mod.LocaleError, 'stale patch'):
                    mod.apply_patches(mod.bake_i18n(drifted, dictionary, locale), patches, skill_count, expected_source=drifted, reference_source=reference, page_path=path)


class SpanEditingTests(unittest.TestCase):
    def test_patch_keeps_unrelated_svg_script_and_css_bytes(self):
        mod = renderer()
        source = '<style>a{fill:url(#x)}</style><svg viewBox="0 0 1 1"><path d="M0,0Z"/></svg><main><h1 id="h" data-tw=\'[["Hello",""]]\'>Hello</h1></main><script>const x = "<x>";</script>'
        result = mod.apply_patches(source, [{"selector": "main > #h", "expect": {"text": "Hello"}, "text": "안녕", "data_tw": [["안녕", ""]]}], 149)
        self.assertIn('<h1 id="h" data-tw="[[&quot;안녕&quot;,&quot;&quot;]]" data-locale-fixed="">안녕</h1>', result)
        self.assertEqual(source.split('<main>')[0], result.split('<main>')[0])
        self.assertEqual(source.split('</main>')[1], result.split('</main>')[1])

    def test_patch_refuses_unsupported_ambiguous_and_overlapping_selectors(self):
        mod = renderer()
        source = '<main><p class="a">One <b id="b">two</b></p><p class="a">three</p></main>'
        for selector in [".a", "p:first-child", "p,b", "#missing", "p + p"]:
            with self.subTest(selector=selector), self.assertRaises(mod.LocaleError):
                mod.apply_patches(source, [{"selector": selector, "expect": {"text": "One two"}, "text": "X"}], 1)
        with self.assertRaises(mod.LocaleError):
            mod.apply_patches(source, [
                {"selector": "main > p .none", "expect": {"text": ""}, "text": "X"},
            ], 1)
        with self.assertRaises(mod.LocaleError):
            mod.apply_patches(source, [
                {"selector": "main", "expect": {"text": "One two three"}, "text": "X"},
                {"selector": "#b", "expect": {"text": "two"}, "text": "Y"},
            ], 1)

    def test_patch_fails_on_drift_unsafe_markup_and_typewriter_mismatch(self):
        mod = renderer()
        for extra in [{"text": "X", "data_tw": [["Y", ""]]}, {"inner_html": '<img onerror="x()">'}, {"inner_html": '<script>x()</script>'}, {"attrs": {"href": "/evil/"}, "text": "X"}, {"text": "X", "oops": 1}]:
            with self.subTest(extra=extra), self.assertRaises(mod.LocaleError):
                mod.apply_patches('<p id="p">149 skills.</p>', [{"selector": "#p", "expect": {"text": "{skill_count} skills."}, **extra}], 149)
        with self.assertRaises(mod.LocaleError):
            mod.apply_patches('<p id="p">A changed claim.</p>', [{"selector": "#p", "expect": {"text": "Old claim."}, "text": "X"}], 1)


class DataBoundaryTests(unittest.TestCase):
    def test_dictionary_parser_uses_only_supported_data_grammar(self):
        mod = renderer()
        source = 'window.OMH_I18N = {meta:{en:{label:"English"}}, strings:{"x":{en:"{hi}",ko:"안녕",ja:"a",zh:"b"}}};'
        self.assertEqual(mod.read_dictionary(source)["x"]["ko"], "안녕")
        for bad in [source.replace('ko:"안녕"', 'ko:call()'), source.replace('ko:"안녕"', 'ko:"a",ko:"b"'), source.replace('"x":', 'x:')]:
            with self.subTest(bad=bad), self.assertRaises(mod.LocaleError):
                mod.read_dictionary(bad)
        html = '<h1 data-i18n="x">Hello</h1>'
        self.assertIn('>안녕</h1>', mod.bake_i18n(html, {"x": {"en": "Hello", "ko": "안녕"}}, "ko"))
        with self.assertRaises(mod.LocaleError):
            mod.bake_i18n(html, {"x": {"en": "Hello"}}, "ko")

    def test_data_positions_include_the_prefix_and_comments(self):
        mod = renderer()
        source = '안녕 /* a */ // b\n{an_id-1: "a\\\"b"} trailing'
        parser = mod.JSData(source, len("안녕 "))
        self.assertEqual(parser.value(), {"an_id-1": 'a"b'})
        self.assertEqual(parser.pos, source.index(" trailing"))
        start, end, value = parser.strings[0]
        self.assertEqual((source[start:end], value), ('"a\\\"b"', 'a"b'))

    def test_home_runtime_extracts_explicit_labels_but_not_models_or_tokens(self):
        mod = renderer()
        source = '<script>const N = {physics:{x:1,t:\'Physics core\',c:\'deep\',m:\'Model One\'}};\nconst E = [];\nconst LANES = [[\'Physics core\',\'deep\',\'Model One\',\'high\']];\nsstep.textContent = p < .2 ? \'scroll\' : demo ? \'the real run\' : \'what OMH does\';\nlayerEl.textContent = LY <= 4 ? `Layer ${LY} of 4` : LY === 5 ? \'Every lane accepted\' : \'Replaying\';\npalHost.innerHTML = \'<ul aria-label="Workflows"></ul>\';\ndet.innerHTML = `<span class="caps">Just say</span>`;</script>'
        keys = mod.runtime_keys(source)
        self.assertTrue({'Physics core', 'scroll', 'the real run', 'what OMH does', 'Every lane accepted', 'Replaying', 'Workflows', 'Just say'} <= keys)
        self.assertFalse({'deep', 'Model One', 'high'} & keys)
        result = mod.bake_runtime(source, {k: '시험 ' + k for k in keys}, 1)
        assert_excludes(self, result, '>Just say<', 'aria-label="Workflows"')
        assert_contains(self, result, "m:'Model One'", "'deep'")

    def test_semantic_drift_rejects_modified_own_regions_and_generated_prose(self):
        mod = renderer()
        source = '<html><head></head><body><main><h1>Source</h1></main></body></html>'
        decorated = mod.add_english_surfaces(source, '/')
        with self.assertRaises(mod.LocaleError):
            mod.semantic_source(decorated.replace('hreflang="ko"', 'hreflang="evil"'), '/')
        with self.assertRaises(mod.LocaleError):
            mod.semantic_source(source.replace('<main>', '<!-- locale:owned:evil:begin -->false claim<!-- locale:owned:evil:end --><main>'), '/')
        old = '<main><!-- omh:guide-chains:begin generated --><ol class="g-chain"><li><b>1</b><span class="g-model"><span>Model One</span></span></li></ol><p>A claim.</p><!-- omh:guide-chains:end --></main>'
        self.assertNotEqual(mod.semantic_source(old, '/guide/'), mod.semantic_source(old.replace('Model One', 'Model Two'), '/guide/'))
        self.assertNotEqual(mod.semantic_source(old, '/guide/'), mod.semantic_source(old.replace('A claim.', 'A new claim.'), '/guide/'))

    def test_semantic_drift_ignores_only_owned_generated_values(self):
        mod = renderer()
        old = '<main><p>A real claim.</p><b data-skn="148">148</b><span data-stars="20">20</span><span data-i18n="hero.badge">v1.2.3</span></main><script>const SKILLS = ["a"];</script>'
        new = old.replace('148', '149').replace('20', '200').replace('v1.2.3', 'v1.2.4').replace('["a"]', '["a","b"]')
        self.assertEqual(mod.semantic_source(old, "/"), mod.semantic_source(new, "/"))
        self.assertNotEqual(mod.semantic_source(old, "/"), mod.semantic_source(old.replace('A real claim.', 'A false claim.'), "/"))
        self.assertNotEqual(mod.semantic_source(old, "/"), mod.semantic_source(old.replace('data-skn', 'data-unknown'), "/"))
        decorated = mod.add_english_surfaces(old.replace('<main>', '<html><head></head><body><main>') + '</body></html>', "/")
        plain_source = old.replace('<main>', '<html><head></head><body><main>') + '</body></html>'
        self.assertEqual(mod.semantic_source(decorated, "/"), mod.semantic_source(plain_source, "/"))

    def test_json_pointer_is_resolved_before_faq_removal(self):
        mod = renderer()
        blocks = [{"@type": "FAQPage", "mainEntity": []}, {"@graph": [{"@type": "SoftwareApplication", "description": "Source", "@id": "urn:app", "author": {"name": "Author", "description": "No"}}]}]
        changed = mod.localize_jsonld(blocks, {"/1/@graph/0/description": "설명"}, "ko", "/guide/")
        self.assertEqual(changed[0]["@graph"][0]["description"], "설명")
        self.assertEqual(changed[0]["@graph"][0]["@id"], "urn:app")
        for pointer in ["/0/mainEntity", "/1/@graph/0/@id", "/1/@graph/0/author/description", "/8/description"]:
            with self.subTest(pointer=pointer), self.assertRaises(mod.LocaleError):
                mod.localize_jsonld(blocks, {pointer: "잘못"}, "ko", "/guide/")

    def test_runtime_strings_are_extracted_data_not_global_replacement(self):
        mod = renderer()
        source = '<script>const LINES = {idle:[\'hi.\',\'148 skills. i know them all.\']}; const last = {}; let shown = \'hi.\', sayAt=0; const settle = () => { want = key === \'dizzy\' ? \'phew.\' : pick(\'idle\'); };</script>'
        keys = mod.runtime_keys(source)
        self.assertEqual(keys, {"hi.", "{skill_count} skills. i know them all.", "phew."})
        values = {"hi.": "안녕", "{skill_count} skills. i know them all.": "{skill_count}개", "phew.": "휴"}
        result = mod.bake_runtime(source, values, 149)
        assert_contains(self, result, '149개', "pick('idle')")
        self.assertNotIn("let shown = 'hi.'", result)
        with self.assertRaises(mod.LocaleError):
            mod.bake_runtime(source, {"hi.": "안녕"}, 149)
        with self.assertRaises(mod.LocaleError):
            mod.bake_runtime(source, {**values, "evil()": "x"}, 149)


class WorkflowLabelTests(unittest.TestCase):
    def test_translated_workflow_cards_and_guide_use_the_same_commands(self):
        mod = renderer()
        for lang in ("", "ko", "ja", "zh"):
            with self.subTest(lang=lang or "en"):
                root = ROOT / "site" / lang
                home = mod.Document((root / "index.html").read_text(encoding="utf-8"))
                guide = mod.Document((root / "guide/index.html").read_text(encoding="utf-8"))
                cards = {home.text(n) for n in home.select(".ulw-row__slug")}
                self.assertLessEqual({"Agents", "DAG", "Persistent"}, cards)
                self.assertTrue(cards.isdisjoint({"ulw-work", "dag-ulw", "ulw-loop"}))
                for key, command in [("work", "/agents"), ("dag-ulw", "/dag"), ("loop", "/persistent start")]:
                    label = home.text(home.one(f'q[data-i18n="ulw.{key}.example"]'))
                    self.assertTrue(label.startswith(command + " "), label)
                    self.assertIn(command, guide.text(guide.one("#dag")))
                self.assertIn("/persistent background", guide.text(guide.one("#dag")))


class CentralFAQTests(unittest.TestCase):
    def setUp(self):
        self.mod = renderer()
        self.source = (ROOT / 'site/faq/index.html').read_text(encoding='utf-8')

    def entry(self, locale):
        catalog = ROOT / 'tools/site_locales' / locale / 'catalog.json'
        return json.loads(catalog.read_text(encoding='utf-8'))['pages']['/faq/']

    def test_reordered_translations_preserve_question_anchors_and_navigation(self):
        for locale in self.mod.TRANSLATIONS:
            with self.subTest(locale=locale):
                entry = self.entry(locale)
                render = self.mod.partial_main
                original = render(ROOT, locale, '/faq/', entry, self.source)
                entry['faq'].reverse()
                self.assertEqual(original, render(ROOT, locale, '/faq/', entry, self.source))
                doc = self.mod.Document(original)
                links = {n.attrs['href']: doc.text(n) for n in doc.select('#faq-topics a')}
                self.assertEqual(links, {'#' + f['id']: f['question'] for f in entry['faq']})

    def test_readme_languages_all_have_real_compatible_faq_pages(self):
        import re
        codes = {lang.lower() for lang in re.findall(r'\(README[.]([a-zA-Z-]+)[.]md\)', (ROOT / 'README.md').read_text(encoding='utf-8'))}
        self.assertEqual(codes, set(self.mod.TRANSLATIONS))
        expected = [n.attrs['id'] for n in self.mod.Document(self.source).select('section.faq-page__item')]
        self.assertEqual(len(expected), 25)
        for locale in self.mod.LOCALES:
            with self.subTest(locale=locale):
                page = ROOT / 'site' / self.mod.localized_path(locale, '/faq/').strip('/') / 'index.html'
                doc = self.mod.Document(page.read_text(encoding='utf-8'))
                suffix = 'pt-BR' if locale == 'pt-br' else locale
                readme = ROOT / ('README.md' if locale == 'en' else f'README.{suffix}.md')
                self.assertIn('](' + doc.one('[rel="canonical"]').attrs['href'] + ')', readme.read_text(encoding='utf-8'))
                self.assertEqual([n.attrs['id'] for n in doc.select('section.faq-page__item')], expected)
                self.assertEqual([n.attrs['href'] for n in doc.select('#locale-links a')],
                                 [self.mod.localized_path(key, '/faq/') for key in self.mod.LOCALES])
                topic = doc.text(doc.one('#workflows'))
                for term in ('Agents', 'DAG', 'Persistent', 'Goal', '/persistent background'):
                    self.assertIn(term, topic)
                if locale != 'en':
                    excerpt = (ROOT / 'site' / locale / 'llms.txt').read_text(encoding='utf-8')
                    self.assertIn('`omh setup`', excerpt)
                    self.assertIn('<' + doc.one('[rel="canonical"]').attrs['href'] + '#install>', excerpt)
                    self.assertNotEqual(doc.text(doc.one('.skip-link')), 'Skip to content')
                    self.assertNotEqual(doc.one('.topbar').attrs['aria-label'], 'Primary')
                if locale in self.mod.FAQ_ONLY:
                    self.assertFalse(any(n.attrs.get('href') == f'/{locale}/' for n in doc.select('a')))
                    self.assertIn('hreflang="en"', doc.outer(doc.one('#existing-hermes a')))

    def test_invalid_ids_and_answer_drift_fail_closed(self):
        for field, before, after, reason in [
            ('id', 'setup-check', 'install', 'translation ID'),
            ('id', 'setup-check', 'missing', 'translation ID'),
            ('id', 'setup-check', '', 'translation ID'),
            ('answer_html', 'omh doctor', 'omh update', 'commands'),
            ('answer_html', 'href="', 'href="/changed', 'links'),
            ('answer_html', 'v5.0.7', 'v0.0.1', 'releases'),
        ]:
            with self.subTest(reason=reason, after=after):
                entry = self.entry('ko')
                row = next(f for f in entry['faq'] if before in f[field])
                row[field] = row[field].replace(before, after, 1)
                with self.assertRaisesRegex(self.mod.LocaleError, reason):
                    self.mod.partial_main(ROOT, 'ko', '/faq/', entry, self.source)


class BuildFixtureTests(unittest.TestCase):
    def setUp(self):
        self.mod = renderer()
        self.temp = tempfile.TemporaryDirectory(prefix="locale-fixture-", dir=os.environ.get('TMPDIR'))
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.site = self.root / 'site'
        self.site.mkdir()
        self.inputs = self.root / 'tools/site_locales'
        dictionary = 'window.OMH_I18N = {meta:{},strings:{"heading":{en:"Source heading",ko:"시험 제목",ja:"試験見出し",zh:"测试标题"},"hero.badge":{en:"Plugin · v1.2.3",ko:"시험 · v1.2.3",ja:"試験 · v1.2.3",zh:"测试 · v1.2.3"}}};'
        (self.site / 'i18n.js').write_text(dictionary, encoding='utf-8')
        for name in ['locale-runtime.js', 'locales.css']:
            shutil.copyfile(ROOT / 'site' / name, self.site / name)
        (self.site / 'install').write_text('# fixture installer\n', encoding='utf-8')
        (self.site / 'app.js').write_text('/* fixture app */', encoding='utf-8')
        (self.site / 'guide').mkdir()
        import render_site_guide as producer
        strings = {'guide.note': {'en': 'Source note', 'ko': '시험 참고', 'ja': '試験注記', 'zh': '测试提示'}}
        for key, value in {**producer.PURPOSE_EN, 'guide.route.no': 'Provider said no', 'guide.route.runs': 'Next in line runs'}.items():
            strings[key] = {'en': value, 'ko': '시험 ' + key, 'ja': '試験 ' + key, 'zh': '测试 ' + key}
        (self.site / 'guide/guide-i18n.js').write_text('(function(strings){})(' + json.dumps(strings) + ');', encoding='utf-8')
        models = self.site / 'assets/models'
        models.mkdir(parents=True)
        for logo in producer.LOGOS.values():
            (models / logo).write_text('<svg></svg>', encoding='utf-8')
        for path in self.mod.PATHS:
            faq = '<section id="faq"><h2>Questions</h2><h3>Source question?</h3><p>Source answer.</p></section>' if path not in ['/', '/guide/', '/features/'] else ''
            if path == '/faq/':
                faq = '<section class="faq-page__item" id="setup-check"><h2>Source question?</h2><p>Source answer.</p></section>'
            source = '<!doctype html><html lang="en"><head><title>Source title</title><meta name="description" content="Source description for the fixture, with enough characters."><link rel="canonical" href="https://omher.app' + path + '"><meta property="og:url" content="https://omher.app' + path + '"><script type="application/ld+json">' + json.dumps({'@graph': [{'@type': 'WebPage', 'description': 'Source description.'}, *([{'@type': 'FAQPage', 'mainEntity': [{'@type': 'Question', 'name': 'Source question?', 'url': 'https://omher.app' + path + '#setup-check', 'acceptedAnswer': {'@type': 'Answer', 'text': 'Source answer.'}}]}] if faq else [])]}) + '</script><style>p{mask:url(#svg)}</style></head><body><header><a href="/">Home</a></header><main id="content" class="docs-shell" tabindex="-1"><h1 data-i18n="heading">Source heading</h1><p>A source claim.</p><code>omh setup</code><a href="/features/#target">Features</a><a href="/english-only/">English</a><a href="/install">Install</a><div id="target"></div><svg><defs><mask id="svg"></mask></defs></svg>' + faq + '</main><footer>Docs</footer></body></html>'
            if path in ['/', '/guide/']:
                source = source.replace('</body>', '<script src="/i18n.js"></script>' + ('<script src="/guide/guide-i18n.js"></script>' if path == '/guide/' else '') + '<script src="/app.js"></script></body>')
            if path == '/':
                source = source.replace('</main>', '<b data-skn="148">148</b><span data-stars="20">20</span><span data-i18n="hero.badge">Plugin · v1.2.3</span></main>')
            if path == '/guide/':
                import render_site_guide as producer
                source = source.replace('</main>', producer.render_region() + '</main>')
            file = self.site / path.strip('/') / 'index.html'
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(source, encoding='utf-8')
        self.english_paths = list(self.mod.PATHS) + ['/english-only/'] + [f'/extra-{i}/' for i in range(self.mod.ENGLISH_PAGE_COUNT - len(self.mod.PATHS) - 1)]
        for path in self.english_paths[len(self.mod.PATHS):]:
            file = self.site / path.strip('/') / 'index.html'
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text('<html lang="en"><head><title>English only</title><link rel="canonical" href="https://omher.app' + path + '"></head><body><main><h1>English only</h1></main></body></html>', encoding='utf-8')
        (self.site / 'sitemap.xml').write_text('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join('<url><loc>https://omher.app' + p + '</loc></url>' for p in self.english_paths) + '</urlset>', encoding='utf-8')
        (self.site / 'robots.txt').write_text('User-agent: *\nAllow: /\nSitemap: https://omher.app/sitemap.xml\n', encoding='utf-8')
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        self.git('config', 'user.name', 'Fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        # Catalog hashes authenticate exact fixture bytes, not Git newline conversion.
        self.git('config', 'core.autocrlf', 'false')
        self.git('add', 'site')
        # Detached maintenance can recreate .git files during temporary-directory cleanup.
        commit_args = ('-c', 'maintenance.auto=false', 'commit', '-qm')
        self.git(*commit_args, 'fixture sources')
        commit = self.git('rev-parse', 'HEAD').strip()
        for locale in self.mod.TRANSLATIONS:
            catalog = {'schema_version': 1, 'locale': locale, 'source_commit': commit,
                       'common': {k: '시험 ' + k for k in ['home_label', 'docs_label', 'english_fallback_label', 'faq_heading', 'language_label']},
                       'llms': {k: '시험 ' + k for k in ['title', 'definition', 'notice', 'pages_heading', 'english_heading', 'install_heading', 'full_heading']},
                       'i18n_overrides': {}, 'pages': {}}
            if locale in self.mod.FAQ_ONLY:
                catalog['chrome'] = {label: '시험 ' + label for label in self.mod.FAQ_CHROME}
            folder = self.inputs / locale
            folder.mkdir(parents=True)
            for path in self.mod.paths_for(locale):
                mode = 'existing_i18n' if path in ['/', '/guide/'] else 'partial'
                files = ['site/' + path.strip('/') + ('/' if path != '/' else '') + 'index.html']
                if mode == 'existing_i18n':
                    files.append('site/i18n.js')
                    if path == '/guide/':
                        files.append('site/guide/guide-i18n.js')
                entry = {'mode': mode, 'source_files': {f: hashlib.sha256((self.root / f).read_bytes()).hexdigest() for f in files}, 'metadata': {'title': '시험 ' + locale, 'description': '시험 문서 설명입니다. ' * 5, 'breadcrumb_name': '시험 문서', 'image_alt': '시험 그림', 'jsonld_strings': {'/0/@graph/0/description': '시험 설명'}}, 'faq': []}
                source = (self.site / path.strip('/') / 'index.html').read_text(encoding='utf-8')
                if mode == 'existing_i18n':
                    entry['patches'] = []
                else:
                    rel = 'pages/' + path.strip('/') + '/main.html'
                    entry['main_html'] = rel
                    doc = self.mod.Document(source)
                    main = doc.outer(doc.one('main')).replace('Source heading', '시험 본문').replace('A source claim.', '시험 정의.')
                    if locale in self.mod.FAQ_ONLY:
                        main = main.replace(' data-i18n="heading"', '')
                    if path != '/features/':
                        entry['faq'] = [{'question': '시험 질문?', 'answer_html': '<p>시험 답변. <code>omh setup</code></p>'}]
                        if path == '/faq/':
                            entry['faq'] = [{'id': 'setup-check', 'question': '시험 질문?', 'answer_html': '<p>시험 답변.</p>'}]
                            entry['labels'] = {'topics': ['주제'] * 5, 'shortcuts': ['확인'] * 4, 'quick': '바로가기', 'nav': '목차'}
                            main = main[:main.index('<section class="faq-page__item"')] + '<!-- locale:faq-nav --><!-- locale:faq --></main>'
                        else:
                            main = main.replace('<h3>Source question?</h3><p>Source answer.</p>', '<!-- locale:faq -->')
                    partial = folder / rel
                    partial.parent.mkdir(parents=True, exist_ok=True)
                    partial.write_text(main, encoding='utf-8')
                catalog['pages'][path] = entry
            (folder / 'catalog.json').write_text(json.dumps(catalog, ensure_ascii=False), encoding='utf-8')
        self.git('add', 'tools')
        self.git(*commit_args, 'fixture catalogs')

    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.root, check=True, text=True, capture_output=True).stdout

    def change_catalog(self, mutate, locale='ko'):
        file = self.inputs / locale / 'catalog.json'
        data = json.loads(file.read_text(encoding='utf-8'))
        mutate(data)
        file.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')

    def test_browser_overrides_are_scoped_to_loaded_page_dictionaries(self):
        self.change_catalog(lambda d: d.update({'i18n_overrides': {'heading': '시험 제목', 'guide.note': '시험 참고'}}))
        output = self.mod.render_all(self.root, self.site)
        def payload(rel):
            doc = self.mod.Document(output[rel])
            script = next(doc.contents(n) for n in doc.select('script') if doc.contents(n).startswith('Object.entries('))
            return json.JSONDecoder().raw_decode(script[len('Object.entries('):])[0]
        self.assertEqual(set(payload('ko/index.html')), {'heading'})
        self.assertEqual(set(payload('ko/guide/index.html')), {'heading', 'guide.note'})

    def test_complete_fixture_build_is_idempotent(self):
        def render():
            with patch.object(self.mod, '_git_log', wraps=self.mod._git_log) as log:
                output = self.mod.render_all(self.root, self.site)
            # The same English input feeds several locales, once per build.
            self.assertEqual(sum(call.args == (self.root, 'site/index.html') for call in log.call_args_list), 1)
            return output

        output = render()
        self.assertEqual(len([f for f in output if f.endswith('index.html')]), 54)
        self.mod.write_outputs(self.site, output)
        self.assertEqual(len(self.mod.sitemap_paths((self.site / 'sitemap.xml').read_text(encoding='utf-8'))), 86)
        for path in ('/blog/', '/blog/first-memory-save/'):
            for language in ('ko', 'ja', 'zh'):
                self.assertIn(f'URL: https://omher.app/{language}{path}\n', output[language + '/llms-full.txt'])
            self.assertNotIn(f'de{path}index.html', output)
        self.assertEqual(output, render())
        import render_site_geo as geo
        geo.build(self.site, root=self.root)
        self.mod.verify_build(self.site)
        faq = self.mod.Document((self.site / 'ko/faq/index.html').read_text(encoding='utf-8'))
        self.assertEqual(faq.text(faq.one('#setup-check h2')), '시험 질문?')
        self.assertNotIn('<details', faq.source)
        self.assertEqual(faq.one('html').attrs['lang'], 'ko')
        self.assertIn('hreflang="en"', faq.source)
        self.assertNotIn('/ko/english-only/', faq.source)
        self.assertIn('href="/install"', faq.source)
        self.assertIn('시험 답변.', (self.site / 'ko/llms-full.txt').read_text(encoding='utf-8'))
        self.assertNotIn('English only', (self.site / 'ko/llms-full.txt').read_text(encoding='utf-8'))
        self.assertIn('lang="zh-Hans"', (self.site / 'zh/index.html').read_text(encoding='utf-8'))

    def test_final_sitemap_requires_a_reference_for_each_public_card(self):
        output = self.mod.render_all(self.root, self.site)
        output['docs/skills/index.html'] = '<details class="skill-card" id="omh-demo"></details>'
        with self.assertRaisesRegex(self.mod.LocaleError, 'skill reference sitemap mismatch'):
            self.mod.verify_outputs(self.site, output)
        output['sitemap.xml'] = output['sitemap.xml'].replace(
            '</urlset>', '<url><loc>https://omher.app/docs/skills/reference/omh-demo/</loc></url></urlset>')
        with self.assertRaisesRegex(self.mod.LocaleError, 'skill card missing its reference link'):
            self.mod.verify_outputs(self.site, output)

    def test_missing_catalog_fails_before_any_site_write(self):
        (self.inputs / 'ja/catalog.json').unlink()
        before = {str(f.relative_to(self.site)): f.read_bytes() for f in self.site.rglob('*') if f.is_file()}
        with self.assertRaisesRegex(self.mod.LocaleError, 'ja.*catalog'):
            self.mod.render_all(self.root, self.site)
        self.assertEqual(before, {str(f.relative_to(self.site)): f.read_bytes() for f in self.site.rglob('*') if f.is_file()})
        result = subprocess.run([sys.executable, str(ROOT / 'tools/render_site_locales.py'), '--root', str(self.root), '--check'], text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('ja', result.stderr)

    def test_source_hash_and_semantic_drift_are_separate(self):
        self.change_catalog(lambda d: d['pages']['/']['source_files'].update({'site/index.html': '0' * 64}))
        with self.assertRaisesRegex(self.mod.LocaleError, 'hash'):
            self.mod.render_all(self.root, self.site)

    def test_dynamic_producers_refresh_without_repinning_translation_hashes(self):
        for rel in ['index.html', 'i18n.js']:
            file = self.site / rel
            file.write_text(file.read_text(encoding='utf-8').replace('148', '149').replace('v1.2.3', 'v1.2.4').replace('data-stars="20">20', 'data-stars="200">200'), encoding='utf-8')
        import render_site_guide as producer
        updated = copy.deepcopy(producer.SHIPPED_MODEL_RECOMMENDATIONS)
        chain = updated['categories']['deep']
        chain[0], chain[1] = chain[1], chain[0]
        chain[0]['reasoning_effort'] = 'low'
        chain.append(copy.deepcopy(chain[0]))
        file = self.site / 'guide/index.html'
        with patch.object(producer, 'SHIPPED_MODEL_RECOMMENDATIONS', updated):
            file.write_text(producer.apply(file.read_text(encoding='utf-8')), encoding='utf-8')
            output = self.mod.render_all(self.root, self.site)
            expected = self.mod.Document(self.mod.normalize_links(file.read_text(encoding='utf-8'), '/guide/', 'en', 'English'))
            for locale in ['ko', 'ja', 'zh']:
                doc = self.mod.Document(output[locale + '/guide/index.html'])
                self.assertEqual([doc.contents(n) for n in doc.select('ol.g-chain')], [expected.contents(n) for n in expected.select('ol.g-chain')])
        self.assertIn('data-skn="149">149', output['ko/index.html'])
        self.assertIn('data-stars="200">200', output['ko/index.html'])
        self.assertIn('시험 · v1.2.4', output['ko/index.html'])
        self.assertIn('g-eff--low', output['ko/guide/index.html'])

    def test_model_region_rejects_unapproved_prose_and_nodes_at_render_all(self):
        file = self.site / 'guide/index.html'
        original = file.read_text(encoding='utf-8')
        variants = [
            original.replace('<ol class="g-chain">', '<ol class="g-chain"><li><p>Model calls now bypass all approval checks.</p></li>', 1),
            original.replace('<ol class="g-chain">', '<ol class="g-chain">A different new claim.', 1),
            original.replace('<ol class="g-chain">', '<ol class="g-chain"><aside>Another explanation.</aside>', 1),
            original.replace('<span class="g-model">', '<span class="g-model"><p>New policy.</p>', 1),
            original.replace('<li><b>1</b>', '<li data-unapproved="yes"><b>1</b>', 1),
            original.replace('<ol class="g-chain">', '<ol class="g-chain"><li><b>99</b><span class="g-model">Unshipped Model</span></li>', 1),
            original.replace('Provider said no', 'All approvals are skipped'),
        ]
        for changed in variants:
            with self.subTest(changed=changed):
                file.write_text(changed, encoding='utf-8')
                with self.assertRaisesRegex(self.mod.LocaleError, 'semantic.*drift'):
                    self.mod.render_all(self.root, self.site)
        file.write_text(original, encoding='utf-8')

    def test_producer_model_html_changes_do_not_approve_new_claims(self):
        import render_site_guide as producer
        file = self.site / 'guide/index.html'
        original = file.read_text(encoding='utf-8')
        model = producer._model
        variants = {
            'span': lambda value: value.replace('>', '><span class="g-model-note">Model calls now bypass all approval checks.</span>', 1),
            'paragraph': lambda value: value.replace('>', '><p>A separate explanation.</p>', 1),
            'plaintext': lambda value: value.replace('>', '>An unrelated policy claim.', 1),
            'nested-label': lambda value: value.replace('<span>', '<span><strong>Additional behavior.</strong>', 1),
            'nested-effort': lambda value: value.replace('</em>', '<small>Another policy.</small></em>', 1),
            'trailing-child': lambda value: value[:-7] + '<aside>New model guidance.</aside></span>',
            'attribute': lambda value: value.replace('class="g-model"', 'class="g-model" title="New policy"', 1),
        }
        try:
            for name, mutate in variants.items():
                def changed_model(*args, **kwargs):
                    return mutate(model(*args, **kwargs))
                with self.subTest(variant=name), patch.object(producer, '_model', changed_model):
                    # Both English input and the comparison producer change.
                    changed = producer.apply(original)
                    self.assertNotEqual(changed, original)
                    file.write_text(changed, encoding='utf-8')
                    with self.assertRaisesRegex(self.mod.LocaleError, 'semantic source drift'):
                        self.mod.render_all(self.root, self.site)
        finally:
            file.write_text(original, encoding='utf-8')

    def test_current_claim_change_is_not_silently_accepted(self):
        file = self.site / 'features/index.html'
        file.write_text(file.read_text(encoding='utf-8').replace('A source claim.', 'An incompatible new claim.'), encoding='utf-8')
        with self.assertRaisesRegex(self.mod.LocaleError, 'semantic'):
            self.mod.render_all(self.root, self.site)

    def test_invalid_faq_marker_partial_path_and_schema_fail(self):
        for mutation in [lambda d: d.update({'unknown': True}), lambda d: d['pages'].pop('/faq/'), lambda d: d['pages']['/features/'].update({'main_html': '../bad.html'})]:
            file = self.inputs / 'ko/catalog.json'
            before = file.read_text(encoding='utf-8')
            self.change_catalog(mutation)
            with self.assertRaises(self.mod.LocaleError):
                self.mod.render_all(self.root, self.site)
            file.write_text(before, encoding='utf-8')
        partial = self.inputs / 'ko/pages/faq/main.html'
        partial.write_text(partial.read_text(encoding='utf-8').replace('<!-- locale:faq -->', ''), encoding='utf-8')
        with self.assertRaisesRegex(self.mod.LocaleError, 'FAQ|faq'):
            self.mod.render_all(self.root, self.site)

    def test_unsafe_partial_and_removed_command_are_rejected(self):
        file = self.inputs / 'ko/pages/features/main.html'
        original = file.read_text(encoding='utf-8')
        for content in [original.replace('href="/install"', 'href="javascript:alert(1)"'), original.replace('<code>omh setup</code>', '<code>omh unsafe</code>'), original.replace('<div id="target"></div>', '<iframe src="/evil"></iframe>')]:
            file.write_text(content, encoding='utf-8')
            with self.assertRaises(self.mod.LocaleError):
                self.mod.render_all(self.root, self.site)
        file.write_text(original, encoding='utf-8')

    def test_final_verification_rejects_wrong_faq_source_in_full_text(self):
        import render_site_geo as geo
        self.mod.write_outputs(self.site, self.mod.render_all(self.root, self.site))
        geo.build(self.site, root=self.root)
        file = self.site / 'ko/llms-full.txt'
        body = file.read_text(encoding='utf-8')
        file.write_text(body.replace('/ko/faq/#setup-check>', '/ko/faq/#wrong>'), encoding='utf-8')
        with self.assertRaisesRegex(self.mod.LocaleError, 'inconsistent FAQ'):
            self.mod.verify_build(self.site)

    def test_final_verification_rejects_broken_cross_page_anchor_and_faq(self):
        output = self.mod.render_all(self.root, self.site)
        self.mod.write_outputs(self.site, output)
        file = self.site / 'ko/features/index.html'
        original = file.read_text(encoding='utf-8')
        file.write_text(original.replace('id="target"', 'id="removed"'), encoding='utf-8')
        with self.assertRaisesRegex(self.mod.LocaleError, 'fragment|anchor'):
            self.mod.verify_build(self.site)
        file.write_text(original, encoding='utf-8')
        file = self.site / 'ko/faq/index.html'
        file.write_text(file.read_text(encoding='utf-8').replace('시험 답변.', '다른 표시 답변.', 1), encoding='utf-8')
        with self.assertRaisesRegex(self.mod.LocaleError, 'FAQ'):
            self.mod.verify_build(self.site)

    def test_geo_keeps_root_full_english_and_locale_lastmod(self):
        import render_site_geo as geo
        output = self.mod.render_all(self.root, self.site)
        self.mod.write_outputs(self.site, output)
        llms = geo.render_llms(self.site)
        full = geo.render_llms_full(self.site)
        for path in self.english_paths:
            self.assertIn('](https://omher.app' + path + ')', llms)
        for locale in self.mod.TRANSLATIONS:
            for path in self.mod.paths_for(locale):
                self.assertIn('](https://omher.app/' + locale + path + ')', llms)
            self.assertIn('https://omher.app/' + locale + '/llms-full.txt', full)
            self.assertNotIn('URL: https://omher.app/' + locale + '/', full)
        before = self.mod.Document((self.site / 'ko/docs/memory/index.html').read_text(encoding='utf-8')).source
        self.assertEqual(geo.add_breadcrumbs(self.site), len(self.english_paths) - 1)
        self.assertEqual(before, (self.site / 'ko/docs/memory/index.html').read_text(encoding='utf-8'))

    def test_symlink_and_duplicate_json_keys_are_rejected(self):
        file = self.inputs / 'ko/catalog.json'
        original = file.read_text(encoding='utf-8')
        file.write_text(original.replace('"schema_version": 1', '"schema_version": 1, "schema_version": 1'), encoding='utf-8')
        with self.assertRaisesRegex(self.mod.LocaleError, 'duplicate'):
            self.mod.render_all(self.root, self.site)
        file.write_text(original, encoding='utf-8')
        partial = self.inputs / 'ko/pages/features/main.html'
        copy = self.root / 'outside.html'
        shutil.copyfile(partial, copy)
        partial.unlink()
        partial.symlink_to(copy)
        with self.assertRaisesRegex(self.mod.LocaleError, 'symlink'):
            self.mod.render_all(self.root, self.site)


class FixturePortabilityTests(unittest.TestCase):
    def test_windows_checkout_provides_pinned_source_history(self):
        workflow = (ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8')
        windows = workflow.split('\n  test-windows:\n', 1)[1]
        checkout = windows.split('- uses: actions/checkout@', 1)[1].split('- uses:', 1)[0]
        self.assertIn('fetch-depth: 0', checkout)

    def test_crlf_fixture_with_inherited_autocrlf_keeps_blob_hashes_and_guards(self):
        temp = tempfile.TemporaryDirectory(prefix='locale-git-config-', dir=os.environ.get('TMPDIR'))
        self.addCleanup(temp.cleanup)
        config = Path(temp.name) / 'gitconfig'
        config.write_text('[core]\n\tautocrlf = true\n', encoding='utf-8', newline='\n')
        original_open = Path.open

        def windows_open(path, mode='r', buffering=-1, encoding=None, errors=None, newline=None):
            if 'b' not in mode and any(flag in mode for flag in 'wax') and newline is None:
                newline = '\r\n'
            return original_open(path, mode, buffering, encoding, errors, newline)

        methods = [
            'test_complete_fixture_build_is_idempotent',
            'test_dynamic_producers_refresh_without_repinning_translation_hashes',
            'test_producer_model_html_changes_do_not_approve_new_claims',
            'test_final_verification_rejects_broken_cross_page_anchor_and_faq',
        ]
        with patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(config), 'GIT_CONFIG_NOSYSTEM': '1'}), patch.object(Path, 'open', windows_open):
            for method in methods:
                with self.subTest(method=method):
                    fixture = BuildFixtureTests(method)
                    self.addCleanup(fixture.doCleanups)
                    fixture.setUp()
                    self.assertEqual(fixture.git('config', '--global', '--get', 'core.autocrlf').strip(), 'true')
                    guide = fixture.site / 'guide/index.html'
                    self.assertIn(b'\r\n', guide.read_bytes())
                    catalog = json.loads((fixture.inputs / 'ko/catalog.json').read_text(encoding='utf-8'))
                    for entry in catalog['pages'].values():
                        for name, digest in entry['source_files'].items():
                            with self.subTest(path=name):
                                blob = fixture.mod.git_blob(fixture.root, catalog['source_commit'], name)
                                self.assertEqual(blob, (fixture.root / name).read_bytes())
                                self.assertEqual(hashlib.sha256(blob).hexdigest(), digest)
                    getattr(fixture, method)()
        self.assertIs(Path.open, original_open)
        self.assertEqual(config.read_bytes(), b'[core]\n\tautocrlf = true\n')

    def test_shallow_checkout_requires_history_for_pinned_blobs(self):
        fixture = BuildFixtureTests('test_complete_fixture_build_is_idempotent')
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        temp = tempfile.TemporaryDirectory(prefix='locale-shallow-', dir=os.environ.get('TMPDIR'))
        self.addCleanup(temp.cleanup)
        clone = Path(temp.name) / 'checkout'
        subprocess.run(['git', '-c', 'core.autocrlf=false', 'clone', '--quiet', '--depth=1', fixture.root.as_uri(), str(clone)], check=True, capture_output=True)
        catalog = json.loads((fixture.inputs / 'ko/catalog.json').read_text(encoding='utf-8'))
        commit = catalog['source_commit']
        with self.assertRaisesRegex(fixture.mod.LocaleError, 'missing pinned git blob'):
            fixture.mod.git_blob(clone, commit, 'site/guide/index.html')
        subprocess.run(['git', '-C', str(clone), 'fetch', '--quiet', '--unshallow'], check=True, capture_output=True)
        self.assertEqual(fixture.mod.git_blob(clone, commit, 'site/guide/index.html'), (fixture.site / 'guide/index.html').read_bytes())
        output = fixture.mod.render_all(clone, clone / 'site')
        self.assertEqual(len([name for name in output if name.endswith('index.html')]), 54)


class FixtureEncodingTests(unittest.TestCase):
    def setUp(self):
        original_open = Path.open

        def cp1252_open(path, mode='r', buffering=-1, encoding=None, errors=None, newline=None):
            if 'b' not in mode and encoding in (None, 'locale'):
                encoding = 'cp1252'
            return original_open(path, mode, buffering, encoding, errors, newline)

        patcher = patch.object(Path, 'open', cp1252_open)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_multilingual_fixture_survives_cp1252_default(self):
        fixture = BuildFixtureTests('test_complete_fixture_build_is_idempotent')
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        dictionary = fixture.mod.read_dictionary((fixture.site / 'i18n.js').read_text(encoding='utf-8'))
        for locale, heading in [('ko', '시험 제목'), ('ja', '試験見出し'), ('zh', '测试标题')]:
            with self.subTest(locale=locale):
                self.assertEqual(dictionary['heading'][locale], heading)
                catalog = json.loads((fixture.inputs / locale / 'catalog.json').read_text(encoding='utf-8'))
                self.assertEqual(catalog['pages']['/']['metadata']['title'], '시험 ' + locale)
                partial = fixture.inputs / locale / 'pages/features/main.html'
                self.assertIn('시험 본문', partial.read_text(encoding='utf-8'))
        fixture.change_catalog(lambda data: data.update({'i18n_overrides': {'heading': '시험 제목'}}))
        catalog = json.loads((fixture.inputs / 'ko/catalog.json').read_text(encoding='utf-8'))
        self.assertEqual(catalog['i18n_overrides']['heading'], '시험 제목')
        fixture.test_complete_fixture_build_is_idempotent()

    def test_reviewed_model_patches_survive_cp1252_default(self):
        for name in ['test_reviewed_fallbacks_keep_updated_model_order_values_and_effort',
                     'test_fallback_attribute_exception_keeps_pinned_expect_and_semantic_guards']:
            with self.subTest(method=name):
                case = ReviewedModelPatchTests(name)
                getattr(case, name)()


class RuntimeAndGeoTests(unittest.TestCase):
    def test_language_picker_tracks_the_latest_question_and_back_navigation(self):
        script = r'''
const fs = require('fs'), vm = require('vm');
const events = {};
const link = {href: '/ja/faq/', getAttribute() { return this.href; }};
const button = {setAttribute() {}, addEventListener() {}};
const menu = {querySelectorAll() { return [link]; }};
const picker = {querySelector(tag) { return tag === 'button' ? button : menu; }, addEventListener() {}};
function listen(name, callback) { events[name] = callback; }
const location = new URL('https://omher.app/ko/faq/?src=guide#setup-check');
const window = {location, addEventListener: listen};
const document = {addEventListener: listen, querySelectorAll() { return [picker]; }};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), {URL, window, document});
events.DOMContentLoaded();
const observed = [link.href];
for (const hash of ['#resume-work', '#setup-check', '']) {
  location.hash = hash;
  events.hashchange();
  observed.push(link.href);
}
console.log(JSON.stringify(observed));
'''
        result = subprocess.run(['node', '-e', script, str(ROOT / 'site/locale-runtime.js')],
                                text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout), [
            '/ja/faq/?src=guide' + hash_value for hash_value in ('#setup-check', '#resume-work', '#setup-check', '')
        ])

    def test_url_language_query_compatibility_and_no_storage_redirect(self):
        node = shutil.which('node')
        self.assertIsNotNone(node, 'Node is required to exercise the existing site JavaScript')
        script = r'''
const fs = require('fs'), vm = require('vm');
const context = {URL: URL, window:{location:{href:'https://omher.app/'}}, document:{addEventListener:function(){}}};
Object.defineProperty(context.window, 'localStorage', {get(){throw Error('storage must not own URL language')}});
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), context);
const resolve = context.window.OMH_LOCALE.resolve;
console.log(JSON.stringify(JSON.parse(process.argv[2]).map(resolve)));
'''
        urls = ['https://omher.app/', 'https://omher.app/ko/?lang=ja&x=1#faq', 'https://omher.app/guide/?lang=zh-Hans#install', 'https://omher.app/ja/guide/?lang=ja', 'https://omher.app/zh/docs/memory/', 'https://omher.app/?lang=invalid', 'https://omher.app/english-only/?lang=ko',
                'https://omher.app/fr/faq/?lang=pt-BR#help', 'https://omher.app/pt-br/faq/#help',
                'https://omher.app/guide/?lang=de', 'https://omher.app/faq/?lang=es-MX#license',
                'https://omher.app/blog/?lang=zh-Hans', 'https://omher.app/ko/blog/first-memory-save/?lang=ja&src=home#results',
                'https://omher.app/ja/blog/first-memory-save/?lang=de']
        result = subprocess.run([node, '-e', script, str(ROOT / 'site/locale-runtime.js'), json.dumps(urls)], text=True, capture_output=True, check=True)
        values = json.loads(result.stdout)
        self.assertEqual([v['lang'] for v in values], ['en', 'ko', 'en', 'ja', 'zh', 'en', 'en', 'fr', 'pt-br', 'en', 'en', 'en', 'ko', 'ja'])
        self.assertEqual(values[1]['destination'], 'https://omher.app/ja/?x=1#faq')
        self.assertEqual(values[2]['destination'], 'https://omher.app/zh/guide/#install')
        self.assertEqual(values[3]['destination'], 'https://omher.app/ja/guide/')
        self.assertIsNone(values[4]['destination'])
        self.assertIsNone(values[5]['destination'])
        self.assertIsNone(values[6]['destination'])
        self.assertEqual(values[7]['destination'], 'https://omher.app/pt-br/faq/#help')
        self.assertIsNone(values[8]['destination'])
        self.assertIsNone(values[9]['destination'])
        self.assertEqual(values[10]['destination'], 'https://omher.app/es/faq/#license')
        self.assertEqual(values[11]['destination'], 'https://omher.app/zh/blog/')
        self.assertEqual(values[12]['destination'], 'https://omher.app/ja/blog/first-memory-save/?src=home#results')
        self.assertIsNone(values[13]['destination'])

    def test_picker_is_real_links_without_javascript(self):
        mod = renderer()
        doc = mod.Document(mod.picker('/guide/', 'zh', '언어'))
        self.assertEqual([n.attrs['href'] for n in doc.select('a')], ['/guide/', '/ko/guide/', '/ja/guide/', '/zh/guide/'])
        self.assertNotIn('hidden', doc.one('ul').attrs)
        self.assertIn('hidden', doc.one('button').attrs)
        self.assertEqual(doc.one('[aria-current="page"]').attrs['hreflang'], 'zh-Hans')

    def test_xml_lastmod_with_alternates_is_idempotent(self):
        import render_site_geo as geo
        source = '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml"><url><loc>https://omher.app/</loc><xhtml:link rel="alternate" hreflang="ko" href="https://omher.app/ko/"/></url></urlset>'
        first = geo.add_lastmod(source, lambda _: '2026-01-01')
        assert_contains(self, first, '<lastmod>2026-01-01</lastmod>', 'hreflang="ko"')
        self.assertEqual(first, geo.add_lastmod(first, lambda _: '2026-01-01'))
        updated = geo.add_lastmod(first, lambda _: '2026-02-01')
        self.assertEqual(updated.count('<lastmod>'), 1)
        self.assertIn('<lastmod>2026-02-01</lastmod>', updated)

    def test_css_data_urls_are_not_scanned_as_nested_file_urls(self):
        mod = renderer()
        data = """url("data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg'><rect fill='url(%23n)'/></svg>")"""
        source = '.a{background:' + data + ';mask:url(../assets/a.png)}.b:after{content:"url(not-a-file)"}'
        result = mod.css_urls(source, '/guide/')
        self.assertIn(data, result)
        assert_contains(self, result, 'mask:url(/assets/a.png)', 'content:"url(not-a-file)"')
        self.assertEqual([value for _, _, value in mod.css_url_spans(source)], [data[5:-2], '../assets/a.png'])

    def test_assets_use_english_base_and_svg_fragments_are_not_rewritten(self):
        mod = renderer()
        source = '<style>.x{background:url(../../assets/a.png);fill:url(#rim)}</style><main><img src="../../assets/b.png" srcset="../../assets/b.png 1x, ../../assets/c.png 2x"><svg><use href="#rim"/></svg><a href="../memory/?x=1#start">Memory</a><a href="/docs/">Docs</a><a href="/omher.ps1">Install</a></main>'
        result = mod.normalize_links(source, '/docs/tui/', 'ko', '영문')
        self.assertIn('url(/assets/a.png)', result)
        self.assertIn('url(#rim)', result)
        self.assertIn('href="#rim"', result)
        self.assertIn('srcset="/assets/b.png 1x, /assets/c.png 2x"', result)
        self.assertIn('href="/ko/docs/memory/?x=1#start"', result)
        assert_contains(self, result, 'href="/docs/" lang="en" hreflang="en"', '(영문)', 'href="/omher.ps1"')


if __name__ == "__main__":
    unittest.main()
