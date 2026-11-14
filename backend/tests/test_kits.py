from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.tests.helpers import (
    add_confirmed_annotation,
    create_kit,
    mark_standard_prepared,
    upload_standard_image,
)


def test_create_kit_returns_defaults(client: TestClient) -> None:
    response = client.post(
        "/api/v1/kits", json={"name": "  八路抢答器  ", "description": "教学套件"}
    )

    assert response.status_code == 201
    kit = response.json()["data"]
    assert kit["name"] == "八路抢答器"
    assert kit["description"] == "教学套件"
    assert kit["status"] == "draft"
    assert kit["standard_image"] is None
    assert kit["bom"] is None
    assert kit["enabled_checks"] == {
        "assembly": True,
        "orientation": False,
        "solder": False,
        "cleanliness": False,
    }
    assert kit["annotation_summary"] == {
        "total": 0,
        "confirmed": 0,
        "candidate": 0,
        "needs_review": 0,
        "rejected": 0,
    }
    assert kit["images_count"] == 0
    assert kit["publish_check"]["publishable"] is False
    blocking_codes = {issue["code"] for issue in kit["publish_check"]["blocking_issues"]}
    assert blocking_codes == {"standard_image_missing", "no_confirmed_annotations"}
    assert kit["created_at"] == kit["updated_at"]


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "   "},
        {"name": "x" * 101},
        {"description": "缺少名称"},
        {"name": "合法", "status": "ready"},
        {"name": None},
    ],
)
def test_create_kit_rejects_invalid_payload(client: TestClient, payload: dict) -> None:
    response = client.post("/api/v1/kits", json=payload)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_list_kits_pagination_filters_and_search(client: TestClient) -> None:
    create_kit(client, "Alpha Board")
    create_kit(client, "Beta Board")
    create_kit(client, "Gamma Board")

    response = client.get("/api/v1/kits")
    assert response.status_code == 200
    body = response.json()
    assert body["meta"] == {"total": 3, "limit": 50, "offset": 0}
    assert len(body["data"]) == 3

    page = client.get("/api/v1/kits", params={"limit": 2, "offset": 1}).json()
    assert page["meta"] == {"total": 3, "limit": 2, "offset": 1}
    assert len(page["data"]) == 2

    searched = client.get("/api/v1/kits", params={"q": "alpha"}).json()
    assert searched["meta"]["total"] == 1
    assert searched["data"][0]["name"] == "Alpha Board"

    drafts = client.get("/api/v1/kits", params={"status": "draft"}).json()
    assert drafts["meta"]["total"] == 3

    ready = client.get("/api/v1/kits", params={"status": "ready"}).json()
    assert ready["meta"]["total"] == 0


@pytest.mark.parametrize(
    "params",
    [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"status": "bogus"}],
)
def test_list_kits_rejects_invalid_query(client: TestClient, params: dict) -> None:
    response = client.get("/api/v1/kits", params=params)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_get_kit_not_found_and_invalid_id(client: TestClient) -> None:
    missing = client.get("/api/v1/kits/00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404
    error = missing.json()["error"]
    assert error["code"] == "kit_not_found"
    assert error["request_id"] == missing.headers["x-request-id"]

    invalid = client.get("/api/v1/kits/not-a-uuid")
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error"


def test_patch_kit_updates_only_submitted_fields(client: TestClient) -> None:
    kit = create_kit(client, "旧名称")

    response = client.patch(
        f"/api/v1/kits/{kit['id']}",
        json={
            "name": "  新名称  ",
            "description": "新描述",
            "enabled_checks": {"orientation": True, "solder": True},
        },
    )

    assert response.status_code == 200
    updated = response.json()["data"]
    assert updated["name"] == "新名称"
    assert updated["description"] == "新描述"
    assert updated["enabled_checks"] == {
        "assembly": True,
        "orientation": True,
        "solder": True,
        "cleanliness": False,
    }
    assert updated["status"] == "draft"


def test_patch_kit_rejects_unknown_and_explicit_null(client: TestClient) -> None:
    kit = create_kit(client)

    unknown = client.patch(f"/api/v1/kits/{kit['id']}", json={"status": "ready"})
    assert unknown.status_code == 422

    explicit_null = client.patch(f"/api/v1/kits/{kit['id']}", json={"name": None})
    assert explicit_null.status_code == 422

    blank = client.patch(f"/api/v1/kits/{kit['id']}", json={"name": "   "})
    assert blank.status_code == 422


def test_delete_kit_returns_json_and_removes_it(client: TestClient) -> None:
    kit = create_kit(client)

    response = client.delete(f"/api/v1/kits/{kit['id']}")

    assert response.status_code == 200
    assert response.json()["data"] == {
        "deleted": True,
        "kit_id": kit["id"],
        # 空套件没有记录、任务与回收站条目，级联数量都为 0。
        "detection_records_deleted": 0,
        "job_files_deleted": 0,
        "trash_entries_deleted": 0,
        "image_trash_entries_deleted": 0,
    }
    assert client.get(f"/api/v1/kits/{kit['id']}").status_code == 404
    assert client.delete(f"/api/v1/kits/{kit['id']}").status_code == 404


def test_kits_survive_app_restart(client: TestClient, client_factory) -> None:
    kit = create_kit(client, "持久化套件")

    restarted = client_factory()
    response = restarted.get(f"/api/v1/kits/{kit['id']}")

    assert response.status_code == 200
    assert response.json()["data"]["name"] == "持久化套件"


def test_list_kits_skips_corrupted_kit_file(
    client: TestClient, settings: Settings
) -> None:
    """单个 kit.json 损坏时套件列表仍然可用，坏套件被跳过。"""

    create_kit(client, "正常套件")
    broken_dir = settings.kits_dir / "broken-kit"
    broken_dir.mkdir(parents=True)
    (broken_dir / "kit.json").write_text("{not json", encoding="utf-8")

    response = client.get("/api/v1/kits")

    assert response.status_code == 200
    names = [kit["name"] for kit in response.json()["data"]]
    assert names == ["正常套件"]


def test_standard_image_updates_kit_state_and_publish_check(client: TestClient) -> None:
    kit = create_kit(client)

    upload_standard_image(client, kit["id"])

    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["status"] == "annotating"
    assert detail["standard_image"] is not None
    assert detail["images_count"] == 1
    blocking_codes = {
        issue["code"] for issue in detail["publish_check"]["blocking_issues"]
    }
    assert blocking_codes == {"no_confirmed_annotations", "standard_preparation_missing"}

    # 完成板面矫正后坐标系就位，只剩缺少确认标注。
    mark_standard_prepared(client, kit["id"])
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    blocking_codes = {
        issue["code"] for issue in detail["publish_check"]["blocking_issues"]
    }
    assert blocking_codes == {"no_confirmed_annotations"}


def test_publish_requires_standard_preparation(client: TestClient) -> None:
    """没有板面矫正结果时不能发布：否则检测退回原图坐标系、评分恒空。"""

    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    add_confirmed_annotation(client, kit["id"], image["id"])

    blocked = client.post(f"/api/v1/kits/{kit['id']}/publish")
    assert blocked.status_code == 409
    codes = {
        issue["code"]
        for issue in blocked.json()["error"]["details"]["blocking_issues"]
    }
    assert codes == {"standard_preparation_missing"}

    mark_standard_prepared(client, kit["id"])
    published = client.post(f"/api/v1/kits/{kit['id']}/publish")
    assert published.status_code == 200, published.text
    data = published.json()["data"]
    assert data["status"] == "ready"
    assert data["standard_template"] is not None


def test_publish_returns_500_when_freeze_does_not_persist(
    client: TestClient, monkeypatch
) -> None:
    """冻结没落盘时不能返回 200，套件必须停在可编辑状态。"""

    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    mark_standard_prepared(client, kit["id"])
    add_confirmed_annotation(client, kit["id"], image["id"])

    service = client.app.state.container.kit_service
    monkeypatch.setattr(service, "freeze_preparation", lambda *args: None)

    response = client.post(f"/api/v1/kits/{kit['id']}/publish")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["status"] == "annotating"
    assert detail["standard_template"] is None


def test_publish_requires_confirmed_annotations_and_unpublish_restores_annotating(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    mark_standard_prepared(client, kit["id"])

    blocked = client.post(f"/api/v1/kits/{kit['id']}/publish")
    assert blocked.status_code == 409
    error = blocked.json()["error"]
    assert error["code"] == "kit_not_publishable"
    assert {
        issue["code"] for issue in error["details"]["blocking_issues"]
    } == {"no_confirmed_annotations"}

    add_confirmed_annotation(client, kit["id"], image["id"])
    published = client.post(f"/api/v1/kits/{kit['id']}/publish")
    assert published.status_code == 200, published.text
    assert published.json()["data"]["status"] == "ready"
    assert published.json()["data"]["publish_check"]["publishable"] is True

    # 重复发布幂等，不报错。
    again = client.post(f"/api/v1/kits/{kit['id']}/publish")
    assert again.status_code == 200
    assert again.json()["data"]["status"] == "ready"

    # 已发布状态不允许删套件。
    deleted = client.delete(f"/api/v1/kits/{kit['id']}")
    assert deleted.status_code == 409
    assert deleted.json()["error"]["code"] == "kit_published_locked"

    unpublished = client.post(f"/api/v1/kits/{kit['id']}/unpublish")
    assert unpublished.status_code == 200
    assert unpublished.json()["data"]["status"] == "annotating"

    # 下线后恢复可编辑。
    assert client.delete(f"/api/v1/kits/{kit['id']}").status_code == 200


def test_publish_rejects_duplicate_reference_designators(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    mark_standard_prepared(client, kit["id"])
    add_confirmed_annotation(
        client, kit["id"], image["id"], reference_designator="R1"
    )
    add_confirmed_annotation(
        client,
        kit["id"],
        image["id"],
        reference_designator="R2",
        bbox_norm={"x": 0.4, "y": 0.4, "width": 0.2, "height": 0.2},
    )
    # 确认接口已校验重复位号，这里直接改存储模拟历史数据。
    store = client.app.state.container.kit_store
    records = store.list_annotations(kit["id"])
    records[1]["reference_designator"] = "r1"
    store.save_annotations(kit["id"], records)

    response = client.post(f"/api/v1/kits/{kit['id']}/publish")

    assert response.status_code == 409
    blocking = {
        issue["code"]
        for issue in response.json()["error"]["details"]["blocking_issues"]
    }
    assert blocking == {"duplicate_reference_designator"}


def test_publish_check_ignores_annotations_without_designator(
    client: TestClient,
) -> None:
    """自动标注还没做位号关联，产出的 None 位号不能互相判重。"""

    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    mark_standard_prepared(client, kit["id"])
    add_confirmed_annotation(client, kit["id"], image["id"])
    add_confirmed_annotation(
        client,
        kit["id"],
        image["id"],
        bbox_norm={"x": 0.4, "y": 0.4, "width": 0.2, "height": 0.2},
    )
    # 空白位号同样视为未知，归一化后是 None。
    add_confirmed_annotation(
        client,
        kit["id"],
        image["id"],
        reference_designator="   ",
        bbox_norm={"x": 0.6, "y": 0.6, "width": 0.2, "height": 0.2},
    )

    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]

    assert detail["publish_check"]["blocking_issues"] == []
    assert detail["publish_check"]["publishable"] is True
    assert client.post(f"/api/v1/kits/{kit['id']}/publish").status_code == 200


def test_duplicate_designator_reports_conflicting_boxes(
    client: TestClient,
) -> None:
    """重复位号的提示要带位号本身和每个冲突框的定位信息。"""

    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    mark_standard_prepared(client, kit["id"])
    first = add_confirmed_annotation(
        client, kit["id"], image["id"], reference_designator="R1"
    )
    second = add_confirmed_annotation(
        client,
        kit["id"],
        image["id"],
        reference_designator="R2",
        bbox_norm={"x": 0.4, "y": 0.4, "width": 0.2, "height": 0.2},
    )
    # 确认接口已校验重复位号，这里直接改存储模拟历史数据。
    store = client.app.state.container.kit_store
    records = store.list_annotations(kit["id"])
    records[1]["reference_designator"] = "r1"
    store.save_annotations(kit["id"], records)

    response = client.post(f"/api/v1/kits/{kit['id']}/publish")

    assert response.status_code == 409
    issues = [
        issue
        for issue in response.json()["error"]["details"]["blocking_issues"]
        if issue["code"] == "duplicate_reference_designator"
    ]
    assert len(issues) == 1
    issue = issues[0]
    assert "R1" in issue["message"]
    assert issue["details"]["designator"] == "R1"
    conflicts = {
        item["annotation_id"]: item for item in issue["details"]["annotations"]
    }
    assert set(conflicts) == {first["id"], second["id"]}
    assert {item["image_id"] for item in conflicts.values()} == {image["id"]}
    assert conflicts[first["id"]]["bbox_norm"]["x"] == first["bbox_norm"]["x"]
    assert conflicts[second["id"]]["bbox_norm"]["x"] == second["bbox_norm"]["x"]


def test_published_kit_rejects_standard_image_replacement(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    mark_standard_prepared(client, kit["id"])
    add_confirmed_annotation(client, kit["id"], image["id"])
    assert client.post(f"/api/v1/kits/{kit['id']}/publish").status_code == 200

    response = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image",
        files={"file": ("new.png", b"not-an-image", "image/png")},
        data={"auto_annotate": "false"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "kit_published_locked"


def test_published_kit_rejects_metadata_and_annotation_changes(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    mark_standard_prepared(client, kit["id"])
    annotation = add_confirmed_annotation(client, kit["id"], image["id"])
    assert client.post(f"/api/v1/kits/{kit['id']}/publish").status_code == 200

    patch = client.patch(f"/api/v1/kits/{kit['id']}", json={"name": "改名"})
    assert patch.status_code == 409
    assert patch.json()["error"]["code"] == "kit_published_locked"

    create = client.post(
        f"/api/v1/kits/{kit['id']}/annotations",
        json={
            "image_id": image["id"],
            "component_name": "电容",
            "bbox_norm": {"x": 0.5, "y": 0.5, "width": 0.1, "height": 0.1},
            "status": "candidate",
        },
    )
    assert create.status_code == 409
    assert create.json()["error"]["code"] == "kit_published_locked"

    update = client.patch(
        f"/api/v1/kits/{kit['id']}/annotations/{annotation['id']}",
        json={"status": "rejected"},
    )
    assert update.status_code == 409

    delete = client.delete(
        f"/api/v1/kits/{kit['id']}/annotations/{annotation['id']}"
    )
    assert delete.status_code == 409

    bulk = client.post(
        f"/api/v1/kits/{kit['id']}/annotations/bulk-review",
        json={"annotation_ids": [annotation["id"]], "action": "reject"},
    )
    assert bulk.status_code == 409
    assert bulk.json()["error"]["code"] == "kit_published_locked"

    # 查询与检测入口不受影响（这里只验证标注列表可读）。
    listed = client.get(f"/api/v1/kits/{kit['id']}/annotations")
    assert listed.status_code == 200
    assert listed.json()["meta"]["total"] == 1
