"""Controlled construction of the three production Weave agents."""

from __future__ import annotations

from pathlib import Path

from app.agents.base import Agent
from app.agents.document import DocumentAgent
from app.agents.drafting import DraftingAgent
from app.agents.research import ResearchAgent
from app.schemas.routing import AgentName


def validate_document_allowed_root(document_allowed_root: str | Path) -> Path:
    """Resolve and reject missing, non-directory, or unrestricted roots."""

    allowed_root = Path(document_allowed_root).resolve(strict=True)
    if allowed_root == Path(allowed_root.anchor):
        raise ValueError("Document allowed_root must not be a filesystem root")
    if not allowed_root.is_dir():
        raise ValueError("Document allowed_root must be an existing directory")
    return allowed_root


def build_production_agent_registry(
    document_allowed_root: str | Path,
) -> dict[AgentName, Agent]:
    """Build the fixed production registry with a deliberately bounded file root."""

    allowed_root = validate_document_allowed_root(document_allowed_root)

    return {
        AgentName.DOCUMENT: DocumentAgent.from_deepseek_env(allowed_root),
        AgentName.RESEARCH: ResearchAgent.from_env(),
        AgentName.DRAFTING: DraftingAgent.from_env(),
    }
