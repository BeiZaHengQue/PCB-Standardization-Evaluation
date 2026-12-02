from __future__ import annotations

from dataclasses import dataclass

from backend.config.settings import Settings
from backend.services.annotation_service import AnnotationService
from backend.services.artifact_service import ArtifactService
from backend.services.camera_service import CameraService
from backend.services.capabilities_service import CapabilitiesService
from backend.services.capture_service import CaptureService
from backend.services.detection_record_service import DetectionRecordService
from backend.services.detection_service import DetectionService
from backend.services.evaluation_service import EvaluationService
from backend.services.image_service import ImageService
from backend.services.image_trash_service import ImageTrashService
from backend.services.job_service import JobService
from backend.services.kit_service import KitService
from backend.services.model_result_service import ModelResultService
from backend.services.preparation_service import PreparationService
from backend.services.processing_pipeline import ProcessingPipeline
from backend.services.report_service import ReportService
from backend.services.template_service import TemplateService
from backend.storage.camera_store import CameraStore
from backend.storage.capture_store import CaptureStore
from backend.storage.file_registry import FileRegistry
from backend.storage.image_trash_store import ImageTrashStore
from backend.storage.job_store import JobStore
from backend.storage.kit_store import KitStore
from backend.storage.trash_store import TrashStore
from backend.vision.alignment import AlignOptions
from backend.vision.board import BoardOptions
from backend.vision.camera import CameraBackend
from backend.vision.detector import (
    DetectorAdapter,
    YoloDetector,
    first_detector_weights,
)
from backend.vision.pcb_pipeline_detector import PcbPipelineDetector
from backend.vision.polarity import PolarityOptions
from backend.vision.region_evaluator import RegionEvalOptions
from backend.vision.scoring import ScoringOptions


@dataclass(slots=True)
class Container:
    settings: Settings
    registry: FileRegistry
    kit_store: KitStore
    kit_service: KitService
    image_service: ImageService
    image_trash_store: ImageTrashStore
    image_trash_service: ImageTrashService
    artifact_service: ArtifactService
    preparation_service: PreparationService
    template_service: TemplateService
    detection_service: DetectionService
    annotation_service: AnnotationService
    model_result_service: ModelResultService
    evaluation_service: EvaluationService
    processing_pipeline: ProcessingPipeline
    report_service: ReportService
    detection_record_service: DetectionRecordService
    camera_store: CameraStore
    camera_service: CameraService
    capabilities_service: CapabilitiesService
    job_store: JobStore
    trash_store: TrashStore
    job_service: JobService
    capture_service: CaptureService

    @classmethod
    def create(
        cls,
        settings: Settings,
        camera_backend: CameraBackend | None = None,
    ) -> "Container":
        registry = FileRegistry(settings.file_registry_path)
        kit_store = KitStore(settings)
        kit_service = KitService(kit_store, registry)
        image_service = ImageService(settings, kit_store, kit_service, registry)
        # 换标准图时旧图进图片回收站：绑在这里，ImageService 不必反向依赖回收站。
        image_trash_store = ImageTrashStore(settings)
        image_trash_service = ImageTrashService(
            settings,
            image_trash_store,
            kit_service,
            kit_store,
            image_service,
            registry,
        )
        image_service.retire_standard_image = (
            image_trash_service.trash_replaced_standard
        )
        artifact_service = ArtifactService(settings, kit_store, registry)

        camera_store = CameraStore(settings)
        camera_service = CameraService(
            settings, registry, camera_store, backend=camera_backend
        )
        capabilities_service = CapabilitiesService(settings, camera_service)

        preparation_service = PreparationService(
            kit_store,
            image_service,
            artifact_service,
            options=BoardOptions(target_width=settings.board_target_width),
        )
        template_service = TemplateService(
            kit_service,
            image_service,
            preparation_service,
            cache_size=settings.reference_cache_size,
        )
        # 发布 = 检查 + 冻结：KitService 在 publish 里回调 TemplateService，
        # 用延迟赋值避开循环依赖（同 image_service.retire_standard_image）。
        kit_service.freeze_preparation = template_service.freeze
        detection_service = DetectionService(
            kit_service,
            template_service,
            preparation_service,
            options=AlignOptions(
                review_inlier_ratio=settings.align_review_inlier_ratio
            ),
        )
        detector_alt: DetectorAdapter | None = None
        if settings.detector_engine == "pcb_yolo":
            # 模型同事的两级流水线（暖光权重 + 切片 + 分类 + 规则），
            # 由适配器包一层，保持 DetectorAdapter 接口不变。
            # 默认 B 组（正常环境）；A 组（外接摄像头）按图片来源路由，
            # 懒加载，不推理不占内存，A 不可用时自动回退 B。
            detector: DetectorAdapter | None = PcbPipelineDetector(
                settings.detector_pipeline_config_path
            )
            if settings.detector_route_by_origin:
                detector_alt = PcbPipelineDetector(
                    settings.detector_pipeline_config_path_a
                )
        else:
            weights = first_detector_weights(settings.detector_weight_candidates)
            detector = (
                YoloDetector(
                    weights,
                    imgsz=settings.detector_imgsz,
                    conf=settings.detector_conf,
                )
                if weights is not None
                else None
            )
        model_result_service = ModelResultService(
            settings, kit_store, registry, artifact_service
        )
        annotation_service = AnnotationService(
            kit_service,
            kit_store,
            image_service,
            detector,
            model_result_service=model_result_service,
            detector_alt=detector_alt,
            route_by_origin=(
                settings.detector_engine == "pcb_yolo"
                and settings.detector_route_by_origin
            ),
        )
        scoring_options = ScoringOptions(
            pass_threshold=settings.scoring_pass_threshold,
            pass_score=settings.region_pass_score,
            shift_px=settings.region_shift_px,
            shift_slight_px=settings.scoring_shift_slight_px,
            shift_obvious_px=settings.scoring_shift_obvious_px,
            direction_categories=frozenset(
                settings.scoring_direction_categories
            ),
            flip_margin=settings.scoring_flip_margin,
            missing_detail_ratio=settings.scoring_missing_detail_ratio,
            missing_detail_hard_ratio=(
                settings.scoring_missing_detail_hard_ratio
            ),
            wrong_gap=settings.scoring_wrong_gap,
            category_pass_scores=dict(
                settings.region_category_pass_scores
            ),
            category_shift_px=dict(settings.region_category_shift_px),
            luma_limits={
                name: (lower, upper)
                for name, lower, upper in settings.scoring_luma_limits
            },
            score_ceiling=settings.scoring_score_ceiling,
            severity_missing=settings.scoring_severity_missing,
            severity_wrong=settings.scoring_severity_wrong,
            severity_reversed=settings.scoring_severity_reversed,
            severity_shifted_obvious=(
                settings.scoring_severity_shifted_obvious
            ),
            severity_shifted_slight=(
                settings.scoring_severity_shifted_slight
            ),
        )
        evaluation_service = EvaluationService(
            annotation_service,
            enabled=settings.region_eval_enabled,
            options=RegionEvalOptions(
                pass_score=settings.region_pass_score,
                category_pass_scores=dict(
                    settings.region_category_pass_scores
                ),
                shift_px=settings.region_shift_px,
                category_shift_px=dict(settings.region_category_shift_px),
                min_region_px=settings.region_min_size_px,
                polarity=PolarityOptions(
                    enabled=settings.region_polarity_enabled,
                    categories=frozenset(
                        settings.region_polarity_categories
                    ),
                    bright_level=settings.region_polarity_bright_level,
                    min_angle_diff_deg=(
                        settings.region_polarity_min_angle_deg
                    ),
                ),
            ),
            scoring_options=scoring_options,
        )
        processing_pipeline = ProcessingPipeline(
            kit_service,
            image_service,
            preparation_service,
            detection_service,
        )
        report_service = ReportService(settings, artifact_service)
        job_store = JobStore(settings)
        trash_store = TrashStore(settings)
        detection_record_service = DetectionRecordService(
            kit_store,
            image_service,
            job_store=job_store,
            trash_store=trash_store,
            registry=registry,
            settings=settings,
            scoring_options=scoring_options,
        )

        job_service = JobService(
            settings,
            job_store,
            kit_store,
            kit_service,
            image_service,
            preparation_service,
            processing_pipeline,
            template_service,
            report_service,
            artifact_service,
            annotation_service,
            evaluation_service,
            detection_record_service,
            registry,
        )
        capture_service = CaptureService(
            settings,
            CaptureStore(settings),
            kit_service,
            image_service,
            job_service,
        )
        return cls(
            settings=settings,
            registry=registry,
            kit_store=kit_store,
            kit_service=kit_service,
            image_service=image_service,
            image_trash_store=image_trash_store,
            image_trash_service=image_trash_service,
            artifact_service=artifact_service,
            preparation_service=preparation_service,
            template_service=template_service,
            detection_service=detection_service,
            annotation_service=annotation_service,
            model_result_service=model_result_service,
            evaluation_service=evaluation_service,
            processing_pipeline=processing_pipeline,
            report_service=report_service,
            detection_record_service=detection_record_service,
            camera_store=camera_store,
            camera_service=camera_service,
            capabilities_service=capabilities_service,
            job_store=job_store,
            trash_store=trash_store,
            job_service=job_service,
            capture_service=capture_service,
        )
