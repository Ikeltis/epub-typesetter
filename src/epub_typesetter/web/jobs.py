"""后台任务：体检与修复（epubcheck 一本书要几秒到几十秒，不能阻塞请求）。"""
from __future__ import annotations

import os
import traceback
from concurrent.futures import ThreadPoolExecutor

from .. import board, engine, epubcheck, kindle, report, txtbook
from .. import options as opt
from ..book import NS, Book, EpubError
from ..pipeline import optimize
from ..rebuild import REMOVED_ROLES
from ..textcheck import compare_blocks, compare_text
from ..waivers import WaiverFileError, WaiverSet
from . import store

EPUBCHECK_LOCALE = os.environ.get('EPUBTS_EPUBCHECK_LOCALE', 'zh-TW')
MAX_MESSAGES = 300
BUSY = ('queued', 'converting', 'auditing', 'fixing', 'thinking')
_pool = ThreadPoolExecutor(max_workers=int(os.environ.get('EPUBTS_WORKERS', '2')))


def submit(fn, pid: str, *args) -> None:
    _pool.submit(_guard, fn, pid, *args)


def _guard(fn, pid, *args):
    try:
        fn(pid, *args)
    except (kindle.KindleError, txtbook.TxtError) as e:
        store.update(pid, status='error', message=str(e))
    except EpubError as e:
        store.update(pid, status='error', message=f'无法作为 EPUB 读取：{e}')
    except Exception as e:  # noqa: BLE001  后台任务必须把错误落到状态里，否则前端会一直转圈
        traceback.print_exc()
        store.update(pid, status='error', message=f'处理失败：{type(e).__name__}: {e}')


def _book_info(book: Book) -> dict:
    md = book.opf.find('opf:metadata', NS)

    def first(tag):
        el = md.find(tag, NS) if md is not None else None
        return ' '.join((el.text or '').split()) if el is not None else ''
    return {'title': first('dc:title'), 'author': first('dc:creator'), 'version': book.version,
            'language': first('dc:language'), 'files': len(book.files), 'documents': len(book.content_docs())}


def _epubcheck_report(msgs) -> dict:
    if msgs is None:
        return {'available': False}
    items = [{'id': m.id, 'severity': m.severity, 'message': m.message, 'count': max(1, len(m.locations)),
              'locations': m.locations[:5]} for m in msgs]
    order = {'FATAL': 0, 'ERROR': 1, 'WARNING': 2, 'USAGE': 3, 'INFO': 4}
    items.sort(key=lambda m: (order.get(m['severity'], 9), -m['count']))
    return {'available': True, **epubcheck.summarize(msgs), 'blocking': epubcheck.blocking(msgs),
            'messages': items[:MAX_MESSAGES]}


MAX_HITS = 50       # 网页每条问题最多带的命中数（完整列表用命令行看）


def load_waivers(pid: str, renames: bool = False) -> WaiverSet:
    """读取本书的豁免；格式坏了不让整个页面报错，按「无豁免 + 一条 STR-024」处理。"""
    try:
        ws = WaiverSet.load(store.path(pid, 'waivers.json'))
    except WaiverFileError as e:
        ws = WaiverSet(problems=[('error', str(e), {})])
    if renames:
        ws.renames = store.read_json(pid, 'fixed.renames.json') or {}
    return ws


def _issues_report(issues, book=None, ws=None, skipped=None) -> dict:
    rep = report.build(issues, book, ws, skipped=skipped)
    for d in rep['issues']:
        if len(d['hits']) > MAX_HITS:
            d['hits_truncated'] = len(d['hits']) - MAX_HITS
            d['hits'] = d['hits'][:MAX_HITS]
    rep['total'] = sum(rep['summary'][k] for k in ('error', 'warning', 'info'))
    return rep


def _original_issues(pid: str, book: Book | None = None) -> dict:
    """原书的问题报告。已有输出时，豁免多半是对着输出写的，原书上不报「未命中」。"""
    book = book or Book.load(store.path(pid, 'original.epub'))
    ws = load_waivers(pid)
    issues = engine.audit(book, waivers=ws, self_check=not os.path.exists(store.path(pid, 'fixed.epub')))
    return _issues_report(issues, book, ws)


def convert(pid: str) -> None:
    """Kindle、TXT 原文件 → original.epub（只做一次；之后的体检、修复都以它为原件）。"""
    meta = store.load_meta(pid)
    if not meta.source_format or os.path.exists(store.path(pid, 'original.epub')):
        return
    store.update(pid, status='converting', message='')
    with open(store.path(pid, f'source.{meta.source_format}'), 'rb') as f:
        raw = f.read()
    if meta.source_format == 'txt':
        data = txtbook.to_epub(raw, meta.filename)
    else:
        data = kindle.to_epub(raw, meta.source_format)
    tmp = store.path(pid, 'original.epub.tmp')
    with open(tmp, 'wb') as f:
        f.write(data)
    os.replace(tmp, store.path(pid, 'original.epub'))


def audit(pid: str) -> None:
    convert(pid)
    store.update(pid, status='auditing', message='')
    book = Book.load(store.path(pid, 'original.epub'))
    info = _book_info(book)
    store.update(pid, title=store.load_meta(pid).custom_title or info['title'], original_title=info['title'],
                 author=info['author'], version=info['version'])
    issues = _original_issues(pid, book)
    msgs = epubcheck.run(store.path(pid, 'original.epub'), locale=EPUBCHECK_LOCALE)
    store.write_json(pid, 'audit.json', {'book': info, 'issues': issues,
                                         'parse_notes': [n.message for n in book.parse_notes][:50],
                                         'epubcheck': _epubcheck_report(msgs)})
    store.update(pid, status='ready')


def rescore(pid: str) -> None:
    """豁免变更后只重算本工具的问题报告（不重跑 epubcheck、不重新修复），几秒内完成。"""
    a = store.read_json(pid, 'audit.json')
    if a is not None:
        a['issues'] = _original_issues(pid)
        store.write_json(pid, 'audit.json', a)
    f = store.read_json(pid, 'fix.json')
    if f is not None and os.path.exists(store.path(pid, 'fixed.epub')):
        book = Book.load(store.path(pid, 'fixed.epub'))
        ws = load_waivers(pid, renames=True)
        f['after'] = _issues_report(engine.audit(book, waivers=ws), book, ws)
        f['waivers_changed'] = True          # 输出文件是按旧豁免修的，提示用户重新修复
        store.write_json(pid, 'fix.json', f)


ROLE_NAMES = {'h1': '一级标题', 'h2': '二级标题', 'h3': '三级标题', 'para': '正文段落', 'figure': '插图',
              'caption': '图注', 'source': '资料来源', 'bullet': '列表项', 'note': '注释', 'note-head': '注释小标题',
              'toc': '书内目录页', 'junk': '广告/引流', 'meta': '版权信息', 'quote': '引文', 'right': '右对齐短行',
              'center': '居中短行', 'keep': '表格等原样保留', 'poem': '诗歌', 'letter': '书信', 'ol': '有序列表项',
              'dl': '定义列表', 'item': '序号项', 'article': '条文', 'loi-head': '插图/表格目录标题',
              'loi-entry': '插图/表格目录条目', 'table-caption': '表题', 'table-note': '表注', 'note-cont': '注释续段',
              'heading-merged': '已并入标题', 'cover': '原封面页', 'dropped': '用户删除的章节', 'note-sep': '注释前的分隔线', 'epigraph': '题记', 'dedication': '献辞', 'h4': '四级标题', 'h5': '五级标题', 'h6': '六级标题'}
SUGGEST_NAMES = {'poem': '诗歌', 'letter': '书信', 'loi': '插图目录', 'lot': '表格目录', 'table': '表格',
                 'glossary': '术语表', 'script': '剧本对白'}


def fix(pid: str, mode: str = 'basic') -> None:
    """mode='basic'：只做规范修复（M0，不改版面）；mode='rebuild'：语义分析+排版重建（M2）。"""
    store.update(pid, status='fixing', message='')
    original = open(store.path(pid, 'original.epub'), 'rb').read()
    book = Book.load(original)
    custom_title = store.load_meta(pid).custom_title
    if custom_title:
        book.set_title(custom_title)          # 先改书名：重建生成的导航、NCX 都取 dc:title
    ws = load_waivers(pid)
    decisions = board.load(store.path(pid, 'decisions.json'))
    opts = opt.clean(store.read_json(pid, 'options.json'))
    result = {'mode': mode}
    if mode == 'rebuild':
        orep = optimize(book, waivers=ws, decisions=decisions, options=opts)
        store.write_json(pid, 'board.json', board.build(orep.analysis, orep.rebuild.head_kind, decisions))
        rep = engine.FixReport(orep.fix.changes + orep.refix.changes, orep.fix.before, orep.refix.after,
                               orep.fix.skipped + orep.refix.skipped)
        book.touch_modified()
        out = book.to_bytes()
        bc = compare_blocks(orep.analysis.blocks, REMOVED_ROLES, Book.load(out))
        result['text'] = {'equal': bc.ok, 'length': bc.chars_before, 'summary': bc.summary(),
                          'changes': [{'file': '', 'op': role, 'before': t[:80], 'after': ''}
                                      for role, t in bc.missing[:50]]}
        counts = orep.analysis.counts()
        result['rebuild'] = {
            'roles': [{'role': r, 'name': ROLE_NAMES.get(r, r), 'count': n} for r, n in counts.most_common()],
            'files': len(orep.rebuild.chapters), 'notes': orep.rebuild.notes,
            'vertical': orep.analysis.vertical,
            'removed': [{'role': r, 'name': ROLE_NAMES.get(r, r), 'text': t[:120]} for r, t in orep.rebuild.removed[:300]],
            'removed_total': len(orep.rebuild.removed),
            'structures': [{'name': k, 'level': lv, 'count': n}
                           for (k, lv), n in sorted(orep.rebuild.structures.items(), key=lambda x: -x[1])],
            'suggestions': [{'kind': x['kind'], 'name': SUGGEST_NAMES.get(x['kind'], x['kind']), 'text': x['text']}
                            for x in orep.rebuild.suggestions[:200]],
            'suggestions_total': len(orep.rebuild.suggestions),
        }
    else:
        rep = engine.fix(book, waivers=ws)
        book.touch_modified()
        out = book.to_bytes()
        diff = compare_text(Book.load(original), Book.load(out))
        result['text'] = {'equal': diff.equal, 'length': diff.length, 'summary': diff.summary(),
                          'changes': [{'file': f, 'op': op, 'before': a[:80], 'after': b[:80]}
                                      for f, op, a, b in diff.changes[:50]]}
    tmp = store.path(pid, 'fixed.epub.tmp')
    with open(tmp, 'wb') as f:
        f.write(out)
    os.replace(tmp, store.path(pid, 'fixed.epub'))
    store.write_json(pid, 'fixed.renames.json', WaiverSet.renames_of(book))
    msgs = epubcheck.run(store.path(pid, 'fixed.epub'), locale=EPUBCHECK_LOCALE)
    result.update({
        'changes': [{'rule': r, 'text': t} for r, t in rep.changes],
        'before': _issues_report(rep.before, None, ws),
        'after': _issues_report(rep.after, book, ws, rep.skipped),
        'epubcheck': _epubcheck_report(msgs),
        'size': len(out),
    })
    stats = decision_stats(pid, decisions) if mode == 'rebuild' else {'total': 0, 'llm': 0}
    result['version'] = store.add_version(pid, out, {
        'mode': mode, 'decisions': stats['total'], 'llm': stats['llm'],
        'epubcheck': result['epubcheck'].get('blocking') if result['epubcheck'].get('available') else None,
        'text_ok': result['text']['equal'], 'text': result['text']['summary'],
        'issues': result['after']['total'], 'files': result.get('rebuild', {}).get('files'),
        'notes': result.get('rebuild', {}).get('notes'),
        'options': opt.changed(opts) if mode == 'rebuild' else [], 'custom_title': custom_title})
    store.write_json(pid, 'fix.json', result)
    store.save_version_report(pid, result['version'])
    store.update(pid, status='fixed')


def restore_report(pid: str) -> None:
    """删掉最新版、退回到旧版软件生成的版本（没存当时的报告）：问题清单和 EPUBCheck 按这一版重算；
    修改记录、文字核对、重建详情没法还原，沿用被删那版的，标上 legacy 提示用户。"""
    f = store.read_json(pid, 'fix.json') or {}
    v = store.versions(pid)[0]
    p = store.path(pid, 'fixed.epub')
    book = Book.load(p)
    ws = load_waivers(pid, renames=True)
    f.update({'after': _issues_report(engine.audit(book, waivers=ws), book, ws),
              'epubcheck': _epubcheck_report(epubcheck.run(p, locale=EPUBCHECK_LOCALE)),
              'size': os.path.getsize(p), 'version': v['n'], 'mode': v.get('mode', f.get('mode')), 'legacy': True})
    if v.get('mode') != 'rebuild':
        f.pop('rebuild', None)
    f.pop('decisions_changed', None)
    store.write_json(pid, 'fix.json', f)
    store.save_version_report(pid, v['n'])
    store.update(pid, status='fixed', message='')


def decision_stats(pid: str, decisions: dict) -> dict:
    """用户决定的条数，其中有多少与大模型的意见一致（视为采纳了大模型建议）。"""
    llm = store.read_json(pid, 'llm.json') or {}
    n = sum(len(decisions.get(k) or {}) for k in ('clusters', 'kinds', 'items', 'heads', 'matter', 'alts', 'titles', 'drop'))
    m = 0
    for k, v in (decisions.get('clusters') or {}).items():
        m += (llm.get('clusters') or {}).get(k, {}).get('role') == v
    for k, v in (decisions.get('items') or {}).items():
        m += (llm.get('items') or {}).get(k, {}).get('accept') == v
    for k, v in (decisions.get('heads') or {}).items():
        m += (llm.get('heads') or {}).get(k, {}).get('kind') == v
    for k, v in (decisions.get('matter') or {}).items():
        m += (llm.get('heads') or {}).get(k, {}).get('matter') == v
    for k, v in (decisions.get('titles') or {}).items():      # 采纳的大模型建议名称
        m += (llm.get('heads') or {}).get(k, {}).get('title') == v
    m += sum(1 for k in (decisions.get('alts') or {}) if k in (llm.get('alts') or {}))
    return {'total': n, 'llm': m}


def summary(pid: str) -> dict:
    """详情页「③ 确认」那一栏的概况。"""
    b = store.read_json(pid, 'board.json')
    llm = store.read_json(pid, 'llm.json')
    d = board.load(store.path(pid, 'decisions.json'))
    out = {'board': None, 'llm': None, 'decisions': decision_stats(pid, d)}
    if b:
        out['board'] = {'clusters': len(b.get('clusters', [])), 'heads': len(b.get('heads', [])),
                        'structures': sum(k['total'] for k in b.get('structures', [])),
                        'suggestions': sum(1 for s in b.get('suggestions', []) if s.get('actionable'))}
    if llm:
        out['llm'] = {'opinions': sum(len(llm.get(k) or {}) for k in ('clusters', 'items', 'heads', 'alts')),
                      'cost': (llm.get('usage') or {}).get('cost'), 'errors': llm.get('errors', [])}
    return out


def is_epub_like(data: bytes) -> bool:
    return data[:2] == b'PK'



LLM_TASKS = {'clusters', 'structures', 'heads', 'alts'}


def llm(pid: str, wanted: list[str], prev: str = 'fixed') -> None:
    """大模型分析：对当前确认板（按已保存的决定重新分析）逐项给判断，结果写 llm.json，不改书。"""
    from ..llm import tasks as llm_tasks
    from ..llm.client import LLM, LLMError
    from ..llm.settings import LLMSettings
    store.update(pid, status='thinking', message='大模型分析：准备中')
    try:
        client = LLM(LLMSettings.load(store.root()), os.path.join(store.root(), 'llm-cache'))
        book = Book.load(store.path(pid, 'original.epub'))
        decisions = board.load(store.path(pid, 'decisions.json'))
        store.update(pid, message='大模型分析：先按当前决定重新分析书的结构（大书要一两分钟）')
        orep = optimize(book, decisions=decisions, options=store.read_json(pid, 'options.json'))

        def progress(done, total, note=None):
            if note:
                store.update(pid, message=f'大模型分析：{note}')
            elif done % 3 == 0 or done == total:
                store.update(pid, message=f'大模型分析：段落、结构、图片 {done}/{total}')
        # 传同一个 book：规范修复可能改过图片文件名，图片键按修复后的路径算（重建不动图片）
        res = llm_tasks.run(client, orep.analysis, orep.rebuild.head_kind, set(wanted) & LLM_TASKS, progress, book)
        res['base_url'] = client.settings.effective_base_url
        store.write_json(pid, 'llm.json', res)
        store.update(pid, status=prev, message='')
    except LLMError as e:
        store.update(pid, status=prev, message=f'大模型分析没有完成：{e}')
