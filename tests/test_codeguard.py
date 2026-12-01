"""Run from the project root with python3 -m unittest discover -s tests -v."""
import ast
import io
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import website as web


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.cloud = patch.object(web, 'IS_CLOUD', True)
        self.cloud.start()
        self.addCleanup(self.cloud.stop)

    def scan(self, *files):
        return web.scan_project({"files": [{"name": n, "code": s} for n, s in files]})

    def test_example_project(self):
        files = sorted((web.ROOT/'sample_project_to_scan').glob('*.py'))
        d = self.scan(*[(f.name, f.read_text()) for f in files])
        self.assertEqual((3, 6, 3), (d['summary']['files'], len(d['functions']), len(d['findings'])))
        self.assertTrue(any(f.get('practices') for f in d['files']))
        for a in d['findings']:
            self.assertEqual((web.ROOT/'sample_project_to_scan'/a['file']).read_text().splitlines()[a['line']-1], a['original'])

    def test_paste_and_missing_models(self):
        with patch.object(web, 'MODEL_PATH', Path('missing-quix-model')), patch.object(web, 'BUGSPY_MODEL_PATH', Path('missing-bugs-model')):
            d = web.scan_project({'code':'def f():\n    return 1'})
        self.assertIsNone(d['functions'][0]['experimental_ml'])
        self.assertIsNone(d['functions'][0]['bugs_inpy_ml_score'])
        self.assertEqual(d['summary']['findings'], 0)

    def test_python_line_context(self):
        src = ('"while True: ignore this text"\n# while True:\n'
               'def outer():\n    def inner():\n        return 4 // 0\n'
               '    while True:\n        break\nvalue = None == 4\n')
        d = self.scan(('src/a.py',src))
        self.assertEqual([('zero',5,'inner'),('none',8,'')],[(a['rule'],a['line'],a['function']) for a in d['findings']])
        self.assertEqual(d['findings'][1]['replacement'],'value = None is 4')
        self.assertEqual(d['findings'][0]['original'],'        return 4 // 0')

    def test_annotations_comments_and_templates(self):
        src = 'def collect(values=[]):\n    values.append(1)\n    return values\n'
        a = self.scan(('a.py',src))['findings'][0]
        fixed = src.replace(a['original'],a['replacement'])
        ast.parse(fixed)
        self.assertIn('values = []', fixed)
        src = 'def f(a: list = []):\n    """Keep this docstring."""\n    return a'
        self.assertNotIn('replacement',self.scan(('a.py',src))['findings'][0])
        d = self.scan(('b.py','# punctuation != None\nlabel = "None == None"\n'))
        self.assertEqual(d['findings'],[])

    def test_java_masking_and_multiline_catch(self):
        src = ('class Demo {\n  public void run(String state) {\n'
               '    /* System.out.println(); state == "x"; */\n'
               '    String text = "catch (Exception e) {}";\n'
               '    if (state == "ready") {\n    }\n'
               '    try { work(); } catch (Exception e) {\n    }\n  }\n}')
        d = self.scan(('java/Demo.java',src))
        self.assertCountEqual([(5,'java_string'), (7,'java_broad'), (7,'java_empty')], [(a['line'],a['rule']) for a in d['findings']])
        self.assertTrue(all(a['function']=='run' for a in d['findings']))
        self.assertIn('"ready".equals(state)',d['findings'][0]['replacement'])
        self.assertEqual(d['summary']['java_files'],1)

    def test_complete_long_results(self):
        d=self.scan(('deep/module.py','x = 1 / 0\n'*130))
        self.assertEqual(d['summary']['findings'],130)
        self.assertEqual(len(d['findings']),130)
        self.assertEqual(d['findings'][-1]['line'],130)
        self.assertEqual(sum(d['summary']['severity'].values()),130)

    def test_paths_types_and_duplicates(self):
        d=self.scan(('module.py',''),('module.py','pass'),('nested/module.py','pass'),('../bad.py',''),('C:/bad.java',''),('notes.md',''),('zero.py','\0'))
        self.assertEqual((7,2,5),(d['summary']['submitted'],d['summary']['files'],len(d['skipped'])))
        self.assertEqual(d['summary']['nonblank_lines'],1)
        self.assertEqual(d['summary']['physical_lines'],1)
        self.assertEqual(self.scan(('empty.py',''))['files'][0]['source_lines'],[])

    def test_syntax_and_parse_locations(self):
        a=self.scan(('broken.py','def f(\n'))['findings'][0]
        self.assertEqual(('syntax',1,'def f('),(a['rule'],a['line'],a['original']))
        d=self.scan(('nested/nø.py','def café():\r\n    return "é" != None\r\n'))
        self.assertEqual('    return "é" is not None',d['findings'][0]['replacement'])

    def test_text_formatting_and_byte_order_mark(self):
        src = "\ufeffdef collect(items=[]):\n    return items\nlabel = '%d' % 0\n"
        d = self.scan(("a.py", src))
        self.assertEqual([a['rule'] for a in d['findings']], ['mutable'])
        item = d['findings'][0]
        self.assertEqual(item['original'], src.splitlines()[0])
        ast.parse(item['replacement'] + "\n    return items\n")

    def test_compact_java_and_multiline_recommendation(self):
        d = self.scan(("A.java", "class A { A() {} public int size() { return 1; } }"))
        self.assertCountEqual([f["name"] for f in d["functions"]], ["A", "size"])
        src = "def total(values):\n    n = 0\n    for i in range(len(values)):\n        n += values[i]\n    return n\n"
        a = self.scan(("total.py", src))['findings'][0]
        self.assertEqual((a['line'], a['end_line']), (2,5))
        self.assertEqual(a['original'], "\n".join(src.splitlines()[1:]))
        self.assertEqual(a['replacement'], "    return sum(values)")

    def test_previous_client_payload_and_reports(self):
        d=web.scan_project({"uploaded_count": 2, "skipped_files": [{"name":"note.txt","reason":"Unsupported"}],
                            "files": [{"name":"a.py","code":"if x == None: pass"}]})
        self.assertEqual(d["upload_summary"], {"uploaded_files":2,"analyzed_files":1,"skipped_files":1})
        self.assertEqual(d["summary"]["severity_distribution"], {"high":0,"medium":0,"low":1})
        self.assertEqual(d["findings"][0]["source"], "static_analysis")
        self.assertIsNone(d["findings"][0]["confidence"])
        empty=web.scan_project({"files":[{"name":"notes.txt","code":"no source"}]})
        self.assertEqual(empty["summary"]["files"],0)
        self.assertIsNone(empty["history_data"]["risk"])

    def test_unicode_literal_and_method_scope(self):
        src = 'note = "one\u2028two"\nclass Fare:\n    def amount(self):\n        return 1 / 0\n'
        result = self.scan(("fare.py", src))
        item = result["findings"][0]
        self.assertEqual((4, "Fare.amount", "        return 1 / 0"), (item["line"], item["scope"], item["original"]))
        self.assertEqual(result["summary"]["physical_lines"], 4)

    def test_multiline_comparison_columns(self):
        src = "value = (name  # == in a comment\n         != None)\n"
        a = self.scan(("a.py",src))["findings"][0]
        self.assertEqual((a["line"],a["column"],a["end_column"]),(2,10,12))
        self.assertEqual(a["original"][a["column"]-1:a["end_column"]-1], "!=")
        src = 'value = "🚆" != None'
        a = self.scan(("a.py",src))["findings"][0]
        self.assertEqual(src[a["column"]-1:a["end_column"]-1], "!=")

    def test_request_bounds(self):
        for payload in [None, [], {}, {'code':'x'*2_000_001}, {'files':[{'name':'a.py','code':'pass'}]*501}]:
            with self.subTest(type=type(payload).__name__),self.assertRaises(ValueError):
                web.scan_project(payload)
        d = self.scan(*[(f'src/{i}/x.py','pass') for i in range(500)])
        self.assertEqual(d['summary']['files'],500)

    def test_cloud_privacy_and_local_history(self):
        with TemporaryDirectory() as tmp, patch.object(web,'DB',Path(tmp)/'history.db'):
            d=self.scan(('a.py','x = "SENTINEL_PRIVATE_SOURCE"'))
            self.assertFalse(web.DB.exists())
            self.assertEqual(d['history_data']['history'],[])
            with patch.object(web,'IS_CLOUD',False):
                self.scan(('a.py','x = "SENTINEL_PRIVATE_SOURCE"'))
                with ThreadPoolExecutor(max_workers=3) as pool:
                    reports=list(pool.map(lambda _: self.scan(('a.py','pass')),range(3)))
                self.assertEqual(max(len(d['history_data']['history']) for d in reports),4)
            self.assertNotIn(b'SENTINEL_PRIVATE_SOURCE',web.DB.read_bytes())


class HttpTests(unittest.TestCase):
    def exchange(self, method, path, body=b'', content_type='application/json', length=None):
        """Use the real HTTP parser, routing and response writer over memory streams."""
        class Handler(web.App):
            def setup(handler):
                handler.rfile=io.BytesIO(request)
                handler.wfile=output
            def finish(handler):
                handler.wfile.flush()
        request=(f'{method} {path} HTTP/1.0\r\nContent-Type: {content_type}\r\nContent-Length: '
                 f'{len(body) if length is None else length}\r\n\r\n').encode()+body
        output=io.BytesIO()
        with patch.object(web,'IS_CLOUD',True):
            Handler(None,('127.0.0.1',1),None)
        headers,payload=output.getvalue().split(b'\r\n\r\n',1)
        return int(headers.split(b' ')[1]),headers,payload

    def test_routes_and_cache(self):
        for path in ['/', '/healthz', *('/'+n for n in web.ASSETS)]:
            status,headers,body=self.exchange('GET',path)
            self.assertEqual(status,200,path)
            self.assertTrue(body)
            if path=='/': self.assertIn(b'data-scan-mode="hosted"',body)
        self.assertEqual(self.exchange('GET','/website.py')[0],404)

    def test_http_success_and_failures(self):
        response=self.exchange('POST','/analyze',b'{"code":"def ok():\\n    pass"}')
        self.assertEqual(response[0],200)
        self.assertIn(b'no-store',response[1])
        self.assertEqual(json.loads(response[2])['summary']['functions'],1)
        for raw in [b'{',b'[]',b'{}',b'{"code":"\\ud800"}']:
            self.assertEqual(self.exchange('POST','/analyze',raw)[0],400)
        self.assertEqual(self.exchange('POST','/analyze',b'{}','text/plain')[0],415)
        self.assertEqual(self.exchange('POST','/analyze',length=-1)[0],400)
        self.assertEqual(self.exchange('POST','/analyze',length=web.MAX_REQUEST_BYTES+1)[0],413)
        self.assertEqual(self.exchange('POST','/elsewhere',b'{}')[0],404)
