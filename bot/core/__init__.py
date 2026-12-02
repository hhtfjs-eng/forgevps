"""Core services for ForgeVPS."""
from .access import can_manage_vps, is_admin, node_row
from .containers import (
    BackendError,
    BackendUnavailableError,
    CommandError,
    ContainerBackend,
    detect_backend,
)
from .deployment import DeploymentError, DeploymentService, generate_password
from .expiration import ExpirationService
from .monitoring import StatsError, collect_stats, format_bytes, format_stats_line
from .networking import detect_public_ip
from .resources import (
    CapacityError,
    DEFAULT_IMAGE,
    ImageCatalog,
    SUPPORTED_IMAGES,
    check_capacity,
    family_for,
    image_meta,
)
from .timeutil import human_remaining, is_past, utcnow_iso

__all__ = [
    "BackendError",
    "BackendUnavailableError",
    "CommandError",
    "ContainerBackend",
    "CapacityError",
    "DEFAULT_IMAGE",
    "DeploymentError",
    "DeploymentService",
    "ExpirationService",
    "ImageCatalog",
    "StatsError",
    "SUPPORTED_IMAGES",
    "can_manage_vps",
    "check_capacity",
    "collect_stats",
    "detect_backend",
    "detect_public_ip",
    "family_for",
    "format_bytes",
    "format_stats_line",
    "generate_password",
    "human_remaining",
    "image_meta",
    "is_admin",
    "is_past",
    "node_row",
    "utcnow_iso",
]
