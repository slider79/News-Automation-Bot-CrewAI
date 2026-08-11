"""The work, as plain functions. No CrewAI import anywhere in this package.

That is deliberate: it means the tests, and anything else that only needs to
fetch or summarise, can import from here without pulling in an agent framework.
"""
