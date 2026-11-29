"""Baca/tulis EPUB tanpa merusak struktur (XHTML, spine, TOC, gambar)."""

from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

XHTML_NS = "http://www.w3.org/1999/xhtml"
OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
NCX_NS = "http://www.daisy.org/z3986/2005/ncx/"
CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"

TRANSLATABLE_TAGS = {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "div-caption"}
HEADING_TAGS = {"h1", "h2", "h3", "h4"}
INLINE_TAGS = {"em", "i", "b", "strong", "span", "a", "img", "small", "sup", "sub",
               "ruby", "rt", "br"}
SKIP_CLASSES = {"copyright", "copyright-space", "page-break", "orn"}

# dokumen yang tidak diterjemahkan (halaman depan/belakang non-cerita)
SKIP_HREF_HINTS = ("cover.xhtml", "titlepage.xhtml", "copyright.xhtml", "toc.xhtml",
                   "newsletter", "photo-insert.xhtml", "personblurb.xhtml")

PAGE_ANCHOR_RE = re.compile(r"^page-\d+")


def local(tag: str) -> str:
    return tag.split("}", 1)[1] if isinstance(tag, str) and "}" in tag else (tag or "")


def _strip_ns_decls(xml: str) -> str:
    return re.sub(r'\s+xmlns(:\w+)?="[^"]*"', "", xml)


def fix_ampersands(xml: str) -> str:
    """`&` mentah (bukan entitas) membuat parse gagal — perbaiki sebelum write-back."""
    return re.sub(r"&(?!#\d+;|#x[0-9a-fA-F]+;|[a-zA-Z][a-zA-Z0-9]*;)", "&amp;", xml)


@dataclass
class Paragraph:
    path: tuple[int, ...]
    tag: str
    cls: str
    kind: str          # paragraph|heading
    src_text: str
    plain: str
    tag_sig: tuple[str, ...]
    anchors: tuple = ()          # ((posisi relatif 0..1, id), ...) penanda halaman


@dataclass
class DocText:
    href: str
    title: str
    paragraphs: list[Paragraph] = field(default_factory=list)
    chars: int = 0


class EpubBook:
    """Satu volume EPUB, dibuka dari zip atau dari folder hasil ekstrak."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._zip: zipfile.ZipFile | None = None
        self._root: Path | None = None
        self._names: list[str] = []
        if self.path.is_dir():
            self._root = self.path
            self._names = [
                str(p.relative_to(self._root)).replace("\\", "/")
                for p in self._root.rglob("*") if p.is_file()
            ]
        else:
            self._zip = zipfile.ZipFile(self.path)
            self._names = [i.filename for i in self._zip.infolist() if not i.is_dir()]
        self.opf_path = self._find_opf()
        self.opf_dir = str(Path(self.opf_path).parent).replace("\\", "/")
        if self.opf_dir == ".":
            self.opf_dir = ""
        self._parse_opf()
        self.nav_titles = self._parse_ncx()

    # -- akses mentah ----------------------------------------------------
    def read(self, name: str) -> bytes:
        name = name.replace("\\", "/")
        if self._root is not None:
            return (self._root / name).read_bytes()
        assert self._zip is not None
        return self._zip.read(name)

    def names(self) -> list[str]:
        return list(self._names)

    def close(self) -> None:
        if self._zip is not None:
            self._zip.close()

    def __enter__(self) -> "EpubBook":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- OPF -------------------------------------------------------------
    def _find_opf(self) -> str:
        default = "OEBPS/content.opf"
        for n in self._names:
            if n.endswith("container.xml"):
                root = etree.fromstring(self.read(n))
                for ref in root.iter():
                    if local(ref.tag) == "rootfile":
                        return ref.get("full-path", default)
        if default in self._names:
            return default
        for n in self._names:
            if n.endswith(".opf"):
                return n
        raise SystemExit(f"Tidak menemukan content.opf di {self.path}")

    def _parse_opf(self) -> None:
        root = etree.fromstring(self.read(self.opf_path))
        self.manifest: dict[str, dict] = {}
        self.spine: list[str] = []
        self.meta: dict[str, str] = {}
        for el in root.iter():
            name = local(el.tag)
            if name == "item":
                self.manifest[el.get("id", "")] = {
                    "href": el.get("href", ""),
                    "type": el.get("media-type", ""),
                    "props": el.get("properties", ""),
                }
            elif name == "itemref":
                self.spine.append(el.get("idref", ""))
            elif name in ("title", "creator", "language", "publisher"):
                self.meta.setdefault(name, (el.text or "").strip())

    def _parse_ncx(self) -> dict[str, str]:
        titles: dict[str, str] = {}
        ncx = next((h for h in self.manifest.values() if "ncx" in h["type"]), None)
        if not ncx:
            return titles
        path = self._join(self.opf_dir, ncx["href"])
        try:
            root = etree.fromstring(self.read(path))
        except Exception:
            return titles
        for nav in root.iter("{%s}navPoint" % NCX_NS):
            label = nav.find("{%s}navLabel" % NCX_NS)
            content = nav.find("{%s}content" % NCX_NS)
            if label is None or content is None:
                continue
            text_el = label.find("{%s}text" % NCX_NS)
            text = (text_el.text if text_el is not None else label.text) or ""
            text = text.strip()
            src = (content.get("src") or "").split("#")[0]
            if text and src:
                titles[self._join(self.opf_dir, src)] = text
        return titles

    @staticmethod
    def _join(base: str, href: str) -> str:
        return (f"{base}/{href}" if base else href).replace("./", "")

    # -- dokumen ---------------------------------------------------------
    def spine_docs(self) -> list[dict]:
        docs = []
        for idref in self.spine:
            item = self.manifest.get(idref)
            if not item or "xhtml" not in item["type"]:
                continue
            href = self._join(self.opf_dir, item["href"])
            docs.append({"id": idref, "href": href,
                         "title": self.nav_titles.get(href, ""),
                         "skip": any(h in href for h in SKIP_HREF_HINTS)})
        return docs

    def parse_doc(self, href: str) -> DocText:
        data = self.read(href)
        root = etree.fromstring(data, etree.XMLParser(recover=True, resolve_entities=False))
        body = next((e for e in root.iter() if local(e.tag) == "body"), None)
        doc = DocText(href=href, title=self.nav_titles.get(href, ""))
        if body is None:
            return doc
        for el in body.iter():
            tag = local(el.tag)
            if tag not in TRANSLATABLE_TAGS:
                continue
            cls = el.get("class", "") or ""
            if any(c in SKIP_CLASSES for c in cls.split()):
                continue
            path = self._path_of(el, body)
            if path is None:
                continue
            plain = " ".join("".join(el.itertext()).split())
            if len(plain) < 2 or not re.search(r"[A-Za-z]{2,}", plain):
                continue
            if tag in HEADING_TAGS:
                doc.paragraphs.append(Paragraph(path, tag, cls, "heading", plain, plain, ()))
            else:
                inner, sig, anchors = self._inner(el)
                if not inner.strip():
                    continue
                doc.paragraphs.append(
                    Paragraph(path, tag, cls, "paragraph", inner, plain, tuple(sig), anchors)
                )
        doc.chars = sum(len(p.plain) for p in doc.paragraphs)
        return doc

    @staticmethod
    def _path_of(el, body) -> tuple[int, ...] | None:
        path: list[int] = []
        node = el
        while node is not body:
            parent = node.getparent()
            if parent is None:
                return None
            path.append(parent.index(node))
            node = parent
        return tuple(reversed(path))

    @staticmethod
    def _inner(el):
        parts: list[str] = []
        sig: list[str] = []
        anchors: list[tuple[int, str]] = []
        plain_len = 0

        def add_text(chunk: str, plen: int | None = None) -> None:
            nonlocal plain_len
            if not chunk:
                return
            parts.append(chunk)
            plain_len += len(chunk) if plen is None else plen

        if el.text:
            add_text(el.text)
        for ch in el:
            name = local(ch.tag)
            if name == "a" and PAGE_ANCHOR_RE.match(ch.get("id", "") or ""):
                anchors.append((plain_len, ch.get("id")))
                add_text(ch.tail or "")
                continue
            if name in INLINE_TAGS:
                attrs = {k: v for k, v in ch.attrib.items() if local(k) != "xmlns"}
                sig.append(name + "".join(f"[{k}={v}]" for k, v in sorted(attrs.items())))
            parts.append(_strip_ns_decls(etree.tostring(ch, encoding="unicode", with_tail=False)))
            plain_len += len("".join(ch.itertext()))
            add_text(ch.tail or "", 0)
        total = max(1, plain_len)
        rel = tuple((round(off / total, 4), aid) for off, aid in anchors)
        return "".join(parts), sig, rel


def render_doc(data: bytes, updates: dict[tuple[int, ...], str], plain_kinds: set,
               anchors: dict | None = None) -> bytes:
    """Tulis ulang satu dokumen XHTML dengan isi paragraf hasil terjemahan."""
    parser = etree.XMLParser(recover=True, resolve_entities=False, remove_blank_text=False)
    tree = etree.parse(io.BytesIO(data), parser)
    body = next((e for e in tree.iter() if local(e.tag) == "body"), None)
    if body is None:
        return data
    anchors = anchors or {}
    for path, text in updates.items():
        el = _walk(body, path)
        if el is None:
            continue
        if path in plain_kinds:
            _set_plain(el, text)
        else:
            _set_inner(el, text)
            for frac, aid in anchors.get(path, ()):
                _insert_anchor(el, float(frac), str(aid))
    return etree.tostring(tree, encoding="utf-8", xml_declaration=True)


def _insert_anchor(el, frac: float, anchor_id: str) -> None:
    """Kembalikan penanda halaman (<a id="page-NNN">) ke posisi relatif semula."""
    node = etree.Element("{%s}a" % XHTML_NS)
    node.set("id", anchor_id)
    holders = [e for e in el.iter() if e is not el and (e.text or "").strip()]
    if not holders:
        el.insert(0, node)
        return
    total = sum(len(e.text) for e in holders) or 1
    target = frac * total
    acc = 0
    for holder in holders:
        length = len(holder.text)
        if acc + length >= target:
            parent = holder.getparent()
            parent.insert(parent.index(holder), node)
            return
        acc += length
    el.append(node)


def _walk(body, path: tuple[int, ...]):
    node = body
    for idx in path:
        if idx >= len(node):
            return None
        node = node[idx]
    return node


def _set_plain(el, text: str) -> None:
    """Ganti teks judul tanpa membongkar markup di dalamnya."""
    holders = [e for e in el.iter() if (e.text or "").strip()]
    if not holders:
        el.text = text
        return
    target = holders[-1]
    target.text = text
    for other in holders:
        if other is not target:
            other.text = ""


def _set_inner(el, text: str) -> None:
    frag = fix_ampersands(text.strip())
    try:
        wrapper = etree.fromstring(
            f'<r xmlns="{XHTML_NS}">{frag}</r>'.encode("utf-8"),
            etree.XMLParser(recover=True),
        )
    except etree.XMLSyntaxError:
        wrapper = None
    for child in list(el):
        el.remove(child)
    el.text = None
    if wrapper is None:
        el.text = re.sub(r"<[^>]+>", "", frag)
        return
    el.text = wrapper.text
    for child in list(wrapper):
        wrapper.remove(child)
        el.append(child)


def pack_epub(src: EpubBook, out_path: Path, replacements: dict[str, bytes],
              toc_titles: dict[str, str] | None = None) -> Path:
    """Salin EPUB asli, ganti dokumen yang diterjemahkan, perbarui judul TOC."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    toc_titles = {k: v for k, v in (toc_titles or {}).items() if v}
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zout:
        zout.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        for name in src.names():
            if name == "mimetype":
                continue
            try:
                data = replacements.get(name, src.read(name))
            except KeyError:
                continue
            if toc_titles and (name.endswith("toc.ncx") or name.endswith("toc.xhtml")):
                data = _retitle_toc(data, toc_titles)
            if name.endswith(".opf"):
                data = _retitle_opf(data)
            zout.writestr(name, data)
    return out_path


def _norm_title(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _retitle_toc(data: bytes, mapping: dict[str, str]) -> bytes:
    text = data.decode("utf-8", errors="replace")
    for old, new in sorted(mapping.items(), key=lambda kv: -len(kv[0])):
        text = re.sub(r"(?<=>)\s*" + re.escape(old) + r"\s*(?=<)",
                      lambda m: new, text)
    return text.encode("utf-8")


def _retitle_opf(data: bytes) -> bytes:
    text = data.decode("utf-8", errors="replace")
    text = re.sub(
        r"(<dc:title[^>]*>)(.*?)(</dc:title>)",
        lambda m: m.group(1) + re.sub(r"\s*\((?:Indonesian|ID)\)$", "", m.group(2))
        + " (Indonesian)" + m.group(3),
        text, count=1, flags=re.S,
    )
    return text.encode("utf-8")


def tag_signature(text: str) -> list[str]:
    """Tanda tangan tag inline dari string hasil model (untuk QC)."""
    try:
        wrapper = etree.fromstring(
            f'<r xmlns="{XHTML_NS}">{fix_ampersands(text)}</r>'.encode("utf-8"),
            etree.XMLParser(recover=True),
        )
    except etree.XMLSyntaxError:
        return []
    sig = []
    for el in wrapper.iter():
        if el is wrapper:
            continue
        name = local(el.tag)
        if name not in INLINE_TAGS:
            continue
        attrs = {k: v for k, v in el.attrib.items() if local(k) != "xmlns"}
        sig.append(name + "".join(f"[{k}={v}]" for k, v in sorted(attrs.items())))
    return sig


def describe_book(path: Path) -> str:
    with EpubBook(path) as book:
        rows = []
        for doc in book.spine_docs():
            if doc["skip"]:
                continue
            d = book.parse_doc(doc["href"])
            if d.chars < 200:
                continue
            rows.append(f"  {doc['href']:<28} {d.chars:>7} char  {doc['title'] or '(tanpa judul)'}")
        return "\n".join(rows) or "  (tidak ada dokumen teks)"


__all__ = ["EpubBook", "DocText", "Paragraph", "render_doc", "pack_epub",
           "tag_signature", "describe_book", "json"]
