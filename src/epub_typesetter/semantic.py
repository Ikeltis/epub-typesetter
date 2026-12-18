"""语义分析（M2）：把全书拆成「内容块」，给每块判定角色。

输入应是已经过 M0 规范化（engine.fix）的书：此时 <font> 已转成带 style 的 span，
命名空间、实体等都已规整。判定全部是启发式 + 可解释的理由（reason），
置信度低的留给网页上的确认板 / 大模型（guide/04 各模板的「识别信号」）。

角色：
  heading    标题（level 1–3）         para      正文段落
  figure     只有图片的块              caption   图注
  source     资料来源/图表出处         bullet    以 ● 等符号开头的列表项
  note       注释正文                  note-head 注释区小标题（「注释」）
  toc        书内目录页（由 nav 取代） junk      广告/引流内容
  meta       版权页的「键：值」行      quote     引文
  right      右对齐短行（落款）        center    居中短行
  keep       表格、pre 等原样保留的块  cover     原书封面页（重建时由标准封面页取代）
  note-cont  多段注的续段               heading-merged 已并入相邻标题的块（章号、章名各成标题时）
  poem / letter / dl / ol    成组结构（同组 unit 相同，part 是组内角色），见 structures.py
  item / article             中文序号项、法规条文（04 §4.10）
  loi-head / loi-entry       插图（表格）目录页        table-caption / table-note  表题、表注
"""
from __future__ import annotations

import copy
import re
from collections import Counter
from dataclasses import dataclass, field

import tinycss2
from lxml import etree

from .book import NS, Book
from .nav import entries_from_ncx
from .xhtml import HEADINGS, X, css_paths, is_external, squash

BLOCK_TAGS = {X + t for t in ('p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'li', 'dt', 'dd', 'div',
                              'figcaption', 'pre', 'table', 'figure', 'section', 'article', 'aside',
                              'ul', 'ol', 'dl', 'nav', 'header', 'footer', 'hr')}
CONTAINERS = {X + t for t in ('div', 'section', 'article', 'blockquote', 'ul', 'ol', 'dl', 'header', 'footer',
                              'aside', 'nav')}
ATOMIC = {X + t for t in ('table', 'pre', 'figure', 'hr', 'math')}

ORDINAL_ONLY_RE = re.compile(r'^(第[一二三四五六七八九十百千零〇两\d]+[章回节卷部篇编]|chapter\s*\d+|'
                             r'[一二三四五六七八九十百千]+|[ivxlc]+|\d{1,3})$', re.I)
CHAPTER_RE = re.compile(r'^(第[一二三四五六七八九十百千零〇\d]+[章篇部卷回节]|chapter\s*\d+|part\s*\d+)', re.I)
# 指向整页图的目录项里，这些是辅文页的名字，不是各部扉页的标题
FRONT_PAGE_LABEL_RE = re.compile(r'^(书名页|書名頁|扉页|扉頁|封面|封底|版权|版權|目录|目錄|目次|插图|插圖|彩页|彩頁|地图|地圖|titlepage|title|cover|copyright|contents|frontispiece|map)', re.I)
TOC_TITLES = {'目录', '目次', 'contents', 'tableofcontents', '目录contents'}
NOTE_TITLES = {'注释', '注', '注解', '注释与参考', '尾注', '脚注', '译注', 'notes'}
BULLET_RE = re.compile(r'^[●•◆◇■□▪▫○◎※►▶➢✓✔]\s*')
NOTE_HEAD_RE = re.compile(r'^.{0,16}(注释|注解|尾注|译注|注)$')   # 「第一章　注释」这类注释区小标题
NOTE_LABEL_RE = re.compile(r'^\s*(\[\d{1,3}\]|［\d{1,3}］|\(\d{1,3}\)|（\d{1,3}）|[①-⑳]|注\d{1,3}[：:.．]?)')
CAPTION_RE = re.compile(r'^(图|表|插图|figure|fig\.?|table)\s*[\d一二三四五六七八九十]', re.I)
SOURCE_RE = re.compile(r'^(资料来源|数据来源|来源|出处|图片来源|source)[：:]', re.I)
META_RE = re.compile(r'^[^：:，。]{1,10}[：:]\S')
JUNK_RE = re.compile(r'公众号|微信|扫码|电子书(搜索|下载|打包)|资源分享|书单分享|书友|交流群|QQ群|网站[：:]|'
                     r'https?://|www\.|读累了|更多(好书|电子书)')
COPYRIGHT_TITLES = ('版权信息', '版权页', '版权')

KEYWORD_SIZE = {'xx-small': 1, 'x-small': 1, 'small': 2, 'medium': 3, 'large': 4, 'x-large': 5,
                'xx-large': 6, 'xxx-large': 7}


@dataclass
class Block:
    idx: int
    doc: str
    el: etree._Element
    text: str
    anchors: list[str] = field(default_factory=list)   # 指向本块的 id（自身、内部、紧邻其前的空锚点）
    size: int = 3                                       # 字号等级（1–7，3 为正文）
    bold: bool = False
    align: str = ''
    role: str = 'para'
    level: int = 0
    confidence: float = 1.0
    reason: str = ''
    group: int = -1                                     # caption/source 归属的 figure 块序号
    merged: int = -1                                    # 与本标题合并的另一个标题块（章号 + 章名，04 §4.3）
    ordinal_first: bool = True                          # 合并后先输出哪一块：章号块在前
    indent: float = 0                                   # 段首空格缩进的字宽（规范修复删掉的也算）
    gap_before: bool = False                            # 前面紧挨着被跳过的空段（诗节、场景分隔的线索）
    space_before: float = 0                             # 原书样式表里与上一块的间距（em，上块段后与本块段前取大）
    unit: int = -1                                      # 成组结构的编号（诗、信、列表…），见 Analysis.units
    part: str = ''                                      # 组内角色：title / line / salutation / signature …
    attrs: dict = field(default_factory=dict)           # 组内补充信息（缩进级、序号、悬挂宽度…）
    verify: str | None = None                           # 文字校验用的期望文字（重建有意改写时，如删去手写序号）

    def short(self, n=30) -> str:
        return self.text[:n]


@dataclass
class Analysis:
    blocks: list[Block]
    toc_labels: dict[tuple[str, str], str]              # (doc, id) → 目录标签
    noterefs: dict[int, list[etree._Element]]           # note 块序号 → 指向它的 <a>
    junk_docs: set[str]
    vertical: bool = False                              # 整本竖排（重建时要保留）
    horizontal_docs: set[str] = field(default_factory=set)   # 竖排书里原本横排的文件（版权页等）
    units: dict[int, dict] = field(default_factory=dict)   # 成组结构：编号 → {kind, level(A/B), …}
    alt_text: dict[str, str] = field(default_factory=dict)  # 用户采纳的图片描述：图片键 → alt
    suggestions: list[dict] = field(default_factory=list)  # 只给建议、不自动改的识别结果（C 级，04 各节「识别信号」）
    drop: set[str] = field(default_factory=set)         # 用户要删除的章节：标题块键（重建时按层级定范围）

    def counts(self) -> Counter:
        return Counter(b.role if b.role != 'heading' else f'h{b.level}' for b in self.blocks)

    def by_role(self, role: str) -> list[Block]:
        return [b for b in self.blocks if b.role == role]


def _norm(s: str) -> str:
    return re.sub(r'\s+', '', s or '')


def _local(tag) -> str:
    return tag.rsplit('}', 1)[-1] if isinstance(tag, str) else ''


# ---------- 类样式（简单层叠：.x / tag.x 选择器） ----------

def class_styles(book: Book) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for path in css_paths(book):
        css = book.files[path].decode('utf-8', 'replace')
        for rule in tinycss2.parse_stylesheet(css, skip_whitespace=True, skip_comments=True):
            if rule.type != 'qualified-rule':
                continue
            sel = tinycss2.serialize(rule.prelude).strip()
            decls = {}
            for d in tinycss2.parse_blocks_contents(rule.content, skip_whitespace=True, skip_comments=True):
                if d.type == 'declaration':
                    decls[d.lower_name] = tinycss2.serialize(d.value).strip().lower()
            for part in sel.split(','):
                m = re.fullmatch(r'\s*[a-z0-9]*\.([\w-]+)\s*', part, re.I)
                if m:
                    out.setdefault(m.group(1), {}).update(decls)
    return out


def is_vertical(book: Book) -> bool:
    """整本竖排：OPF 声明 primary-writing-mode，或样式表里 html/body 设了 vertical 书写方向。"""
    for m in book.opf.iterfind('opf:metadata/opf:meta', NS):
        if m.get('name') == 'primary-writing-mode' and 'vertical' in (m.get('content') or ''):
            return True
    for path in css_paths(book):
        css = book.files[path].decode('utf-8', 'replace')
        for rule in tinycss2.parse_stylesheet(css, skip_whitespace=True, skip_comments=True):
            if rule.type == 'qualified-rule':
                sel = tinycss2.serialize(rule.prelude).strip().lower()
                body = tinycss2.serialize(rule.content).lower()
                if re.fullmatch(r'(html|body)(\s*,\s*(html|body))*', sel) and re.search(r'writing-mode\s*:\s*vertical', body):
                    return True
    return False


def horizontal_docs(book: Book) -> set[str]:
    """竖排书里原本横排的文件（《13·67》的版权页：只链接不设竖排的样式表、<html class="hltr">）。
    按每个文件自己链接的样式表（含 @import）里 html/body 及其 class 的 writing-mode 计算；
    body 上没设就继承 html；都没设是横排（CSS 默认）。"""
    sheets: dict[str, list] = {}

    def rules(path: str, seen: tuple = ()) -> list:
        """样式表里设 writing-mode 的规则：[(选择器, 方向)]，按出现顺序，@import 的先展开。"""
        if path in sheets:
            return sheets[path]
        out = []
        if path in book.files and path not in seen:
            css = book.files[path].decode('utf-8', 'replace')
            for r in tinycss2.parse_stylesheet(css, skip_whitespace=True, skip_comments=True):
                if r.type == 'at-rule' and r.lower_at_keyword == 'import':
                    m = re.search(r'["\']([^"\']+)["\']|url\(\s*["\']?([^"\')]+)', tinycss2.serialize(r.prelude))
                    if m:
                        out += rules(Book.resolve(path, m.group(1) or m.group(2)), seen + (path,))
                elif r.type == 'qualified-rule':
                    m = re.findall(r'(?:^|;|\s)(?:-epub-|-webkit-)?writing-mode\s*:\s*([a-z-]+)', tinycss2.serialize(r.content).lower())
                    if m:
                        for sel in tinycss2.serialize(r.prelude).lower().split(','):
                            out.append((sel.strip(), m[-1]))
        sheets[path] = out
        return out

    def mode(tag: str, classes: set, rs: list) -> str | None:
        best, spec = None, -1
        for sel, val in rs:
            m = re.fullmatch(r'([a-z]*)((?:\.[\w-]+)*)', sel)
            if not m or (m.group(1) and m.group(1) != tag):
                continue
            cls = set(m.group(2).split('.')[1:])
            if not (m.group(1) or cls) or not cls <= classes:
                continue
            s = (1 if m.group(1) else 0) + 10 * len(cls)
            if s >= spec:
                best, spec = val, s
        return best

    out = set()
    for it in book.spine_items():
        if it.path not in book.files:
            continue
        try:
            root = book.tree(it.path).getroot()
        except etree.XMLSyntaxError:
            continue
        rs = []
        for link in root.iter(X + 'link'):
            if 'stylesheet' in (link.get('rel') or '') and link.get('href'):
                rs += rules(Book.resolve(it.path, link.get('href')))
        body = root.find(X + 'body')
        if body is None or not squash(''.join(body.itertext())):
            continue                                   # 只有图的页（固定版式扉页常不链样式表）：横竖排看不出，随全书
        html_mode = mode('html', set((root.get('class') or '').split()), rs)
        body_mode = mode('body', set((body.get('class') or '').split()), rs) if body is not None else None
        if not (body_mode or html_mode or 'horizontal').startswith('vertical'):
            out.add(it.path)
    return out


def _style_of(el, classes: dict) -> dict[str, str]:
    st = {}
    for c in (el.get('class') or '').split():
        st.update(classes.get(c, {}))
    for part in (el.get('style') or '').split(';'):
        if ':' in part:
            k, v = part.split(':', 1)
            st[k.strip().lower()] = v.strip().lower()
    return st


def _size_level(v: str) -> int | None:
    v = v.strip()
    if v in KEYWORD_SIZE:
        return KEYWORD_SIZE[v]
    if v == 'larger':
        return 4
    if v == 'smaller':
        return 2
    m = re.match(r'([\d.]+)\s*(em|rem|%)', v)
    if m:
        x = float(m.group(1)) / (100 if m.group(2) == '%' else 1)
        return 7 if x >= 2 else 6 if x >= 1.6 else 5 if x >= 1.3 else 4 if x >= 1.1 else 3 if x >= .95 else 2
    return None


def _visual(el, classes) -> tuple[int, bool, str]:
    """块的字号等级（取文字所在元素中最大的）、是否整块加粗、对齐方式。"""
    st = _style_of(el, classes)
    align = st.get('text-align', '')
    # 每段文字的字号取「离它最近的、声明了 font-size 的祖先」（层叠继承），块内取最大
    block_size = _size_level(st.get('font-size', ''))
    known = []
    for d in el.iter():
        if not isinstance(d.tag, str) or not (d.text or '').strip():
            continue
        lv, cur = None, d
        while cur is not None and lv is None:
            lv = _size_level(_style_of(cur, classes).get('font-size', ''))
            if cur is el:
                break
            cur = cur.getparent()
        known.append(lv or block_size)
    known = [k for k in known if k]
    tag = _local(el.tag)
    size = max(known) if known else ({'h1': 7, 'h2': 6, 'h3': 5, 'h4': 4}.get(tag, 3))
    text = _norm(''.join(el.itertext()))
    bold_text = _norm(''.join(t for b in el.iter(X + 'b', X + 'strong') for t in b.itertext()))
    bold = bool(text) and bold_text == text or st.get('font-weight', '') in ('bold', '700', '800', '900')
    return size, bold, align


# ---------- 块提取 ----------

_LEN = re.compile(r'^(-?[\d.]+)(em|rem|px|pt)?$')


def _length_em(v: str) -> float:
    """CSS 长度折成 em（px 按 16、pt 按 12 折；百分比随页宽、不可比，当 0）。"""
    m = _LEN.match(v.strip())
    if not m:
        return 0
    try:
        x = float(m.group(1))
    except ValueError:
        return 0
    if not m.group(2):
        return 0
    return x / {'em': 1, 'rem': 1, 'px': 16, 'pt': 12}[m.group(2)]


def _block_margins(st: dict, vertical: bool) -> tuple[float, float]:
    """块方向上的（段前, 段后）外边距，单位 em。竖排的段前在右、段后在左。"""
    parts = (st.get('margin') or '').split()
    full = (parts * 4)[:4] if len(parts) == 1 else \
        (parts * 2)[:4] if len(parts) == 2 else (parts + parts[1:2])[:4] if len(parts) == 3 else parts[:4]
    top, right, bottom, left = full if len(full) == 4 else ('0',) * 4
    if vertical:
        before = st.get('margin-block-start') or st.get('margin-right') or right
        after = st.get('margin-block-end') or st.get('margin-left') or left
    else:
        before = st.get('margin-block-start') or st.get('margin-top') or top
        after = st.get('margin-block-end') or st.get('margin-bottom') or bottom
    return max(_length_em(before), 0), max(_length_em(after), 0)


def _is_block(el) -> bool:
    return isinstance(el.tag, str) and el.tag in BLOCK_TAGS


def _has_block_child(el) -> bool:
    return any(_is_block(c) for c in el.iterdescendants())


_LEAD_WS = re.compile(r'^[ \t\r\n]*([\u3000\u00a0\u2002\u2003]+)')


def _indent_of(book: Book, el) -> float:
    """段首缩进字宽：还留在文字里的，或规范修复（TYP-001）删掉时记下的。"""
    from .rules.text import indent_width
    m = _LEAD_WS.match(''.join(el.itertext()))
    return indent_width(m.group(1)) if m else book.removed_indent.get(el, 0)


_BG_URL = re.compile(r'background(?:-image)?\s*:[^;]*?url\(\s*["\']?([^"\')]+)["\']?\s*\)', re.I)
_BG_MAX_TEXT = 40          # 背景上的字不超过一行标题，才算「整页图」（扉页、分册封面）


def _background_as_img(book: Book, doc: str, body) -> None:
    """整页图常写成 body/div 的内联背景图（<body style="background: url(cover.jpg)">），
    重建不保留内联样式，图会整张丢掉。页面上几乎没有文字时，在页末补一个 <img>，按普通插图输出。
    只认内联样式：样式表里的背景多是纹理、花边，不是内容。（只在重建前调用，改的树随后整体重写。）"""
    for el in [body] + [d for d in body.iter(X + 'div')]:
        m = _BG_URL.search(el.get('style') or '')
        if not m or len(squash(''.join(body.itertext()))) > _BG_MAX_TEXT:
            continue
        href = m.group(1).strip()
        if is_external(href) or Book.resolve(doc, href) not in book.files:
            continue
        if any(Book.resolve(doc, i.get('src') or '') == Book.resolve(doc, href) for i in body.iter(X + 'img')):
            continue
        etree.SubElement(body, X + 'img', {'src': href, 'alt': ''})


def extract_blocks(book: Book) -> list[Block]:
    classes = class_styles(book)
    vertical = is_vertical(book)
    removed_gap = book.removed_gap
    blocks: list[Block] = []
    for it in book.spine_items():
        if it.media_type != 'application/xhtml+xml' or it.path not in book.files or 'nav' in it.properties:
            continue
        root = book.tree(it.path).getroot()
        body = root.find(X + 'body')
        if body is None:
            continue
        _background_as_img(book, it.path, body)
        # 链接可能指向文件本身（body/html 上的 id），它们归属文件的第一块
        pending: list[str] = [x for x in (root.get('id'), body.get('id')) if x]
        gap = [False]
        after = [0.0]                                  # 上一块的段后外边距（同一文件内）

        def walk(el):
            for ch in el:
                if not isinstance(ch.tag, str):
                    continue
                if ch in removed_gap:                  # 前面原有空段，被规范修复删了
                    gap[0] = True
                if _is_block(ch) and (ch.tag in ATOMIC or not (ch.tag in CONTAINERS and _has_block_child(ch))
                                      and not _has_block_child(ch)):
                    text = squash(''.join(ch.itertext()))
                    ids = [ch.get('id')] if ch.get('id') else []
                    ids += [d.get('id') for d in ch.iterdescendants() if isinstance(d.tag, str) and d.get('id')]
                    size, bold, align = _visual(ch, classes)
                    has_media = any(isinstance(d.tag, str) and _local(d.tag) in ('img', 'svg', 'image')
                                    for d in ch.iter())
                    # 标题文字只写在 title 属性里（<h1 title="Ⅰ 书名"><img/></h1>、<h2 title="书名"><br/></h2>，
                    # 字画在图片或背景图上）：取 title 作标题文字，否则目录条目为空、甚至整个标题丢失
                    src_title = squash(ch.get('title') or '') if not text and ch.tag in HEADINGS else ''
                    if src_title:
                        text = src_title
                    if not text and not has_media and ch.tag not in ATOMIC:
                        pending.extend(ids)       # 空块（如 <p id=x/>）当锚点用
                        gap[0] = True
                        continue
                    mb, ma = _block_margins(_style_of(ch, classes), vertical)
                    blocks.append(Block(len(blocks), it.path, ch, text, pending + ids, size, bold, align,
                                        indent=_indent_of(book, ch), gap_before=gap[0],
                                        space_before=max(mb, after[0])))
                    after[0] = ma
                    if src_title:
                        blocks[-1].attrs['src_title'] = src_title
                        if has_media:            # 重建时文字写进图片 alt，正文里看不到：不按文字核对
                            blocks[-1].verify = ''
                    pending.clear()
                    gap[0] = False
                elif _is_block(ch):
                    if ch.get('id'):
                        pending.append(ch.get('id'))
                    walk(ch)
                else:
                    # 块外的行内元素：空锚点（<span id=x/>）、游离文字（少见，作为段落）、
                    # 或与段落并列放在容器里的图片（<div><img/><p>图注</p></div>）——图片必须成块，否则会丢
                    text = squash(''.join(ch.itertext()))
                    ids = [d.get('id') for d in ch.iter() if isinstance(d.tag, str) and d.get('id')]
                    has_media = any(isinstance(d.tag, str) and _local(d.tag) in ('img', 'svg', 'image')
                                    for d in ch.iter())
                    if not text and not has_media:
                        pending.extend(ids)
                    else:
                        size, bold, align = _visual(ch, classes)
                        blocks.append(Block(len(blocks), it.path, ch, text, pending + ids, size, bold, align))
                        pending.clear()
                        after[0] = 0
        walk(body)
    return blocks


# ---------- 角色判定 ----------

def _toc_targets(book: Book) -> dict[tuple[str, str], str]:
    out = {}
    for e in entries_from_ncx(book):
        out[(e.path, e.fragment)] = e.label
    navs = [i for i in book.manifest() if 'nav' in i.properties and i.path in book.files]
    if navs:
        root = book.tree(navs[0].path).getroot()
        for nav in root.iter(X + 'nav'):
            if nav.get('{%s}type' % NS['epub']) != 'toc':
                continue
            for a in nav.iter(X + 'a'):
                href = a.get('href', '')
                if href and not is_external(href):
                    out.setdefault((Book.resolve(navs[0].path, href), href.partition('#')[2]), _link_text(a))
    return out


def _image_paths(b) -> list[str]:
    """块里每张图（img 或 svg 的 image）的包内路径。"""
    out = []
    for d in b.el.iter():
        if isinstance(d.tag, str) and _local(d.tag) in ('img', 'image'):
            src = d.get('src') or d.get('{http://www.w3.org/1999/xlink}href') or d.get('href') or ''
            out.append(Book.resolve(b.doc, src.strip()) if src else '')
    return out


def _link_text(a) -> str:
    """目录条目的文字；<br/> 当一个全角空格（「最長的一日<br/>The Longest Day」不粘连）。"""
    a = copy.deepcopy(a)
    for br in a.iter(X + 'br'):
        br.tail = '　' + (br.tail or '')
    return re.sub(r'\s*　[\s　]*', '　', squash(''.join(a.itertext()))).strip(' 　')   # 连串空白并成一个全角空格


def _image_only(el) -> bool:
    """块里只有一张图（<img>，或 <svg> 里一个 <image>），没有文字。"""
    media = [d for d in el.iter() if isinstance(d.tag, str) and _local(d.tag) in ('img', 'image')]
    return len(media) == 1 and not squash(''.join(el.itertext()))


def _text_before(root, target) -> str:
    """root 里位于 target 之前的全部文字（按文档顺序；不按字面查找，避免「7」误认成「7月9日」的开头）。"""
    parts = []

    def walk(el) -> bool:
        if el is target:
            return True
        parts.append(el.text or '')
        for c in el:
            if isinstance(c.tag, str) and walk(c):
                return True
            parts.append(c.tail or '')
        return False
    walk(root)
    return ''.join(parts)


def _link_only(el) -> bool:
    """块里的文字全部在内部链接中（目录页的典型特征）。"""
    total = _norm(''.join(el.itertext()))
    linked = _norm(''.join(t for a in el.iter(X + 'a') if a.get('href') and not is_external(a.get('href'))
                           for t in a.itertext()))
    return bool(total) and total == linked


# ---------- 确认板：段落样式簇 ----------

# 用户可以整簇改的角色（确认板的选项）；chapter / section 是标题的两档
REASSIGNABLE = ('para', 'quote', 'center', 'right', 'heading', 'junk', 'meta', 'info')
# label：「标签＋内容」的标签（演职员表的职务、时间表的日期……），结构识别时与其后的内容组成 dl（04 4.10.3.12）
# subsection：条目式小标题（百科词条名），章内小节、不进目录、不拆文件；info：词条下的说明行（「首次出现：…」）
CLUSTER_ROLES = ('para', 'quote', 'center', 'right', 'chapter', 'section', 'subsection', 'meta', 'junk', 'label',
                 'info')


def cluster_key(b: Block) -> str:
    """段落样式簇：原元素、原类名、字号级、粗体、对齐、缩进相同的块归一簇（docs/设计说明.md §4）。"""
    return '|'.join((_local(b.el.tag), b.el.get('class') or '', f's{b.size}', 'b' if b.bold else '',
                     b.align, f'i{int(b.indent)}'))


def block_keys(blocks: list[Block]) -> dict[int, str]:
    """每块的稳定键（文件 + 文字摘要 + 同文第几次）：确认板上逐块的决定靠它对上。"""
    import hashlib
    seen: Counter = Counter()
    out = {}
    for b in blocks:
        base = f'{b.doc}:{hashlib.sha1(b.text.encode()).hexdigest()[:10]}'
        seen[base] += 1
        out[b.idx] = base if seen[base] == 1 else f'{base}#{seen[base]}'
    return out


def figure_images(book: Book, blocks: list[Block]) -> list[tuple[str, Block, object, str]]:
    """块级插图里的每张图：(稳定键, 所在块, img 元素, 包内路径)。大模型写描述与重建写 alt 用同一套键。"""
    seen: Counter = Counter()
    out = []
    for b in blocks:
        if b.role != 'figure':
            continue
        for img in b.el.iter():
            if not isinstance(img.tag, str) or _local(img.tag) != 'img' or not img.get('src'):
                continue
            path = Book.resolve(b.doc, img.get('src').strip())
            base = f'{b.doc}:{path}'
            seen[base] += 1
            out.append((base if seen[base] == 1 else f'{base}#{seen[base]}', b, img, path))
    return out


MATTERS = ('preface', 'foreword', 'introduction', 'prologue', 'epilogue', 'afterword', 'acknowledgments', 'appendix',
           'bibliography', 'glossary', 'dedication', 'epigraph', 'copyright')


def apply_block_roles(blocks: list[Block], heads: dict[str, str], matter: dict[str, str]) -> None:
    """确认板上逐块的决定：标题级别（part/chapter/section/subsection/para）与辅文类型。"""
    if not heads and not matter:
        return
    keys = block_keys(blocks)
    for b in blocks:
        k = keys[b.idx]
        role = heads.get(k)
        if role in ('part', 'chapter', 'section', 'subsection') and b.role in REASSIGNABLE + ('heading',):
            if b.role == 'heading':
                b.attrs['level0'] = b.level          # 原层级：降级的标题带着它下面的标题一起降（rebuild）
            b.role, b.level, b.attrs['force'] = 'heading', {'part': 1, 'chapter': 1}.get(role, 2), role
            b.reason = f'用户确认：{role}'
        elif role == 'para' and b.role == 'heading':
            if b.merged >= 0:
                blocks[b.merged].role = 'para'
                b.merged = -1
                b.verify = squash(''.join(b.el.itertext()))
            b.role, b.reason = 'para', '用户确认：不是标题'
        if matter.get(k) in MATTERS:
            b.attrs['matter'] = matter[k]


def heading_text(blocks: list[Block], b: Block) -> str:
    """标题的完整文字：章号、章名两块合并的，按输出顺序用全角空格连起来（与重建一致）。"""
    if b.merged < 0:
        return b.text
    other = blocks[b.merged]
    first, second = (b, other) if b.ordinal_first else (other, b)
    return f'{first.text}\u3000{second.text}'


def apply_titles(blocks: list[Block], titles: dict[str, str]) -> None:
    """确认板上改写的标题文字：重建时整行换成新文字（注号保留），文字校验按新文字核对。"""
    if not titles:
        return
    keys = block_keys(blocks)
    for b in blocks:
        t = titles.get(keys[b.idx])
        if not t or b.role != 'heading':
            continue
        b.attrs['title'] = t
        # 标题是图片、字只在 title 属性里：新文字写进图片 alt（图照常显示），正文里看不到，不按文字核对
        b.verify = '' if b.attrs.get('src_title') and b.el.find('.//' + X + 'img') is not None else t
        if b.merged >= 0:                     # 并入的章号（或章名）块已含在新文字里
            blocks[b.merged].verify = ''


def apply_cluster_roles(blocks: list[Block], clusters: dict[str, str]) -> None:
    """按用户在确认板上给的整簇角色改写块角色。"""
    if not clusters:
        return
    for b in blocks:
        role = clusters.get(cluster_key(b))
        if role is None or b.role not in REASSIGNABLE or role not in CLUSTER_ROLES:
            continue
        if b.merged >= 0 and role not in ('chapter', 'section', 'subsection'):    # 合并过的标题拆回两段
            other = blocks[b.merged]
            other.role, other.reason = 'para', '用户改为非标题'
            b.merged = -1
            b.verify = squash(''.join(b.el.itertext()))
        if role in ('chapter', 'section'):
            b.role, b.level, b.attrs['force'] = 'heading', 1 if role == 'chapter' else 2, role
        elif role == 'subsection':                    # 整簇设的是条目式小标题（04 4.3.8），不同于逐块指定的「小节」
            b.role, b.level, b.attrs['force'] = 'heading', 3, 'entry'
        else:
            b.role = role
        b.reason = f'用户确认：整簇改为 {role}'


def analyze(book: Book, decisions: dict | None = None) -> Analysis:
    """decisions：确认板上的用户决定（clusters 整簇角色、kinds/items 结构取舍），见 board.py。"""
    decisions = decisions or {}
    blocks = extract_blocks(book)
    toc = _toc_targets(book)
    cover = next((i.path for i in book.manifest() if 'cover-image' in i.properties), None)
    first_block_of_doc = {}
    for b in blocks:
        first_block_of_doc.setdefault(b.doc, b)
    blocks_in_doc = Counter(b.doc for b in blocks)

    # 1) 目录指向的块 → 标题候选
    def label_headings(targets: dict, src: str) -> None:
        openers = []
        for b in blocks:
            if b.role == 'heading':
                continue
            label = None
            for a in b.anchors:
                label = targets.get((b.doc, a)) or label
            if label is None and first_block_of_doc[b.doc] is b:
                label = targets.get((b.doc, ''))
            if label is not None and len(b.text) <= 60 and _norm(label)[:6] in _norm(b.text):
                b.role, b.reason = 'heading', f'{src}「{label[:20]}」指向此处'
            elif label and _opener_page(b, label):
                openers.append((b, label))
        # 目录指向一页整页图（日系书各部的扉页：「2 囚徒道義」画在图上）：图当标题，字取目录项，
        # 写进图片的替代文字；否则扉页图会挂到上一章末尾，目录也丢了这一级。
        # 各部扉页总是成套出现：同一目录里不到两个的（单独一张书名页、插页）不算
        if len(openers) >= 2:
            for b, label in openers:
                b.role, b.reason = 'heading', f'{src}「{label[:20]}」指向整页图（标题画在图上）'
                b.text = b.attrs['src_title'] = label
                b.verify = ''

    def _opener_page(b, label) -> bool:
        """整个文件只有这一张图、不是封面（6b 另有处理）、目录项不是书名页/版权页之类的辅文名，
        且后面紧接的不是另一张整页图（书名页→地图→彩页那样的连续图页）。"""
        if b.text or not _image_only(b.el) or blocks_in_doc[b.doc] != 1 or cover in _image_paths(b):
            return False
        if FRONT_PAGE_LABEL_RE.match(_norm(label)):
            return False
        nxt = blocks[b.idx + 1] if b.idx + 1 < len(blocks) else None
        return not (nxt is not None and nxt.role != 'heading' and not nxt.text and _image_only(nxt.el))

    for b in blocks:
        tag = _local(b.el.tag)
        if tag in ('h1', 'h2', 'h3', 'h4', 'h5', 'h6'):
            b.role, b.reason = 'heading', f'原有 <{tag}>'
            b.level = int(tag[1])
    label_headings(toc, '目录项')

    # 2) 书内目录页：标题是「目录/Contents」，其后到下一个标题前的全链接块
    in_toc = False
    for b in blocks:
        key = _norm(b.text).lower().replace('\u3000', '')
        if b.role == 'heading':
            if in_toc and _link_only(b.el):           # 目录页条目写成 <h4><a>…</a></h4>
                b.role, b.reason = 'toc', '目录页条目（链接型标题）'
                continue
            in_toc = key in TOC_TITLES or key.startswith('目录')
            if in_toc:
                b.role, b.reason = 'toc', '书内目录页标题'
            continue
        if key in TOC_TITLES:
            b.role, b.reason, in_toc = 'toc', '书内目录页标题', True
            continue
        if in_toc and (_link_only(b.el) or not b.text):
            b.role, b.reason = 'toc', '目录页条目'
        elif in_toc and len(b.text) <= 20 and (nxt := next((x for x in blocks[b.idx + 1:] if x.text), None)) \
                is not None and nxt.role != 'heading' and _link_only(nxt.el):
            b.role, b.reason = 'toc', '目录页里的分组行'     # 「第一部」+ 装饰图，后面接着还是目录条目
        else:
            in_toc = False

    # 2b) 书内目录页（成品里删掉）的链接也是目录：阅读器目录（nav/NCX）漏掉的，按它补认标题
    page_toc = {}
    for b in blocks:
        if b.role != 'toc':
            continue
        for a in b.el.iter(X + 'a'):
            href = a.get('href', '')
            if not href or is_external(href) or href.startswith('#') and not href[1:]:
                continue
            target = (Book.resolve(b.doc, href), href.partition('#')[2]) if not href.startswith('#') \
                else (b.doc, href[1:])
            if target in toc or target[0] == b.doc:
                continue
            label = _link_text(a)
            if label:
                page_toc.setdefault(target, label)
    if page_toc:
        label_headings(page_toc, '书内目录项')

    # 2c) 目录里单列的版权页（多在书末，前面没有标题）：从该文件开头另起一页、标版权页；
    #     否则会并进前一章（《13·67》的版权页并进了「後記．解說」末尾）
    for (doc, frag), label in list(toc.items()) + list(page_toc.items()):
        if frag or not re.match(r'^(版权|版權|copyright)', _norm(label), re.I):
            continue
        first = first_block_of_doc.get(doc)
        if first is not None and first.role not in ('heading', 'toc', 'cover'):
            first.attrs['own_page'] = True
            first.attrs.setdefault('matter', 'copyright')

    # 3) 「第一回」单独一个标题、紧挨着章名标题：合并成一个（04 §4.3，08 决策 D1）
    for b in blocks:
        if b.role != 'heading' or b.merged >= 0:
            continue
        nxt = blocks[b.idx + 1] if b.idx + 1 < len(blocks) else None
        if nxt is None or nxt.role != 'heading' or nxt.doc != b.doc or nxt.merged >= 0:
            continue
        a_ord, b_ord = bool(ORDINAL_ONLY_RE.match(b.text)), bool(ORDINAL_ONLY_RE.match(nxt.text))
        if a_ord == b_ord:                         # 两个都是章号、或都不是：不合并
            continue
        if b_ord:                                  # 章名在前、章号在后：只有章号后面不再紧跟标题时才向前合并
            after = blocks[nxt.idx + 1] if nxt.idx + 1 < len(blocks) else None
            if after is not None and after.role == 'heading' and after.doc == nxt.doc:
                continue                           # 这个章号属于后面的章名
        ordinal, title = (b, nxt) if a_ord else (nxt, b)
        b.merged, b.ordinal_first = nxt.idx, a_ord
        b.text = f'{ordinal.text}\u3000{title.text}'
        b.level = min(b.level, nxt.level) if b.level and nxt.level else (b.level or nxt.level)
        b.size = max(b.size, nxt.size)
        b.anchors = b.anchors + [x for x in nxt.anchors if x not in b.anchors]
        nxt.role, nxt.reason, nxt.anchors = 'heading-merged', f'并入标题「{b.text[:12]}」', []
        b.reason += '；章号与章名合并'

    # 4) 标题层级：按字号等级排序；无字号差异时「第X章」为 1 级
    heads = [b for b in blocks if b.role == 'heading']
    from_toc = [b for b in heads if b.reason.startswith(('目录项', '书内目录项'))]
    if from_toc:
        sizes = sorted({b.size for b in from_toc}, reverse=True)
        if len(sizes) > 1:
            for b in from_toc:
                b.level = min(sizes.index(b.size) + 1, 3)
        else:
            has_chapter = any(CHAPTER_RE.match(b.text) for b in from_toc)
            for b in from_toc:
                b.level = 1 if (not has_chapter or CHAPTER_RE.match(b.text)) else 2
    if heads:
        top = min(b.level for b in heads)
        for b in heads:
            b.level = max(1, b.level - top + 1)
        # 「第X章/回/卷」至少 3 个、比它们高的标题不超过 2 个（书名页、凡例之类）：它们才是章，提为一级
        chap = [b for b in heads if CHAPTER_RE.match(b.text)]
        if len(chap) >= 3 and len({b.level for b in chap}) == 1 and chap[0].level > 1:
            lv = chap[0].level
            if sum(1 for b in heads if b.level < lv) <= 2:
                for b in heads:
                    b.level = 1 if b.level <= lv else b.level - lv + 1

    # 5) 注释：短链接 [n] → 目标块以同一编号开头；或者注号与注文互相链接（注号只是数字也算，04 4.12.5）
    by_anchor = {(b.doc, a): b for b in blocks for a in b.anchors}
    noterefs: dict[int, list] = {}

    def links_back(target, doc, ref_id) -> bool:
        """注文开头有链接指回这个注号（前面只允许别的注号，如共用注文的「[1][2][3]」）。
        要求在开头，是为了分清方向：正文段落中间的注号也会被注文的回链指着，它不是注文。"""
        if not ref_id:
            return False
        for x in target.el.iter(X + 'a'):
            href = x.get('href') or ''
            if href.partition('#')[2] == ref_id and not is_external(href) and Book.resolve(target.doc, href) == doc:
                lead = _text_before(target.el, x)
                return bool(re.fullmatch(r'(\[\d{1,3}\]|［\d{1,3}］|\d{1,3}[.．]?|[①-⑳]|\s)*', lead))
        return False
    for b in blocks:
        if b.role == 'toc':
            continue
        for a in b.el.iter(X + 'a'):
            label = _norm(''.join(a.itertext()))
            href = a.get('href', '')
            if not href or is_external(href) or '#' not in href or len(label) > 6:
                continue
            # 标题里的链接多是目录式跳转；只有明确的注号（标了 noteref，或注号是一张图）才配对
            if b.role == 'heading' and 'noteref' not in (a.get('{%s}type' % NS['epub']) or '') \
                    and not (not label and a.find('.//' + X + 'img') is not None):
                continue
            target = by_anchor.get((Book.resolve(b.doc, href), href.partition('#')[2]))
            if target is None or target is b:
                continue
            labelled = NOTE_LABEL_RE.fullmatch(label or 'x') and _norm(target.text).startswith(label)
            # 注号是一张小图（<a href="#fn1" id="n1"><img alt="note1"/></a>）：没有文字，只认互相链接
            img_ref = not label and a.find('.//' + X + 'img') is not None
            mutual = (NOTE_LABEL_RE.fullmatch(label or 'x') or re.fullmatch(r'\d{1,3}[.．]?|\*{1,3}|†', label or 'x')
                      or img_ref) and links_back(target, b.doc, a.get('id'))
            if not (labelled or mutual):
                continue
            target.role, target.reason = 'note', f'被正文注号 {label or "（图片）"} 指向'
            # 注文开头的原编号（[1]、(1)、①…）重建时换成列表编号：文字校验按去掉编号后的文字核对
            m = NOTE_LABEL_RE.match(target.text)
            if m and target.verify is None:
                target.verify = target.text[m.end():].lstrip(' \u3000')
            noterefs.setdefault(target.idx, []).append(a)
            if img_ref:            # 重建时注号图换成编号：图片计数不算它（textcheck）
                b.attrs['noteref_imgs'] = b.attrs.get('noteref_imgs', 0) + sum(1 for _ in a.iter(X + 'img'))
    features = decisions.get('features') or {}
    if features.get('notes') is False:          # 按书选项：注释留在原处，注号与注文都按普通段落、链接照旧
        for idx in noterefs:
            blocks[idx].role, blocks[idx].reason = 'para', '按选项：注释留在原处'
        for b in blocks:
            b.attrs.pop('noteref_imgs', None)
        noterefs = {}
    # 配上的注号在重建时换成新编号：文字校验不算原注号的字（[n] 已由校验本身归一，裸数字注号要在这里去掉）
    ref_ids = {id(a) for refs in noterefs.values() for a in refs}
    for b in blocks:
        if b.role in ('toc', 'heading') or not any(id(a) in ref_ids for a in b.el.iter(X + 'a')):
            continue
        parts = []

        def walk(el):
            if id(el) in ref_ids:
                return
            parts.append(el.text or '')
            for c in el:
                if isinstance(c.tag, str):
                    walk(c)
                parts.append(c.tail or '')
        walk(b.el)
        b.verify = squash(''.join(parts))
    # 多段注：注释段之后、下一条注或标题之前，字号与注释相同的段落是续段（04 4.12.3.3）
    for b in blocks:
        if b.role != 'note':
            continue
        j = b.idx + 1
        while j < len(blocks):
            nb = blocks[j]
            if nb.doc != b.doc or nb.role != 'para' and nb.role != 'quote' or nb.size != b.size \
                    or not nb.text \
                    or NOTE_LABEL_RE.match(nb.text) or _norm(nb.text) in NOTE_TITLES:
                # 没有字的块（插图、「返回索引」小图标）不是注文续段
                break
            nb.role, nb.group, nb.reason = 'note-cont', b.idx, '注释的续段'
            j += 1
    for b in blocks:
        if b.role == 'para' and (_norm(b.text) in NOTE_TITLES or NOTE_HEAD_RE.match(_norm(b.text))):
            nxt = blocks[b.idx + 1] if b.idx + 1 < len(blocks) else None
            if nxt is not None and nxt.role == 'note':
                b.role, b.reason = 'note-head', '注释区小标题'

    # 6) 图、图注、资料来源
    for b in blocks:
        if b.role != 'para':
            continue
        if not b.text and any(_local(d.tag) in ('img', 'svg', 'image') for d in b.el.iter() if isinstance(d.tag, str)):
            b.role, b.reason = 'figure', '只含图片'
        elif _local(b.el.tag) == 'figure':
            b.role, b.reason = 'figure', '原有 <figure>'
    for b in blocks:
        if b.role != 'figure' or _local(b.el.tag) == 'figure':   # 原有 <figure> 自带图注，不再拼接
            continue
        # 图片与几段文字同在一个图片容器里（<div class="…image"><img/><p>题</p><p>说明</p></div>）：
        # 容器里图后的文字段都是图注（04 4.11.3.5：多段图注每段一个 p）
        box = b.el.getparent() if _local(b.el.tag) in ('img', 'svg') else None
        if box is not None and _local(box.tag) in ('div', 'figure') and \
                all(_local(c.tag) in ('img', 'svg', 'p', 'span', 'br') for c in box if isinstance(c.tag, str)):
            j = b.idx + 1
            while j < len(blocks) and blocks[j].el.getparent() is box and blocks[j].role == 'para':
                blocks[j].role, blocks[j].group, blocks[j].reason = 'caption', b.idx, '与图同在图片容器里的图注'
                j += 1
            if j > b.idx + 1:
                continue
        j = b.idx + 1
        if j < len(blocks) and blocks[j].role == 'para' and len(blocks[j].text) <= 80 and blocks[j].doc == b.doc and \
                (CAPTION_RE.match(blocks[j].text) or blocks[j].align == 'center' and blocks[j].size <= 3):
            blocks[j].role, blocks[j].group, blocks[j].reason = 'caption', b.idx, '紧跟图片的图注'
            j += 1
        if j < len(blocks) and blocks[j].role in ('para', 'quote') and SOURCE_RE.match(blocks[j].text) and \
                len(blocks[j].text) <= 120:
            blocks[j].role, blocks[j].group, blocks[j].reason = 'source', b.idx, '图后的资料来源'

    # 6b) 原书的封面页：重建会按 04 §4.14 另生成标准封面页，原来只放封面图的页面（或全书开头那张封面图）删去，
    #     否则会出现两个封面
    if cover:
        images = _image_paths
        is_cover = lambda b: b.role == 'figure' and images(b) and all(x == cover for x in images(b))
        docs_blocks: dict[str, list] = {}
        for b in blocks:
            docs_blocks.setdefault(b.doc, []).append(b)
        for doc, bs in docs_blocks.items():
            if all(is_cover(b) for b in bs):
                for b in bs:
                    b.role, b.reason = 'cover', '原书封面页（重建时另生成标准封面页）'
        first = next((b for b in blocks if b.role != 'cover'), None)
        if first is not None and is_cover(first) and first.idx < 3:
            first.role, first.reason = 'cover', '全书开头的封面图（重建时另生成标准封面页）'

    # 6c) 没用的装饰小图，删去：
    #   - 导航图标：整块只有图，图链到书内目录（「返回目录」箭头、放大镜）；目录页删掉后点不了
    #   - 分隔小图：同一张图不带链接、单独成段、全书反复出现，前后都是正文（场景之间的小雨伞）
    gone_roles = ('toc', 'junk')
    anchor_block = {(b.doc, a): b for b in blocks for a in b.anchors}
    doc_blocks: dict[str, list] = {}
    for b in blocks:
        doc_blocks.setdefault(b.doc, []).append(b)

    def img_srcs(b):
        return [Book.resolve(b.doc, i.get('src') or '') for i in b.el.iter(X + 'img')]

    def dead_nav(b) -> bool:
        """块里只有图、每张图都链到已删除的内容（目录条目、整份删掉的目录文件、删掉的图标）。"""
        imgs = list(b.el.iter(X + 'img'))
        links = [next((a for a in i.iterancestors() if a.tag == X + 'a'), None) for i in imgs]
        if not imgs or any(a is None or not a.get('href') or is_external(a.get('href')) for a in links):
            return False
        for a in links:
            href = a.get('href')
            path, frag = Book.resolve(b.doc, href), href.partition('#')[2]
            t = anchor_block.get((path, frag)) if frag else None
            if t is not None and t.role in gone_roles:
                continue
            if (not frag or t is None) and path in doc_blocks and \
                    all(x.role in gone_roles for x in doc_blocks[path]):
                continue
            return False
        return True

    def mark_dead_nav() -> None:
        changed = True
        while changed:                     # 删掉一个图标可能让另一份文件整份变空，再看一轮
            changed = False
            for b in blocks:
                if b.role not in gone_roles + ('heading', 'note') and not b.text and dead_nav(b):
                    b.role, b.reason = 'junk', '链到已删目录的导航图标'
                    changed = True
    mark_dead_nav()
    lone = [b for b in blocks if b.role == 'figure' and not b.text and _local(b.el.tag) != 'figure'
            and len(img_srcs(b)) == 1 and b.el.find('.//' + X + 'a') is None
            and not any(x.group == b.idx for x in blocks[b.idx + 1:b.idx + 2])]
    uses = Counter(img_srcs(b)[0] for b in lone)

    def between_text(b) -> bool:
        prev = blocks[b.idx - 1] if b.idx else None
        nxt = blocks[b.idx + 1] if b.idx + 1 < len(blocks) else None
        return prev is not None and prev.role == 'para' and prev.text != '' and \
            nxt is not None and nxt.role in ('para', 'center') and nxt.text != ''
    seps = {src for src, n in uses.items()
            if n >= 5 and sum(between_text(b) for b in lone if img_srcs(b)[0] == src) >= 0.8 * n}
    for b in blocks:
        if b.role == 'figure' and not b.text and _local(b.el.tag) != 'figure' and b.el.find('.//' + X + 'a') is None \
                and len(img_srcs(b)) == 1 and img_srcs(b)[0] in seps:
            b.role, b.reason = 'junk', '反复出现的分隔小图'
            for c in blocks[b.idx + 1:b.idx + 3]:   # 被当成图注的短行（「本集·完」）：图删了，字留下
                if c.group == b.idx and c.role == 'caption':
                    c.role, c.group, c.reason = 'center', -1, '分隔小图后的居中短行'
    mark_dead_nav()                        # 分隔图删掉后，链向它们所在页的图标也失效了

    # 7) 广告文件：整份文件多数块是引流内容
    junk_docs = set()
    per_doc = Counter(b.doc for b in blocks)
    junk_hits = Counter(b.doc for b in blocks if JUNK_RE.search(b.text))
    for doc, n in per_doc.items():
        if n <= 40 and junk_hits[doc] >= max(2, n * 0.3):
            junk_docs.add(doc)
    for b in blocks:
        if b.doc in junk_docs:
            b.attrs['pre_junk'] = b.role          # 用户在确认板上选「保留」时还原
            b.role, b.reason = 'junk', '引流/广告页'

    # 8) 其他：列表项、版权页、对齐短行、引文
    section = ''
    for b in blocks:
        if b.role == 'heading':
            section = _norm(b.text)
            continue
        if b.role != 'para':
            continue
        if BULLET_RE.match(b.text):
            b.role, b.reason = 'bullet', '以项目符号开头'
        elif section.startswith(COPYRIGHT_TITLES) and META_RE.match(b.text) and len(b.text) <= 80:
            b.role, b.reason = 'meta', '版权页键值行'
        elif b.align == 'right' and len(b.text) <= 40:
            b.role, b.reason = 'right', '右对齐短行'
        elif b.align == 'center' and len(b.text) <= 40:
            b.role, b.reason = 'center', '居中短行'
        elif _local(b.el.tag) in ('table', 'pre', 'math', 'hr') or (_local(b.el.tag) == 'div' and b.el.find('.//' + X + 'table') is not None):
            b.role, b.reason = 'keep', f'<{_local(b.el.tag)}> 原样保留'
        elif _local(b.el.tag) == 'blockquote':
            b.role, b.reason = 'quote', '原有 <blockquote>'
        elif any(a.tag == X + 'blockquote' for a in b.el.iterancestors()):
            # blockquote 里套着若干 <p>（引的歌、诗、报纸文章、公告）：每段都是引文，不能当正文
            b.role, b.reason = 'quote', '原有 <blockquote> 里的段落'
    # 原书正文与章末注释之间的分隔线：注释搬到书末后，这条线就孤零零留在章末，删去
    for b in blocks:
        if _local(b.el.tag) != 'hr' or b.role not in ('keep', 'para'):
            continue
        nxt = next((x for x in blocks[b.idx + 1:] if x.doc == b.doc and x.role != 'heading-merged'), None)
        if nxt is not None and nxt.role in ('note', 'note-head') and noterefs:
            b.role, b.reason = 'note-sep', '章末注释前的分隔线（注释已移到书末）'
    if features.get('toc_page') is False:       # 按书选项：保留书内目录页，条目按普通段落（链接改指新文件）
        for b in blocks:
            if b.role == 'toc':
                b.role, b.reason = 'para', '按选项：保留书内目录页'
    apply_cluster_roles(blocks, decisions.get('clusters') or {})
    apply_block_roles(blocks, decisions.get('heads') or {}, decisions.get('matter') or {})
    apply_titles(blocks, decisions.get('titles') or {})
    an = Analysis(blocks, toc, noterefs, junk_docs, is_vertical(book))
    if an.vertical:
        an.horizontal_docs = horizontal_docs(book)
    an.alt_text = {k: v for k, v in (decisions.get('alts') or {}).items() if isinstance(v, str)}
    an.drop = {k for k, v in (decisions.get('drop') or {}).items() if v is True}
    # 9) 成组结构：诗歌、书信、列表、条文、插图目录、表题表注、术语表（structures.py），再按用户取舍
    from .structures import detect
    detect(book, an, decisions)
    return an
