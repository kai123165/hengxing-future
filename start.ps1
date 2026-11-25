param([switch]$NoBrowser)
& "$PSScriptRoot/scripts/service-control.ps1" -Action start -NoBrowser:$NoBrowser
