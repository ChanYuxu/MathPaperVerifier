"""Explicit trusted implementation selection, separate from verification policy."""
from dataclasses import asdict
import hashlib
import importlib
import inspect
from pathlib import Path

from ..core.contracts import CONTRACT, Component, digest, require


class AgentComponent:
    """Resolve the configured agent through the same capability gate for every draft."""
    def __init__(self, registry):
        self.registry = registry

    def agent_for(self, task, option="agent"):
        return self.registry.get(task.options[option], "agent")


class Registry:
    def __init__(self):
        self.components: dict[str, Component] = {}

    def register(self, component: Component) -> None:
        info = component.info
        require(info.contract == CONTRACT, "Incompatible component contract.")
        require(info.id not in self.components and info.id and info.version, "Duplicate or incomplete component identity.")
        self.components[info.id] = component

    def get(self, identifier: str, capability: str) -> Component:
        require(identifier in self.components, f"Component is not registered: {identifier}")
        component = self.components[identifier]
        require(capability in component.info.capabilities, f"{identifier} does not implement {capability}.")
        return component

    def supports(self, identifier, feature):
        component = self.components[identifier]
        return feature in component.info.capabilities or bool(getattr(component, "supports_" + feature, False))

    def configure(self, run, *, freeze=False, active=()):
        """Only adapters know how to freeze and restore their native runtime."""
        for name, implementation in self.components.items():
            hook = getattr(implementation, "configure_run", None)
            if hook:
                hook(run, freeze=freeze, active=name in active)

    def manifest(self) -> dict:
        result = {}
        for name, item in sorted(self.components.items()):
            path = Path(inspect.getfile(type(item))).resolve()
            result[name] = {**asdict(item.info), "implementation": type(item).__module__ + ":" + type(item).__qualname__,
                            "capabilities": list(item.info.capabilities),
                            "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            if hasattr(item, "bindings"):
                result[name]["bindings"] = item.bindings()
        return {"components": result, "sha256": digest(result)}

    def load_plugin(self, factory: str, options: dict) -> None:
        """Configuration is trusted local code; worker results cannot load plugins."""
        module, separator, name = factory.partition(":")
        require(separator and module and name, "Use a trusted module:factory plugin entrypoint.")
        self.register(getattr(importlib.import_module(module), name)(options))
