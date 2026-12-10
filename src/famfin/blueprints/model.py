"""Pydantic model for a versioned export blueprint (full model in feat/blueprints)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class BlueprintMeta(BaseModel):
    """Identity and metadata section of a blueprint TOML file."""

    id: str
    version: int
    kind: Literal["delimited", "xml"]
    source: str | None = None
    produces: list[Literal["transactions", "balances", "positions"]] = []
    description: str = ""
    status: Literal["draft", "approved"] = "draft"


class Blueprint(BaseModel):
    """Versioned blueprint describing how to read one export format.

    Full field model is implemented in feat/blueprints; this stub exposes
    the identity fields needed by the rest of the codebase.
    """

    blueprint: BlueprintMeta

    @property
    def id(self) -> str:
        """Blueprint format id."""
        return self.blueprint.id

    @property
    def version(self) -> int:
        """Blueprint version number."""
        return self.blueprint.version

    @property
    def kind(self) -> str:
        """File kind: 'delimited' or 'xml'."""
        return self.blueprint.kind

    @property
    def status(self) -> str:
        """Approval status: 'draft' or 'approved'."""
        return self.blueprint.status
