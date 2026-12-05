"""成组结构的识别与重建输出（guide/04 §4.7–4.13、4.19；structures.py、rebuild.py）。"""
import shutil

import pytest

from epub_typesetter import engine, epubcheck
from epub_typesetter.book import NS, Book
from epub_typesetter.pipeline import optimize
from epub_typesetter.rebuild import REMOVED_ROLES
from epub_typesetter.textcheck import compare_blocks
from epub_typesetter.xhtml import X

from conftest import JPEG, XHTML11, make_epub

EPUB_T = '{%s}type' % NS['epub']
PREFIX = '{%s}prefix' % NS['epub']
P = '<p>' + '正文叙述，' * 8 + '。</p>'          # 普通段落（让「正文主流」明确）


def rebuild(c1: str, c2: str = '<h1>第二章</h1>' + P, extra: dict | None = None):
    files = {'OEBPS/Text/c1.xhtml': XHTML11.format(title='第一章', body=c1),
             'OEBPS/Text/c2.xhtml': XHTML11.format(title='第二章', body=c2), 'OEBPS/Images/cover.jpg': JPEG}
    files.update(extra or {})
    src = make_epub(files)
    b = Book.load(src)
    rep = optimize(b)
    data = b.to_bytes()
    out = Book.load(data)
    bc = compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out)
    assert bc.ok, bc.missing
    assert engine.fix(Book.load(data)).changes == []          # 幂等
    if shutil.which('epubcheck'):
        assert epubcheck.blocking(epubcheck.run_bytes(data)) == 0
    return out, rep, data


def docs(book):
    """正文文档（不含导航文档）。"""
    return {p: book.tree(p).getroot() for p in book.content_docs() if 'nav' not in book.item_by_path(p).properties}


def find(book, pred):
    for path, root in docs(book).items():
        for el in root.iter():
            if isinstance(el.tag, str) and pred(el):
                return path, el
    return None, None


def css(book) -> str:
    return next(book.files[p].decode() for p in book.files if p.endswith('typesetter.css'))


def test_poem_one_line_per_paragraph():
    c1 = ('<h1>第一章</h1>' + P + '<p>口内念着几句言词，道是：</p>'
          '<p>　　　　世人都晓神仙好，惟有功名忘不了！</p>'
          '<p>　　　　古今将相在何方？荒冢一堆草没了。</p>' + P)
    out, rep, _ = rebuild(c1)
    path, box = find(out, lambda e: 'poem-quote' in (e.get('class') or ''))
    # 只有两句，前无诗题：按节选写 z3998:verse（04 4.7.1.2）
    assert box is not None and box.get(EPUB_T) == 'z3998:verse' and 'poem-center' in box.get('class')
    st = box.find(X + 'p')
    assert st.get('class') == 'stanza'
    lines = st.findall(X + 'span')
    assert [s.text for s in lines] == ['世人都晓神仙好，惟有功名忘不了！', '古今将相在何方？荒冢一堆草没了。']
    assert len(st.findall(X + 'br')) == 1 and st[-1].tag == X + 'span'          # 行间一个 br，节末不带
    assert out.tree(path).getroot().get(PREFIX, '').startswith('z3998:')
    assert 'tpl:poem' in css(out) and 'tpl:letter' not in css(out)               # 只追加用到的模板


def test_poem_marked_up_with_br_and_indent():
    c1 = ('<h1>第一章</h1>' + P + '<p class="kindle-poem">春眠不觉晓，<br/>　　处处闻啼鸟。<br/><br/>'
          '夜来风雨声，<br/>花落知多少。<br/><br/></p>' + P)
    out, rep, _ = rebuild(c1)
    _, box = find(out, lambda e: 'poem-quote' in (e.get('class') or ''))
    stanzas = box.findall(X + 'p')
    assert len(stanzas) == 2                                                    # 空行 = 节界
    first = stanzas[0].findall(X + 'span')
    assert first[1].get('class') == 'line indent-1' and first[1].text == '处处闻啼鸟。'
    assert 'poem-left' in box.get('class')                                      # 有缩进不能居中


def test_prose_is_not_poem():
    c1 = '<h1>第一章</h1>' + P + '<p>他不但被逼无奈，他还是理由正当、绝无敷衍的无奈。</p>' + P
    out, rep, _ = rebuild(c1)
    assert find(out, lambda e: 'stanza' in (e.get('class') or ''))[1] is None


def test_letter():
    c1 = ('<h1>第一章</h1>' + P + '<p>骝先吾兄左右：</p><p>兹有一事与兄商之。</p><p>专此敬颂</p><p>道安</p>'
          '<p style="text-align:right">弟斯年谨上</p><p>四月十八日</p>' + P)
    out, rep, _ = rebuild(c1)
    _, box = find(out, lambda e: e.tag == X + 'blockquote' and 'letter' in (e.get('class') or ''))
    parts = [(p.get('class'), p.get(EPUB_T), p.text) for p in box]
    assert parts == [('salutation', 'z3998:salutation', '骝先吾兄左右：'), (None, None, '兹有一事与兄商之。'),
                     (None, 'z3998:valediction', '专此敬颂'), ('closing', 'z3998:valediction', '道安'),
                     ('signature', 'z3998:sender z3998:signature', '弟斯年谨上'), ('date', None, '四月十八日')]
    assert ('书信', 'B') in rep.rebuild.structures


def test_narrative_colon_is_not_letter():
    c1 = '<h1>第一章</h1>' + P + '<p>他对弟弟说：</p><p>“走吧。”</p><p style="text-align:right">——完</p>' + P
    out, _, _ = rebuild(c1)
    assert find(out, lambda e: 'letter' in (e.get('class') or ''))[1] is None


def test_numbered_list_and_note_lookalike():
    c1 = ('<h1>第一章</h1>' + P + '<p>1.绝不要追高。</p><p>2.绝不要抄底。</p><p>3.始终保持一致。</p>' + P +
          '<p><a href="c2.xhtml">1.</a>杜周：酷吏。</p><p><a href="c2.xhtml">2.</a>大宛：国名。</p>'
          '<p><a href="c2.xhtml">3.</a>执金吾：官名。</p>')
    out, rep, _ = rebuild(c1)
    _, ol = find(out, lambda e: e.tag == X + 'ol')
    assert [li.text for li in ol] == ['绝不要追高。', '绝不要抄底。', '始终保持一致。'] and ol.get('start') is None
    assert len([e for r in docs(out).values() for e in r.iter(X + 'ol')]) == 1   # 序号在链接里的不转


def test_items_and_articles():
    c1 = ('<h1>第一章</h1>' + P + '<p>（一）依法登记的；</p><p>（二）经批准设立的。</p>'
          '<p>第一条 为了保护权益，制定本法。</p><p>第二条　本法适用于下列情形。</p>' + P)
    out, _, _ = rebuild(c1)
    _, item = find(out, lambda e: (e.get('class') or '').startswith('item'))
    assert item.get('class') == 'item hang-3'
    _, art = find(out, lambda e: e.get('class') == 'article')
    no = art.find(X + 'span')
    assert no.get('class') == 'article-no' and no.text == '第一条' and no.tail == '　为了保护权益，制定本法。'


def test_container_image_kept_with_multi_paragraph_caption():
    """回归：图与图注段落同在一个 div 里时，图曾被当成空行内元素丢掉。"""
    c1 = ('<h1>第一章</h1>' + P + '<div class="image" id="pic1"><img src="../Images/cover.jpg" alt=""/>'
          '<p class="caption">专宠的悲哀</p><p class="caption2">复原图（局部）</p></div>' + P)
    out, _, _ = rebuild(c1)
    _, fig = find(out, lambda e: e.tag == X + 'figure')
    assert fig is not None and fig.find(X + 'img') is not None
    cap = fig.find(X + 'figcaption')
    assert [p.text for p in cap.findall(X + 'p')] == ['专宠的悲哀', '复原图（局部）']


def test_list_of_illustrations_links_to_figure():
    loi = ('<h1>图版目次</h1><h2>插图目录</h2><p><a href="c2.xhtml#pic1">专宠的悲哀</a></p>'
           '<p><a href="c2.xhtml#pic2">杜若花谢</a></p><p><a href="c2.xhtml#nowhere">不存在的图</a></p>')
    c2 = ('<h1>第二章</h1>' + P + '<div id="pic1"><img src="../Images/cover.jpg" alt=""/><p>专宠的悲哀</p></div>' + P +
          '<div id="pic2"><img src="../Images/cover.jpg" alt=""/><p>杜若花谢</p></div>' + P)
    out, rep, _ = rebuild(loi, c2)
    path, nav = find(out, lambda e: e.tag == X + 'nav' and e.get(EPUB_T) == 'loi')
    assert path.endswith('loi.xhtml') and nav.get('id') == 'loi'
    links = [a.get('href') for a in nav.iter(X + 'a')]
    assert len(links) == 2 and all('#figure-' in h for h in links)
    target = links[0].split('#')[1]
    assert find(out, lambda e: e.tag == X + 'figure' and e.get('id') == target)[1] is not None
    assert any('不存在的图' in s['text'] for s in rep.rebuild.suggestions)
    nav_doc = next(i.path for i in out.manifest() if 'nav' in i.properties)
    assert 'epub:type="loi"' in out.files[nav_doc].decode()                    # landmarks 收录


def test_table_normalized_with_caption_and_note():
    c1 = ('<h1>第一章</h1>' + P + '<p>表 2-1　各季度销量</p>'
          '<table border="1"><tr><td>季度</td><td>销量</td><td>同比</td></tr>'
          '<tr><td>一季度</td><td>1,500</td><td>+5%</td></tr><tr><td>二季度</td><td>750</td><td>-2%</td></tr></table>'
          '<p>注：同比以上年同期为基数。</p>' + P)
    out, _, _ = rebuild(c1)
    _, t = find(out, lambda e: e.tag == X + 'table')
    assert t[0].tag == X + 'caption' and ''.join(t[0].itertext()) == '表 2-1　各季度销量'
    assert [th.text for th in t.find(X + 'thead').iter(X + 'th')] == ['季度', '销量', '同比']
    assert t.find(X + 'tr') is None and t.get('border') is None                 # 无裸 tr、无表现型属性
    assert [td.get('class') for td in t.find(X + 'tbody')[0]] == [None, 'num', 'num']
    _, note = find(out, lambda e: e.get('class') == 'table-note')
    assert note.text.startswith('注：')


def test_glossary_dl():
    c2 = ('<h1>术语表</h1><dl><dt>夔</dt><dd>传说中的一足神兽。</dd><dt>庶人</dt><dd>平民百姓的泛称。</dd></dl>')
    out, _, _ = rebuild('<h1>第一章</h1>' + P, c2)
    path, dl = find(out, lambda e: e.tag == X + 'dl')
    assert dl.get('class') == 'glossary'
    dt, dd = dl[0], dl[1]
    assert dt.get(EPUB_T) == 'glossterm' and dt.find(X + 'dfn').text == '夔'
    assert dd.get(EPUB_T) == 'glossdef' and dd.find(X + 'p').text == '传说中的一足神兽。'
    sec = out.tree(path).getroot().find(f'.//{X}section')
    assert sec.get(EPUB_T) == 'glossary' and sec.get('role') == 'doc-glossary' and path.endswith('glossary.xhtml')


def test_script_only_suggested():
    lines = ''.join(f'<p>{n}：台词第{i}句，内容。</p>' for i in range(12) for n in ('铁梅', '李奶奶'))
    out, rep, _ = rebuild('<h1>第一幕</h1>' + lines)
    assert any(s['kind'] == 'script' for s in rep.rebuild.suggestions)
    assert find(out, lambda e: 'persona' in (e.get('class') or ''))[1] is None


# ---------- 规则 ----------

def fixed(body: str):
    b = Book.load(make_epub({'OEBPS/Text/c1.xhtml': XHTML11.format(title='一', body=body)}))
    rep = engine.fix(b)
    return Book.load(b.to_bytes()), rep


def test_rule_poem_structure_and_semantics():
    body = ('<h1>一</h1><div class="poem poem-center"><p class="stanza" epub:type="z3998:poem">'
            '<span class="line">　　床前明月光，</span><br/><span class="line">疑是地上霜。</span><br/></p></div>')
    body = body.replace('<div', '<div xmlns:epub="http://www.idpf.org/2007/ops"', 1)
    b, rep = fixed(body)
    root = b.tree('OEBPS/Text/c1.xhtml').getroot()
    box = root.find(f'.//{X}div')
    st = box.find(X + 'p')
    assert box.get(EPUB_T) == 'z3998:poem' and st.get(EPUB_T) is None
    assert 'poem-left' in box.get('class')                                     # 居中诗出现缩进 → 居左
    assert st[0].get('class') == 'line indent-1' and st[0].text == '床前明月光，'
    assert st[-1].tag == X + 'span'
    assert root.get(PREFIX, '').startswith('z3998:')
    assert not {'SEM-034', 'SEM-035'} & {i.rule_id for i in rep.after}


def test_rule_table_bare_rows():
    b, rep = fixed('<h1>一</h1><table><thead><tr><td>甲</td></tr></thead><tr><td>1</td></tr></table>')
    t = b.tree('OEBPS/Text/c1.xhtml').getroot().find(f'.//{X}table')
    assert t.find(X + 'tr') is None and t.find(f'{X}tbody/{X}tr') is not None
    assert t.find(f'{X}thead//{X}th') is not None


def test_rule_alt_text_cleanup():
    b, rep = fixed('<h1>一</h1><figure><img src="../Images/cover.jpg" alt="图片：山\u00a0水"/>'
                   '<figcaption>图 1</figcaption></figure>')
    img = b.tree('OEBPS/Text/c1.xhtml').getroot().find(f'.//{X}img')
    assert img.get('alt') == '山水'
    assert any(i.rule_id == 'A11Y-015' and i.severity == 'info' for i in rep.after)   # 缺句末标点只提示


# ---------- 确认板与用户决定 ----------

from epub_typesetter import board  # noqa: E402


def rebuild_with(c1: str, decide, c2: str = '<h1>第二章</h1>' + P):
    """先按默认重建拿到确认板，decide(board) 返回决定，再按决定重建。"""
    files = {'OEBPS/Text/c1.xhtml': XHTML11.format(title='第一章', body=c1),
             'OEBPS/Text/c2.xhtml': XHTML11.format(title='第二章', body=c2), 'OEBPS/Images/cover.jpg': JPEG}
    src = make_epub(files)
    b = Book.load(src)
    rep = optimize(b)
    bd = board.build(rep.analysis, rep.rebuild.head_kind)
    dec = board.clean(decide(bd))
    b = Book.load(src)
    rep = optimize(b, decisions=dec)
    data = b.to_bytes()
    out = Book.load(data)
    bc = compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out)
    assert bc.ok, bc.missing
    if shutil.which('epubcheck'):
        assert epubcheck.blocking(epubcheck.run_bytes(data)) == 0
    return out, rep, board.build(rep.analysis, rep.rebuild.head_kind, dec)


def test_board_cluster_reassign():
    c1 = ('<h1>第一章</h1>' + P * 3 + '<p class="yin">引文第一段，内容。</p><p class="yin">引文第二段，内容。</p>'
          '<p class="yin">引文第三段，内容。</p>' + P + '<p class="ad">扫码关注</p><p class="ad">扫码领书</p>'
          '<p class="ad">扫码进群</p>' + '<p class="sub">一个小标题</p>' * 1 + P)

    def decide(bd):
        key = lambda cls: next(c['key'] for c in bd['clusters'] if f'|{cls}|' in c['key'])
        assert any(c['body'] for c in bd['clusters'])
        return {'clusters': {key('yin'): 'quote', key('ad'): 'junk', key('sub'): 'section'}}
    out, rep, bd = rebuild_with(c1, decide)
    _, bq = find(out, lambda e: e.tag == X + 'blockquote')
    assert bq is not None and len(bq) == 3
    assert find(out, lambda e: e.text and '扫码' in e.text)[1] is None
    assert ('junk', '扫码关注') in rep.rebuild.removed
    _, h = find(out, lambda e: e.get('class') == 'section-title')
    assert h is not None and h.text == '一个小标题' and h.tag == X + 'h3'


def test_board_reject_structure_and_accept_suggestions():
    lines = ''.join(f'<p>{n}：台词第{i}句，内容。</p>' for i in range(12) for n in ('铁梅', '李奶奶'))
    c1 = ('<h1>第一章</h1>' + P + '<p>1.第一。</p><p>2.第二。</p><p>3.第三。</p>' + P +
          '<p>他不想再说，只是低头，</p><p>未卜三生愿，频添一段愁。</p><p>闷来时敛额，行去几回眸。</p>' + P)
    c2 = '<h1>第一幕</h1>' + lines + '<p>（幕落）</p>'

    def decide(bd):
        ol = next(k for k in bd['structures'] if k['kind'] == 'ol')
        poem = next(s for s in bd['suggestions'] if s['kind'] == 's-poem')
        script = next(s for s in bd['suggestions'] if s['kind'] == 's-script')
        assert poem['actionable'] and not poem['applied']
        return {'kinds': {'ol': False}, 'items': {poem['key']: True, script['key']: True}}
    out, rep, bd = rebuild_with(c1, decide, c2)
    assert find(out, lambda e: e.tag == X + 'ol')[1] is None
    _, p1 = find(out, lambda e: e.tag == X + 'p' and (e.text or '').startswith('1.'))
    assert p1 is not None                                                   # 拒绝后原样保留序号文字
    assert find(out, lambda e: 'stanza' in (e.get('class') or ''))[1] is not None
    path, d = find(out, lambda e: 'dialogue-run' in (e.get('class') or ''))
    sp = d.find(X + 'span')
    assert sp.get('class') == 'persona' and sp.text == '铁梅' and sp.tail.startswith('：台词')
    assert 'z3998:drama' in out.tree(path).getroot().find(f'.//{X}section').get(EPUB_T)
    assert find(out, lambda e: e.get('class') == 'stage')[1].text == '（幕落）'
    assert 'min-width:3em' in css(out) and '{N' not in css(out)            # {N} 代入最长角色名字数（李奶奶）
    assert next(s for s in bd['suggestions'] if s['kind'] == 's-poem')['applied']
    ol = next(k for k in bd['structures'] if k['kind'] == 'ol')
    assert ol['items'][0]['accepted'] is False and ol['items'][0]['lines']    # 被拒绝的仍显示样例


def test_board_glossary_lines_and_tfoot():
    terms = ''.join(f'<p>术语{i}：这是第{i}个术语的释义。</p>' for i in range(6))
    c2 = '<h1>术语表</h1>' + terms
    c1 = ('<h1>第一章</h1>' + P + '<table><tr><th>项</th><th>数</th></tr><tr><td>甲</td><td>1</td></tr>'
          '<tr><td>合计</td><td>1</td></tr></table>' + P)

    def decide(bd):
        return {'kinds': {'s-glossary': True, 's-table': True}}
    out, rep, _ = rebuild_with(c1, decide, c2)
    _, dl = find(out, lambda e: e.tag == X + 'dl')
    assert dl.get('class') == 'glossary' and dl[0].find(X + 'dfn').text == '术语0'
    assert dl[1].find(X + 'p').text == '这是第0个术语的释义。'
    _, foot = find(out, lambda e: e.tag == X + 'tfoot')
    assert foot is not None and foot[0][0].tag == X + 'th' and foot[0][0].get('scope') == 'row'


def test_decisions_clean_rejects_garbage():
    d = board.clean({'clusters': {'a': 'quote', 'b': 'evil'}, 'kinds': {'poem': 'yes'}, 'items': {'x': False},
                     'extra': 1})
    assert d == {'version': 1, 'clusters': {'a': 'quote'}, 'kinds': {}, 'items': {'x': False}, 'heads': {}, 'matter': {},
                 'alts': {}, 'titles': {}, 'drop': {}}
    d = board.clean({'heads': {'k': 'section', 'j': 'h7'}, 'matter': {'k': 'afterword', 'j': 'evil'}})
    assert d['heads'] == {'k': 'section'} and d['matter'] == {'k': 'afterword'}


def test_board_heads_and_matter():
    c1 = '<h1>第一章</h1>' + P + '<h2>不是标题的短句</h2>' + P
    c2 = '<h1>写在后面</h1>' + P

    def decide(bd):
        k = {h['text']: h['key'] for h in bd['heads']}
        assert bd['heads'][0]['kind'] == 'chapter'
        return {'heads': {k['不是标题的短句']: 'para'}, 'matter': {k['写在后面']: 'afterword'}}
    out, rep, bd = rebuild_with(c1, decide, c2)
    _, p = find(out, lambda e: e.text == '不是标题的短句')
    assert p.tag == X + 'p'
    path, sec = find(out, lambda e: e.tag == X + 'section' and e.get(EPUB_T) == 'afterword')
    assert sec is not None and sec.get('role') == 'doc-afterword' and path.endswith('afterword.xhtml')


# ---------- 注释配对：注号与注文互相链接（04 4.12.5） ----------

def test_mutual_link_notes_bare_digits_and_shared_labels():
    body = ('<h1>第一章</h1>' + P +
            '<p>正文甲<a id="z1" href="c2.xhtml#bz1">1</a>继续，正文乙<a id="z2" href="c2.xhtml#bz2">2</a>结束。</p>' + P)
    notes = ('<h1>第二章</h1>' + P + '<p><b>第一章　注释</b></p>'
             '<p class="zhu"><a id="bz1" href="c1.xhtml#z1">[1]</a><a id="bz2" href="c1.xhtml#z2">[2]</a>《某书》，某社出版。</p>')
    out, rep, _ = rebuild(body, notes)
    assert rep.rebuild.notes == 1                                   # 两个注号共用一条注文
    _, li = find(out, lambda e: e.tag == X + 'li' and e.get('id') == 'note-1')
    assert ''.join(li.itertext()).startswith('《某书》')               # 开头的「[1][2]」都去掉
    refs = [a for r in docs(out).values() for a in r.iter(X + 'a') if a.get('class') == 'noteref']
    assert [a.get('id') for a in refs] == ['noteref-1', 'noteref-1-2']
    assert ('note-head', '第一章　注释') in rep.rebuild.removed


def test_backlink_direction_does_not_make_body_a_note():
    """注文的回链指着正文段落：正文段落中间有注号，不能反过来被当成注文（红楼梦的写法）。"""
    body = ('<h1>第一章</h1>' + P + '<p>正文<a id="ref1" href="c1.xhtml#back1"><sup>①</sup></a>继续写。</p>' + P +
            '<p><a id="back1" href="c1.xhtml#ref1">①</a>这是校记。</p>')
    out, rep, _ = rebuild(body)
    assert rep.rebuild.notes == 1
    _, p = find(out, lambda e: e.tag == X + 'p' and '继续写' in ''.join(e.itertext()))
    assert p is not None and p.find(f'.//{X}a').get('class') == 'noteref'


def test_backlink_target_starting_with_same_digit_is_not_a_note():
    """回归：正文段落以「7月9日」开头、段中注号是「7」，不能因为字面相同被当成注文开头。"""
    body = ('<h1>第一章</h1>' + P + '<p>7月9日，正文写到这里<a id="z7" href="c2.xhtml#bz7">7</a>继续。</p>' + P)
    notes = '<h1>第二章</h1>' + P + '<p><a id="bz7" href="c1.xhtml#z7">[7]</a>《某书》。</p>'
    out, rep, _ = rebuild(body, notes)
    assert rep.rebuild.notes == 1
    _, p = find(out, lambda e: e.tag == X + 'p' and '正文写到这里' in ''.join(e.itertext()))
    assert p is not None and p.find(f'.//{X}a').get('class') == 'noteref'


def test_original_cover_page_not_duplicated():
    """原书自带的封面页（SVG 包着封面图）删去，只留重建生成的标准封面页。"""
    cov = ('<div><svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 60 80">'
           '<image width="60" height="80" xlink:href="../Images/cover.jpg"/></svg></div>')
    out, rep, _ = rebuild(cov + '<h1>第一章</h1>' + P)
    covers = [p for p, r in docs(out).items() for e in r.iter() if isinstance(e.tag, str)
              and 'cover.jpg' in (e.get('src') or e.get('{http://www.w3.org/1999/xlink}href') or '')]
    assert len(covers) == 1 and covers[0].endswith('cover.xhtml')
    assert any(r == 'cover' for r, _ in rep.rebuild.removed)


# ---------- 广告：整页可保留、零散行只建议 ----------

AD = '<h1>第二章</h1>' + P + '<p>读累了记得休息一会哦~</p><p>公众号：某某书屋</p><p>电子书搜索下载</p><p>书单分享</p>'


def test_ad_page_deleted_by_default_and_keepable():
    files = {'OEBPS/Text/c2.xhtml': XHTML11.format(title='广告', body='<p>读累了记得休息一会哦~</p><p>公众号：某某书屋</p>'
                                                                  '<p>电子书搜索下载</p><p>书单分享</p>')}
    out, rep, _ = rebuild('<h1>第一章</h1>' + P, files['OEBPS/Text/c2.xhtml'][files['OEBPS/Text/c2.xhtml'].index('<p>'):
                                                                             files['OEBPS/Text/c2.xhtml'].index('</body>')])
    assert ('junk', '公众号：某某书屋') in rep.rebuild.removed

    def keep(bd):
        k = next(k for k in bd['structures'] if k['kind'] == 'junk')
        assert k['label'] == '广告页（删除）'
        return {'items': {k['items'][0]['key']: False}}
    out, rep, bd = rebuild_with('<h1>第一章</h1>' + P, keep, '<p>读累了记得休息一会哦~</p><p>公众号：某某书屋</p>'
                                                         '<p>电子书搜索下载</p><p>书单分享</p>')
    assert find(out, lambda e: e.text == '公众号：某某书屋')[1] is not None
    assert not any(r == 'junk' for r, _ in rep.rebuild.removed)


def test_stray_ad_line_only_suggested():
    c1 = '<h1>第一章</h1>' + P * 6 + '<p>更多好书请关注公众号某某书屋</p>' + P * 6 + '<p>他说：“扫码关注吧。”</p>' + P * 6
    out, rep, _ = rebuild(c1)
    ads = [s for s in rep.analysis.suggestions if s['kind'] == 'ad']
    assert len(ads) == 1 and '更多好书' in ads[0]['text']                      # 带引号的对话不算
    assert find(out, lambda e: e.text == '更多好书请关注公众号某某书屋')[1] is not None   # 默认不删

    def accept(bd):
        return {'items': {next(s['key'] for s in bd['suggestions'] if s['kind'] == 's-ad'): True}}
    out, rep, _ = rebuild_with(c1, accept)
    assert find(out, lambda e: e.text == '更多好书请关注公众号某某书屋')[1] is None
    assert ('junk', '更多好书请关注公众号某某书屋') in rep.rebuild.removed


# ---------- 确认板：改标题文字、删章节 ----------

def nav_labels(book) -> list[str]:
    nav = next(p for p in book.content_docs() if 'nav' in book.item_by_path(p).properties)
    toc = next(n for n in book.tree(nav).getroot().iter(X + 'nav') if n.get(EPUB_T) == 'toc')
    return [''.join(a.itertext()) for a in toc.iter(X + 'a')]


def test_board_retitle_heading():
    c1 = '<h1>第一章　旧名</h1>' + P + '<h2>一个小节</h2>' + P

    def decide(bd):
        h = next(h for h in bd['heads'] if h['text'] == '第一章　旧名')
        assert h['full'] == '第一章　旧名' and h['dropped'] == ''
        sub = next(x['key'] for x in bd['heads'] if x['text'] == '一个小节')
        return {'titles': {h['key']: '第一章　新的名字', sub: '改过的小节'}}
    out, rep, bd = rebuild_with(c1, decide)
    path, h = find(out, lambda e: e.get('class') == 'chapter-title' and '新的名字' in ''.join(e.itertext()))
    assert h is not None and ''.join(h.itertext()) == '第一章　新的名字'
    assert out.tree(path).getroot().find(f'{X}head/{X}title').text == '第一章　新的名字'
    assert find(out, lambda e: '旧名' in (e.text or ''))[1] is None
    assert find(out, lambda e: e.get('class') == 'section-title')[1].text == '改过的小节'
    assert nav_labels(out)[:2] == ['第一章　新的名字', '改过的小节']
    assert next(h for h in bd['heads'] if h['text'] == '第一章　旧名')['decided_title'] == '第一章　新的名字'


def test_board_retitle_keeps_anchor_in_heading():
    """标题里的锚点（别处链接的目标）改名后仍在，链接不断。"""
    body = '<h1><a id="mark"></a>第一章　旧名</h1>' + P
    back = '<h1>第二章</h1>' + P + '<p>回到<a href="c1.xhtml#mark">第一章</a>。</p>'

    def decide(bd):
        return {'titles': {bd['heads'][0]['key']: '第一章　新名'}}
    out, rep, _ = rebuild_with(body, decide, back)
    path, h = find(out, lambda e: e.get('class') == 'chapter-title' and '新名' in ''.join(e.itertext()))
    assert ''.join(h.itertext()) == '第一章　新名'
    ids = {e.get('id') for e in h.iter() if e.get('id')}
    _, p = find(out, lambda e: e.tag == X + 'p' and '回到' in ''.join(e.itertext()))
    href = p.find(X + 'a').get('href')
    assert href.endswith('#mark') and 'mark' in ids and path.endswith(href.split('#')[0])


def test_board_drop_chapter_keeps_notes_cited_elsewhere():
    """删第二章：正文、小节都删，指向它的链接只留文字；第一章引用的注文虽在第二章里，仍搬到书末尾注。"""
    body = '<h1>第一章</h1>' + P + '<p>见<a href="c2.xhtml#t2">下一章</a>，正文甲<a id="z1" href="c2.xhtml#bz1">1</a>结束。</p>'
    gone = ('<h1 id="t2">第二章</h1><p>第二章独有的文字，要删掉的。</p><h2>第二章的小节</h2>' + P +
            '<p><b>第一章　注释</b></p><p><a id="bz1" href="c1.xhtml#z1">[1]</a>《某书》，某社出版。</p>')

    def decide(bd):
        return {'drop': {next(h['key'] for h in bd['heads'] if h['text'] == '第二章'): True}}
    out, rep, bd = rebuild_with(body, decide, gone)
    assert find(out, lambda e: '第二章独有' in (e.text or ''))[1] is None
    assert not any('第二章' in t for t in nav_labels(out))
    assert ('dropped', '第二章独有的文字，要删掉的。') in rep.rebuild.removed
    assert rep.rebuild.notes == 1
    _, li = find(out, lambda e: e.tag == X + 'li' and e.get('id') == 'note-1')
    assert ''.join(li.itertext()).startswith('《某书》')
    _, p = find(out, lambda e: e.tag == X + 'p' and '下一章' in ''.join(e.itertext()))
    assert not any(a.get('href') and 'noteref' not in (a.get('class') or '') for a in p.iter(X + 'a'))
    heads = {h['text']: h for h in bd['heads']}
    assert heads['第二章']['dropped'] == 'self' and heads['第二章']['drop_blocks'] >= 3
    assert heads['第二章的小节']['dropped'] == 'parent'


def test_board_drop_section_only():
    c1 = '<h1>第一章</h1>' + P + '<h2>第一节</h2><p>第一节的文字。</p><h2>第二节</h2><p>第二节的文字。</p>'

    def decide(bd):
        return {'drop': {next(h['key'] for h in bd['heads'] if h['text'] == '第一节'): True}}
    out, rep, bd = rebuild_with(c1, decide)
    assert find(out, lambda e: e.text == '第一节的文字。')[1] is None
    assert find(out, lambda e: e.text == '第二节的文字。')[1] is not None
    assert nav_labels(out)[:2] == ['第一章', '第二节']


def test_decisions_clean_titles_and_drop():
    d = board.clean({'titles': {'k': '  第一章​　新名\n ', 'e': '   ', 'n': 3}, 'drop': {'k': True, 'j': 'yes'}})
    assert d['titles'] == {'k': '第一章　新名'} and d['drop'] == {'k': True}


def test_footnote_separator_hr_dropped_with_notes():
    """章末注释前的分隔线：注释搬到书末后删去；别处的分隔线保留。"""
    c1 = ('<h1>第一章</h1>' + P + '<p>正文<a id="r1" href="#n1">(1)</a>。</p>' + P + '<hr/>' + P +
          '<hr/><p id="n1"><a href="#r1">(1)</a>　注文。</p>')
    out, rep, _ = rebuild(c1)
    hrs = [e for r in docs(out).values() for e in r.iter(X + 'hr')]
    assert len(hrs) == 1 and rep.rebuild.notes == 1
    assert any(r == 'note-sep' for r, _ in rep.rebuild.removed)


# ---------- 题记、献辞（04 §4.6.2、4.6.3、4.6.5）----------
from conftest import OPF2  # noqa: E402

EPI = ('<p>事莫明于有效，论莫定于有证。</p><p>——王充《论衡》</p>'
       '<p>社会进程本是整体，密不可分。所谓经济，不过是研究者从这洪流中人工提炼出的部分事实。</p>'
       '<p>——约瑟夫·熊彼特《经济发展理论》</p>')


def front_book(options: dict | None = None):
    opf = OPF2.replace('<item id="c1"', '<item id="f1" href="Text/f1.xhtml" media-type="application/xhtml+xml"/>'
                       '<item id="f2" href="Text/f2.xhtml" media-type="application/xhtml+xml"/>'
                       '<item id="f3" href="Text/f3.xhtml" media-type="application/xhtml+xml"/><item id="c1"')
    opf = opf.replace('<spine toc="ncx">', '<spine toc="ncx"><itemref idref="f1"/><itemref idref="f2"/><itemref idref="f3"/>')
    files = {'OEBPS/content.opf': opf,
             'OEBPS/Text/f1.xhtml': XHTML11.format(title='版权', body='<p>图书在版编目（CIP）数据</p><p>ISBN 978-7-0000-0000-0</p>'),
             'OEBPS/Text/f2.xhtml': XHTML11.format(title='献辞', body='<p>献给我的父亲母亲</p>'),
             'OEBPS/Text/f3.xhtml': XHTML11.format(title='题记', body=EPI),
             'OEBPS/Text/c1.xhtml': XHTML11.format(title='第一章', body='<h1>第一章</h1>' + P * 3),
             'OEBPS/Text/c2.xhtml': XHTML11.format(title='第二章', body='<h1>第二章</h1>' + P)}
    b = Book.load(make_epub(files))
    rep = optimize(b, options=options)
    data = b.to_bytes()
    out = Book.load(data)
    bc = compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out)
    assert bc.ok, bc.missing
    if shutil.which('epubcheck'):
        assert epubcheck.blocking(epubcheck.run_bytes(data)) == 0
    return out


def test_headless_front_pages_split_with_semantics():
    out = front_book()
    _, ded = find(out, lambda e: e.get(EPUB_T) == 'dedication')
    assert ded is not None and 'no-head' in ded.get('class') and ded.get('role') == 'doc-dedication'
    assert ''.join(ded.itertext()).strip() == '献给我的父亲母亲'
    epath, epi = find(out, lambda e: 'epigraph-page' in (e.get('class') or ''))
    assert epi is not None and dpath_differs(out, ded, epath)
    quotes = epi.findall(X + 'blockquote')
    assert len(quotes) == 2
    assert all(q[-1].get('class') == 'attribution' for q in quotes)
    _, cp = find(out, lambda e: e.get(EPUB_T) == 'copyright-page')
    assert cp is not None and 'ISBN' in ''.join(cp.itertext())
    c = css(out)
    assert 'p.attribution' in c and 'section.dedication' in c and 'section.no-head' in c


def dpath_differs(book, el, path) -> bool:
    """el 与 path 不在同一个文件里（各自单独成页）。"""
    return el.getroottree().getroot() is not book.tree(path).getroot()


def test_epigraph_after_chapter_heading():
    c1 = '<h1>第一章</h1><p>天下大势，分久必合。</p><p>——《三国演义》</p>' + P * 3
    out, _, _ = rebuild(c1)
    _, q = find(out, lambda e: e.tag == X + 'blockquote' and e.get(EPUB_T) == 'epigraph')
    assert q is not None and q.get('class') == 'epigraph' and q.get('role') == 'doc-epigraph'
    assert q[-1].get('class') == 'attribution'


def test_epigraph_feature_off_keeps_plain_paragraphs():
    out = front_book({'features': {'epigraph': False}})
    assert find(out, lambda e: e.get(EPUB_T) in ('dedication', 'epigraph'))[1] is None
    assert find(out, lambda e: e.tag == X + 'p' and e.text == '——王充《论衡》')[1] is not None


def test_centered_dedicatee_not_part_of_epigraph():
    """献辞页：居中的受献人一行不并进题记。"""
    c1 = ('<h1>献给</h1><p style="text-align:center">安娜</p><p>一粒麦子落在地里如若不死，仍旧是一粒。</p>'
          '<p>——《约翰福音》</p>' + P)
    out, _, _ = rebuild(c1)
    _, q = find(out, lambda e: e.tag == X + 'blockquote' and e.get(EPUB_T) == 'epigraph')
    assert q is not None and '安娜' not in ''.join(q.itertext())


L = ['世人都晓神仙好，惟有功名忘不了！', '古今将相在何方？荒冢一堆草没了。',
     '世人都晓神仙好，只有金银忘不了！', '终朝只恨聚无多，及到多时眼闭了。',
     '世人都晓神仙好，只有娇妻忘不了！', '君生日日说恩情，君死又随人去了。',
     '世人都晓神仙好，只有儿孙忘不了！', '痴心父母古来多，孝顺儿孙谁见了？']


def _song(extra: set) -> str:
    """一行一段的诗，各行缩进 4 个全角空格；extra 里的行多缩 2 个（相对缩进 1 级）。"""
    return ('<h1>第一章</h1>' + P + '<p>口内念着几句言词，道是：</p>'
            + ''.join(f'<p>{"　" * (6 if k in extra else 4)}{t}</p>' for k, t in enumerate(L)) + P)


def test_lone_indented_verse_line_is_a_typo():
    """八行诗里只有一行比别行多缩一级：当作原书的排版失误去掉（04 4.7.2.12）。"""
    out, rep, _ = rebuild(_song({3}))
    _, box = find(out, lambda e: 'poem-quote' in (e.get('class') or ''))
    lines = box.find(X + 'p').findall(X + 'span')
    assert [s.text for s in lines] == L
    assert all(s.get('class') == 'line' for s in lines)          # 没有一行带 indent-N


def test_alternating_verse_indent_is_kept():
    """两行及以上缩进是格式（交替缩进），照留（04 4.7.2.12）。"""
    out, rep, _ = rebuild(_song({1, 3}))
    _, box = find(out, lambda e: 'poem-quote' in (e.get('class') or ''))
    lines = box.find(X + 'p').findall(X + 'span')
    assert [s.get('class') for s in lines] == ['line', 'line indent-1', 'line', 'line indent-1',
                                              'line', 'line', 'line', 'line']
