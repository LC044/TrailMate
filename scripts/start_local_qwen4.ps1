param(
    [string]$Extra = "",
    [int]$Ctx = 32768,
    [string]$Tag = "run",
    [ValidateSet('on','off')] [string]$Lazy = 'on',
    [string]$KvType = ""
)
# Restart llama-server (Qwen4-35B-A3B UD-IQ4_XS) with the given extra flags.
$ErrorActionPreference = 'Stop'
$srv   = 'D:\AI\llama.cpp\build\bin\Release\llama-server.exe'
$model = 'D:\AI\models\qwen4\UD-IQ4_XS\Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf'
$logOut = "D:\AI\llama.cpp\logs\$Tag.out.log"
$logErr = "D:\AI\llama.cpp\logs\$Tag.err.log"
New-Item -ItemType Directory -Force -Path 'D:\AI\llama.cpp\logs' | Out-Null

# stop previous instances of our built server
Get-CimInstance Win32_Process -Filter "Name='llama-server.exe'" | Where-Object { $_.ExecutablePath -eq $srv } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 2

$base = @(
    '--model', $model,
    '-c', "$Ctx",
    '-fa', 'on',
    '-ngl', '99',
    '--load-mode', 'mmap',
    '--lazy-mode', $Lazy,
    '-ot', 'per_layer_token_embd=CPU',
    '--host', '127.0.0.1', '--port', '8080',
    '--alias', 'qwen4-35b-a3b',
    '-np', '1',
    '--no-mmproj'
)
if ($KvType -ne "") { $base += @('-ctk', $KvType, '-ctv', $KvType) }
$all = $base + ($Extra -split '\s+' | Where-Object { $_ -ne '' })
$sw = [Diagnostics.Stopwatch]::StartNew()
$p = Start-Process -FilePath $srv -ArgumentList $all -RedirectStandardOutput $logOut -RedirectStandardError $logErr -WindowStyle Hidden -PassThru
$ok = $false
for ($i = 0; $i -lt 240; $i++) {
    Start-Sleep -Milliseconds 500
    try {
        $h = Invoke-WebRequest -Uri 'http://127.0.0.1:8080/health' -UseBasicParsing -TimeoutSec 2
        if ($h.Content -match 'ok') { $ok = $true; break }
    } catch {}
    if ($p.HasExited) { break }
}
"tag=$Tag pid=$($p.Id) ready=$ok load_seconds=$([math]::Round($sw.Elapsed.TotalSeconds,1)) extra=[$Extra] lazy=$Lazy ctx=$Ctx"
if (-not $ok) { Get-Content $logErr -Tail 25 -ErrorAction SilentlyContinue }
nvidia-smi --query-gpu=memory.used,memory.free --format=csv,noheader