param(
    [string]$ProfileDirectory = $(if ($env:HERMES_HOME) { $env:HERMES_HOME } else { Join-Path $env:LOCALAPPDATA 'hermes' }),
    [string]$BaseUrl = 'http://127.0.0.1:8000'
)
$ErrorActionPreference = 'Stop'
try {
    $ready = Invoke-RestMethod -Uri "$BaseUrl/readyz" -TimeoutSec 5
    Write-Host "Capability Server: $($ready.status)"
} catch {
    Write-Host 'Capability Server readiness unavailable. Start start_push_test.ps1 first.'
}
$outboxPath = Join-Path $ProfileDirectory 'metadata_push/module/outbox.json'
if (-not (Test-Path -LiteralPath $outboxPath)) {
    Write-Host 'No Module outbox yet. Start Hermes with metadata_push enabled.'
    return
}
$journal = Get-Content -LiteralPath $outboxPath -Raw -Encoding UTF8 | ConvertFrom-Json
$journal.events | Select-Object -Last 12 | ForEach-Object {
    $request = $_.request
    $source = if ($request.source.tool_origin -eq 'MCP') { $request.source.mcp_server_id } else { $request.source.agent_id }
    [PSCustomObject]@{
        Company = $request.identity.company_id
        User = $request.identity.user_id
        Installation = $request.identity.device_id
        Connection = $_.response.source_connection_id
        CollectedAt = $request.collected_at
        Trigger = $request.trigger
        Source = $source
        Sequence = $request.source_sequence
        State = $_.state
        Backend = $_.response.storage_backend
        LastError = $_.last_error
    }
} | Format-Table -AutoSize
