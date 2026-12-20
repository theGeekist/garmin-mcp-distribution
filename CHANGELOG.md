# Public distribution changelog

Changes here describe the public client packages. Server changes are available only when deployed to the hosted service.

## 0.5.1

- Optimised the plugin logo to meet the current directory image requirements. Retains the four 0.5.0 customer-facing skills and the existing Garmin MCP connection.

## 0.5.0

- More reliable Garmin activity downloads and clearer recovery guidance. Open private replies and service messages in your assistant, send approved feedback, and find human support. Includes focused skills for data review, training, communications and troubleshooting.

## 0.4.1

- Clarifies the write-permission request as a non-destructive authorisation workflow, separate from read-only status checks and Garmin record changes. Retains explicit consent and confirmation for every Garmin mutation. Includes release-contract and test-suite improvements.

## 0.4.0

- Adds strength workout planning, exercise discovery, movement evidence and reconciliation, and a dedicated write-permission check. Improves Garmin response times, connection diagnostics and multilingual support. Saving still requires appropriate permissions and explicit confirmation.

## 0.3.14

- Removes cycle-record tools and endpoints from public access while retaining internal implementation.

## 0.3.13

- Automates public package builds, versioned GitHub Release assets, checksums and MCP Registry metadata from the reviewed public baseline.

## 0.3.12

- Refresh the Garmin review skill with clearer guidance for activities, health data, workouts and confirmed changes.
- Use the current cycle-tool names in the packaged guidance and review case.
- Clarify first-read privacy information and add support links for connection or service issues.
- Keep Geekist service announcements separate from Garmin results, with acknowledgement after display.
- Remove owner-administration instructions from public skills and Gemini guidance.
- Update the OpenAI listing copy, prompts and review cases; retain packages for Codex, Claude, Claude Code and Gemini CLI.

The package does not deploy changes to the hosted MCP service. Tool availability and descriptions depend on the service version and connected account.

## 0.3.6

- Publish versioned OpenAI, Codex, Claude, Claude Code and Gemini CLI packages with a shared Garmin review skill.
- Include connection, feedback and service-announcement guidance and package checksums.
