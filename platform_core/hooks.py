"""Hook API: lifecycle interceptors around every model call (`ModelHookPipeline`).

A model call is one `HookContext` passing through the stages, each a list of registered hooks:

    pre     sanitise, guard, route and transform the request; a hook may answer in the model's place (ctx.finish)
    tools   fetch what the answer needs (passages, the learner's mastery); a model that supports tool calling
            may also ask for an allow-listed tool from the `ToolRegistry` while it answers
    model   the generation itself: one callable, the local model with the offline engine as its fallback
    post    check and repair what came back: citations, unsupported specifics, JSON shape
    events  observers of what happens (status, sources, token, citations, done), e.g. the SSE broadcast

A hook is a function `hook(ctx) -> str | None`; the string is a short note of what it changed, recorded with
its timing in `ctx.trace` and in the request log as `hook.<stage>.<name>`, so a request's trace shows which
hooks ran and what each did. A failing hook is skipped and recorded, except a critical one (a guardrail),
whose failure stops the request: a guard that can't decide must not wave the request through.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from . import logs

log = logging.getLogger("companion.hooks")
STAGES = ("pre", "tools", "post")


class HookError(Exception):
    """A critical hook failed, so the request was stopped."""


class ToolNotAllowed(Exception):
    pass


@dataclass
class HookContext:
    task: str                                          # "lesson_chat", "study_pack.quiz", ...
    request: dict = field(default_factory=dict)        # what was asked: question, history, sources, schema ...
    state: dict = field(default_factory=dict)          # what hooks found or decided: intent, hits, mastery ...
    output: Any = None                                 # the model's answer, then the checked answer
    engine: str = ""
    finished: str | None = None                        # why a hook answered in the model's place
    flags: list[str] = field(default_factory=list)     # warnings for the learner or the log
    trace: list[dict] = field(default_factory=list)
    listeners: list[Callable[[str, dict], None]] = field(default_factory=list)

    def finish(self, output: Any, reason: str) -> None:
        """Answer without the model (a refusal, a greeting); the post stage is skipped."""
        self.output, self.finished = output, reason

    def flag(self, text: str) -> None:
        if text not in self.flags:
            self.flags.append(text)

    def emit(self, event: str, **data) -> None:
        for listener in self.listeners:
            try:
                listener(event, data)
            except Exception:   # an observer must never break the answer
                log.debug("event listener failed for %s", event, exc_info=True)


def hook(name: str | None = None, *, critical: bool = False):
    """Mark a function as a hook with a display name; critical hooks stop the request when they fail."""
    def mark(fn):
        fn.hook_name, fn.critical = name or fn.__name__, critical
        return fn
    return mark


class ModelHookPipeline:
    def __init__(self, name: str):
        self.name = name
        self.hooks: dict[str, list[Callable]] = {stage: [] for stage in STAGES}
        self.listeners: list[Callable[[str, dict], None]] = []

    def _add(self, stage: str, fns) -> "ModelHookPipeline":
        self.hooks[stage].extend(fns)
        return self

    def pre(self, *fns) -> "ModelHookPipeline":
        return self._add("pre", fns)

    def tools(self, *fns) -> "ModelHookPipeline":
        return self._add("tools", fns)

    def post(self, *fns) -> "ModelHookPipeline":
        return self._add("post", fns)

    def on_event(self, listener: Callable[[str, dict], None]) -> "ModelHookPipeline":
        self.listeners.append(listener)
        return self

    def describe(self) -> dict:
        """The registered hooks by stage, for documentation and the admin page."""
        return {stage: [getattr(fn, "hook_name", fn.__name__) for fn in fns] for stage, fns in self.hooks.items()}

    def _record(self, ctx: HookContext, stage: str, name: str, started: float, note=None, error=None) -> None:
        ms = round((time.perf_counter() - started) * 1000, 2)
        ctx.trace.append({"stage": stage, "hook": name, "ms": ms, **({"note": note} if note else {}),
                          **({"error": error} if error else {})})
        logs.event(f"hook.{stage}.{name}", "error" if error else "ok", ms, error, pipeline=self.name, task=ctx.task,
                   **({"note": str(note)[:200]} if note else {}))

    def _stage(self, stage: str, ctx: HookContext) -> None:
        for fn in self.hooks[stage]:
            if ctx.finished and stage != "post":
                return
            name, started = getattr(fn, "hook_name", fn.__name__), time.perf_counter()
            try:
                note = fn(ctx)
            except Exception as exc:
                self._record(ctx, stage, name, started, error=f"{type(exc).__name__}: {exc}"[:200])
                if getattr(fn, "critical", False):
                    raise HookError(f"{name} failed: {exc}") from exc
                continue
            self._record(ctx, stage, name, started, note)

    def run(self, ctx: HookContext, model: Callable[[HookContext], Any]) -> HookContext:
        """pre → tools → model → post. `model(ctx)` returns the raw output and sets ctx.engine."""
        ctx.listeners = [*self.listeners, *ctx.listeners]
        self._stage("pre", ctx)
        if not ctx.finished:
            self._stage("tools", ctx)
        if not ctx.finished:
            ctx.emit("status", stage="generating")
            started = time.perf_counter()
            ctx.output = model(ctx)
            self._record(ctx, "model", "generate", started, ctx.engine or None)
            self._stage("post", ctx)
        ctx.emit("done", finished=ctx.finished, flags=ctx.flags)
        return ctx


# ---------------------------------------------------------------- tools the model may ask for

@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict                                   # JSON schema of the arguments
    fn: Callable[[HookContext, dict], Any]
    writes: bool = False                               # changes something: proposed to the learner, never run by the model


class ToolRegistry:
    """The allow-list of tools. A model can only reach what is registered here; a tool that writes is turned
    into a proposal the learner confirms, so a model can't change anyone's data on its own."""

    def __init__(self, *tools: Tool):
        self.tools = {t.name: t for t in tools}

    def schemas(self) -> list[dict]:
        """In the format Ollama's chat API takes for tools."""
        return [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                  "parameters": t.parameters}} for t in self.tools.values()]

    def call(self, ctx: HookContext, name: str, args: dict) -> Any:
        tool = self.tools.get(name)
        if tool is None:
            raise ToolNotAllowed(f"no tool called {name!r}")
        started = time.perf_counter()
        if tool.writes:
            proposal = {"tool": name, "args": args}
            ctx.state.setdefault("proposed_actions", []).append(proposal)
            ctx.trace.append({"stage": "tools", "hook": f"tool:{name}", "ms": 0, "note": "proposed to the learner"})
            return {"status": "proposed", "note": "the learner will be asked to confirm"}
        result = tool.fn(ctx, args)
        ctx.trace.append({"stage": "tools", "hook": f"tool:{name}",
                          "ms": round((time.perf_counter() - started) * 1000, 2), "note": f"called by the model {args}"[:160]})
        return result
