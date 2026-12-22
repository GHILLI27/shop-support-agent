"""Future AGI tracing (OpenTelemetry). Silently turns itself off if the
Future AGI keys are missing, so the agent still runs without them."""
import os
from contextlib import contextmanager

_provider = None
_tracer = None


def setup(project_name=None):
    global _provider, _tracer
    if not (os.environ.get("FI_API_KEY") and os.environ.get("FI_SECRET_KEY")):
        print("[tracing] FI_API_KEY / FI_SECRET_KEY not set, tracing is OFF")
        return False
    try:
        from fi_instrumentation import register
        from fi_instrumentation.fi_types import ProjectType
        from traceai_openai import OpenAIInstrumentor

        _provider = register(
            project_name=project_name or os.environ.get("FI_PROJECT", "shop-support-agent"),
            project_type=ProjectType.OBSERVE,
        )
        OpenAIInstrumentor().instrument(tracer_provider=_provider)
        _tracer = _provider.get_tracer("shop-support-agent")
        print("[tracing] Future AGI tracing is ON")
        return True
    except Exception as e:
        print(f"[tracing] could not start tracing: {e}")
        _provider = _tracer = None
        return False


def enabled():
    return _tracer is not None


class _Handle:
    def __init__(self, span=None):
        self.span = span

    def set(self, key, value):
        if self.span is None:
            return
        if not isinstance(value, (str, bool, int, float)):
            value = str(value)
        if isinstance(value, str):
            value = value[:4000]
        try:
            self.span.set_attribute(key, value)
        except Exception:
            pass

    def output(self, value):
        self.set("output.value", value)


@contextmanager
def span(name, kind="CHAIN", input=None):
    if _tracer is None:
        yield _Handle(None)
        return
    with _tracer.start_as_current_span(name) as s:
        s.set_attribute("fi.span.kind", kind)
        if input is not None:
            s.set_attribute("input.value", str(input)[:4000])
        yield _Handle(s)


def flush():
    if _provider is not None:
        try:
            _provider.force_flush()
        except Exception:
            pass


def shutdown():
    if _provider is not None:
        try:
            _provider.shutdown()
        except Exception:
            pass
