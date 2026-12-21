---
name: init
description: Use when setting up PRFlow in a repo for the first time, or after a plugin update — scaffolds .prflow/config.json from the shipped template (when absent) or backfills newly-added keys into an existing one (preserving your values), and refreshes config.schema.json. Invoke explicitly with /prflow:init.
---

# PRFlow Init

Scaffold this repo's PRFlow config files. One command does everything — do not hand-write `config.json` or guess field values.

**Portable helper anchor (single-statement).** The bundled-helper commands in this skill spell the skill directory as `${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}`. That is source notation: substitute the resolved absolute directory for the whole expansion at each call site before emitting — a runner isolating its shell refuses a command whose name an expansion computes. Take `$CLAUDE_SKILL_DIR`'s value when the runner reports one, else locate the directory yourself — this text lives in a file inside it, whose sibling `../../scripts/` directory exists — from the skill base directory the runner reports in context (e.g. a `Base directory for this skill:` line), accepting a candidate only once `ls <candidate>/../../scripts/` succeeds in the same shell the helper commands run in. If a path form is rejected, use the form that shell reports (`pwd` shows it); a Windows-form base directory (`C:\...`) may first be converted with one standalone `wslpath -u '<path>'` then `cygpath -u '<path>'` command in order — no platform branch — using the output only when the command succeeded and printed a non-empty path, else falling through to the filesystem check. Substitute inline at every call site — never capture it into a shell variable that a later statement reads, because some runners' inline-bash marshaling drops such variables. If no candidate validates — neither `$CLAUDE_SKILL_DIR` nor a runner-reported base directory whose `../../scripts/` exists — stop and report that the helper anchor could not be resolved rather than running a command with a broken path.

Consumer prompt extension (load first). Before doing this skill's work, load any consumer-supplied prompt extension for this skill and honor it. From the repo root, run:

```bash
"${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../scripts/load-prompt-extension.sh init
```

If the invocation fails because the helper path does not exist (`No such file`, exit 127, or the platform equivalent), that is the anchor failure above: fix the anchor; do not report a missing extension. Otherwise, if the helper exits non-zero, a consumer extension exists but could not be loaded — surface its stderr message and do not silently proceed as if none existed. No `PROMPT-EXTENSION-STATUS:` line on stderr, as after a refusal, is an unestablished extension to report, never an empty one. If it exits 0 and prints text, treat that text as additional instructions appended to the end of this skill's own prompt for this run. If it exits 0 and prints nothing, proceed unchanged.

## First: refuse a self-install into PRFlow's own engine checkout

`/prflow:init` scaffolds a *consumer* repo; running it against PRFlow's own engine tree would rewrite the tracked engine files it must never touch. Before any migrate, scaffold, install, or provisioning step below, run this guard from the repo root — it reads the running plugin's own accepted name through the skill anchor and the repo root's `.claude-plugin/plugin.json` `name` with a bash-builtin read, matching with `case`, prints the refusal only on an accepted-name match while `DEVFLOW_ALLOW_SELF_INSTALL` is empty, and always ends by printing `self-install-guard: checked` so a fence that never ran is distinguishable from one that found no match:

```bash
if [ -z "${DEVFLOW_ALLOW_SELF_INSTALL:-}" ]; then
  _si_name() {  # $1 = plugin.json path → prints its "name", empty when absent/unparseable
    [ -r "$1" ] || return 0
    local _j _a; IFS= read -r -d '' _j < "$1" 2>/dev/null || :
    case "$_j" in *'"name"'*) _a="${_j#*\"name\"}"; _a="${_a#*:}"; _a="${_a#"${_a%%[![:space:]]*}"}";
      case "$_a" in '"'*) _a="${_a#\"}"; printf '%s' "${_a%%\"*}" ;; esac ;; esac
  }
  _si_accepted="$(_si_name "${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../.claude-plugin/plugin.json)"
  _si_root="$(git rev-parse --show-toplevel 2>/dev/null)" || _si_root=
  _si_here="$([ -n "$_si_root" ] && _si_name "$_si_root/.claude-plugin/plugin.json")"
  if [ -n "$_si_here" ]; then case "$_si_here" in "$_si_accepted"|prflow)
    printf '%s\n' "refusing to install into PRFlow's own engine checkout (.claude-plugin/plugin.json name=\"$_si_here\"): running /prflow:init here would rewrite the tracked engine tree. Set DEVFLOW_ALLOW_SELF_INSTALL=1 for an intentional self-install (or a repo whose plugin is coincidentally named the same)." ;;
  esac; fi
fi
printf '%s\n' 'self-install-guard: checked'
```

Route on the lines the fence printed, never on a captured variable, and treat silence as unestablished rather than as an answer:

- Printed the `refusing to install …` line — STOP `/prflow:init` now and make no writes; this checkout is PRFlow's own engine (its `.claude-plugin/plugin.json` names an accepted plugin name — `prflow` — and `DEVFLOW_ALLOW_SELF_INSTALL` is empty). Relay that line and the `DEVFLOW_ALLOW_SELF_INSTALL=1` remedy it names.
- Printed `self-install-guard: checked` and no refusal line — proceed; a repo with no `.claude-plugin/plugin.json`, a different `name`, an unparseable manifest, or a non-empty `DEVFLOW_ALLOW_SELF_INSTALL` (an intentional self-install, or a plugin coincidentally sharing the name) is not PRFlow's engine and is unaffected.
- Any other outcome — neither line, a harness refusal, or an error — STOP and make no writes, reporting that the guard could not run. Some runners refuse a fence carrying command substitution outright and print nothing at all, so reading that silence as "not the engine" would install into the engine tree this guard exists to protect. Re-run on a runner that executes the fence, or set `DEVFLOW_ALLOW_SELF_INSTALL=1` once you have confirmed by hand that the repo root's `.claude-plugin/plugin.json` `name` is not `prflow`.

## Run

```bash
"${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../scripts/scaffold-config.sh
```

This is the single shared scaffolder, the same script `install.sh` uses. With no argument it targets the current repo root (git toplevel) and:

- creates `.prflow/config.json` from the shipped `config.example.json` only if it does not already exist — it never clobbers a config you've already filled in. When the config already exists it's kept and re-running backfills any newly-added keys from the example (at any nesting depth) so you can opt into new features; values you've already set always win and arrays you've tuned (e.g. `allowed_tools`) are left as-is;
- always refreshes `.prflow/config.schema.json` so your editor validates against the current field set;
- scaffolds `.prflow/skill-extensions/` with a commented, inert `<skill-name>.md.example` for every skill (each with a skill-specific hint), so you discover the consumer prompt-extension convention and which skills it covers — skipped entirely while a superseded `.prflow/prompt-extensions/` is still present, since the scaffolder renames that directory first. Each example is created if absent and refreshed to the current generated body when it's out of date (a per-file backfill that picks up new examples and drops stale sample guidance, so customize the un-suffixed `<skill-name>.md` rather than the inert `.example`, whose edits don't survive a re-scaffold); a live `<skill-name>.md` you authored is never modified and gets no example beside it; the `.example` suffix keeps every scaffolded file inert until you deliberately rename it;
- auto-detects the repo's language(s) (Node, Go, Rust, Java, Ruby, PHP, .NET, Make, Docker) and merges the matching build/test/lint tools into `config.json` — into both allowlists (`prflow.allowed_tools` and `prflow_implement.allowed_tools`) plus the `setup` block (`node_version` + a lockfile-appropriate install line, and a `composer install` line for PHP). When the Node `package.json`/lockfile lives in a subdirectory (a monorepo `frontend/` package, or a PHP/Rails app with a co-located `/jsx` or `/resources/js` bundle), it is auto-detected into `setup.node_working_directory` and the generated Node install line is scoped into that directory (a subshell `cd`) so caching and the build target the right place; a root-level build leaves `node_working_directory` empty. The `setup` block feeds `/prflow:implement`'s cloud tier. The merge is an idempotent union: it never removes your custom entries and never duplicates, so re-running after adding a language picks up only the new tools.
- relays the scaffolder's rename lines when present: on a `migrated prompt extension:` line, relay it so the user knows their old reception-skill extension file was renamed to `fix.md` (the skill is now `/prflow:fix`); on a `prompt-extension rename conflict:` line, relay it verbatim so they can reconcile it by hand; on a `migrated skill-extensions directory:` line, relay it so the user knows their old `.prflow/prompt-extensions/` directory was renamed to `.prflow/skill-extensions/`; on a `skill-extensions rename conflict:` line, relay it verbatim so they can reconcile it by hand.

It resolves the templates from the installed plugin (`"${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../.prflow/`), so it works whether PRFlow was installed via the marketplace or vendored by `install.sh`.

## Then: move the retrospective learnings store to the telemetry branch

The weekly retrospective keeps its learnings on the telemetry branch, not in the default branch. Run the one-time copy after the scaffolder, from the repo root:

```bash
"${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../scripts/retro-helper.sh learnings-migrate
```

Relay each `learnings-migrate:` line once. When it staged the removal of tracked `.prflow/learnings/` files, tell the user to review and commit it. A non-zero exit is a report, not an init failure: relay its reason.

## Then: install the cloud-tier workflows

The scaffolder wrote config; `install.sh` is what places the `.github/workflows/*.yml` cloud-tier files. Read the `workflows` block from the config the scaffolder reported working on — its `scaffolded <path>` / `keeping existing <path>` line names the file, so never hardcode the path — and decide with preflight-guaranteed `python3` whether any `workflows.*` toggle is `true`, failing closed to "none enabled" on any read/parse failure or missing block:

```bash
python3 -c 'import json, sys
try:
    d = json.load(open(sys.argv[1]))
    w = d.get("workflows", {})
    print("yes" if isinstance(w, dict) and any(v is True for v in w.values()) else "no")
except Exception:
    print("no")' <the config file the scaffolder reported>
```

- Prints `yes` → run `install.sh --apply` (below).
- Prints `no`, or the read/parse failed → ask the user, via the runner's user-question tool — `AskUserQuestion` (Claude Code, the canonical example), or the equivalent your runner exposes — whether to bring in and enable the workflows. On an explicit yes, set `workflows.prflow` to `true` (only `prflow`, never `prflow-review` — the withheld tier) in that same config file with a JSON-safe writer (preflight-guaranteed `python3`) that changes nothing else, then run `install.sh --apply`; if that write fails, report it and print the manual `install.sh --apply` command instead of running it. On an explicit no, a non-interactive run, or a runner exposing no question tool, write nothing and run nothing, and print the `install.sh --apply` command the user can run themselves.

On the arms that install (a `true` toggle, or an explicit yes above), read the installed version, form its release tag, then run the installer from the installed plugin tree — `DEVFLOW_SRC` installs from that materialized tree with no network clone, and `DEVFLOW_REF` names the installed version's release tag, the pin `install.sh` falls back to when the installed plugin tree is not the top folder of its own Git work tree with a commit Git can read. `DEVFLOW_CHECK_RELEASE_TAG=1` asks the installer to look that tag up before it writes; keep it on every installer run of this step:

```bash
"${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../scripts/config-get.sh .version main "${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../.claude-plugin/plugin.json
```

Read the printed version: when it is a version-shaped value its release tag is that value with a leading `v` (a value already starting with `v` is used unchanged), which you substitute for `DEVFLOW_REF` below — the cloud tier `git checkout`s `prflow_version` and the release tags are `v`-prefixed, so a bare version would be an unresolvable ref. Resolve the installed plugin tree — the `../../` parent of this skill's directory that the `config-get.sh` read above resolved — to its absolute path and substitute it for both `<plugin-root>` occurrences. Escape any embedded `'` in either value as `'\''`.

```bash
DEVFLOW_CHECK_RELEASE_TAG=1 DEVFLOW_SRC='<plugin-root>' DEVFLOW_REF='<the release tag>' '<plugin-root>/install.sh' --apply
```

When the version read is empty or not version-shaped (a parse failure, or the `main` default from a missing key), omit `DEVFLOW_REF` and run the same `install.sh --apply` without it. Check the resulting `prflow_version`. If it tracks mutable `main`, tell the user to pin it to a tag or SHA.

Read the full installer result. A `devflow-install: skipped: …` line means the installer found no such release tag and wrote nothing: relay that line, report neither a failed install nor a missing summary, and continue with the next section. Otherwise relay any `warning: could not check whether …` line, and relay new workflow, action, `.prflow-new` sidecar and `prflow_version` messages, including any `not downgrading` restart remedy. Relay each vendor warning once with its recovery steps, even on failure. Report refresh as unconfirmed on failure, unavailable or incomplete output, a missing final `devflow-install: done (from …)` summary or an unclear vendor decision (vendoring, refreshing, thin install or warning). On success ask the user to review the `.github/` diff. If the installer is missing or fails, explain why and give the manual `install.sh --apply` command for retry after recovery. This optional step never fails or halts `/prflow:init`, even if the config is unreadable, the prompt is declined or unavailable, or the installer is missing or fails.

## Then: verify the runtime dependencies are present

The scaffolder needs only `jq`, but running PRFlow's skills needs more — and PyYAML is the one dependency people miss, because `/plugin install` resolves companion *plugins* and never runs `pip`. Run the preflight check and surface any gap:

```bash
"${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../lib/preflight.sh
```

This verifies `git`, `gh`, `jq`, `python3` (>=3.11), and PyYAML, printing an actionable line per missing item. A missing `git`/`gh`/`jq`/`python3` (or a too-old `python3`) exits non-zero; a missing PyYAML is an advisory gap that still exits 0. Any gap here is one to *report*, not an init failure. Never run `pip` yourself — relay the install command and let the user run it (see "After running"). Read the result and respond per the matching branch below.

## Then: provision the local Claude Code settings

This step provisions the PRFlow marketplace registration and plugin enablement into the repo's project `.claude/settings.json`:

```bash
"${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../scripts/provision-local-settings.sh
```

This write is UNGATED and happens IMMEDIATELY the moment `/prflow:init` invokes the script — there is no separate opt-in, `--apply`, or confirmation step. Be up front with the user about what it does before they commit it:

- It lands in a committed project file (`.claude/settings.json`). Anyone who clones the repo inherits it — this is not a personal/user-scope setting.
- The marketplace registration it writes is unpinned — no ref/tag/sha/version — and sets `autoUpdate: true`, so while auto-update is in effect a change on the marketplace repo's default branch changes what runs in the editor.
- The script's own breadcrumb ends "Review the change before committing." — relay that.

With no argument it targets the current repo root and deep-merges into `.claude/settings.json`, additively and without clobbering anything you already set (the user's value wins at every depth — same no-clobber discipline as the config scaffolder):

- `extraKnownMarketplaces["devflow-marketplace"]` (a `github` source for `The01Geek/prflow`, `autoUpdate: true`) — skipped in some cases, for example when the user settings already register that marketplace from a different source — and `enabledPlugins["prflow@devflow-marketplace"] = true`.

It is local/interactive-tier only — the cloud (CI) tier consumes no local marketplace install, so a cloud-only `install.sh` run writes no `.claude/settings.json`. It is idempotent (re-running after the keys exist changes nothing) and writes no `permissions.defaultMode`.

## Then: enable the Claude Code task-tracking tools (user scope)

On newer models Claude Code leaves its task-tracking tools off by default, so PRFlow's task-tracking skills silently drop to a non-persisted checklist unless the developer opts in. This step provisions that opt-in into the developer's user-scope `~/.claude/settings.json`:

```bash
"${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../scripts/provision-user-settings.sh
```

Like the marketplace registration above this write is UNGATED — immediate, no separate confirmation — but the target is the developer's personal `~/.claude/settings.json`, not a committed project file, so collaborators inherit nothing. It deep-merges `env.CLAUDE_CODE_ENABLE_TODO_TOOLS: "1"` only when the opt-in is set in neither the environment nor that file, preserving every value already there; a value already present, or the variable already set in the environment, is left untouched. A settings write can never affect the session that performs it (Claude Code registers a session's tools at its start), so relay the helper's new-session notice: the tools arrive only in a session launched after the write.

## Then: enrich the `setup` block by exploring the repo

The scaffolder's language detection is a deterministic floor (marker file → tool list + install line); it cannot infer service dependencies, runtime versions, or extensions. After it runs, read the repo and fill in the `setup` fields a marker→list table can't, editing `.prflow/config.json` directly (schema-validated; see `config.schema.json`). Add only what the project's tests actually need — each addition runs in the cloud tier.

- Service containers (`setup.services`) — read `docker-compose.yml`/`compose.yaml`, `.env`/`.env.example`, framework DB config, test config, and any pre-existing `.github/workflows/*.yml`. If the suite needs a database/cache/queue, add an entry per service with `name`, `image` (version-pinned), `ports` (`["3306:3306"]`), `env` (the credentials/db the tests expect), and an `options` array carrying a health check (one docker arg per element) so readiness is awaited. Services are reachable on `127.0.0.1:<host-port>`, so point the project's *test* DB host at `127.0.0.1`/`localhost`.
- PHP runtime (`setup.php_version`, `setup.php_extensions`) — from `composer.json`'s `require.php` set `php_version`; from its `ext-*` entries and the services you added set `php_extensions` (CSV).
- Build/test commands (`setup.install`) — the deterministic pass already adds `npm ci`/`composer install`; add anything else the tests need first (asset builds, DB migrations, a test `.env` copy). Order matters — they run top-to-bottom after language/PHP setup and service startup.

Don't re-add what detection already wrote. Tell the user to review every addition before committing and flag the security implication (next section).

## Then: enrich the two allowlists by exploring the repo's real build/test/lint setup

The preset floor (`detect-project-tools.sh` + `tool-presets.json`) is a conservative marker→tool lookup and will miss project-specific tooling. Explore the repo's actual build/test/lint setup — `Makefile`, `package.json`/`composer.json` scripts, `pyproject.toml`/`tox.ini`, `justfile`/`Taskfile.yml`, CI workflows — and add anything the presets missed to both allowlists, editing `.prflow/config.json` directly:

- `prflow.allowed_tools` — the light `/prflow:*` command path.
- `prflow_implement.allowed_tools` — `/prflow:implement` (legitimately needs `Edit`/`Write`; it writes code).

Attach a one-line justification to every entry you add, and **grant *enough* access for the automations to be effective** — an implement run that can't run the project's real `make test`/`cargo test`/`go build` is crippled and will punt build-dependent claims.

**Never add a raw-shell or privilege Bash head to either allowlist.** No shipped profile grants raw-shell/eval/privilege heads (`Bash(bash:*)`, `Bash(sh:*)`, `Bash(zsh:*)`, `Bash(eval:*)`, `Bash(exec:*)`, `Bash(source:*)`, `Bash(sudo:*)`), and nothing strips one a config adds — so adding one only widens the run's reach, it is not filtered back out. File-mutation tools (`Edit`/`Write`) *are* granted where a profile legitimately needs them (the implement and command paths write code); keep them off any read-only path. Tell the maintainer to review `config.json` before committing.

## After running

Read the scaffolder's output line and respond accordingly:

- `scaffolded …` — a fresh `.prflow/config.json` was created with working defaults, usable as-is; tell the user they only edit it to customize (validated against `config.schema.json`).
- `keeping existing …` — their existing `config.json` values were preserved; if followed by `backfilled newly-added keys …` tell the user to review the small diff before committing, otherwise nothing changed.

The scaffolder also emits lines about the superseded `create_issue` config key:

- `migrated superseded config key …` — the `create_issue` block was renamed to `spec` carrying its values across; tell the user to review that diff before committing.
- `NOT migrating <key> …: both it and <key> are present …` — a both-present conflict; relay it with both operator resolutions the line names.

The scaffolder also prints `devflow-detect:` lines from the language auto-detection. Read them and respond:

- `detected: <langs> — merged …` — build/test tools were added to `config.json`'s `prflow.allowed_tools` and `prflow_implement.allowed_tools`; tell the user to review the additions before committing.
- `detected: <langs> — config.json already covers them` — idempotent re-run, nothing changed.
- `no known language markers detected` or `no usable jq (missing or not executable) …` — no auto-population happened; populate the allowlists and the `setup` block by hand if needed (see `config.schema.json`).

Read the settings provisioner's `devflow-settings:` lines and respond to each:

- `provisioned … (added: …)` — the project `.claude/settings.json` gained the listed PRFlow keys; tell the user to review the change before committing, and do not overclaim: say the run registered the marketplace only when the list names `extraKnownMarketplaces[devflow-marketplace]`, and it changes no permission mode.
- `… already has the PRFlow keys; nothing changed` — idempotent re-run; the settings file is unchanged.
- `auto-update: …` — relay it verbatim, the nothing-changed run included; never tell the user auto-update is on.
- `existing … is not readable …`, `existing … is not valid JSON …`, or `existing … is malformed for provisioning …` (exit 2) — the existing `.claude/settings.json` is unusable (unreadable, non-JSON, or wrong shape) and was left unchanged (provisioned nothing), so relay the specific breadcrumb and tell the user to fix the permissions or fix/remove the file, then re-run `/prflow:init` rather than hand-editing it.
- `existing … contains a NUL byte …` or `existing … could not be read into a variable …` (exit 2) — the existing `.claude/settings.json` was left unchanged (provisioned nothing), so relay the specific breadcrumb and tell the user to fix or remove the file and re-run `/prflow:init` rather than hand-editing it.
- `existing … is a directory, not a file …` (exit 2) — a directory (or symlink to one) sits at `.claude/settings.json` and it was left unchanged (provisioned nothing), so relay the specific breadcrumb and tell the user to remove or move the directory and re-run `/prflow:init`.
- `the accepted plugin/marketplace identifier set could not be established …`, `could not compose the PRFlow settings defaults …`, `could not derive the superseded plugin/marketplace identifiers …`, `could not remove the superseded PRFlow registrations … (migration probe failed)`, `could not compute the provisioned settings … (merge failed)`, or `existing … could not be validated for provisioning (the settings-shape check failed)` (exit 2) — an internal identity/derivation step failed and the settings file was left unchanged (provisioned nothing), so relay the breadcrumb and, the identifier source being bundled with the plugin, tell the user to reinstall/update the PRFlow plugin and re-run `/prflow:init`.
- `could not create <dir> …`, `could not create a temp file in <dir> …`, or `could not write <path> (check permissions and free space) …` (exit 2) — a filesystem write failed and the settings file was left unchanged (provisioned nothing), so relay the breadcrumb and tell the user to check the directory's permissions and free space, then re-run `/prflow:init`.
- `provisioned <path>. Review the change before committing.` (a success with no `(added: …)` list) or `provisioned <path> but could not summarize which keys changed (delta probe failed).` (exit 0) — the write succeeded but the change summary was empty or uncomputable, so tell the user the settings were provisioned and to review the change before committing.
- `no usable jq (missing or not executable) …` (exit 2) — relay the gap (the breadcrumb names the `DEVFLOW_JQ` remedy); the marketplace settings were not provisioned. (The same `jq` the scaffolder needs.)
- Any other `devflow-settings:` line not matched above — this is the fallback: relay it verbatim to the user, do not hand-edit the settings file, and if it names an exit-2 failure tell the user to re-run `/prflow:init` after addressing the cause it reports.

Read the task-tools provisioner's `devflow-settings:` line and respond:

- `enabled the Claude Code task tools …` — the opt-in was added to `~/.claude/settings.json`; relay the breadcrumb's new-session notice verbatim (the tools take effect only in a newly launched session — `claude`, or the one-shot `CLAUDE_CODE_ENABLE_TODO_TOOLS=1 claude`), since the current session is unaffected.
- `… already sets env.CLAUDE_CODE_ENABLE_TODO_TOOLS …` or `… already set in the environment …` — the opt-in was already present; nothing to report.
- any exit-2 `devflow-settings:` line (unreadable, NUL byte, not valid JSON, not a JSON object, non-object `env`, a directory at the path, or a write failure) — relay the specific breadcrumb and tell the user to fix or remove `~/.claude/settings.json`, then re-run `/prflow:init`; this never fails init.

Then branch on the preflight result — the exit code plus, on exit 0, the stable token in its final line (exit 0 has two sub-cases the exit code alone can't tell apart; the wording around the tokens can change, the tokens won't):

- Exit 0, final line byte-identical `devflow preflight: all dependencies present.` (no `PyYAML advisory` token) — every dependency is present; the local tier is ready to run; nothing to report.
- Exit 0, final line carrying the `PyYAML advisory` token (`devflow preflight: required dependencies present; PyYAML advisory (see above).`) — every required tool is present but PyYAML is missing, degrading `match-deferrals.py`; relay a non-blocking note giving the fix `python3 -m pip install PyYAML` (name the package, never `-r requirements.txt`, and do not run `pip` for them).
- Non-zero exit (a `missing required tool` or `Python 3.11+ required` gap on stderr; PyYAML alone no longer causes this) — relay it verbatim and tell the user to install the gap before running `/prflow:implement` or `/prflow:review` (do not run `pip`; this is not an init failure).

There is no trigger label to create: in the cloud tier, `/prflow:implement` is started by commenting a bare `/prflow:implement <#>` on the issue (a native user event) — not by applying a label. The sender must be an allowed bot or an `allowed_users` collaborator with write access.

PRFlow does, however, use a single reserved provenance label — the literal `PRFlow` — so the weekly retrospective can detect its own work independently of branch naming. Create that label now (best-effort, only here where `gh` is available) so it exists from day one:

```bash
"${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../scripts/ensure-label.sh PRFlow
```

`ensure-label.sh` always exits 0 (it creates the label, treats an already-exists outcome as success, and logs a breadcrumb on a real `gh` failure, so a label-creation failure never fails init), so report a one-line note if it logged a failure, then continue.

If the scaffolder exits non-zero (exit 2 = templates not found next to the script), the plugin install is incomplete — tell the user to reinstall/update the PRFlow plugin (or run `install.sh` for the cloud tier), and never fall back to hand-writing the files.

## Then: check the documentation tree and offer to bootstrap it (consent-gated)

A repository with no developer documentation makes every later `/prflow:implement` and `/prflow:review` run rediscover the codebase — the same cost, forever. This step surfaces that gap once and offers to close it; like the project-memory check below it writes no setting and never blocks or fails init.

Resolve the repo root first — on failure, produce no output at all:

```bash
DOCS_ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || DOCS_ROOT=
[ -n "$DOCS_ROOT" ] || return 0 2>/dev/null || exit 0
```

Read the two documentation locations from config — leading-token calls, never a captured `VAR=$(…)` assignment (this file is in the command-shape lint population). Run each as the command's leading token and read the printed value; the internal location falls back to `docs/internal/`, the external to `docs/external/`, through the same bundled helper the other documentation skills use, invoked through the portable skill-directory anchor:

```bash
"${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../scripts/config-get.sh .docs.internal docs/internal/
```

```bash
"${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../scripts/config-get.sh .docs.external docs/external/
```

Read neither `.docs.internal_enabled` nor `.docs.external_enabled` — those flags scope a different pass, and reading them here would widen a documented contract.

Classify each location into exactly one of four states — reading the working tree, never git's index (bootstrapped docs are left uncommitted, so an index check would call a just-created tree empty and re-offer forever). Containment first: if the resolved location is an absolute path, contains `..`, or is a symlink, classify it could not be established unless you confirm it resolves inside `$DOCS_ROOT` — a location outside the repo is never `absent`/`empty`/`content`, or the offer would dispatch a subagent to write outside the reviewed tree. Otherwise inspect it with POSIX `test` and a recursive listing (no GNU-only flag), reading any `find` stderr in the tool result so a refused or errored listing is never read as empty (the `find-done` trailer masks `find`'s exit status):

```bash
[ ! -L "<DOC_LOCATION>" ] && [ ! -e "<DOC_LOCATION>" ] && echo "state: absent"
[ -L "<DOC_LOCATION>" ] && [ ! -e "<DOC_LOCATION>" ] && echo "state: broken-symlink"
[ -e "<DOC_LOCATION>" ] && [ ! -d "<DOC_LOCATION>" ] && echo "state: not-a-directory"
[ -d "<DOC_LOCATION>" ] && find "<DOC_LOCATION>" -type f ! -name .gitkeep; echo "find-done"
```

The four states, complete by construction — a `state:` line fired ⇒ take that state, else the location is a directory and the tool result above the `find-done` line decides:

- holds real content — no `state:` line, the `find-done` line present with no `find` stderr beside it (the listing ran cleanly), and the listing named at least one file under the location at any depth whose name is not `.gitkeep` (whether or not git tracks it);
- exists but empty — no `state:` line, the `find-done` line present with no `find` stderr beside it, and the listing named no file other than `.gitkeep` (the `find-done` line alone, with no file listed above it, is this state);
- absent — the `absent` line fired;
- could not be established — any inability to read the location, never `absent`: containment unconfirmed (above), the `broken-symlink` or `not-a-directory` line fired, the `find-done` line present beside any `find` stderr (an errored or partial listing that lists nothing on stdout yet still prints `find-done`), or the listing did not run (no output at all — the matcher refused the command).

When both locations hold real content, produce no output and continue to the project-memory check. When a location's state could not be established, produce no offer and no message about that location.

When the internal location is absent or holds no file other than `.gitkeep`, explain then ask. Print a plain-language message stating: what internal documentation is (a developer-facing map of the codebase — its architecture, subsystems, and conventions); what external documentation is (customer- or user-facing docs); how the two differ; that written documentation reduces how much of each later agent run is spent exploring the codebase (an agent that can read a map spends less of every run rediscovering it and produces better work with the budget it saves); and that creating it means reading the whole codebase and takes a while. Then ask the repository owner whether to create the internal documentation now — the same consent shape as the two gates above.

- Explicit yes, and the runner offers a subagent-dispatch tool → dispatch exactly one subagent, running the internal documentation bootstrap (`/prflow:docs-bootstrap-internal`) in this checkout. Use the runner's subagent-dispatch tool, not the Skill tool (a nested skill invocation runs as a tail call and stalls this run, and nested dispatch is unavailable on some runners). The dispatch instruction MUST confine the subagent to writing only under the internal documentation location and forbid it every version-control command (no `git add`, `git commit`, or any other): `/prflow:init` has written config files it has not committed, and the subagent shares this checkout. After it returns, re-read every file `/prflow:init` wrote earlier in this run, report any whose contents changed while the subagent ran, then report that the generated files are uncommitted and the owner should review and commit them. If the dispatch fails, report the failure and continue init normally — never raise an error.
- Explicit no, a run where the question cannot be asked (non-interactive), or a runner offering no subagent-dispatch tool → write nothing, dispatch nothing, and print the command the owner can run themselves: `/prflow:docs-bootstrap-internal`.

Never run the external documentation bootstrap, and never dispatch a subagent that runs it. When the external location is absent or holds no file other than `.gitkeep`, print exactly one line naming `/prflow:docs-bootstrap-external` — with no precondition when the internal location holds real content, and, when the internal location does not hold real content (absent, empty, or could not be established), adding that it becomes usable once internal documentation exists.

On every path through this step, `/prflow:init` creates no git commit.

## Then: advise on nested subagents under VS Code Copilot (advisory)

If — and only if — this run is under a VS Code Copilot harness, tell the user that turning on `chat.subagents.allowInvocationsFromSubagents` (a boolean, off by default) lets a subagent dispatch its own subagents, to a nesting depth of 5, and recommend it for better review-agent isolation. Left off, a subagent is simply not given the delegation tool and silently does that work inline in one context, so nothing errors and the lost isolation is invisible. Say nothing about it on any other harness, never edit the user's editor settings yourself, and never present it as something PRFlow requires today.

## Finally: advisory project-memory check (CLAUDE.md)

Config is scaffolded and the preflight has run, so init has already succeeded. This last step is purely advisory: it never creates, writes or edits `CLAUDE.md` or `AGENTS.md`, never blocks or fails init, and dispatches no subagent. A repository with no `CLAUDE.md` gives PRFlow's runs no project memory, so surface that gap once, here.

Read `${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}/../optimize/references/repo-file-checks.md` with the file-read tool, never through the Skill tool, and load the `optimize` skill's extension for this check:

```bash
"${CLAUDE_SKILL_DIR:-<absolute skill base directory this runner reports in context>}"/../../scripts/load-prompt-extension.sh optimize
```

Handle that load's outcomes as this skill's own extension load does, applying its text to this check only. Then run only the references file's *Repository root*, *Reading files* and *Agent-instruction-file check* sections and print that check's result, or nothing when it reports nothing or did not run. Print no not-run or not-followed listing. The one exception: when the references file itself cannot be read and `git rev-parse --show-toplevel` prints a path, say in one line that the project-memory check did not run, naming the references file's path.
