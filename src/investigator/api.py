"""HTTP entry point. Routes beyond liveness land with their milestones (see TECH_SPEC §7)."""

from fastapi import FastAPI

from investigator import __version__

app = FastAPI(title="carttrace", version=__version__)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    """Liveness only. Never starts a query job or a model call."""
    return {"status": "ok"}
