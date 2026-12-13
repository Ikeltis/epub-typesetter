"""书的封面图：给界面左上角显示用。只读 container.xml 和 OPF，不把整本书读进内存。

找封面的顺序（与 upgrade.py 一致）：
1. EPUB 3：manifest 里 properties 含 cover-image 的图片；
2. EPUB 2：<meta name="cover" content="图片 id">；
3. 都没有：id 或文件名里带 cover 的图片。
"""
from __future__ import annotations

import os
import zipfile
from functools import lru_cache

from ..book import NS, Book

IMAGE_TYPES = ('image/jpeg', 'image/png', 'image/gif', 'image/webp', 'image/svg+xml')


@lru_cache(maxsize=64)
def _cover_path(epub: str, mtime: float) -> str | None:   # mtime 只用于让缓存在文件变了以后失效
    with zipfile.ZipFile(epub) as z:
        names = set(z.namelist())
        files = {'META-INF/container.xml': z.read('META-INF/container.xml')} if 'META-INF/container.xml' in names else {}
        opfs = [n for n in names if n.lower().endswith('.opf')]
        for n in opfs:
            files[n] = z.read(n)
    try:
        book = Book(files)
        items = book.manifest()
    except Exception:   # 包坏了就当没有封面，界面退回题签
        return None
    images = [i for i in items if i.media_type in IMAGE_TYPES and i.path in names]
    hit = next((i for i in images if 'cover-image' in i.properties), None)
    if hit is None:
        md = book.opf.find('opf:metadata', NS)
        meta = md.find("opf:meta[@name='cover']", NS) if md is not None else None
        cid = meta.get('content') if meta is not None else None
        hit = next((i for i in images if cid and i.id == cid), None)
    if hit is None:
        hit = next((i for i in images if 'cover' in i.id.lower() or 'cover' in os.path.basename(i.path).lower()), None)
    return hit.path if hit else None


def find(epubs: list[str]) -> tuple[str, str] | None:
    """在几个候选 EPUB 里依次找封面，返回 (epub 文件, 包内路径)。"""
    for f in epubs:
        if os.path.exists(f):
            p = _cover_path(f, os.path.getmtime(f))
            if p:
                return f, p
    return None
