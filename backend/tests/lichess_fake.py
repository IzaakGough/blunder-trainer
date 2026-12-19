"""A fake Lichess games-export endpoint serving the recorded fixture (no network)."""

import json
from pathlib import Path
from typing import Any

import httpx2 as httpx

from app.importers.lichess import LichessImporter

FIXTURE = Path(__file__).parent / "fixtures" / "lichess_games.ndjson"
USERNAME = "test_player"


def load_fixture() -> list[dict[str, Any]]:
    return [json.loads(line) for line in FIXTURE.read_text().splitlines() if line.strip()]


class FakeLichess:
    """Applies the server-side filters Lichess documents (since/until/perfType/rated/max)."""

    def __init__(self, games: list[dict[str, Any]] | None = None, status: int = 200):
        self.games = games if games is not None else load_fixture()
        self.status = status
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "nope"})
        p = request.url.params
        games = sorted(self.games, key=lambda g: g["createdAt"], reverse=True)
        if "since" in p:
            games = [g for g in games if g["createdAt"] >= int(p["since"])]
        if "until" in p:
            games = [g for g in games if g["createdAt"] <= int(p["until"])]
        if "perfType" in p:
            perfs = p["perfType"].split(",")
            games = [g for g in games if g["perf"] in perfs]
        if "rated" in p:
            games = [g for g in games if g["rated"] == (p["rated"] == "true")]
        if "max" in p:
            games = games[: int(p["max"])]
        body = "".join(json.dumps(g) + "\n" for g in games)
        return httpx.Response(200, text=body, headers={"Content-Type": "application/x-ndjson"})

    def importer(self) -> LichessImporter:
        client = httpx.Client(transport=httpx.MockTransport(self.handler))
        return LichessImporter(client=client, base_url="https://lichess.test")
