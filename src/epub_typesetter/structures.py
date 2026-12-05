"""成组结构识别（M2，guide/04 §4.7–4.11、4.13、4.19 的「识别信号」）。

在 semantic.analyze 判完单块角色之后运行，给块打上 unit（组号）与 part（组内角色）：

  诗歌 poem        A：原书已标诗（class 含 poem/stanza/verse，或 z3998:poem 等）；
                   B：规整五言、七言，合计 ≥4 句，前有引出语（以冒号结尾）或诗题；
                   其余规整句只记建议（C）。
  书信 letter      称谓 + 祝颂语/署名/日期中至少一项（B）。
  列表 ol          阿拉伯数字序号段连续 ≥3 且序号连续（B）；dl 原样恢复为定义列表。
  项、条文         中文序号段（（一）、一、、①）→ p.item；「第X条」→ p.article（A）。
  插图/表格目录    标题命中且 ≥3 条（A）。
  表题、表注       紧贴表格的「表X…」「注：」段。
  术语表           原书 dl 在术语表标题下 → dl.glossary；「词：释义」成行文本只建议。
  剧本对白         只建议（C，04 §4.9 识别信号）。
  广告             整页广告（semantic 第 7 步判定）列为结构，默认删除、可逐页保留；
                   夹在正文里的零散广告行只建议（C）。

置信度只有 A、B 自动改写；C 写进 Analysis.suggestions，由报告展示、用户确认。

确认板（board.py）：每个结构与建议有稳定的 key（类别 + 文件 + 首块文字摘要 + 序号），
用户的取舍在 apply_decisions 里落地——拒绝的结构还原成原角色，接受的建议按模板改写。
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter

from .book import NS, Book
from .rules.text import indent_width
from .xhtml import X

EPUB_TYPE = '{%s}type' % NS['epub']
PUNCT = '，。？！；、：'
_WS = ' \u3000\u00a0\u2002\u2003'
_QUOTES = '“”‘’「」『』"\''
_NOTE_TAIL = re.compile(r'(\[\d{1,3}\]|［\d{1,3}］|〔\d{1,3}〕|[①-⑳]|\d{1,3})+$')
POEM_HINT = re.compile(r'poem|stanza|verse|shige|shici|\bshi\b|\bci\b|gatha', re.I)
INTRO_END = re.compile(r'[：:]\s*$')

SALUTATION = re.compile(r'^[^，。！？；\s]{1,16}[：:]$')
# 信纸框里的称谓：冒号或破折号结尾的短行；「亲爱的罗恩，还有哈利，如果你也在：」「亲爱的哈利，」也算
BOX_SALUTATION = re.compile(r'^[^，。！？；\s：:—]{1,16}([：:]|——)$|^(亲爱的|尊敬的|敬爱的)[^。！？]{1,20}[：:，,]$')
ADDRESS = re.compile(r'^(亲爱的|尊敬的|敬爱的)|先生|兄|弟|姊|姐|妹|君|女士|夫人|小姐|同志|老师|教授|吾儿|儿|爸|妈|父亲|母亲|'
                     r'大人|院长|校长|足下|左右|赐鉴|钧鉴|台鉴|惠鉴|大鉴|雅鉴|如晤|见字|吾爱|宝贝|阁下|诸位|同学')
VALEDICTION = re.compile(r'^(此致|专此|匆此|即颂|顺颂|并颂|敬颂|此布|谨此|肃此|草此|余容|祝你|祝您|祝)')
CLOSING = re.compile(r'^(敬礼|道安|日安|时祺|近安|大安|台安|文安|研安|教安|著安|春安|夏安|秋安|冬安|俪安|近祺|旅安|'
                     r'健康|平安|快乐|顺利|安好)[！!。]?$')
SIGN_WORD = re.compile(r'(谨上|敬上|顿首|拜上|手书|手启|启上|谨启|谨颂|敬启|上$|启$|拜$)')
DATE = re.compile(r'^(\d{4}年)?\d{1,2}月\d{1,2}日$|^([〇一二三四五六七八九十零]+年)?[一二三四五六七八九十]+月[一二三四五六七八九十廿卅]+日$')
SPEECH = re.compile(r'说|道|问|曰|笑|喊|叫|答|写|告诉|表示|指出|认为|如下|是')
POSTSCRIPT = re.compile(r'^(又及|再启|再及|追启|再者|附[：:]|附言|P\.?\s?S)')

OL_NUM = re.compile(r'^(\d{1,3})[.．、)）](?!\d)\s*')
CN_ITEM = re.compile(r'^(（[一二三四五六七八九十]+）|\([一二三四五六七八九十]+\)|[一二三四五六七八九十]+、|[①-⑳])')
ARTICLE = re.compile(r'^(第[0-9零〇一二三四五六七八九十百千]+条)[ \t　]*')
LOI_TITLE = re.compile(r'^(插图|图片|图版|彩图|图)(目录|目次|索引|一览)$')
LOT_TITLE = re.compile(r'^(表格|表)(目录|目次|索引|一览)$')
GLOSSARY_TITLE = re.compile(r'^(术语表|名词解释|词汇表|译名对照表?|人名对照表?|名词对照表?|术语)$')
TABLE_CAPTION = re.compile(r'^(表|table)\s*[\d一二三四五六七八九十]', re.I)
TABLE_NOTE = re.compile(r'^注[：:]')
DIALOGUE = re.compile(r'^([^，。！？：:\s（(“”「」]{1,10})[：:　]\S')   # 名字长度再由 _speaker 的 longest 限
STAGE = re.compile(r'[（(〔［].+[）)〕］]')
NAME_ONLY = re.compile(r'^[^\s，。！？：:；、“”「」（）()…—!?,.·]{1,10}$')   # 单独一行、没有标点的角色名
STAGE_OPEN = re.compile(r'^[〔［]')            # 只有开括号的整段说明（〔〕［］只用于说明；（）开头常是台词里的动作，不算）
# 字间加全角空格对齐的两三字角色名：「哈　利　詹姆，别再说了。」
SPACED_NAME = re.compile(r'^((?:[^\s，。！？：:（(“”「」〔［]　){1,2}[^\s，。！？：:（(“”「」〔［])　(?=\S)')
TERM_LINE = re.compile(r'^([^，。！？：:\s]{1,12})[：:—]+\S')

PLAIN = ('para', 'quote', 'center', 'right')
LISTABLE = ('para', 'quote')                 # 引文里的序号段同样成列表


def _vtext(b) -> str:
    """块的期望文字：已去掉配上的注号（semantic 第 5 步设的 verify），否则原文。"""
    return b.verify if b.verify is not None else b.text


def _ref_labels(ctx, el) -> list[str]:
    return [''.join(a.itertext()) for a in el.iter(X + 'a') if id(a) in ctx.ref_ids]


def _local(el) -> str:
    return el.tag.rsplit('}', 1)[-1] if isinstance(el.tag, str) else ''


def _clean(t: str) -> str:
    return re.sub(r'[\s　]', '', t).strip(_QUOTES)


def classical_len(t: str) -> int:
    """规整诗句：去掉引号、注号后按标点切成分句，各分句同为 5 或 7 字，1–4 个分句。返回分句字数，否则 0。"""
    t = _NOTE_TAIL.sub('', _clean(t))
    clauses = [c for c in re.split('[，。？！；：]', t) if c]     # 诗句里不用顿号；带顿号的多半是散文
    if '、' in t or not clauses or len(clauses) > 4 or not re.search('[，。？！；]$', t):
        return 0
    lens = {len(c) for c in clauses}
    if len(lens) != 1 or lens.pop() not in (5, 7):
        return 0
    if not all(re.fullmatch(r'[㐀-鿿豈-﫿]+', c) for c in clauses):
        return 0
    return len(clauses[0])


def clause_count(t: str) -> int:
    return len([c for c in re.split(f'[{PUNCT}]', _NOTE_TAIL.sub('', _clean(t))) if c])


def br_lines(el) -> list[str]:
    """块内按 <br/> 切出的各行文字（空行用空串表示，节界）。"""
    lines, cur = [], [el.text or '']
    for d in el.iterdescendants():
        if not isinstance(d.tag, str):
            continue
        if d.tag == X + 'br':
            lines.append(''.join(cur))
            cur = []
        elif d.text:
            cur.append(d.text)
        if d.tail:
            cur.append(d.tail)
    lines.append(''.join(cur))
    return [re.sub(r'[ \t\r\n]+', ' ', x).strip(' ') for x in lines]


def _hint(el) -> bool:
    cur, k = el, 0
    while cur is not None and k < 3 and isinstance(cur.tag, str):
        if POEM_HINT.search(cur.get('class') or '') or re.search(r'z3998:(poem|verse|song|hymn)', cur.get(EPUB_TYPE) or ''):
            return True
        cur, k = cur.getparent(), k + 1
    return False


class _Ctx:
    def __init__(self, book: Book, an, decisions: dict | None = None):
        self.book, self.an, self.blocks = book, an, an.blocks
        self.decisions = decisions or {}         # 确认板的决定：可复核的框（引文框、书信框）登记时当场生效
        self.next_unit = 0
        self._main: dict[str, tuple[str, float]] = {}
        self._keys: Counter = Counter()
        self.orig = {b.idx: b.role for b in an.blocks}       # 识别前的角色：用户拒绝某个结构时还原
        self.ref_ids = {id(a) for refs in an.noterefs.values() for a in refs}

    def key(self, kind: str, b) -> str:
        """稳定键：同一本原书每次分析都一样，确认板的决定靠它对上。"""
        base = f'{kind}:{b.doc}:{hashlib.sha1(b.text.encode()).hexdigest()[:8]}'
        self._keys[base] += 1
        return base if self._keys[base] == 1 else f'{base}#{self._keys[base]}'

    def unit(self, kind: str, first=None, **info) -> int:
        u = self.next_unit
        self.next_unit += 1
        self.an.units[u] = {'kind': kind, 'key': self.key(kind, first) if first is not None else f'{kind}:{u}', **info}
        return u

    def suggest(self, kind: str, b, text: str, blocks: list | None = None, **data) -> None:
        """C 级建议。给了 blocks 的可以在确认板上勾选执行，否则只是提示。"""
        self.an.suggestions.append({'kind': kind, 'doc': b.doc, 'text': text, 'key': self.key(f's-{kind}', b),
                                    'actionable': blocks is not None,
                                    'blocks': [x.idx for x in blocks or []], **data})

    def main_class(self, doc: str) -> str:
        if doc not in self._main:
            cls = Counter(b.el.get('class') or '' for b in self.blocks if b.doc == doc and b.role == 'para')
            ind = Counter(b.indent for b in self.blocks if b.doc == doc and b.role == 'para')
            self._main[doc] = (cls.most_common(1)[0][0] if cls else '', ind.most_common(1)[0][0] if ind else 0)
        return self._main[doc][0]

    def main_indent(self, doc: str) -> float:
        self.main_class(doc)
        return self._main[doc][1]

    def nxt(self, b, k=1):
        j = b.idx + k
        return self.blocks[j] if 0 <= j < len(self.blocks) and self.blocks[j].doc == b.doc else None


_GONE = {'toc', 'note-head', 'junk', 'cover', 'dropped', 'note-sep'}   # 重建时删掉的角色（同 rebuild.REMOVED_ROLES）


# ---------- 诗歌 ----------

def _poem_lines(b) -> list[tuple[str, float]]:
    """一块里的诗行 (文字, 缩进字宽)：有 <br/> 按 br 切，否则整块一行。空串表示节界。"""
    if b.el.find('.//' + X + 'br') is None:
        return [(b.text.strip(_WS), b.indent)]
    out = []
    for ln in br_lines(b.el):
        m = re.match(r'^[\u3000\u00a0\u2002\u2003]+', ln)
        w = indent_width(m.group(0)) if m else 0
        out.append((ln.strip(_WS), w))
    while out and not out[-1][0]:
        out.pop()
    while out and not out[0][0]:
        out.pop(0)
    return out


def _poem_title(ctx, first) -> tuple:
    """诗前的诗题、作者块（可无）。"""
    title = author = None
    prev = ctx.nxt(first, -1)
    if prev is not None and prev.role in PLAIN and prev.unit < 0 and len(prev.text) <= 8 \
            and re.fullmatch(r'[〔［\[(（]?[一-鿿]{0,3}[〕］\])）]?[一-鿿·]{2,5}', prev.text) \
            and (prev.align in ('center', 'right') or prev.size < 3):
        author, prev = prev, ctx.nxt(prev, -1)
    if prev is not None and prev.role in PLAIN and prev.unit < 0 and len(prev.text) <= 16 \
            and not re.search(r'[，。！？；：:]', prev.text) \
            and (prev.align == 'center' or prev.bold or re.fullmatch(r'《[^》]+》|（[一二三四五六七八九十]+）|其[一二三四五六七八九十]+',
                                                                    prev.text)):
        title = prev
    if title is None:
        author = None          # 只有作者行、没有诗题：多半是正文短行，不认
    return title, author


def detect_poems(ctx: _Ctx) -> None:
    blocks = ctx.blocks
    i = 0
    while i < len(blocks):
        b = blocks[i]
        if b.role not in PLAIN or b.unit >= 0:
            i += 1
            continue
        hinted = _hint(b.el)
        lines = _poem_lines(b)
        L = {classical_len(t) for t, _ in lines if t} if lines else set()
        if not hinted and (len(L) != 1 or 0 in L):
            i += 1
            continue
        # 连续的诗行块：同一文件、同为原书标诗，或同字数规整句
        run = [b]
        j = i + 1
        while j < len(blocks):
            c = blocks[j]
            if c.doc != b.doc or c.role not in PLAIN or c.unit >= 0:
                break
            cl = _poem_lines(c)
            if hinted:
                if not _hint(c.el):
                    break
            else:
                cL = {classical_len(t) for t, _ in cl if t}
                if cL != L:
                    break
            run.append(c)
            j += 1
        n_clauses = sum(clause_count(t) for c in run for t, _ in _poem_lines(c) if t)
        title, author = _poem_title(ctx, run[0])
        prev = ctx.nxt(run[0], -1) if title is None else ctx.nxt(title, -1)
        while prev is not None and prev.role in ('figure', 'caption', 'source'):   # 引出语与诗之间夹了插图
            prev = ctx.nxt(prev, -1)
        intro = prev is not None and (bool(INTRO_END.search(prev.text)) or prev.role == 'poem')
        # 原书给诗行单独的样式：类名不同于本文件正文的主流类名，或缩进比正文深
        styled = all((c.el.get('class') or '') != ctx.main_class(c.doc) for c in run) or \
            all(c.indent > ctx.main_indent(c.doc) for c in run)
        if hinted:
            level = 'A'
        elif n_clauses >= 4 and (intro or title is not None or styled):
            level = 'B'
        else:
            if n_clauses >= 4:
                ctx.suggest('poem', b, f'疑似诗歌（规整{next(iter(L))}言，前无引出语或诗题）：{b.text[:30]}', run,
                            title=title.idx if title is not None else None)
            i = j
            continue
        make_poem(ctx, run, title, author, level, hinted)
        i = j


VERSE_BREAK = re.compile(r'([，、；,;]|[^。！？…”」』）)\.!?：:])$')   # 诗句断行：逗号类结尾或句末无标点


def detect_quoted_verse(ctx: _Ctx) -> None:
    """原书 blockquote 里一句一段的歌、诗（分院帽的歌、校歌、谜语诗）：句子长短不一、不像古诗那样字数整齐，
    detect_poems 认不出。同一个 blockquote 里连续的短句，多数在逗号处断行，就排成引诗（04 §4.7）。
    报纸文章、公告是长段落，不会被认作诗。"""
    blocks = ctx.blocks

    def quote_box(b):
        q = next((a for a in b.el.iterancestors() if a.tag == X + 'blockquote'), None)
        if q is None or any('letter' in (a.get('class') or '') for a in q.iterancestors()):
            return None
        return (b.doc, q.getroottree().getpath(q))
    i = 0
    while i < len(blocks):
        b = blocks[i]
        key = quote_box(b) if b.role == 'quote' and b.unit < 0 and b.text and 'letter_box' not in b.attrs else None
        if key is None:
            i += 1
            continue
        run, j = [b], i + 1
        while j < len(blocks) and blocks[j].role == 'quote' and blocks[j].unit < 0 and blocks[j].text \
                and 'letter_box' not in blocks[j].attrs and quote_box(blocks[j]) == key:
            run.append(blocks[j])
            j += 1
        lens = [len(_clean(c.text)) for c in run]
        breaks = sum(1 for c in run if VERSE_BREAK.search(_clean(c.text)))
        spoken = any(c.text.lstrip().startswith(('“', '「', '"')) for c in run)   # 引号开头：说话、广播，不是诗
        # （用原文判断：_clean 会去掉引号）
        verse = max(lens) <= 30 and sum(lens) / len(lens) <= 20 and (
            len(run) >= 4 and breaks >= 0.4 * len(run) or                      # 多数在逗号处断行
            len(run) >= 2 and max(lens) <= 16 and breaks >= 0.5 * len(run) or
            not spoken and len(run) >= 4 and max(lens) <= 20 and max(lens) - min(lens) <= 8 or   # 句句长短相近
            not spoken and len(run) in (2, 3) and max(lens) <= 18)            # 两三句的短诗（谜语）
        if verse:
            u = make_poem(ctx, run, None, None, 'B')
            prev = ctx.nxt(run[0], -1)
            if prev is not None and re.search(r'唱|歌', prev.text[-20:]):     # 「帽子开始唱起来：」：是歌（04 4.7.4.1）
                ctx.an.units[u]['type'] = 'z3998:song'
        i = j


def make_poem(ctx: _Ctx, run: list, title, author, level: str, hinted: bool = False) -> int:
    """把一串诗行块（及可选的诗题、作者、出处）定为一首诗（04 §4.7）。"""
    all_lines = [(t, w) for c in run for t, w in _poem_lines(c)]
    texts = [t for t, _ in all_lines if t]
    base = min((w for t, w in all_lines if t), default=0)
    indents = [min(3, int(-(-(w - base) // 2))) if t else 0 for t, w in all_lines]
    # 八行以上的诗里只有一行带缩进：原书的排版失误，不是格式，去掉（04 4.7.2.12）
    if len(indents) >= 8 and sum(1 for x in indents if x) == 1:
        indents = [0] * len(indents)
    lens = [len(_clean(t)) for t in texts]
    cls = ' '.join((c.el.get('class') or '') for c in run).lower()
    if any(indents) or 'left' in cls:
        layout = 'poem-left'
    elif 'center' in cls or (len(texts) >= 2 and max(lens) - min(lens) <= 1 and max(lens) <= 20):
        layout = 'poem-center'
    else:
        layout = 'poem-left'
    whole = title is not None or hinted or len(texts) >= 4
    attribution = None
    after = ctx.nxt(run[-1])
    if after is not None and after.role in PLAIN and after.unit < 0 and len(after.text) <= 40 \
            and re.match(r'^[—－-]{1,2}', after.text):
        attribution = after
    u = ctx.unit('poem', run[0], level=level, layout=layout, type='z3998:poem' if whole else 'z3998:verse',
                 container='div' if title is not None else 'blockquote', lines=len(texts))
    k = 0
    for c in run:
        c.role, c.unit, c.part = 'poem', u, 'lines'
        n = len(_poem_lines(c))
        c.attrs['indents'] = indents[k:k + n]
        c.reason = f'诗歌（{level}）'
        if n > 1 or c.el.find('.//' + X + 'br') is not None:   # 按 br 拆行后，行首缩进空格去掉
            v = ''.join(t for t, _ in _poem_lines(c))
            for lab in _ref_labels(ctx, c.el):               # 配上的注号会换成新编号
                i = v.rfind(lab)
                v = v[:i] + v[i + len(lab):] if i >= 0 else v
            c.verify = v
        k += n
    for blk, part in ((title, 'title'), (author, 'author'), (attribution, 'attribution')):
        if blk is not None:
            blk.role, blk.unit, blk.part, blk.reason = 'poem', u, part, f'诗歌的{part}'
    return u


# ---------- 书信 ----------

def _salutation(b) -> bool:
    return b.role in PLAIN and b.unit < 0 and bool(SALUTATION.match(b.text)) and bool(ADDRESS.search(b.text)) \
        and not SPEECH.search(b.text)


def detect_letters(ctx: _Ctx) -> None:
    blocks = ctx.blocks
    para_cls = Counter((b.doc, b.el.get('class') or '') for b in blocks if b.role == 'para')
    for b in blocks:
        if not _salutation(b):
            continue
        # 多行称谓：紧挨在前的无标点短行（「骝先先生院长」「企孙、毅侯两兄」「赐鉴：」）
        head = [b]
        p = ctx.nxt(b, -1)
        while p is not None and p.role in PLAIN and p.unit < 0 and len(p.text) <= 12 \
                and not re.search(r'[，。！？；：:]', p.text) and len(head) < 3:
            head.insert(0, p)
            p = ctx.nxt(p, -1)
        if len(head) > 1 and not ADDRESS.search(''.join(x.text for x in head[:-1])):
            head = [b]
        # 往后找信尾：祝颂语、署名、日期
        tail: dict[int, str] = {}
        body: list = []
        c = ctx.nxt(b)
        steps = 0
        last_val = None
        while c is not None and steps < 40 and c.role not in ('heading',) and c.unit < 0:
            t = c.text
            if c.role in _GONE:                        # 要删掉的块（失效导航图标等）不当署名，跳过
                c = ctx.nxt(c)
                steps += 1
                continue
            if len(t) <= 14 and VALEDICTION.match(t):
                tail[c.idx], last_val = 'valediction', c
            elif last_val is not None and c.idx == last_val.idx + 1 and len(t) <= 8 and \
                    (CLOSING.match(t) or not re.search(r'[，。；]', t)):
                tail[c.idx] = 'closing'
            elif len(t) <= 14 and DATE.match(t.replace(' ', '')):
                tail[c.idx] = 'date'
            elif len(t) <= 24 and (SIGN_WORD.search(t) or c.align == 'right' or c.role == 'right') \
                    and not re.search(r'[。！？]$', t):
                tail[c.idx] = 'signature'
            elif tail:
                break                                  # 信尾之后又是正文：信结束
            elif c.role in PLAIN:
                body.append(c)
            else:
                break
            c = ctx.nxt(c)
            steps += 1
        if not tail or not body or not ({'valediction', 'signature', 'date'} & set(tail.values())):
            continue
        end = blocks[max(tail)]
        # 附言：信尾之后以「又及」等开头，或与信正文同一个原书类名（且不是本文件正文的主流类名）
        body_cls = Counter(x.el.get('class') or '' for x in body).most_common(1)[0][0]
        main_cls = max(((n, k[1]) for k, n in para_cls.items() if k[0] == b.doc), default=(0, ''))[1]
        ps = []
        c = ctx.nxt(end)
        while c is not None and c.role in PLAIN and c.unit < 0 and len(ps) < 5:
            if POSTSCRIPT.match(c.text) or (body_cls and body_cls != main_cls and (c.el.get('class') or '') == body_cls):
                ps.append(c)
                c = ctx.nxt(c)
            else:
                break
        u = ctx.unit('letter', head[0], level='B')
        for x in head:
            x.role, x.unit, x.part = 'letter', u, 'salutation' if x is b else 'salutation-pre'
        for x in body:
            x.role, x.unit, x.part = 'letter', u, 'body'
        for idx, part in tail.items():
            blocks[idx].role, blocks[idx].unit, blocks[idx].part = 'letter', u, part
        for x in blocks[b.idx + 1:end.idx]:          # 信尾之间夹的正文（如「此致」与署名之间）
            if x.unit < 0 and x.role not in _GONE:
                x.role, x.unit, x.part = 'letter', u, 'body'
        for x in ps:
            x.role, x.unit, x.part = 'letter', u, 'postscript'
        for x in [*head, *body, *ps] + [blocks[k] for k in tail]:
            x.reason = f'书信（{x.part}）'


# ---------- 列表、项、条文 ----------

def _num_in_link(b) -> bool:
    a = b.el.find('.//' + X + 'a')
    return a is not None and OL_NUM.match(''.join(a.itertext()).strip() + ' ') is not None and \
        ''.join(b.el.itertext()).lstrip().startswith(''.join(a.itertext()).strip())


def detect_lists(ctx: _Ctx) -> None:
    blocks = ctx.blocks
    i = 0
    while i < len(blocks):
        b = blocks[i]
        m = OL_NUM.match(b.text) if b.role in LISTABLE and b.unit < 0 else None
        if not m or _num_in_link(b):
            i += 1
            continue
        run, nums = [b], [int(m.group(1))]
        j = i + 1
        while j < len(blocks):
            c = blocks[j]
            mc = OL_NUM.match(c.text) if c.doc == b.doc and c.role in LISTABLE and c.unit < 0 else None
            if not mc or int(mc.group(1)) != nums[-1] + 1 or _num_in_link(c):
                break
            run.append(c)
            nums.append(int(mc.group(1)))
            j += 1
        if len(run) >= 3:
            u = ctx.unit('ol', run[0], level='B', start=nums[0])
            for c in run:
                c.role, c.unit, c.part, c.reason = 'ol', u, 'li', '阿拉伯数字序号段'
                c.verify = OL_NUM.sub('', _vtext(c).strip(), count=1)
        i = j
    # 中文序号项：同组连续 ≥2 段；悬挂宽度取组内最长序号（04 4.10.2.2）
    i = 0
    while i < len(blocks):
        b = blocks[i]
        if not (b.role in LISTABLE and b.unit < 0 and CN_ITEM.match(b.text)):
            i += 1
            continue
        run = [b]
        j = i + 1
        while j < len(blocks) and blocks[j].doc == b.doc and blocks[j].role in LISTABLE and blocks[j].unit < 0 \
                and CN_ITEM.match(blocks[j].text):
            run.append(blocks[j])
            j += 1
        if len(run) >= 2:
            n = max(2 if len(CN_ITEM.match(c.text).group(1)) <= 2 else min(4, len(CN_ITEM.match(c.text).group(1)))
                    for c in run)
            u = ctx.unit('item', run[0], level='A')
            for c in run:
                c.role, c.unit, c.reason, c.attrs['hang'] = 'item', u, '中文序号项', n
        i = j
    # 条文：一个文件里「第X条」≥2 段
    per_doc = Counter(b.doc for b in blocks if b.role == 'para' and ARTICLE.match(b.text))
    units: dict[str, int] = {}
    for b in blocks:
        if b.role == 'para' and per_doc[b.doc] >= 2 and ARTICLE.match(b.text):
            if b.doc not in units:
                units[b.doc] = ctx.unit('article', b, level='A')
            b.role, b.unit, b.reason = 'article', units[b.doc], '法规条文'
            b.verify = ARTICLE.sub(lambda m: m.group(1) + '　', _vtext(b).strip(), count=1)


def detect_dl(ctx: _Ctx) -> None:
    """原书的 dl：dt/dd 被拆成了单块，按同一个 dl 父元素重新成组（04 4.10.3.8）。"""
    groups: dict = {}
    for b in ctx.blocks:
        if _local(b.el) in ('dt', 'dd') and b.unit < 0 and b.role in PLAIN + ('heading',):
            groups.setdefault(b.el.getparent(), []).append(b)
    for dl, members in groups.items():
        u = ctx.unit('dl', members[0], level='A', glossary=False)
        for b in members:
            b.role, b.unit, b.part, b.reason = 'dl', u, _local(b.el), '原有定义列表'


# ---------- 插图目录、表格目录、表题表注、术语表 ----------

def detect_lists_of(ctx: _Ctx) -> None:
    from .semantic import _link_only
    blocks = ctx.blocks
    for b in blocks:
        key = _clean(b.text)
        kind = 'loi' if LOI_TITLE.match(key) else 'lot' if LOT_TITLE.match(key) else None
        if kind is None or b.unit >= 0 or len(key) > 8:
            continue
        entries = []
        c = ctx.nxt(b)
        while c is not None and c.role != 'heading' and c.unit < 0 and len(c.text) <= 80 and \
                (_link_only(c.el) or re.search(r'\d+\s*$', c.text) or kind == 'loi' and c.role in PLAIN):
            entries.append(c)
            c = ctx.nxt(c)
        if len(entries) < 3:
            continue
        u = ctx.unit(kind, b, level='A', title=b.text)
        b.role, b.unit, b.part, b.reason = 'loi-head', u, 'head', '插图目录标题' if kind == 'loi' else '表格目录标题'
        for e in entries:
            e.role, e.unit, e.part, e.reason, e.verify = 'loi-entry', u, 'entry', '目录条目', ''
    figures = [b for b in blocks if b.role == 'figure']
    if len(figures) >= 5 and not any(u['kind'] == 'loi' for u in ctx.an.units.values()):
        ctx.suggest('loi', figures[0], f'全书有 {len(figures)} 张块级插图，原书没有插图目录；按规范不自动新建（04 4.11.4.2）')


def detect_tables(ctx: _Ctx) -> None:
    for b in ctx.blocks:
        if b.role != 'keep':
            continue
        tables = [b.el] if _local(b.el) == 'table' else list(b.el.iter(X + 'table'))
        if not tables:
            continue
        prev = ctx.nxt(b, -1)
        if prev is not None and prev.role in PLAIN and prev.unit < 0 and len(prev.text) <= 60 and \
                TABLE_CAPTION.match(prev.text) and tables[0].find(X + 'caption') is None:
            prev.role, prev.group, prev.reason = 'table-caption', b.idx, '表格上方的表题'
        after = ctx.nxt(b)
        if after is not None and after.role in PLAIN and after.unit < 0 and TABLE_NOTE.match(after.text):
            after.role, after.group, after.reason = 'table-note', b.idx, '表格下方的表注'
        rows = tables[0].findall('.//' + X + 'tr')
        if rows:
            first = ''.join(rows[-1].itertext()).strip()
            if re.match(r'^(合计|总计|共计|Total)', first, re.I):
                ctx.suggest('table', b, f'表格末行「{first[:20]}」是合计行，可移入 tfoot（04 4.13.1.4，需确认）', [b])


def detect_glossary(ctx: _Ctx) -> None:
    blocks = ctx.blocks
    for b in blocks:
        if b.role != 'heading' or not GLOSSARY_TITLE.match(_clean(b.text)):
            continue
        c, lines = ctx.nxt(b), []
        while c is not None and c.role != 'heading':
            if c.role == 'dl':
                ctx.an.units[c.unit]['glossary'] = True
            elif c.role == 'para' and c.unit < 0 and TERM_LINE.match(c.text):
                lines.append(c)
            c = ctx.nxt(c)
        b.attrs['glossary'] = True
        if len(lines) >= 5:
            ctx.suggest('glossary', b, f'术语表「{b.text}」是 {len(lines)} 行「词：释义」文本，可转为 dl.glossary'
                                       f'（04 4.19.1.8，需确认）', lines)


def _speaker(text: str, longest: int = 6) -> tuple[str, str] | None:
    """台词开头的角色名 → (规范名, 原文写法)。两字名为了和三字名对齐常在字间加全角空格（「哈　利　詹姆……」），
    规范名去掉空格（04 4.9.2.6），原文写法用来从台词里剥掉名字。longest：名字最长几个字。"""
    m = SPACED_NAME.match(text)
    if m:
        return m.group(1).replace('　', ''), m.group(1)
    m = DIALOGUE.match(text)
    return (m.group(1), m.group(1)) if m and len(m.group(1)) <= longest else None


def _stage_line(text: str) -> bool:
    """整段舞台说明：括号成对包住整段，或以括号开头（有的书只写开括号「〔一个繁忙的车站……」）。"""
    return bool(STAGE.fullmatch(text) or STAGE_OPEN.match(text))


def detect_script(ctx: _Ctx) -> None:
    """剧本、问答体只建议（04 §4.9 识别信号：全为 C 级）。"""
    per_doc: dict[str, list] = {}
    for b in ctx.blocks:
        if b.role in ('para', 'quote'):
            per_doc.setdefault(b.doc, []).append(b)
    # 全剧的角色表：先找明显是剧本的文件（同一角色名开头的段落占七成以上），在这些文件里出现 3 次以上的名字；
    # 配角在某一场只说一两句，按单个文件数会漏
    def named(paras):
        return Counter(sp[0] for b in paras if (sp := _speaker(b.text)))
    cast_count: Counter = Counter()
    for paras in per_doc.values():
        if len(paras) < 10:
            continue
        names = named(paras)
        stages = sum(1 for b in paras if _stage_line(b.text))
        if sum(n for n in names.values() if n >= 3) >= 0.7 * max(1, len(paras) - stages):
            cast_count.update(names)
    book_cast = {n for n, k in cast_count.items() if k >= 3}
    if not book_cast:
        return
    # 全剧台词是否统一用「名字＋全角空格」（而不是冒号）：是的话路人台词也按这个写法认
    seps = Counter(b.text[len(sp[1]):len(sp[1]) + 1] for paras in per_doc.values() for b in paras
                   if (sp := _speaker(b.text)) and sp[0] in book_cast)
    fw_style = seps['　'] >= 0.8 * max(1, sum(seps.values()))
    LONG = 10                                   # 路人全名（「多洛雷斯·乌姆里奇」）最长几个字

    def walk_on(b) -> str | None:
        """只出场一两次的路人台词（「波利·查普曼　阿不思·波特。」）：全剧统一用「名字＋全角空格」时，按这个写法认。"""
        sp = _speaker(b.text, LONG)
        if sp and fw_style and sp[0] not in book_cast and b.text[len(sp[1]):len(sp[1]) + 1] == '　':
            return sp[0]
        return None
    for doc, paras in per_doc.items():
        if len(paras) < 3:
            continue
        names = named(paras)
        extra = {n for b in paras if (n := walk_on(b))}
        hits = sum(n for name, n in names.items() if name in book_cast) + sum(1 for b in paras if walk_on(b))
        stages = sum(1 for b in paras if _stage_line(b.text))
        # 台词和舞台说明合起来占七成以上；整场几乎只有说明（换场、时间跳跃）的也算，但至少要有一句台词或三段说明
        if hits + stages >= 0.7 * len(paras) and (hits >= 1 or stages >= 3):
            top = '、'.join(n for n, _ in names.most_common(3))
            cast = sorted({n for n in names if n in book_cast} | extra)
            members, spoken, prev_kind = [], False, ''
            for b in paras:
                sp = _speaker(b.text, LONG)
                if _stage_line(b.text):
                    kind = 'stage'
                elif sp and sp[0] in cast:
                    kind, spoken = 'line', True
                elif spoken and b.text and prev_kind in ('stage', 'line', 'cont') and b.text.strip() not in cast \
                        and not NAME_ONLY.match(b.text.strip()) and not b.text.lstrip().startswith(('“', '「', '"')):
                    # 没有标点的短行是单独一行的角色名（「书」，后面是它念的诗）；引号开头的是显示出来的字
                    # （墙上出现的「“我要让黑魔法重生……”」），都不是续段
                    kind = 'cont'           # 同一人被舞台说明隔开后接着说，原书不重写名字（04 4.9.2.10）
                else:
                    # 单独一行的角色名（「书」「分院帽」，后面是唱词）等：不是台词，也打断续段——
                    # 之后要重新出现带名字的台词，才再认续段，免得把唱词算到前一个人头上
                    kind, spoken = '', False
                if kind:
                    members.append(b)
                prev_kind = kind
            ctx.suggest('script', paras[0], f'{hits}/{len(paras)} 段是「角色名：台词」（{top}…），疑似剧本或问答体；'
                                            f'确认后按 04 §4.9 写法 B 改写', members, cast=cast)


# ---------- 用户取舍（确认板） ----------

def _decided(decisions: dict, kind: str, key: str, default: bool) -> bool:
    items, kinds = decisions.get('items') or {}, decisions.get('kinds') or {}
    if key in items:
        return bool(items[key])
    return bool(kinds.get(kind, default))


def _revert(ctx: _Ctx, u: int) -> None:
    mem = [b for b in ctx.blocks if b.unit == u]
    ctx.an.units[u].update(lines=[b.text[:60] for b in mem[:4]], count=len(mem), doc=mem[0].doc if mem else '')
    for b in ctx.blocks:
        if b.unit == u:
            b.role, b.unit, b.part, b.verify = ctx.orig[b.idx], -1, '', None
            b.attrs.pop('indents', None)
            b.attrs.pop('hang', None)
            b.reason = '用户确认：不按结构改写'
    ctx.an.units[u]['rejected'] = True


def _free(ctx: _Ctx, idxs: list[int]) -> list:
    """建议涉及的块里，仍未被别的结构占用的。"""
    return [ctx.blocks[i] for i in idxs if ctx.blocks[i].unit < 0 and ctx.blocks[i].role in PLAIN]


def apply_decisions(ctx: _Ctx, decisions: dict) -> None:
    for u, info in list(ctx.an.units.items()):
        if info['kind'] in REVIEW_KINDS:              # 引文框、书信框：登记时已按决定处理
            continue
        if not _decided(decisions, info['kind'], info['key'], True):
            _revert(ctx, u)
    for sg in ctx.an.suggestions:
        if not sg['actionable'] or not _decided(decisions, 's-' + sg['kind'], sg['key'], False):
            continue
        sg['applied'] = True
        blocks = _free(ctx, sg['blocks'])
        if sg['kind'] == 'poem' and blocks:
            title = ctx.blocks[sg['title']] if sg.get('title') is not None else None
            make_poem(ctx, blocks, title, None, 'C')
        elif sg['kind'] == 'ad' and blocks:
            # 框住广告的分隔线（_framing_rules）角色是 keep，不在 _free 的范围内，单独带上
            rules = [ctx.blocks[i] for i in sg['blocks'] if _local(ctx.blocks[i].el) == 'hr' and ctx.blocks[i].unit < 0]
            for b in blocks + rules:
                b.role, b.reason = 'junk', '用户确认：夹在正文里的广告'
        elif sg['kind'] == 'table':
            ctx.blocks[sg['blocks'][0]].attrs['tfoot'] = True
        elif sg['kind'] == 'glossary' and blocks:
            u = ctx.unit('gloss', blocks[0], level='C')
            for b in blocks:
                m = TERM_LINE.match(b.text)
                term = m.group(1)
                b.role, b.unit, b.part, b.attrs['term'] = 'gloss', u, 'line', term
                b.verify = term + re.sub(r'^[：:—]+', '', _vtext(b).strip()[len(term):])
        elif sg['kind'] == 'script' and blocks:
            u = ctx.unit('script', blocks[0], level='C', cast=sg.get('cast', []))
            last = None                         # 上一个说话人：续段归他
            for b in blocks:
                sp = _speaker(b.text, 10)
                if _stage_line(b.text):
                    b.role, b.unit = 'stage', u
                elif sp and sp[0] in sg.get('cast', []):
                    name, raw = sp
                    b.role, b.unit, b.attrs['persona'], b.attrs['persona_src'] = 'dialogue', u, name, raw
                    b.verify = name + '：' + _vtext(b).strip()[len(raw) + 1:]
                    last = name
                elif last is not None:
                    b.role, b.unit, b.attrs['persona'], b.attrs['cont'] = 'dialogue', u, last, True
                else:
                    b.role, b.unit = 'stage', u


# ---------- 广告 ----------

# 夹在正文里的广告行：比整页判定更严，必须是短行且含明确的引流用语；只给建议，勾选才删
AD_LINE = re.compile(r'公众号|微信号|微信搜索|扫码|扫一扫|关注(我们|本号)|更多(好书|电子书|精彩|资源)|'
                     r'电子书(搜索|下载|打包)|免费(下载|电子书)|书友群|交流群|QQ群|加群|'
                     r'本书由.{0,12}(整理|制作|分享|提供)|下载站|读累了|'
                     # 网文 TXT 的来源广告：「更多精校小说尽在知轩藏书下载：http://…」
                     r'精校(小说|电子书|好书)|(小说|藏书|txt|好书)下载|尽在.{0,12}(下载|书屋|小说网|书城)', re.I)


def detect_junk_pages(ctx: _Ctx) -> None:
    """整页广告：每页一个结构（kind=junk），默认删除；用户拒绝时还原成原来的角色。"""
    pages: dict[str, list] = {}
    for b in ctx.blocks:
        if b.role == 'junk' and 'pre_junk' in b.attrs:
            pages.setdefault(b.doc, []).append(b)
    for doc, bs in pages.items():
        u = ctx.unit('junk', bs[0], level='B')
        for b in bs:
            b.unit, b.part = u, 'junk'
            ctx.orig[b.idx] = b.attrs['pre_junk']


def _framing_rules(ctx: _Ctx, b) -> list:
    """框住广告行的分隔线（TXT 常见「==== / 广告 / ====」）：上下都是分隔线，或一边是分隔线、
    另一边是文件开头或结尾，就随广告一起建议删除——只删广告会留下两条孤零零的横线。"""
    def at(i):
        return ctx.blocks[i] if 0 <= i < len(ctx.blocks) and ctx.blocks[i].doc == b.doc else None

    def is_rule(x):
        return x is not None and _local(x.el) == 'hr' and x.unit < 0

    prev, nxt = at(b.idx - 1), at(b.idx + 1)
    if is_rule(prev) and is_rule(nxt):
        return [prev, nxt]
    if is_rule(prev) and nxt is None:
        return [prev]
    if is_rule(nxt) and prev is None:
        return [nxt]
    return []


def detect_ad_lines(ctx: _Ctx) -> None:
    """版权页上出版社自己印的微博、公众号是出版信息，不算广告，跳过。"""
    from .semantic import COPYRIGHT_TITLES
    n = 0
    section = ''
    for b in ctx.blocks:
        if b.role == 'heading':
            section = _clean(b.text)
            continue
        if section.startswith(COPYRIGHT_TITLES) or b.role == 'meta':
            continue
        if b.role not in ('para', 'center', 'right') or b.unit >= 0 or len(b.text) > 60:
            continue
        if not AD_LINE.search(b.text) or re.search('[“”「」]', b.text):     # 带引号的多半是对话、引文
            continue
        ctx.suggest('ad', b, f'疑似夹在正文里的广告：{b.text[:40]}', [b] + _framing_rules(ctx, b))
        n += 1
        if n >= 50:
            break


_LIST_NUM = re.compile(r'decimal|alpha|roman|cjk|han|ideographic|latin|greek|armenian|georgian|hiragana|katakana')


def detect_source_lists(ctx: _Ctx) -> None:
    """原书本身用 <ol>/<ul> 写的列表：按它实际显示的样式保留——有编号的成 ol，圆点的成项目列表；
    list-style 为 none（看不出是列表）的不动。目录、脚注里的 li 已另作处理（角色不是正文）。"""
    from .semantic import _style_of, class_styles
    classes = class_styles(ctx.book)
    blocks = ctx.blocks
    i = 0
    while i < len(blocks):
        b = blocks[i]
        parent = b.el.getparent()
        if b.el.tag != X + 'li' or b.role not in PLAIN or b.unit >= 0 or parent is None \
                or parent.tag not in (X + 'ol', X + 'ul'):
            i += 1
            continue
        run = [b]
        j = i + 1
        while j < len(blocks) and blocks[j].el.getparent() is parent and blocks[j].role in PLAIN \
                and blocks[j].unit < 0:
            run.append(blocks[j])
            j += 1
        st = _style_of(parent, classes)
        kind = (st.get('list-style-type') or st.get('list-style') or '').strip()
        if 'none' in kind.split():
            i = j
            continue
        numbered = bool(_LIST_NUM.search(kind)) if kind else parent.tag == X + 'ol'
        if numbered:
            start = int(parent.get('start')) if (parent.get('start') or '').isdigit() else 1
            u = ctx.unit('ol', run[0], level='A', start=start)
            for c in run:
                c.role, c.unit, c.part, c.reason = 'ol', u, 'li', '原书的编号列表'
        else:
            for c in run:
                c.role, c.reason = 'bullet', '原书的项目列表'
        i = j


_ICON_MAX = 128          # 图标大小：原图宽高都不超过 128px


def _icon_sized(book: Book, b) -> bool:
    """块里的图都是图标大小（按原图像素，读不出尺寸的不算）。"""
    imgs = list(b.el.iter(X + 'img'))
    if not imgs:
        return False
    for img in imgs:
        data = book.files.get(Book.resolve(b.doc, img.get('src') or ''))
        try:
            from PIL import Image
            import io
            w, h = Image.open(io.BytesIO(data)).size
        except Exception:
            return False
        if w > _ICON_MAX or h > _ICON_MAX:
            return False
    return True


def _letter_style_runs(ctx: _Ctx, next_id: int) -> None:
    """原书用信件专用的段落类名排、但没有信纸容器的信、字条、信封、请柬：
    先看书信识别的结果——一个类名有 5 块以上、至少三成认成了信的一部分，就是这本书的「信件类名」；
    再把连续用信件类名排的一串（加上同一封信的其他部分、紧跟的靠右短行：署名、日期）当一个信纸框。"""
    blocks = ctx.blocks

    def cls(b):
        c = b.el.get('class')
        return f'{_local(b.el)}.{c}' if c else None
    total, as_letter = Counter(), Counter()
    for b in blocks:
        if (k := cls(b)) is not None:
            total[k] += 1
            as_letter[k] += b.role == 'letter'
    letter_cls = {k for k, n in total.items() if n >= 5 and as_letter[k] >= 0.3 * n}
    # 确认板上标为「书信／手写体」的簇：不论本册里认出几封信都算（拆分后各册的比例不同，04 4.8.1.8）
    letter_cls |= {k for b in blocks if b.attrs.get('letter_cluster') and (k := cls(b)) is not None}
    if not letter_cls:
        return
    ok = lambda b: 'letter_box' not in b.attrs and b.unit < 0 or b.role == 'letter'
    i = 0
    while i < len(blocks):
        b = blocks[i]
        if 'letter_box' in b.attrs or cls(b) not in letter_cls or b.role not in PLAIN + ('letter',) or not ok(b):
            i += 1
            continue
        run, units = [b], {b.unit} if b.role == 'letter' else set()
        j = i + 1
        while j < len(blocks) and blocks[j].doc == b.doc and 'letter_box' not in blocks[j].attrs:
            c = blocks[j]
            same_letter = c.role == 'letter' and c.unit in units
            styled = cls(c) in letter_cls and c.role in PLAIN + ('letter',) and ok(c)
            sign = c.role in ('right', 'letter') and len(c.text) <= 30 and \
                (c.role == 'right' or c.part in ('signature', 'date', 'closing', 'valediction', 'postscript'))
            if not (same_letter or styled or sign):
                break
            run.append(c)
            if c.role == 'letter':
                units.add(c.unit)
            j += 1
        k = i - 1                                   # 往前补同一封信已认出的部分（称谓用了别的类名）
        while k >= 0 and blocks[k].doc == b.doc and 'letter_box' not in blocks[k].attrs \
                and blocks[k].role == 'letter' and blocks[k].unit in units:
            run.insert(0, blocks[k])
            k -= 1
        for c in run:
            c.attrs['letter_box'] = next_id
        next_id += 1
        i = j


REVIEW_KINDS = ('quotebox', 'letterbox')    # 可复核的框：成员单独记清单（框里的段落还有自己的结构编号）


def _review_box(ctx: _Ctx, kind: str, bs: list, default: bool = True) -> bool:
    """把一个框登记成确认板上可采纳/否决、大模型可复核的项目；返回这个框成不成立。
    框的去留要在后续识别之前定（否决的引文框里不该再认出诗），所以用户的决定在这里当场生效，
    apply_decisions 不再处理这两类。"""
    u = ctx.unit(kind, bs[0], level='B', blocks=[b.idx for b in bs], lines=[b.text[:60] for b in bs[:4]],
                 count=len(bs), doc=bs[0].doc)
    ok = _decided(ctx.decisions, kind, ctx.an.units[u]['key'], default)
    if not ok:
        ctx.an.units[u]['rejected'] = True
    return ok


def detect_quote_boxes(ctx: _Ctx) -> None:
    """原书的每个 blockquote（semantic 已把里面的段落定为引文）登记成一项「引文框」，供用户和大模型复核。
    一个引文框占了所在文件（20 段以上的长文件）一半以上的段落时，多半是拿 blockquote 做整章缩进的排版，默认不成立、改回正文；
    用户或大模型可以推翻。"""
    blocks = ctx.blocks
    boxes: dict = {}
    for b in blocks:
        if b.role != 'quote' or not b.reason.startswith('原有 <blockquote>'):
            continue
        q = b.el if b.el.tag == X + 'blockquote' else next(
            (a for a in b.el.iterancestors() if a.tag == X + 'blockquote'), None)
        if q is not None:
            boxes.setdefault((b.doc, q.getroottree().getpath(q)), []).append(b)
    per_doc = Counter(b.doc for b in blocks if b.text and b.role not in _GONE)
    for (doc, _), bs in boxes.items():
        # 整章套在 blockquote 里做缩进的才算排版；一页信、一页告示本来就短，整页是引文很正常
        layout = per_doc[doc] >= 20 and sum(1 for b in bs if b.text) >= 0.5 * per_doc[doc]
        if not _review_box(ctx, 'quotebox', bs, default=not layout):
            for b in bs:
                if b.role == 'quote':
                    b.role, b.reason = 'para', '引文框不成立（排版缩进）'
                    ctx.orig[b.idx] = 'para'


def detect_letter_boxes(ctx: _Ctx) -> None:
    """原书标明是信纸的容器（class 含 letter，常画成带框的信纸）：框里的块记同一个 letter_box 编号，
    重建时整框排成书信（blockquote.letter，楷体），框内的列表、小标题照常各按各的格式。
    没有称谓的（入学用品清单、魔法部令）也用书信的样式，但不标 z3998:letter（rebuild 判断）。"""
    box_of: dict[tuple, int] = {}
    for b in ctx.blocks:
        if b.role in _GONE:
            continue
        box = next((e for e in [b.el, *b.el.iterancestors()]
                    if isinstance(e.tag, str) and e.tag != X + 'body'
                    and 'letter' in re.split(r'[\s_-]+', (e.get('class') or '').lower())), None)
        if box is None:
            continue
        # 用「文件＋元素路径」认同一个容器：id() 会被回收重用，不同章的信纸框会被并成一个
        k = box_of.setdefault((b.doc, box.getroottree().getpath(box)), len(box_of))
        b.attrs['letter_box'] = k
    _letter_style_runs(ctx, len(box_of))
    # 每个书信框登记成可复核的一项；被否决的拆回原样（不排成书信框）
    by_box: dict[int, list] = {}
    for b in ctx.blocks:
        if 'letter_box' in b.attrs:
            by_box.setdefault(b.attrs['letter_box'], []).append(b)
    for bs in by_box.values():
        if not _review_box(ctx, 'letterbox', bs):
            for b in bs:
                del b.attrs['letter_box']
    # 框里图后的居中短行是框内的小标题（「制服」），不是图注
    for b in ctx.blocks:
        if b.role == 'caption' and 'letter_box' in b.attrs and b.el.tag != X + 'figcaption':
            b.role, b.group, b.reason = 'center', -1, '信纸里的小标题'
    boxes: dict[int, list] = {}
    for b in ctx.blocks:
        if 'letter_box' in b.attrs:
            boxes.setdefault(b.attrs['letter_box'], []).append(b)
    # 信头小图标（霍格沃茨来信上的猫头鹰）：框里第一段正文之前（居中的信头、小标题不算正文）、
    # 只有图标大小的图，删去。信末的签名图在正文之后，不动
    for group in boxes.values():
        for b in group:
            if b.text and b.role not in ('center', 'caption'):
                break
            if b.role == 'figure' and _icon_sized(ctx.book, b):
                b.role, b.reason = 'junk', '信头小图标'
    # 框里有称谓、但书信识别没成信（没认出信尾）：有称谓就够了（04 4.8.1.4），称谓段记为信的称谓
    for group in boxes.values():
        if any(b.role == 'letter' for b in group):
            continue
        first = next((b for b in group if b.text), None)
        # 框已经表明这是信，称谓不必带「亲爱的」「先生」：「哈利：」「哈利——」这样的短行也算
        if first is not None and first.role in PLAIN and first.unit < 0 and (
                _salutation(first) or BOX_SALUTATION.match(first.text)):
            u = ctx.unit('letter', first, level='A')
            first.role, first.unit, first.part, first.reason = 'letter', u, 'salutation', '信纸里的称谓'
            for b in reversed(group):                # 信尾靠右的短行：署名（04 4.8.4.2）
                if b.role != 'right' or b.unit >= 0 or len(b.text) > 30:
                    break
                b.role, b.unit, b.part, b.reason = 'letter', u, 'signature', '信纸里的署名'


# ---------- 题记、献辞（04 §4.6.2、4.6.3、4.6.5） ----------

ATTRIB = re.compile(r'^[—－-]{1,2}\s*\S')                 # 出处行：——王充《论衡》
DEDICATION = re.compile(r'^(谨以此书|谨将此书|此书|本书)?(献给|题献给|纪念|致)')


def _epigraph_groups(bs: list) -> list[list] | None:
    """把一串块切成「引语若干段 + 出处一行」的组；有一段不合规就不算题记。"""
    groups, cur = [], []
    for b in bs:
        if ATTRIB.match(b.text) and len(b.text) <= 60:
            if not cur:
                return None
            groups.append(cur + [b])
            cur = []
        elif len(b.text) <= 300 and b.el.find('.//' + X + 'img') is None:
            cur.append(b)
        else:
            return None
    if cur or not groups or any(len(g) > 4 for g in groups):
        return None
    return groups


def _mark_epigraph(ctx: _Ctx, groups: list[list], page: bool, level: str) -> None:
    u = ctx.unit('epigraph', groups[0][0], level=level, page=page)
    for k, g in enumerate(groups):
        for b in g:
            b.role, b.unit, b.attrs['group'] = 'epigraph', u, k
            b.part = 'attribution' if b is g[-1] else 'quote'
            b.reason = '整页题记' if page else '章首题记'


def detect_epigraphs(ctx: _Ctx) -> None:
    """整页题记、献辞：一个原文件里没有标题，只有「引语 + ——出处」若干组，或一两行「献给……」。
    章首题记：章、节标题之后紧跟一到三段短引语，再一行出处。"""
    by_doc: dict[str, list] = {}
    for b in ctx.blocks:
        by_doc.setdefault(b.doc, []).append(b)
    for doc, bs in by_doc.items():
        if any(b.role in ('heading', 'heading-merged') for b in bs):
            continue
        body = [b for b in bs if b.role not in _GONE and b.text]
        if not body or any(b.unit >= 0 or b.role not in PLAIN for b in body):
            continue
        figs = [b for b in bs if b.role == 'figure']
        total = sum(len(b.text) for b in body)
        # 献辞页：「献给……」一两段；或断成几行的短献辞（04 4.6.5.6），可带一张装饰小图
        n_ded = sum(1 for b in body if DEDICATION.match(b.text))
        short_lines = all(len(b.text) <= 40 for b in body) and any(DEDICATION.match(b.text) for b in body[:2]) and \
            (len(body) <= 6 and total <= 100 or len(body) <= 16 and total <= 150 and n_ded >= 2)   # 多人各自的献辞
        if figs and not (short_lines and len(figs) == 1):
            continue
        groups = _epigraph_groups(body) if len(body) <= 12 and not figs else None
        if groups:
            _mark_epigraph(ctx, groups, True, 'B')
            continue
        if short_lines or len(body) <= 3 and DEDICATION.match(body[0].text) and total <= 300:
            centered = all(b.role == 'center' or b.align == 'center' for b in body)
            u = ctx.unit('dedication', body[0], level='B',
                         long=total > 100 or len(body) >= 2 and not centered,
                         right=all(b.role == 'right' or b.align == 'right' for b in body))
            # 多人献辞（04 4.6.5.7）：同一样式、下一行就是「献给 / 致」的短行 ≥2 处，是各组献辞前的署名
            signer = [k for k in range(len(body) - 1) if not DEDICATION.match(body[k].text)
                      and DEDICATION.match(body[k + 1].text) and len(body[k].text) <= 12]
            from .semantic import cluster_key
            if len(signer) < 2 or len({cluster_key(body[k]) for k in signer}) != 1:
                signer = []
            for k, b in enumerate(body):
                b.role, b.unit, b.reason = 'dedication', u, '献辞页'
                b.part = 'signer' if k in signer else 'line'
            for f in figs:                                     # 装饰小图跟献辞同页
                f.unit = u
    # 章首题记
    blocks = ctx.blocks
    for h in blocks:
        if h.role != 'heading':
            continue
        run, j = [], h.idx + 1
        while j < len(blocks) and blocks[j].doc == h.doc and len(run) < 4:
            c = blocks[j]
            if c.role == 'heading-merged':
                j += 1
                continue
            if c.unit >= 0 or c.role not in PLAIN or not c.text:
                break
            j += 1
            if not ATTRIB.match(c.text) and (c.role == 'center' or c.align == 'center'):
                run = []                                      # 居中短行（如献辞页的受献人）不算引语，题记从它之后起
                continue
            run.append(c)
            if ATTRIB.match(c.text):
                break
        if len(run) < 2 or not ATTRIB.match(run[-1].text) or len(run[-1].text) > 40:
            continue
        if sum(len(b.text) for b in run[:-1]) > 120:          # 04 4.6.2.2：章首题记不超过 80 字，放宽一点
            continue
        nxt = blocks[j] if j < len(blocks) else None
        if nxt is None or nxt.doc != h.doc:                    # 后面没正文：多半是整页题记的写法，不按章首处理
            continue
        _mark_epigraph(ctx, [run], False, 'B')


def detect_quote_titles(ctx: _Ctx) -> None:
    """引文的标题（04 4.6.1.9）：原书给引文起的标题，排成加粗居左的一行，放在引文块里。
    两种写法都认：① 标题在引文块外面、紧挨其前的一行居中短行，并进引文；
    ② 标题在引文块里面、开头连续的居中短行（最多两行；三行以上多是招贴的招徕语，不当标题）。
    有称谓的真书信不改：信头照原书居中。"""
    blocks = ctx.blocks
    inbox = lambda b: b.attrs.get('letter_box')
    is_quote = lambda b: b.role == 'quote' or inbox(b) is not None
    # ① 引文块外面、紧挨其前的居中短行
    for b in blocks:
        if b.role != 'center' or b.unit >= 0 or inbox(b) is not None:
            continue
        nxt = ctx.nxt(b)
        if nxt is None or nxt.doc != b.doc or nxt.role != 'quote' or inbox(nxt) is not None:
            continue
        b.role, b.reason = 'quote', '引文的标题（原在引文块之前）'
        b.attrs['quote_title'] = True
    # ② 引文块（含手写框）开头的居中短行
    runs: dict = {}
    for b in blocks:
        if not is_quote(b):
            continue
        key = inbox(b) if inbox(b) is not None else ('q', b.doc, b.unit)
        runs.setdefault(key, []).append(b)
    for key, bs in runs.items():
        if isinstance(key, tuple):                        # 普通引文：按相邻的一串切
            groups, cur = [], [bs[0]]
            for x in bs[1:]:
                if x.idx == cur[-1].idx + 1:
                    cur.append(x)
                else:
                    groups.append(cur)
                    cur = [x]
            groups.append(cur)
        else:
            groups = [bs]
        for g in groups:
            if any(x.part == 'salutation' for x in g):    # 有称谓的真信：信头不动
                continue
            lead = []
            for x in g:
                if x.role == 'center' or x.align == 'center' and x.role in PLAIN:
                    lead.append(x)
                else:
                    break
            if not lead or len(lead) > 2 or len(lead) == len(g):
                continue
            for x in lead:
                x.attrs['quote_title'] = True
                x.reason = '引文的标题'


def detect_label_lists(ctx: _Ctx) -> None:
    """用户在确认板上把某簇设为「标签」（04 4.10.3.12）：每个标签和其后的普通段落组成 dl——
    标签为 dt，内容各为 dd。遇到标题、居中行、插图、引号开头的对话、版权信息行就结束；
    不足两个标签的、版权页上的不成列表，标签还原成正文。"""
    blocks = ctx.blocks
    i = 0
    while i < len(blocks):
        b = blocks[i]
        if b.role != 'label' or b.unit >= 0:
            i += 1
            continue
        group, j = [], i
        while j < len(blocks) and blocks[j].doc == b.doc:
            c = blocks[j]
            if c.role == 'label' and c.unit < 0:
                group.append((c, 'dt'))
            elif c.role in ('para', 'info', 'quote') and c.unit < 0 and c.text and 'letter_box' not in c.attrs \
                    and not c.text.lstrip().startswith(('“', '「', '"')):
                group.append((c, 'dd'))                    # 说明行（部长任期）也是标签的内容
            else:
                break
            j += 1
        labels = [c for c, part in group if part == 'dt']
        near_meta = any(x.role == 'meta' for x in blocks[j:j + 3] if x.doc == b.doc)
        if len(labels) >= 2 and not near_meta:
            u = ctx.unit('dl', labels[0], level='A', glossary=False)
            for c, part in group:
                c.role, c.unit, c.part, c.reason = 'dl', u, part, '标签' if part == 'dt' else '标签后的内容'
                c.attrs['label_list'] = True
        else:
            for c in labels:
                c.role, c.reason = 'para', '标签（不成列表）'
        i = max(j, i + 1)


def detect(book: Book, an, decisions: dict | None = None) -> None:
    ctx = _Ctx(book, an, decisions)
    detect_quote_boxes(ctx)                   # 最先：引文框不成立的改回正文，后面的识别才看得到
    detect_source_lists(ctx)
    detect_dl(ctx)
    detect_lists_of(ctx)
    detect_poems(ctx)
    detect_letters(ctx)
    detect_letter_boxes(ctx)                  # 在书信识别之后：框里没认成信的，才按称谓补
    detect_epigraphs(ctx)
    detect_quote_titles(ctx)                  # 在信纸框之后：框里有没有称谓已定
    detect_label_lists(ctx)
    detect_quoted_verse(ctx)                  # 在标签列表、信纸框之后：不抢它们的行
    detect_lists(ctx)
    detect_tables(ctx)
    detect_glossary(ctx)
    detect_script(ctx)
    detect_junk_pages(ctx)
    detect_ad_lines(ctx)
    apply_decisions(ctx, decisions or {})
