"""Job collector package."""

from src.collectors.ashby import AshbyCollector
from src.collectors.base import BaseCollector, JobRecord
from src.collectors.greenhouse import GreenhouseCollector
from src.collectors.lever import LeverCollector
from src.collectors.linkedin_alerts import LinkedInAlertCollector
from src.collectors.public_feeds import ArbeitnowCollector, RemotiveCollector

__all__ = [
    "ArbeitnowCollector",
    "AshbyCollector",
    "BaseCollector",
    "GreenhouseCollector",
    "JobRecord",
    "LeverCollector",
    "LinkedInAlertCollector",
    "RemotiveCollector",
]
