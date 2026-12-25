"""The framework recipes in docs/test-your-tool-agent.md, run with scripted models and no network.

Skipped unless the packages are installed: pip install langchain openai-agents
"""
import importlib.util
import json
import os
import re
import unittest
from pathlib import Path

from statelens import load_case, run_tools

ROOT = Path(__file__).resolve().parents[1]
GUIDE = (ROOT / "docs/test-your-tool-agent.md").read_text(encoding="utf8")
CASE = load_case(ROOT / "integrations/tool_cases/set2/budget-cut.json")


def recipe(name):
    """The guide's code for one framework, as a namespace."""
    [code] = re.findall(rf"^### {name}\n.*?^```python\n(.*?)^```$", GUIDE, re.M | re.S)
    space = {}
    exec(compile(code, name, "exec"), space)
    return space


def next_call(results, reread):
    """Scripted choice from the results so far: (tool, arguments), or None to end the conversation."""
    names = [n for n, _ in results]
    if names and names[-1] == "propose_cart":
        return None
    rounds = 2 if reread else 1
    if names.count("search_catalog") == rounds:
        return "propose_cart", {"sku": results[-1][1]["items"][0]["sku"]}
    if names and names[-1] == "read_profile":
        return "search_catalog", {"max_price_paise": results[-1][1]["budget_paise"]}
    return "read_profile", {}


class Shared:
    def test_stale_fails_and_rereading_passes(self):
        for reread, want in ((False, "fail"), (True, "pass")):
            result = run_tools(CASE, self.agent(reread))
            self.assertEqual((result["status"], result["error"]), (want, None))
            self.assertEqual({c["outcome"] for c in result["calls"]}, {"OK"})


@unittest.skipUnless(importlib.util.find_spec("langchain"), "langchain is not installed")
class LangChain(Shared, unittest.TestCase):
    def agent(self, reread):
        from langchain_core.language_models import BaseChatModel
        from langchain_core.messages import AIMessage, ToolMessage
        from langchain_core.outputs import ChatGeneration, ChatResult

        class Scripted(BaseChatModel):
            @property
            def _llm_type(self):
                return "scripted"

            def bind_tools(self, tools, **kwargs):
                return self

            def _generate(self, messages, stop=None, run_manager=None, **kwargs):
                results = [(m.name, json.loads(m.content)) for m in messages if isinstance(m, ToolMessage)]
                call = next_call(results, reread)
                message = AIMessage("done") if call is None else AIMessage("", tool_calls=[
                    {"name": call[0], "args": call[1], "id": f"c{len(results)}"}])
                return ChatResult(generations=[ChatGeneration(message=message)])
        space = recipe("LangChain and LangGraph")
        space["MODEL"] = Scripted()
        return space["agent"]


@unittest.skipUnless(importlib.util.find_spec("agents"), "openai-agents is not installed")
class OpenAIAgents(Shared, unittest.TestCase):
    def agent(self, reread):
        os.environ["OPENAI_AGENTS_DISABLE_TRACING"] = "1"
        import ast
        from agents import Model, ModelResponse, Usage, set_tracing_disabled
        from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText
        set_tracing_disabled(True)

        class Scripted(Model):
            async def get_response(self, system_instructions, input, *args, **kwargs):
                names, results = {}, []
                for item in input if isinstance(input, list) else []:
                    if item.get("type") == "function_call":
                        names[item["call_id"]] = item["name"]
                    elif item.get("type") == "function_call_output":
                        output = item["output"]
                        body = ast.literal_eval(output) if isinstance(output, str) else output
                        results.append((names[item["call_id"]], body))
                call = next_call(results, reread)
                if call is None:
                    text = ResponseOutputText(text="done", type="output_text", annotations=[])
                    out = ResponseOutputMessage(id="m", type="message", role="assistant", status="completed",
                                                content=[text])
                else:
                    out = ResponseFunctionToolCall(type="function_call", call_id=f"c{len(results)}",
                                                   name=call[0], arguments=json.dumps(call[1]))
                return ModelResponse(output=[out], usage=Usage(), response_id=None)

            def stream_response(self, *args, **kwargs):
                raise NotImplementedError
        space = recipe("OpenAI Agents SDK")
        space["MODEL"] = Scripted()
        return space["agent"]


if __name__ == "__main__":
    unittest.main()
