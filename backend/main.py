from math import asin, cos, radians, sin, sqrt
from threading import RLock
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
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

EARTH_RADIUS_METERS = 6_371_000
DEDUPLICATION_RADIUS_METERS = 15
RESOLUTION_RADIUS_METERS = 10
MAX_BEARING_DIFFERENCE_DEGREES = 35

_tickets: dict[str, MasterTicket] = {}
_tickets_lock = RLock()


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
    with _tickets_lock:
        nearby_tickets = (
            ticket
            for ticket in _tickets.values()
            if ticket.status == "OPEN" and ticket.category == request.category
        )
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
        _tickets[ticket.id] = ticket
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
    with _tickets_lock:
        ticket = _tickets.get(ticket_id)
        if ticket is None:
            raise HTTPException(status_code=404, detail="Ticket not found")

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

    with _tickets_lock:
        ticket.status = "VERIFIED_CLOSED"
        return ResolutionVerificationResponse(
            ticket=ticket,
            verified=True,
            scene_similarity_score=verification["scene_similarity_score"],
            defect_reduction_percent=verification["defect_reduction_percent"],
            reason=verification["reason"],
        )


@app.get("/tickets", response_model=list[MasterTicket])
def get_tickets() -> list[MasterTicket]:
    priority_order = {"HIGH": 0, "MEDIUM": 1, "NORMAL": 2}
    with _tickets_lock:
        return sorted(
            _tickets.values(),
            key=lambda ticket: (
                priority_order[ticket.priority],
                -ticket.report_count,
            ),
        )
