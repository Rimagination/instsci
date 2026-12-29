"""Conservative, offline publication identity checks shared by PDF sources."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import unquote

NON_ARTICLE_PDF_MARKERS = (
    "plain language summary",
    "p l a i n l a n g u a g e s u m m a r y",
    "electronic supporting information",
    "we are delighted to inform you that your manuscript",
    "department of health and human services food and drug administration",
    "new drug application",
    "supplementary material for",
    "supplementary materials for",
    "supplementary information for",
    "supplementary material:",
    "moesm",
    "mediaobjects",
)

_REFERENCES = re.compile(
    r"(?im)^[ \t]*(?:\d+[.)]?[ \t]*)?(?:references(?: and notes)?|bibliography|literature cited|参考文献)"
    r"[ \t]*[:.：]?[ \t]*(?=$|\[?\d+[.\]])"
)
_DOI = re.compile(r'(?<![\w.])10\.\d{4,9}/[^\s"{}]+', re.I)
_SUPPLEMENT = re.compile(
    r"(?im)^\s*(?:electronic\s+)?(?:supplement(?:al|ary)?\s+(?:materials?|information|data|appendix)"
    r"|supporting information|补充材料|补充信息)(?:\s+(?:for|to)\b|[.:：\s]*$)"
)
_BODY = re.compile(
    r"(?im)^[ \t]*(?:\d+[.)]?[ \t]*)?(?:introduction|materials and methods|methods|"
    r"results|discussion|related work|引言|研究方法|结果与讨论)[ \t]*[:.：]?[ \t]*$"
)
_CITATION = re.compile(
    r"(?:\b(?:see(?: also)?|cited (?:in|by)|adapted from|described in|published in|previous work|"
    r"data(?:set)? (?:at|from)|refer to|available at|as reported in)\s*[:,]?\s*|"
    r"\bet al\.?[, (]*\d{4}[a-z]?[,.) ]*|^\s*\[\d+\]\s*.*|(?:参见|见文献|引自)\s*)"
    r"[(\[]?\s*(?:doi\s*[:=]?\s*)?(?:(?:https?://)?(?:dx\.)?doi\.org/)?$"
)
_WORDS = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass(frozen=True)
class Identity:
    verified: bool
    reason: str
    version: str = "unknown"
    corroboration: tuple[str, ...] = ()


def _normalize(value: str) -> str:
    return unicodedata.normalize("NFKC", value or "").casefold().replace("\u00ad", "")


def _doi_token(candidate: str) -> str:
    value = unquote(candidate).casefold().rstrip(".,;。；，")
    for left, right in (("(", ")"), ("[", "]"), ("<", ">")):
        while value.endswith(right) and value.count(right) > value.count(left):
            value = value[:-1]
    return value


def _matches_title(header: str, title: str) -> bool:
    # Complete header lines, including wrapping. Never count scattered words
    # in the body, an abstract, or a paper's bibliography as identity.
    words = _WORDS.findall(_normalize(title))
    if len(words) < 3 and len(re.findall(r"[\u3400-\u9fff]", title)) < 8:
        return False
    target = "".join(words)
    if len(target) < 10:
        return False
    lines = header.splitlines()[:30]
    for i in range(len(lines)):
        candidate = ""
        for line in lines[i:i + 5]:
            candidate += "".join(_WORDS.findall(line))
            if candidate == target:
                return True
            if len(candidate) >= len(target):
                break
    # Some renderers place the journal masthead and complete article title on
    # the same first line. Only permit a long, exact title at the end.
    if len(words) >= 7 and lines:
        first = _WORDS.findall(lines[0])
        return first[-len(words):] == words and len(first) - len(words) <= 8
    return False


def _version(header: str) -> str:
    for marker, name in (
        ("accepted manuscript", "accepted_manuscript"),
        ("author accepted version", "accepted_manuscript"),
        ("accepted author manuscript", "accepted_manuscript"),
        ("biorxiv preprint", "preprint"),
        ("medrxiv preprint", "preprint"),
        ("arxiv:", "preprint"),
        ("this preprint", "preprint"),
        ("preprint version", "preprint"),
        ("version of record", "published"),
    ):
        if marker in header[:1600]:
            return name
    return "unknown"


def identify_document(
    text: str, doi: str, title: str = "", *, fallback_title: str = "",
    authors: str = "", journal: str = "", published: str = "",
) -> Identity:
    """Check the article's header, returning evidence safe for a local manifest.

    A conflicting header DOI takes precedence over a similar title. Author,
    year and journal corroborate a match but cannot independently establish one.
    """
    raw = _normalize((text or "")[:5500])
    if not raw.strip():
        return Identity(False, "no_text")
    header = _REFERENCES.split(raw, maxsplit=1)[0][:5000]
    flat = " ".join(header.split())
    if _SUPPLEMENT.search(header[:900]) or any(marker in flat for marker in NON_ARTICLE_PDF_MARKERS):
        return Identity(False, "non_article")
    version = _version(header)
    target = _normalize(doi).strip()
    expected_title = title.strip()
    if not expected_title and fallback_title:
        candidate = re.split(r"\s+\|\s+|\s+-\s+", fallback_title.strip(), maxsplit=1)[0]
        if not candidate.lower().startswith(("loading ", "sign in", "access denied", "just a moment")):
            expected_title = candidate

    # Keep the search window separate from the remainder of the article.
    # Do not accept a DOI token truncated by the window boundary.
    front = _BODY.split(header, maxsplit=1)[0]
    found = _DOI.search(front)
    if found and found.end() == len(front) and len(raw) > len(front) and not raw[len(front)].isspace():
        return Identity(False, "incomplete_doi", version)
    token = _doi_token(found.group()) if found else ""
    support = []
    year = re.search(r"\b(?:19|20)\d{2}\b", published)
    if year and re.search(rf"\b{year.group()}\b", header):
        support.append("year")
    if journal and " ".join(_normalize(journal).split()) in flat:
        support.append("journal")
    if authors:
        first = re.split(r";|,|\band\b", _normalize(authors), maxsplit=1)[0].strip()
        if first and re.search(rf"(?<!\w){re.escape(first)}(?!\w)", flat):
            support.append("author")
    if target and token:
        if token != target:
            return Identity(False, "conflicting_doi", version, tuple(support))
        before = front[:found.start()].rsplit("\n", 1)[-1]
        # A citation in an abstract or an editorial can be the first DOI.
        # A bare identifier embedded in prose has no masthead context.
        if _CITATION.search(before) or (
            before.strip(" \t[(") and not re.search(r"(?:\bdoi\s*[:=]?\s*[(\[]?|doi\.org/)$", before)
        ):
            return Identity(False, "doi_in_body", version, tuple(support))
        return Identity(True, "header_doi", version, tuple(support))
    if expected_title and _matches_title(front, expected_title):
        return Identity(True, "header_title", version, tuple(support))
    return Identity(False, "insufficient_identity", version, tuple(support))
