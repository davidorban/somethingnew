#!/usr/bin/env python3
"""Validate scorecard/claims.json against scorecard/schema.json and the chapter text.

Standard library only. Exits 0 when the register is valid, 1 with one line per
problem otherwise. The rules are listed under "x-rules" in the schema.

Usage: python3 tools/validate_claims.py
"""

import hashlib
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
REGISTER_PATH = REPO / "scorecard" / "claims.json"
SCHEMA_PATH = REPO / "scorecard" / "schema.json"
CHAPTERS_DIR = REPO / "en" / "chapters"
CHAPTER_GLOB = "[0-9][0-9]-*.md"
YEAR_PATTERN = re.compile(r"(?<![\d,.$])(1[5-9]\d\d|20\d\d)(?![\d%]|[.,]\d)")

JSON_TYPES = {
    "string": str,
    "integer": int,
    "array": list,
    "object": dict,
    "null": type(None),
}


def claim_id(chapter, quote):
    digest = hashlib.sha1(quote.encode("utf-8")).hexdigest()[:8]
    return f"sn-{chapter:02d}-{digest}"


def years_in(quote):
    return [int(year) for year in YEAR_PATTERN.findall(quote)]


def check_schema(value, schema, where):
    """The subset of JSON Schema that schema.json uses: type, enum, required,
    additionalProperties, properties, items, pattern, minimum, maximum, minLength."""
    errors = []
    types = schema.get("type")
    if types is not None:
        types = [types] if isinstance(types, str) else types
        is_bool = isinstance(value, bool)
        if is_bool or not any(isinstance(value, JSON_TYPES[t]) for t in types):
            return [f"{where}: expected {' or '.join(types)}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{where}: {value!r} is not one of {schema['enum']}")
    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{where}: {value!r} does not match pattern {schema['pattern']}")
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{where}: string is too short")
    if isinstance(value, int) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{where}: {value} is below {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{where}: {value} is above {schema['maximum']}")
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            errors += check_schema(item, schema["items"], f"{where}[{index}]")
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in value:
                errors.append(f"{where}: missing required field '{name}'")
        additional = schema.get("additionalProperties", True)
        for name, item in value.items():
            if name in properties:
                errors += check_schema(item, properties[name], f"{where}.{name}")
            elif additional is False:
                errors.append(f"{where}: unexpected field '{name}'")
            elif isinstance(additional, dict):
                errors += check_schema(item, additional, f"{where}.{name}")
    return errors


def check_claim(claim, chapter_lines):
    """Cross-field rules for one claim that has already passed the schema."""
    where = claim["id"]
    errors = []
    quote = claim["quote"]

    if not claim["chapter_file"].startswith(f"{claim['chapter']:02d}-"):
        errors.append(f"{where}: chapter_file {claim['chapter_file']} is not chapter {claim['chapter']}")
    lines = chapter_lines.get(claim["chapter_file"])
    if lines is None:
        errors.append(f"{where}: chapter file {claim['chapter_file']} not found")
    elif claim["paragraph"] > len(lines) or quote not in lines[claim["paragraph"] - 1]:
        errors.append(
            f"{where}: quote is not verbatim in {claim['chapter_file']} at line {claim['paragraph']}"
        )

    if claim["id"] != claim_id(claim["chapter"], quote):
        errors.append(f"{where}: id does not match its chapter and quote; expected {claim_id(claim['chapter'], quote)}")
    if claim["years"] != years_in(quote):
        errors.append(f"{where}: years {claim['years']} differ from the years in the quote {years_in(quote)}")

    horizon = claim.get("horizon")
    if horizon and horizon["text"] not in quote:
        errors.append(f"{where}: horizon text {horizon['text']!r} is not in the quote")
    if claim["claim_type"] == "dated_forecast" and not (claim["years"] or horizon):
        errors.append(f"{where}: dated_forecast needs a year in the quote or a horizon with target_year")

    has_verdict = claim["verdict"] is not None
    has_signature = bool(claim["signed_by"])
    if has_verdict and not has_signature:
        errors.append(f"{where}: verdict '{claim['verdict']}' has no signed_by")
    if has_verdict and has_signature and claim["status"] != "signed":
        errors.append(f"{where}: status must be 'signed' when a verdict is signed, got '{claim['status']}'")
    if claim["status"] == "signed" and not has_verdict:
        errors.append(f"{where}: status 'signed' needs a verdict")
    if claim["status"] == "signed" and not has_signature:
        errors.append(f"{where}: status 'signed' needs signed_by")
    if has_signature and not has_verdict and claim["status"] != "signed":
        errors.append(f"{where}: signed_by is set but there is no verdict")
    return errors


def validate(register, schema, chapters_dir):
    """Return a list of problems; an empty list means the register is valid."""
    errors = check_schema(register, schema, "register")
    if errors:
        return errors

    chapter_paths = sorted(Path(chapters_dir).glob(CHAPTER_GLOB))
    recorded = register["meta"]["chapter_sha256"]
    for path in chapter_paths:
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if path.name not in recorded:
            errors.append(f"{path.name}: no recorded SHA-256 in meta.chapter_sha256")
        elif recorded[path.name] != actual:
            errors.append(f"{path.name}: chapter file changed since the register was built (SHA-256 differs)")
    for name in sorted(set(recorded) - {p.name for p in chapter_paths}):
        errors.append(f"{name}: recorded in meta.chapter_sha256 but the file is missing")

    chapter_lines = {p.name: p.read_text(encoding="utf-8").split("\n") for p in chapter_paths}
    seen = set()
    for claim in register["claims"]:
        if claim["id"] in seen:
            errors.append(f"{claim['id']}: duplicate id")
        seen.add(claim["id"])
        errors += check_claim(claim, chapter_lines)

    covered = {claim["chapter"] for claim in register["claims"]}
    for path in chapter_paths:
        number = int(path.name[:2])
        if number not in covered:
            errors.append(f"chapter {number} ({path.name}) has no claims")
    return errors


def main():
    register = json.loads(REGISTER_PATH.read_text(encoding="utf-8"))
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = validate(register, schema, CHAPTERS_DIR)
    for error in errors:
        print(error, file=sys.stderr)
    if errors:
        print(f"{len(errors)} problem(s) in {REGISTER_PATH.relative_to(REPO)}", file=sys.stderr)
        return 1
    print(f"{len(register['claims'])} claims valid across {len({c['chapter'] for c in register['claims']})} chapters")
    return 0


if __name__ == "__main__":
    sys.exit(main())
