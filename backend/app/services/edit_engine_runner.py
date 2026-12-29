"""Serialized subprocess/in-process runner for edit_engine (`edit_engine`/`smart_engine`, archetypes & `kinetic_text`)."""

from __future__ import annotations

import asyncio
from pathlib import Path
import subprocess
import sys
from typing import Any, Optional

from app.services.edit_engine import ARCHETYPE_TITLES, run_edit_engine

ENGINE = Path(__file__).parent / "edit_engine"
FLAGS = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform == "win32" else {}
_one_at_a_time = asyncio.Lock()

ENGINE_STYLES = {"edit_engine", "smart_engine", "kinetic_text", *ARCHETYPE_TITLES.keys()}


def _run_script(script: str, *args: str) -> subprocess.CompletedProcess[str]:
    python = sys.executable.replace("pythonw.exe", "python.exe")
    return subprocess.run(
        [python, str(ENGINE / script), *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=1800,
        **FLAGS,
    )


async def render_with_engine(
    src: str,
    out: str,
    style: str = "edit_engine",
    *,
    use_speech: bool | None = None,
    remember: bool = True,
    mirror_horizontal: bool = False,
    hook_text: str = "",
    render_hook_banner: bool = False,
    subscribe_cta: bool = False,
    subscribe_text: str = "Subscribe for more",
    archetype_override: Optional[str] = None,
) -> dict[str, Any]:
    """Render `src` -> `out` one clip at a time using `kinetic.py` (`kinetic_text`) or `auto.py` (`edit_engine`/archetype)."""
    src_abs, out_abs = str(Path(src).resolve()), str(Path(out).resolve())
    effective_arch = archetype_override or (style if style in ARCHETYPE_TITLES else None)
    async with _one_at_a_time:
        actual_style = "kinetic_text" if style == "kinetic_text" else "edit_engine"
        if actual_style == "kinetic_text":
            k_args = [src_abs, out_abs]
            if mirror_horizontal:
                k_args.append("--mirror")
            if subscribe_cta and subscribe_text:
                k_args.extend(["--subscribe-text", subscribe_text])
            res = await asyncio.to_thread(_run_script, "kinetic.py", *k_args)
            if res.returncode == 0 and Path(out_abs).is_file() and Path(out_abs).stat().st_size > 0:
                return {
                    "output_path": out_abs,
                    "applied_style": "kinetic_text",
                    "plan": {"events": [{"type": "kinetic_text"}]},
                    "report": {
                        "archetype": "kinetic_text",
                        "cut_title": "Kinetic Speech Typography",
                        "cut_summary": "Offline word-synced 3D kinetic typography behind speaker",
                        "mood": "kinetic",
                        "shots": 1,
                        "picked": ["kinetic typography"],
                    },
                }
            stderr_msg = (res.stderr or "") + "\n" + (res.stdout or "")
            if "spoken words" not in stderr_msg.lower():
                raise RuntimeError("Kinetic engine failed: " + stderr_msg[-800:])
            # Music-only / under 1 word per second -> fall back to Smart Director (auto.py)
            actual_style = "edit_engine"

        ee_res = await asyncio.to_thread(
            run_edit_engine,
            src_abs,
            out_abs,
            use_speech=use_speech,
            remember=remember,
            mirror_horizontal=mirror_horizontal,
            hook_text=hook_text,
            render_hook_banner=render_hook_banner,
            subscribe_cta=subscribe_cta,
            subscribe_text=subscribe_text,
            avoid_top_banner=bool(render_hook_banner and hook_text),
            archetype_override=effective_arch,
        )
        ee_res["applied_style"] = effective_arch or (style if style == "smart_engine" else actual_style)
        if not Path(out_abs).is_file() or not Path(out_abs).stat().st_size:
            raise RuntimeError("Edit engine failed: no output file produced.")
        return ee_res
