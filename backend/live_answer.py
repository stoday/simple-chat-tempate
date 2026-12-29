"""Forward public model text before Akasha 1.8.4 finishes buffering a turn."""

from time import monotonic

from langchain_core.messages import AIMessageChunk, ToolMessage


class LiveAnswer:
    """Observe one request's LangGraph stream, leaving Akasha in charge of tools."""

    def __init__(self, graph, emit):
        self.graph = graph
        self.emit = emit
        self.sent = ""
        self.pending = ""
        self.committed = ""
        self.last_flush = None
        self.calling_tool = False

    def stream(self, *args, **kwargs):
        for update in self.graph.stream(*args, **kwargs):
            if isinstance(update, tuple) and len(update) == 2:
                message, metadata = update
                if isinstance(message, ToolMessage):
                    self.finish("")
                    self.calling_tool = False
                elif isinstance(message, AIMessageChunk) and metadata.get("langgraph_node") == "model":
                    self.observe(message)
            yield update

    def observe(self, message):
        if message.tool_call_chunks or message.tool_calls or message.invalid_tool_calls:
            # Some models announce a tool only after emitting introductory text.
            self.calling_tool = True
            self.finish("")
        if self.calling_tool:
            return
        content = message.content
        if isinstance(content, list):
            content = "".join(
                block if isinstance(block, str) else block.get("text", "")
                for block in content
                if isinstance(block, str) or block.get("type") == "text"
            )
        if not content:
            return
        self.pending += content
        now = monotonic()
        # Send the first text immediately, then batch writes to SQLite.
        if self.last_flush is None or now - self.last_flush >= 0.05:
            self.emit({"delta": self.pending})
            self.sent += self.pending
            self.pending = ""
            self.last_flush = now

    def finish(self, text):
        # Akasha emits the complete answer once. Only forward the unseen suffix.
        if not text.startswith(self.sent):
            self.emit({"delta": self.committed + text, "replace": True})
        elif len(text) > len(self.sent):
            self.emit({"delta": text[len(self.sent):]})
        self.committed += text
        self.sent = self.pending = ""
        self.last_flush = None


def stream_answer(agent, prompt, emit):
    # Only the top-level agent is wrapped. SQL planning and repair agents stay private.
    graph = getattr(agent, "_agent", None)
    live = None
    if getattr(agent, "stream", False) is True and callable(getattr(graph, "stream", None)):
        live = LiveAnswer(graph, emit)
        agent._agent = live
    try:
        result = agent(question=prompt, include_thinking=True)
        if isinstance(result, str) or not hasattr(result, "__iter__"):
            result = [str(result)]
        for chunk in result:
            if live and isinstance(chunk, dict) and chunk.get("type") == "answer":
                live.finish(chunk["data"])
            else:
                yield chunk
    finally:
        if live:
            agent._agent = graph
