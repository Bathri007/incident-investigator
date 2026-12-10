"""Past-incident memory: what went wrong before, and what fixed it.

Two stores with the same interface:
- JsonIncidentStore: a JSON file (default for local runs, tests and replay demos)
- PgIncidentStore:   Postgres + pgvector (used by the Docker Compose stack)

The agent searches by symptoms and gets the most similar past incidents.
During evals, every incident with the same answer as the scenario under test
(same root-cause service and fault type) is hidden, so the agent cannot simply
remember the answer. It can still learn from similar incidents elsewhere.
"""

import json
import uuid
from abc import ABC, abstractmethod
from datetime import UTC, datetime
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from memory.embed import cosine, embed

SEED_FILE = Path(__file__).parent / "seed_incidents.yaml"


class PastIncident(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    title: str
    symptoms: str
    root_cause_service: str
    fault_type: str
    root_cause: str
    fix: str = ""
    outcome: str = ""
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    # Only set for incidents that came from an eval scenario (used to exclude them).
    scenario_id: str = ""

    @property
    def label(self) -> str:
        return f"{self.root_cause_service}/{self.fault_type}"

    def search_text(self) -> str:
        return f"{self.title}. {self.symptoms}"


class Match(BaseModel):
    incident: PastIncident
    score: float


class IncidentStore(ABC):
    @abstractmethod
    def add(self, incident: PastIncident) -> None: ...

    @abstractmethod
    def all(self) -> list[PastIncident]: ...

    def search(self, symptoms: str, k: int = 3, exclude_label: str = "") -> list[Match]:
        """exclude_label is "service/fault_type"; matching incidents are hidden."""
        query = embed(symptoms)
        matches = [
            Match(incident=i, score=round(cosine(query, embed(i.search_text())), 3))
            for i in self.all()
            if not (exclude_label and i.label == exclude_label)
        ]
        matches.sort(key=lambda m: m.score, reverse=True)
        return [m for m in matches[:k] if m.score > 0.05]


class MemoryIncidentStore(IncidentStore):
    def __init__(self, incidents: list[PastIncident] | None = None) -> None:
        self.incidents = list(incidents or [])

    def add(self, incident: PastIncident) -> None:
        self.incidents.append(incident)

    def all(self) -> list[PastIncident]:
        return list(self.incidents)


class JsonIncidentStore(MemoryIncidentStore):
    def __init__(self, path: Path) -> None:
        self.path = path
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        super().__init__([PastIncident.model_validate(d) for d in data])

    def add(self, incident: PastIncident) -> None:
        super().add(incident)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = [i.model_dump() for i in self.incidents]
        self.path.write_text(json.dumps(payload, indent=1), encoding="utf-8")


class PgIncidentStore(IncidentStore):
    """Postgres + pgvector. Ranking happens in SQL with the cosine distance operator."""

    def __init__(self, dsn: str) -> None:
        import psycopg

        self.conn = psycopg.connect(dsn, autocommit=True)
        with self.conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS past_incidents ("
                " id text PRIMARY KEY, scenario_id text NOT NULL DEFAULT '',"
                " data jsonb NOT NULL, embedding vector(256) NOT NULL)"
            )

    @staticmethod
    def _vec(text: str) -> str:
        return "[" + ",".join(f"{v:.6f}" for v in embed(text)) + "]"

    def add(self, incident: PastIncident) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                "INSERT INTO past_incidents (id, scenario_id, data, embedding)"
                " VALUES (%s, %s, %s, %s::vector) ON CONFLICT (id) DO NOTHING",
                (
                    incident.id,
                    incident.scenario_id,
                    incident.model_dump_json(),
                    self._vec(incident.search_text()),
                ),
            )

    def all(self) -> list[PastIncident]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT data FROM past_incidents")
            return [PastIncident.model_validate(row[0]) for row in cur.fetchall()]

    def search(self, symptoms: str, k: int = 3, exclude_label: str = "") -> list[Match]:
        with self.conn.cursor() as cur:
            cur.execute(
                "SELECT data, 1 - (embedding <=> %s::vector) AS score FROM past_incidents"
                " WHERE (data->>'root_cause_service') || '/' || (data->>'fault_type') <> %s"
                " ORDER BY embedding <=> %s::vector LIMIT %s",
                (self._vec(symptoms), exclude_label, self._vec(symptoms), k),
            )
            rows = cur.fetchall()
        return [
            Match(incident=PastIncident.model_validate(data), score=round(float(score), 3))
            for data, score in rows
            if score > 0.05
        ]


def load_seed() -> list[PastIncident]:
    data = yaml.safe_load(SEED_FILE.read_text(encoding="utf-8"))
    return [PastIncident.model_validate(d) for d in data]


def seeded_memory_store() -> MemoryIncidentStore:
    return MemoryIncidentStore(load_seed())


def open_store(database_url: str = "", json_path: Path | None = None) -> IncidentStore:
    """Postgres when a postgres URL is given, else a JSON file seeded on first use."""
    if database_url.startswith("postgres"):
        store: IncidentStore = PgIncidentStore(database_url)
    else:
        path = json_path or Path(__file__).parent / "data" / "incidents.json"
        store = JsonIncidentStore(path)
    if not store.all():
        for incident in load_seed():
            store.add(incident)
    return store
