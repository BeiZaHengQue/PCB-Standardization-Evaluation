from __future__ import annotations

from dataclasses import dataclass

from backend.config.settings import Settings
from backend.services.image_service import ImageService
from backend.services.kit_service import KitService
from backend.storage.file_registry import FileRegistry
from backend.storage.kit_store import KitStore


@dataclass(slots=True)
class Container:
    settings: Settings
    registry: FileRegistry
    kit_store: KitStore
    kit_service: KitService
    image_service: ImageService

    @classmethod
    def create(cls, settings: Settings) -> "Container":
        registry = FileRegistry(settings.file_registry_path)
        kit_store = KitStore(settings)
        kit_service = KitService(kit_store, registry)
        image_service = ImageService(settings, kit_store, kit_service, registry)
        return cls(
            settings=settings,
            registry=registry,
            kit_store=kit_store,
            kit_service=kit_service,
            image_service=image_service,
        )
