"""Retired Auto-Bid device and queue endpoints must stay unavailable."""
from fastapi.testclient import TestClient
from tests.test_workspace_gateway import system, login


def test_retired_routes(system):
    gateway, _, _ = system
    with TestClient(gateway) as client:
        login(client)
        for path in ("/api/admin/auto-bid/devices", "/api/admin/auto-bid/scopes",
                     "/api/v1/auto-bid/admin/scopes", "/api/v1/applicants/1/job-queue/changes",
                     "/api/v1/applicants/1/job-queue/outcomes"):
            for method in ("GET","POST"):
                response = client.request(method,path,headers={"Authorization":"Bearer obsolete"})
                assert response.status_code == 404
