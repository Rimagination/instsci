"""Small, locally generated PDFs for offline workflow tests."""

import pymupdf


def article_bytes(doi: str, title: str = "Research on coastal sediment dynamics") -> bytes:
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 40), f"{title}\nDOI: {doi}\nAbstract\nTest article")
        for i in range(26):
            page.insert_text((40, 120 + 18 * i), f"Measurement {i + 1} of the sample.")
        return doc.tobytes()
