# External modules

This folder is the default mount point for the platform's one external module,
the **onboarding agent**. It is mounted into the `api` container at
`/app/data/modules`, where `apps/api/agent.py` imports the `onboarding_agent`
package from.

The folder ships empty. To use the agent, point the mount at a checkout of
[`digicities-onboarding-agent`](https://github.com/uesl-empa/digicities-onboarding-agent)
by setting `MODULES_HOST_PATH=<path to the checkout>` in `.env`, then run
`docker compose up -d`.

Everything in here except this README is git-ignored.

Details: [`docs/EXTERNAL_MODULES.md`](../docs/EXTERNAL_MODULES.md).
