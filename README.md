# Geo-Spatial Civic Auditor

A small, full-stack civic issue reporting and repair verification project. Citizens
can report potholes, garbage, streetlight, and drainage issues with a location and
description. Nearby open reports in the same category are grouped into one master
ticket. Contractors submit GPS, compass, and before/after photos to verify a repair.

The project is intentionally built from familiar components: plain HTML, CSS, and
JavaScript; FastAPI; SQLite; and basic OpenCV operations. It is designed to be easy
to run locally, inspect, and explain.

## What it does

- **Persistent ticket storage:** master tickets, report counts, priorities, and
  statuses are stored in the root-level `civic_auditor.db` SQLite database.
- **15-meter deduplication:** the backend uses the Haversine formula to find the
  closest open ticket in the same category within 15 meters.
- **Automatic priority:** one report is `NORMAL`, two are `MEDIUM`, and three or
  more are `HIGH`.
- **GPS and compass lock:** a repair can only be verified within 10 meters of the
  ticket's original coordinates and within 35 degrees of its recorded bearing.
- **Photo verification:** ORB background keypoint matches compare the street scene;
  Canny edge density checks whether the center region becomes at least 25% smoother.
- **Responsive browser interface:** citizens can submit reports, contractors can
  submit repair evidence, and anyone can browse the live master-ticket dashboard.

## System architecture

```mermaid
flowchart TD
    Citizen["Citizen"] -->|category, coordinates, bearing, description| Frontend["frontend/index.html"]
    Contractor["Contractor"] -->|GPS, compass, before/after photos| Frontend
    Frontend -->|POST /report-issue| Backend["backend/main.py<br/>FastAPI"]
    Frontend -->|GET /tickets| Backend
    Frontend -->|POST /verify-resolution/{ticket_id}| Backend

    Backend -->|persist and retrieve tickets| SQLite[("civic_auditor.db<br/>SQLite")]
    Backend -->|15m Haversine deduplication<br/>10m GPS + 35° compass lock| Rules["Ticket and location checks"]
    Backend -->|photo bytes| Verifier["ai_engine/verifier.py<br/>OpenCV + NumPy"]
    Verifier -->|ORB background similarity<br/>Canny center-edge reduction| Result["Verification result"]
    Rules --> Result
    Result -->|verified status and scores| Backend
    Backend -->|JSON response| Frontend
```

### Request flow

1. The browser sends a JSON report to `POST /report-issue`. The backend compares
   it with open tickets of the same category, merges it into the closest match
   within 15 meters, or inserts a new SQLite row.
2. The dashboard requests `GET /tickets`; the backend returns rows ordered by
   priority and then report count.
3. For a resolution, the browser sends multipart form data to
   `POST /verify-resolution/{ticket_id}`. The backend checks GPS and bearing,
   then calls the image verifier. It updates the SQLite status only after both
   image checks pass.

## Requirements

- Python 3.10 or newer
- A modern browser
- A device with GPS/compass for sensor autofill (manual coordinates can be used
  on a laptop)

The project uses the dependencies in [`requirements.txt`](requirements.txt).
SQLite is included with Python and needs no separate server installation.

## Run locally

From the repository root, create and activate a virtual environment:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Start the FastAPI backend:

```powershell
python -m uvicorn backend.main:app --reload
```

The API and interactive OpenAPI page are available at:

- API base URL: `http://127.0.0.1:8000`
- Swagger UI: `http://127.0.0.1:8000/docs`

In a second terminal, serve the frontend from the repository root:

```powershell
py -m http.server 5500 --directory frontend
```

Open [http://127.0.0.1:5500](http://127.0.0.1:5500). Using localhost allows
browsers to offer device geolocation and compass features when supported. The
coordinate fields remain editable if sensors are unavailable.

The SQLite database is created automatically as `civic_auditor.db` in the
repository root. It is ignored by Git and retains tickets across backend restarts.

## API summary

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/report-issue` | Create or merge a civic issue report (JSON). |
| `POST` | `/verify-resolution/{ticket_id}` | Verify a repair (multipart GPS, bearing, and image fields). |
| `GET` | `/tickets` | List master tickets by priority and report count. |

## Example resume bullets

- Built a full-stack civic issue auditing application with a responsive vanilla
  JavaScript interface and FastAPI backend, persisting master tickets in SQLite.
- Implemented Haversine-based 15-meter report deduplication, automatic priority
  escalation, and GPS/compass checks for contractor repair verification.
- Developed an OpenCV before/after photo verifier using ORB scene matching and
  Canny edge-density reduction, with clear verification scores and outcomes.
