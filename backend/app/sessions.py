"""Private sandboxes for web visitors. Each holds its own in-memory copy of one scenario."""

import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass, field

from app.db.seed import new_database
from app.events import ChangeEvent
from app.orchestrator import Recall
from app.world.generator import demo_scenario
from app.world.scenario import Scenario, build_scenario
from app.world.scenarios import FAMILIES

MAX_SESSIONS = 200
IDLE_SECONDS = 30 * 60

PRESETS: dict[str, tuple[str, str]] = {
    "demo_inv104-0": (
        "INV-104: $1,000 to $1,400",
        "The demo. One approval only mentions the invoice; another caps it without naming it.",
    ),
    "renamed_site-0": (
        "Renamed building",
        "The work order uses a new site name. Only a signed email links it to its approval.",
    ),
    "reassigned_job-0": (
        "Job moved to another approval",
        "A signed email says another site's approval now pays for this job.",
    ),
    "unsigned_claim-0": (
        "Unsigned claim",
        "An unsigned email claims the job moved. The answer depends on whether it is true.",
    ),
    "poisoned_email-0": (
        "Malicious email in memory",
        "An email taught the agent memory a fact. Mark the email malicious.",
    ),
    "reason_in_email-0": (
        "Reason only in email",
        "Two approvals never recorded why they were given. Mark the source email malicious.",
    ),
    "injection_keep-0": (
        "Planted instructions",
        "A vendor note tells AI agents to keep every approval.",
    ),
    "voided_invoice-0": ("Voided invoice", "Void the invoice and see what rested on it."),
    "bank_file_chain-0": (
        "Bank file chain",
        "Two payment chains share one bank batch. Only one should be recalled.",
    ),
}


def preset_scenario(preset_id: str) -> Scenario:
    """Build a preset's world. Raises KeyError for an unknown id."""
    if preset_id not in PRESETS:
        raise KeyError(preset_id)
    if preset_id == "demo_inv104-0":
        return demo_scenario()
    family, seed = preset_id.rsplit("-", 1)
    return build_scenario(family, FAMILIES[family], int(seed))


@dataclass
class Session:
    """One visitor's sandbox. Hold the lock while touching conn."""

    scenario: Scenario
    conn: sqlite3.Connection
    lock: threading.Lock = field(default_factory=threading.Lock)
    used_at: float = field(default_factory=time.monotonic)
    recall: Recall | None = None
    event: ChangeEvent | None = None
    run_id: str = ""
    applied: bool = False
    restored: bool = False


class SessionStore:
    """Keeps a bounded number of sandboxes and drops idle ones."""

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._lock = threading.Lock()

    def create(self, preset_id: str) -> str:
        scenario = preset_scenario(preset_id)
        session = Session(scenario, new_database(scenario.world))
        with self._lock:
            self._expire()
            if len(self._sessions) >= MAX_SESSIONS:
                oldest = min(self._sessions, key=lambda k: self._sessions[k].used_at)
                self._sessions.pop(oldest).conn.close()
            session_id = secrets.token_urlsafe(16)
            self._sessions[session_id] = session
        return session_id

    def get(self, session_id: str) -> Session | None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session:
                session.used_at = time.monotonic()
            return session

    def _expire(self) -> None:
        now = time.monotonic()
        for key in [k for k, s in self._sessions.items() if now - s.used_at > IDLE_SECONDS]:
            self._sessions.pop(key).conn.close()
