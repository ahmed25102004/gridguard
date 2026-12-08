from _future_ import annotations
import pytest
from fastapi.testclient import TestClient
from fastapi import FastAPI
from backend.src.middleware.input_validation import StrictBaseModel
from backend.src.middleware.security_headers import SecurityHeadersMiddleware

app = FastAPI()
app.add_middleware(SecurityHeadersMiddleware)

class AssetInput(StrictBaseModel):
    name: str
    manufacturer: str

@app.post("/assets/")
def create_asset(asset: AssetInput):
    return {"message": "Asset created", "asset": asset.model_dump()}

client = TestClient(app)

def test_security_headers_present():
    response = client.get("/docs")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "Strict-Transport-Security" in response.headers

def test_mass_assignment_protection():
    payload = {"name": "Transformer 1", "manufacturer": "ABB", "role": "Admin"}
    response = client.post("/assets/", json=payload)
    assert response.status_code == 422
    assert "Extra inputs are not permitted" in response.text
