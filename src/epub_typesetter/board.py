"""语义确认板（docs/设计说明.md §4、§6；M2）。

重建一次后，把「程序替用户做了哪些判断」整理成卡片，用户改完再按决定重建：

  clusters     段落样式簇：原样式相同的段落一组，可整组改角色（正文、引文、居中、右对齐、章标题、节标题、删除）
  structures   识别出的结构（诗歌、书信、列表……）：按类别分组，可逐条或整类不接受
  suggestions  C 级建议：默认不执行，勾选后按模板改写；不能执行的只作提示

用户的决定存成 decisions：
  {"version": 1, "clusters": {簇键: 角色}, "kinds": {类别: 是否接受}, "items": {结构或建议的键: 是否接受},
   "heads": {块键: part/chapter/section/subsection/para}, "matter": {块键: 辅文类型}, "alts": {图片键: 描述},
   "titles": {标题块键: 改后的标题文字}, "drop": {标题块键: true}}
drop 删除的是这个标题到下一个同级或更高级标题之间的全部内容（rebuild.py）。
建议的类别在 kinds/items 里以「s-」开头（如 s-poem），与已识别的结构区分。
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

from .semantic import CLUSTER_ROLES, MATTERS, REASSIGNABLE, Analysis, block_keys, cluster_key, heading_text

HEAD_KINDS = ('part', 'chapter', 'section', 'subsection', 'para')

DECISIONS_VERSION = 1
ROLE_LABELS = {'para': '正文', 'quote': '引文', 'center': '居中短行', 'right': '右对齐', 'chapter': '章标题',
               'section': '节标题', 'subsection': '小标题（不进目录）', 'junk': '删除', 'meta': '版权信息',
               'label': '标签（＋内容）', 'info': '说明行'}
KIND_LABELS = {'epigraph': '题记', 'dedication': '献辞页', 'poem': '诗歌', 'letter': '书信', 'ol': '有序列表', 'dl': '定义列表', 'item': '序号项',
               'article': '条文', 'loi': '插图目录', 'lot': '表格目录',
               's-poem': '疑似诗歌', 's-script': '剧本对白', 's-glossary': '术语表成行文本', 's-table': '表格合计行',
               's-loi': '插图目录', 'gloss': '术语表条目', 'script': '剧本',
               'junk': '广告页（删除）', 's-ad': '零散广告行',
               'quotebox': '引文框（原书 blockquote）', 'letterbox': '书信框（信、字条等手写文字）'}
MAX_SAMPLES = 3
MAX_ITEMS = 2000
MAX_TITLE = 200


def empty() -> dict:
    return {'version': DECISIONS_VERSION, 'clusters': {}, 'kinds': {}, 'items': {}, 'heads': {}, 'matter': {},
            'alts': {}, 'titles': {}, 'drop': {}}


def load(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        return empty()
    d = json.loads(p.read_text(encoding='utf-8'))
    out = empty()
    for k in ('clusters', 'kinds', 'items', 'heads', 'matter', 'alts', 'titles', 'drop'):
        if isinstance(d.get(k), dict):
            out[k] = d[k]
    return out


def clean(d: dict) -> dict:
    """校验用户提交的决定：只留认识的角色与布尔值。"""
    out = empty()
    for k, v in (d.get('clusters') or {}).items():
        if isinstance(k, str) and v in CLUSTER_ROLES:
            out['clusters'][k] = v
    for part in ('kinds', 'items'):
        for k, v in (d.get(part) or {}).items():
            if isinstance(k, str) and isinstance(v, bool):
                out[part][k] = v
    for k, v in (d.get('heads') or {}).items():
        if isinstance(k, str) and v in HEAD_KINDS:
            out['heads'][k] = v
    for k, v in (d.get('matter') or {}).items():
        if isinstance(k, str) and v in MATTERS:
            out['matter'][k] = v
    for k, v in (d.get('alts') or {}).items():
        if isinstance(k, str) and isinstance(v, str):
            out['alts'][k] = clean_alt(v)
    for k, v in (d.get('titles') or {}).items():
        if isinstance(k, str) and isinstance(v, str) and clean_title(v):
            out['titles'][k] = clean_title(v)
    for k, v in (d.get('drop') or {}).items():
        if isinstance(k, str) and v is True:
            out['drop'][k] = True
    return out


def clean_title(v: str) -> str:
    """用户改写的标题：去不可见字符、合并空白（章号与章名之间的全角空格保留），限长。"""
    import re
    v = re.sub(r'[\u200b\u2060\ufeff]', '', v)
    v = re.sub(r'[ \t\r\n\u00a0]+', ' ', v).strip(' \u3000')
    return v[:MAX_TITLE]


def clean_alt(v: str) -> str:
    """图片描述的规范（04 4.11.2.3、4.11.2.4、05 §1.5）：去不可见字符与「图片：」前缀，句末补句号，限长。"""
    import re
    v = re.sub(r'[\u00a0\u2060\u200b\s]+', ' ', v).strip()
    v = re.sub(r'^(图片|插图|图)[：:]\s*', '', v)[:300]
    if v and not re.search(r'[。！？.!?]$', v):
        v += '。'
    return v


def _role_of(b, head_kind: dict) -> str:
    if b.role == 'heading':
        if b.attrs.get('force') == 'entry':          # 整簇设成的条目式小标题
            return 'subsection'
        return 'chapter' if head_kind.get(b.idx) in ('chapter', 'part') else 'section'
    if b.attrs.get('label_list'):                 # 「标签＋内容」组成的 dl：标签簇仍显示「标签」，内容簇显示「正文」
        return 'label' if b.part == 'dt' else 'para'
    return b.role


FRONT = '书前（第一个标题之前）'


def locations(blocks: list, head_kind: dict) -> list[str]:
    """每块在书中的位置，供确认板核对样例：所在章（没有章时为部）› 节 › 小节……（最多三层）。
    按标题层级维护一个栈：部、章最高，其余按语义层级；标题自己的位置只取它的上级。
    章号、章名两块合并的标题按合并后的文字算一次。"""
    out, stack = [], []                       # stack: [(层级, 文字)]，层级越小越高

    def here() -> str:
        names = [t for r, t in stack if not (r == -2 and any(r2 == -1 for r2, _ in stack))]   # 有章就不写部
        return ' › '.join(names[-3:]) or FRONT
    for b in blocks:
        if b.role != 'heading' or 0 <= b.merged < b.idx:
            out.append(here())
            continue
        kind = head_kind.get(b.idx)
        rank = -2 if kind == 'part' else -1 if kind == 'chapter' else max(b.level, 1)
        while stack and stack[-1][0] >= rank:
            stack.pop()
        out.append(here())
        stack.append((rank, ' '.join(heading_text(blocks, b).split())[:30]))
    return out


def build(an: Analysis, head_kind: dict, decisions: dict | None = None) -> dict:
    decisions = decisions or empty()
    blocks = an.blocks
    where = locations(blocks, head_kind)

    # 1) 段落样式簇：只收用户能整组改角色的块
    groups: dict[str, list] = defaultdict(list)
    for b in blocks:
        if b.role in REASSIGNABLE or b.attrs.get('force') or b.attrs.get('label_list'):   # 标签列表仍可整簇改回
            groups[cluster_key(b)].append(b)
    body_key = max(groups, key=lambda k: sum(len(b.text) for b in groups[k]), default=None)
    clusters = []
    for key, bs in groups.items():
        roles = Counter(_role_of(b, head_kind) for b in bs)
        tag, cls, size, bold, align, indent = key.split('|')
        style = [f'<{tag}>' + (f'.{cls.split()[0]}' if cls else ''), f'字号{size[1:]}级']
        style += ['粗体'] if bold else []
        style += [{'center': '居中', 'right': '右对齐', 'left': '左对齐', 'justify': '两端对齐'}.get(align, align)] if align else []
        style += [f'缩进{indent[1:]}字'] if indent != 'i0' else []
        clusters.append({
            'key': key, 'style': ' · '.join(style), 'count': len(bs), 'body': key == body_key,
            'role': roles.most_common(1)[0][0], 'roles': dict(roles),
            'decided': decisions['clusters'].get(key),
            'samples': [{'text': b.text[:80], 'doc': b.doc.rsplit('/', 1)[-1], 'where': where[b.idx]}
                        for b in bs[:MAX_SAMPLES]],
        })
    # 正文簇最先，其余按数量；只有一两段的杂簇放后面
    clusters.sort(key=lambda c: (not c['body'], -c['count']))

    # 2) 识别出的结构（用户接受的 C 级建议生成的结构不另列，由建议那一条代表）
    members: dict[int, list] = defaultdict(list)
    for b in blocks:
        if b.unit >= 0:
            members[b.unit].append(b)
    kinds: dict[str, dict] = {}
    for u, info in an.units.items():
        if info.get('level') == 'C':
            continue
        kind = info['kind']
        k = kinds.setdefault(kind, {'kind': kind, 'label': KIND_LABELS.get(kind, kind), 'levels': Counter(),
                                    'decided': decisions['kinds'].get(kind), 'items': []})
        k['levels'][info.get('level', 'B')] += 1
        bs = members.get(u) or [blocks[i] for i in info.get('blocks', [])]   # 引文框、书信框：成员单独记
        if len(k['items']) < MAX_ITEMS:
            k['items'].append({
                'key': info['key'], 'level': info.get('level', 'B'), 'accepted': not info.get('rejected'),
                'decided': decisions['items'].get(info['key']),
                'doc': (bs[0].doc if bs else info.get('doc', '')).rsplit('/', 1)[-1],
                'where': where[bs[0].idx] if bs else '',
                'lines': [b.text[:60] for b in bs[:4]] if bs else info.get('lines', []),   # 被拒绝的已还原，用存下的样例
                'count': len(bs) or info.get('count', 0),
            })
    for k in kinds.values():
        k['levels'] = dict(k['levels'])
        k['total'] = sum(k['levels'].values())

    # 3) C 级建议
    sugg = []
    for sg in an.suggestions:
        kind = 's-' + sg['kind']
        sugg.append({
            'key': sg.get('key'), 'kind': kind, 'label': KIND_LABELS.get(kind, sg['kind']), 'text': sg['text'],
            'doc': sg['doc'].rsplit('/', 1)[-1], 'where': where[sg['blocks'][0]] if sg.get('blocks') else '',
            'actionable': sg.get('actionable', False),
            'applied': bool(sg.get('applied')),
            'decided': decisions['items'].get(sg.get('key')) if sg.get('key') else None,
            'lines': [blocks[i].text[:60] for i in sg.get('blocks', [])[:4]],
        })
    # 4) 标题（供大模型的层级建议对照、逐个改）
    #    被用户删除的章节仍列出（标记 dropped），好让用户撤销；随上级一起删的子标题标记 parent
    keys = block_keys(blocks)
    heads = []
    for b in blocks:
        role = b.attrs.get('pre_drop', b.role)
        k = keys[b.idx]
        if role == 'heading' or k in decisions['heads']:
            kind = head_kind.get(b.idx)
            cur = {'part': 'part', 'chapter': 'chapter'}.get(kind) or (
                'subsection' if b.attrs.get('force') == 'subsection' else 'section') if role == 'heading' else 'para'
            dropped = 'self' if k in decisions['drop'] and role == 'heading' else (
                'parent' if b.attrs.get('pre_drop') else '')
            heads.append({'key': k, 'text': b.text[:60], 'full': heading_text(blocks, b)[:MAX_TITLE],
                          'doc': b.doc.rsplit('/', 1)[-1], 'kind': cur,
                          'matter': b.attrs.get('matter', ''), 'decided': decisions['heads'].get(k),
                          'decided_matter': decisions['matter'].get(k),
                          'decided_title': decisions['titles'].get(k), 'dropped': dropped,
                          'drop_blocks': b.attrs.get('drop_blocks', 0)})
    return {'heads': heads, 'clusters': clusters, 'roles': [{'value': r, 'label': ROLE_LABELS[r]} for r in CLUSTER_ROLES],
            'structures': sorted(kinds.values(), key=lambda k: -k['total']), 'suggestions': sugg}
