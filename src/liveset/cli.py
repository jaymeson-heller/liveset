"""Command line interface for ``liveset``."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import xml.etree.ElementTree as ET

from . import __version__, alslib
from .document import LiveSet


def _load(path: str) -> LiveSet:
    try:
        return LiveSet.load(path)
    except (OSError, EOFError, ValueError, ET.ParseError) as exc:
        print(f"liveset: cannot read {path}: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def cmd_validate(args) -> int:
    """Print every refusal as ``CODE path message``; exit 1 when any is found."""
    doc = _load(args.file)
    problems = doc.validate()
    for problem in problems:
        print(problem)
    if problems:
        return 1
    print(f"{args.file}: valid", file=sys.stderr)
    return 0


def cmd_roundtrip(args) -> int:
    """Load, save to a temporary file and compare the result with the source.

    The default check is byte equality with the input plus a deterministic
    writer.  ``--check`` additionally runs the validator on the saved copy.
    """
    doc = _load(args.file)
    source_xml = alslib.load(args.file)
    source_tree = ET.fromstring(source_xml)

    with tempfile.TemporaryDirectory(prefix="liveset-") as tmp:
        first = os.path.join(tmp, "roundtrip-1.als")
        second = os.path.join(tmp, "roundtrip-2.als")
        doc.save(first, validate=False, allow_newer_schema=True)
        doc.save(second, validate=False, allow_newer_schema=True)
        first_bytes = _read(first)
        second_bytes = _read(second)
        saved_tree = ET.fromstring(alslib.load(first))
        problems = LiveSet.load(first).validate() if args.check else []

    same_xml = ET.tostring(source_tree) == ET.tostring(saved_tree)
    deterministic = first_bytes == second_bytes
    same_bytes = _read(args.file) == first_bytes

    print(f"{args.file}:")
    print(f"  xml:         {'identical' if same_xml else 'changed'}")
    print(f"  writer:      {'deterministic' if deterministic else 'not deterministic'}")
    print(f"  bytes:       {'identical' if same_bytes else 'differ (canonical container)'}")
    if args.check:
        print(f"  validation:  {'clean' if not problems else f'{len(problems)} problem(s)'}")
        for problem in problems:
            print(f"    {problem}")

    failed = not same_xml or not deterministic or not same_bytes
    if args.check and problems:
        failed = True
    return 1 if failed else 0


def _read(path: str) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="liveset",
        description="Read, edit and validate Ableton Live Sets offline.",
    )
    parser.add_argument("--version", action="version", version=f"liveset {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    validate_parser = sub.add_parser(
        "validate", help="check Live's load-time invariants")
    validate_parser.add_argument("file", help="path to a .als file")
    validate_parser.set_defaults(func=cmd_validate)

    roundtrip_parser = sub.add_parser(
        "roundtrip", help="load and save a set, then compare the result")
    roundtrip_parser.add_argument("file", help="path to a .als file")
    roundtrip_parser.add_argument(
        "--check",
        action="store_true",
        help="also require byte-identical output and a clean validation pass",
    )
    roundtrip_parser.set_defaults(func=cmd_roundtrip)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
