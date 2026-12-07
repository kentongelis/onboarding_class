# Project & Task Export API

A small FastAPI service that lets users export their projects and tasks as a JSON file, for **backup or migrating to another tool**.

The original spec was vague ("users can export project and task data"), so these decisions were made up front:

| Question | Decision |
|---|---|
| Why do users export? | Backup / migration, so the export must be complete and re-importable |
| Format | JSON (v1 only) |
| Interface | REST API (FastAPI) |
| Size | Small; the file is built and returned in the request (no background jobs) |

## Setup

Requires Python 3.10+.

```bash
cd vague_spec
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Run

```bash
uvicorn app.main:app --reload
```

Then open http://localhost:8000/docs for interactive Swagger docs.

The app starts with sample data (4 projects, 7 tasks) held in memory. Restarting the server resets it.

## Endpoints

| Method | Path | Description |
|---|---|---|
| GET | `/export` | Download projects and their tasks as a JSON file |
| GET | `/projects/{id}/export` | Download one project and its tasks |
| GET | `/projects` | List all projects (including archived) |
| GET | `/projects/{id}/tasks` | List a project's tasks |

### `/export` query parameters

| Parameter | Type | Default | Description |
|---|---|---|---|
| `project_id` | int | none | Only export this project |
| `status` | `todo` \| `in_progress` \| `done` | none | Only include tasks with this status |
| `include_archived` | bool | `false` | Include archived projects |

`/projects/{id}/export` accepts `status`.

### Filter rules

- Archived projects are left out unless `include_archived=true`, **except** when a project is requested by id. Asking for a specific project always exports it.
- The `status` filter only removes tasks. Every selected project still appears, with an empty `tasks` list if nothing matches.

### Errors

| Status | When |
|---|---|
| 404 | The project id doesn't exist |
| 422 | A parameter is invalid, e.g. `status=finished` |

## Examples

```bash
# Everything except archived projects; saves as export_<timestamp>.json
curl -OJ "http://localhost:8000/export"

# Full backup, including archived projects
curl -OJ "http://localhost:8000/export?include_archived=true"

# Only finished tasks
curl -OJ "http://localhost:8000/export?status=done"

# One project; saves as project_1_export_<timestamp>.json
curl -OJ "http://localhost:8000/projects/1/export"
```

`-O` saves the response to a file and `-J` uses the filename from the server's `Content-Disposition` header.

## Export format

```json
{
  "schema_version": "1.0",
  "exported_at": "2026-11-16T19:38:20Z",
  "filters": {
    "project_id": null,
    "status": "done",
    "include_archived": false
  },
  "counts": { "projects": 3, "tasks": 2 },
  "projects": [
    {
      "id": 1,
      "name": "Website Redesign",
      "description": "Refresh the marketing site.",
      "archived": false,
      "created_at": "2026-09-01T09:00:00Z",
      "updated_at": "2026-11-10T09:00:00Z",
      "tasks": [
        {
          "id": 1,
          "project_id": 1,
          "title": "Draft new homepage copy",
          "description": "",
          "status": "done",
          "priority": "high",
          "assignee": "alex",
          "due_date": null,
          "tags": ["content"],
          "created_at": "2026-09-02T09:00:00Z",
          "updated_at": "2026-09-20T09:00:00Z"
        }
      ]
    }
  ]
}
```

| Field | Purpose |
|---|---|
| `schema_version` | Lets a future importer recognise and handle older backup formats |
| `exported_at` | When the file was made (UTC) |
| `filters` | What was asked for, so a partial export isn't mistaken for a full backup |
| `counts` | Quick check that the file is complete |
| `projects[].tasks` | Tasks are nested under their project so the relationship is kept |

All timestamps are UTC ISO-8601. Dates (`due_date`) are `YYYY-MM-DD`.

## Tests

```bash
pytest
```

22 tests cover the filters, document integrity (counts, nesting, empty results), a JSON round-trip, download headers, error codes, and the exporter on its own without HTTP.

## Project layout

```
vague_spec/
  app/
    models.py      Pydantic models: Project, Task, ExportDocument
    store.py       In-memory store and sample data
    exporter.py    build_export(): filtering and building the export document
    main.py        FastAPI routes
  tests/
    test_export.py
  pytest.ini
  requirements.txt
```

`exporter.py` has no web or storage code, so the store can be swapped for a real database, or the exporter reused from a CLI or scheduled job, without changing it.

## Possible next steps

- `POST /import` that accepts this same format, completing the migration round-trip
- Authentication, so users can only export their own projects
- Other formats (e.g. CSV) using the same `build_export()` output
