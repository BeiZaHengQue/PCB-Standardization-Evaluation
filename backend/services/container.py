from __future__ import annotations

from dataclasses import dataclass

from backend.config.settings import Settings
from backend.services.camera_service import CameraService
from backend.services.capabilities_service import CapabilitiesService
from backend.services.image_service import ImageService
from backend.services.job_service import JobService
from backend.services.kit_service import KitService
from backend.storage.camera_store import CameraStore
from backend.storage.file_registry import FileRegistry
from backend.storage.job_store import JobStore
from backend.storage.kit_store import KitStore
from backend.vision.camera import CameraBackend


@dataclass(slots=True)
class Container:
    settings: Settings
    registry: FileRegistry
    kit_store: KitStore
    kit_service: KitService
    image_service: ImageService
    camera_store: CameraStore
    camera_service: CameraService
    capabilities_service: CapabilitiesService
    job_store: JobStore
    job_service: JobService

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
        camera_store = CameraStore(settings)
        camera_service = CameraService(
            settings, registry, camera_store, backend=camera_backend
        )
        capabilities_service = CapabilitiesService(settings, camera_service)
        job_store = JobStore(settings)
        job_service = JobService(
            settings,
            job_store,
            kit_store,
            kit_service,
            image_service,
            camera_service,
            registry,
        )
        return cls(
            settings=settings,
            registry=registry,
            kit_store=kit_store,
            kit_service=kit_service,
            image_service=image_service,
            camera_store=camera_store,
            camera_service=camera_service,
            capabilities_service=capabilities_service,
            job_store=job_store,
            job_service=job_service,
        )
