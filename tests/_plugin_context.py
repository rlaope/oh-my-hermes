"""A minimal plugin registration context for hook/tool-surface tests."""


class SearchContext:
    def __init__(self):
        self.tools = {}
        self.hooks = {}

    def register_tool(self, name, toolset, schema, handler, **kwargs):
        self.tools[name] = (schema, handler)

    def register_hook(self, name, handler):
        self.hooks[name] = handler
