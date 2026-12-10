"""
Composition PRD -- a route facade that owns NO table, NO SP and NO screen.

A normal PRD (prd_schema.PRDInput) always yields a table and its SPs, so a
module that only composes other modules (e.g. /credit-assessment) had no honest
shape: the alternative was inventing a table to satisfy `fields`. A PRD opts in
with `"kind": "composition"` and runs through agents/composition instead of the
table pipeline (see run_composition.py).
"""
from __future__ import annotations

from enum import Enum
from typing import List, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

COMPOSITION_KIND = "composition"
_IDENT = r"^[A-Za-z_][A-Za-z0-9_]*$"


def is_composition(prd: dict) -> bool:
    return isinstance(prd, dict) and prd.get("kind") == COMPOSITION_KIND


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HttpMethod(str, Enum):
    get = "GET"
    post = "POST"
    put = "PUT"
    delete = "DELETE"


class GuardRef(_Strict):
    """An EXISTING backend dependency. Guards are never generated: auth is not
    something this pipeline writes."""
    module: str = Field(pattern=r"^security\.[A-Za-z_][A-Za-z0-9_]*$")
    name: str = Field(pattern=_IDENT)


class ComposedModule(_Strict):
    module: str = Field(pattern=r"^[a-z][A-Za-z0-9_]*$", description="File under modules/, without .py")
    functions: List[str] = Field(min_length=1)


class CompositionEndpoint(_Strict):
    method: HttpMethod
    path: str = Field(pattern=r"^/[^\s?#]*$", description="Full path; no query string")
    function: str = Field(pattern=r"^[a-z][a-z0-9_]*$", description="async handler in modules/{module}.py")
    description: str = Field(min_length=10)
    access: str = Field(min_length=5, description="Who may call it")
    uses: List[str] = Field(default_factory=list, description="composes[].module it calls")
    enabled: bool = Field(default=True, description="False = always 503 NOT_AVAILABLE; its modules need not exist yet")
    requestSchema: str | None = None
    responseSchema: str | None = None
    rules: List[str] = Field(default_factory=list)


class CompositionPRD(_Strict):
    kind: Literal["composition"]
    module: str = Field(pattern=r"^[a-z][a-zA-Z0-9]*$")
    description: str = Field(min_length=10)
    guard: GuardRef
    composes: List[ComposedModule] = Field(min_length=1)
    endpoints: List[CompositionEndpoint] = Field(min_length=1)
    rules: List[str] = Field(default_factory=list)
    acceptance: List[str] = Field(min_length=1, description="Each one becomes a test")

    @model_validator(mode="after")
    def _consistent(self) -> "CompositionPRD":
        names = [c.module for c in self.composes]
        if len(set(names)) != len(names):
            raise ValueError("composes[].module must be unique")
        if self.module in names:
            raise ValueError("a composition cannot compose itself")
        routes = [(e.method, e.path) for e in self.endpoints]
        if len(set(routes)) != len(routes):
            raise ValueError("endpoints must have unique method + path")
        functions = [e.function for e in self.endpoints]
        if len(set(functions)) != len(functions):
            raise ValueError("endpoints[].function must be unique")
        for e in self.endpoints:
            unknown = set(e.uses) - set(names)
            if unknown:
                raise ValueError(f"{e.path} uses undeclared module(s) {sorted(unknown)}")
            if e.enabled and not e.uses:
                raise ValueError(f"{e.path} is enabled but composes nothing")
        unused = set(names) - {u for e in self.endpoints for u in e.uses}
        if unused:
            raise ValueError(f"composes declares unused module(s) {sorted(unused)}")
        return self

    def required_modules(self) -> dict[str, list[str]]:
        """Modules enabled endpoints call -> their functions."""
        live = {u for e in self.endpoints if e.enabled for u in e.uses}
        return {c.module: c.functions for c in self.composes if c.module in live}
