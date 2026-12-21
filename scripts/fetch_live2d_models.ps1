# TrailMate Live2D 离线模型批量拉取脚本
# 从高星公开 GitHub 仓库下载 Cubism 3/4/5 (.model3.json) 角色模型到 frontend/public/models/live2d/<id>/
# 用法: pwsh scripts/fetch_live2d_models.ps1 [-Only id1,id2] [-Force]
param(
    [string]$Only = '',
    [switch]$Force
)

$onlyList = @($Only -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$repoRoot = Split-Path -Parent $PSScriptRoot
$destRoot = Join-Path $repoRoot 'frontend\public\models\live2d'
$headers = @{ 'User-Agent' = 'TrailMate-Model-Fetcher' }

# 每个条目: id = 本地目录名; repo/branch/prefix = 仓库源目录; 其余为前端展示用元数据
$MANIFEST = @(
    # ---- Live2D 官方 Cubism 示例模型 (Live2D/CubismWebSamples) ----
    @{ id = 'ren';      repo = 'Live2D/CubismWebSamples'; branch = 'develop'; prefix = 'Samples/Resources/Ren/';  main = 'Ren.model3.json' }
    @{ id = 'rice';     repo = 'Live2D/CubismWebSamples'; branch = 'develop'; prefix = 'Samples/Resources/Rice/'; main = 'Rice.model3.json' }

    # ---- 碧蓝航线 Cubism 3 模型 (donjuanplatinum/AzurLane-Live2D) ----
    @{ id = 'enterprise';  repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/qiye_9/';         main = 'qiye_9.model3.json' }
    @{ id = 'belfast';     repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/beierfasite_2/';   main = 'beierfasite_2.model3.json' }
    @{ id = 'bismarck';    repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/bisimai_2/';       main = 'bisimai_2.model3.json' }
    @{ id = 'taihou';      repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/dafeng_2/';        main = 'dafeng_2.model3.json' }
    @{ id = 'laffey';      repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/lafei_4/';         main = 'lafei_4.model3.json' }
    @{ id = 'ayanami';     repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/lingbo/';         main = 'lingbo.model3.json' }
    @{ id = 'unicorn';     repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/dujiaoshou_4/';    main = 'dujiaoshou_4.model3.json' }
    @{ id = 'sirius';      repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/tianlangxing_3/';  main = 'tianlangxing_3.model3.json' }
    @{ id = 'yukikaze';    repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/xuefeng_3/';      main = 'xuefeng_3.model3.json' }
    @{ id = 'prinz_eugen'; repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/ougen_6/';         main = 'ougen_6.model3.json' }
    @{ id = 'atago';       repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/aidang_2/';        main = 'aidang_2.model3.json' }
    @{ id = 'akagi';       repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/chicheng_5/';      main = 'chicheng_5.model3.json' }
    @{ id = 'shinano';     repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/xinnong_3/';       main = 'xinnong_3.model3.json' }
    @{ id = 'cheshire';    repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/chaijun_3/';       main = 'chaijun_3.model3.json' }
    @{ id = 'formidable';  repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/kewei_4/';         main = 'kewei_4.model3.json' }
    @{ id = 'new_jersey';  repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/xinzexi_3/';       main = 'xinzexi_3.model3.json' }
    @{ id = 'shimakaze';   repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/daofeng_4/';       main = 'daofeng_4.model3.json' }
    @{ id = 'friedrich';   repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/feiteliedadi_3/';  main = 'feiteliedadi_3.model3.json' }
    @{ id = 'roon';        repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/luoen_4/';         main = 'luoen_4.model3.json' }
    @{ id = 'jean_bart';   repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/rangbaer_3/';      main = 'rangbaer_3.model3.json' }
    @{ id = 'richelieu';   repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/lisailiu_2/';      main = 'lisailiu_2.model3.json' }
    @{ id = 'ulrich';      repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/wuerlixi_3/';      main = 'wuerlixi_3.model3.json' }
    @{ id = 'vanguard';    repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/qianwei_2/';       main = 'qianwei_2.model3.json' }
    @{ id = 'helena';      repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/hailunna_4/';      main = 'hailunna_4.model3.json' }
    @{ id = 'suruga';      repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/junhe_4/';         main = 'junhe_4.model3.json' }
    @{ id = 'perseus';     repo = 'donjuanplatinum/AzurLane-Live2D'; branch = 'main'; prefix = 'live2d/yingxianzuo_3/';   main = 'yingxianzuo_3.model3.json' }

    # ---- 高人气原创/同人免费模型 ----
    @{ id = 'kurisu';   repo = 'Linaqruf/kurisu-04';            branch = 'main';   prefix = 'model/Kurisu04/';             main = 'Kurisu04.model3.json' }
    @{ id = 'firefly';  repo = 'hhjk21/Firefly-Companion-AI-';  branch = 'main';   prefix = 'resources/live2d/firefly/';   main = 'firefly.model3.json' }
    @{ id = 'murasame'; repo = 'HoshiKurea/live2d_modules';     branch = 'master'; prefix = 'Murasame_Yukata/';            main = 'Murasame_Yukata.model3.json' }
    @{ id = 'nahida';   repo = 'HoshiKurea/live2d_modules';     branch = 'master'; prefix = 'nahida/';                     main = 'nahida.model3.json' }
)

function Get-RepoTree([string]$repo, [string]$branch, [hashtable]$cache) {
    $key = "$repo@$branch"
    if ($cache.ContainsKey($key)) { return $cache[$key] }
    $tree = Invoke-RestMethod -Uri "https://api.github.com/repos/$repo/git/trees/$branch`?recursive=1" -Headers $headers -TimeoutSec 60
    if ($tree.truncated) { Write-Warning "$repo tree truncated; some files may be missing" }
    $cache[$key] = $tree.tree
    return $tree.tree
}

function Encode-Path([string]$path) {
    return (($path -split '/' | ForEach-Object { [uri]::EscapeDataString($_) }) -join '/')
}

$treeCache = @{}
$selected = $MANIFEST | Where-Object { $onlyList.Count -eq 0 -or $onlyList -contains $_.id }
$ok = 0; $fail = 0
foreach ($item in $selected) {
    $targetDir = Join-Path $destRoot $item.id
    if ((Test-Path (Join-Path $targetDir $item.main)) -and -not $Force) {
        Write-Host "[SKIP] $($item.id) 已存在" -ForegroundColor DarkGray
        $ok++
        continue
    }
    try {
        $tree = Get-RepoTree $item.repo $item.branch $treeCache
        $files = $tree | Where-Object { $_.type -eq 'blob' -and $_.path.StartsWith($item.prefix) }
        if (-not $files) { throw "prefix not found: $($item.prefix)" }
        New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
        $total = 0
        foreach ($f in $files) {
            $rel = $f.path.Substring($item.prefix.Length)
            if (-not $rel) { continue }
            $out = Join-Path $targetDir ($rel -replace '/', '\')
            $outDir = Split-Path -Parent $out
            if (-not (Test-Path $outDir)) { New-Item -ItemType Directory -Force -Path $outDir | Out-Null }
            $url = "https://raw.githubusercontent.com/$($item.repo)/$($item.branch)/$(Encode-Path $f.path)"
            $retry = 0
            while ($true) {
                try {
                    Invoke-WebRequest -Uri $url -Headers $headers -OutFile $out -UseBasicParsing -TimeoutSec 120
                    break
                } catch {
                    $retry++
                    if ($retry -ge 3) { throw }
                    Start-Sleep -Seconds (2 * $retry)
                }
            }
            $total += $f.size
        }
        if (-not (Test-Path (Join-Path $targetDir $item.main))) { throw "main model json missing after download" }
        Write-Host ("[OK]   {0,-12} {1,6:N1} MB  ({2} files)" -f $item.id, ($total / 1MB), $files.Count) -ForegroundColor Green
        $ok++
    } catch {
        Write-Host "[FAIL] $($item.id): $($_.Exception.Message)" -ForegroundColor Red
        $fail++
    }
}
Write-Host "`nDone. ok=$ok fail=$fail"
if ($fail -gt 0) { exit 1 }