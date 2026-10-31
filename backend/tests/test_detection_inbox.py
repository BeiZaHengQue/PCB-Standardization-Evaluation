"""检测入口：待测池进图 → 复制进记录目录 → 批量串行检测 → 成功后删池图。"""

from __future__ import annotations

import threading
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend.services.pipeline_errors import PipelineError
from backend.tests.helpers import encode_image, make_board_scene, make_image
from backend.tests.test_detection_jobs import (
    create_kit,
    detection_client,  # noqa: F401  复用检测用测试夹具（放宽上传限制）
    list_detection_records,
    upload_scene,
    wait_for_detection_job,
)


def upload_pool_image(
    client: TestClient,
    data: bytes,
    filename: str = "phone.jpg",
    role: str = "detection",
) -> dict:
    response = client.post(
        "/api/v1/inbox/images",
        files={"file": (filename, data, "image/jpeg")},
        data={"intended_role": role},
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]["image"]


def submit_inbox_detection(
    client: TestClient, kit_id: str, file_ids: list[str]
) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/detection-jobs/from-inbox",
        json={"image_ids": file_ids},
    )
    assert response.status_code == 202, response.text
    return response.json()["data"]


def pool_total(client: TestClient, role: str = "detection") -> int:
    response = client.get("/api/v1/inbox/images", params={"role": role})
    assert response.status_code == 200, response.text
    return response.json()["meta"]["total"]


def data_dir(client: TestClient):
    return client.app.state.container.settings.data_dir


def test_batch_detection_from_inbox_makes_one_record_per_image(
    detection_client: TestClient,
) -> None:
    """池里一次选多张：一张图一条记录、一个记录目录，成功后池图才删。"""

    client = detection_client
    kit = create_kit(client)
    upload_scene(client, kit["id"], make_board_scene()[0], "standard.png")
    first = upload_pool_image(
        client, encode_image(make_board_scene(angle=9.0, offset=(90, -40))[0]), "first.png"
    )
    second = upload_pool_image(
        client, encode_image(make_board_scene(angle=-6.0, offset=(-60, 30))[0]), "second.png"
    )
    assert pool_total(client) == 2

    created = submit_inbox_detection(
        client, kit["id"], [first["file_id"], second["file_id"]]
    )
    jobs = created["jobs"]
    assert [item["inbox_file_id"] for item in jobs] == [
        first["file_id"],
        second["file_id"],
    ]
    assert len({item["job_id"] for item in jobs}) == 2
    for item in jobs:
        job = wait_for_detection_job(client, item["job_id"])
        assert job["status"] == "succeeded", job

    records = list_detection_records(client, kit["id"])["data"]
    assert len(records) == 2
    for record in records:
        record_dir = data_dir(client) / "detection_records" / kit["id"] / record["id"]
        assert record_dir.is_dir()
        # 来源副本留在记录目录里，和池里那张互不影响。
        assert list(record_dir.glob("source.*")), record_dir

    # 检测成功后池里的两张才被删掉。
    assert pool_total(client) == 0


def test_failed_detection_keeps_pool_image(detection_client: TestClient) -> None:
    """检测失败时池图保留，记录仍会留给用户看失败原因。"""

    client = detection_client
    kit = create_kit(client)
    upload_scene(client, kit["id"], make_board_scene()[0], "standard.png")
    # 纯色图提不出板面，必然失败。
    blank = upload_pool_image(
        client, make_image(image_format="JPEG", color=(40, 40, 40)), "blank.jpg"
    )

    created = submit_inbox_detection(client, kit["id"], [blank["file_id"]])
    job = wait_for_detection_job(client, created["jobs"][0]["job_id"])
    assert job["status"] == "failed", job

    # 池里那张还在，可以原样重新提交。
    assert pool_total(client) == 1
    [record] = list_detection_records(client, kit["id"])["data"]
    assert record["status"] == "failed"
    record_dir = data_dir(client) / "detection_records" / kit["id"] / record["id"]
    assert list(record_dir.glob("source.*"))


def test_duplicate_pool_image_reuses_active_job(
    detection_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一张池图重复提交复用进行中的任务，不留下孤立的记录目录。"""

    client = detection_client
    kit = create_kit(client)
    upload_scene(client, kit["id"], make_board_scene()[0], "standard.png")
    pool_image = upload_pool_image(
        client, encode_image(make_board_scene(angle=9.0)[0]), "moving.png"
    )

    started = threading.Event()
    release = threading.Event()

    def slow_run(kit_id, source, *, run=None, progress=None):
        started.set()
        release.wait(timeout=10)
        raise PipelineError("board_extract_failed", "模拟失败", stage="preparing")

    container = client.app.state.container
    monkeypatch.setattr(
        container.job_service.pipeline, "run_detection", slow_run
    )
    try:
        first = submit_inbox_detection(client, kit["id"], [pool_image["file_id"]])
        assert started.wait(timeout=5), "检测任务没有进入执行"
        again = submit_inbox_detection(client, kit["id"], [pool_image["file_id"]])
        assert again["jobs"][0]["deduplicated"] is True
        assert again["jobs"][0]["job_id"] == first["jobs"][0]["job_id"]

        records_root = data_dir(client) / "detection_records" / kit["id"]
        # 重复提交的副本已经撤回，只剩运行中任务那一个记录目录。
        dirs = [path for path in records_root.iterdir() if path.is_dir()]
        assert len(dirs) == 1
    finally:
        release.set()


def test_batch_detection_rejects_whole_batch_when_one_image_missing(
    detection_client: TestClient,
) -> None:
    """整批先校验再建任务：有一张不在池里就整批拒绝，前几张不会半提交。"""

    client = detection_client
    kit = create_kit(client)
    upload_scene(client, kit["id"], make_board_scene()[0], "standard.png")
    pool_image = upload_pool_image(
        client, encode_image(make_board_scene(angle=9.0)[0]), "first.png"
    )
    missing = str(uuid4())

    response = client.post(
        f"/api/v1/kits/{kit['id']}/detection-jobs/from-inbox",
        json={"image_ids": [pool_image["file_id"], missing]},
    )
    assert response.status_code == 404, response.text
    error = response.json()["error"]
    assert error["code"] == "inbox_image_not_found"
    # 报错指认是哪一张，前端才能把提示落到具体图。
    assert error["details"]["file_id"] == missing

    # 第一张既没建任务也没留记录目录，池图原样在池里。
    jobs = client.get(
        "/api/v1/jobs", params={"kit_id": kit["id"], "type": "detection"}
    ).json()["data"]
    assert jobs == []
    assert not (data_dir(client) / "detection_records" / kit["id"]).exists()
    assert pool_total(client) == 1


def test_batch_detection_rejects_batch_when_pool_file_lost(
    detection_client: TestClient,
) -> None:
    """索引还在但磁盘文件没了，同样在建任务之前整批拒绝。"""

    client = detection_client
    kit = create_kit(client)
    upload_scene(client, kit["id"], make_board_scene()[0], "standard.png")
    pool_image = upload_pool_image(
        client, encode_image(make_board_scene(angle=9.0)[0]), "lost.png"
    )
    inbox_service = client.app.state.container.inbox_service
    store, record = inbox_service._locate(pool_image["file_id"])
    store.image_path(record["stored_name"]).unlink()

    response = client.post(
        f"/api/v1/kits/{kit['id']}/detection-jobs/from-inbox",
        json={"image_ids": [pool_image["file_id"]]},
    )
    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "inbox_image_not_found"
    assert not (data_dir(client) / "detection_records" / kit["id"]).exists()


def test_detection_from_inbox_rejects_standard_pool(
    detection_client: TestClient,
) -> None:
    """标准池的图不能直接拿来检测，必须先按标准图分配进套件。"""

    client = detection_client
    kit = create_kit(client)
    upload_scene(client, kit["id"], make_board_scene()[0], "standard.png")
    standard_pool = upload_pool_image(
        client,
        encode_image(make_board_scene(angle=3.0)[0]),
        "standard-pool.png",
        role="standard",
    )

    response = client.post(
        f"/api/v1/kits/{kit['id']}/detection-jobs/from-inbox",
        json={"image_ids": [standard_pool["file_id"]]},
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "inbox_role_mismatch"


def test_detection_from_inbox_requires_ready_kit(
    detection_client: TestClient,
) -> None:
    """没有标准图/模板的套件不能接检测，池图保持不动。"""

    client = detection_client
    kit = create_kit(client)
    pool_image = upload_pool_image(
        client, encode_image(make_board_scene()[0]), "moving.png"
    )

    response = client.post(
        f"/api/v1/kits/{kit['id']}/detection-jobs/from-inbox",
        json={"image_ids": [pool_image["file_id"]]},
    )
    assert response.status_code == 409, response.text
    assert response.json()["error"]["code"] == "kit_not_ready"
    assert pool_total(client) == 1
    assert not (data_dir(client) / "detection_records" / kit["id"]).exists()


def test_delete_kit_reports_detection_record_cascade(
    detection_client: TestClient,
) -> None:
    """删套件连带清掉检测记录目录与回收站，并把数量如实报回来。"""

    client = detection_client
    kit = create_kit(client)
    upload_scene(client, kit["id"], make_board_scene()[0], "standard.png")
    moving = make_board_scene(angle=9.0, offset=(90, -40))[0]
    first = upload_pool_image(client, encode_image(moving), "a.png")
    second = upload_pool_image(
        client, encode_image(make_board_scene(angle=-6.0, offset=(-60, 30))[0]), "b.png"
    )
    created = submit_inbox_detection(
        client, kit["id"], [first["file_id"], second["file_id"]]
    )
    for item in created["jobs"]:
        assert wait_for_detection_job(client, item["job_id"])["status"] == "succeeded"

    records = list_detection_records(client, kit["id"])["data"]
    assert len(records) == 2
    # 删掉一条进回收站：套件删除时两边数量分别汇报。
    assert (
        client.delete(
            f"/api/v1/kits/{kit['id']}/detection-records/{records[0]['id']}"
        ).status_code
        == 200
    )

    response = client.delete(f"/api/v1/kits/{kit['id']}")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["deleted"] is True
    assert data["detection_records_deleted"] == 1
    assert data["trash_entries_deleted"] == 1

    assert not (data_dir(client) / "detection_records" / kit["id"]).exists()
    assert not (data_dir(client) / "trash" / kit["id"]).exists()
