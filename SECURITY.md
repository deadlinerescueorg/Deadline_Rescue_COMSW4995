# Security policy

Deadline Rescue is a course project (COMS W4995, Designing LLM Agents) maintained by a student team. We still take security reports seriously, especially for anything that could expose student data, API keys, or the agent's tool access.

## Reporting a vulnerability

Please **do not open a public issue**. Instead, use GitHub's private reporting:

1. Go to the repository's **Security** tab.
2. Click **Report a vulnerability** and describe the issue, how to reproduce it, and its impact.

We aim to acknowledge reports within a few days during the semester. Only the latest `main` branch is supported.

## Scope

In scope: the FastAPI backend (`intake/`, `scheduling/`, `agent/`), the React UI (`intake/ui/`), and the GitHub Actions workflows.

Out of scope: third-party services the project calls (for example OpenRouter or model providers) and denial-of-service by request volume against a local development server.
