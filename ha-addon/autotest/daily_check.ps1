<#
 Daily check of the Radar Zone Learner, the everyday way. Run by hand once a week, or scheduled. Nothing is changed anywhere:
 it only reads (the app's status over MQTT, the daily export folders on the Home Assistant share) and writes ONE text file.

   1. python live_check.py --quality-only      the app's own quality counters and the export counters (needs paho-mqtt and the
                                               RZL_MQTT_* environment variables, see README.md; the password is never written)
   2. python replay\daily_report.py <newest daily folder>   the offline replay and the verdict of the newest day
                                               (-All: every daily folder, which also gives trend.csv over the kept days)

 Result: daily_check_<date>.txt in -OutDir (default autotest\out). The last line of the report is the verdict: OK / WATCH / CHECK.

 Usage (PowerShell, from anywhere):
   .\daily_check.ps1 -Share \192.168.8.233\share
   .\daily_check.ps1 -Share Z:\ -All -Baseline C:\rzl\baseline.json

 To run it every morning at 07:00 with Windows Task Scheduler (DOCUMENTATION ONLY, this script registers nothing). The task must run as
 your user, in a session where RZL_MQTT_HOST/PORT/USER/PASSWORD are set (set them as user environment variables once, not in this file):

   schtasks /Create /TN "RZL daily check" /SC DAILY /ST 07:00 /TR "powershell -NoProfile -ExecutionPolicy Bypass -File C:\dev\my\LedMatrixSensorNode\ha-addon\autotest\daily_check.ps1 -Share \192.168.8.233\share"

 Remove it again with:  schtasks /Delete /TN "RZL daily check" /F
#>
param(
    [string]$Share = "\192.168.8.233\share",     # the Home Assistant 'share' (Samba); the exports are in radar_zone_learner\daily below it
    [string]$OutDir = "",                         # default: autotest\out
    [string]$Baseline = "",                       # a baseline.json made with daily_report.py --make-baseline
    [switch]$All,                                 # report on every daily folder, not only the newest
    [int]$UtcOffsetMin = 120                      # your local time = UTC + this many minutes (summer 180, winter 120 for Kyiv)
)

$ErrorActionPreference = "Continue"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Addon = Join-Path (Split-Path -Parent $Here) "radar_zone_learner"
if ($OutDir -eq "") { $OutDir = Join-Path $Here "out" }
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$Stamp = Get-Date -Format "yyyy-MM-dd"
$Result = Join-Path $OutDir ("daily_check_" + $Stamp + ".txt")

$Lines = New-Object System.Collections.Generic.List[string]
$Lines.Add("Radar Zone Learner daily check, " + (Get-Date -Format "yyyy-MM-dd HH:mm"))
$Lines.Add("")

# 1. the live quality check (read-only)
$Lines.Add("== live_check.py --quality-only ==")
if ($env:RZL_MQTT_HOST) {
    $Live = & python -I -B (Join-Path $Here "live_check.py") --quality-only --out $OutDir 2>&1 | Out-String
    $Lines.Add($Live.TrimEnd())
} else {
    $Lines.Add("SKIPPED: RZL_MQTT_HOST is not set (see autotest\README.md)")
}
$Lines.Add("")

# 2. the daily report (read-only on the share)
$Lines.Add("== daily_report.py ==")
$Daily = Join-Path $Share "radar_zone_learner\daily"
if (-not (Test-Path $Daily)) {
    $Lines.Add("SKIPPED: no folder " + $Daily + " (is the share reachable? has the first 04:00 export happened?)")
} else {
    $Target = $Daily
    if (-not $All) {
        $Newest = Get-ChildItem -Path $Daily -Directory | Sort-Object Name | Select-Object -Last 1
        if ($Newest) { $Target = $Newest.FullName } else { $Target = "" }
    }
    if ($Target -eq "") {
        $Lines.Add("SKIPPED: the daily folder is empty")
    } else {
        $ReportDir = Join-Path $OutDir "daily_report"
        $Args = @("-I", "-B", (Join-Path $Addon "replay\daily_report.py"), $Target, "--out", $ReportDir, "--utc-offset-min", $UtcOffsetMin)
        if ($Baseline -ne "" -and (Test-Path $Baseline)) { $Args += @("--baseline", $Baseline) }
        $Rep = & python @Args 2>&1 | Out-String
        $Lines.Add($Rep.TrimEnd())
    }
}

$Lines | Set-Content -Path $Result -Encoding UTF8
Write-Host ($Lines -join "`n")
Write-Host ""
Write-Host ("Written to " + $Result)
