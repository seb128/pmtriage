# Model access in production

Type: task
Stage: 2
Status: resolved

## Question

HITL task for Sebastien: ask internally which model access is allowed for a service running in staging/production. Only Copilot through opencode, the Copilot SDK, or direct API keys / local models? Record the answer and any conditions. It decides how model calls are run.

## Comments

- 2026-11-09, Sebastien: the company has GitHub Copilot and OpenRouter
  subscriptions, with the same underlying models. Only OpenRouter allows
  creating designated API keys for systems ("if I understood correctly").
  Still to confirm before closing: that a system key is sanctioned for a
  staging service, and whether a spending limit can be set per key.

## Answer

Resolved 2026-11-09 by Sebastien: model calls go through **OpenRouter** with
a dedicated API key per system. He can create keys freely, staging included,
and set a budget limit per key. GitHub Copilot stays available for
interactive development only; it cannot issue system keys. Both give access
to the same underlying models.

Consequence: calls are plain HTTP to an OpenAI-compatible API, with no coding
harness (opencode) in the service, so tool-less steps are tool-less by
construction and each step can name its own model.
