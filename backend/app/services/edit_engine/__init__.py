"""Gemini-free video-driven editing engine (faces + matte + auto director + Lab bridge + 33 classic moves + kinetic typography)."""

from __future__ import annotations

from typing import Any, Optional

from . import lab_bridge, learn, moves, plugins
from .auto import ARCHETYPE_TITLES, analyze_clip, direct, direct_from_analysis, direct_three_cuts
from .engine import Mattes, render_plan


def run_edit_engine(
    src: str,
    out: str,
    *,
    title: Optional[str] = None,
    use_speech: Optional[bool] = None,
    remember: bool = True,
    mirror_horizontal: bool = False,
    hook_text: str = "",
    render_hook_banner: bool = False,
    subscribe_cta: bool = False,
    subscribe_text: str = "Subscribe for more",
    avoid_top_banner: bool = False,
    archetype_override: Optional[str] = None,
) -> dict[str, Any]:
    """Analyze `src` locally (no Gemini), apply matching Lab learnings, build a shot-by-shot plan, and render to `out`."""
    plan = direct(
        src,
        title=title,
        use_speech=use_speech,
        remember=remember,
        avoid_top_banner=avoid_top_banner or bool(render_hook_banner and hook_text),
        archetype_override=archetype_override,
    )
    render_plan(
        src,
        plan,
        out,
        mirror_horizontal=mirror_horizontal,
        hook_text=hook_text,
        render_hook_banner=render_hook_banner,
        subscribe_cta=subscribe_cta,
        subscribe_text=subscribe_text,
    )
    return {
        "output_path": out,
        "plan": plan,
        "report": plan["report"],
    }


__all__ = [
    "ARCHETYPE_TITLES",
    "Mattes",
    "analyze_clip",
    "direct",
    "direct_from_analysis",
    "direct_three_cuts",
    "lab_bridge",
    "learn",
    "moves",
    "plugins",
    "render_plan",
    "run_edit_engine",
]
