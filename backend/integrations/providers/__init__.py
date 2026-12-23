"""How other systems are spoken to. base.py is the contract, http.py the only way out, and the rest are adapters."""
from .base import Adapter, ProviderError, adapter_for, adapters

__all__ = ["Adapter", "ProviderError", "adapter_for", "adapters"]
