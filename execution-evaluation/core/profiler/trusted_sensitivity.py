"""An administrator's sensitivity mapping, bound to the document a result returned (2026-11-30).

Shape recognition can say a result holds an address. It cannot say an internal plan with no
address in it is confidential. This module adds ONE further source of a level, and it is narrow
on purpose:

    an operator-held mapping file  ->  "documents under THIS Notion container are at least THIS level"

WHAT IS TRUSTED, AND WHAT IS NOT. Measured on the Notion hosted MCP server (2026-11-30, synthetic
database): a page's own grade property comes back in `fetch` (`<properties>{"보안등급":"기밀"}`),
and the same connection that reads it changed it to `공개` with one `update_properties` call. A
value the agent can rewrite is not evidence about the agent's data, so NO page property, and no
word in a page body, is read here. What is read is WHERE the returned document lives -- its own
URL and the `<ancestor-path>` the server writes in front of the page -- and that location is
looked up in a mapping the agent cannot reach: a file named by the Runtime's own configuration.

THE BINDING. A level is attached only when all of these hold:
  * the call is the mapped source and tool (notion / notion-fetch);
  * the result is the measured page envelope, exactly: one JSON document whose `text` opens with
    the result line, `<page url=...>` and a well-formed `<ancestor-path>` block, the three URLs
    naming the same page; anything else is "envelope not recognised" and yields no level;
  * the request's `id` argument, when it holds a page id, names that same page;
  * a mapping entry names that page, or a data source / database / page among its ancestors.

WHAT IT CLAIMS. An entry is a FLOOR declared for a container, not a reading of this document, so
the level is reported with state ASSUMED and source `ADMIN_MAPPING/<mapping version>/<entry id>`.
It is added BESIDE whatever the shapes recognised, never instead of it.

WHAT IT REFUSES. Levels below the mapping's `min_level` (default CONFIDENTIAL) are refused when
the file is loaded. A low level on a container is an invitation: the Decision layer reads any
level as "the sensitivity is known", so a page moved into a container mapped PUBLIC would stop
being unknown and start being permitted -- on the strength of a move the agent can make.

Nothing of the document is kept: only the entries that matched.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Mapping

ENV_FILE = "ARSF_TRUSTED_SENSITIVITY_FILE"
FORMAT = "ctrlai/trusted-sensitivity/1"
RESULT_ENVELOPE = "notion-fetch-page/1"
SOURCE, TOOL = "notion", "notion-fetch"
SCOPES = ("page", "data_source", "database", "ancestor_page")
DEFAULT_MIN_LEVEL = "CONFIDENTIAL"
MAX_ENTRIES = 2000

_HEX32 = re.compile(r"[0-9a-f]{32}")
_ID = re.compile(r"^[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}$")
_LABEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_PAGE_URL = r"https://(?:app\.notion\.com|www\.notion\.so)/(?:p/)?(?:[^\s\"/?#]*-)?([0-9a-f]{32})"
_RESULT_LINE = re.compile(r'^Here is the result of "fetch" for the Page with URL ' + _PAGE_URL + r" as of \S+:$")
_PAGE_LINE = re.compile(r'^<page url="' + _PAGE_URL + r'">$')
_ANCESTOR = re.compile(
    r'^<(parent-data-source|parent-page|parent-database|ancestor-\d+-(?:page|database|data-source)) '
    r'url="(?:collection://([0-9a-f-]{36})|' + _PAGE_URL + r')"(?: (?:name|title)=".*")?/>$')


class TrustedSensitivityError(ValueError):
    """A mapping file that cannot be used. Stops the Runtime from starting."""


def _norm(value: str) -> str:
    return value.replace("-", "").lower()


def load(path: str | os.PathLike, taxonomy: Mapping) -> dict:
    """The validated mapping. Every refusal names the entry, never guesses a repair."""
    file = Path(path)
    if not file.is_file():
        raise TrustedSensitivityError(f"{ENV_FILE} not found")
    try:
        doc = json.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise TrustedSensitivityError(f"{ENV_FILE} is not a readable JSON document") from None
    return validate(doc, taxonomy)


def validate(doc: Any, taxonomy: Mapping) -> dict:
    data = taxonomy["data"]
    levels = sorted(data["sensitivity"], key=lambda name: data["sensitivity"][name])
    allowed = {"format", "version", "source", "tool", "result_envelope", "min_level", "company_id", "entries"}
    if not isinstance(doc, dict) or not {"format", "version", "entries"} <= set(doc) or not set(doc) <= allowed | {"_comment"}:
        raise TrustedSensitivityError("a trusted-sensitivity mapping needs format, version and entries, and no unknown key")
    if doc["format"] != FORMAT:
        raise TrustedSensitivityError(f"unsupported mapping format (expected {FORMAT})")
    if not isinstance(doc["version"], str) or not _LABEL.match(doc["version"]):
        raise TrustedSensitivityError("mapping version must be a short label")
    if (doc.get("source", SOURCE), doc.get("tool", TOOL), doc.get("result_envelope", RESULT_ENVELOPE)) != (SOURCE, TOOL, RESULT_ENVELOPE):
        raise TrustedSensitivityError(f"this Runtime reads {SOURCE}/{TOOL} results of envelope {RESULT_ENVELOPE} only")
    min_level = doc.get("min_level", DEFAULT_MIN_LEVEL)
    if min_level not in levels:
        raise TrustedSensitivityError("min_level is not a level of taxonomy/data.json")
    company = doc.get("company_id")
    if company is not None and (not isinstance(company, str) or not company.strip() or len(company) > 128):
        raise TrustedSensitivityError("company_id must be a non-empty string")
    entries = doc["entries"]
    if not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
        raise TrustedSensitivityError(f"entries must be a list of at most {MAX_ENTRIES}")
    out, seen_ids, seen_targets = [], set(), set()
    for i, entry in enumerate(entries):
        where = f"entry {i}"
        if not isinstance(entry, dict) or not {"id", "scope", "notion_id", "level"} <= set(entry) \
                or not set(entry) <= {"id", "scope", "notion_id", "level", "category", "_comment"}:
            raise TrustedSensitivityError(f"{where}: needs id, scope, notion_id, level (optional category)")
        if not isinstance(entry["id"], str) or not _LABEL.match(entry["id"]) or entry["id"] in seen_ids:
            raise TrustedSensitivityError(f"{where}: id must be a unique short label")
        where = f"entry '{entry['id']}'"
        if entry["scope"] not in SCOPES:
            raise TrustedSensitivityError(f"{where}: scope must be one of {', '.join(SCOPES)}")
        if not isinstance(entry["notion_id"], str) or not _ID.match(entry["notion_id"]):
            raise TrustedSensitivityError(f"{where}: notion_id must be a Notion id (32 hex digits, dashes optional)")
        if entry["level"] not in levels:
            raise TrustedSensitivityError(f"{where}: level is not a level of taxonomy/data.json")
        if levels.index(entry["level"]) < levels.index(min_level):
            raise TrustedSensitivityError(
                f"{where}: level {entry['level']} is below min_level {min_level}; a low level on a container "
                "would turn an unknown reading into a permitted one")
        category = entry.get("category", "BUSINESS")
        if category not in data["categories"]:
            raise TrustedSensitivityError(f"{where}: category is not a category of taxonomy/data.json")
        target = (entry["scope"], _norm(entry["notion_id"]))
        if target in seen_targets:
            raise TrustedSensitivityError(f"{where}: another entry already maps this {entry['scope']}")
        seen_ids.add(entry["id"])
        seen_targets.add(target)
        out.append({"id": entry["id"], "scope": entry["scope"], "notion_id": target[1],
                    "level": entry["level"], "category": category})
    return {"format": FORMAT, "version": doc["version"], "min_level": min_level, "company_id": company, "entries": out}


def for_company(mapping: Mapping | None, company_id: str | None) -> dict | None:
    """What one session may use: the mapping when it is this company's (or names no company)."""
    if not mapping or not mapping["entries"]:
        return None
    if mapping["company_id"] is not None and mapping["company_id"] != company_id:
        return None
    return {"version": mapping["version"], "entries": [dict(e) for e in mapping["entries"]]}


def mapping_from_environment(taxonomy: Mapping, environ: Mapping[str, str] | None = None) -> dict | None:
    env = os.environ if environ is None else environ
    path = (env.get(ENV_FILE) or "").strip()
    return load(path, taxonomy) if path else None


def _envelope(text: str) -> tuple[dict | None, str]:
    """({page, data_sources, databases, ancestor_pages}, "") for the measured page envelope, or (None, why)."""
    if text.lstrip()[:1] != "{":
        return None, "the result is not a JSON document"
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError):
        return None, "the result is not a JSON document"
    if not isinstance(doc, dict) or (doc.get("metadata") or {}).get("type") != "page" \
            or not isinstance(doc.get("url"), str) or not isinstance(doc.get("text"), str):
        return None, "the result is not a Notion page document (metadata.type, url, text)"
    outer = re.match("^" + _PAGE_URL + r"(?:[?#]\S*)?$", doc["url"])
    lines = doc["text"].split("\n")
    first = _RESULT_LINE.match(lines[0]) if lines else None
    page = _PAGE_LINE.match(lines[1]) if len(lines) > 1 else None
    if not (outer and first and page) or len({outer.group(1), first.group(1), page.group(1)}) != 1:
        return None, "the page envelope does not name one page consistently"
    found = {"page": page.group(1), "data_sources": [], "databases": [], "ancestor_pages": []}
    if len(lines) > 2 and lines[2] == "<ancestor-path></ancestor-path>":
        return found, ""
    if len(lines) < 4 or lines[2] != "<ancestor-path>":
        return None, "the page envelope has no ancestor-path block where it is expected"
    for line in lines[3:]:
        if line == "</ancestor-path>":
            return found, ""
        match = _ANCESTOR.match(line)
        if not match:
            return None, "the ancestor-path block holds a line this reader does not recognise"
        kind, collection, page_id = match.group(1), match.group(2), match.group(3)
        if kind.endswith("data-source"):
            if not collection:
                return None, "a data source ancestor without a collection id"
            found["data_sources"].append(_norm(collection))
        elif collection:
            return None, "a collection id on an ancestor that is not a data source"
        elif kind.endswith("database"):
            found["databases"].append(page_id)
        else:
            found["ancestor_pages"].append(page_id)
    return None, "the ancestor-path block is not closed"


def read(texts: list[str], arguments: Mapping | None, trusted: Mapping | None,
         server: str | None, tool: str | None) -> tuple[list[dict] | None, str | None]:
    """(matched entries or None, a note for the trace or None).

    None with no note: no mapping applies to this session, or the call is not the mapped tool.
    None with a note: the mapped tool returned something this reader could not bind to a page.
    []: the page was bound and no entry names it or its ancestors.
    """
    if not trusted or (server, tool) != (SOURCE, TOOL):
        return None, None
    if len(texts) != 1:
        return None, "trusted sensitivity not read: the result is not one text"
    envelope, why = _envelope(texts[0])
    if envelope is None:
        return None, f"trusted sensitivity not read: {why}"
    asked = (arguments or {}).get("id")
    if isinstance(asked, str):
        ids = _HEX32.findall(_norm(asked)) if re.search(r"[0-9a-fA-F]{8}", asked) else []
        if ids and envelope["page"] not in ids:
            return None, "trusted sensitivity not read: the returned page is not the page the call asked for"
    targets = {("page", envelope["page"])}
    targets |= {("data_source", i) for i in envelope["data_sources"]}
    targets |= {("database", i) for i in envelope["databases"]}
    targets |= {("ancestor_page", i) for i in envelope["ancestor_pages"]}
    matched = [{"level": e["level"], "category": e["category"], "scope": e["scope"],
                "source": f"ADMIN_MAPPING/{trusted['version']}/{e['id']}"}
               for e in trusted["entries"] if (e["scope"], e["notion_id"]) in targets]
    return matched, (f"trusted sensitivity: {len(matched)} mapping entr{'y' if len(matched) == 1 else 'ies'} "
                     f"matched the returned page or its ancestors")
