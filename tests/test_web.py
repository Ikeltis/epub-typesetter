import io
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from conftest import make_epub


@pytest.fixture
def client(tmp_path, monkeypatch):
    from epub_typesetter.web import store
    monkeypatch.setattr(store, 'DATA_DIR', str(tmp_path))
    from epub_typesetter.web.app import app
    return TestClient(app)


def wait(client, pid, done=('ready', 'fixed', 'error'), timeout=120):
    t = time.time()
    while time.time() - t < timeout:
        r = client.get(f'/api/books/{pid}').json()
        if r['meta']['status'] in done:
            return r
        time.sleep(0.2)
    raise AssertionError('timeout')


def test_full_flow(client):
    r = client.post('/api/books', files={'file': ('测试书.epub', make_epub(), 'application/epub+zip')})
    assert r.status_code == 201
    pid = r.json()['id']
    d = wait(client, pid)
    assert d['meta']['status'] == 'ready'
    assert d['meta']['title'] == '测试书'
    assert d['audit']['issues']['total'] > 0
    assert client.post(f'/api/books/{pid}/fix').status_code == 202
    d = wait(client, pid, done=('fixed', 'error'))
    assert d['meta']['status'] == 'fixed', d['meta']['message']
    assert d['fix']['text']['equal']
    assert d['fix']['changes']
    r = client.get(f'/api/books/{pid}/download')
    assert r.status_code == 200
    assert zipfile.ZipFile(io.BytesIO(r.content)).namelist()[0] == 'mimetype'
    assert "filename*=UTF-8''" in r.headers['content-disposition']
    assert any(b['id'] == pid for b in client.get('/api/books').json())
    # 排版重建模式
    assert client.post(f'/api/books/{pid}/fix?mode=rebuild').status_code == 202
    d = wait(client, pid, done=('fixed', 'error'))
    assert d['meta']['status'] == 'fixed', d['meta']['message']
    assert d['fix']['mode'] == 'rebuild' and d['fix']['rebuild']['files'] >= 1 and d['fix']['text']['equal']
    assert client.delete(f'/api/books/{pid}').status_code == 204
    assert client.get(f'/api/books/{pid}').status_code == 404


def test_reject_non_epub(client):
    r = client.post('/api/books', files={'file': ('a.epub', b'hello', 'application/epub+zip')})
    assert r.status_code == 400


def test_broken_zip_becomes_error_status(client):
    r = client.post('/api/books', files={'file': ('a.epub', b'PK\x03\x04garbage', 'application/epub+zip')})
    d = wait(client, r.json()['id'])
    assert d['meta']['status'] == 'error' and d['meta']['message']


def test_bad_id_is_404(client):
    assert client.get('/api/books/../../etc').status_code == 404
    assert client.get('/api/books/zzzzzzzzzzzz').status_code == 404


def test_rules_list(client):
    rules = client.get('/api/rules').json()
    assert any(r['id'] == 'STR-004' and r['category_name'] == '结构' for r in rules)


def test_waiver_endpoints(client):
    pid = client.post('/api/books', files={'file': ('测试书.epub', make_epub(), 'application/epub+zip')}).json()['id']
    d = wait(client, pid)
    item = next(i for i in d['audit']['issues']['issues'] if i['rule_id'] == 'STR-004')
    assert item['hint'] and item['status'] == 'open'
    body = {'rule': 'STR-004', 'file': item['file'], 'reason': ''}
    assert client.post(f'/api/books/{pid}/waivers', json=body).status_code == 400      # 理由必填
    body['reason'] = '测试：保持 EPUB 2'
    r = client.post(f'/api/books/{pid}/waivers', json=body)
    assert r.status_code == 201 and r.json()['id'] == 'w-001'
    d = client.get(f'/api/books/{pid}').json()
    item = next(i for i in d['audit']['issues']['issues'] if i['rule_id'] == 'STR-004')
    assert item['status'] == 'waived' and item['waivers'][0]['reason'] == '测试：保持 EPUB 2'
    assert d['audit']['issues']['summary']['waived'] == 1
    assert client.get(f'/api/books/{pid}/waivers').json()['ignore'][0]['rule'] == 'STR-004'
    assert client.delete(f'/api/books/{pid}/waivers/w-009').status_code == 404
    assert client.delete(f'/api/books/{pid}/waivers/w-001').status_code == 204
    d = client.get(f'/api/books/{pid}').json()
    assert next(i for i in d['audit']['issues']['issues'] if i['rule_id'] == 'STR-004')['status'] == 'open'


def test_board_endpoints(client):
    pid = client.post('/api/books', files={'file': ('测试书.epub', make_epub(), 'application/epub+zip')}).json()['id']
    wait(client, pid)
    assert client.get(f'/api/books/{pid}/board').status_code == 404              # 还没重建
    client.post(f'/api/books/{pid}/fix?mode=rebuild')
    wait(client, pid, done=('fixed', 'error'))
    bd = client.get(f'/api/books/{pid}/board').json()
    assert bd['clusters'] and bd['decisions']['clusters'] == {}
    key = bd['clusters'][0]['key']
    r = client.put(f'/api/books/{pid}/decisions', json={'clusters': {key: 'quote'}})
    assert r.status_code == 200 and r.json()['clusters'] == {key: 'quote'}
    assert client.get(f'/api/books/{pid}').json()['fix']['decisions_changed']
    client.post(f'/api/books/{pid}/fix?mode=rebuild')
    d = wait(client, pid, done=('fixed', 'error'))
    assert d['meta']['status'] == 'fixed' and not d['fix'].get('decisions_changed')
    assert client.get(f'/api/books/{pid}/board').json()['decisions']['clusters'] == {key: 'quote'}


def test_versions_kept_and_downloadable(client):
    pid = client.post('/api/books', files={'file': ('测试书.epub', make_epub(), 'application/epub+zip')}).json()['id']
    wait(client, pid)
    for mode in ('basic', 'rebuild'):
        client.post(f'/api/books/{pid}/fix?mode={mode}')
        wait(client, pid, done=('fixed', 'error'))
    d = client.get(f'/api/books/{pid}').json()
    vs = d['versions']
    assert [v['n'] for v in vs] == [2, 1] and [v['mode'] for v in vs] == ['rebuild', 'basic']
    assert vs[0]['decisions'] == 0 and vs[0]['text_ok'] and d['fix']['version'] == 2
    assert d['summary']['board']['clusters'] >= 1 and d['summary']['decisions'] == {'total': 0, 'llm': 0}
    r = client.get(f'/api/books/{pid}/download?which=v1')
    assert r.status_code == 200 and '%C2%B7v1' in r.headers['content-disposition']
    assert client.get(f'/api/books/{pid}/download?which=v9').status_code == 404
    assert client.get(f'/api/books/{pid}/download?which=../x').status_code == 400
    for _ in range(5):                                            # 只留最近 5 个版本
        client.post(f'/api/books/{pid}/fix?mode=basic')
        wait(client, pid, done=('fixed', 'error'))
    assert [v['n'] for v in client.get(f'/api/books/{pid}').json()['versions']] == [7, 6, 5, 4, 3]


def test_delete_version(client):
    """删旧版只删那一份；删最新版，当前成品与报告退回上一版；全删光回到未生成状态；版本号不重复用。"""
    import os
    from epub_typesetter.web import store
    pid = client.post('/api/books', files={'file': ('测试书.epub', make_epub(), 'application/epub+zip')}).json()['id']
    wait(client, pid)
    for mode in ('basic', 'rebuild', 'basic'):
        client.post(f'/api/books/{pid}/fix?mode={mode}')
        wait(client, pid, done=('fixed', 'error'))
    assert client.delete(f'/api/books/{pid}/versions/9').status_code == 404
    assert client.delete(f'/api/books/{pid}/versions/1').status_code == 204      # 旧版
    d = client.get(f'/api/books/{pid}').json()
    assert [v['n'] for v in d['versions']] == [3, 2] and d['fix']['version'] == 3
    assert client.delete(f'/api/books/{pid}/versions/3').status_code == 204      # 最新版：退回版本 2
    d = client.get(f'/api/books/{pid}').json()
    assert [v['n'] for v in d['versions']] == [2] and d['fix']['version'] == 2 and d['fix']['mode'] == 'rebuild'
    assert 'rebuild' in d['fix'] and d['meta']['status'] == 'fixed' and not d['fix'].get('legacy')
    v2 = open(os.path.join(store.path(pid, 'versions'), 'v2.epub'), 'rb').read()
    assert open(store.path(pid, 'fixed.epub'), 'rb').read() == v2
    client.post(f'/api/books/{pid}/fix?mode=basic')                              # 号接着往上：不重复用 3
    wait(client, pid, done=('fixed', 'error'))
    assert [v['n'] for v in client.get(f'/api/books/{pid}').json()['versions']] == [4, 2]
    for n in (4, 2):
        assert client.delete(f'/api/books/{pid}/versions/{n}').status_code == 204
    d = client.get(f'/api/books/{pid}').json()
    assert d['versions'] == [] and d['fix'] is None and d['meta']['status'] == 'ready'
    assert not os.path.exists(store.path(pid, 'fixed.epub')) and os.path.exists(store.path(pid, 'original.epub'))


def test_delete_latest_back_to_legacy_version(client):
    """退回的那版是旧版软件生成的（没存报告）：后台按这一版重算问题清单和 EPUBCheck，标 legacy。"""
    import os
    from epub_typesetter.web import store
    pid = client.post('/api/books', files={'file': ('测试书.epub', make_epub(), 'application/epub+zip')}).json()['id']
    wait(client, pid)
    for mode in ('basic', 'basic'):
        client.post(f'/api/books/{pid}/fix?mode={mode}')
        wait(client, pid, done=('fixed', 'error'))
    os.remove(os.path.join(store.path(pid, 'versions'), 'v1.fix.json'))
    assert client.delete(f'/api/books/{pid}/versions/2').status_code == 204
    d = wait(client, pid, done=('fixed', 'error'))
    assert d['meta']['status'] == 'fixed' and d['fix']['version'] == 1 and d['fix']['legacy']
    assert os.path.exists(os.path.join(store.path(pid, 'versions'), 'v1.fix.json'))


def test_preview_spine_and_files(client):
    pid = client.post('/api/books', files={'file': ('测试书.epub', make_epub(), 'application/epub+zip')}).json()['id']
    wait(client, pid)
    sp = client.get(f'/api/books/{pid}/spine/original').json()
    assert [s['path'] for s in sp] == ['OEBPS/Text/c1.xhtml', 'OEBPS/Text/c2.xhtml'] and sp[0]['title'] == '第一章'
    r = client.get(f'/api/books/{pid}/view/original/OEBPS/Text/c1.xhtml')
    assert r.status_code == 200 and r.headers['content-type'].startswith('application/xhtml+xml')
    assert "script-src 'none'" in r.headers['content-security-policy']
    assert client.get(f'/api/books/{pid}/view/original/OEBPS/Images/cover.jpg').headers['content-type'] == 'image/jpeg'
    assert client.get(f'/api/books/{pid}/view/original/OEBPS/nope.xhtml').status_code == 404
    assert client.get(f'/api/books/{pid}/view/original/..%2F..%2Fmeta.json').status_code == 404
    assert client.get(f'/api/books/{pid}/view/v1/OEBPS/Text/c1.xhtml').status_code == 404      # 还没生成
    assert client.get(f'/api/books/{pid}/spine/evil').status_code == 404
    client.post(f'/api/books/{pid}/fix?mode=rebuild')
    wait(client, pid, done=('fixed', 'error'))
    sp = client.get(f'/api/books/{pid}/spine/v1').json()
    assert sp[0]['title'] == '封面' and client.get(f'/api/books/{pid}/view/v1/{sp[1]["path"]}').status_code == 200


def test_reader_open_view_delete(client):
    """独立阅读器：打开一本 EPUB 直接看，不建项目；同一本书只存一份；不是 EPUB 的拒绝。"""
    data = make_epub()
    r = client.post('/api/reader', files={'file': ('看看.epub', data, 'application/epub+zip')})
    assert r.status_code == 201
    rid = r.json()['id']
    assert client.get('/api/books').json() == []                         # 没有建项目
    assert [m['id'] for m in client.get('/api/reader').json()] == [rid]
    sp = client.get(f'/api/reader/{rid}/spine').json()
    assert [s['path'] for s in sp] == ['OEBPS/Text/c1.xhtml', 'OEBPS/Text/c2.xhtml']
    r = client.get(f'/api/reader/{rid}/view/OEBPS/Text/c1.xhtml')
    assert r.status_code == 200 and "script-src 'none'" in r.headers['content-security-policy']
    assert client.get(f'/api/reader/{rid}/view/..%2F..%2Freader/{rid}.json').status_code == 404
    again = client.post('/api/reader', files={'file': ('同一本.epub', data, 'application/epub+zip')}).json()
    assert again['id'] == rid and len(client.get('/api/reader').json()) == 1
    assert client.post('/api/reader', files={'file': ('a.txt', b'hello', 'text/plain')}).status_code == 400
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('a.txt', 'x')
    assert client.post('/api/reader', files={'file': ('a.zip', buf.getvalue(), 'application/zip')}).status_code == 400
    assert client.delete(f'/api/reader/{rid}').status_code == 204
    assert client.get(f'/api/reader/{rid}/spine').status_code == 404
    assert client.get('/api/reader/notanid/spine').status_code == 404


def _titles(data: bytes) -> tuple[str, str | None]:
    """输出书的 dc:title 与 NCX docTitle（没有 NCX 时为 None）。"""
    from epub_typesetter.book import NS, Book
    from epub_typesetter.nav import ncx_path
    book = Book.load(data)
    p = ncx_path(book)
    ncx = book.tree(p).getroot().findtext('ncx:docTitle/ncx:text', namespaces=NS) if p else None
    return book.opf.findtext('opf:metadata/dc:title', namespaces=NS), ncx


def test_edit_title(client):
    pid = client.post('/api/books', files={'file': ('测试书.epub', make_epub(), 'application/epub+zip')}).json()['id']
    wait(client, pid)
    r = client.put(f'/api/books/{pid}/title', json={'title': '  新的\n书名 '})
    assert r.status_code == 200 and r.json()['title'] == '新的 书名' and r.json()['custom_title'] == '新的 书名'
    assert client.put(f'/api/books/{pid}/title', json={'title': '长' * 201}).status_code == 400
    for mode in ('basic', 'rebuild'):
        assert client.post(f'/api/books/{pid}/fix?mode={mode}').status_code == 202
        d = wait(client, pid, done=('fixed', 'error'))
        assert d['meta']['status'] == 'fixed', d['meta']['message']
        assert d['versions'][0]['custom_title'] == '新的 书名'
        title, ncx = _titles(client.get(f'/api/books/{pid}/download').content)
        assert title == '新的 书名' and ncx in (None, '新的 书名'), (mode, title, ncx)
    # 填回原书名 = 恢复
    r = client.put(f'/api/books/{pid}/title', json={'title': '测试书'}).json()
    assert r['title'] == '测试书' and r['custom_title'] == '' and r['original_title'] == '测试书'
    assert client.put(f'/api/books/{pid}/title', json={'title': ''}).json()['title'] == '测试书'
