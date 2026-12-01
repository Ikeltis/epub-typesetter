"""实时预览：直接把 EPUB 包里的文件按原路径交给浏览器，章节在网页的预览框里像阅读器一样渲染。

    /api/books/{id}/view/{which}/{包内路径}   which = original、fixed、vN
    /api/books/{id}/spine/{which}            章节列表（spine 顺序，带标题）

书里的脚本一律不执行：响应头带 CSP（script-src 'none'），预览框本身也是不允许脚本的 sandbox。
"""
from __future__ import annotations

import mimetypes
import os
import posixpath
import re
import threading
import zipfile
from functools import lru_cache

from ..book import NS, XHTML_TYPES, Book
from . import store

_lock = threading.Lock()
MIME = {'.xhtml': 'application/xhtml+xml', '.html': 'application/xhtml+xml', '.htm': 'application/xhtml+xml',
        '.css': 'text/css', '.svg': 'image/svg+xml', '.otf': 'font/otf', '.ttf': 'font/ttf', '.woff': 'font/woff',
        '.woff2': 'font/woff2', '.ncx': 'application/xml', '.opf': 'application/xml'}
CSP = "default-src 'self' data: blob:; script-src 'none'; object-src 'none'; style-src 'self' 'unsafe-inline' data:"


def epub_path(pid: str, which: str) -> str | None:
    if which in ('original', 'fixed'):
        p = store.path(pid, f'{which}.epub')
    elif re.fullmatch(r'v\d{1,6}', which):
        p = os.path.join(store.path(pid, 'versions'), f'{which}.epub')
    else:
        return None
    return p if os.path.exists(p) else None


@lru_cache(maxsize=8)
def _zip(path: str, mtime: float) -> zipfile.ZipFile:
    return zipfile.ZipFile(path)


def read(pid: str, which: str, inner: str) -> tuple[bytes, str] | None:
    """项目某个版本的包内文件 → (内容, MIME)。路径不规范或不存在时返回 None。"""
    return read_file(epub_path(pid, which), inner)


def read_file(p: str | None, inner: str) -> tuple[bytes, str] | None:
    """EPUB 文件 p 的包内文件 → (内容, MIME)；项目预览和独立阅读器共用。"""
    inner = posixpath.normpath(inner).lstrip('/')
    if p is None or inner.startswith('..') or inner in ('.', ''):
        return None
    with _lock:
        z = _zip(p, os.path.getmtime(p))
        try:
            data = z.read(inner)
        except KeyError:
            return None
    ext = posixpath.splitext(inner)[1].lower()
    return data, MIME.get(ext) or mimetypes.guess_type(inner)[0] or 'application/octet-stream'


def _title_of(book: Book, path: str) -> str:
    try:
        root = book.tree(path).getroot()
    except Exception:
        return ''
    from ..rebuild import _nav_label            # 与目录同一套取法：<br/> 处补空格，纯图片标题取 alt
    x = '{%s}' % NS['xhtml']
    for tag in ('h1', 'h2', 'h3', 'h4'):
        h = root.find(f'.//{x}body//{x}{tag}')
        label = _nav_label(h) if h is not None else ''
        if label:
            return re.sub(r'\s+', ' ', label).strip()[:40]
    t = root.find(f'{x}head/{x}title')
    return (t.text or '').strip()[:40] if t is not None else ''


def _toc_entries(book: Book) -> list:
    """书的目录条目（层级、文字、文件）：先用 NCX，没有就读 nav 的 toc。"""
    from ..nav import Entry, entries_from_ncx
    out = entries_from_ncx(book)
    if out:
        return out
    nav = next((i for i in book.manifest() if 'nav' in i.properties and i.path in book.files), None)
    if nav is None:
        return []
    x = '{%s}' % NS['xhtml']
    root = book.tree(nav.path).getroot()
    toc = next((n for n in root.iter(x + 'nav') if 'toc' in (n.get('{%s}type' % NS['epub']) or '')), None)

    def walk(ol, depth):
        for li in ol.findall(x + 'li'):
            a = li.find(x + 'a')
            if a is not None and a.get('href'):
                out.append(Entry(depth, re.sub(r'\s+', ' ', ''.join(a.itertext())).strip(),
                                 Book.resolve(nav.path, a.get('href')), a.get('href').partition('#')[2]))
            sub = li.find(x + 'ol')
            if sub is not None:
                walk(sub, depth + 1)
    if toc is not None and toc.find(x + 'ol') is not None:
        walk(toc.find(x + 'ol'), 1)
    return out


@lru_cache(maxsize=16)
def _spine(path: str, mtime: float) -> list[dict]:
    """阅读顺序里的章节文件：标题、在书目录里的层级（depth，0 为最上层）、所属的最上层条目（part，如部名）。
    不在目录里的文件（封面等）沿用前一个文件的层级和所属。"""
    book = Book.load(path)
    where: dict[str, tuple[int, str, str]] = {}          # 文件 → (层级, 目录文字, 所属最上层)
    top = ''
    for e in _toc_entries(book):
        if e.depth == 1:
            top = e.label
        if e.path not in where:
            where[e.path] = (e.depth - 1, e.label, top if e.depth > 1 else '')
    out, depth, part = [], 0, ''
    for it in book.spine_items():
        if it.media_type not in XHTML_TYPES or it.path not in book.files:
            continue
        title = _title_of(book, it.path)
        if not title and 'cover' in it.path.lower():
            title = '封面'
        if it.path in where:
            depth, label, part = where[it.path]
            title = re.sub(r'\s+', ' ', label).strip()[:40] or title     # 与书的目录同一文字
        out.append({'path': it.path, 'title': title or posixpath.basename(it.path), 'depth': depth, 'part': part})
    return out


def spine(pid: str, which: str) -> list[dict] | None:
    return spine_file(epub_path(pid, which))


def spine_file(p: str | None) -> list[dict] | None:
    if p is None:
        return None
    return _spine(p, os.path.getmtime(p))

