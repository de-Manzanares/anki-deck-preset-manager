"""Load an isolated Anki Stats histogram from a synthetic Future Due response."""

from base64 import b64encode
from collections.abc import Iterable
from json import dumps
from pathlib import Path

from anki.stats_pb2 import GraphPreferences, GraphsResponse
from aqt.qt import QWebEngineScript
from aqt.utils import tr
from aqt.webview import StatsWebView
from google.protobuf.message import Message


RENDER_TIMEOUT_MS = 8000


def _initialize_messages(message: Message) -> None:
    # The bundled Stats page renders sibling graphs from the same response.
    # Supply their empty message fields without querying collection statistics.
    for field in message.DESCRIPTOR.fields:
        if field.message_type is not None and not field.is_repeated:
            child = getattr(message, field.name)
            child.SetInParent()
            _initialize_messages(child)


def graph_response(counts: Iterable[int], scale_anchor: int) -> str:
    response = GraphsResponse()
    _initialize_messages(response)
    due = dict(enumerate(counts))
    # Future Due's All range uses the largest key as its right boundary.
    # The final zero-width bin provides a reference without displaying another bar.
    due[len(due)] = scale_anchor
    response.future_due.future_due.update(due)
    return b64encode(response.SerializeToString()).decode("ascii")


def histogram_script(filename: str) -> str:
    path = Path(__file__)
    return "\n".join(path.with_name(name).read_text(encoding="utf-8")
                     for name in ("native_histogram.js", filename))


def load_histogram(
    web: StatsWebView, source: str, payload: dict, previous_script: QWebEngineScript | None,
) -> QWebEngineScript:
    prefs = GraphPreferences(browser_links_supported=False, future_due_show_backlog=False)
    payload = {
        **payload,
        "nativeTitle": tr.statistics_future_due_title(),
        "renderTimeoutMs": RENDER_TIMEOUT_MS,
        "preferences": b64encode(prefs.SerializeToString()).decode("ascii"),
    }
    scripts = web.page().scripts()
    if previous_script is not None:
        scripts.remove(previous_script)
    script = QWebEngineScript()
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
    script.setRunsOnSubFrames(False)
    script.setSourceCode("const histogramPayload = " + dumps(payload) + ";\n" + source)
    scripts.insert(script)
    web.load_sveltekit_page("graphs", cache_bust=True)
    return script
