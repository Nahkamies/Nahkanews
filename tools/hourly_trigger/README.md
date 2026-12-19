# Nahkanews hourly trigger

A small Cloudflare Worker with one Cron Trigger. Once an hour it calls GitHub's
`workflow_dispatch` API for the `pages.yml` workflow. This replaces GitHub's
own `schedule` event, which can delay or drop hourly runs.

The Worker runs on Cloudflare's Workers Free plan: one cron trigger, about
24 invocations per day, well below the free limits.

## Secrets

`GITHUB_TRIGGER_TOKEN` is a fine-grained GitHub personal access token:

- repository: only `Nahkamies/Nahkanews`
- permission: `Actions: Read and write`
- no other repository or account permissions

It must exist only as a Cloudflare Worker secret. Never commit it to the repo
or put it in a GitHub Actions secret.

## Files

- `src/index.js` — sends `POST /repos/Nahkamies/Nahkanews/actions/workflows/pages.yml/dispatches`
- `wrangler.toml` — Worker name and the hourly UTC cron (`0 * * * *`)

## Manual operations

From this directory, with Wrangler authenticated:

```sh
wrangler deploy
wrangler secret put GITHUB_TRIGGER_TOKEN
```

The GitHub workflow can still also be run manually with `workflow_dispatch`;
only the unreliable GitHub `schedule` trigger is removed.
