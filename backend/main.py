from contextlib import contextmanager
from math import asin, cos, radians, sin, sqrt
from pathlib import Path
import sqlite3
from typing import Iterator, Literal
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from ai_engine.verifier import verify_before_after


class ReportIssueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    category: str
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    compass_bearing: float = Field(ge=0, le=360)
    description: str


class MasterTicket(BaseModel):
    id: str
    category: str
    latitude: float
    longitude: float
    compass_bearing: float
    description: str
    report_count: int
    priority: Literal["NORMAL", "MEDIUM", "HIGH"]
    status: Literal["OPEN", "VERIFIED_CLOSED"]


class ResolutionVerificationResponse(BaseModel):
    ticket: MasterTicket
    verified: bool
    scene_similarity_score: float
    defect_reduction_percent: float
    reason: str


app = FastAPI(title="Geo-Spatial Civic Auditing & Deduplication Engine")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def serve_frontend() -> FileResponse:
    return FileResponse("frontend/index.html")


EARTH_RADIUS_METERS = 6_371_000
DEDUPLICATION_RADIUS_METERS = 15
RESOLUTION_RADIUS_METERS = 10
MAX_BEARING_DIFFERENCE_DEGREES = 35

DATABASE_PATH = Path(__file__).resolve().parent.parent / "civic_auditor.db"


@contextmanager
def _connect_database() -> Iterator[sqlite3.Connection]:
    """Open a short-lived SQLite connection and always close it."""
    connection = sqlite3.connect(DATABASE_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_database() -> None:
    """Create the master-ticket table the first time the backend starts."""
    with _connect_database() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tickets (
                id TEXT PRIMARY KEY,
                category TEXT NOT NULL,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                compass_bearing REAL NOT NULL,
                description TEXT NOT NULL,
                report_count INTEGER NOT NULL,
                priority TEXT NOT NULL,
                status TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_tickets_category_status
            ON tickets (category, status)
            """
        )


def _ticket_from_row(row: sqlite3.Row) -> MasterTicket:
    """Convert a SQLite result row into the API's ticket model."""
    return MasterTicket(**dict(row))


initialize_database()


def haversine_distance_meters(
    latitude_a: float,
    longitude_a: float,
    latitude_b: float,
    longitude_b: float,
) -> float:
    """Return the great-circle distance between two coordinates in meters."""
    latitude_delta = radians(latitude_b - latitude_a)
    longitude_delta = radians(longitude_b - longitude_a)
    latitude_a_radians = radians(latitude_a)
    latitude_b_radians = radians(latitude_b)

    haversine = (
        sin(latitude_delta / 2) ** 2
        + cos(latitude_a_radians)
        * cos(latitude_b_radians)
        * sin(longitude_delta / 2) ** 2
    )
    return 2 * EARTH_RADIUS_METERS * asin(sqrt(min(1.0, haversine)))


def bearing_difference_degrees(bearing_a: float, bearing_b: float) -> float:
    """Return the smallest angular difference, accounting for north wrap-around."""
    return abs((bearing_a - bearing_b + 180) % 360 - 180)


def priority_for_report_count(report_count: int) -> Literal["NORMAL", "MEDIUM", "HIGH"]:
    if report_count >= 3:
        return "HIGH"
    if report_count == 2:
        return "MEDIUM"
    return "NORMAL"


@app.post("/report-issue", response_model=MasterTicket)
def report_issue(request: ReportIssueRequest) -> MasterTicket:
    with _connect_database() as connection:
        # Lock writes while finding a match, so simultaneous reports cannot
        # create duplicate master tickets for the same nearby issue.
        connection.execute("BEGIN IMMEDIATE")
        nearby_rows = connection.execute(
            """
            SELECT *
            FROM tickets
            WHERE status = ? AND category = ?
            """,
            ("OPEN", request.category),
        ).fetchall()
        nearby_tickets = [_ticket_from_row(row) for row in nearby_rows]
        matching_ticket = min(
            (
                ticket
                for ticket in nearby_tickets
                if haversine_distance_meters(
                    request.latitude,
                    request.longitude,
                    ticket.latitude,
                    ticket.longitude,
                )
                <= DEDUPLICATION_RADIUS_METERS
            ),
            key=lambda ticket: haversine_distance_meters(
                request.latitude,
                request.longitude,
                ticket.latitude,
                ticket.longitude,
            ),
            default=None,
        )

        if matching_ticket is not None:
            matching_ticket.report_count += 1
            matching_ticket.priority = priority_for_report_count(
                matching_ticket.report_count
            )
            connection.execute(
                """
                UPDATE tickets
                SET report_count = ?, priority = ?
                WHERE id = ?
                """,
                (
                    matching_ticket.report_count,
                    matching_ticket.priority,
                    matching_ticket.id,
                ),
            )
            return matching_ticket

        ticket = MasterTicket(
            id=str(uuid4()),
            category=request.category,
            latitude=request.latitude,
            longitude=request.longitude,
            compass_bearing=request.compass_bearing,
            description=request.description,
            report_count=1,
            priority="NORMAL",
            status="OPEN",
        )
        connection.execute(
            """
            INSERT INTO tickets (
                id, category, latitude, longitude, compass_bearing,
                description, report_count, priority, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ticket.id,
                ticket.category,
                ticket.latitude,
                ticket.longitude,
                ticket.compass_bearing,
                ticket.description,
                ticket.report_count,
                ticket.priority,
                ticket.status,
            ),
        )
        return ticket


@app.post(
    "/verify-resolution/{ticket_id}",
    response_model=ResolutionVerificationResponse,
)
async def verify_resolution(
    ticket_id: str,
    contractor_latitude: float = Form(..., ge=-90, le=90),
    contractor_longitude: float = Form(..., ge=-180, le=180),
    contractor_bearing: float = Form(..., ge=0, le=360),
    before_image: UploadFile = File(...),
    after_image: UploadFile = File(...),
) -> ResolutionVerificationResponse:
    with _connect_database() as connection:
        row = connection.execute(
            "SELECT * FROM tickets WHERE id = ?", (ticket_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Ticket not found")
    ticket = _ticket_from_row(row)

    distance = haversine_distance_meters(
        ticket.latitude,
        ticket.longitude,
        contractor_latitude,
        contractor_longitude,
    )
    if distance > RESOLUTION_RADIUS_METERS:
        raise HTTPException(
            status_code=400,
            detail=(
                "Contractor is too far from the ticket location "
                f"({distance:.2f} meters; maximum is "
                f"{RESOLUTION_RADIUS_METERS} meters)"
            ),
        )

    bearing_difference = bearing_difference_degrees(
        ticket.compass_bearing, contractor_bearing
    )
    if bearing_difference > MAX_BEARING_DIFFERENCE_DEGREES:
        raise HTTPException(
            status_code=400,
            detail=(
                "Contractor bearing does not match the ticket "
                f"({bearing_difference:.2f} degrees; maximum is "
                f"{MAX_BEARING_DIFFERENCE_DEGREES} degrees)"
            ),
        )

    before_bytes = await before_image.read()
    after_bytes = await after_image.read()
    verification = await run_in_threadpool(
        verify_before_after, before_bytes, after_bytes
    )
    if not verification["verified"]:
        raise HTTPException(status_code=400, detail=verification)

    with _connect_database() as connection:
        connection.execute(
            "UPDATE tickets SET status = ? WHERE id = ?",
            ("VERIFIED_CLOSED", ticket_id),
        )
        updated_row = connection.execute(
            "SELECT * FROM tickets WHERE id = ?", (ticket_id,)
        ).fetchone()
    if updated_row is None:
        raise HTTPException(status_code=404, detail="Ticket not found")

    return ResolutionVerificationResponse(
        ticket=_ticket_from_row(updated_row),
        verified=True,
        scene_similarity_score=verification["scene_similarity_score"],
        defect_reduction_percent=verification["defect_reduction_percent"],
        reason=verification["reason"],
    )


@app.get("/tickets", response_model=list[MasterTicket])
def get_tickets() -> list[MasterTicket]:
    with _connect_database() as connection:
        rows = connection.execute(
            """
            SELECT *
            FROM tickets
            ORDER BY
                CASE priority
                    WHEN 'HIGH' THEN 0
                    WHEN 'MEDIUM' THEN 1
                    ELSE 2
                END,
                report_count DESC
            """
        ).fetchall()
    return [_ticket_from_row(row) for row in rows]
