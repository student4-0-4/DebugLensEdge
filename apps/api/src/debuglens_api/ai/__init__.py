"""Optional AI analysis of incidents (ADR-015).

On an operator's request, a provider (a local Ollama model, or Claude through
Anthropic's API) reads a minimized, redacted brief of one incident and answers
with a summary and a ranking of the incident's deterministic hypotheses. Every
statement cites the evidence it rests on, and the API checks the citations.
The answer is advice: nothing acts on it.

Nothing here runs unless ``DEBUGLENS_API_AI_PROVIDER`` names a provider, and
only :mod:`debuglens_api.ai.anthropic_provider` imports the Anthropic SDK.
"""
