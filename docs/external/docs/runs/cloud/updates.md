---
title: "Cloud Updates"
description: "Preview, apply and review a PRFlow cloud-tier update without losing your configuration."
---

Move an existing cloud installation to a newer PRFlow release, and keep the settings you changed.

The installer is review-first on an update: it previews by default, and it never silently overwrites a file you edited.

## Update in Three Steps

<Note>
  The examples below pin a specific release tag. Replace it with the tag you are moving to, from the [releases page](https://github.com/The01Geek/prflow/releases).
</Note>

<Warning>
  **Download the installer again at the new tag — do not re-run a saved copy.** Each release ships its own `install.sh` logic, so re-running an older installer against a newer release applies stale install steps to the new files. Before it writes anything, the installer compares its own bytes against the fetched release's `install.sh` (line-ending differences ignored) and, in apply mode, **stops before touching your repository** and prints the command that downloads the matching installer. A dry run prints the same warning and still shows the plan. Set `DEVFLOW_ALLOW_INSTALLER_DRIFT=1` to install with the mismatched copy anyway. A `curl … | bash` run, or a release that ships no `install.sh`, cannot compare and prints one line noting the self-check was skipped, then continues. If a stale installer copy (`install.sh`, `devflow-install.sh`, or `prflow-install.sh`) sits committed at your repository root, `/prflow:init` and the installer's scaffolding step also warn about it and name the download command.
</Warning>

<Steps>
  <Step title="Preview the Update">
    Download the newer installer and pass the same new tag as the payload.

    ```bash
    curl -fsSL https://raw.githubusercontent.com/The01Geek/prflow/v2.74.0/install.sh -o devflow-install.sh
    # read devflow-install.sh, then:
    DEVFLOW_REF=v2.74.0 bash devflow-install.sh
    ```

    On an existing installation this runs in dry-run mode. It does not intentionally change your repository, though it can create temporary files, and it does execute the script you downloaded. Read that file before you run it.
  </Step>
  <Step title="Apply It">
    ```bash
    DEVFLOW_REF=v2.74.0 bash devflow-install.sh --apply
    ```

    This refreshes the managed workflows, the composite actions and the configuration schema. It backfills newly added configuration keys and preserves the values and arrays you already set.
  </Step>
  <Step title="Review Before Committing">
    ```bash
    git status
    git diff
    ```

    Look for two things: changes under `.github/` that you accept, and any file ending in `.prflow-new`. The next section explains those.
  </Step>
</Steps>

## Resolve Preserved Files

The installer records a digest for each file it manages, in `.prflow/install-manifest.json`. On an update it decides file by file:

| **State of the File** | **What the Installer Does** |
| --- | --- |
| Unchanged since it was installed | Replaces it with the new version. |
| Modified locally | Preserves your version. |
| No verifiable recorded digest | Preserves your version. |

Whenever it reports a file as `PRESERVED`, it writes the proposed replacement beside it as `<path>.prflow-new`.

A file reported as `resolved` keeps your version because an earlier update already offered the same new version. To be offered that version again, remove the file's entry from `offered` in `.prflow/install-manifest.json`, keep the file valid JSON, and re-run the installer in apply mode.

<Steps>
  <Step title="Compare Each Sidecar">
    ```bash
    git status --porcelain --ignored | grep '.prflow-new'
    diff .prflow/config.schema.json .prflow/config.schema.json.prflow-new
    ```

    An empty list from the first command means nothing was preserved and there is nothing to merge.
  </Step>
  <Step title="Merge What You Need by Hand">
    Copy the changes you want into the file you maintain.
  </Step>
  <Step title="Delete the Sidecar">
    Remove each `.prflow-new` file once you have merged it. Sidecars are ignored by Git, so a broad `git add -A` will not commit them by accident.
  </Step>
  <Step title="Re-run the Installer in Apply Mode">
    Merging or adopting a sidecar changes the file's bytes, so the digest the installer recorded is now stale. When the preserved file is one the cloud implement gate depends on — `.github/workflows/devflow-implement.yml`, the `setup-project-env` action, or `.prflow/lint-manifest.json` — re-run the installer in apply mode (`--apply`, or `DEVFLOW_APPLY=1` for a `curl | bash` invocation) afterwards. Only that re-apply rebinds the `.prflow/install-state.json` marker to your merged bytes; skip it and the implement run refuses to start on every run. The apply that preserved the file warned you and named each affected sidecar.
  </Step>
</Steps>

<Warning>
  If Python cannot run, the installer cannot compare managed files or write the provenance manifest. It preserves every existing artifact and writes sidecars instead of risking your work. That is safe but it means nothing was updated in place. Fix Python, then run the same update again.
</Warning>

## Keep the Workflow and the Version Pin Together

The current workflow templates use the moving `anthropics/claude-code-action@v1` tag. The action can update independently of `prflow_version`, including between reruns of the same commit. Apply the refreshed workflows through the update steps above to replace an older action pin in your repository.

The bundled Claude Code version and the model IDs behind `sonnet` and `haiku` can change with those releases. Cloud runs through a gateway (`base_url`) can fail if it does not serve the new IDs. Map those aliases to models your gateway serves with `ANTHROPIC_DEFAULT_SONNET_MODEL` and `ANTHROPIC_DEFAULT_HAIKU_MODEL` in the selected [provider's `env` map](/docs/configuration/providers).

In a thin install, `prflow_version` in `.prflow/config.json` decides which plugin the installed workflows fetch at run time. The installer re-stamps an empty or SHA-shaped value, or the pin it recorded in `.prflow/install-manifest.json`, to the version it installed (never an older one, below), and preserves any other value you set by hand, such as a tag or a branch name. One exception: if your manifest predates this record, a release tag older than the one it last noted is advanced once. It never moves its own `vX.Y.Z` pin to an older `vX.Y.Z` release.

<Warning>
  Updating only the workflow files, or only `prflow_version`, can leave two halves of one feature out of sync. Run the installer with the new tag and review the resulting pin in the same change.
</Warning>

A current example makes the risk concrete. The skills that read `.prflow/skill-extensions/` ship inside the plugin, while the permission entries their delivery needs ship in the workflow files. Raising only `prflow_version` leaves that delivery unpermitted, and a refused delivery is not reported as a failure. The run looks normal and quietly applies less of your configuration.

<Note>
  In a vendored install, `prflow_version` is ignored — the committed `.prflow/vendor/prflow/` tree supplies the runtime, so update that tree instead. To keep the ignored pin from drifting silently, each cloud run now compares the committed copy's version against `prflow_version` and annotates the drift: a `::warning::` when `prflow_version` is an exact three-part semver tag (`v<x.y.z>`) that does not match the committed version, and a `::notice::` for any other `prflow_version` — a branch, a SHA, a partial or non-standard semver ref (`v1.2`, `v2.45.0-rc1`), or empty (or the committed `plugin.json` is unreadable). The check is advisory only — it never changes which copy runs. An apply run that finds a git-tracked `.prflow/vendor/prflow/` treats the repository as vendor mode automatically: it replaces the committed tree with the fetched release's plugin files, keeps `/vendor/` out of `.prflow/.gitignore`, and logs how to switch to a thin install — so CI stops running the old plugin after an upgrade.
</Note>

### Return a Pin to the Installer

If `prflow_version` holds a broken value, or one you set by hand and no longer want to manage, let the installer set it again:

<Steps>
  <Step title="Empty the Pin">
    Note the current value, then set `prflow_version` to `""` in `.prflow/config.json`. Do not commit yet.
  </Step>
  <Step title="Run Initialization Again">
    Run `/prflow:init` with a published PRFlow build: one whose release tag exists in the repository your cloud runs fetch PRFlow from.
  </Step>
  <Step title="Commit Only After the Cloud Install Succeeded">
    Commit `.prflow/config.json` and `.prflow/install-manifest.json` together. If the cloud install was skipped, did not run or failed, or if `prflow_version` is still empty, put the previous pin back before you commit.
  </Step>
</Steps>

<Warning>
  A committed empty pin stops every cloud run that fetches the plugin.
</Warning>

[Initialization](/docs/getting-started/initialization) can look up the build's release tag before it installs the cloud files. The result of that lookup does not change which pins the installer keeps and which it re-stamps.

## After the Update

Run `/prflow:init` locally in the repository. It backfills newly added settings into `.prflow/config.json` without replacing the values you set, and refreshes prompt-extension `.md.example` files whose content is out of date (never creating one beside a live `<skill>.md`). Then try one low-stakes command, such as `/prflow:review` on a throwaway pull request, before you rely on the automation again.

If something stops working after an update, see [Cloud-Run Problems](/docs/troubleshooting/cloud-runs) and [Cloud Recovery](/docs/runs/cloud/recovery).
