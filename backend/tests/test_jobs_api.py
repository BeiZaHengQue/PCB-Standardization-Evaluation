from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.tests.helpers import (
    create_kit,
    encode_image,
    make_pcb_canvas,
    upload_standard_image,
)


def _seed_job(
    client: TestClient,
    kit_id: str,
    *,
    job_type: str = "detection",
    status: str = "queued",
    minutes_ago: int = 0,
    error: dict[str, Any] | None = None,
    payload: dict[str, Any] | None = None,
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
        "payload": payload or {},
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


def test_cancel_queued_job_deletes_record(client: TestClient) -> None:
    kit = create_kit(client)
    job = _seed_job(client, kit["id"])

    response = client.post(f"/api/v1/jobs/{job['id']}/cancel")

    assert response.status_code == 200, response.text
    assert response.json()["data"] == {
        "job_id": job["id"],
        "cancelled": True,
        "deleted": True,
    }

    # 取消即删除：详情、列表里都不再出现。
    assert client.get(f"/api/v1/jobs/{job['id']}").status_code == 404
    listed = client.get("/api/v1/jobs", params={"kit_id": kit["id"]}).json()
    assert listed["meta"]["total"] == 0

    again = client.post(f"/api/v1/jobs/{job['id']}/cancel")
    assert again.status_code == 404
    assert again.json()["error"]["code"] == "job_not_found"


def test_cancel_running_job_waits_for_checkpoint(client: TestClient) -> None:
    kit = create_kit(client)
    job = _seed_job(client, kit["id"], status="running")

    response = client.post(f"/api/v1/jobs/{job['id']}/cancel")

    assert response.status_code == 200, response.text
    # 线程无法强杀，先返回已受理，任务记录等检查点才删。
    assert response.json()["data"] == {
        "job_id": job["id"],
        "cancelled": True,
        "deleted": False,
    }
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


def test_deleted_job_is_skipped_when_worker_starts(client: TestClient) -> None:
    kit = create_kit(client)
    job = _seed_job(client, kit["id"])
    service = client.app.state.container.job_service
    service.cancel_job(job["id"])

    started = service._begin_run(
        job["id"], progress=0.05, stage="loading", message="加载采集帧"
    )

    assert started is None
    assert client.get(f"/api/v1/jobs/{job['id']}").status_code == 404


def test_cancelled_running_job_is_discarded_not_failed(
    client: TestClient, monkeypatch
) -> None:
    """运行中取消：runner 抛取消信号后任务与产物一起删除，不标成 failed。"""

    from backend.services.job_service import _JobCancelled

    kit = create_kit(client)
    job = _seed_job(client, kit["id"], job_type="processing", status="running")
    service = client.app.state.container.job_service

    def raise_cancelled(*_args, **_kwargs):
        raise _JobCancelled()

    monkeypatch.setattr(service.pipeline, "run_standard", raise_cancelled)
    service._run_processing(job["id"])

    assert client.get(f"/api/v1/jobs/{job['id']}").status_code == 404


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


def test_duplicate_submission_reuses_active_job(client: TestClient) -> None:
    kit = create_kit(client)
    service = client.app.state.container.job_service

    def create(image_id: str, kit_id: str | None = None) -> dict[str, Any]:
        return service._create_job(
            job_type="detection",
            kit_id=kit_id or kit["id"],
            payload={"image_id": image_id},
            # 空 runner 不会把任务推到 running，便于稳定复现“仍在排队”。
            runner=lambda job_id: None,
        )

    first = create("image-a")

    again = create("image-a")

    assert first["deduplicated"] is False
    assert again["deduplicated"] is True
    assert again["job_id"] == first["job_id"]
    assert again["status"] == "queued"
    created = [
        job
        for job in service.store.list_jobs()
        if job["kit_id"] == kit["id"] and job["type"] == "detection"
    ]
    assert len(created) == 1


def test_finished_job_does_not_block_resubmission(client: TestClient) -> None:
    kit = create_kit(client)
    service = client.app.state.container.job_service
    payload = {"image_id": "image-a"}
    first = service._create_job(
        job_type="detection",
        kit_id=kit["id"],
        payload=payload,
        runner=lambda job_id: None,
    )
    failed = service.store.get(first["job_id"])
    failed["status"] = "failed"
    service.store.save(failed)

    again = service._create_job(
        job_type="detection",
        kit_id=kit["id"],
        payload=dict(payload),
        runner=lambda job_id: None,
    )

    assert again["deduplicated"] is False
    assert again["job_id"] != first["job_id"]


def test_different_input_kit_or_type_is_not_deduplicated(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    other = create_kit(client, "另一个套件")
    service = client.app.state.container.job_service

    def create(job_type: str, kit_id: str, image_id: str) -> dict[str, Any]:
        return service._create_job(
            job_type=job_type,
            kit_id=kit_id,
            payload={"image_id": image_id},
            runner=lambda job_id: None,
        )

    # 用 processing 作基准：detection 有同套件互斥限制（见 test_detection_jobs），
    # 会掩盖“不同输入各自建任务”这条去重维度。
    base = create("processing", kit["id"], "image-a")
    different_image = create("processing", kit["id"], "image-b")
    different_kit = create("processing", other["id"], "image-a")
    different_type = create("detection", kit["id"], "image-a")

    job_ids = {
        base["job_id"],
        different_image["job_id"],
        different_kit["job_id"],
        different_type["job_id"],
    }
    assert len(job_ids) == 4


def test_processing_job_submission_reuses_active_job(client: TestClient) -> None:
    kit = create_kit(client)
    uploaded = upload_standard_image(
        client,
        kit["id"],
        data=encode_image(make_pcb_canvas(240, 180)),
        filename="std.png",
        auto_annotate=False,
    )
    image_id = uploaded["image"]["id"]
    active = _seed_job(
        client,
        kit["id"],
        job_type="processing",
        payload={"capture_ids": [], "image_id": image_id},
    )

    response = client.post(
        f"/api/v1/kits/{kit['id']}/processing-jobs", json={"image_id": image_id}
    )

    assert response.status_code == 202, response.text
    data = response.json()["data"]
    assert data["job_id"] == active["id"]
    assert data["deduplicated"] is True
    assert data["status"] == "queued"


def test_restart_discards_interrupted_detection_job(
    client: TestClient, client_factory
) -> None:
    kit = create_kit(client)
    job = _seed_job(client, kit["id"], status="running")

    restarted = client_factory()

    assert restarted.get(f"/api/v1/jobs/{job['id']}").status_code == 404
    assert restarted.get("/api/v1/jobs").json()["meta"]["total"] == 0


def test_deleted_kit_jobs_are_removed(client: TestClient) -> None:
    """套件删除后任务文件一并删除，任务接口返回 404。"""

    kit = create_kit(client)
    job = _seed_job(client, kit["id"], status="succeeded")

    deleted = client.delete(f"/api/v1/kits/{kit['id']}")

    assert deleted.status_code == 200, deleted.text
    assert client.get(f"/api/v1/jobs/{job['id']}").status_code == 404
    assert client.get("/api/v1/jobs").json()["meta"]["total"] == 0
    assert not list(client.app.state.settings.jobs_dir.glob("*.json"))


def test_deleted_kit_only_removes_its_own_jobs(client: TestClient) -> None:
    """删套件只删自己的任务，别的套件的任务不受影响。"""

    kit = create_kit(client)
    other = create_kit(client)
    doomed = _seed_job(client, kit["id"], status="succeeded")
    kept = _seed_job(client, other["id"], status="succeeded")

    assert client.delete(f"/api/v1/kits/{kit['id']}").status_code == 200

    assert client.get(f"/api/v1/jobs/{doomed['id']}").status_code == 404
    assert client.get(f"/api/v1/jobs/{kept['id']}").status_code == 200


def test_deleted_kit_clears_its_trash(client: TestClient) -> None:
    """套件删除后它的回收站条目一并物理删除，别的套件不受影响。"""

    settings = client.app.state.settings
    kit = create_kit(client)
    other = create_kit(client)
    doomed = settings.trash_dir / kit["id"] / str(uuid4())
    kept = settings.trash_dir / other["id"] / str(uuid4())
    for entry in (doomed, kept):
        entry.mkdir(parents=True)
        (entry / "record.json").write_text("{}", encoding="utf-8")
        (entry / "meta.json").write_text("{}", encoding="utf-8")

    assert client.delete(f"/api/v1/kits/{kit['id']}").status_code == 200

    assert not doomed.exists()
    assert (kept / "record.json").is_file()
