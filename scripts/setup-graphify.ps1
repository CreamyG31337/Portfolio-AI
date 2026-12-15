#Requires -Version 5.1
<#
.SYNOPSIS
    Make graphify "just work" in every git repo on this machine.

.DESCRIPTION
    graphify's per-project wiring (skill, MCP server, reminder hooks, auto-rebuild
    git hooks) normally has to be set up repo by repo. This script moves all of it
    to user / global scope so every existing repo AND every new one gets it for free:

      1. Skill            -> `graphify install --platform claude` (~/.claude/skills)
      2. Graph MCP tools  -> user-scope `graphify` server (reads cwd's graphify-out)
      3. Reminder hooks   -> PreToolUse `graphify hook-guard` in ~/.claude/settings.json
      4. Auto-rebuild     -> global core.hooksPath = ~/.githooks (post-commit/checkout)
      5. Ignore artifacts -> graphify-out/ etc. in a global core.excludesFile

    Idempotent: safe to re-run. Run it once per machine after `git pull`.

    PREREQUISITE: graphify itself must be installed and on PATH. If it isn't, this
    script prints the install command and stops.

.NOTES
    The auto-rebuild hooks skip the C:\Projects workspace root and any repo
    containing a `.graphify-skip` file. Repos with their own core.hooksPath
    (e.g. this trading-bot repo's .githooks) keep their own hooks untouched.
#>
param(
    [string]$HooksDir     = (Join-Path $HOME ".githooks"),
    [string]$ExcludesFile = (Join-Path $HOME ".gitignore_global")
)

$ErrorActionPreference = "Stop"
function Say($m) { Write-Host "[setup-graphify] $m" }

# --- 0. prerequisite --------------------------------------------------------
$gfy = Get-Command graphify -ErrorAction SilentlyContinue
if (-not $gfy) {
    Write-Warning "graphify is not on PATH. Install it first, then re-run this script:"
    Write-Host "    uv tool install graphifyy" -ForegroundColor Yellow
    Write-Host "  (open a NEW shell afterwards so PATH picks up ~/.local/bin)"
    exit 1
}
Say "graphify found: $($gfy.Source)"

# --- 1. skill ---------------------------------------------------------------
Say "Installing /graphify skill (user scope)..."
& graphify install --platform claude | Out-Null

# --- 2. user-scope MCP server ----------------------------------------------
# No graph path => graphify-mcp defaults to graphify-out/graph.json in whatever
# repo Claude launches it from, so every project serves its own graph.
$mcpExe = Join-Path (Split-Path $gfy.Source) "graphify-mcp.exe"
if (-not (Test-Path $mcpExe)) { $mcpExe = "graphify-mcp.exe" }  # fall back to PATH
$claude = Get-Command claude -ErrorAction SilentlyContinue
if ($claude) {
    $existing = (& claude mcp list 2>&1) -join "`n"
    if ($existing -match '(?m)^graphify\b') {
        Say "User-scope MCP server 'graphify' already present."
    } else {
        Say "Adding user-scope MCP server 'graphify'..."
        & claude mcp add --scope user graphify $mcpExe | Out-Null
    }
} else {
    Write-Warning "claude CLI not found; skipped MCP server. Add later with:"
    Write-Host "    claude mcp add --scope user graphify `"$mcpExe`""
}

# --- 3. reminder hooks in ~/.claude/settings.json ---------------------------
$settingsPath = Join-Path $HOME ".claude\settings.json"
if (Test-Path $settingsPath) {
    $json = Get-Content $settingsPath -Raw | ConvertFrom-Json
} else {
    $json = [pscustomobject]@{}
}
if (-not $json.PSObject.Properties['hooks']) {
    $json | Add-Member hooks ([pscustomobject]@{}) -Force
}
$search = [pscustomobject]@{ matcher = "Bash|Grep"; hooks = @([pscustomobject]@{ type = "command"; command = "graphify hook-guard search" }) }
$read   = [pscustomobject]@{ matcher = "Read|Glob"; hooks = @([pscustomobject]@{ type = "command"; command = "graphify hook-guard read" }) }
$hasGuard = $false
if ($json.hooks.PSObject.Properties['PreToolUse']) {
    $hasGuard = ($json.hooks.PreToolUse | Out-String) -match 'graphify hook-guard'
}
if ($hasGuard) {
    Say "PreToolUse graphify hook-guard already present in settings.json."
} else {
    $existingPre = @()
    if ($json.hooks.PSObject.Properties['PreToolUse']) { $existingPre = @($json.hooks.PreToolUse) }
    $json.hooks | Add-Member PreToolUse (@($search, $read) + $existingPre) -Force
    $json | ConvertTo-Json -Depth 20 | Set-Content $settingsPath -Encoding UTF8
    Say "Added PreToolUse graphify hook-guard to settings.json."
}

# --- 4. global git hooks ----------------------------------------------------
New-Item -ItemType Directory -Force -Path $HooksDir | Out-Null
$repoHooks = Join-Path $PSScriptRoot "graphify-global-hooks"
foreach ($name in @("post-commit", "post-checkout")) {
    $dst = Join-Path $HooksDir $name
    $src = Join-Path $repoHooks $name
    if (Test-Path $src) {
        Copy-Item $src $dst -Force
        Say "Installed global hook: $dst"
    } else {
        Write-Warning "Hook template missing: $src (run from a fresh checkout)."
    }
}
$hp = (git config --global core.hooksPath) 2>$null
if ($hp -ne $HooksDir) {
    git config --global core.hooksPath $HooksDir
    Say "Set global core.hooksPath = $HooksDir"
} else {
    Say "Global core.hooksPath already set."
}

# --- 5. global excludes -----------------------------------------------------
$block = @(
    "graphify-out/",
    ".graphify/",
    ".graphify_*",
    ".graphify-skip"
)
if (-not (Test-Path $ExcludesFile)) { New-Item -ItemType File -Path $ExcludesFile | Out-Null }
$cur = Get-Content $ExcludesFile -Raw -ErrorAction SilentlyContinue
if ($cur -notmatch 'graphify-out/') {
    Add-Content $ExcludesFile ("`n# graphify artifacts (rebuilt locally; never committed)`n" + ($block -join "`n"))
    Say "Added graphify entries to $ExcludesFile"
} else {
    Say "Global excludes already cover graphify."
}
$ex = (git config --global core.excludesFile) 2>$null
if ($ex -ne $ExcludesFile) {
    git config --global core.excludesFile $ExcludesFile
    Say "Set global core.excludesFile = $ExcludesFile"
} else {
    Say "Global core.excludesFile already set."
}

Say "Done. New shells pick up the skill + hooks; the next commit in any repo builds its graph."
Say "Opt a repo out by dropping an empty .graphify-skip file in its root."
