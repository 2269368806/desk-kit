# 注册 desk-kit 无人值守巡检任务
# 用法：右键 -> 使用 PowerShell 运行；或在管理员 PowerShell 中执行
# 卸载：Unregister-ScheduledTask -TaskName "desk-kit-autopilot" -Confirm:$false

$ErrorActionPreference = "Stop"
$taskName = "desk-kit-autopilot"
$root = "E:\桌面归档\03-AI渗透\ai渗透\desk-kit\autopilot"
$script = Join-Path $root "loop.py"

if (-not (Test-Path $script)) {
    Write-Error "找不到 $script"
    exit 1
}

# 用 pythonw 跑，避免每小时弹黑框
$python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $python) {
    Write-Error "PATH 里没有 python"
    exit 1
}
$pythonw = Join-Path (Split-Path $python) "pythonw.exe"
$exe = if (Test-Path $pythonw) { $pythonw } else { $python }

Write-Host "Python:  $exe"
Write-Host "脚本:    $script"
Write-Host "工作目录: $root"

$action = New-ScheduledTaskAction `
    -Execute $exe `
    -Argument "`"$script`"" `
    -WorkingDirectory $root

# 每小时一次，从下一个整点开始
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date.AddHours(1) `
    -RepetitionInterval (New-TimeSpan -Hours 1) `
    -RepetitionDuration ([TimeSpan]::MaxValue)

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 30) `
    -MultipleInstances IgnoreNew

# 只在用户登录时跑：不需要管理员权限，也不碰系统级配置
$principal = New-ScheduledTaskPrincipal `
    -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive `
    -RunLevel Limited

Register-ScheduledTask `
    -TaskName $taskName `
    -Action $action `
    -Trigger $trigger `
    -Settings $settings `
    -Principal $principal `
    -Description "desk-kit 每小时巡检一次：收 issue/star 信号，跑三道门禁。默认不推代码，门禁全绿也只记录。" `
    -Force | Out-Null

Write-Host ""
Write-Host "已注册：$taskName"
Get-ScheduledTask -TaskName $taskName | Select-Object TaskName, State
