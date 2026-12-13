import socket, tempfile
from fastapi.testclient import TestClient
from capstone.api.main import create_app
srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1); port = srv.getsockname()[1]
with TestClient(create_app(tempfile.mkdtemp(), api_key="x" * 20)) as client:   # lifespan = offline guard installed
    try:
        socket.create_connection(("1.1.1.1", 53), timeout=3); print("outbound: CONNECTED (guard failed)")
    except Exception as exc:
        print("outbound refused:", type(exc).__name__, str(exc)[:160])
    try:
        c = socket.create_connection(("127.0.0.1", port), timeout=3); c.close(); print("loopback: connected")
    except Exception as exc:
        print("loopback refused:", type(exc).__name__, exc)
