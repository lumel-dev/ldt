<#
.SYNOPSIS
  Deja `ldt` listo para usar: en el PATH, y la regla para los agentes en su archivo de
  instrucciones global.

.DESCRIPTION
  Es idempotente: se puede correr las veces que haga falta. La regla se escribe entre
  marcadores, asi que una segunda corrida la reemplaza en vez de duplicarla.

  Por defecto escribe en `~/.claude/CLAUDE.md`. Con -AgentFile se puede apuntar a otro
  archivo (p. ej. `~/AGENTS.md`), y con -NoRule se saltea ese paso.

  Con -ToolsSync registra ademas una tarea semanal de Windows que corre `ldt tools sync`:
  Node, Python, uv y pnpm de esta maquina iguales a los de tus repos.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -AgentFile "$HOME\AGENTS.md"
#>
param(
    [string]$AgentFile,
    [switch]$NoRule,
    [switch]$ToolsSync
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $MyInvocation.MyCommand.Path

# --- 1. `ldt` en el PATH del usuario -----------------------------------------------
$bin = Join-Path $repo 'bin'
$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if ($userPath -notlike "*$bin*") {
    [Environment]::SetEnvironmentVariable('Path', "$userPath;$bin", 'User')
    Write-Host "PATH: agregado $bin (abrir una terminal nueva para que tome efecto)"
} else {
    Write-Host "PATH: $bin ya estaba"
}

# --- 2. regla para los agentes ------------------------------------------------------
# Es lo que hace que un agente sepa que `ldt` existe sin que haya que contarselo en cada
# sesion. Si preferis pegarla a mano, el texto esta en rules/ldt.md.
if (-not $NoRule) {
    if (-not $AgentFile) { $AgentFile = Join-Path $env:USERPROFILE '.claude\CLAUDE.md' }

    $rulePath = Join-Path $repo 'rules\ldt.md'
    $rule = (Get-Content $rulePath -Raw -Encoding UTF8) -replace '<RUTA-DEL-REPO>', ($repo -replace '\\', '/')
    $start = '<!-- ldt:start -->'
    $end = '<!-- ldt:end -->'
    $block = "$start`n$rule`n$end"

    $dir = Split-Path -Parent $AgentFile
    if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    if (Test-Path $AgentFile) {
        $md = Get-Content $AgentFile -Raw -Encoding UTF8
    } else {
        $md = ''
    }
    if ($md -match [regex]::Escape($start)) {
        $pattern = [regex]::Escape($start) + '[\s\S]*?' + [regex]::Escape($end)
        $md = [regex]::Replace($md, $pattern, [System.Text.RegularExpressions.MatchEvaluator] { param($m) $block })
    } else {
        if ($md.Trim().Length -gt 0) { $md = $md.TrimEnd() + "`n`n" }
        $md = $md + $block + "`n"
    }
    # Todo a LF, igual que install.sh. Git checkoutea la regla con CRLF en Windows y el
    # bloque quedaba con otros finales de linea que el resto; esto tambien repara los mezclados.
    $md = $md -replace "`r`n", "`n"
    # WriteAllText con UTF8Encoding($false): Set-Content -Encoding UTF8 mete BOM en PS 5.1.
    [System.IO.File]::WriteAllText($AgentFile, $md, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "regla: escrita en $AgentFile"
}

# --- 3. tarea semanal (opcional): Node, Python, uv y pnpm iguales a los repos -------
# `ldt tools sync` lleva esta maquina a las versiones que usan los repos en su rama default
# (nunca mas adelante). Corre los lunes a las 10; si la PC estaba apagada, apenas se prende
# (StartWhenAvailable). Va en la sesion del usuario y sin privilegios: Node y Python son
# instaladores de maquina, asi que winget pide confirmar el UAC en pantalla cuando les toca.
# Los repos se buscan al lado de este clon; si estan en otro lado, definir LDT_REPOS.
if ($ToolsSync) {
    $taskName = 'ldt tools sync'
    $py = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
    if (-not $py) { $py = (Get-Command python).Source }
    $action = New-ScheduledTaskAction -Execute $py -Argument "`"$(Join-Path $repo 'ldt.py')`" tools sync --fetch" -WorkingDirectory $repo
    $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday -At 10am
    $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1)
    $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
    Write-Host "tarea: '$taskName' (lunes 10:00, log en ~/.ldt/logs/tools-sync.log)"
}

# --- 4. dependencias ----------------------------------------------------------------
Write-Host ''
python (Join-Path $repo 'ldt.py') doctor
