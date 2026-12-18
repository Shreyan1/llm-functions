# Security

LLM Functions is a one-person reference project. It publishes small functions for AI coding agents as readable, tested examples to copy and adapt. It has no releases and no paid support, but security reports are welcome and taken seriously.

## Reporting a problem

Please report privately through GitHub. Open the repository's **Security** tab and choose **Report a vulnerability**. This opens a private advisory that only you and the maintainer can see.

Please do not open a public issue for a problem that could hurt someone who has already copied the code. For anything else, such as a typo or a broken link, a public issue is fine.

A useful report names the function and language, says what an attacker controls (a repository, a URL, a model reply), and includes a short way to reproduce it.

## What is in scope

- The code of every published function, in Python, TypeScript and Rust, as it stands on the `main` branch.
- What a function's page, `llms.txt` and pseudocode say it does, where that claim is wrong in a way that makes it unsafe to rely on.
- The tools that build and publish the site (`tools/`, `.github/workflows/`) and the live site itself.

## What is out of scope

- The products named on pages as cross-references, such as Claude Code, Codex CLI or Gemini CLI. Please report to their makers.
- Your own integration, including a getter, runner or sandbox you wrote around a function, and changes made after copying.
- What a model says or does. Real-model results are measured, not promised, and a model ignoring instructions is not a bug in a function unless the function claims to stop it.
- Limits a page already states, such as a check described as "not a security boundary".

## Supported versions

There are no releases. Only the current `main` branch and the live site are supported, and fixes land there. Code copied earlier does not update itself, so each fix is listed under **Security fixes** in the README with the date, so you can check your copy.

## What to expect

- An acknowledgement within 7 days.
- An assessment and a plan within 30 days. Most fixes here are small and land sooner.
- When the fix is live, a public note on the affected page and in **Security fixes**, and a published GitHub advisory for anything serious.

This is a spare-time project, so these are targets, not guarantees.

## Credit

Reporters are thanked by name or handle in the fix note and advisory, unless they ask to stay anonymous.
