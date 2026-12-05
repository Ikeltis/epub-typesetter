import re
import shutil

import pytest

from epub_typesetter import engine, epubcheck
from epub_typesetter.book import NS, Book
from epub_typesetter.pipeline import optimize
from epub_typesetter.rebuild import REMOVED_ROLES
from epub_typesetter.semantic import analyze
from epub_typesetter.textcheck import compare_blocks
from epub_typesetter.xhtml import X

from conftest import JPEG, OPF2, XHTML11, make_epub

EPUB_T = '{%s}type' % NS['epub']

# 仿 Kindle 转换书：标题靠 <font size> 区分层级，目录项指向空锚点，注释是 [n] 链接
BODY = '''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>t</title></head><body>
<span id="toc0"/><p align="center"><font size="7">目录</font></p>
<blockquote><a href="c1.xhtml#a1">第1章 开始</a></blockquote>
<blockquote><a href="c1.xhtml#a2">一节</a></blockquote>
<span id="a1"/><p align="center"><font size="7"><font color="#0468BB">第1章 开始</font></font></p>
<p width="2em">第一段正文<sup><span id="r1"/><small><a href="c1.xhtml#n1">[1]</a></small></sup>。</p>
<p><img src="../Images/cover.jpg" width="420" height="255"/></p>
<p align="center"><font size="1">图1—1 示意图</font></p>
<blockquote>资料来源：某数据库。</blockquote>
<p>●要点一。</p>
<p>●要点二。</p>
<span id="a2"/><p><font size="6">一节</font></p>
<p>第二段正文。</p>
<p align="left"><font size="1"><b>注释</b></font></p>
<span id="n1"/><p><a href="c1.xhtml#r1"><font size="1">[1]</font></a> <font size="1">这是注释内容。</font></p>
<span id="a3"/><p align="center"><font size="7">第2章 继续</font></p>
<p>第三段正文。</p>
</body></html>'''

AD = '''<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>ad</title></head><body>
<p>读累了记得休息一会哦~</p><p>公众号：某某书屋</p><p>网站：https://example.com</p></body></html>'''

NCX = '''<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
<head><meta name="dtb:uid" content="urn:uuid:12345678-1234-1234-1234-123456789abc"/></head>
<docTitle><text>测试书</text></docTitle><navMap>
<navPoint id="p0" playOrder="1"><navLabel><text>目录</text></navLabel><content src="Text/c1.xhtml#toc0"/></navPoint>
<navPoint id="p1" playOrder="2"><navLabel><text>第1章 开始</text></navLabel><content src="Text/c1.xhtml#a1"/></navPoint>
<navPoint id="p2" playOrder="3"><navLabel><text>一节</text></navLabel><content src="Text/c1.xhtml#a2"/></navPoint>
<navPoint id="p3" playOrder="4"><navLabel><text>第2章 继续</text></navLabel><content src="Text/c1.xhtml#a3"/></navPoint>
</navMap></ncx>'''


def kindle_like() -> bytes:
    return make_epub({'OEBPS/toc.ncx': NCX, 'OEBPS/Text/c1.xhtml': BODY,
                      'OEBPS/Text/c2.xhtml': AD, 'OEBPS/Images/cover.jpg': JPEG})


def test_analysis_roles():
    b = Book.load(kindle_like())
    engine.fix(b)
    an = analyze(b)
    roles = {blk.text[:6]: (blk.role, blk.level) for blk in an.blocks}
    assert roles['第1章 开始'] == ('heading', 1)
    assert roles['一节'] == ('heading', 2)
    assert roles['第2章 继续'] == ('heading', 1)
    assert roles['目录'][0] == 'toc'
    assert roles['图1—1 示'][0] == 'caption'
    assert roles['资料来源：某'][0] == 'source'
    assert roles['●要点一。'][0] == 'bullet'
    assert roles['注释'][0] == 'note-head'
    assert roles['[1] 这是'][0] == 'note'
    assert roles['公众号：某某'][0] == 'junk'


def test_rebuild_structure_and_text_kept():
    b = Book.load(kindle_like())
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    spine = [i.path for i in out.spine_items()]
    assert spine == ['OEBPS/Text/cover.xhtml', 'OEBPS/Text/chapter01.xhtml', 'OEBPS/Text/chapter02.xhtml',
                     'OEBPS/Text/endnotes.xhtml']
    ch1 = out.tree('OEBPS/Text/chapter01.xhtml').getroot()
    sec = ch1.find(f'.//{X}section')
    assert sec.get(EPUB_T) == 'chapter' and sec.get('id') == 'chapter01'
    # 04 §4.3：h1 只给书名页；章 h2.chapter-title，节 h3.section-title
    assert [(h.tag[-2:], h.get('class'), h.text) for h in ch1.iter(X + 'h1', X + 'h2', X + 'h3')] == \
        [('h2', 'chapter-title', '第1章\u3000开始'), ('h3', 'section-title', '一节')]   # 章号章名间统一全角空格
    fig = ch1.find(f'.//{X}figure')
    assert fig.find(f'{X}figcaption').text == '图1—1 示意图'
    # 04 4.11.2.5：缺 alt 不复制图注（读屏会念两遍），写 alt="" 待补描述
    assert fig.find(f'{X}img').get('alt') == '' and fig.find(f'{X}img').get('width') is None
    assert ch1.find(f".//{X}p[@class='source']") is not None
    assert [li.text for li in ch1.iter(X + 'li')] == ['要点一。', '要点二。']
    # 注释：同 Standard Ebooks，书末尾注文件 + 不包 sup 的注号 + 注文末尾 ↩ 回链
    ref = ch1.find(f".//{X}a[@class='noteref']")
    assert ref.get(EPUB_T) == 'noteref' and ref.get('href') == 'endnotes.xhtml#note-1' and ref.text == '1'
    assert ref.find(f'{X}sup') is None and ref.getparent().tag != X + 'small'
    en = out.tree('OEBPS/Text/endnotes.xhtml').getroot()
    assert en.find(f'.//{X}section').get(EPUB_T) == 'endnotes'
    assert en.find(f'.//{X}h2').get('class') == 'chapter-title' and en.find(f'.//{X}h1') is None
    li = en.find(f".//{X}li[@id='note-1']")
    assert ''.join(li.itertext()).strip().startswith('这是注释内容。')
    back = li.find(f".//{X}a[@class='backlink']")
    assert back.get('href') == 'chapter01.xhtml#noteref-1' and back.get(EPUB_T) == 'backlink' and back.text == '↩'
    assert spine[-1] == 'OEBPS/Text/endnotes.xhtml'
    # 注号前后不留源码换行造成的空格
    assert '正文1。' in ''.join(ch1.find(f'.//{X}p').itertext()).replace('\n', '')
    assert ch1.find(f'.//{X}font') is None and not any(e.get('style') for e in ch1.iter() if isinstance(e.tag, str))
    # 广告页、目录页、「注释」小标题被删，其余内容一字不少
    assert {r for r, _ in rep.rebuild.removed} == {'toc', 'junk', 'note-head'}
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    # nav 由新标题生成
    nav = next(i for i in out.manifest() if 'nav' in i.properties)
    labels = [a.text for a in out.tree(nav.path).getroot().iter(X + 'a')]
    assert labels[:4] == ['第1章\u3000开始', '一节', '第2章\u3000继续', '注释']
    assert engine.fix(out).changes == []


@pytest.mark.skipif(not shutil.which('epubcheck'), reason='需要 epubcheck')
def test_rebuild_epubcheck_clean():
    b = Book.load(kindle_like())
    optimize(b)
    msgs = epubcheck.run_bytes(b.to_bytes())
    assert epubcheck.blocking(msgs) == 0, [(m.id, m.message) for m in msgs if m.severity in ('ERROR', 'FATAL')]


def test_vertical_book_stays_vertical():
    css = 'body { writing-mode: vertical-rl; -webkit-writing-mode: vertical-rl; }'
    opf = make_epub.__globals__['OPF2'].replace(
        '<item id="cover-img"', '<item id="css" href="Styles/s.css" media-type="text/css"/>\n<item id="cover-img"')
    b = Book.load(make_epub({'OEBPS/content.opf': opf, 'OEBPS/Styles/s.css': css}))
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    assert rep.analysis.vertical
    sheet = next(out.files[p] for p in out.files if p.endswith('typesetter.css'))
    assert b'writing-mode:vertical-rl' in sheet.replace(b' ', b'')


def test_semantic_inline_styles_and_glyph_images_kept():
    from PIL import Image
    import io
    buf = io.BytesIO()
    Image.new('RGB', (20, 20)).save(buf, 'GIF')
    css = '.small{font-size:smaller} .kt{font-family:"KaiTi"} .red{color:#c00} .fp{height:1em}'
    opf = make_epub.__globals__['OPF2'].replace(
        '<item id="cover-img"', '<item id="css" href="Styles/s.css" media-type="text/css"/>\n'
        '<item id="g" href="Images/g.gif" media-type="image/gif"/>\n<item id="cover-img"')
    body = ('<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>t</title></head><body>'
            '<h1>第二章</h1><p>正文<span class="small kt red"><img class="fp" src="../Images/g.gif" alt="侧批"/>批语。</span>续。</p>'
            '</body></html>')
    b = Book.load(make_epub({'OEBPS/content.opf': opf, 'OEBPS/Styles/s.css': css, 'OEBPS/Images/g.gif': buf.getvalue(),
                             'OEBPS/Text/c2.xhtml': body}))
    optimize(b)
    out = Book.load(b.to_bytes())
    doc = next(i.path for i in out.spine_items() if b'\xe6\x89\xb9\xe8\xaf\xad' in out.files[i.path])
    p = out.tree(doc).getroot().find(f'.//{X}p')
    span = p.find(f'{X}span')
    assert set(span.get('class').split()) == {'small', 'kaiti', 'accent'}
    assert span.find(f'{X}img').get('class') == 'glyph'


PARTS = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>t</title></head><body>
<h1>第一部　山河</h1><h2>第一章　开端</h2><p>甲。<a href="c1.xhtml#n1" id="r1">[1]</a></p><h2>第二章　远行</h2><p>乙。<a href="c1.xhtml#n1" id="r2">[1]</a></p>
<h1>第二部　风雨</h1><h2>第三章　归来</h2><p>丙。</p><h1>后记</h1><p>丁。</p>
<p id="n1"><a href="c1.xhtml#r1">[1]</a>注文第一段。</p><p>注文第二段。</p><h1>附录</h1><p>戊。</p>
</body></html>"""


def test_parts_chapters_multiref_and_multiblock_notes():
    b = Book.load(make_epub({'OEBPS/Text/c1.xhtml': PARTS, 'OEBPS/Text/c2.xhtml': None}))
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    spine = [i.path.rsplit('/', 1)[-1] for i in out.spine_items()]
    assert spine[:7] == ['cover.xhtml', 'part01.xhtml', 'chapter01.xhtml', 'chapter02.xhtml', 'part02.xhtml',
                         'chapter03.xhtml', 'afterword.xhtml']
    part = out.tree('OEBPS/Text/part01.xhtml').getroot()
    assert part.find(f'.//{X}section').get(EPUB_T) == 'part'
    assert part.find(f'.//{X}h2').get('class') == 'part-title'
    ch = out.tree('OEBPS/Text/chapter01.xhtml').getroot()
    assert ch.find(f'.//{X}h3').get('class') == 'chapter-title'           # 有部时章用 h3
    aft = out.tree('OEBPS/Text/afterword.xhtml').getroot()
    assert aft.find(f'.//{X}h2').get('class') == 'chapter-title'          # 后记不属于部，回到 h2
    # 同一条注被引用两次：第二处 id 为 noteref-1-2，回链指第一处（04 4.12.1.6）
    ids = [a.get('id') for p in ('chapter01.xhtml', 'chapter02.xhtml')
           for a in out.tree('OEBPS/Text/' + p).getroot().iter(X + 'a') if a.get('class') == 'noteref']
    assert ids == ['noteref-1', 'noteref-1-2']
    li = out.tree('OEBPS/Text/endnotes.xhtml').getroot().find(f".//{X}li[@id='note-1']")
    ps = li.findall(f'{X}p')
    assert len(ps) == 2 and ps[0].text.startswith('注文第一段') and ps[1].text.startswith('注文第二段')
    assert ps[1].find(f"{X}a[@class='backlink']").get('href') == 'chapter01.xhtml#noteref-1'
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    # nav：部在顶层，章嵌套其下
    nav = next(i for i in out.manifest() if 'nav' in i.properties)
    toc = out.tree(nav.path).getroot().find(f".//{X}nav[@{EPUB_T}='toc']")
    top = [li.find(f'{X}a').text for li in toc.find(f'{X}ol').findall(f'{X}li')]
    assert top[:3] == ['第一部\u3000山河', '第二部\u3000风雨', '后记']
    assert engine.fix(out).changes == []


def test_cover_page_alt_and_no_inline_style():
    b = Book.load(kindle_like())
    optimize(b)
    out = Book.load(b.to_bytes())
    cover = out.files['OEBPS/Text/cover.xhtml'].decode()
    assert 'alt="封面：《测试书》"' in cover and '<style' not in cover and 'typesetter.css' in cover


def test_ordinal_and_title_headings_merged_and_toc_headings_dropped():
    body = ('<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>t</title>'
            '</head><body><p>目 录</p><h4><a href="c1.xhtml#a1">第一回　开端</a></h4><h4><a href="c1.xhtml#a2">第二回　远行</a></h4>'
            '<h3 id="a1">第一回</h3><h2>开端</h2><p>甲。</p><h3 id="a2">第二回</h3><h2>远行</h2><p>乙。</p></body></html>')
    b = Book.load(make_epub({'OEBPS/Text/c1.xhtml': body, 'OEBPS/Text/c2.xhtml': None}))
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    chs = [i.path for i in out.spine_items() if 'chapter' in i.path]
    assert len(chs) == 2
    h = out.tree(chs[0]).getroot().find(f'.//{X}h2')
    assert ''.join(h.itertext()) == '第一回　开端' and h.get('class') == 'chapter-title'
    assert h.get('id') == 'a1'                                       # 原锚点保留
    assert sum(1 for r, _ in rep.rebuild.removed if r == 'toc') == 3  # 目录页标题 + 两个链接型标题
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok


OMNIBUS_T1 = XHTML11.format(title='1', body='<h1 title="Ⅰ 甲书"><img alt="t1" src="../Images/cover.jpg"/></h1>'
                            '<h2><span>第1章</span><br/>开端</h2>'
                            '<p><span style="float: left; font-size: 2em; font-weight: bold; color: #694776">甲</span>'
                            '书开头。</p><h2>第2章 远行</h2><p>乙。</p>')
OMNIBUS_T2 = ('<?xml version="1.0" encoding="utf-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml"><head><title>2</title>'
              '</head><body style="background: url(../Images/bg.jpg) no-repeat center">'
              '<div class="c"><img alt="title" src="../Images/logo.jpg"/></div>'
              '<div class="img0"><h1 title="Ⅱ 乙书"><br/></h1></div></body></html>')
OMNIBUS_T3 = XHTML11.format(title='3', body='<h2>第1章<br/> <span class="img0"> <img alt="alt" src="../Images/bg.jpg"'
                            ' height="100"/> </span><br/>归来</h2><p>丙。</p><h2>第2章 再会</h2><p>丁。</p>'
                            '<h2>尾声</h2><p>戊。</p><h2>阿不思·邓布利多<br/>的序言</h2><p>己。</p>')
OMNIBUS_T4 = XHTML11.format(title='4', body='<h1>Ⅲ 丙书</h1><h2>第1章 启程</h2><p>庚。</p><h2>第2章 终点</h2><p>辛。</p>'
                            '<h1>附录</h1><h2>前传</h2><p>癸。</p><h2>小书</h2><h3>版权信息</h3><p>子。</p>'
                            '<h1>制作手记</h1><p>壬。</p>')


def _omnibus() -> bytes:
    opf = OPF2.replace('<item id="cover-img"', '<item id="c3" href="Text/c3.xhtml" media-type="application/xhtml+xml"/>'
                       '<item id="c4" href="Text/c4.xhtml" media-type="application/xhtml+xml"/>'
                       '<item id="bg" href="Images/bg.jpg" media-type="image/jpeg"/>'
                       '<item id="logo" href="Images/logo.jpg" media-type="image/jpeg"/><item id="cover-img"')
    opf = opf.replace('<itemref idref="c2"/>', '<itemref idref="c2"/><itemref idref="c3"/><itemref idref="c4"/>')
    return make_epub({'OEBPS/content.opf': opf, 'OEBPS/Images/bg.jpg': JPEG, 'OEBPS/Images/logo.jpg': JPEG,
                      'OEBPS/Text/c1.xhtml': OMNIBUS_T1, 'OEBPS/Text/c2.xhtml': OMNIBUS_T2,
                      'OEBPS/Text/c3.xhtml': OMNIBUS_T3, 'OEBPS/Text/c4.xhtml': OMNIBUS_T4})


def _nav_top(out: Book) -> list:
    nav = next(i for i in out.manifest() if 'nav' in i.properties)
    toc = out.tree(nav.path).getroot().find(f".//{X}nav[@{EPUB_T}='toc']")
    return toc.find(f'{X}ol').findall(f'{X}li')


def test_omnibus_titles_in_title_attr_become_parts():
    """合集：各册标题字只在 title 属性里（图片标题 / 背景图上的空标题），不叫「第X部」也要认作部；
    背景整页图转成插图；目录文字里 <br/> 的处理。"""
    b = Book.load(_omnibus())
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    top = _nav_top(out)
    assert [li.find(f'{X}a').text for li in top] == ['Ⅰ 甲书', 'Ⅱ 乙书', 'Ⅲ 丙书', '附录', '制作手记']
    assert [a.text for a in top[0].iter(X + 'a')][1:] == ['第1章　开端', '第2章　远行']
    assert [a.text for a in top[1].iter(X + 'a')][1:] == ['第1章　归来', '第2章　再会', '尾声',
                                                          '阿不思·邓布利多的序言']   # 尾声留在本册里
    # 附录下面不是「第X章」：附录不算部，作章，子项作节嵌在下面
    assert [a.text for a in top[3].iter(X + 'a')][1:] == ['前传', '小书']
    xs = {p: out.files[p].decode() for p in out.files if p.endswith('.xhtml')}
    assert sum(s.count('class="part-title"') for s in xs.values()) == 3
    assert any('<h2 class="chapter-title"' in s and '>附录</h2>' in s for s in xs.values())
    # 首字下沉：放大、浮动去掉后，颜色、加粗也不留
    assert any('<p>甲书开头。</p>' in s for s in xs.values())
    assert any('alt="Ⅰ 甲书"' in s for s in xs.values())                    # 图片标题：文字进 alt，图照常显示
    assert any('>Ⅱ 乙书</h2>' in s for s in xs.values())                     # 空标题：直接输出文字
    assert any('bg.jpg' in s for s in xs.values()) and 'OEBPS/Images/bg.jpg' in out.files   # 背景整页图没丢
    # 书名页上标题前的丛书标志图：跟本册标题同页，不挂在上一册末尾
    vol2 = next(s for s in xs.values() if '>Ⅱ 乙书</h2>' in s)
    assert re.search(r'<section[^>]*><figure><img alt="[^"]*" src="\.\./Images/logo\.jpg"/></figure><h2', vol2)
    assert not any('logo.jpg"/></figure></section>' in s for s in xs.values())
    # 「第1章<br/>题图<br/>归来」→ 标题只留「第1章<br/>归来」，题图移到标题下方，单独成居中的 figure
    assert any(re.search(r'<h3 class="chapter-title" id="[^"]+">第1章<br/>归来</h3>'
                         r'<figure><img alt="" src="\.\./Images/bg\.jpg"/></figure>', s) for s in xs.values())


def test_omnibus_volume_forced_to_chapter_and_image_title_renamed():
    """确认板：把一册（与部同级）指定为章 → 并进前一部，原来的各章随它降为节；
    改写图片标题的文字 → 图片保留，新文字进 alt 和目录。"""
    from epub_typesetter import board
    from epub_typesetter.semantic import block_keys
    an = analyze(Book.load(_omnibus()))
    keys = block_keys(an.blocks)
    key = {b.text: keys[b.idx] for b in an.blocks if b.role == 'heading'}
    d = board.empty()
    d['heads'][key['Ⅱ 乙书']] = 'chapter'
    d['titles'][key['Ⅰ 甲书']] = '甲书'
    b = Book.load(_omnibus())
    rep = optimize(b, decisions=d)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    top = _nav_top(out)
    assert [li.find(f'{X}a').text for li in top] == ['甲书', 'Ⅲ 丙书', '附录', '制作手记']
    first = [li.find(f'{X}a').text for li in top[0].find(f'{X}ol').findall(f'{X}li')]
    assert first == ['第1章　开端', '第2章　远行', 'Ⅱ 乙书']           # 乙书在甲书这一部里
    vol2 = top[0].find(f'{X}ol').findall(f'{X}li')[2]
    assert [li.find(f'{X}a').text for li in vol2.find(f'{X}ol').findall(f'{X}li')][:3] == \
        ['第1章　归来', '第2章　再会', '尾声']                            # 原来的章降为节，嵌在乙书下
    xs = ''.join(out.files[p].decode() for p in out.files if p.endswith('.xhtml'))
    assert 'alt="甲书"' in xs and 'Ⅰ' not in xs.replace('alt="Ⅰ', '')    # 图片还在，文字改了
    assert '<h3 class="chapter-title"' in xs and '>Ⅱ 乙书</h3>' in xs


def test_visible_toc_with_group_rows_removed():
    """书内目录页里夹着「第一部」+ 装饰图这样的分组行：整页都要删掉，成品里不留看得见的目录。"""
    toc_page = XHTML11.format(title='目录', body=(
        '<h1>目录</h1><p class="c">第一部<br/><img src="../Images/cover.jpg" alt=""/><br/>'
        '<a href="c2.xhtml">甲书</a></p><p><a href="c2.xhtml#a1">第1章 开端</a></p>'
        '<p><a href="c2.xhtml#a2">第2章 远行</a></p><div><img src="../Images/cover.jpg" alt=""/></div>'
        '<p class="c">第二部</p><p><a href="c2.xhtml#a3">第3章 归来</a></p>'))
    body = XHTML11.format(title='正文', body='<div><img src="../Images/cover.jpg" alt="logo"/></div>'
                                             '<h1 id="a1">第1章 开端</h1><p>甲。</p><h1 id="a2">第2章 远行</h1>'
                                             '<p>乙。</p><h1 id="a3">第3章 归来</h1><p>丙。</p>')
    b = Book.load(make_epub({'OEBPS/Text/c1.xhtml': toc_page, 'OEBPS/Text/c2.xhtml': body}))
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    text = ''.join(out.files[p].decode() for p in out.files if p.endswith('.xhtml') and 'nav' not in p)
    assert '第一部' not in text and '第二部' not in text and '>目录<' not in text
    bodies = ''.join(re.findall(r'<body.*?</body>', text, re.S))
    assert bodies.count('第1章') == 1                  # 只剩正文里的章标题（<title> 里的不算）
    assert 'alt="logo"' in bodies                      # 下一文件开头的图不算目录条目，跟着第1章留下


def test_image_noteref_with_linked_note_body():
    """注号是一张小图、注文整段包在指回注号的链接里（哈利波特全集的写法）：照样认作注释，
    改成书末尾注；注文里旧的回链拆掉只留文字；注号图换成编号不算丢图。"""
    body = XHTML11.format(title='正文', body=(
        '<h1>第1章 开端<sup><a href="#footnote2" id="note2" epub:type="noteref" '
        'xmlns:epub="http://www.idpf.org/2007/ops"><img alt="注" src="../Images/cover.jpg"/></a></sup></h1>'
        '<p>上马约卡岛<sup><a href="#footnote1" id="note1"><img alt="note1" '
        'src="../Images/cover.jpg" height="12"/></a></sup>度假去了。</p>'
        '<p>又一段<sup><a href="#footnote3" id="note3"><img alt="注" src="../Images/cover.jpg"/></a></sup>。</p>'
        '<p id="footnote1"><a href="#note1">马约卡岛，在西地中海，属西班牙。</a></p>'
        '<p id="footnote2"><a href="#note2">标题上的注。</a></p>'
        '<p id="footnote3"><a href="#note3"><img alt="alt" src="../Images/cover.jpg" style="height: 1em"/></a></p>'))
    b = Book.load(make_epub({'OEBPS/Text/c1.xhtml': body, 'OEBPS/Text/c2.xhtml': None}))
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    bc = compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out)
    assert bc.ok, bc.summary()
    ch = next(out.files[p].decode() for p in out.files if p.endswith('chapter01.xhtml'))
    assert 'class="noteref"' in ch and 'href="endnotes.xhtml#note-1"' in ch
    assert '马约卡岛，在西地中海' not in ch                          # 注文不再留在章末
    notes = out.files['OEBPS/Text/endnotes.xhtml'].decode()
    assert notes.count('<li id="note-') == 3
    li = re.search(r'<li id="note-2">.*?</li>', notes, re.S).group(0)
    assert '<p>马约卡岛，在西地中海，属西班牙。' in li                   # 旧回链拆掉，只留文字
    assert 'backlink' in li
    # 标题里的注号也配上；目录文字不带注号编号
    assert '标题上的注。' in re.search(r'<li id="note-1">.*?</li>', notes, re.S).group(0)
    nav = next(i for i in out.manifest() if 'nav' in i.properties)
    assert '>第1章　开端</a>' in out.files[nav.path].decode()
    # 整条注文只有一张图：按原样显示，不当成行内图片字压成一个字高
    li3 = re.search(r'<li id="note-3">.*?</li>', notes, re.S).group(0)
    assert '<img' in li3 and 'glyph' not in li3


def test_separator_images_and_dead_nav_icons_removed():
    """场景之间反复出现的分隔小图（小雨伞）、链到书内目录的导航图标（目录页删掉后点不了）：都删去；
    分隔图后被当成图注的「本集·完」留作居中文字；只出现一次的正文插图保留。"""
    opf = OPF2.replace('<item id="cover-img"', ''.join(
        f'<item id="{n}" href="Images/{n}.jpg" media-type="image/jpeg"/>' for n in ('sep', 'arrow', 'ill'))
        + '<item id="cover-img"')
    toc_page = XHTML11.format(title='目录', body='<h1>目录</h1><p><a href="c2.xhtml#a1">第1章 开端</a></p>'
                                                  '<p><a href="c2.xhtml#a2">第2章 远行</a></p>')
    sep = '<div class="img0"><img alt="alt" src="../Images/sep.jpg" width="40px"/></div>'
    paras = sep.join(f'<p>第{k}段正文，写得长一些。</p>' for k in range(6))
    body = XHTML11.format(title='正文', body=(
        f'<h1 id="a1">第1章 开端</h1><div class="r"><a href="c1.xhtml"><img alt="alt" src="../Images/arrow.jpg"'
        f' width="24"/></a></div>{paras}<div><img alt="alt" src="../Images/ill.jpg"/></div><p>又一段。</p>'
        f'<h1 id="a2">第2章 远行</h1><p>他拆开了信。</p>{sep}<p>波特先生：</p><p>来信正文。</p><p>乙。</p>'
        f'<div class="img0"><img alt="alt" src="../Images/sep.jpg" width="80px"/></div><p class="c">本集·完</p>'))
    files = {'OEBPS/content.opf': opf, 'OEBPS/Text/c1.xhtml': toc_page, 'OEBPS/Text/c2.xhtml': body}
    files.update({f'OEBPS/Images/{n}.jpg': JPEG for n in ('sep', 'arrow', 'ill')})
    b = Book.load(make_epub(files))
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    bc = compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out)
    assert bc.ok, bc.summary()
    xs = ''.join(out.files[p].decode() for p in out.files if p.endswith('.xhtml'))
    assert 'arrow.jpg' not in xs and '<hr' not in xs                           # 直接删，不换成分隔线
    # 放在信的称呼前面的也删（信头小图标不要）；段落之间、「本集·完」前的都删
    assert 'sep.jpg' not in xs and '波特先生：' in xs
    assert xs.count('ill.jpg') == 1                                           # 正文插图保留
    assert '本集·完' in xs and '<figcaption>本集·完' not in xs
    assert all(f'第{k}段正文' in xs for k in range(6))


def test_letter_paper_boxes_and_source_lists():
    """原书的信纸框（div.letter）：整框排成 blockquote.letter（书信样式和楷体），框里的清单、小标题照常；
    有称谓才标 z3998:letter；框里的 blockquote 不再嵌套。原书 ol/ul 按实际显示样式保留成列表。"""
    body = XHTML11.format(title='正文', body=(
        '<h1>第1章 开端</h1><p>他读道：</p>'
        '<div class="letter"><div class="img0"><img alt="alt" src="../Images/owl.jpg" width="40px"/></div>'
        '<p class="letint">霍格沃茨魔法学校</p><p class="sc">制服</p><p>一年级新生需要：</p>'
        '<ol class="list" style="list-style:circle outside"><li>三套工作袍</li><li>一顶尖顶帽</li></ol>'
        '<blockquote><p>不准自带飞天扫帚。</p></blockquote></div>'
        '<p>他又读第二封：</p>'
        '<div class="letter"><p>亲爱的波特先生：</p><p>我们接到报告。</p>'
        '<div class="img0"><img alt="alt" src="../Images/sign.png"/></div></div>'
        '<p>后来：</p><ol style="list-style-type: decimal;" start="54"><li>第五十四条</li><li>第五十五条</li></ol>'))
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (300, 60), (255, 255, 255)).save(buf, 'PNG')              # 签名图：宽，不是图标
    opf = OPF2.replace('<item id="cover-img"', '<item id="owl" href="Images/owl.jpg" media-type="image/jpeg"/>'
                       '<item id="sign" href="Images/sign.png" media-type="image/png"/><item id="cover-img"')
    b = Book.load(make_epub({'OEBPS/content.opf': opf, 'OEBPS/Text/c1.xhtml': body, 'OEBPS/Text/c2.xhtml': None,
                             'OEBPS/Images/owl.jpg': JPEG, 'OEBPS/Images/sign.png': buf.getvalue()}))
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    bc = compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out)
    assert bc.ok, bc.summary()
    xs = ''.join(out.files[p].decode() for p in out.files if p.endswith('chapter01.xhtml'))
    boxes = re.findall(r'<blockquote class="letter"[^>]*>.*?</blockquote>', xs, re.S)
    assert len(boxes) == 2
    assert 'z3998:letter' not in boxes[0] and 'z3998:letter' in boxes[1]       # 清单不是信，第二封是
    assert 'owl.jpg' not in xs and 'sign.png' in boxes[1]                     # 信头小图标删，信末签名图留
    assert '<ul class="bullets"><li>三套工作袍</li><li>一顶尖顶帽</li></ul>' in boxes[0]
    assert '<blockquote' not in boxes[0][1:] and '不准自带飞天扫帚。' in boxes[0]
    assert 'z3998:salutation' in boxes[1]
    assert '<ol start="54"><li>第五十四条</li>' in xs
    css = out.files['OEBPS/styles/typesetter.css'].decode()
    assert '.letter li{' in css                                               # 信里的清单也用楷体


def test_reader_specific_stuff_removed():
    """多看等阅读器专用的东西不进成品：OPF 私有 meta、只给它们用的字体、指向已删文件的 encryption.xml、
    带厂商名的唯一标识 id。"""
    opf = OPF2.replace('unique-identifier="bookid"', 'unique-identifier="duokan-book-id"') \
        .replace('id="bookid"', 'id="duokan-book-id"') \
        .replace('<meta name="cover" content="cover-img"/>',
                 '<meta name="cover" content="cover-img"/><meta name="duokan-body-font" content="DK-SONGTI"/>') \
        .replace('<item id="cover-img"', '<item id="f1" href="Fonts/dk.ttf" media-type="font/ttf"/><item id="cover-img"')
    enc = ('<?xml version="1.0" encoding="UTF-8"?><encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"'
           ' xmlns:enc="http://www.w3.org/2001/04/xmlenc#"><enc:EncryptedData><enc:CipherData>'
           '<enc:CipherReference URI="OEBPS/Styles/dkagent.css"/></enc:CipherData></enc:EncryptedData></encryption>')
    b = Book.load(make_epub({'OEBPS/content.opf': opf, 'OEBPS/Fonts/dk.ttf': b'\x00\x01\x00\x00' + b'\x00' * 60,
                             'META-INF/encryption.xml': enc}))
    optimize(b)
    out = Book.load(b.to_bytes())
    opf_out = out.files[out.opf_path].decode()
    assert 'duokan' not in opf_out and 'dk.ttf' not in opf_out
    assert 'unique-identifier="pub-id"' in opf_out and 'id="pub-id"' in opf_out
    assert 'META-INF/encryption.xml' not in out.files and 'OEBPS/Fonts/dk.ttf' not in out.files


def test_label_cluster_becomes_definition_list():
    """确认板把一簇设为「标签」（04 4.10.3.12）：标签和其后的普通段落组成 dl；
    引号开头的对话处结束；只有一个标签的不成列表。"""
    from epub_typesetter import board
    from epub_typesetter.semantic import cluster_key
    body = XHTML11.format(title='正文', body=(
        '<h1>第1章 考试</h1><p>她拟定的时间表写道：</p>'
        '<p class="xchar">星期一</p><p>9点，算术占卜</p><p>9点，变形</p>'
        '<p class="xchar">午餐</p><p>1点，魔咒</p><p>1点，古代如尼文</p>'
        '<p>“赫敏？”罗恩小心地问道。</p><p>后来又过了很久。</p>'
        '<h1>第2章 按语</h1><p class="xchar">编辑有话要说：</p><p>魔法世界存在既黑暗又危险的一面。</p>'))
    epub = make_epub({'OEBPS/Text/c1.xhtml': body, 'OEBPS/Text/c2.xhtml': None})
    an = analyze(Book.load(epub))
    d = board.empty()
    for b in an.blocks:
        if b.el.get('class') == 'xchar':
            d['clusters'][cluster_key(b)] = 'label'
    b = Book.load(epub)
    rep = optimize(b, decisions=d)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    xs = ''.join(out.files[p].decode() for p in out.files if p.endswith('.xhtml'))
    assert '<dl><dt>星期一</dt><dd>9点，算术占卜</dd><dd>9点，变形</dd><dt>午餐</dt><dd>1点，魔咒</dd>' \
           '<dd>1点，古代如尼文</dd></dl>' in xs
    assert '<p>“赫敏？”罗恩小心地问道。</p>' in xs                           # 对话不进列表
    assert '<dt>编辑有话要说：</dt>' not in xs and '编辑有话要说：</p>' in xs   # 只有一个标签：不成列表
    built = board.build(rep.analysis, rep.rebuild.head_kind, d)
    roles = {c['role'] for c in built['clusters'] if 'xchar' in c['key']}
    assert roles == {'label'} and any(r['value'] == 'label' for r in built['roles'])   # 确认板上仍显示「标签」


def test_entry_title_and_info_clusters():
    """确认板把词条名一簇设为「小标题（不进目录）」、说明行一簇设为「说明行」（04 4.3.8）：
    词条名成 h*.entry-title，比所在小节低一级、不进 nav；说明行成 p.entry-info；模板样式按需追加。"""
    from epub_typesetter import board
    from epub_typesetter.semantic import cluster_key
    entries = ''.join(f'<p class="sc2">词条{k}</p><p class="ly">首次出现：1-{k}-3</p><p>释义{k}。</p>' for k in range(3))
    body = XHTML11.format(title='百科', body=f'<h1>第一章 巫师</h1><h2>波特家族</h2>{entries}<h2>韦斯莱家族</h2>'
                                            '<p class="sc2">罗恩</p><p class="ly">首次出现：1-6-90</p><p>罗恩的释义。</p>')
    epub = make_epub({'OEBPS/Text/c1.xhtml': body, 'OEBPS/Text/c2.xhtml': None})
    an = analyze(Book.load(epub))
    d = board.empty()
    for b in an.blocks:
        if b.el.get('class') == 'sc2':
            d['clusters'][cluster_key(b)] = 'subsection'
        elif b.el.get('class') == 'ly':
            d['clusters'][cluster_key(b)] = 'info'
    b = Book.load(epub)
    rep = optimize(b, decisions=d)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    xs = ''.join(out.files[p].decode() for p in out.files if p.endswith('.xhtml') and 'nav' not in p)
    sec = re.search(r'<h(\d)[^>]*>波特家族', xs).group(1)
    entry = re.search(r'<h(\d) class="entry-title"[^>]*>词条0</h\d>', xs).group(1)
    assert int(entry) == int(sec) + 1                                         # 嵌在小节之下
    assert '<p class="entry-info">首次出现：1-0-3</p>' in xs
    nav = out.files[next(i.path for i in out.manifest() if 'nav' in i.properties)].decode()
    assert '词条0' not in nav and '罗恩' not in nav and '波特家族' in nav     # 词条不进目录
    css = out.files['OEBPS/styles/typesetter.css'].decode()
    assert '.entry-title{' in css and 'p.entry-info{' in css
    built = board.build(rep.analysis, rep.rebuild.head_kind, d)
    assert {c['role'] for c in built['clusters'] if 'sc2' in c['key']} == {'subsection'}


def test_blockquote_paragraphs_and_quoted_songs():
    """原书 blockquote 里套着的 <p> 都是引文（不再当正文）；一句一段、字数不齐的歌排成引诗（04 4.7.4.5），
    引出语带「唱」的标 z3998:song；报纸文章仍是引文，引号开头的广播不算诗。"""
    song = ''.join(f'<p>{t}</p>' for t in ('你们也许觉得我不算漂亮，', '但千万不要以貌取人，',
                                            '如果你们能找到比我更漂亮的帽子，', '我可以把自己吃掉。'))
    riddle = ''.join(f'<p>{t}</p>' for t in ('危险在眼前，安全在后方。', '我们中间有两个可以给你帮忙。',
                                              '把它们喝下去，一个领你向前，', '另一个把你送回原来的地方。'))
    body = XHTML11.format(title='正文', body=(
        f'<h1>第1章 分院帽</h1><p>帽子开始唱起来：</p><blockquote>{song}</blockquote><p>帽子唱完歌后，全场掌声雷动。</p>'
        f'<p>赫敏读道：</p><blockquote>{riddle}</blockquote><p>赫敏长长地嘘了口气。</p>'
        '<p>那是一段报道。</p><blockquote><p>有关七月三十一日古灵阁非法闯入事件的调查仍在继续进行。普遍认为这是'
        '不知名的黑势力男女巫师所为。古灵阁的妖精们今日再度强调未被盗走任何东西。</p></blockquote>'
        '<p>广播响起：</p><blockquote><p>“七层，魔法体育运动司。”</p><p>“六层，魔法交通司。”</p></blockquote>'))
    b = Book.load(make_epub({'OEBPS/Text/c1.xhtml': body, 'OEBPS/Text/c2.xhtml': None}))
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    xs = out.files['OEBPS/Text/chapter01.xhtml'].decode()
    assert re.search(r'<blockquote class="poem-quote[^"]*" epub:type="z3998:song">.*?你们也许觉得我不算漂亮', xs, re.S)
    assert re.search(r'<blockquote class="poem-quote[^"]*" epub:type="z3998:poem">.*?危险在眼前', xs, re.S)
    assert re.search(r'<blockquote><p>有关七月三十一日', xs)                  # 文章：引文，不是诗
    assert re.search(r'<blockquote><p>“七层', xs) and 'poem-quote' not in xs.split('广播响起')[1]
    css = out.files['OEBPS/styles/typesetter.css'].decode()
    assert '.poem-quote{ margin:.75em 0 .75em 2em; }' in css                  # 诗自己左缩 2em（blockquote 已不左缩）
    assert 'blockquote{ margin:1em 0;' in css                                 # 引文块本身不左缩


def test_preview_spine_has_toc_levels(tmp_path):
    """阅读器的章节列表带书目录里的层级（depth）和所属的部（part），下拉框据此缩进、标出部。"""
    from epub_typesetter.web.preview import spine_file
    b = Book.load(_omnibus())
    optimize(b)
    p = tmp_path / 'book.epub'
    p.write_bytes(b.to_bytes())
    sp = spine_file(str(p))
    part = next(s for s in sp if s['title'] == 'Ⅰ 甲书')
    ch = next(s for s in sp if s['title'].startswith('第2章') and s['part'] == 'Ⅰ 甲书')
    assert part['depth'] == 0 and part['part'] == '' and ch['depth'] == 1


def test_nav_label_space_after_epilogue_word():
    """「尾声<br/>十九年后」这类起章号作用的词后换行：目录文字补全角空格。"""
    from lxml import etree
    from epub_typesetter.rebuild import _nav_label
    h = etree.fromstring('<h3 xmlns="http://www.w3.org/1999/xhtml">尾声<br/>十九年后</h3>')
    assert _nav_label(h) == '尾声　十九年后'


def test_quote_and_letter_boxes_are_reviewable():
    """引文框、书信框登记成确认板上可否决、大模型可复核的项目：否决引文框 → 改回正文、里面不再认诗；
    整章套在 blockquote 里（20 段以上的文件过半）默认不成立；否决书信框 → 不排成书信框。"""
    from epub_typesetter import board
    from epub_typesetter.llm.tasks import ClusterVerdict, struct_jobs
    song = ''.join(f'<p>{t}</p>' for t in ('你们也许觉得我不算漂亮，', '但千万不要以貌取人，',
                                            '如果你们能找到比我更漂亮的帽子，', '我可以把自己吃掉。'))
    letter = '<div class="letter"><p>亲爱的哈利：</p><p>今天下午六点来喝茶。</p></div>'
    body1 = XHTML11.format(title='一', body=f'<h1>第1章 分院帽</h1><p>帽子开始唱起来：</p><blockquote>{song}</blockquote>'
                                            f'<p>他读道：</p>{letter}<p>后来。</p>')
    body2 = XHTML11.format(title='二', body='<h1>第2章 缩进</h1><blockquote>' +
                           ''.join(f'<p>这是第{k}段普通叙述，只是被套在缩进里。</p>' for k in range(25)) + '</blockquote>')
    epub = make_epub({'OEBPS/Text/c1.xhtml': body1, 'OEBPS/Text/c2.xhtml': body2})
    an = analyze(Book.load(epub))
    boxes = {u['kind']: [] for u in an.units.values()}
    for u in an.units.values():
        boxes[u['kind']].append(u)
    song_box = next(u for u in boxes['quotebox'] if '不算漂亮' in u['lines'][0])
    layout_box = next(u for u in boxes['quotebox'] if '普通叙述' in u['lines'][0])
    assert not song_box.get('rejected') and layout_box.get('rejected')        # 整章缩进：默认不成立
    assert any(b.role == 'para' and '第3段普通叙述' in b.text for b in an.blocks)
    jobs = dict(struct_jobs(an))
    assert song_box['key'] in jobs and layout_box['key'] in jobs              # 默认否决的也请大模型看
    assert any(u['kind'] == 'letterbox' for u in an.units.values())
    assert ClusterVerdict(role='label', confidence=.9, reason='x').role == 'label'
    # 用户否决歌的引文框和书信框
    d = board.empty()
    d['items'][song_box['key']] = False
    d['items'][next(u['key'] for u in boxes['letterbox'])] = False
    b = Book.load(epub)
    rep = optimize(b, decisions=d)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    xs = ''.join(out.files[p].decode() for p in out.files if p.endswith('.xhtml'))
    assert 'poem-quote' not in xs and '<p>你们也许觉得我不算漂亮，</p>' in xs
    assert '<blockquote class="letter"' not in xs.split('他读道')[1].split('后来')[0] or \
        'z3998:letter' in xs                                                   # 不再整框排成书信框（称谓仍可成信）
    built = board.build(rep.analysis, rep.rebuild.head_kind, d)
    kinds = {k['kind']: k for k in built['structures']}
    assert 'quotebox' in kinds and any(not it['accepted'] for it in kinds['quotebox']['items'])


def _drama_scene(k: int) -> str:
    lines = [f'<p class="xj"><span class="c1">阿不思</span>　第{k}场第{j}句。</p>' for j in range(4)]
    lines += [f'<p class="xj">哈　利　第{k}场哈利说。</p>', f'<p class="xj">詹　姆　第{k}场詹姆说。</p>',
              f'<p class="xj">莉　莉　第{k}场莉莉说。</p>']
    return (f'<h1>第{k}场</h1><p class="l block">〔一个繁忙的车站，第{k}场。</p>' + ''.join(lines) +
            '<p class="l block">〔莉莉朝他们奔去。</p><p class="xi">罗恩舅舅！</p>'
            f'<p class="xj">阿不思　（抬头看着妈妈）你们会写信吗？</p>' +
            ('<p class="xj">波利·查普曼　阿不思·波特。</p>' if k == 1 else ''))


def test_script_spaced_names_open_bracket_stage_and_continuation():
    """剧本（用户确认后）：两字名字间带全角空格、只有开括号的舞台说明、只出场一次的路人、
    被说明隔开后同一人接着说（续段）、名字套在 span 里、台词里的行内动作说明。"""
    body = XHTML11.format(title='剧', body=''.join(_drama_scene(k) for k in range(1, 4)))
    epub = make_epub({'OEBPS/Text/c1.xhtml': body, 'OEBPS/Text/c2.xhtml': None})
    b = Book.load(epub)
    rep = optimize(b, decisions={'kinds': {'s-script': True}})
    out = Book.load(b.to_bytes())
    bc = compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out)
    assert bc.ok, bc.summary()
    xs = ''.join(out.files[p].decode() for p in out.files if p.endswith('.xhtml') and 'chapter' in p)
    persona = lambda n: f'<span class="persona" epub:type="z3998:persona">{n}</span>：'
    assert persona('阿不思') + '第1场第0句。' in xs                          # 名字在 span 里也剥掉，不重复
    assert persona('哈利') + '第1场哈利说。' in xs and persona('詹姆') + '第1场詹姆说。' in xs   # 字间空格去掉
    assert persona('波利·查普曼') + '阿不思·波特。' in xs                    # 只出场一次的路人
    assert '<p class="stage" epub:type="z3998:stage-direction">〔一个繁忙的车站，第1场。</p>' in xs   # 不补闭括号
    assert '<p class="dialogue dialogue-cont">罗恩舅舅！</p>' in xs            # 续段：不补名字
    assert '<span class="stage" epub:type="z3998:stage-direction">（抬头看着妈妈）</span>' in xs or \
        persona('阿不思') + '（抬头看着妈妈）' in xs
    assert '阿不思：阿不思' not in xs.replace('</span>', '')


def test_letter_style_runs_without_container():
    """原书用信件类名排、但没有信纸容器的信和字条：认出这本书的信件类名后，连续一串整体排成书信框；
    没有称谓的（信封上的地址）只借书信样式；框里「哈利——」「亲爱的哈利，」这样的称谓也认。"""
    letter = ('<p class="srm">亲爱的哈利：</p><p class="script">信文一。</p><p class="script">信文二。</p>'
              '<p class="script">此致</p><p class="slk" style="text-align:right">海格</p>')
    body = XHTML11.format(title='正文', body=(
        f'<h1>第1章 来信</h1><p>他读道：</p>{letter}<p>他又读：</p>{letter}'
        '<p>信封上写着：</p><p class="script">萨里郡小惠金区</p><p class="script">女贞路4号</p>'
        '<p class="script">楼梯下的储物间</p><p>信封是用羊皮纸做的。</p>'
        '<p>纸条上写着：</p><p class="script">哈利——</p><p class="script">我马上就飞到北方来。</p>'
        '<p class="slk" style="text-align:right">小天狼星</p><p>哈利抬头望着罗恩。</p>'))
    b = Book.load(make_epub({'OEBPS/Text/c1.xhtml': body, 'OEBPS/Text/c2.xhtml': None}))
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    bc = compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out)
    assert bc.ok, bc.summary()
    xs = out.files['OEBPS/Text/chapter01.xhtml'].decode()
    boxes = re.findall(r'<blockquote class="letter"[^>]*>.*?</blockquote>', xs, re.S)
    assert len(boxes) == 4
    env = next(x for x in boxes if '女贞路4号' in x)
    assert 'z3998:letter' not in env and '萨里郡小惠金区' in env and '楼梯下的储物间' in env
    note = next(x for x in boxes if '我马上就飞到北方来' in x)
    assert 'z3998:letter' in note and '<p class="salutation" epub:type="z3998:salutation">哈利——</p>' in note
    assert '<p class="signature" epub:type="z3998:sender z3998:signature">小天狼星</p>' in note
    assert '信封是用羊皮纸做的' not in ''.join(boxes)                       # 框外的叙述不进框
    css = out.files['OEBPS/styles/typesetter.css'].decode()
    assert '.letter{ margin-top:1.2em; margin-bottom:1.2em; }' in css         # 不覆盖 blockquote 的左缩进


def test_appendix_items_forced_to_parts_keep_their_content():
    """确认板：把附录里的小书指定为部 → 各自成顶层的部，书里的章节跟着它，不被下一个标题截断。"""
    from epub_typesetter import board
    from epub_typesetter.semantic import block_keys
    an = analyze(Book.load(_omnibus()))
    keys = block_keys(an.blocks)
    key = {b.text: keys[b.idx] for b in an.blocks if b.role == 'heading'}
    d = board.empty()
    d['heads'][key['前传']] = 'part'
    d['heads'][key['小书']] = 'part'
    d['drop'][key['附录']] = True
    b = Book.load(_omnibus())
    rep = optimize(b, decisions=d)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    top = _nav_top(out)
    assert [li.find(f'{X}a').text for li in top] == ['Ⅰ 甲书', 'Ⅱ 乙书', 'Ⅲ 丙书', '前传', '小书', '制作手记']
    assert [a.text for a in top[4].iter(X + 'a')][1:] == ['版权信息']


def test_centered_line_run_after_image_is_not_caption():
    """图后紧跟两行同样式的居中字（书名页的「作者：…」「插画：…」）：都是正文行，不把第一行认作图注；
    图后只有一行居中短字的，照旧是图注。"""
    c = ' style="text-align: center"'
    body = XHTML11.format(title='书名页', body=(
        f'<h1>书名</h1><div class="img0"><img src="../Images/cover.jpg" height="150"/></div>'
        f'<p class="sptxt"{c}>作者：甲</p><p class="sptxt"{c}>插画：乙</p>'
        f'<p>正文。</p><div class="img0"><img src="../Images/cover.jpg"/></div><p{c}>霍格沃茨</p><p>又一段。</p>'))
    an = analyze(Book.load(make_epub({'OEBPS/Text/c1.xhtml': body})))
    role = {b.text: b.role for b in an.blocks}
    assert role['作者：甲'] != 'caption' and role['作者：甲'] == role['插画：乙']
    assert role['霍格沃茨'] == 'caption'


def test_large_centered_line_becomes_display_title():
    """原书大字居中的短行（书名页上重复书名的一行）：排成居中大字标题样式，行内小一号的副书名照留；
    普通大小的居中短行不受影响。"""
    body = XHTML11.format(title='书名页', body=(
        '<h1>书名</h1><p style="text-align: center; font-size: 200%; font-weight: bold">哈利·波特<br/>'
        '<span style="font-size: 90%">与密室</span></p><p style="text-align: center">献给</p><p>正文。</p>'))
    b = Book.load(make_epub({'OEBPS/Text/c1.xhtml': body}))
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    xs = ''.join(out.files[p].decode() for p in out.files if p.endswith('.xhtml'))
    assert re.search(r'<p class="align-center display-title">哈利·波特<br/><span[^>]*>与密室</span></p>', xs)
    assert '<p class="align-center">献给</p>' in xs
    css = ''.join(out.files[p].decode() for p in out.files if p.endswith('.css'))
    assert 'p.display-title' in css


def test_multiline_dedication_with_ornament_gets_own_page():
    """书名页之后、断成几行的短献辞（「献给」＋几行居中短字＋一张装饰小图）：单独成献辞页，居中，图随献辞留下；
    第一行不是「献给」、第二行是的也算（04 4.6.5.6）。"""
    c = ' style="text-align: center"'
    title = XHTML11.format(title='书名页', body='<h1>甲书</h1><p>书名页上的字。</p>')
    ded = XHTML11.format(title='献辞', body=(
        f'<div><p{c}>本书作为献礼分成两份</p><p{c}>献给：</p><p{c}>开车陪我兜风</p><p{c}>在坏天气跟我做伴的人</p>'
        '<div class="img0"><img alt="alt" src="../Images/cover.jpg" width="200px"/></div></div>'))
    ch = XHTML11.format(title='一', body='<h2>第1章 开端</h2><p>正文。</p>')
    opf = OPF2.replace('<item id="cover-img"', '<item id="c3" href="Text/c3.xhtml" media-type="application/xhtml+xml"/>'
                       '<item id="cover-img"')
    opf = opf.replace('<itemref idref="c2"/>', '<itemref idref="c2"/><itemref idref="c3"/>')
    b = Book.load(make_epub({'OEBPS/content.opf': opf, 'OEBPS/Text/c1.xhtml': title,
                             'OEBPS/Text/c2.xhtml': ded, 'OEBPS/Text/c3.xhtml': ch}))
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    pages = [out.files[p].decode() for p in out.files if p.endswith('.xhtml')]
    ded_page = next(s for s in pages if 'epub:type="dedication"' in s)
    assert 'class="no-head dedication"' in ded_page                      # 短献辞：居中的版式
    assert '献给：' in ded_page and '在坏天气跟我做伴的人' in ded_page and 'cover.jpg' in ded_page
    assert '甲书' not in ded_page and '正文。' not in ded_page            # 独占一页


def test_chapters_listed_only_on_toc_page_get_headings():
    """导航目录只到书名、各章只列在书内目录页上（合集里附带的小书）：链到的文件补出章标题；
    章名画在整页底图上的，图就是标题（文字进 alt 和目录），有正文的补文字标题；级别同目录页标题。"""
    title = XHTML11.format(title='书名', body='<h2>小书</h2>')
    toc = XHTML11.format(title='目录', body=(
        '<h3>目录</h3><ol><li><a href="c3.xhtml">引言</a></li><li><a href="c4.xhtml">第1章 开端</a></li>'
        '<li><a href="c6.xhtml">第2章 远行</a></li></ol>'))
    intro = XHTML11.format(title='引言', body='<p>编者的话。</p>')
    bg = lambda: ('<?xml version="1.0" encoding="utf-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml"><head><title>章</title>'
                  '</head><body style="background: url(../Images/bg.jpg) no-repeat center"><div><br/></div></body></html>')
    body1 = XHTML11.format(title='一', body='<p>甲。</p><p class="sec">J.K.罗琳笔下的甲</p><p>乙。</p>')
    body2 = XHTML11.format(title='二', body='<p>丙。</p>')
    items = ''.join(f'<item id="c{k}" href="Text/c{k}.xhtml" media-type="application/xhtml+xml"/>' for k in (3, 4, 5, 6, 7))
    opf = OPF2.replace('<item id="cover-img"', items + '<item id="bg" href="Images/bg.jpg" media-type="image/jpeg"/>'
                       '<item id="cover-img"')
    opf = opf.replace('<itemref idref="c2"/>', '<itemref idref="c2"/>' +
                      ''.join(f'<itemref idref="c{k}"/>' for k in (3, 4, 5, 6, 7)))
    files = {'OEBPS/content.opf': opf, 'OEBPS/Images/bg.jpg': JPEG, 'OEBPS/Text/c1.xhtml': title,
             'OEBPS/Text/c2.xhtml': toc, 'OEBPS/Text/c3.xhtml': intro, 'OEBPS/Text/c4.xhtml': bg(),
             'OEBPS/Text/c5.xhtml': body1, 'OEBPS/Text/c6.xhtml': bg(), 'OEBPS/Text/c7.xhtml': body2}
    b = Book.load(make_epub(files))
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    labels = [a.text for li in _nav_top(out) for a in li.iter(X + 'a')]
    assert '引言' in labels and '第1章 开端' in labels and '第2章 远行' in labels     # 文字取自图片 alt，原样
    xs = {p: out.files[p].decode() for p in out.files if p.endswith('.xhtml')}
    ch1 = next(s for s in xs.values() if 'alt="第1章 开端"' in s)
    assert re.search(r'<h\d class="chapter-title"[^>]*><img [^>]*bg\.jpg[^>]*/></h\d>', ch1)
    assert '甲。' in ch1 and '丙。' not in ch1                                # 章名图和它后面的正文同一章
    assert any('>引言</h' in s and '编者的话。' in s for s in xs.values())


def test_spaced_single_characters_in_title_joined():
    """标题里撑字距的空格（「巫 师」「魔 法 部」）去掉；章号与章名之间的全角空格不动（04 4.3.2.9）。"""
    body = XHTML11.format(title='正文', body='<h2>第一章　巫 师</h2><p>甲。</p><h2>第二章 魔 法 部</h2><p>乙。</p>'
                                             '<h2>第三章 魔法 世界</h2><p>丙。</p>')
    b = Book.load(make_epub({'OEBPS/Text/c1.xhtml': body}))
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    labels = [li.find(f'{X}a').text for li in _nav_top(out)]
    assert labels[:3] == ['第一章　巫师', '第二章　魔法部', '第三章　魔法 世界']    # 两字一段的不并


def test_drop_single_non_heading_block():
    """确认板 drop 的键是普通块（某条分隔线、某一段）：只删这一块，同样式的其他块照留。"""
    from epub_typesetter import board
    from epub_typesetter.semantic import block_keys
    body = XHTML11.format(title='说明', body=(
        '<h1>制作说明</h1><p>说明正文。</p><hr class="line"/><p class="note">注：阅读器设置提示。</p>'
        '<h1>第一章</h1><p>甲。</p><hr class="line"/><p>乙。</p>'))
    src = make_epub({'OEBPS/Text/c1.xhtml': body})
    an = analyze(Book.load(src))
    keys = block_keys(an.blocks)
    note = next(b for b in an.blocks if b.text.startswith('注：'))
    d = board.empty()
    d['drop'] = {keys[note.idx - 1]: True, keys[note.idx]: True}
    b = Book.load(src)
    rep = optimize(b, decisions=d)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    xs = ''.join(out.files[p].decode() for p in out.files if p.endswith('.xhtml'))
    assert '注：' not in xs and '说明正文。' in xs and '甲。' in xs and '乙。' in xs
    assert xs.count('<hr') == 1                                              # 第一章里的分隔线还在


def test_dedication_page_in_nav():
    """无标题的献词页在目录里立一条「献词」（04 4.2.3.5）：前一条是部时嵌在这一部下面，和各章同级。"""
    ded = XHTML11.format(title='献词', body='<div><p style="text-align: center">献给母亲</p></div>')
    opf = OPF2.replace('<item id="cover-img"', '<item id="c3" href="Text/c3.xhtml" media-type="application/xhtml+xml"/>'
                       '<item id="cover-img"')
    # 书名页（部标题）→ 献词 → 各章：和哈利·波特每册一样
    opf = opf.replace('<itemref idref="c1"/>', '<itemref idref="c1"/><itemref idref="c3"/>')
    body = XHTML11.format(title='正文', body='<h2>第1章 开端</h2><p>甲书开头。</p><h2>第2章 远行</h2><p>乙。</p>')
    title = XHTML11.format(title='书名页', body='<h1 title="Ⅰ 甲书"><img alt="t1" src="../Images/cover.jpg"/></h1>')
    files = {'OEBPS/content.opf': opf, 'OEBPS/Text/c1.xhtml': title, 'OEBPS/Text/c2.xhtml': body,
             'OEBPS/Text/c3.xhtml': ded}
    b = Book.load(make_epub(files))
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    labels = [li.find(f'{X}a').text for li in _nav_top(out)]
    assert labels == ['Ⅰ 甲书', '献词', '第1章　开端', '第2章　远行']    # 书名页之后、各章之前，同级
    xs = ''.join(out.files[p].decode() for p in out.files if p.endswith('.xhtml'))
    assert '献给母亲' in xs and '>献词</h' not in xs                    # 页上不因此加标题


def test_letter_cluster_role_marks_handwriting_class():
    """确认板把某个样式簇设为「书信／手写体」（04 4.8.1.8）：这一簇连续的几段排成信纸框，
    即使本册里一封完整的信也没认出来；别的簇不受影响。"""
    from epub_typesetter import board
    from epub_typesetter.semantic import cluster_key
    hand = ''.join(f'<p class="script">{t}</p>' for t in ('萨里郡小惠金区', '女贞路4号', '哈利·波特先生收'))
    body = XHTML11.format(title='正文', body=(
        f'<h2>第3章 猫头鹰传书</h2><p>地址清清楚楚：</p>{hand}<p>信封是羊皮纸做的。</p>'
        '<p class="script">不要打开桌上的包裹。</p><p>他把信收了起来。</p>'))
    src = make_epub({'OEBPS/Text/c1.xhtml': body})
    an = analyze(Book.load(src))
    key = next(cluster_key(b) for b in an.blocks if b.text == '女贞路4号')
    assert not any('letter' in (b.el.get('class') or '') for b in an.blocks)
    b = Book.load(src)
    d = board.empty()
    d['clusters'][key] = 'letter'
    rep = optimize(b, decisions=d)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    xs = ''.join(out.files[p].decode() for p in out.files if p.endswith('.xhtml'))
    assert re.search(r'<blockquote class="letter"><p>萨里郡小惠金区</p><p>女贞路4号</p>'
                     r'<p>哈利·波特先生收</p></blockquote>', xs)
    assert '<blockquote class="letter"><p>不要打开桌上的包裹。</p></blockquote>' in xs
    assert '<p>信封是羊皮纸做的。</p>' in xs and '<p>他把信收了起来。</p>' in xs   # 叙述不进框


def test_quote_title_bold_left_and_no_block_indent():
    """引文的标题（04 4.6.1.9）：块前紧挨的居中短行并进引文、加粗居左；
    块内开头的居中短行同样（最多两行，三行以上不当标题）；引文块本身不再整体左缩。"""
    body = XHTML11.format(title='正文', body=(
        '<h2>第一章</h2><p>那是剪下来的一段报道。</p>'
        '<p style="text-align: center">古灵阁非法闯入事件最新报道</p>'
        '<blockquote><p>调查仍在继续进行，普遍认为这是不知名的黑势力男女巫师所为，未被盗走任何东西。</p></blockquote>'
        '<p>哈利想起罗恩说过的话。</p>'
        '<blockquote><p style="text-align: center">幻影显形课</p>'
        '<p>如果你已年满十七岁，便可参加为期十二周的幻影显形课程，愿意参加者请在下面签名。</p></blockquote>'
        '<p>公告栏上还贴着一张。</p>'
        '<blockquote><p style="text-align: center">大把大把的加隆！</p>'
        '<p style="text-align: center">零花钱不够应付你的开销吗？</p>'
        '<p style="text-align: center">想多挣一点儿金子吗？</p>'
        '<p>请与格兰芬多公共休息室的弗雷德和乔治联系，找一份简单的课外临时工。</p></blockquote>'))
    b = Book.load(make_epub({'OEBPS/Text/c1.xhtml': body}))
    rep = optimize(b)
    out = Book.load(b.to_bytes())
    assert compare_blocks(rep.analysis.blocks, REMOVED_ROLES, out).ok
    xs = ''.join(out.files[p].decode() for p in out.files if p.endswith('.xhtml'))
    # 块前的标题并进引文块，成为第一个子元素
    assert '<blockquote><p class="quote-title">古灵阁非法闯入事件最新报道</p><p>调查仍在继续' in xs
    assert '<blockquote><p class="quote-title">幻影显形课</p>' in xs
    # 三行招徕语不当标题，仍是居中短行
    assert '<p class="align-center">大把大把的加隆！</p>' in xs and 'quote-title">大把大把' not in xs
    css = ''.join(out.files[p].decode() for p in out.files if p.endswith('.css'))
    assert 'blockquote{ margin:1em 0;' in css                      # 引文块不再整体左缩
    assert 'blockquote p.quote-title{' in css and 'font-weight:bold' in css
