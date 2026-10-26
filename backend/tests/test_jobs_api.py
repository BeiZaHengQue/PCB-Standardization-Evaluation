from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.tests.test_detection_jobs import create_kit


def _seed_job(
    client: TestClient,
    kit_id: str,
    *,
    job_type: str = "detection",
    status: str = "queued",
    minutes_ago: int = 0,
    error: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """直接写一条任务记录，用于构造排队/运行中等无法通过接口稳定复现的状态。"""

    job_id = str(uuid4())
    created = (
        datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    ).isoformat()
    job = {
        "id": job_id,
        "type": job_type,
        "status": status,
        "progress": 0.0,
        "stage": status,
        "message": f"任务状态 {status}",
        "result": None,
        "error": error,
        "kit_id": kit_id,
        "payload": {},
        "run_dir": "",
        "created_at": created,
        "updated_at": created,
    }
    client.app.state.container.job_service.store.create(job)
    return job


def test_list_jobs_orders_desc_and_excludes_result(client: TestClient) -> None:
    kit = create_kit(client)
    other = create_kit(client, "另一个套件")
    newest = _seed_job(client, kit["id"], minutes_ago=1)
    middle = _seed_job(
        client, kit["id"], job_type="stitching", status="succeeded", minutes_ago=5
    )
    oldest = _seed_job(
        client,
        other["id"],
        status="failed",
        minutes_ago=10,
        error={
            "code": "detection_failed",
            "message": "待测板面提取失败",
            "details": {"quality": {"frames": [{"blur_variance": 1.0}]}},
        },
    )

    response = client.get("/api/v1/jobs")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["meta"] == {"total": 3, "limit": 50, "offset": 0}
    assert [item["id"] for item in body["data"]] == [
        newest["id"],
        middle["id"],
        oldest["id"],
    ]
    assert body["data"][0]["kit_id"] == kit["id"]
    # 列表项不返回 result，避免被图像链接和报告撑大。
    assert "result" not in body["data"][0]
    # 失败原因只留 code/message，details 里的质量指标留给详情接口。
    error = body["data"][2]["error"]
    assert error["code"] == "detection_failed"
    assert error["message"] == "待测板面提取失败"
    assert error["details"] == {}


def test_list_jobs_filters_by_kit_type_and_status(client: TestClient) -> None:
    kit = create_kit(client)
    other = create_kit(client, "另一个套件")
    detected = _seed_job(client, kit["id"], minutes_ago=1)
    _seed_job(client, kit["id"], job_type="stitching", status="succeeded", minutes_ago=2)
    _seed_job(client, other["id"], status="failed", minutes_ago=3)

    by_kit = client.get(
        "/api/v1/jobs", params={"kit_id": kit["id"], "type": "detection"}
    ).json()
    assert by_kit["meta"]["total"] == 1
    assert [item["id"] for item in by_kit["data"]] == [detected["id"]]

    by_status = client.get("/api/v1/jobs", params={"status": "succeeded"}).json()
    assert by_status["meta"]["total"] == 1
    assert by_status["data"][0]["type"] == "stitching"

    by_type = client.get("/api/v1/jobs", params={"type": "detection"}).json()
    assert by_type["meta"]["total"] == 2


def test_list_jobs_paginates(client: TestClient) -> None:
    kit = create_kit(client)
    jobs = [
        _seed_job(client, kit["id"], minutes_ago=minutes)
        for minutes in (1, 2, 3)
    ]

    page = client.get("/api/v1/jobs", params={"limit": 1, "offset": 1}).json()

    assert page["meta"] == {"total": 3, "limit": 1, "offset": 1}
    assert [item["id"] for item in page["data"]] == [jobs[1]["id"]]


def test_list_jobs_rejects_unknown_type(client: TestClient) -> None:
    response = client.get("/api/v1/jobs", params={"type": "unknown"})

    assert response.status_code == 422


def test_cancel_queued_job_and_repeat_is_idempotent(client: TestClient) -> None:
    kit = create_kit(client)
    job = _seed_job(client, kit["id"])

    response = client.post(f"/api/v1/jobs/{job['id']}/cancel")

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["status"] == "cancelled"
    assert data["stage"] == "cancelled"
    assert data["message"] == "任务已取消"

    again = client.post(f"/api/v1/jobs/{job['id']}/cancel")
    assert again.status_code == 200
    assert again.json()["data"]["status"] == "cancelled"

    fetched = client.get(f"/api/v1/jobs/{job['id']}").json()["data"]
    assert fetched["status"] == "cancelled"


def test_cancel_running_job_returns_conflict(client: TestClient) -> None:
    kit = create_kit(client)
    job = _seed_job(client, kit["id"], status="running")

    response = client.post(f"/api/v1/jobs/{job['id']}/cancel")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "job_not_cancellable"
    assert client.get(f"/api/v1/jobs/{job['id']}").json()["data"]["status"] == "running"


def test_cancel_finished_job_returns_conflict(client: TestClient) -> None:
    kit = create_kit(client)
    job = _seed_job(client, kit["id"], status="succeeded")

    response = client.post(f"/api/v1/jobs/{job['id']}/cancel")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "job_not_cancellable"


def test_cancel_missing_job_returns_not_found(client: TestClient) -> None:
    response = client.post(f"/api/v1/jobs/{uuid4()}/cancel")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "job_not_found"


def test_cancelled_job_is_skipped_when_worker_starts(client: TestClient) -> None:
    kit = create_kit(client)
    job = _seed_job(client, kit["id"])
    service = client.app.state.container.job_service
    service.cancel_job(job["id"])

    started = service._begin_run(
        job["id"], progress=0.05, stage="loading", message="加载采集帧"
    )

    assert started is None
    assert client.get(f"/api/v1/jobs/{job['id']}").json()["data"]["status"] == (
        "cancelled"
    )


def test_delete_kit_blocked_by_active_jobs(client: TestClient) -> None:
    kit = create_kit(client)
    job = _seed_job(client, kit["id"], status="running")

    response = client.delete(f"/api/v1/kits/{kit['id']}")

    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "kit_has_running_jobs"
    assert error["details"]["count"] == 1
    assert error["details"]["jobs"][0]["job_id"] == job["id"]
    assert client.get(f"/api/v1/kits/{kit['id']}").status_code == 200

    # 任务结束后不再拦截删除。
    job["status"] = "succeeded"
    client.app.state.container.job_service.store.save(job)
    deleted = client.delete(f"/api/v1/kits/{kit['id']}")
    assert deleted.status_code == 200, deleted.text
