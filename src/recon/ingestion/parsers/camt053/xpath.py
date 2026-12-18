# src/recon/ingestion/parsers/camt053/xpath.py
"""XPath expressions and namespace handling for CAMT.053 (R26/R27).

ISO 20022 CAMT.053 messages are namespace-qualified
(urn:iso:std:iso:20022:tech:xsd:camt.053.001.08 in the D10 sample data's
described version). Every XPath call in this parser goes through the
helpers here rather than hardcoding the namespace URI at each call site,
so a future statement using a different camt.053.001.0X minor version
only needs a change here.
"""

from __future__ import annotations

import re

from lxml import etree

# The version the sample data and the tests use. Real banks send 001.02, 001.04, 001.08 and
# others, which differ in detail but share the structure this parser reads, so any
# camt.053.001.NN namespace is accepted and the helpers below use the one the document declares.
CAMT053_NAMESPACE = "urn:iso:std:iso:20022:tech:xsd:camt.053.001.08"
_NAMESPACE_PATTERN = re.compile(r"^urn:iso:std:iso:20022:tech:xsd:camt\.053\.001\.\d{2}$")


def is_camt053_namespace(uri: str | None) -> bool:
    return bool(uri and _NAMESPACE_PATTERN.match(uri))


def _ns(element: etree._Element) -> dict[str, str]:
    return {"c": etree.QName(element).namespace or CAMT053_NAMESPACE}


def find(element: etree._Element, path: str) -> etree._Element | None:
    return element.find(path, namespaces=_ns(element))


def find_all(element: etree._Element, path: str) -> list[etree._Element]:
    return element.findall(path, namespaces=_ns(element))


def text_of(element: etree._Element | None) -> str | None:
    if element is None or element.text is None:
        return None
    stripped = element.text.strip()
    return stripped or None
