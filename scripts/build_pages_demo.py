"""Build the public report from the two bundled SimCLR fixtures."""

import argparse
import asyncio
from html import escape
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from scripts.validate_manuscript_review import validate


def build(output: Path) -> None:
    with TemporaryDirectory() as directory:
        example = Path(directory).resolve() / "example"
        asyncio.run(validate(example, None))
        report = (example / "md" / "report.html").read_text(encoding="utf-8")
        excerpt = Path("references/simclr.txt")
        source = example / excerpt
        report = report.replace(escape(source.as_uri()), excerpt.as_posix())
        # Publish the same evidence and character offsets with portable file labels.
        for relative in ("draft.md", excerpt.as_posix(), "references"):
            report = report.replace(escape(str(example / relative)), relative)
        if "file://" in report.casefold() or escape(str(example.parent)).casefold() in report.casefold():
            raise ValueError("A build-machine path remains in the public report")
        published = output.parent / excerpt
        published.parent.mkdir(parents=True, exist_ok=True)
        copyfile(source, published)

    output.write_text(report, encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="HTML file to publish")
    build(parser.parse_args().output)
