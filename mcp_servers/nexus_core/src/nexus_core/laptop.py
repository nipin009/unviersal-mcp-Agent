"""Search, read, create and edit the user's own files on this computer, inside chosen folders.

Three ways of finding a file, fused by reciprocal rank:
- names: fuzzy match on file names (typos, partial and reordered words), from an index of
  every allowed file;
- contents: macOS Spotlight (`mdfind`), which already indexes file contents;
- meaning: embeddings (Ollama, nomic-embed-text) of the start of each document (text,
  Markdown, PDF, Word, CSV), built in the background and kept up to date by mtime.

Never readable or writable, whatever the folder: hidden files and folders (.ssh, .env, .git,
...), the Library folder, dependency and build folders, and files named like keys or credentials.
"""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from rapidfuzz import fuzz, process

DEFAULT_FOLDERS = ["Documents", "Desktop", "Downloads", "Pictures", "Movies", "Music"]
SKIP_DIRS = {
    "Library",
    "node_modules",
    "__pycache__",
    "site-packages",
    "venv",
    "env",
    "dist",
    "build",
    "target",
    "Pods",
    "DerivedData",
}
SECRET_NAMES = [
    "*.pem", "*.key", "*.p12", "*.pfx", "*.keychain*", "*.kdbx", "*.ovpn", "*.gpg", "*.asc",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "*credential*", "*secret*",
    "*password*", "*passwd*", "*token*.json", "*.env", "*.env.*", "*.sqlite-wal",
]  # fmt: skip
# Documents whose start is embedded for meaning search (code is found by name and Spotlight).
MEANING_EXT = {".txt", ".md", ".markdown", ".pdf", ".docx", ".csv", ".rtf", ".html", ".htm"}
TEXT_EXT = MEANING_EXT | {
    ".json", ".yaml", ".yml", ".xml", ".log", ".tsv", ".ini", ".toml", ".tex", ".sql", ".py",
    ".js", ".ts", ".tsx", ".jsx", ".java", ".kt", ".swift", ".c", ".h", ".cpp", ".go", ".rs",
    ".rb", ".php", ".sh", ".css", ".srt", ".vtt",
}  # fmt: skip
MAX_EMBED_BYTES = 30 * 1024 * 1024  # bigger files are found by name and Spotlight only
# Formats that are not plain text: writing text into one would make a broken file.
NOT_TEXT = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".pages", ".numbers", ".key",
    ".odt", ".ods", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".mp3", ".mp4", ".mov",
    ".zip", ".gz", ".dmg", ".pkg", ".app", ".sqlite", ".db",
}  # fmt: skip
MAX_EDIT_BYTES = 5 * 1024 * 1024
EMBED_CHARS = 1500  # how much of a document's start is embedded
RRF_K = 20


class LaptopError(Exception):
    """A request the tools refuse or cannot serve; the message is for the model."""


def default_roots() -> list[Path]:
    raw = os.environ.get("NEXUS_LAPTOP_DIRS", "").strip()
    if raw:
        parts = [p for p in re.split(r"[,:]", raw) if p.strip()]
        candidates = [Path(p.strip()).expanduser() for p in parts]
    else:
        candidates = [Path.home() / f for f in DEFAULT_FOLDERS]
    return [p.resolve() for p in candidates if p.is_dir()]


def is_secret(name: str) -> bool:
    low = name.lower()
    return any(fnmatch.fnmatch(low, pat) for pat in SECRET_NAMES)


def _skipped_part(part: str) -> bool:
    return part.startswith(".") or part in SKIP_DIRS


def allowed(path: Path, roots: Sequence[Path]) -> bool:
    """Inside a root, not hidden, not in a skipped folder, not named like a secret."""
    for root in roots:
        try:
            rel = path.relative_to(root)
        except ValueError:
            continue
        if any(_skipped_part(p) for p in rel.parts):
            return False
        return not (rel.parts and is_secret(rel.parts[-1]))
    return False


def resolve(raw: str, roots: Sequence[Path]) -> Path:
    """An allowed absolute path for a path the model gave (symlinks resolved)."""
    if not raw.strip():
        raise LaptopError("give a file or folder path")
    path = Path(raw.strip()).expanduser()
    if not path.is_absolute():
        matches = [r / path for r in roots if (r / path).exists()]
        if not matches:
            raise LaptopError(f"{raw!r} not found; use an absolute path from find_files")
        path = matches[0]
    path = path.resolve()
    if not allowed(path, roots):
        names = ", ".join(str(r) for r in roots)
        raise LaptopError(f"{path} is outside the folders Hugo may read ({names}) or private")
    if not path.exists():
        raise LaptopError(f"{path} does not exist")
    return path


def writable(raw: str, roots: Sequence[Path], protected: Sequence[Path] = ()) -> Path:
    """The path to create or change. The user approves the path as the model wrote it, so it must
    be the real one: absolute, with no link or ".." leading elsewhere."""
    path = Path(raw.strip()).expanduser()
    if not raw.strip() or not path.is_absolute():
        raise LaptopError("give the file's full path, e.g. " + str(roots[0] / "notes.txt"))
    real = path.resolve()
    if not allowed(real, roots) or real in roots:
        names = ", ".join(str(r) for r in roots)
        raise LaptopError(f"{real} is outside the folders Hugo may change ({names}) or private")
    if any(real.is_relative_to(p) for p in protected):
        raise LaptopError(f"{real} belongs to Hugo itself, which it may not change")
    if real != path:
        raise LaptopError(f"{path} really is {real}: use that path")
    if path.suffix.lower() in NOT_TEXT:
        raise LaptopError(f"only text files can be created or edited, not {path.suffix}")
    return path


def create_file(path: Path, content: str) -> None:
    """A new text file (and its missing folders); never replaces one."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8", newline="") as f:
            f.write(content)
    except FileExistsError as exc:
        raise LaptopError(f"{path} already exists: use edit_file, or another name") from exc
    except OSError as exc:
        raise LaptopError(f"could not create {path}: {exc.strerror}") from exc


def create_folder(path: Path) -> None:
    """A new folder, and the ones above it that are missing."""
    try:
        path.mkdir(parents=True)
    except FileExistsError as exc:
        raise LaptopError(f"{path} already exists") from exc
    except OSError as exc:
        raise LaptopError(f"could not create {path}: {exc.strerror}") from exc


def edit_file(path: Path, old: str, new: str, every: bool, backups: Path) -> tuple[int, Path]:
    """Replace `old` with `new`, keeping a copy of the file as it was. Returns how many places
    changed and where the copy is."""
    if not path.is_file():
        raise LaptopError(f"{path} does not exist: use create_file")
    if path.stat().st_size > MAX_EDIT_BYTES:
        raise LaptopError(f"{path.name} is too big to edit")
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise LaptopError(f"{path.name} is not a UTF-8 text file") from exc
    except OSError as exc:
        raise LaptopError(f"could not read {path}: {exc.strerror}") from exc
    if "\0" in text:
        raise LaptopError(f"{path.name} is not a text file")
    if "\r\n" in text and "\r\n" not in old:  # Windows line ends, which models don't write
        old, new = old.replace("\n", "\r\n"), new.replace("\r\n", "\n").replace("\n", "\r\n")
    count = text.count(old) if old else 0
    if not count:
        raise LaptopError("old_text is not in the file: copy it exactly from read_file")
    if count > 1 and not every:
        raise LaptopError(
            f"old_text is in the file {count} times: include more of the text around it, or set "
            "replace_all to change every one"
        )
    if old == new:
        raise LaptopError("old_text and new_text are the same")
    temp: str | None = None
    try:
        backups.mkdir(parents=True, exist_ok=True, mode=0o700)
        copy = backups / f"{datetime.now():%Y%m%d-%H%M%S-%f}-{path.name}"
        shutil.copy2(path, copy)
        # Written beside it and swapped in, so a crash never leaves half a file.
        handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".hugo-")
        with os.fdopen(handle, "wb") as f:
            f.write(text.replace(old, new).encode("utf-8"))
        shutil.copymode(path, temp)
        os.replace(temp, path)
    except OSError as exc:
        if temp:
            Path(temp).unlink(missing_ok=True)
        raise LaptopError(f"could not change {path}: {exc.strerror}") from exc
    return count, copy


def walk(roots: Sequence[Path]) -> Iterator[tuple[Path, os.stat_result]]:
    for root in roots:
        for top, dirs, files in os.walk(root, followlinks=False):
            dirs[:] = [d for d in dirs if not _skipped_part(d)]
            for name in files:
                if name.startswith(".") or is_secret(name):
                    continue
                path = Path(top) / name
                try:
                    st = path.stat()
                except OSError:
                    continue
                yield path, st


def name_words(name: str) -> str:
    """'InvoiceMar_2026-final.pdf' -> 'invoice mar 2026 final pdf'."""
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", name)
    return " ".join(re.split(r"[\W_]+", spaced.lower())).strip()


# ----------------------------------------------------------------------------- reading
def read_text(path: Path, max_chars: int) -> str:
    """Text of a document (text and code files, PDF, Word), at most about max_chars."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        return _pdf_text(path, max_chars)
    if ext == ".docx":
        import docx

        out: list[str] = []
        size = 0
        for para in docx.Document(str(path)).paragraphs:
            out.append(para.text)
            size += len(para.text) + 1
            if size >= max_chars:
                break
        return "\n".join(out)
    if ext not in TEXT_EXT:
        with path.open("rb") as f:
            head = f.read(4096)
        if b"\0" in head:
            raise LaptopError(f"{path.name} is not a text file ({ext or 'no extension'})")
    with path.open("rb") as f:
        data = f.read(max_chars * 4)
    return data.decode("utf-8", errors="replace")[:max_chars]


def _pdf_text(path: Path, max_chars: int) -> str:
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as exc:
        raise LaptopError(f"could not read {path.name} ({exc})") from exc
    out: list[str] = []
    size = 0
    try:
        for i in range(len(pdf)):
            page = pdf[i]
            textpage = page.get_textpage()
            text = textpage.get_text_range()
            textpage.close()
            page.close()
            out.append(text)
            size += len(text)
            if size >= max_chars:
                break
    finally:
        pdf.close()
    return "\n".join(out)


# ----------------------------------------------------------------------------- index
Embed = Callable[[list[str]], list[list[float]]]


def ollama_embedder(base_url: str, model: str) -> Embed:
    def embed(texts: list[str]) -> list[list[float]]:
        resp = httpx.post(
            f"{base_url.rstrip('/')}/api/embed",
            json={"model": model, "input": texts, "keep_alive": "30m"},
            timeout=60,
        )
        resp.raise_for_status()
        return list(resp.json()["embeddings"])

    return embed


@dataclass
class Index:
    """File names (all allowed files) and document embeddings, in SQLite."""

    db_path: Path
    roots: list[Path]
    embed: Embed | None = None
    batch: int = 16
    pause_s: float = 0.3  # between embedding batches: the chat model shares Ollama
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _names: list[tuple[str, str]] | None = None
    _vectors: tuple[list[str], Any] | None = None
    scanned: bool = False

    def __post_init__(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, words TEXT NOT NULL, "
                "mtime REAL NOT NULL, size INTEGER NOT NULL, vec BLOB, vec_mtime REAL)"
            )

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.db_path, timeout=30)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            yield db
            db.commit()
        finally:
            db.close()

    def scan(self) -> int:
        """Record every allowed file (name, mtime, size); forget files that are gone."""
        seen: list[tuple[str, str, float, int]] = [
            (str(p), name_words(p.name), st.st_mtime, st.st_size) for p, st in walk(self.roots)
        ]
        with self._lock, self._db() as db:
            db.execute("CREATE TEMP TABLE seen (path TEXT PRIMARY KEY)")
            db.executemany("INSERT OR IGNORE INTO seen VALUES (?)", [(s[0],) for s in seen])
            db.execute("DELETE FROM files WHERE path NOT IN (SELECT path FROM seen)")
            db.executemany(
                "INSERT INTO files (path, words, mtime, size) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(path) DO UPDATE SET words=excluded.words, mtime=excluded.mtime, "
                "size=excluded.size",
                seen,
            )
            self._names = None
            self._vectors = None
        self.scanned = True
        return len(seen)

    def pending(self) -> list[tuple[str, float]]:
        exts = tuple(MEANING_EXT)
        with self._db() as db:
            rows = db.execute(
                "SELECT path, mtime FROM files WHERE (vec_mtime IS NULL OR vec_mtime != mtime) "
                "AND size > 0 AND size <= ?",
                (MAX_EMBED_BYTES,),
            ).fetchall()
        return [(p, m) for p, m in rows if p.lower().endswith(exts)]

    def embed_pending(self, stop: threading.Event | None = None) -> int:
        """Embed documents that are new or changed since they were embedded."""
        if self.embed is None:
            return 0
        done = 0
        todo = self.pending()
        for start in range(0, len(todo), self.batch):
            if stop is not None and stop.is_set():
                break
            chunk = todo[start : start + self.batch]
            texts, keep = [], []
            for path, mtime in chunk:
                p = Path(path)
                try:
                    body = read_text(p, EMBED_CHARS)
                except Exception:
                    body = ""  # unreadable: still findable by its name and folder
                texts.append(f"search_document: {p.parent.name}/{p.name}\n{body}"[:4000])
                keep.append((path, mtime))
            vectors = self.embed(texts)
            with self._lock, self._db() as db:
                db.executemany(
                    "UPDATE files SET vec=?, vec_mtime=? WHERE path=?",
                    [
                        (np.asarray(v, dtype=np.float32).tobytes(), m, p)
                        for (p, m), v in zip(keep, vectors, strict=True)
                    ],
                )
                self._vectors = None
            done += len(keep)
            time.sleep(self.pause_s)
        return done

    def names(self) -> list[tuple[str, str]]:
        with self._lock:
            if self._names is None:
                with self._db() as db:
                    self._names = db.execute("SELECT path, words FROM files").fetchall()
            return self._names

    def vectors(self) -> tuple[list[str], Any]:
        with self._lock:
            if self._vectors is None:
                with self._db() as db:
                    rows = db.execute(
                        "SELECT path, vec FROM files WHERE vec IS NOT NULL"
                    ).fetchall()
                paths = [r[0] for r in rows]
                if rows:
                    m = np.vstack([np.frombuffer(r[1], dtype=np.float32) for r in rows])
                    m /= np.linalg.norm(m, axis=1, keepdims=True) + 1e-9
                else:
                    m = np.zeros((0, 1), dtype=np.float32)
                self._vectors = (paths, m)
            return self._vectors

    def status(self) -> dict[str, int]:
        with self._db() as db:
            files = db.execute("SELECT count(*) FROM files").fetchone()[0]
            embedded = db.execute("SELECT count(*) FROM files WHERE vec IS NOT NULL").fetchone()[0]
        return {"files": files, "documents_understood": embedded, "waiting": len(self.pending())}

    def run_forever(self, stop: threading.Event, every_s: float = 1800.0) -> None:
        """Background upkeep: scan, embed what changed, repeat. Never raises."""
        while not stop.is_set():
            wait = every_s
            try:
                self.scan()
                self.embed_pending(stop)
            except Exception:
                wait = 60.0  # Ollama not reachable yet, or a folder vanished mid-scan
            stop.wait(wait)


# ----------------------------------------------------------------------------- search
# Words that say what kind of file is wanted, and the extensions they mean: "do I have any
# notebook files?" found notes and Markdown by meaning, none of the user's .ipynb notebooks.
KINDS: dict[str, frozenset[str]] = {}
for _words, _exts in [
    ("notebook notebooks jupyter ipynb", ".ipynb"),
    ("pdf pdfs", ".pdf"),
    ("spreadsheet spreadsheets excel xlsx csv", ".xlsx .xls .csv .numbers"),
    ("presentation presentations slides powerpoint pptx keynote", ".pptx .ppt .key"),
    ("word docx", ".docx .doc"),
    (
        "photo photos picture pictures image images screenshot screenshots",
        ".jpg .jpeg .png .heic .gif .webp",
    ),
    ("video videos movie movies recording recordings", ".mp4 .mov .mkv .avi .webm"),
    ("installer installers dmg", ".dmg .pkg"),
    ("zip zips archive archives", ".zip .tar .gz .rar .7z"),
]:
    for _w in _words.split():
        KINDS[_w] = frozenset(_exts.split())
# Words that describe the request, not the file: "docker-compose file Jarvis project" ranked
# REA/docker-compose.yml above Jarvis/docker-compose.yml.
FILLER = frozenset(
    [
        "a",
        "an",
        "the",
        "my",
        "our",
        "any",
        "some",
        "all",
        "of",
        "in",
        "on",
        "at",
        "for",
        "from",
        "to",
        "with",
        "named",
        "called",
        "file",
        "files",
        "folder",
        "folders",
        "project",
        "projects",
        "document",
        "documents",
    ]
)


def query_terms(query: str) -> tuple[list[str], frozenset[str]]:
    """The query's meaningful words, and the file extensions its kind words ask for."""
    terms: list[str] = []
    exts: set[str] = set()
    for word in name_words(query).split():
        if word in KINDS:
            exts |= KINDS[word]
        elif word not in FILLER:
            terms.append(word)
    return terms, frozenset(exts)


def path_matches(
    terms: Sequence[str], names: Sequence[tuple[str, str]], roots: Sequence[Path]
) -> list[str]:
    """Files whose path (folders and name, below a root) holds every term, best name first:
    "docker compose jarvis" -> Desktop/Jarvis/docker-compose.yml."""
    if not terms:
        return []
    root_strs = [str(r) for r in roots]
    hits = []
    for path, words in names:
        rel = next((path[len(r) :] for r in root_strs if path.startswith(r)), path)
        where = name_words(rel)
        if all(t in where for t in terms):
            hits.append((fuzz.WRatio(" ".join(terms), words), -len(rel), path))
    hits.sort(reverse=True)
    return [p for _, _, p in hits]


def _mtime(path: str) -> float:
    try:
        return os.stat(path).st_mtime
    except OSError:
        return 0.0


def spotlight(query: str, roots: Sequence[Path], limit: int = 100) -> list[str]:
    """Files whose name or contents match, from Spotlight's own index (macOS only)."""
    out: list[str] = []
    for root in roots:
        try:
            proc = subprocess.run(  # noqa: S603 - fixed program, query passed as one argument
                ["/usr/bin/mdfind", "-onlyin", str(root), query],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        out.extend(line for line in proc.stdout.splitlines()[:limit] if line)
    return out


def search(
    query: str,
    index: Index,
    query_vector: Callable[[str], list[float]] | None,
    folder: Path | None = None,
    limit: int = 10,
    use_spotlight: bool = True,
) -> list[dict[str, Any]]:
    query = query.strip()
    if not query:
        raise LaptopError("say what to look for")
    roots = index.roots

    def within(path: str) -> bool:
        return folder is None or Path(path).is_relative_to(folder)

    rankings: dict[str, list[str]] = {}

    terms, exts = query_terms(query)
    words = " ".join(terms) or name_words(query)
    names = [(p, w) for p, w in index.names() if within(p)]
    if exts:
        typed = [(p, w) for p, w in names if Path(p).suffix.lower() in exts]
        if typed:
            names = typed
            if not terms:  # "any notebook files": the most recent of that kind
                rankings["type"] = sorted((p for p, _ in typed), key=_mtime, reverse=True)[:40]
    if terms:
        rankings["path"] = path_matches(terms, names, roots)[:40]
    if names and words:
        hits = process.extract(
            words, [w for _, w in names], scorer=fuzz.WRatio, limit=40, score_cutoff=70
        )
        rankings["name"] = [names[i][0] for _, _, i in hits]

    if use_spotlight:
        found = spotlight(query, [folder] if folder else roots)
        rankings["contents"] = [p for p in found if within(p) and allowed(Path(p), roots)][:40]

    if query_vector is not None:
        paths, matrix = index.vectors()
        if paths:
            try:
                q = np.asarray(query_vector(f"search_query: {query}"), dtype=np.float32)
            except Exception:
                q = None
            if q is not None and q.shape[0] == matrix.shape[1]:
                q /= np.linalg.norm(q) + 1e-9
                scores = matrix @ q
                order = np.argsort(-scores)
                best = float(scores[order[0]])
                rankings["meaning"] = [
                    paths[i]
                    for i in order[:200]
                    if scores[i] >= max(0.5, best - 0.08) and within(paths[i])
                ][:40]

    fused: dict[str, float] = {}
    why: dict[str, list[str]] = {}
    typed_only = exts and any(Path(p).suffix.lower() in exts for p, _ in names)
    for kind, ranked in rankings.items():
        for rank, path in enumerate(ranked):
            if typed_only and Path(path).suffix.lower() not in exts:
                continue
            fused[path] = fused.get(path, 0.0) + 1.0 / (RRF_K + rank)
            why.setdefault(path, []).append(kind)
    out = []
    for path in sorted(fused, key=fused.__getitem__, reverse=True):
        p = Path(path)
        try:
            st = p.stat()
        except OSError:
            continue  # deleted since it was indexed
        out.append(
            {
                "path": path,
                "name": p.name,
                "modified": datetime.fromtimestamp(st.st_mtime, UTC).strftime("%Y-%m-%d"),
                "size_kb": round(st.st_size / 1024, 1),
                "matched_by": why[path],
            }
        )
        if len(out) >= limit:
            break
    return out


def list_folder(path: Path, roots: Sequence[Path], limit: int = 200) -> list[dict[str, Any]]:
    entries = []
    for child in sorted(path.iterdir(), key=lambda c: c.name.lower()):
        if not allowed(child.resolve(), roots) or child.is_symlink():
            continue
        try:
            st = child.stat()
        except OSError:
            continue
        entries.append(
            {
                "name": child.name,
                "type": "folder" if child.is_dir() else "file",
                "size_kb": None if child.is_dir() else round(st.st_size / 1024, 1),
                "modified": datetime.fromtimestamp(st.st_mtime, UTC).strftime("%Y-%m-%d"),
            }
        )
        if len(entries) >= limit:
            break
    return entries


def folder_listing(path: Path, roots: Sequence[Path], limit: int = 200) -> dict[str, Any]:
    """A folder's entries with the number of subfolders and files: qwen3:8b miscounted a
    listing of 19 folders and 10 files as "16 folders"."""
    entries = list_folder(path, roots, limit)
    folders = sum(1 for e in entries if e["type"] == "folder")
    return {
        "path": str(path),
        "folder_count": folders,
        "file_count": len(entries) - folders,
        "truncated": len(entries) >= limit,
        "entries": entries,
    }
