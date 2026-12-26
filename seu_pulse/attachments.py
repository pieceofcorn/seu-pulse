"""Bounded in-memory extraction of Office Open XML. Never open embedded objects."""

from io import BytesIO
import re
from zipfile import ZipFile
from lxml import etree


def office(data):
    with ZipFile(BytesIO(data)) as z:
        names = z.namelist()
        if (
            len(names) > 1500
            or sum(x.file_size for x in z.infolist()) > 24 * 1024**2
            or any(n.lower().endswith("vbaproject.bin") for n in names)
        ):
            raise ValueError("附件过大或含宏")

        def read(name):
            root = etree.fromstring(
                z.read(name),
                etree.XMLParser(
                    resolve_entities=False, load_dtd=False, no_network=True
                ),
            )
            if root.getroottree().docinfo.doctype:
                raise ValueError("附件不能包含 DTD")
            return root

        def text(node):
            return "".join(t.text or "" for t in node.iter("{*}t"))

        strings = []
        if "word/document.xml" in names:
            method, parts = "DOCX", ["word/document.xml"]
        elif "xl/workbook.xml" in names:
            method, parts = (
                "XLSX",
                [n for n in names if re.fullmatch(r"xl/worksheets/sheet\d+.xml", n)],
            )
            if "xl/sharedStrings.xml" in names:
                strings = [text(s) for s in read("xl/sharedStrings.xml").iter("{*}si")]
        else:
            method, parts = (
                "PPTX",
                [n for n in names if re.fullmatch(r"ppt/slides/slide\d+.xml", n)],
            )
        if not parts:
            raise ValueError("不支持该附件类型")

        def cell(c):
            v = c.findtext("{*}v") or ""
            if c.get("t") == "s":
                v = strings[int(v)]
            return (c.get("r") or "") + "=" + (v or text(c))[:2000]

        pages = []
        truncated = len(parts) > 10
        for i, name in enumerate(
            sorted(
                parts,
                key=lambda n: int(re.search(r"\d+", n)[0]) if len(parts) > 1 else 0,
            )[:10]
        ):
            root = read(name)
            if method == "XLSX":
                rows = (
                    " | ".join(cell(c) for c in r.findall("{*}c")[:256])
                    for r in root.iter("{*}row")
                )
            else:
                rows = (text(p) for p in root.iter("{*}p"))
            chunks = []
            size = 0
            for line in rows:
                if not line.strip():
                    continue
                chunks.append(line)
                size += len(line) + 1
                if size > 120000:
                    break
            content = "\n".join(chunks)
            truncated |= len(content) > 120000
            pages.append(dict(method=method, page=i + 1, text=content[:120000]))
        return dict(pages=pages, truncated=truncated)
