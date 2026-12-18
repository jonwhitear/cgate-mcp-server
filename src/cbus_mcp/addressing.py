"""Build and validate C-Gate object addresses from structured tool inputs."""

from __future__ import annotations

from dataclasses import dataclass

LIGHTING_APP = 56
TRIGGER_APP = 202
SUPPORTED_APPS = frozenset({LIGHTING_APP, TRIGGER_APP})


class AddressError(ValueError):
    """An input is outside what this server is configured to touch."""


@dataclass(frozen=True, slots=True)
class Addressing:
    project: str
    networks: frozenset[int]

    def network(self, network: int) -> int:
        if network not in self.networks:
            allowed = ", ".join(str(n) for n in sorted(self.networks))
            raise AddressError(f"network {network} is not configured (allowed: {allowed})")
        return network

    def app(self, app: int) -> int:
        if app not in SUPPORTED_APPS:
            raise AddressError(f"application {app} is not supported (use 56 or 202)")
        return app

    @staticmethod
    def _byte(name: str, value: int) -> int:
        if not 0 <= value <= 255:
            raise AddressError(f"{name} must be 0-255, got {value}")
        return value

    def group(self, network: int, group: int, app: int = LIGHTING_APP) -> str:
        net, app = self.network(network), self.app(app)
        return f"//{self.project}/{net}/{app}/{self._byte('group', group)}"

    def unit(self, network: int, unit: int) -> str:
        return f"//{self.project}/{self.network(network)}/p/{self._byte('unit', unit)}"

    def network_path(self, network: int) -> str:
        return f"//{self.project}/{self.network(network)}"
