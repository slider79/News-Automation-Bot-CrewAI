"""An autonomous newsroom assistant: fetch, summarise, post, log.

newsbot.core      the work itself, plain functions with no agent in sight
newsbot.tools     those functions wrapped as CrewAI tools with @tool
newsbot.crew      the three agents and the tasks that chain them
newsbot.pipeline  one run, either through the crew or straight through
"""

__all__ = ["config", "core", "crew", "models", "pipeline", "record", "tools"]
