"""项目存储：每本上传的书一个目录。

    {DATA_DIR}/{id}/meta.json      状态与基本信息
                   original.epub   上传原件（永不修改）；上传的是 Kindle 格式或 TXT 时，是转换出的 EPUB
                   source.<ext>    上传的 Kindle 或 TXT 原文件（mobi / azw / azw3 / txt，永不修改）
                   fixed.epub      最近一次生成的结果
                   versions/vN.epub、vN.json   每次生成各留一份（最近 5 份）与摘要
                   versions/vN.fix.json、vN.renames.json  该版的修复报告与改名链（删掉最新版时退回上一版用）
                   audit.json      体检报告
                   fix.json        修复报告
                   waivers.json    按书豁免（guide/07 §7 格式）
                   fixed.renames.json  修复时的改名链（原路径 → 输出路径），豁免据此匹配输出文件
                   board.json      确认板（排版重建时生成）
                   decisions.json  用户在确认板上的决定（排版重建时读取）
                   llm.json        大模型对确认板各项的判断（只供采纳，不直接改书）
    {DATA_DIR}/settings.json       全局设置（大模型地址、令牌、模型；权限 600）
    {DATA_DIR}/llm-cache/          大模型调用结果缓存（按内容哈希）

不使用用户提供的文件名作路径，id 由服务端生成。
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import threading
import time
from dataclasses import asdict, dataclass, field

DATA_DIR = os.environ.get('EPUBTS_DATA', '/data')
ID_RE = re.compile(r'^[0-9a-f]{12}$')
_lock = threading.Lock()


@dataclass
class Meta:
    id: str
    filename: str
    size: int
    created: float
    status: str = 'queued'        # queued / auditing / ready / fixing / thinking / fixed / error
    message: str = ''
    title: str = ''               # 生效的书名：用户改过就是改后的（custom_title），否则是原书的
    author: str = ''
    version: str = ''
    source_format: str = ''       # 上传的是 Kindle 格式或 TXT 时：mobi / azw / azw3 / txt（体检前先转成 original.epub）
    original_title: str = ''      # 原书的 dc:title（体检时记下）
    custom_title: str = ''        # 用户改的书名；空 = 用原书名。生成时写进 OPF 与 NCX
    last_version: int = 0         # 用过的最大版本号：删掉最新版后再生成，也不重复用同一个号
    updated: float = field(default_factory=time.time)


def root() -> str:
    os.makedirs(DATA_DIR, exist_ok=True)
    return DATA_DIR


def path(pid: str, name: str = '') -> str:
    if not ID_RE.match(pid):
        raise KeyError(pid)
    return os.path.join(root(), pid, name) if name else os.path.join(root(), pid)


def create(filename: str, data: bytes, source_format: str = '') -> Meta:
    """source_format 为空：data 是 EPUB，存成 original.epub；否则是 Kindle 原文件，存成 source.<格式>。"""
    pid = secrets.token_hex(6)
    os.makedirs(path(pid))
    with open(path(pid, f'source.{source_format}' if source_format else 'original.epub'), 'wb') as f:
        f.write(data)
    clean_name = re.sub(r'[\x00-\x1f/\\]', '_', os.path.basename(filename or 'book.epub'))[:200]
    meta = Meta(pid, clean_name, len(data), time.time(), source_format=source_format)
    save_meta(meta)
    return meta


def save_meta(meta: Meta) -> None:
    meta.updated = time.time()
    with _lock:
        tmp = path(meta.id, 'meta.json.tmp')
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(asdict(meta), f, ensure_ascii=False)
        os.replace(tmp, path(meta.id, 'meta.json'))


def load_meta(pid: str) -> Meta:
    with open(path(pid, 'meta.json'), encoding='utf-8') as f:
        return Meta(**json.load(f))


def update(pid: str, **kw) -> Meta:
    m = load_meta(pid)
    for k, v in kw.items():
        setattr(m, k, v)
    save_meta(m)
    return m


def list_all() -> list[Meta]:
    out = []
    for name in os.listdir(root()):
        if ID_RE.match(name) and os.path.exists(path(name, 'meta.json')):
            try:
                out.append(load_meta(name))
            except (OSError, ValueError, TypeError):
                continue
    return sorted(out, key=lambda m: m.created, reverse=True)


def write_json(pid: str, name: str, obj) -> None:
    tmp = path(pid, name + '.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path(pid, name))


def read_json(pid: str, name: str):
    p = path(pid, name)
    if not os.path.exists(p):
        return None
    with open(p, encoding='utf-8') as f:
        return json.load(f)


def delete(pid: str) -> None:
    shutil.rmtree(path(pid), ignore_errors=True)


MAX_VERSIONS = 5


def versions(pid: str) -> list[dict]:
    """生成过的版本（新的在前）。"""
    d = path(pid, 'versions')
    if not os.path.isdir(d):
        return []
    out = []
    for name in os.listdir(d):
        if re.fullmatch(r'v\d+\.json', name):
            with open(os.path.join(d, name), encoding='utf-8') as f:
                out.append(json.load(f))
    return sorted(out, key=lambda v: -v['n'])


def _remove_version_files(d: str, n: int) -> None:
    for ext in ('epub', 'json', 'fix.json', 'renames.json'):
        try:
            os.remove(os.path.join(d, f'v{n}.{ext}'))
        except FileNotFoundError:
            pass


def _snapshot_latest(pid: str) -> None:
    """把当前的修复报告、改名链存到它所属的版本旁边（旧版软件生成的版本没存，补上）。"""
    d = path(pid, 'versions')
    fix = read_json(pid, 'fix.json')
    if not fix or not fix.get('version'):
        return
    n = fix['version']
    if os.path.exists(os.path.join(d, f'v{n}.epub')) and not os.path.exists(os.path.join(d, f'v{n}.fix.json')):
        shutil.copyfile(path(pid, 'fix.json'), os.path.join(d, f'v{n}.fix.json'))
        if os.path.exists(path(pid, 'fixed.renames.json')):
            shutil.copyfile(path(pid, 'fixed.renames.json'), os.path.join(d, f'v{n}.renames.json'))


def add_version(pid: str, data: bytes, summary: dict) -> int:
    """存一份新版本，返回版本号；超过 MAX_VERSIONS 时删最旧的。"""
    d = path(pid, 'versions')
    os.makedirs(d, exist_ok=True)
    _snapshot_latest(pid)                      # 此时 fix.json 还是上一版的
    old = versions(pid)
    n = max([v['n'] for v in old] + [load_meta(pid).last_version]) + 1
    update(pid, last_version=n)
    with open(os.path.join(d, f'v{n}.epub'), 'wb') as f:
        f.write(data)
    summary = {**summary, 'n': n, 'created': time.time(), 'size': len(data)}
    with open(os.path.join(d, f'v{n}.json'), 'w', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False)
    for v in old[MAX_VERSIONS - 1:]:
        _remove_version_files(d, v['n'])
    return n


def save_version_report(pid: str, n: int) -> None:
    """生成完成后：把这一版的修复报告、改名链随版本存一份。"""
    d = path(pid, 'versions')
    shutil.copyfile(path(pid, 'fix.json'), os.path.join(d, f'v{n}.fix.json'))
    if os.path.exists(path(pid, 'fixed.renames.json')):
        shutil.copyfile(path(pid, 'fixed.renames.json'), os.path.join(d, f'v{n}.renames.json'))


def delete_version(pid: str, n: int) -> str:
    """删掉第 n 版。删的是最新版时，当前成品（fixed.epub、fix.json、改名链）退回到剩下的最新一版；
    全删光了就回到没生成过的状态。返回 'old'（删的是旧版）、'restored'（已退回上一版）、
    'legacy'（退回的那版是旧版软件生成的、没存报告，需要重算报告）、'none'（一个版本也不剩）。"""
    d = path(pid, 'versions')
    vs = versions(pid)
    if n not in [v['n'] for v in vs]:
        raise KeyError(n)
    _snapshot_latest(pid)
    _remove_version_files(d, n)
    if n != vs[0]['n']:
        return 'old'
    rest = versions(pid)
    if not rest:
        for name in ('fixed.epub', 'fix.json', 'fixed.renames.json'):
            try:
                os.remove(path(pid, name))
            except FileNotFoundError:
                pass
        update(pid, status='ready')
        return 'none'
    m = rest[0]['n']
    tmp = path(pid, 'fixed.epub.tmp')
    shutil.copyfile(os.path.join(d, f'v{m}.epub'), tmp)
    os.replace(tmp, path(pid, 'fixed.epub'))
    report = os.path.join(d, f'v{m}.fix.json')
    if not os.path.exists(report):
        return 'legacy'
    shutil.copyfile(report, path(pid, 'fix.json'))
    renames = os.path.join(d, f'v{m}.renames.json')
    if os.path.exists(renames):
        shutil.copyfile(renames, path(pid, 'fixed.renames.json'))
    return 'restored'
