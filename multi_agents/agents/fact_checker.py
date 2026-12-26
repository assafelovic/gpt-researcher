from .utils.views import print_agent_output
from .utils.llms import call_model

class FactCheckerAgent:
    def __init__(self, websocket=None, stream_output=None, headers=None):
        self.websocket = websocket
        self.stream_output = stream_output
        self.headers = headers or {}

    async def check_facts(self, research_state: dict):
        task = research_state.get("task")
        
        # Assemble a draft representation for the fact checker
        intro = research_state.get("introduction", "")
        conclusion = research_state.get("conclusion", "")
        data = research_state.get("research_data", [])
        
        sources = research_state.get("sources") or []
        draft = (
            f"Introduction:\n{intro}\n\nSections Data:\n{data}\n\n"
            f"Conclusion:\n{conclusion}\n\nReferences:\n{sources}"
        )

        prompt = [
            {
                "role": "system",
                "content": "You are a diligent Fact Checker Agent. Your goal is to review a research report draft, identify potential factual inaccuracies, hallucinations, or inconsistencies based on the provided research context, and decide if it needs to be sent back to the writer for revision.",
            },
            {
                "role": "user",
                "content": (
                    f"Original request: {task.get('query') or research_state.get('title', '')}\n\n"
                    f"Review the following draft for factual accuracy:\n\n{draft}\n\n"
                    "Check that the references use links present in the research data and "
                    "follow the original request's citation instructions. If you find critical "
                    "errors, list them so the writer can revise the draft. If the draft is "
                    "factually sound, return exactly the string 'None'."
                ),
            }
        ]

        response = await call_model(prompt, model=task.get("model"))
        return response

    async def run(self, research_state: dict):
        if self.websocket and self.stream_output:
            await self.stream_output(
                "logs",
                "fact_checking",
                f"Checking facts in the assembled draft...",
                self.websocket,
            )
        else:
            print_agent_output(f"Checking facts in the assembled draft...", agent="FACT_CHECKER")

        review = await self.check_facts(research_state)

        from .utils.none_sentinels import is_none_accept_response

        if is_none_accept_response(review):
            review = None
            if self.websocket and self.stream_output:
                await self.stream_output("logs", "fact_checking", "Draft accepted by Fact Checker.", self.websocket)
            else:
                print_agent_output("Draft accepted by Fact Checker.", agent="FACT_CHECKER")
        else:
            if self.websocket and self.stream_output:
                await self.stream_output("logs", "fact_checking", f"Fact Checker found issues: {review}...", self.websocket)
            else:
                print_agent_output(f"Fact Checker found issues: {review}...", agent="FACT_CHECKER")

        out = {"fact_check_notes": review}
        if review is not None:
            out["fact_check_revision_count"] = research_state.get(
                "fact_check_revision_count", 0
            ) + 1
        return out
