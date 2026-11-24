# 把卫健委《常用临床医学名词(2023版)》42217 条转成沉浸式翻译术语库格式
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot   # 仓库根（脚本在 src/ 下）
$src  = Join-Path $root 'src\nhc_clinical_terms.json'
$out  = Join-Path $root 'glossary\nhc'
New-Item -ItemType Directory -Force -Path $out | Out-Null

$data = Get-Content $src -Raw -Encoding UTF8 | ConvertFrom-Json

$seen = @{}
$rows = New-Object System.Collections.Generic.List[object]

foreach ($t in $data) {
    $zh = "$($t.standard_name)".Trim()
    $en = "$($t.english)".Trim()
    if (-not $zh -or -not $en) { continue }
    if ($zh -match '[\x00-\x1f]') { continue }

    # english 字段常是多个译名用半角/全角逗号连接，拆成多条以提高命中率
    $parts = $en -split '[，,;；]' | ForEach-Object { $_.Trim() } | Where-Object { $_ }
    foreach ($p in $parts) {
        if ($p.Length -lt 2) { continue }
        if ($p.Length -gt 90) { continue }                 # 过长句子不是术语
        if ($p -match '[\u4e00-\u9fa5]') { continue }      # 英文列里混中文 = 脏数据
        if ($p -match '^\d+$') { continue }                # 纯数字
        $key = $p.ToLowerInvariant() + '|' + $zh
        if ($seen.ContainsKey($key)) { continue }
        $seen[$key] = 1
        $rows.Add([pscustomobject]@{
            source = $p
            target = $zh
            chapter = "$($t.chapter)"
            category = "$($t.category)"
        })
    }
}

'清洗后术语对 = ' + $rows.Count

# 全量合并库
$all = @('source,target,tgt_lng')
$rows | ForEach-Object { $all += "$($_.source),$($_.target),zh-CN" }
$allFile = Join-Path $root 'glossary\nhc_全部学科_zh-CN.csv'
Set-Content -Path $allFile -Value $all -Encoding UTF8
'全量库 -> ' + $allFile + '  (' + ($all.Count - 1) + ' 条)'

# 按科室拆分成单独库
$report = @()
foreach ($g in ($rows | Group-Object chapter)) {
    $safe = ($g.Name -replace '[\\/:*?"<>|]', '_')
    $f = Join-Path $out "$safe`_zh-CN.csv"
    $lines = @('source,target,tgt_lng')
    $g.Group | ForEach-Object { $lines += "$($_.source),$($_.target),zh-CN" }
    Set-Content -Path $f -Value $lines -Encoding UTF8
    $report += [pscustomobject]@{ 科室 = $g.Name; 条数 = $g.Count }
}
$report | Sort-Object 条数 -Descending | Format-Table -AutoSize | Out-String -Width 60
