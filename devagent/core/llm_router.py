from __future__ import annotations
import os
# Ensure LiteLLM uses local backup cost map and doesn't block on network
os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
import time
from enum import Enum
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field
import litellm
from rich.console import Console

from devagent.config import DevAgentConfig, ModelTierConfig

console = Console()

# Silence noisy litellm logs by default
litellm.suppress_debug_info = True


class BudgetExceededError(RuntimeError):
    """Raised when cumulative LLM spending exceeds the configured maximum budget."""
    pass


class ModelTier(str, Enum):
    TIER1_REASONING = "reasoning"  # Planner, Senior Developer, Refactoring
    TIER2_FAST = "fast"            # Triage, Code Reviewer, UI Reviewer, Summarizer


class LLMResponse(BaseModel):
    content: str
    model: str
    tier: ModelTier
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    latency_sec: float = 0.0


class LLMRouter:
    """Dynamic LLM router managing tier allocation, token usage, and costs."""

    def __init__(self, config: Optional[DevAgentConfig] = None):
        self.config = config or DevAgentConfig()
        self.tier_config: ModelTierConfig = self.config.models
        self.total_cost: float = 0.0
        self.total_tokens: int = 0

    def resolve_model(self, tier: ModelTier, role: Optional[str] = None) -> str:
        """Resolve specific model name based on tier and role."""
        if role == "planner":
            return self.tier_config.planner_model
        elif role == "developer":
            return self.tier_config.developer_model
        elif role == "triage":
            return self.tier_config.triage_model
        elif role == "code_reviewer":
            return self.tier_config.code_reviewer_model
        elif role == "ui_reviewer":
            return self.tier_config.ui_reviewer_model

        # Default tier mapping
        if tier == ModelTier.TIER1_REASONING:
            return self.tier_config.developer_model
        return self.tier_config.triage_model

    async def call(
        self,
        messages: List[Dict[str, str]],
        tier: ModelTier = ModelTier.TIER2_FAST,
        role: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: int = 4096,
        response_format: Optional[Dict[str, Any]] = None,
    ) -> LLMResponse:
        """Invoke LLM asynchronously with tier routing and usage tracking."""
        model = self.resolve_model(tier, role)
        temp = temperature if temperature is not None else (
            self.tier_config.reasoning_temperature if tier == ModelTier.TIER1_REASONING else self.tier_config.creative_temperature
        )

        start_time = time.perf_counter()
        kwargs: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temp,
            "max_tokens": max_tokens,
        }
        if response_format:
            kwargs["response_format"] = response_format

        try:
            response = await litellm.acompletion(**kwargs)
        except Exception as e:
            # Automatic fallback to backup model or report clear error
            console.print(f"[yellow]Warning: Model {model} failed with: {e}. Trying fallback...[/yellow]")
            # If Tier 1 failed, we can fallback to gemini-1.5-pro or gpt-4o
            fallback_model = "gemini/gemini-1.5-flash" if model != "gemini/gemini-1.5-flash" else "gpt-4o-mini"
            kwargs["model"] = fallback_model
            response = await litellm.acompletion(**kwargs)
            model = fallback_model

        latency = time.perf_counter() - start_time
        choice = response.choices[0]
        content = choice.message.content or ""
        
        usage = getattr(response, "usage", None)
        prompt_tokens = getattr(usage, "prompt_tokens", 0) if usage else 0
        comp_tokens = getattr(usage, "completion_tokens", 0) if usage else 0
        tot_tokens = getattr(usage, "total_tokens", prompt_tokens + comp_tokens) if usage else 0

        # Calculate estimated cost if litellm knows the model pricing
        cost = 0.0
        try:
            cost = litellm.completion_cost(completion_response=response) or 0.0
        except Exception:
            cost = 0.0

        self.total_cost += cost
        self.total_tokens += tot_tokens

        max_budget = getattr(self.config.loop, "max_cost_usd", None)
        if max_budget and self.total_cost > max_budget:
            raise BudgetExceededError(
                f"Límite de presupuesto excedido: ${self.total_cost:.4f} USD gastados (límite configurado: ${max_budget:.2f} USD)"
            )

        return LLMResponse(
            content=content,
            model=model,
            tier=tier,
            prompt_tokens=prompt_tokens,
            completion_tokens=comp_tokens,
            total_tokens=tot_tokens,
            cost_usd=round(cost, 6),
            latency_sec=round(latency, 2),
        )

    def print_usage_summary(self):
        """Display cumulative token and cost telemetry."""
        console.print(
            f"[bold cyan]Telemetría LLM:[/bold cyan] Tokens Totales: [green]{self.total_tokens}[/green] | "
            f"Coste Estimado: [bold yellow]${self.total_cost:.4f} USD[/bold yellow]"
        )
