"""One local web system for dataset replay and the physical ESP32-SHT31 branch."""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from . import api as simulation
from .hardware_live import Settings, create_app as create_hardware_app
from .sht31_inference import create_app as create_model_app, session_predictions


model_app = create_model_app()


def hardware_prediction_export(device_id, boot_id, after_id=0):
    return session_predictions(model_app.state.worker, device_id, boot_id, after_id)


hardware_app = create_hardware_app(
    Settings(public_model_url="/hardware/model/"),
    prediction_export=hardware_prediction_export,
)


@asynccontextmanager
async def lifespan(app):
    """Start every experiment component inside the same server process."""
    async with simulation.app.router.lifespan_context(simulation.app):
        async with hardware_app.router.lifespan_context(hardware_app):
            async with model_app.router.lifespan_context(model_app):
                yield


app = FastAPI(title="IoT Outlier Lab - Unified", version="1.0", lifespan=lifespan)


@app.get("/api/system/health")
def system_health():
    from .hardware_live import device_connection_state, now

    rows = hardware_app.state.store.query(
        "SELECT * FROM hardware_readings ORDER BY id DESC LIMIT 1"
    )
    physical = device_connection_state(rows[0] if rows else None, now())
    return {
        "status": "ready",
        "public_url": "http://127.0.0.1:8765",
        "experiments": {
            "simulation": {"path": "/", "dataset": "PeMS04/PeMS08"},
            "physical": {
                "path": "/hardware/",
                "model_path": "/hardware/model/",
                **physical,
            },
        },
    }


# More-specific mounts must precede /hardware and the root simulation app.
app.mount("/hardware/model", model_app)
app.mount("/hardware", hardware_app)
app.mount("/", simulation.app)
