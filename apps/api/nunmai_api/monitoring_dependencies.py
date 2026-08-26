"""Monitoring engine dependency selection."""

from functools import lru_cache

from nunmai_adapters.monitoring import EvidentlyMonitoringEngine, MonitoringEngine


@lru_cache(maxsize=1)
def get_monitoring_engine() -> MonitoringEngine:
    return EvidentlyMonitoringEngine()
