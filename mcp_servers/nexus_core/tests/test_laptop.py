"""laptop: which files may be read, fuzzy and meaning search, reading documents."""

from __future__ import annotations

from pathlib import Path

import pytest
from nexus_core import laptop

TOPICS = ["insurance", "invoice", "recipe", "holiday"]


def fake_embed(texts: list[str]) -> list[list[float]]:
    """One dimension per topic; 'policy'/'car' count as insurance (meaning, not words)."""
    out = []
    for t in texts:
        low = t.lower()
        vec = [float(low.count(w)) for w in TOPICS]
        vec[0] += low.count("policy") + low.count("car ")
        out.append([*vec, 0.01])
    return out


@pytest.fixture
def home(tmp_path: Path) -> Path:
    docs = tmp_path / "Documents"
    (docs / "taxes").mkdir(parents=True)
    (docs / "Invoice_Mar_2026.txt").write_text("Amount due: 1200 for March consulting")
    (docs / "taxes" / "ergo_policy.md").write_text("Car policy number 77, premium yearly")
    (docs / "pasta.txt").write_text("Boil water, add salt, cook the pasta for 9 minutes")
    (docs / ".env").write_text("SECRET=1")
    (docs / "aws_credentials.txt").write_text("key")
    (docs / "id_rsa").write_text("private")
    (docs / ".git").mkdir()
    (docs / ".git" / "config").write_text("x")
    (docs / "node_modules" / "pkg").mkdir(parents=True)
    (docs / "node_modules" / "pkg" / "readme.md").write_text("invoice")
    return tmp_path


def make_index(home: Path) -> laptop.Index:
    roots = [(home / "Documents").resolve()]
    idx = laptop.Index(home / "index.sqlite", roots, embed=fake_embed, pause_s=0)
    idx.scan()
    return idx


def test_secrets_hidden_and_dependency_folders_are_never_indexed(home: Path) -> None:
    idx = make_index(home)
    names = {Path(p).name for p, _ in idx.names()}
    assert names == {"Invoice_Mar_2026.txt", "ergo_policy.md", "pasta.txt"}


def test_paths_outside_the_folders_or_private_are_refused(home: Path) -> None:
    roots = [(home / "Documents").resolve()]
    (home / "elsewhere.txt").write_text("x")
    for bad in [
        str(home / "elsewhere.txt"),
        str(home / "Documents" / ".." / "elsewhere.txt"),
        str(home / "Documents" / ".env"),
        str(home / "Documents" / "aws_credentials.txt"),
        str(home / "Documents" / ".git" / "config"),
    ]:
        with pytest.raises(laptop.LaptopError):
            laptop.resolve(bad, roots)
    link = home / "Documents" / "sneaky.txt"
    link.symlink_to(home / "elsewhere.txt")
    with pytest.raises(laptop.LaptopError):
        laptop.resolve(str(link), roots)  # a link pointing outside is judged by its target
    ok = laptop.resolve(str(home / "Documents" / "pasta.txt"), roots)
    assert ok.name == "pasta.txt"


def test_names_match_with_typos_and_partial_words(home: Path) -> None:
    idx = make_index(home)
    found = laptop.search("invoce march", idx, None, use_spotlight=False)
    assert found[0]["name"] == "Invoice_Mar_2026.txt"
    assert found[0]["matched_by"] == ["name"]


def test_meaning_finds_a_file_that_shares_no_words(home: Path) -> None:
    idx = make_index(home)
    assert idx.embed_pending() == 3
    assert idx.pending() == []  # unchanged files are not embedded again

    def query_vector(text: str) -> list[float]:
        return fake_embed([text])[0]

    found = laptop.search("my insurance", idx, query_vector, use_spotlight=False)
    assert found[0]["name"] == "ergo_policy.md"
    assert "meaning" in found[0]["matched_by"]


def test_changed_files_are_embedded_again(home: Path) -> None:
    import os

    idx = make_index(home)
    idx.embed_pending()
    target = home / "Documents" / "pasta.txt"
    target.write_text("holiday plans")
    os.utime(target, (1, 1))  # a different mtime
    idx.scan()
    assert [Path(p).name for p, _ in idx.pending()] == ["pasta.txt"]


def test_search_inside_one_folder(home: Path) -> None:
    idx = make_index(home)
    found = laptop.search(
        "policy", idx, None, folder=(home / "Documents" / "taxes").resolve(), use_spotlight=False
    )
    assert [f["name"] for f in found] == ["ergo_policy.md"]


def test_folder_names_in_the_path_count_and_filler_words_do_not(home: Path) -> None:
    for project in ["Jarvis", "REA"]:
        (home / "Documents" / project).mkdir()
        (home / "Documents" / project / "docker-compose.yml").write_text("services: {}")
    idx = make_index(home)
    found = laptop.search("docker-compose file of Jarvis project", idx, None, use_spotlight=False)
    assert found[0]["path"].endswith("Jarvis/docker-compose.yml")
    assert "path" in found[0]["matched_by"]


def test_kind_words_mean_file_types(home: Path) -> None:
    (home / "Documents" / "notes.md").write_text("my notebook of ideas")
    (home / "Documents" / "analysis.ipynb").write_text("{}")
    (home / "Documents" / "Docker.dmg").write_text("x")
    idx = make_index(home)
    found = laptop.search("any notebook files", idx, None, use_spotlight=False)
    assert [f["name"] for f in found] == ["analysis.ipynb"]
    found = laptop.search("docker installer", idx, None, use_spotlight=False)
    assert [f["name"] for f in found] == ["Docker.dmg"]
    assert laptop.query_terms("the PDF files of my taxes") == (["taxes"], frozenset({".pdf"}))


def test_reads_text_pdf_and_word(home: Path) -> None:
    import docx
    from fpdf import FPDF

    docs = home / "Documents"
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    pdf.cell(text="Policy renewal on 3 March")
    pdf.output(str(docs / "renewal.pdf"))
    d = docx.Document()
    d.add_paragraph("Trip to Goa in May")
    d.save(str(docs / "trip.docx"))
    assert "renewal" in laptop.read_text(docs / "renewal.pdf", 1000)
    assert "Goa" in laptop.read_text(docs / "trip.docx", 1000)
    assert "salt" in laptop.read_text(docs / "pasta.txt", 1000)
    (docs / "blob.bin").write_bytes(b"\0\1\2" * 100)
    with pytest.raises(laptop.LaptopError):
        laptop.read_text(docs / "blob.bin", 1000)


def test_list_folder_hides_private_entries(home: Path) -> None:
    roots = [(home / "Documents").resolve()]
    names = {e["name"] for e in laptop.list_folder(roots[0], roots)}
    assert names == {"Invoice_Mar_2026.txt", "pasta.txt", "taxes"}


def test_folder_listing_counts_folders_and_files(home: Path) -> None:
    roots = [(home / "Documents").resolve()]
    out = laptop.folder_listing(roots[0], roots)
    assert (out["folder_count"], out["file_count"], out["truncated"]) == (1, 2, False)
    assert len(out["entries"]) == 3


def test_name_words() -> None:
    assert laptop.name_words("InvoiceMar_2026-final.pdf") == "invoice mar 2026 final pdf"
