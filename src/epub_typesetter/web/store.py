"""项目存储：每本上传的书一个目录。

    {DATA_DIR}/{id}/meta.json      状态与基本信息
                   original.epub   上传原件（永不修改）；上传的是 Kindle 格式或 TXT 时，是转换出的 EPUB
                   source.<ext>    上传的 Kindle 或 TXT 原文件（mobi / azw / azw3 / txt，永不修改）
                   fixed.epub      最近一次生成的结果
                   versions/vN.epub、vN.json   每次生成各留一份（最近 5 份）与摘要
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


def add_version(pid: str, data: bytes, summary: dict) -> int:
    """存一份新版本，返回版本号；超过 MAX_VERSIONS 时删最旧的。"""
    d = path(pid, 'versions')
    os.makedirs(d, exist_ok=True)
    old = versions(pid)
    n = (old[0]['n'] + 1) if old else 1
    with open(os.path.join(d, f'v{n}.epub'), 'wb') as f:
        f.write(data)
    summary = {**summary, 'n': n, 'created': time.time(), 'size': len(data)}
    with open(os.path.join(d, f'v{n}.json'), 'w', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False)
    for v in old[MAX_VERSIONS - 1:]:
        for ext in ('epub', 'json'):
            try:
                os.remove(os.path.join(d, f'v{v["n"]}.{ext}'))
            except FileNotFoundError:
                pass
    return n
