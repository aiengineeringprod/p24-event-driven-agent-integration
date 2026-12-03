"""Broker adapters and the factory used by the API process."""

from ..config import Settings
from .azure_service_bus import AzureServiceBusBroker, BrokerNotConfigured, TenantScopeNotSupported
from .base import Broker, BrokerMessage
from .postgres import PostgresBroker


def build_broker(settings: Settings) -> Broker:
    if settings.broker == "azure_service_bus":
        return AzureServiceBusBroker(settings.service_bus_connection, settings.service_bus_queue)
    return PostgresBroker()


__all__ = ["AzureServiceBusBroker", "Broker", "BrokerMessage", "BrokerNotConfigured",
           "PostgresBroker", "TenantScopeNotSupported", "build_broker"]
