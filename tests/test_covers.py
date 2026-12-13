"""界面左上角的封面图：web/covers.py 只读 OPF 找封面。"""
from conftest import OPF2, make_epub

from epub_typesetter.web import covers


def _write(tmp_path, name, data):
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


def test_epub2_meta_cover(tmp_path):
    f = _write(tmp_path, 'a.epub', make_epub())
    assert covers.find([f]) == (f, 'OEBPS/Images/cover.jpg')


def test_cover_by_filename_when_not_declared(tmp_path):
    opf = OPF2.replace('<meta name="cover" content="cover-img"/>', '').replace('id="cover-img"', 'id="img1"')
    f = _write(tmp_path, 'b.epub', make_epub({'OEBPS/content.opf': opf}))
    assert covers.find([f]) == (f, 'OEBPS/Images/cover.jpg')


def test_no_cover_falls_through(tmp_path):
    opf = OPF2.replace('<meta name="cover" content="cover-img"/>', '').replace(
        '<item id="cover-img" href="Images/cover.jpg" media-type="image/jpeg"/>', '')
    f = _write(tmp_path, 'c.epub', make_epub({'OEBPS/content.opf': opf}, drop=('OEBPS/Images/cover.jpg',)))
    assert covers.find([f, str(tmp_path / 'missing.epub')]) is None
