"""Pydantic models for server-health's JSON output and the LLM's diagnosis.

HealthReport only declares the fields the agent uses; the rest of the JSON is ignored.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Lenient(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Load(_Lenient):
    load_1m: float
    cpu_count: int


class Cpu(_Lenient):
    usage_perc: float


class Temperatures(_Lenient):
    cpu_package_temp: float | None = None


class Memory(_Lenient):
    ram_total: float
    ram_used: float
    ram_used_perc: float
    swap_used_perc: float


class Disk(_Lenient):
    mount: str
    avail: float
    used_perc: float


class Container(_Lenient):
    name: str
    state: str
    status: str
    health: str


class DockerCounts(_Lenient):
    total: int
    running: int
    unhealthy: int


class Docker(_Lenient):
    counts: DockerCounts
    containers: list[Container] = []


class Updates(_Lenient):
    total_updates: int = 0
    security_updates: int = 0
    reboot_required: bool = False


class HealthReport(_Lenient):
    timestamp: str
    hostname: str
    overall_status: Literal["OK", "WARNING", "CRITICAL"]
    warnings: list[str] = []
    criticals: list[str] = []
    load: Load
    cpu: Cpu
    temperatures: Temperatures
    memory: Memory
    disks: list[Disk] = []
    docker: Docker
    failed_units: list[str] = []
    updates: Updates

    @property
    def unhealthy_containers(self) -> list[str]:
        return [c.name for c in self.docker.containers if c.health == "unhealthy"]

    @property
    def root_disk(self) -> Disk | None:
        return next((d for d in self.disks if d.mount == "/"), None)


class Problem(BaseModel):
    issue: str = Field(description="The problem, in one sentence")
    likely_cause: str = Field(description="Most likely cause, based on the evidence given")
    suggested_fix: str = Field(description="Concrete next step, including commands where useful")


class Diagnosis(BaseModel):
    headline: str = Field(description="One-line overall summary of what is wrong")
    problems: list[Problem]
