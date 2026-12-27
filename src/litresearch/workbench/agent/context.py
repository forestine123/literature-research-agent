"""每次运行单独注入的依赖，由工作台 Engine 提供。"""

from typing import Protocol

from ..model import ModelClient
from ..schemas import Request
from .state import GraphState
from .tools import ResearchTools


class AgentContext(Protocol):
    request: Request
    model: ModelClient
    tools: ResearchTools

    def check(self) -> None: ...
    def emit(self, kind: str, stage: str, message: str, detail: dict | None = None) -> None: ...
    def save(self, stage: str, message: str, state: GraphState) -> None: ...
