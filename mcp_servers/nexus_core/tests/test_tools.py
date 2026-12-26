"""Tests for the free tools: calculator, conversions, weather, research sources, the Python
sandbox and SQL over data files. Network APIs are mocked with respx; the sandbox (Monty) and
DuckDB run for real."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx
from mcp import Client
from nexus_core import calc, papers, weather, wikipedia, youtube
from nexus_core.common import SourceError
from nexus_core.datafiles import DataError, DataFiles
from nexus_core.sandbox import Sandbox, SandboxError


# --------------------------------------------------------------------------- calculate
@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("2 + 3 * 4", 14),
        ("2^10 + 4", 1028),  # ^ is a power, with a power's precedence
        ("-2^2", -4),
        ("2500 * (1 + 0.065/12) ** (12*7)", pytest.approx(3935.598127, rel=1e-9)),
        ("sqrt(16) + factorial(5)", 124),
        ("round(pi, 3)", 3.142),
        ("max(3, 9, 4) - min(3, 9, 4)", 6),
        ("sum([1, 2, 3.5])", 6.5),
        ("12 \u00d7 3 \u00f7 4", 9),
        ("7 // 2 + 7 % 2", 4),
    ],
)
def test_calculate(expression: str, expected: object) -> None:
    assert calc.calculate(expression)["result"] == expected


@pytest.mark.parametrize(
    ("expression", "reason"),
    [
        ("2,500 * 2", "thousands separators"),
        ("__import__('os')", "unknown function"),
        ("__import__('os').system('id')", "only numbers"),
        ("(1).__class__", "only numbers"),
        ("x + 1", "unknown name"),
        ("9 ** 9 ** 9", "digits"),
        ("factorial(10**6)", "limited"),
        ("1 / 0", "division by zero"),
        ("'a' * 3", "only numbers"),
        ("2 +", "not a valid expression"),
    ],
)
def test_calculate_refuses(expression: str, reason: str) -> None:
    with pytest.raises(calc.CalcError, match=reason):
        calc.calculate(expression)


def test_calculate_formats_result() -> None:
    assert calc.calculate("1234567 * 2")["result_text"] == "2,469,134"
    assert calc.calculate("10 / 4")["result_text"] == "2.5"


# --------------------------------------------------------------------------- units
@pytest.mark.parametrize(
    ("value", "src", "dst", "expected"),
    [
        (26.2, "mile", "km", 42.1648128),
        (350, "F", "C", pytest.approx(176.6667, rel=1e-5)),
        (100, "celsius", "fahrenheit", pytest.approx(212.0)),
        (1, "kg", "pound", pytest.approx(2.20462, rel=1e-5)),
        (90, "kph", "mph", pytest.approx(55.9234, rel=1e-5)),
    ],
)
def test_convert_units(value: float, src: str, dst: str, expected: object) -> None:
    assert calc.convert_units(value, src, dst)["result"] == expected


def test_convert_units_errors() -> None:
    with pytest.raises(calc.CalcError, match="different kinds"):
        calc.convert_units(1, "kg", "km")
    with pytest.raises(calc.CalcError, match="unknown unit"):
        calc.convert_units(1, "florp", "km")


# --------------------------------------------------------------------------- currency
@respx.mock
async def test_convert_currency() -> None:
    route = respx.get(f"{calc.FRANKFURTER}/latest").mock(
        return_value=httpx.Response(
            200, json={"amount": 1.0, "base": "USD", "date": "2026-12-04", "rates": {"INR": 92.98}}
        )
    )
    out = await calc.convert_currency(100, "usd", "inr")
    assert out["result"] == 9298.0 and out["rate_date"] == "2026-12-04"
    assert route.calls.last.request.url.params["base"] == "USD"


@respx.mock
async def test_convert_currency_historic_and_unsupported() -> None:
    respx.get(f"{calc.FRANKFURTER}/2025-01-02").mock(
        return_value=httpx.Response(200, json={"date": "2025-01-02", "rates": {"EUR": 0.96}})
    )
    assert (await calc.convert_currency(10, "USD", "EUR", "2025-01-02"))["result"] == 9.6
    respx.get(f"{calc.FRANKFURTER}/latest").mock(return_value=httpx.Response(404))
    with pytest.raises(calc.CalcError, match="no exchange rate"):
        await calc.convert_currency(10, "USD", "XYZ")
    with pytest.raises(calc.CalcError, match="3-letter"):
        await calc.convert_currency(10, "dollars", "EUR")
    assert (await calc.convert_currency(5, "EUR", "eur"))["result"] == 5


# --------------------------------------------------------------------------- weather
_PLACES = {
    "results": [
        {
            "name": "Portland",
            "admin1": "Oregon",
            "country": "United States",
            "country_code": "US",
            "latitude": 45.5,
            "longitude": -122.7,
        },
        {
            "name": "Portland",
            "admin1": "Maine",
            "country": "United States",
            "country_code": "US",
            "latitude": 43.7,
            "longitude": -70.3,
        },
    ]
}
_FORECAST = {
    "timezone": "America/New_York",
    "current_units": {"temperature_2m": "°F", "wind_speed_10m": "mp/h"},
    "current": {
        "time": "2026-12-06T08:00",
        "temperature_2m": 30.2,
        "weather_code": 71,
        "apparent_temperature": 24.0,
        "relative_humidity_2m": 80,
        "precipitation": 0.1,
        "wind_speed_10m": 9.0,
    },
    "daily_units": {"precipitation_sum": "inch"},
    "daily": {
        "time": ["2026-12-06", "2026-12-07"],
        "weather_code": [71, 0],
        "temperature_2m_max": [33.0, 36.0],
        "temperature_2m_min": [25.0, 20.0],
        "precipitation_sum": [0.3, 0.0],
        "precipitation_probability_max": [80, 5],
        "wind_speed_10m_max": [15.0, 8.0],
        "sunrise": ["07:00", "07:01"],
        "sunset": ["16:05", "16:05"],
    },
}


@respx.mock
async def test_weather_picks_the_hinted_place_and_maps_conditions() -> None:
    respx.get(weather.GEOCODE).mock(return_value=httpx.Response(200, json=_PLACES))
    fc = respx.get(weather.FORECAST).mock(return_value=httpx.Response(200, json=_FORECAST))
    out = await weather.forecast("Portland, Maine", days=2, units="imperial")
    assert out["location"] == "Portland, Maine, United States"
    assert fc.calls.last.request.url.params["latitude"] == "43.7"
    assert fc.calls.last.request.url.params["temperature_unit"] == "fahrenheit"
    assert out["current"]["conditions"] == "light snow"
    assert out["units"]["wind_speed"] == "mph"
    assert [d["conditions"] for d in out["daily"]] == ["light snow", "clear sky"]
    assert out["daily"][0]["precipitation_chance_percent"] == 80


@respx.mock
async def test_weather_backup_when_the_first_source_refuses() -> None:
    def entry(time: str, celsius: float, symbol: str, mm: float) -> dict[str, object]:
        instant = {"air_temperature": celsius, "relative_humidity": 50.0, "wind_speed": 10.0}
        after = {"summary": {"symbol_code": symbol}, "details": {"precipitation_amount": mm}}
        return {"time": time, "data": {"instant": {"details": instant}, "next_6_hours": after}}

    series = [
        entry("2026-01-10T18:00:00Z", 10.0, "clearsky_day", 0.0),
        entry("2026-01-11T17:00:00Z", 20.0, "lightssleetshowers_day", 1.5),
        entry("2026-01-11T23:00:00Z", 12.0, "cloudy", 0.5),
    ]
    respx.get(weather.GEOCODE).mock(return_value=httpx.Response(200, json=_PLACES))
    respx.get(weather.FORECAST).mock(return_value=httpx.Response(429))
    respx.get(weather.BACKUP).mock(
        return_value=httpx.Response(200, json={"properties": {"timeseries": series}})
    )
    out = await weather.forecast("Portland, Maine")
    assert out["source"].startswith("MET Norway")
    today, tomorrow = out["daily"]
    assert (today["day"], today["conditions"]) == ("today", "clear sky")
    assert tomorrow["conditions"] == "light sleet showers"
    assert (tomorrow["temperature_max"], tomorrow["temperature_min"]) == (20.0, 12.0)
    assert tomorrow["precipitation"] == 2.0 and tomorrow["wind_speed_max"] == 36.0


@respx.mock
async def test_weather_unknown_place() -> None:
    respx.get(weather.GEOCODE).mock(return_value=httpx.Response(200, json={}))
    with pytest.raises(SourceError, match="no place"):
        await weather.forecast("Atlantisville")


@respx.mock
async def test_weather_without_a_place_says_to_ask() -> None:
    geocode = respx.get(weather.GEOCODE).mock(return_value=httpx.Response(200, json=_PLACES))
    for vague in ["your location", "current location", "here", "user's city", "", "my area"]:
        with pytest.raises(SourceError, match="ask the user which city"):
            await weather.forecast(vague)
    assert not geocode.called
    # real places are still looked up, including ones with "city" in the name
    respx.get(weather.FORECAST).mock(return_value=httpx.Response(200, json=_FORECAST))
    for place in ["Portland, Maine", "Mexico City"]:
        await weather.forecast(place)
    assert geocode.call_count == 2


# --------------------------------------------------------------------------- wikipedia
@respx.mock
async def test_wikipedia_search_orders_results() -> None:
    respx.get("https://en.wikipedia.org/w/api.php").mock(
        return_value=httpx.Response(
            200,
            json={
                "query": {
                    "pages": [
                        {
                            "index": 2,
                            "title": "Gustave Eiffel",
                            "extract": "Engineer.",
                            "fullurl": "u2",
                        },
                        {
                            "index": 1,
                            "title": "Eiffel Tower",
                            "description": "Tower in Paris",
                            "extract": "The Eiffel Tower is a lattice tower.",
                            "fullurl": "u1",
                        },
                    ]
                }
            },
        )
    )
    out = await wikipedia.search("eiffel tower")
    assert [r["title"] for r in out["results"]] == ["Eiffel Tower", "Gustave Eiffel"]
    assert out["results"][0]["intro"].startswith("The Eiffel Tower")


@respx.mock
async def test_wikipedia_article_pages_and_missing() -> None:
    text = "Intro.\n\n\n\n== History ==\n" + "x" * 50
    api = respx.get("https://de.wikipedia.org/w/api.php")
    api.mock(
        return_value=httpx.Response(
            200, json={"query": {"pages": [{"title": "T", "extract": text, "fullurl": "u"}]}}
        )
    )
    out = await wikipedia.article("T", language="de", max_chars=20)
    assert out["content"] == "Intro.\n\n== History =" and out["next_start"] == 20
    api.mock(
        return_value=httpx.Response(
            200, json={"query": {"pages": [{"title": "T", "missing": True}]}}
        )
    )
    with pytest.raises(SourceError, match="wikipedia_search"):
        await wikipedia.article("T", language="de")


async def test_wikipedia_rejects_bad_language() -> None:
    with pytest.raises(SourceError, match="language code"):
        await wikipedia.search("x", language="evil.com/")


# --------------------------------------------------------------------------- papers
_ATOM = b"""<?xml version='1.0' encoding='UTF-8'?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/1706.03762v7</id>
    <title>Attention Is All
      You Need</title>
    <published>2017-06-12T17:57:34Z</published>
    <summary>  The dominant sequence transduction models...  </summary>
    <author><name>Ashish Vaswani</name></author>
    <author><name>Noam Shazeer</name></author>
    <arxiv:primary_category term="cs.CL"/>
  </entry>
</feed>"""


@pytest.fixture
def fresh_papers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(papers, "MIN_INTERVAL_S", 0.0)
    monkeypatch.setattr(papers, "_busy_until", 0.0)
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)


def test_arxiv_queries_skip_stopwords() -> None:
    assert papers.build_queries("Attention is all you need") == [
        'ti:"Attention is all you need"',
        "all:attention AND all:need",
    ]


@respx.mock
async def test_paper_search_uses_arxiv(fresh_papers: None) -> None:
    respx.get(papers.ARXIV_API).mock(return_value=httpx.Response(200, content=_ATOM))
    out = await papers.search("attention is all you need")
    assert out["source"] == "arXiv"
    p = out["results"][0]
    assert p["id"] == "arXiv:1706.03762v7" and p["title"] == "Attention Is All You Need"
    assert p["authors"] == ["Ashish Vaswani", "Noam Shazeer"] and p["venue"] == "arXiv (cs.CL)"
    assert p["url"] == "https://arxiv.org/abs/1706.03762v7"


@respx.mock
async def test_paper_search_falls_back_to_openalex(fresh_papers: None) -> None:
    arxiv = respx.get(papers.ARXIV_API).mock(return_value=httpx.Response(429))
    openalex = respx.get(papers.OPENALEX_API).mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "https://openalex.org/W1",
                        "doi": "https://doi.org/10.48550/arxiv.1706.03762",
                        "display_name": "Attention Is All You Need",
                        "publication_date": "2017-06-12",
                        "authorships": [{"author": {"display_name": "Ashish Vaswani"}}],
                        "cited_by_count": 100,
                        "abstract_inverted_index": {"models": [1], "The": [0], "dominate": [2]},
                    }
                ]
            },
        )
    )
    out = await papers.search("1706.03762")
    assert out["source"] == "OpenAlex" and "rate-limiting" in out["note"]
    assert openalex.calls.last.request.url.params["filter"] == "doi:10.48550/arxiv.1706.03762"
    p = out["results"][0]
    assert p["id"] == "arXiv:1706.03762" and p["abstract"] == "The models dominate"
    assert p["pdf_url"] == "https://arxiv.org/pdf/1706.03762"
    # arXiv is skipped for a while after refusing
    await papers.search("transformers")
    assert arxiv.call_count == 1 and openalex.call_count == 2


@respx.mock
async def test_paper_search_reports_when_both_fail(fresh_papers: None) -> None:
    respx.get(papers.ARXIV_API).mock(return_value=httpx.Response(503))
    respx.get(papers.OPENALEX_API).mock(return_value=httpx.Response(429))
    with pytest.raises(SourceError, match="both refused"):
        await papers.search("anything")


# --------------------------------------------------------------------------- youtube
@pytest.mark.parametrize(
    "video",
    [
        "dQw4w9WgXcQ",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s",
        "https://youtu.be/dQw4w9WgXcQ?si=abc",
        "youtube.com/shorts/dQw4w9WgXcQ",
        "https://m.youtube.com/embed/dQw4w9WgXcQ",
    ],
)
def test_youtube_video_id(video: str) -> None:
    assert youtube.video_id(video) == "dQw4w9WgXcQ"


def test_youtube_rejects_other_urls() -> None:
    with pytest.raises(SourceError):
        youtube.video_id("https://evil.example/watch?v=dQw4w9WgXcQ")


async def test_youtube_transcript_adds_minute_marks(monkeypatch: pytest.MonkeyPatch) -> None:
    class S:
        def __init__(self, start: float, text: str) -> None:
            self.start, self.text = start, text

    snippets = [S(0, "hello"), S(30, "there"), S(65, "next\nminute"), S(3700, "late")]
    monkeypatch.setattr(youtube, "_fetch", lambda vid, langs: (snippets, "en", True))
    out = await youtube.transcript("dQw4w9WgXcQ")
    assert out["content"] == "[0:00] hello there \n[1:05] next minute \n[1:01:40] late"
    assert out["auto_generated"] is True and out["next_start"] is None


# --------------------------------------------------------------------------- sandbox
@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    (ws / "reports").mkdir(parents=True)
    (ws / "reports" / "sales.csv").write_text(
        "region,product,amount\nnorth,a,10\nsouth,b,25.5\nnorth,c,7\nwest,a,12\n"
    )
    (tmp_path / "secret.txt").write_text("top secret")
    return ws


async def test_sandbox_runs_code_and_reads_workspace(workspace: Path) -> None:
    sb = Sandbox(workspace, max_seconds=5)
    try:
        out = await sb.run("import statistics\nprint('hi')\nstatistics.mean([1, 2, 6])")
        assert out == {"result": "3", "output": "hi\n", "output_truncated": False}
        out = await sb.run(
            "import csv\nrows = list(csv.DictReader(open('reports/sales.csv')))\n"
            "sum(float(r['amount']) for r in rows)"
        )
        assert out["result"] == "54.5"
        absolute = await sb.run(f"open('{workspace}/reports/sales.csv').readline()")
        assert "region" in absolute["result"]
    finally:
        await sb.close()


@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("open('reports/new.txt', 'w').write('x')", "Read-only"),
        ("open('../secret.txt').read()", "Permission"),
        ("open('/etc/passwd').read()", "Permission"),
        ("import os\nos.environ['HOME']", "not supported"),
        ("import socket", "ModuleNotFoundError"),
        ("while True:\n    pass", "TimeoutError"),
        ("x = 'a' * (10 ** 10)", "MemoryError"),
        ("def f(:\n  pass", "SyntaxError"),
        ("print('before')\n1 / 0", "Output before the error:\nbefore"),
    ],
)
async def test_sandbox_contains_code(workspace: Path, code: str, error: str) -> None:
    sb = Sandbox(workspace, max_seconds=1, max_memory_mb=64)
    try:
        with pytest.raises(SandboxError, match=error):
            await sb.run(code)
        assert (await sb.run("1 + 1"))["result"] == "2"  # the pool recovers
    finally:
        await sb.close()
    assert not (workspace / "reports" / "new.txt").exists()


async def test_sandbox_caps_output(workspace: Path) -> None:
    sb = Sandbox(workspace)
    try:
        out = await sb.run("for i in range(10000):\n    print('line', i)")
        assert out["output_truncated"] and len(out["output"]) == 20_000
    finally:
        await sb.close()


# --------------------------------------------------------------------------- data files
@pytest.fixture
def data(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> DataFiles:
    monkeypatch.chdir(workspace)  # the analysis server runs from the workspace
    return DataFiles(workspace, timeout_s=10)


async def test_describe_data_file(data: DataFiles, workspace: Path) -> None:
    out = await data.describe("reports/sales.csv")
    assert out["row_count"] == 4 and out["sql_source"] == "'reports/sales.csv'"
    assert [c["name"] for c in out["columns"]] == ["region", "product", "amount"]
    assert out["sample_rows"][0] == ["north", "a", 10.0]
    # an absolute path inside the workspace works too
    assert (await data.describe(str(workspace / "reports/sales.csv")))["row_count"] == 4


async def test_query_data_files(data: DataFiles) -> None:
    out = await data.query(
        "SELECT region, sum(amount) AS total FROM 'reports/sales.csv' "
        "GROUP BY region ORDER BY total DESC;"
    )
    assert out["columns"] == ["region", "total"]
    assert out["rows"] == [["south", 25.5], ["north", 17.0], ["west", 12.0]]
    limited = await data.query("SELECT * FROM range(10)", max_rows=3)
    assert limited["row_count"] == 3 and limited["truncated"] is True
    assert (await data.query("SUMMARIZE SELECT * FROM 'reports/sales.csv'"))["row_count"] == 3


@pytest.mark.parametrize(
    ("sql", "error"),
    [
        ("COPY (SELECT 1) TO 'out.csv'", "COPY statements are not allowed"),
        ("CREATE TABLE t AS SELECT 1", "CREATE statements are not allowed"),
        ("SELECT 1; SELECT 2", "exactly one"),
        ("ATTACH 'x.db'", "not allowed"),
        ("SET enable_external_access = true", "not allowed"),
        ("SELECT * FROM read_csv('/etc/passwd')", "Permission"),
        ("SELECT * FROM read_csv('../secret.txt')", "Permission"),
        ("SELECT * FROM read_csv('reports/../../secret.txt')", "Permission"),
        ("SELECT * FROM 'https://example.com/data.csv'", "Permission"),
        ("SELEC 1", "syntax error"),
    ],
)
async def test_query_data_files_refuses(data: DataFiles, sql: str, error: str) -> None:
    with pytest.raises(DataError, match=error):
        await data.query(sql)


async def test_describe_refuses_outside_and_missing(data: DataFiles, workspace: Path) -> None:
    with pytest.raises(DataError, match="outside the workspace"):
        await data.describe(str(workspace.parent / "secret.txt"))
    with pytest.raises(DataError, match="outside the workspace"):
        await data.describe("../secret.txt")
    with pytest.raises(DataError, match="no file"):
        await data.describe("reports/missing.csv")


async def test_query_times_out(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(workspace)
    slow = DataFiles(workspace, timeout_s=0.5)
    with pytest.raises(DataError, match="longer than"):
        await slow.query("SELECT count(*) FROM range(100000000000) a")


# --------------------------------------------------------------------------- servers
async def test_new_servers_list_read_only_tools() -> None:
    from nexus_core.analysis_server import mcp as analysis
    from nexus_core.maps_server import mcp as maps_server
    from nexus_core.reports_server import mcp as reports_server
    from nexus_core.research_server import mcp as research
    from nexus_core.server import mcp as core

    expected = {
        core: {"calculate", "convert_units", "convert_currency", "weather"},
        research: {"wikipedia_search", "wikipedia_article", "paper_search", "youtube_transcript"},
        analysis: {"run_python", "describe_data_file", "query_data_files"},
        maps_server: {"place_search", "nearby_places", "directions"},
    }
    async with Client(reports_server) as c:  # adds files: not read-only, never destructive
        tools = {t.name: t for t in (await c.list_tools()).tools}
        assert {"make_chart", "write_spreadsheet", "write_document"} <= set(tools)
        assert all(t.annotations.destructive_hint is False for t in tools.values())
    for server, names in expected.items():
        async with Client(server) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            assert names <= set(tools)
            for name in names:
                assert tools[name].annotations.read_only_hint is True, name
        async with Client(core) as c:
            r = await c.call_tool("calculate", {"expression": "6 * 7"})
            assert not r.is_error and r.structured_content["result"] == 42
            bad = await c.call_tool("calculate", {"expression": "open('x')"})
            assert bad.is_error
