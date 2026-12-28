<#
一键制作模板（仅入口，不直接执行业务任务）
  - 互斥防重复（当前用户全局命名互斥量，-DryRun 同样占用）
  - 定位 codex.exe：Get-AppxPackage OpenAI.Codex 的 InstallLocation\app\resources\codex.exe，找不到则回退 PATH
  - 把 %LOCALAPPDATA%\Programs\DeepSeek Harness\resources\runtime\cli\bin 加入 PATH
  - 对「视频号下载原片」原片计算 SHA256，对照「原片基线_20261222.csv」，无新增则退出
  - 有新增时启动交互式 codex --no-alt-screen，传入中文初始 prompt；Codex 再按需用
    dsh headless --patch DeepSeek开发现场\四片任务_deepseek账户.patch.yml（先核验 deepseek-flash）
  - -DryRun：只检查与打印计划，不执行任务
#>
[CmdletBinding()]
param(
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

$Root             = Split-Path -Parent $MyInvocation.MyCommand.Path
$VideoDir         = Join-Path $Root '视频号下载原片'
$BaselineCsv      = Join-Path $Root '原片基线_20261222.csv'
$PatchYml         = Join-Path $Root 'DeepSeek开发现场\四片任务_deepseek账户.patch.yml'
$DshBinDir        = Join-Path $env:LOCALAPPDATA 'Programs\DeepSeek Harness\resources\runtime\cli\bin'
$MutexName        = 'Global\AIXXL-START-TEMPLATES'
$InteractivePrompt = @'
请立即按 AGENTS.md 和《视频更新与模板制作流程.md》执行全部步骤，并做去重续做：
1. 扫描「视频号下载原片」，按 SHA256 对照「原片基线_20261222.csv」，并结合历次批次记录、任务队列和已有草稿去重；改名不重复做，同名换内容建新版本，已入队或失败的原任务从断点续做。
2. 本机 DeepSeek 自动初建（开发、批量执行、技术排障、回归测试交给 DeepSeek；自动阶段最多标为「待精修」）须在 dsh headless 中先核验实际运行模型为 deepseek-flash，再用 --patch DeepSeek开发现场\四片任务_deepseek账户.patch.yml 启动，选模或核验失败立即排查，不得悄悄切换模型。
3. Codex 亲自逐条二次修改精修副本，并在剪映实机验收（独立试填副本），不得把二改交回 DeepSeek；程序缺陷交 DeepSeek 修复后由 Codex 复核。
4. 只做本地模板与本地试填验收，不动线上监听、不写飞书、不代审、不发布。每批单建「模板制作记录\日期_批次」并留证据。
'@

$mutex = $null
$owned = $false
$exitCode = 0
try {
    # 1. 互斥防重复
    $mutex = [System.Threading.Mutex]::new($false, $MutexName)
    try { $owned = $mutex.WaitOne(0) }
    catch [System.Threading.AbandonedMutexException] { $owned = $true }  # 上一实例异常终止，已取得锁
    if (-not $owned) {
        Write-Host '检测到另一个「一键制作模板」正在运行，本次退出（防重复）。' -ForegroundColor Yellow
        $exitCode = 2
        return
    }
    Write-Host "启动：start-templates$(if ($DryRun) { ' -DryRun' } else { '' })" -ForegroundColor Cyan

    # 2. 定位 codex.exe（应用包目录优先，次选 PATH）
    $codex = $null
    try {
        $pkg = Get-AppxPackage -Name OpenAI.Codex -ErrorAction Stop | Select-Object -First 1
        if ($pkg -and $pkg.InstallLocation) {
            $candidate = Join-Path $pkg.InstallLocation 'app\resources\codex.exe'
            if (Test-Path -LiteralPath $candidate -PathType Leaf) { $codex = $candidate }
        }
    } catch {
        # 某些受限环境下 Get-AppxPackage 会失败，回退 PATH
    }
    if (-not $codex) {
        $cmd = Get-Command codex.exe -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($cmd) { $codex = $cmd.Source }
    }
    if (-not $codex) { throw '未找到 codex.exe（OpenAI.Codex 应用包与 PATH 均无）。' }
    Write-Host "codex: $codex"

    # 3. 加入 DeepSeek Harness CLI 到 PATH
    if ((Test-Path -LiteralPath $DshBinDir -PathType Container) -and (-not (($env:PATH -split ';') -contains $DshBinDir))) {
        $env:PATH = $DshBinDir + ';' + $env:PATH
    }
    $dsh = Get-Command dsh.cmd -ErrorAction SilentlyContinue | Select-Object -First 1
    Write-Host "dsh: $(if ($dsh) { $dsh.Source } else { '未找到' })"

    # 4. 计算「视频号下载原片」原片 SHA256，对照基线
    if (-not (Test-Path -LiteralPath $VideoDir -PathType Container)) { throw "未找到原片目录：$VideoDir" }
    if (-not (Test-Path -LiteralPath $BaselineCsv -PathType Leaf)) { throw "未找到基线文件：$BaselineCsv" }

    $baselineHashes = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($row in (Import-Csv -LiteralPath $BaselineCsv -Encoding UTF8)) {
        $h = [string]$row.Hash
        if ($h) { [void]$baselineHashes.Add($h.Trim()) }
    }

    $videos = @(Get-ChildItem -LiteralPath $VideoDir -File | Where-Object { $_.Extension -match '^\.(mp4|mov|m4v|mkv|webm|avi|flv)$' })
    $newVideos = New-Object System.Collections.ArrayList
    foreach ($v in $videos) {
        $sha256 = [System.Security.Cryptography.SHA256]::Create()
        $stream = $null
        try {
            $stream = [System.IO.File]::OpenRead($v.FullName)
            $hash = ([System.BitConverter]::ToString($sha256.ComputeHash($stream))).Replace('-', '')
        } finally {
            if ($stream) { $stream.Dispose() }
            $sha256.Dispose()
        }
        $inBaseline = $baselineHashes.Contains($hash)
        if (-not $inBaseline) { [void]$newVideos.Add($v) }
        $mark = if ($inBaseline) { '基线' } else { '新增' }
        Write-Host ("  [{0}] {1} {2}" -f $mark, $hash.Substring(0, 12), $v.Name)
    }
    Write-Host ("扫描 {0} 个原片，基线 {1} 条，新增 {2} 个。" -f $videos.Count, $baselineHashes.Count, $newVideos.Count)

    if ($newVideos.Count -eq 0) {
        Write-Host '无新增原片，退出。' -ForegroundColor Green
        return
    }

    # 5. 组装初始 prompt
    $prompt = $InteractivePrompt.Trim() + "`r`n本次对照基线「原片基线_20261222.csv」识别出新增原片共 " + $newVideos.Count + " 个，请自行扫描「视频号下载原片」并按流程去重续做，不要重复做。"
    $codexArgs = @('--no-alt-screen', $prompt)
    $dshExample = 'dsh --profile headless --patch ' + [char]34 + $PatchYml + [char]34 + ' <task>'
    $dshVerify  = '（启动前先核验 deepseek-flash：查看实际运行日志中的模型名/任务号/首步结果，不满足即停止）'

    if ($DryRun) {
        Write-Host '--- DryRun：不执行任务，仅打印计划 ---' -ForegroundColor Cyan
        Write-Host "codex 工作目录: $Root"
        Write-Host ("codex 命令行: `"{0}`" {1}" -f $codex, ($codexArgs -join ' '))
        Write-Host "dsh 示例: $dshExample $dshVerify"
        Write-Host ("DeepSeek 补丁: {0} (存在: {1})" -f $PatchYml, (Test-Path -LiteralPath $PatchYml -PathType Leaf))
        Write-Host 'DryRun 结束，未执行任何任务。' -ForegroundColor Green
        Start-Sleep -Milliseconds 4000
        return
    }

    # 6. 交互式启动 codex（--no-alt-screen）
    Write-Host '启动交互式 Codex...' -ForegroundColor Cyan
    Push-Location -LiteralPath $Root
    try {
        $ErrorActionPreference = 'Continue'
        & $codex @codexArgs
        $code = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    if ($code -ne 0) { throw "codex 退出码 $code" }
}
catch {
    Write-Host "失败：$($_.Exception.Message)" -ForegroundColor Red
    if ($exitCode -eq 0) { $exitCode = 1 }
}
finally {
    if ($mutex) {
        if ($owned) { try { $mutex.ReleaseMutex() } catch { } }
        $mutex.Dispose()
    }
}

if ($exitCode -ne 0) { exit $exitCode }
