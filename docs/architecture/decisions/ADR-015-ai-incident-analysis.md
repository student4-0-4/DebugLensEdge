# ADR-015: Optional AI analysis of incidents

- **Status:** Accepted (implemented in Phase 8)
- **Date:** 2026-11-27

## Context

[ADR-005](ADR-005-optional-ai.md) decided that AI is never required, sits
behind an adapter, is disabled by default, receives only minimized and redacted
data that operators can inspect, and only advises. Correlation already explains
incidents deterministically: it groups findings and proposes hypotheses that
cite their evidence ([ADR-013](ADR-013-correlation-and-hypotheses.md)). What it
cannot do is read event messages the way a person would, or weigh competing
hypotheses against each other. Phase 8 adds the first AI capability for that.

Two facts shape the design. Event content is written by devices and is
untrusted: a message can contain text that looks like an instruction to a model
(prompt injection). And a remote provider is a separate trust zone
([ADR-004](ADR-004-local-first.md)): whatever is sent there leaves the
installation.

## Decision

### 1. One capability: an advisory analysis of one incident

On an operator's request, a provider reads a brief of one incident and returns:

- a **summary**: up to six short statements about what happened, each citing
  the findings and events it rests on;
- a **ranking** of the incident's deterministic hypotheses, from the most to the
  least likely cause, each with a reason and citations.

The model cannot add findings, hypotheses, or causes, and nothing acts on its
answer. The deterministic hypotheses are shown first and are never changed by
an analysis.

### 2. Two providers behind one port

The `AnalysisProvider` port (`debuglens_api/ai/provider.py`) builds a provider's
request and sends it. There are two adapters:

| Provider    | Location | How                                                                                      |
| ----------- | -------- | ---------------------------------------------------------------------------------------- |
| `ollama`    | local    | A model on an Ollama server that the operator runs: `POST /api/chat` with `stream: false`, the output's JSON Schema as `format`, `temperature: 0`, and a context window (`num_ctx`) sized to the request. Standard library only (`urllib.request`). |
| `anthropic` | remote   | Claude through Anthropic's official `anthropic` SDK, in the optional extra `debuglens-api[anthropic]`: the Messages API with structured output (`output_config.format`), adaptive thinking at effort `high`, and Anthropic's server-side fallback (`fallbacks: "default"`) for requests the model declines. The default model is `claude-opus-5-5`. |

- AI is off unless `DEBUGLENS_API_AI_PROVIDER` names a provider. Ollama needs a
  model (`DEBUGLENS_API_AI_MODEL`); Anthropic needs an API key
  (`DEBUGLENS_API_AI_ANTHROPIC_API_KEY`), which is passed to the SDK
  explicitly: credentials in the environment or in profile files are never
  used.
- Provider URLs on another machine must use HTTPS (with a verified certificate)
  unless an operator sets `DEBUGLENS_API_AI_ALLOW_INSECURE`. Requests ignore
  proxy settings from the environment and follow no redirects, so the brief
  goes only to the configured URL.
- The SDK's own OpenTelemetry spans are switched off, and its loggers (and
  those of its HTTP client) are capped at warnings, because they would
  otherwise log request bodies at debug level.
- "Local" means a model server that the operator runs. Ollama can also run
  hosted "cloud models" through the same local API; operators who use Ollama
  for privacy run it with `OLLAMA_NO_CLOUD=1`.

### 3. The brief: minimized and redacted

The brief is a JSON document built from stored data:

- the incident's severity, time span, and counts;
- up to 40 findings, earliest first (rule, title, rule description, severity,
  device, time span, evidence count);
- all of its hypotheses (basis, cause, effects, the hypothesis rule's title and
  description, citations);
- up to 60 events: those the hypotheses cite, then the first evidence events
  of each finding, then the trace's events of severity warning or worse.

Each event is reduced to its device and component, kind, name, severity,
occurrence time, trace, and its payload's essentials: a metric with its value
and unit; a log message, logger, and exception type and message; or a security
category, action, outcome, actor, and target. Up to 16 attributes are kept.
Before anything is copied, the SDK's default `Redactor` removes secrets and
e-mail addresses, and text is cut to fixed lengths. The brief never contains
stack traces, SDK details, observation times, span ids, or the ids of events,
findings, incidents, and traces: labels replace them (`F1` for findings, `H1`
for hypotheses, `E1` for events, `T1` for traces). Device ids and rule ids are
kept, because the analysis needs them. What each label stands for stays in the
API. The brief is at most 64 KiB, and it says how many findings and events it
leaves out.

### 4. Operators see exactly what is sent, and approve that

- `GET /api/v1/incidents/{incident_id}/analysis-request` shows the provider,
  the model, the URL, the exact request body (instructions, brief, and output
  schema), and its SHA-256 digest.
- `POST /api/v1/incidents/{incident_id}/analyses` must quote that digest. If the
  incident changed in the meantime, the request is refused with `409`, and the
  operator reviews the new brief. The stored analysis keeps the exact request
  it was approved with.

### 5. Analyses run in the background and are bounded

- An analysis is `pending`, then `running`, then `completed` or `failed`. A
  background task works through them one at a time and calls the provider in a
  worker thread, with a timeout (`DEBUGLENS_API_AI_TIMEOUT_SECONDS`, default
  300).
- Each incident has at most one waiting analysis, and at most 20 wait in all.
  The 20 newest analyses of each incident are kept.
- An analysis that is still running after three times the timeout and a minute
  (its process stopped) is marked failed, and so is one whose process is shut
  down while it waits for the provider. When the provider configuration changes
  or AI is switched off, waiting analyses are failed rather than sent somewhere
  the operator did not approve.

### 6. Answers are validated, and so are their citations

- The answer must be JSON that matches the output schema. The schema lists the
  brief's labels, so providers with constrained decoding cannot cite anything
  else, and the API checks again in any case.
- A statement that cites a label the brief did not contain, cites nothing, or is
  longer than 600 characters is left out and counted. So is a ranking entry
  that names an unknown or repeated hypothesis. If nothing valid remains, the
  analysis fails.
- The API maps citations back to finding and event ids, and each ranked
  hypothesis back to its content as it was sent. The text is kept and shown as
  plain text.

### 7. Labeled, advisory, and following the evidence's lifecycle

- Every analysis is marked `ai_generated` in the API and labeled "AI-generated,
  advisory" in the dashboard, with the provider and the model that answered.
  The dashboard says when the incident changed after an analysis was
  requested.
- An analysis holds copies of event content. It is deleted with its incident,
  with any device whose events its request holds, and by retention as soon as
  an event that it holds is deleted. When incidents merge, their analyses move
  to the merged incident.
- Analyses are not part of Incident Capsules; capsule format version 1 is
  unchanged.
- Requests, starts, completions, and failures are logged with the operator,
  the incident, the analysis id, the provider, the model, and sizes, but never
  with the brief, the answer, or the API key.

## Consequences

**Positive**

- Operators get a readable explanation of an incident and a second opinion on
  its hypotheses, which they can check claim by claim against the cited
  evidence.
- A local model keeps everything on machines the operator runs, with no new
  Python dependency. The remote provider and its SDK are opt-in.
- What a provider receives is visible before it is sent and is recorded
  afterwards.

**Negative**

- Models can be wrong, and event content can try to steer them (prompt
  injection). Citations are checked, but citing evidence does not make a
  statement true. The answer stays advice that a person must verify.
- Choosing a remote provider sends the brief to that provider, where its terms
  and data handling apply. The brief is minimized and redacted, but it still
  contains event content.
- Local models need capable hardware, and small models produce weaker
  analyses.
- Stored analyses duplicate parts of event content. Retention and deletion
  remove them together with the events.

## Alternatives considered

- **The chat-completions API that many local servers offer** (llama.cpp, LM
  Studio, vLLM). Deferred: it reaches more runtimes, but its structured output
  varies between servers. It can be added later as another adapter of the same
  port.
- **Automatic analysis of every incident.** Rejected: it would send data
  without an operator deciding so for each incident, and it would spend
  compute or money on incidents nobody reads.
- **Analyses shown once and not stored.** Rejected: without a stored record,
  nobody can check later what was sent, or what the model answered.
- **Letting the model propose new causes.** Rejected for now: such causes could
  not be checked against the deterministic evidence the way a ranking can.
- **Pseudonymizing device ids, actors, and addresses.** Deferred: event text
  can still identify them, so the protection would be partial and misleading
  (as for capsules, [ADR-014](ADR-014-incident-capsule.md)).
