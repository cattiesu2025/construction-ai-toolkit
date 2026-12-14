"""Regulation corpus: parsing, chunking, storage, hybrid retrieval.

The clause text below is an invented fixture in NCC numbering style, NOT real
NCC content. Vectors come from the hashing embedder (no Ollama needed).
"""
import pytest
from sqlalchemy import delete

from core_tools import db
from core_tools.regulations import chunk, parse, parse_legislation, search, store
from core_tools.regulations.cli import FIELDS
from core_tools.regulations.documents import DOCUMENTS, doc_ids_for_source
from core_tools.regulations.embed import HashingEmbedder
from core_tools.schema import clause_embeddings, regulation_clauses, regulation_documents

FIXTURE_LINES = """\
Contents
X9D1 Fixture balustrade height ........ 12
Section X Fixture safety provisions
Part X9 Fixture barriers
X9D1 Fixture balustrade height
(1) A balustrade protecting a floor more than one metre above the ground must be at least 1 m high.
(2) Openings in the balustrade must not allow a 125 mm sphere to pass through.
X9D2 Fixture scaffold guardrails
(1) Scaffold working platforms need a guardrail, a midrail and a toeboard on every open side.
X9D1 applies to stairways as well.
Part X8 Fixture fire doors
X8D3 Fixture fire door closers
(1) A fire door must be self-closing or automatic-closing and must latch when closed.
""".splitlines()

KEY = "hash-256"


def test_parse_with_ncc_letters():
    lines = [l.replace("X9", "D9").replace("X8", "C8").replace("Section X", "Section D")
             for l in FIXTURE_LINES if not l.endswith(" 12")]
    clauses = {c.ref: c for c in parse.parse_lines(lines)}
    assert list(clauses) == ["D9D1", "D9D2", "C8D3"]
    d9d1 = clauses["D9D1"]
    assert d9d1.heading == "Fixture balustrade height"
    assert d9d1.path == "Section D Fixture safety provisions > Part D9 Fixture barriers"
    assert "125 mm sphere" in d9d1.text
    # "D9D1 applies to stairways as well." is a cross-reference sentence, not a heading
    assert "applies to stairways" in clauses["D9D2"].text
    assert clauses["C8D3"].path == "Section D Fixture safety provisions > Part C8 Fixture fire doors"


def test_toc_entry_does_not_replace_the_clause():
    lines = ["Section D Fixture", "Part D9 Fixture barriers", "D9D1 Fixture balustrade height ........ 12",
             "D9D1 Fixture balustrade height", "(1) A balustrade must be at least 1 m high above the floor."]
    pages = parse.strip_page_furniture(["\n".join(lines)])
    clauses = parse.parse_lines(pages[0])
    assert [c.ref for c in clauses] == ["D9D1"] and "1 m high" in clauses[0].text


def test_strip_page_furniture_removes_running_headers_and_page_numbers():
    pages = [f"NCC 2022 Volume One\nBody line {i}\n{i + 1}" for i in range(10)]
    cleaned = parse.strip_page_furniture(pages)
    assert cleaned[3] == ["Body line 3"]


def test_specification_clauses_are_parsed():
    lines = ["Specification 5 Fire-resisting construction", "S5C2 Fixture wall ratings",
             "(1) A fixture wall must achieve the listed rating in this test fixture."]
    clauses = parse.parse_lines(lines)
    assert clauses[0].ref == "S5C2" and clauses[0].path == "Specification 5 Fire-resisting construction"


def test_split_text_keeps_short_and_splits_long_at_subclauses():
    assert chunk.split_text("(1) short clause", 400) == ["(1) short clause"]
    long = "\n".join(f"({i}) " + "word " * 60 for i in range(1, 9))
    parts = chunk.split_text(long, 200)
    assert len(parts) > 1
    assert all(chunk.estimate_tokens(p) <= 200 for p in parts)
    assert all(p.startswith("(") for p in parts)
    assert " ".join(parts).split() == long.split()


def test_chunk_ids_and_context_header():
    clauses = parse.parse_lines([l.replace("X", "D") for l in FIXTURE_LINES if not l.endswith(" 12")])
    rows = chunk.chunk_clauses(clauses, DOCUMENTS["NCC2022-V1"], max_tokens=20)
    ids = [r["clause_id"] for r in rows]
    assert "NCC2022-V1-D8D3" in ids                      # short: no part suffix
    assert "NCC2022-V1-D9D1-P1" in ids and "NCC2022-V1-D9D1-P2" in ids
    first = next(r for r in rows if r["clause_id"] == "NCC2022-V1-D8D3")
    assert first["search_text"].startswith("NCC 2022 Vol One D8D3 Fixture fire door closers\n")
    assert set(FIELDS) <= set(first)


def test_rrf_fuse():
    fused = dict(search.rrf_fuse([["a", "b", "c"], ["b", "c", "d"]], k=60))
    assert fused["b"] == pytest.approx(1 / 62 + 1 / 61)
    assert list(dict(search.rrf_fuse([["a", "b", "c"], ["b", "c", "d"]])))[:2] == ["b", "c"]


def test_weighted_rrf():
    fused = dict(search.rrf_fuse([["a", "b"], ["b", "a"]], k=60, weights=[1.0, 0.5]))
    assert fused["a"] == pytest.approx(1 / 61 + 0.5 / 62)
    assert fused["a"] > fused["b"]


def test_refs_in_query():
    assert search.refs_in_query("what does c3d3 say, and S5C2?") == ["C3D3", "S5C2"]
    assert search.refs_in_query("fire doors") == []
    assert search.refs_in_query("what does regulation 291 say? and r.445, reg 84A") == ["R291", "R445", "R84A"]


def test_source_filter():
    assert doc_ids_for_source("ncc") == ["NCC2022-V1"]
    assert doc_ids_for_source("WHS") == ["WHSR2011"]
    assert doc_ids_for_source(None) is None
    with pytest.raises(ValueError):
        doc_ids_for_source("tax")


# ---------------------------------------------------------------- database

CORPUS = [
    ("D9D1", "Fixture balustrade height", "Section D Fixture access > Part D9 Fixture barriers",
     "(1) A balustrade protecting a floor more than one metre above the ground must be at least 1 m high.\n"
     "(2) Openings must not allow a 125 mm sphere to pass through."),
    ("D9D2", "Fixture scaffold guardrails", "Section D Fixture access > Part D9 Fixture barriers",
     "(1) Scaffold working platforms need a guardrail, a midrail and a toeboard on every open side."),
    ("C8D3", "Fixture fire door closers", "Section C Fixture fire > Part C8 Fixture fire doors",
     "(1) A fire door must be self-closing or automatic-closing and must latch when closed."),
    ("C8D4", "Fixture smoke detectors", "Section C Fixture fire > Part C8 Fixture fire doors",
     "(1) Smoke detectors must be installed in every sole-occupancy unit corridor."),
    ("F2D1", "Fixture wet area waterproofing", "Section F Fixture health > Part F2 Fixture wet areas",
     "(1) Shower floors must be waterproofed and graded to a floor waste.\n"
     "(2) Walls inside the shower area must be waterproof to a height of 1800 mm."),
]


@pytest.fixture(scope="module")
def corpus():
    doc = DOCUMENTS["NCC2022-V1"]
    clauses = [parse.Clause(ref, heading, section=path.split(" > ")[0], part=path.split(" > ")[1],
                            lines=text.splitlines()) for ref, heading, path, text in CORPUS]
    rows = chunk.chunk_clauses(clauses, doc)
    # one clause split in two to exercise multi-part handling
    f2 = next(r for r in rows if r["clause_ref"] == "F2D1")
    rows.remove(f2)
    first, second = f2["text"].split("\n")
    for part, text in ((1, first), (2, second)):
        rows.append({**f2, "clause_id": f"NCC2022-V1-F2D1-P{part}", "part": part, "text": text,
                     "search_text": f2["search_text"].rsplit("\n", 2)[0] + "\n" + text})
    embedder = HashingEmbedder(256)
    with db.get_engine().begin() as conn:
        store.load_corpus(conn, [doc], rows)
        vectors = embedder.embed([r["search_text"] for r in rows], "document")
        store.save_embeddings(conn, KEY, [r["clause_id"] for r in rows], vectors)
    yield rows
    with db.get_engine().begin() as conn:
        conn.execute(delete(clause_embeddings))
        conn.execute(delete(regulation_clauses))
        conn.execute(delete(regulation_documents))
        store.rebuild_keyword_index(conn)
    store._vector_cache.clear()


@pytest.fixture
def hash_index(monkeypatch):
    monkeypatch.setenv("REGULATION_EMBED_MODEL", KEY)
    monkeypatch.delenv("REGULATION_REFUSAL_THRESHOLD", raising=False)


def test_keyword_search_finds_clause(corpus):
    with db.connect() as conn:
        hits = store.keyword_search(conn, "how high must a balustrade be", 5)
    assert hits[0][0] == "NCC2022-V1-D9D1"


def test_keyword_search_ignores_fts_syntax(corpus):
    with db.connect() as conn:
        assert store.keyword_search(conn, 'fire" OR NEAR(', 5)  # no syntax error
        assert store.keyword_search(conn, "the of and", 5) == []


def test_vector_search_ranks_by_cosine(corpus):
    qvec = HashingEmbedder(256).embed(["scaffold guardrail midrail toeboard"], "query")[0]
    with db.connect() as conn:
        hits = store.vector_search(conn, qvec, KEY, 3)
    assert hits[0][0] == "NCC2022-V1-D9D2"
    assert hits[0][1] >= hits[1][1]


def test_hybrid_search_result_shape(corpus, hash_index):
    out = search.search_regulations("fire door must close and latch", top_k=3)
    assert out["retrieval"] == "vector"          # default keyword weight is 0 (tuned on the eval)
    top = out["results"][0]
    assert top["clause_id"] == "NCC2022-V1-C8D3"
    assert top["document"] == "NCC 2022 Vol One" and top["similarity"] is not None
    assert out["attribution"] == [DOCUMENTS["NCC2022-V1"]["attribution"]]


def test_keyword_fusion_when_weighted(corpus, hash_index):
    r = search.retrieve("fire door must close and latch", 3, keyword_weight=1.0)
    assert r.mode == "keyword+vector" and r.clause_ids[0] == "NCC2022-V1-C8D3"
    assert search.retrieve("fire door", 3, mode="keyword").mode == "keyword"


def test_exact_clause_ref_ranks_first(corpus, hash_index):
    out = search.search_regulations("what does C8D4 require for fire doors?", top_k=3)
    assert out["results"][0]["clause_id"] == "NCC2022-V1-C8D4"
    assert out["results"][0]["exact_ref_match"] is True


def test_refusal_below_threshold(corpus, hash_index, monkeypatch):
    monkeypatch.setenv("REGULATION_REFUSAL_THRESHOLD", "0.99")
    out = search.search_regulations("income tax depreciation schedule")
    assert out["results"] == []
    assert "outside the loaded codes" in out["note"]
    # an exact clause ref is never refused
    assert search.search_regulations("C8D3")["results"][0]["clause_ref"] == "C8D3"


def test_falls_back_to_keyword_without_embeddings(corpus, monkeypatch):
    monkeypatch.setenv("REGULATION_EMBED_MODEL", "not-embedded-model")
    out = search.search_regulations("smoke detectors corridor")
    assert out["retrieval"] == "keyword"
    assert "keyword results only" in out["note"]
    assert out["results"][0]["clause_id"] == "NCC2022-V1-C8D4"


def test_source_filter_and_validation(corpus, hash_index):
    assert search.search_regulations("fire door", source="NCC")["results"]
    assert "error" in search.search_regulations("fire door", source="tax")
    assert "error" in search.search_regulations("   ")


def test_get_clause_joins_parts(corpus):
    full = search.get_regulation_clause("NCC2022-V1-F2D1-P2")
    assert full["parts"] == ["NCC2022-V1-F2D1-P1", "NCC2022-V1-F2D1-P2"]
    assert "floor waste" in full["text"] and "1800 mm" in full["text"]
    assert search.get_regulation_clause("f2d1")["clause_id"] == "NCC2022-V1-F2D1"
    assert search.get_regulation_clause("NCC2022-V1-D9D2")["clause_id"] == "NCC2022-V1-D9D2"
    assert "error" in search.get_regulation_clause("Z9D9")


def test_reload_replaces_document(corpus):
    with db.connect() as conn:
        before = store.counts(conn)
    assert before["clauses_by_document"]["NCC2022-V1"] == len(corpus)
    assert before["embeddings_by_model"][KEY] == len(corpus)


# ---------------------------------------------------------------- legislation (.docx)

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _para(style, *runs):
    body = "".join(runs)
    return f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>{body}</w:p>'


def _t(text):
    return f"<w:r><w:t xml:space=\"preserve\">{text}</w:t></w:r>"


def _docx(tmp_path, paragraphs):
    import zipfile
    xml = (f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{_W_NS}"><w:body>'
           + "".join(paragraphs) + "</w:body></w:document>")
    path = tmp_path / "regs.docx"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", xml)
    return path


def test_parse_legislation_docx(tmp_path):
    """Invented fixture text in Commonwealth drafting styles (not real regulation text)."""
    table = ("<w:tbl><w:tr><w:tc>" + _para("Tabletext", _t("1")) + "</w:tc><w:tc>"
             + _para("Tabletext", _t("Basic fixture work")) + _para("Tabletext", _t("(a) ladders;"))
             + "</w:tc></w:tr></w:tbl>")
    path = _docx(tmp_path, [
        _para("TOC1", _t("Chapter 6—Fixture construction")),
        _para("ActHead1", _t("Chapter 6—Fixture construction")),
        _para("ActHead2", _t("Part 6.1—Preliminary")),
        _para("ActHead5", _t("291"), "<w:r><w:tab/></w:r>", _t("Meaning of fixture work")),
        _para("subsection", _t("(1) Fixture work means work at a height of more than 2 metres, "),
              _t("including fitting"), "<w:r><w:noBreakHyphen/></w:r>", _t("out.")),
        _para("notetext", _t("Note: Section 12F of the Act provides that strict liability applies.")),
        _para("ActHead3", _t("Division 2—Fixture statements")),
        _para("ActHead5", _t("299A  Fixture statement required")),
        _para("subsection", _t("A fixture statement must be prepared before the fixture work starts.")),
        _para("ActHead1", _t("Chapter 10—Fixture mines")),
        _para("ActHead5", _t("600  Out of scope fixture")),
        _para("subsection", _t("This chapter is excluded from the corpus by the include set.")),
        _para("ActHead1", _t("Schedule 3—Fixture licences")),
        table,
        _para("ENotesHeading1", _t("Endnotes")),
        _para("ActHead5", _t("999  Amendment history")),
    ])
    clauses = {c.ref: c for c in parse_legislation.parse_docx(path, include={"6", "S3"})}
    assert list(clauses) == ["R291", "R299A", "SCH3"]
    r291 = clauses["R291"]
    assert r291.heading == "Meaning of fixture work"
    assert r291.path == "Chapter 6—Fixture construction > Part 6.1—Preliminary"
    assert "fitting-out" in r291.text and "12F" not in r291.text
    assert clauses["R299A"].path.endswith("Part 6.1—Preliminary > Division 2—Fixture statements")
    assert clauses["SCH3"].text == "1 | Basic fixture work (a) ladders;"
    assert clauses["SCH3"].heading == "Fixture licences"


def test_long_definition_lists_split_on_lines():
    text = "\n".join(f"term{i} means " + "word " * 40 for i in range(20))
    parts = chunk.split_text(text, 200)
    assert all(chunk.estimate_tokens(p) <= 200 for p in parts)
    assert all(p.startswith("term") for p in parts)   # never cut inside a definition


def test_rewrite_expands_search_but_not_refusal(corpus, hash_index, monkeypatch):
    from core_tools.regulations import rewrite as rw
    monkeypatch.setattr(rw, "rewrite_query", lambda q, m: "fire door self-closing latch")
    r = search.retrieve("the thing on the stairwell keeps banging", 3, rewrite="fake:model",
                        apply_refusal=False)
    assert r.rewritten == "fire door self-closing latch" and r.mode.startswith("rewrite")
    plain = search.retrieve("the thing on the stairwell keeps banging", 3, rewrite=None, apply_refusal=False)
    assert r.gate_similarity == pytest.approx(plain.gate_similarity)   # gate uses the original question


def test_rewrite_failure_falls_back(corpus, hash_index, monkeypatch):
    from core_tools.llm import LLMError
    from core_tools.regulations import rewrite as rw

    def boom(q, m):
        raise LLMError("down")
    monkeypatch.setattr(rw, "rewrite_query", boom)
    r = search.retrieve("fire door", 3, rewrite="fake:model")
    assert r.rewritten is None and "rewrite unavailable" in r.note


def test_rerank_reorders_and_degrades(corpus, hash_index, monkeypatch):
    from core_tools.regulations import search as s
    first = s.retrieve("fire door must close and latch", 5, rewrite=None, rerank_with=None)
    monkeypatch.setattr(s, "rerank", lambda q, cands, m: [(cid, -i) for i, (cid, _) in enumerate(reversed(cands))])
    flipped = s.retrieve("fire door must close and latch", 5, rewrite=None, rerank_with="fake")
    assert "rerank" in flipped.mode and flipped.clause_ids != first.clause_ids

    def boom(q, cands, m):
        raise s.RerankError("no model")
    monkeypatch.setattr(s, "rerank", boom)
    kept = s.retrieve("fire door must close and latch", 5, rewrite=None, rerank_with="fake")
    assert kept.clause_ids == first.clause_ids and "reranker unavailable" in kept.note
