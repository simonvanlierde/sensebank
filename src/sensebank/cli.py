"""Command line: import and export decks, check them, and run the review loop (`--help` lists the commands)."""

from __future__ import annotations

import argparse
import datetime as dt
import io
import os
import re
import signal
import subprocess
import sys
from importlib import resources
from importlib.metadata import version as _version
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

import yaml

from sensebank import apply as applying
from sensebank import decisions
from sensebank import findings as fmt
from sensebank.check import check_deck
from sensebank.model import Deck, DeckError
from sensebank.request import TEMPLATE, VOCABULARY_TEMPLATE, request
from sensebank.review import UsageError, read_proposals, review_sheet
from sensebank.sixss import export_6ss, import_6ss, read_quality_rules
from sensebank.store import load_deck, save_deck

if TYPE_CHECKING:
    from typing import NoReturn

EXIT_FINDINGS, EXIT_USAGE, EXIT_FAILED = 1, 2, 3
COMMANDS = (
    "import-6ss", "export-6ss", "import-skos", "export-aliases", "info", "check", "request", "review-sheet", "decide",
    "apply", "log-stats",
)  # fmt: skip
FORMATS = ("text", "json", "csv")


class _Parser(argparse.ArgumentParser):
    """A usage error is exit 2 with the JSON envelope on stdout when the arguments ask for `--format json`."""

    argv: ClassVar[list[str]] = []

    def error(self, message: str) -> NoReturn:
        argv = self.argv
        if "--format=json" not in argv and ("--format", "json") not in pairwise(argv):
            super().error(message)
        command = next((a for a in argv if not a.startswith("-")), "")
        sys.stdout.write(fmt.envelope(command if command in COMMANDS else "", errors=[message]))
        sys.exit(EXIT_USAGE)


_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\u202a-\u202e\u2066-\u2069\ud800-\udfff]")


def _terminal_safe(text: str) -> str:
    """Reply text echoed to a terminal, with control, line-separator and bidi characters escaped."""
    return _UNSAFE.sub(lambda m: m.group().encode("unicode_escape").decode("ascii"), text)


def _commit_of(path: Path) -> str:
    """The commit that last touched `path`'s repository, or `unknown` outside git."""
    try:
        run = subprocess.run(  # noqa: S603
            ["git", "-C", str(path.resolve().parent), "rev-parse", "--short=12", "HEAD"],  # noqa: S607
            capture_output=True, text=True, check=False,
        )  # fmt: skip
    except OSError:
        return "unknown"
    return run.stdout.strip() if run.returncode == 0 and run.stdout.strip() else "unknown"


def _lang(text: str) -> str:
    if not re.fullmatch(decisions.contract_schema()["properties"]["label_language"]["pattern"], text):
        msg = f"{text!r} is not a BCP 47 tag in canonical case, such as nl, fr or en-GB"
        raise argparse.ArgumentTypeError(msg)
    return text


def _parser() -> argparse.ArgumentParser:  # noqa: PLR0915 # one statement per flag
    p = _Parser(
        prog="sensebank",
        description="Multilingual word lists with concept context and group rules.",
        epilog="exit codes: 0 clean, 1 check found errors or apply refused rows or words, 2 usage error, "
        "3 could not run",
    )
    p.add_argument("--version", action="version", version=f"sensebank {_version('sensebank')}")
    sub = p.add_subparsers(dest="command", required=True, parser_class=_Parser)
    imp = sub.add_parser("import-6ss", help="import a Six Second Scribbles seed_data.yaml into a deck directory",
                         epilog="example: sensebank import-6ss seed_data.yaml deck/ --commit 36f09f5")  # fmt: skip
    imp.add_argument("seed", type=Path)
    imp.add_argument("outdir", type=Path)
    imp.add_argument(
        "--commit", help="commit recorded as the source snapshot (default: HEAD of the seed file's repository)"
    )
    imp.add_argument("--quality-tests", type=Path, metavar="FILE",
                     help="6ss test_seed_data_quality.py; its allowlists become deck rules")  # fmt: skip
    imp.add_argument("--format", choices=("text", "json"), default="text")
    exp = sub.add_parser("export-6ss", help="write a deck directory as a seed_data.yaml",
                         epilog="example: sensebank export-6ss deck/ seed_data.yaml")  # fmt: skip
    exp.add_argument("deck", type=Path)
    exp.add_argument("seed", type=Path)
    exp.add_argument("--format", choices=("text", "json"), default="text")
    sk = sub.add_parser("import-skos", help="import a SKOS scheme (Turtle or another RDF file) into a deck directory",
                        epilog="example: sensebank import-skos r9lab-vocabulary.ttl deck/")  # fmt: skip
    sk.add_argument("scheme", type=Path)
    sk.add_argument("outdir", type=Path)
    sk.add_argument("--name", help="deck name (default: the file name without its suffix)")
    sk.add_argument("--locale", action="append", default=[], metavar="LANG", type=_lang,
                    help="add a locale to review into, also without labels in it (repeatable)")  # fmt: skip
    sk.add_argument("--format", choices=("text", "json"), default="text")
    ea = sub.add_parser("export-aliases", help="write reviewed aliases as alias side files and their logs",
                        epilog="example: sensebank export-aliases deck/ verdicts.jsonl out/ --batch b1")  # fmt: skip
    ea.add_argument("deck", type=Path)
    ea.add_argument("verdicts", help="JSON Lines, one verdict per line (docs/design.md); - reads stdin")
    ea.add_argument("outdir", type=Path, help="the aliases folder: <layer>/<lang>.yaml and <layer>/decisions/")
    ea.add_argument("--batch", required=True, metavar="SLUG", help="names the decision logs <date>-<SLUG>.jsonl")
    ea.add_argument("--date", default=None, metavar="YYYY-MM-DD", help="date in the log file names (default: today)")
    ea.add_argument("--format", choices=("text", "json"), default="text")
    info = sub.add_parser("info", help="list a deck's locales and groups",
                          epilog="example: sensebank info deck/ --format json")  # fmt: skip
    info.add_argument("deck", type=Path)
    info.add_argument("--format", choices=("text", "json"), default="text")
    chk = sub.add_parser("check", help="run the group checks; exit 1 when there are errors",
                         epilog="example: sensebank check deck/ --format csv > findings.csv")  # fmt: skip
    chk.add_argument("deck", type=Path)
    chk.add_argument("--format", choices=FORMATS, default="text")
    req = sub.add_parser("request", help="write the Markdown review prompt for one locale (no model is called)",
                         epilog="DECK/review-request.md, when present, replaces the built-in prompt. "
                         "example: sensebank request deck/ nl --group zoo -o nl.md")  # fmt: skip
    req.add_argument("deck", type=Path)
    req.add_argument("locale")
    req.add_argument("--group", action="append", default=[], metavar="ID", help="only this group (repeatable)")
    req.add_argument("--candidates", metavar="FILE",
                     help="outside candidates to show per entry, a reply-format CSV with source_id")  # fmt: skip
    req.add_argument("-o", "--output", type=Path, help="write here instead of stdout (required with --format json)")
    req.add_argument("--format", choices=("text", "json"), default="text", help="json: report the written file")
    sheet = sub.add_parser("review-sheet", help="merge a reviewer's proposal CSV into the shared decision CSV",
                           epilog="example: sensebank review-sheet deck/ reply.md -o decisions.csv")  # fmt: skip
    sheet.add_argument("deck", type=Path)
    sheet.add_argument("proposals", help="the reply to `request`: CSV, or text with a fenced csv block; - reads stdin")
    sheet.add_argument("-o", "--output", type=Path, help="write here instead of stdout (required with --format json)")
    sheet.add_argument("--format", choices=("text", "json"), default="text", help="json: report the written file")
    dec = sub.add_parser("decide", help="turn a reply on outside candidates into a decided review sheet",
                         epilog="every candidate becomes a row, decided by what the reply kept; reply words that are "
                         "no candidate are not proposed and are listed on stderr. "
                         "example: sensebank decide deck/ candidates-nl.csv reply-nl.md -o decided-nl.csv")  # fmt: skip
    dec.add_argument("deck", type=Path)
    dec.add_argument("candidates", help="the --candidates file given to `request`; - reads stdin")
    dec.add_argument("reply", help="the reviewer's reply to that request; - reads stdin")
    dec.add_argument("-o", "--output", type=Path, help="write here instead of stdout (required with --format json)")
    dec.add_argument("--format", choices=("text", "json"), default="text", help="json: report the written file")
    app = sub.add_parser("apply", help="apply a decision CSV; exit 1 when rows or words were refused",
                         epilog="example: sensebank apply deck/ decisions.csv --dry-run --format json")  # fmt: skip
    app.add_argument("deck", type=Path)
    app.add_argument("decisions", help="the decision CSV; - reads stdin")
    app.add_argument("--dry-run", action="store_true", help="judge every row, write nothing")
    app.add_argument("--format", choices=("text", "json"), default="text")
    app.add_argument("--reviewer", default=os.environ.get("SENSEBANK_REVIEWER"), metavar="ID",
                     help="who decided: orcid:<ORCID> for a person, model:<id> for a model "
                     "(default: SENSEBANK_REVIEWER)")  # fmt: skip
    app.add_argument("--proposer", metavar="SOURCE",
                     help="the deck source the candidates came from; accepted words keep it and its licence "
                     "(default: the reviewer is their source)")  # fmt: skip
    app.add_argument("--proposer-model", metavar="ID",
                     help="model:<id> of the model that proposed the candidates from --proposer; logged as "
                     "mapping_tool, never as their author")  # fmt: skip
    app.add_argument("--justification", default=decisions.DEFAULT_JUSTIFICATION, metavar="TERM",
                     help="how the proposer found the candidates, a SEMAPV term (default: %(default)s)")  # fmt: skip
    app.add_argument("--prompt", type=Path, metavar="FILE",
                     help="the request file a model reviewer was given; its header holds the prompt hash")  # fmt: skip
    app.add_argument("--date", default=None, metavar="YYYY-MM-DD", help="review date for the source (default: today)")
    stats = sub.add_parser("log-stats", help="count a deck's logged verdicts and the agreement between raters",
                           epilog="example: sensebank log-stats deck/ --format json")  # fmt: skip
    stats.add_argument("deck", type=Path)
    stats.add_argument("--format", choices=("text", "json"), default="text")
    return p


def _read_input(name: str) -> str:
    """The text of file `name`, or of stdin for exactly `-` (`./-` is a file); a leading BOM is dropped."""
    try:
        raw = sys.stdin.buffer.read() if name == "-" else Path(name).read_bytes()
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as err:
        msg = f"{'stdin' if name == '-' else name} is not UTF-8"
        raise UsageError(msg) from err


def _proposals(name: str) -> list[dict[str, str]]:
    """The proposal rows of file `name` (`-` is stdin); a usage error names the input it is about."""
    try:
        return read_proposals(_read_input(name))
    except UsageError as err:
        msg = f"{'stdin' if name == '-' else name}: {err}"
        raise UsageError(msg, err.help) from err


def _report(args: argparse.Namespace, path: Path, counts: dict[str, int]) -> None:
    """The result of a command that writes a file: `path` and `counts` as JSON, else one text line."""
    if args.format == "json":
        sys.stdout.write(fmt.envelope(args.command, {"path": path.as_posix(), "counts": counts}))
    else:
        print(f"wrote {path.as_posix()}" + "".join(f", {n} {k}" for k, n in counts.items()))


def _emit(args: argparse.Namespace, text: str, counts: dict[str, int]) -> None:
    if args.output is not None:
        args.output.write_text(text, encoding="utf-8", newline="\n")
        _report(args, args.output, counts)
    else:
        sys.stdout.write(text)


def _info(deck: Deck, path: Path, fmt_: str) -> str:
    groups = [{"id": g.id, "kind": g.kind, "members": len(g.members)} for g in deck.groups]
    if fmt_ == "json":
        return fmt.envelope(
            "info", {"path": path.as_posix(), "name": deck.name, "locales": deck.locales,
                     "concepts": len(deck.concepts), "groups": groups},
        )  # fmt: skip
    lines = [f"{deck.name}: {len(deck.concepts)} concepts, locales {' '.join(deck.locales)}"]
    lines += [f"  {g['id']} ({g['kind']}): {g['members']} members" for g in groups]
    return "\n".join(lines) + "\n"


def _date(value: str | None) -> str:
    try:
        return dt.date.fromisoformat(value).isoformat() if value else dt.datetime.now(dt.UTC).date().isoformat()
    except ValueError as err:
        msg = f"--date: {err}"
        raise UsageError(msg) from err


def _apply(args: argparse.Namespace) -> int:
    date = _date(args.date)
    if args.reviewer is None:
        msg = "who reviewed? pass --reviewer orcid:<ORCID> or model:<id>"
        raise UsageError(msg, "or set SENSEBANK_REVIEWER")
    rows = applying.read_decisions(_read_input(args.decisions))
    outcomes, written, log = applying.apply_file(
        args.deck, rows, reviewer=args.reviewer, date=date, dry_run=args.dry_run, proposer=args.proposer,
        justification=args.justification, proposer_model=args.proposer_model,
        prompt=args.prompt.read_text(encoding="utf-8") if args.prompt else None,
    )  # fmt: skip
    render = applying.to_json if args.format == "json" else applying.to_text
    sys.stdout.write(render(outcomes, dry_run=args.dry_run, written=written, log=log))
    return EXIT_FINDINGS if any(o.status == "rejected" or o.refused for o in outcomes) else 0


def _log_stats(deck: Path, fmt_: str) -> str:
    if not deck.is_dir():
        msg = f"cannot read deck {deck}: not a directory"
        raise DeckError(msg)
    stats = decisions.stats(decisions.read_logs(deck))
    if fmt_ == "json":
        return fmt.envelope("log-stats", stats)
    lines = [f"{stats['lines']} verdicts; " + ", ".join(f"{r}: {n}" for r, n in stats["raters"].items())]
    lines += [
        f"  {a} / {b}: {p['items']} shared, {p['agree']} agree, kappa {p['kappa']}"
        for p in stats["pairs"]
        for a, b in [p["raters"]]
    ]
    return "\n".join(lines) + "\n"


def _run(args: argparse.Namespace) -> int:  # noqa: PLR0911, PLR0912, PLR0915, C901 # one branch per command
    if args.command in ("request", "review-sheet", "decide") and args.format == "json" and args.output is None:
        msg = "--format json needs -o: stdout holds the JSON, not the file"
        raise UsageError(msg, "add -o FILE")
    if args.command == "import-6ss":
        seed = yaml.safe_load(args.seed.read_text(encoding="utf-8"))
        rules, shared = read_quality_rules(args.quality_tests) if args.quality_tests else (None, None)
        deck = import_6ss(seed, commit=args.commit or _commit_of(args.seed), rules=rules, shared=shared)
        save_deck(deck, args.outdir)
        _report(args, args.outdir, {"concepts": len(deck.concepts), "groups": len(deck.groups)})
        return 0
    if args.command == "export-6ss":
        deck = load_deck(args.deck)
        args.seed.write_text(yaml.safe_dump(export_6ss(deck), sort_keys=False, allow_unicode=True), encoding="utf-8")
        _report(args, args.seed, {"concepts": len(deck.concepts), "groups": len(deck.groups)})
        return 0
    if args.command == "import-skos":
        # rdflib and jsonschema load only for the commands that use them: they would slow every other one.
        from rdflib import Graph  # noqa: PLC0415
        from rdflib.util import guess_format  # noqa: PLC0415

        from sensebank.skos import import_skos  # noqa: PLC0415

        g = Graph().parse(args.scheme, format=guess_format(str(args.scheme)) or "turtle")
        deck, skipped = import_skos(g, args.name or args.scheme.stem)
        deck.locales = sorted({*deck.locales, *args.locale})
        save_deck(deck, args.outdir)
        prompt = args.outdir / TEMPLATE
        if not prompt.exists():  # the word-game prompt does not fit a vocabulary
            prompt.write_bytes((resources.files("sensebank") / "prompts" / VOCABULARY_TEMPLATE).read_bytes())
        _report(args, args.outdir, {"concepts": len(deck.concepts), "groups": len(deck.groups), **skipped})
        return 0
    if args.command == "export-aliases":
        from sensebank import aliases  # noqa: PLC0415

        verdicts = aliases.read_verdicts(_read_input(args.verdicts))
        try:
            files, counts = aliases.export_aliases(
                load_deck(args.deck), verdicts, args.outdir, batch=args.batch, date=_date(args.date)
            )
        except aliases.AliasError as err:
            raise UsageError(str(err)) from err
        aliases.write(files)
        _report(args, args.outdir, counts)
        return 0
    if args.command == "info":
        sys.stdout.write(_info(load_deck(args.deck), args.deck, args.format))
        return 0
    if args.command == "request":
        deck = load_deck(args.deck)
        groups = [g for g in deck.groups if not args.group or g.id in args.group]
        own = args.deck / TEMPLATE
        template = own.read_bytes() if own.is_file() else None
        candidates = _proposals(args.candidates) if args.candidates else None
        _emit(args, request(deck, args.locale, args.group, template, candidates), {"groups": len(groups)})
        return 0
    if args.command == "review-sheet":
        proposals = _proposals(args.proposals)
        _emit(args, review_sheet(load_deck(args.deck), proposals), {"proposals": len(proposals)})
        return 0
    if args.command == "decide":
        from sensebank.decide import decide  # noqa: PLC0415

        if args.candidates == args.reply == "-":
            msg = "candidates and reply cannot both be read from stdin"
            raise UsageError(msg, "pass one of them as a file")
        candidates = _proposals(args.candidates)
        if not any(c["source_id"] for c in candidates):
            msg = f"{args.candidates} has no source_id: not a --candidates file"
            raise UsageError(msg, "pass the file given to `request --candidates`")
        sheet, counts, strays = decide(load_deck(args.deck), candidates, _proposals(args.reply))
        for stray in strays:
            print(f"warning: {_terminal_safe(stray)} is no candidate; not proposed", file=sys.stderr)
        _emit(args, sheet, counts)
        return 0
    if args.command == "apply":
        return _apply(args)
    if args.command == "log-stats":
        sys.stdout.write(_log_stats(args.deck, args.format))
        return 0
    found = check_deck(load_deck(args.deck))
    sys.stdout.write({"text": fmt.to_text, "json": fmt.to_json, "csv": fmt.to_csv}[args.format](found))
    return EXIT_FINDINGS if any(f.severity == "error" for f in found) else 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", newline="\n")
    _Parser.argv = sys.argv[1:] if argv is None else argv
    args = _parser().parse_args(argv)  # a usage error exits 2 here

    def fail(message: str, code: int, help_: str | None = None) -> int:
        # With --format json stdout holds the one error object and stderr stays empty.
        if getattr(args, "format", "text") == "json":
            sys.stdout.write(fmt.envelope(args.command, errors=[message], help_=help_))
        else:
            print(f"error: {message}", file=sys.stderr)
            if help_:
                print(f"help: {help_}", file=sys.stderr)
        return code

    try:
        return _run(args)
    except UsageError as err:
        return fail(str(err), EXIT_USAGE, err.help)
    except (DeckError, OSError, yaml.YAMLError, KeyError) as err:
        return fail(str(err).splitlines()[0] if str(err) else type(err).__name__, EXIT_FAILED)
    except KeyboardInterrupt:
        fail("interrupted", 130)
        sys.stdout.flush()  # raise_signal kills the process before the buffers are flushed
        sys.stderr.flush()
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        signal.raise_signal(signal.SIGINT)
        return 130
    except Exception as err:  # noqa: BLE001 # exit 1 means findings, so a crash must not fall through to it
        return fail(f"unexpected {type(err).__name__}: {err}", EXIT_FAILED)


if __name__ == "__main__":
    sys.exit(main())
