from lab.hardware_live import Settings
from lab.unified import app, hardware_app, model_app
from lab.workspace import CODE_ROOT


def test_unified_mount_order_and_single_public_port():
    mounts = [route.path for route in app.routes if hasattr(route, "app")]
    assert mounts[-3:] == ["/hardware/model", "/hardware", ""]
    assert hardware_app.state is not model_app.state
    assert Settings.api_port == 8766  # standalone diagnostic default remains isolated


def test_unified_health_route_is_public():
    paths = {route.path for route in app.routes}
    assert "/api/system/health" in paths


def test_3d_circuit_is_removed_from_active_system():
    static = CODE_ROOT / "static"
    assert not (static / "circuit.html").exists()
    assert not (static / "circuit.js").exists()
    assert "circuit" not in (static / "index.html").read_text(encoding="utf-8").lower()
