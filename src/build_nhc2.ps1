$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot   # 仓库根（脚本在 src/ 下）
$gl   = Join-Path $root 'glossary'

# ---------- 1. 收集原始条目 ----------
$raw = New-Object System.Collections.Generic.List[object]
Get-ChildItem (Join-Path $gl 'nhc') -Filter '*.csv' | ForEach-Object {
    $cat = $_.BaseName -replace '_zh-CN$',''
    Get-Content $_.FullName -Encoding UTF8 | Select-Object -Skip 1 | ForEach-Object {
        $line = $_.Trim(); if (-not $line) { return }
        $i = $line.IndexOf(',')
        if ($i -lt 1) { return }
        $rest = $line.Substring($i+1)
        $j = $rest.LastIndexOf(',')
        $en = $line.Substring(0,$i).Trim()
        $zh = if ($j -gt 0) { $rest.Substring(0,$j).Trim() } else { $rest.Trim() }
        if (-not $en -or -not $zh) { return }
        $raw.Add([pscustomobject]@{ en=$en; zh=$zh; cat=$cat })
    }
}
'原始条目 = ' + $raw.Count

# ---------- 2. 逐条过滤 ----------
$clean = New-Object System.Collections.Generic.List[object]
foreach ($r in $raw) {
    $en = $r.en
    # 只取第一个逗号片段（多译并列里的主译名），避免 "cardiac function,Killip class I" 这类错配
    $first = ($en -split '[,;，；]')[0].Trim()
    if (-not $first) { continue }
    if ($first.Length -lt 3) { continue }
    if ($first -notmatch '[A-Za-z]{2}') { continue }        # 必须含至少 2 个连续字母
    if ($first -match '[\u4e00-\u9fa5]') { continue }       # 英文列混中文
    if ($first -match '^\d') { continue }                    # 1型糖尿病 之类数字开头
    if ($first.Length -gt 80) { continue }
    $clean.Add([pscustomobject]@{ en=$first; zh=$r.zh; cat=$r.cat })
}
'片段过滤后 = ' + $clean.Count

# ---------- 3. 歧义过滤：同一英文对应多个不同中文 => 整组丢弃 ----------
$enTargets = @{}
foreach ($r in $clean) {
    $k = $r.en.ToLowerInvariant()
    if (-not $enTargets.ContainsKey($k)) { $enTargets[$k] = New-Object System.Collections.Generic.HashSet[string] }
    [void]$enTargets[$k].Add($r.zh)
}
$ambig = @{}
foreach ($k in $enTargets.Keys) { if ($enTargets[$k].Count -gt 1) { $ambig[$k] = $enTargets[$k].Count } }
'歧义英文（对应多译）= ' + $ambig.Count

$final = New-Object System.Collections.Generic.List[object]
$seen  = @{}
$dropped = 0
foreach ($r in $clean) {
    $k = $r.en.ToLowerInvariant()
    if ($ambig.ContainsKey($k)) { $dropped++; continue }
    if ($seen.ContainsKey($k)) { continue }
    $seen[$k] = 1
    $final.Add($r)
}
'因歧义丢弃 = ' + $dropped
'最终唯一术语 = ' + $final.Count

# ---------- 4. 输出全量 + 分科室 ----------
$allFile = Join-Path $gl 'nhc_全部学科_zh-CN.csv'
$lines = New-Object System.Collections.Generic.List[string]
$lines.Add('source,target,tgt_lng')
foreach ($r in $final) { $lines.Add("$($r.en),$($r.zh),zh-CN") }
Set-Content -Path $allFile -Value $lines -Encoding UTF8

$outDir = Join-Path $gl 'nhc'
Get-ChildItem $outDir -Filter '*.csv' | Remove-Item -Force
foreach ($g in ($final | Group-Object cat)) {
    $safe = ($g.Name -replace '[\\/:*?"<>|]', '_')
    $l = New-Object System.Collections.Generic.List[string]
    $l.Add('source,target,tgt_lng')
    foreach ($r in $g.Group) { $l.Add("$($r.en),$($r.zh),zh-CN") }
    Set-Content -Path (Join-Path $outDir "$safe`_zh-CN.csv") -Value $l -Encoding UTF8
}

'--- 科室分布（前 12）'
$final | Group-Object cat | Sort-Object Count -Descending | Select-Object -First 12 |
    ForEach-Object { '  {0,-12} {1,6}' -f $_.Name, $_.Count }
