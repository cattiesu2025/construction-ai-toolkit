"""import-regulations — build and load the regulation corpus.

  import-regulations parse <file> --doc WHSR2011     .docx (legislation) or .pdf (NCC) -> clause CSV
  import-regulations parse <file> --doc ... --sample 10  print 10 parsed clauses, write nothing
  import-regulations load                             every clause CSV -> database (+ keyword index)
  import-regulations embed [--model bge-m3] [--raw]   embed clauses missing vectors (Ollama)
  import-regulations search "query" [--mode hybrid|keyword|vector] [--k 5]
  import-regulations stats

Source files go in data/raw/ (git-ignored). Clause CSVs go to data/regulations/
when the licence allows sharing them (committed, with attribution) and to
data/raw/ otherwise (see documents.REDISTRIBUTABLE). Vectors are rebuilt with
`embed` and never committed.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from pathlib import Path

from core_tools import db
from core_tools.regulations import store
from core_tools.regulations.chunk import chunk_clauses, embedding_text
from core_tools.regulations.documents import DOCUMENTS, INCLUDE, REDISTRIBUTABLE
from core_tools.regulations.embed import RAW_SUFFIX, base_model, get_embedder, index_key
from core_tools.regulations.parse import parse_pdf
from core_tools.regulations.parse_legislation import parse_docx
from core_tools.regulations.search import retrieve
from core_tools.seed import DATA_DIR

SHARED_DIR = DATA_DIR / "regulations"
LOCAL_DIR = DATA_DIR / "raw"


def csv_path(doc_id: str) -> Path:
    return (SHARED_DIR if REDISTRIBUTABLE.get(doc_id) else LOCAL_DIR) / f"{doc_id}.csv"


def clause_csvs() -> list[Path]:
    return [p for d in DOCUMENTS if (p := csv_path(d)).exists()]
FIELDS = ["clause_id", "doc_id", "clause_ref", "part", "path", "heading", "text",
          "search_text", "token_count"]


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        r["part"], r["token_count"] = int(r["part"]), int(r["token_count"])
    return rows


def write_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def cmd_parse(args) -> None:
    doc = DOCUMENTS[args.doc]
    source = Path(args.file)
    if source.suffix.lower() == ".docx":
        clauses = parse_docx(source, INCLUDE.get(args.doc))
    else:
        clauses = parse_pdf(source)
    rows = chunk_clauses(clauses, doc)
    split = sum(1 for r in rows if r["part"] > 1)
    print(f"{args.doc}: {len(clauses)} clauses -> {len(rows)} chunks ({split} extra parts from long clauses)",
          file=sys.stderr)
    if args.sample:
        for r in random.Random(0).sample(rows, min(args.sample, len(rows))):
            print(f"--- {r['clause_id']} | {r['heading']}\n    {r['path']}\n{r['text'][:600]}\n")
        return
    out = csv_path(args.doc)
    write_csv(rows, out)
    print(f"wrote {out} ({len(rows)} rows)", file=sys.stderr)


def cmd_load(args) -> None:
    paths = [Path(p) for p in args.csv] if args.csv else clause_csvs()
    rows = [r for p in paths for r in read_csv(p)]
    if not rows:
        sys.exit("no clause CSVs found; run `import-regulations parse` first")
    doc_ids = sorted({r["doc_id"] for r in rows})
    with db.get_engine().begin() as conn:
        print(store.load_corpus(conn, [DOCUMENTS[d] for d in doc_ids], rows))


def cmd_embed(args) -> None:
    key = args.model + (RAW_SUFFIX if args.raw else "")
    embedder = get_embedder(key)
    with db.connect() as conn:
        todo = store.clauses_missing_embeddings(conn, key)
    print(f"{key}: {len(todo)} clauses to embed", file=sys.stderr)
    for i in range(0, len(todo), args.batch):
        batch = todo[i:i + args.batch]
        vectors = embedder.embed([embedding_text(r, with_context=not args.raw) for r in batch], "document")
        with db.get_engine().begin() as conn:
            store.save_embeddings(conn, key, [r["clause_id"] for r in batch], vectors)
        print(f"  {min(i + args.batch, len(todo))}/{len(todo)}", file=sys.stderr)
    with db.get_engine().begin() as conn:
        name = store.ensure_vector_index(conn, key)
    if name:
        print(f"vector index: {name}", file=sys.stderr)


def cmd_search(args) -> None:
    found = retrieve(args.query, args.k, mode=args.mode, embed_key=args.model or index_key())
    with db.connect() as conn:
        rows = store.clauses_by_ids(conn, found.clause_ids)
    print(f"[{found.mode}]" + (f" note: {found.note}" if found.note else ""))
    for cid in found.clause_ids:
        sim = found.similarity.get(cid)
        print(f"{cid:28} {'' if sim is None else f'{sim:.3f}':>6}  {rows[cid]['heading']}")


def cmd_stats(_args) -> None:
    with db.connect() as conn:
        print(json.dumps(store.counts(conn), indent=2))


def main(argv: list[str] | None = None) -> None:
    # Same settings as the bot and the agent (DATABASE_URL, REGULATION_* models); real env wins.
    from dotenv import find_dotenv, load_dotenv
    load_dotenv(find_dotenv(usecwd=True))
    parser = argparse.ArgumentParser(prog="import-regulations", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("parse")
    p.add_argument("file", help=".docx legislation compilation or NCC .pdf")
    p.add_argument("--doc", required=True, choices=sorted(DOCUMENTS))
    p.add_argument("--sample", type=int, default=0)
    p.set_defaults(func=cmd_parse)

    p = sub.add_parser("load")
    p.add_argument("--csv", nargs="*", help="clause CSVs (default: every document's CSV)")
    p.set_defaults(func=cmd_load)

    p = sub.add_parser("embed")
    p.add_argument("--model", default=base_model(index_key()))
    p.add_argument("--raw", action="store_true", help="embed clause text without its context header")
    p.add_argument("--batch", type=int, default=64)
    p.set_defaults(func=cmd_embed)

    p = sub.add_parser("search")
    p.add_argument("query")
    p.add_argument("--mode", default="hybrid", choices=["hybrid", "keyword", "vector"])
    p.add_argument("--model", default=None, help="embedding index key (default REGULATION_EMBED_MODEL)")
    p.add_argument("--k", type=int, default=5)
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("stats")
    p.set_defaults(func=cmd_stats)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
