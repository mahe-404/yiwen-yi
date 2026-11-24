$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot   # 仓库根（脚本在 src/ 下）
$gl   = Join-Path $root 'glossary'
$tmpl = Join-Path $root 'src\template.html'
$outHtml = Join-Path $gl '术语库工作台.html'

$sources = @(
    @{ path = (Join-Path $gl 'nhc_全部学科_zh-CN.csv'); catFromFile = $false }
    @{ path = (Join-Path $gl 'biology_扩展_zh-CN.csv');  cat = '生物学与实验技术' }
    @{ path = (Join-Path $gl 'medical_ext_zh-CN.csv');   cat = '通用临床 · 精编' }
)

$rows = New-Object System.Collections.Generic.List[object]
$seen = @{}

# 1) 卫健委全量：按科室 CSV 分别读，保留科室名
Get-ChildItem (Join-Path $gl 'nhc') -Filter '*.csv' | ForEach-Object {
    $cat = $_.BaseName -replace '_zh-CN$',''
    Get-Content $_.FullName -Encoding UTF8 | Select-Object -Skip 1 | ForEach-Object {
        $line = $_.Trim(); if (-not $line) { return }
        $p = $line -split ','
        if ($p.Count -lt 2) { return }
        $en = $p[0].Trim(); $zh = $p[1].Trim()
        if (-not $en -or -not $zh) { return }
        $k = "$cat|$en|$zh"
        if ($seen.ContainsKey($k)) { return }
        $seen[$k] = 1
        $rows.Add(@($en, $zh, $cat))
    }
}

# 2) 生物学 / 精编扩展
foreach ($s in $sources | Where-Object { $_.cat }) {
    if (-not (Test-Path $s.path)) { continue }
    Get-Content $s.path -Encoding UTF8 | Select-Object -Skip 1 | ForEach-Object {
        $line = $_.Trim(); if (-not $line) { return }
        $p = $line -split ','
        if ($p.Count -lt 2) { return }
        $en = $p[0].Trim(); $zh = $p[1].Trim()
        if (-not $en -or -not $zh) { return }
        $k = "$($s.cat)|$en|$zh"
        if ($seen.ContainsKey($k)) { return }
        $seen[$k] = 1
        $rows.Add(@($en, $zh, $s.cat))
    }
}

'合并后条目 = ' + $rows.Count

function EscJson([string]$s){
    if ($null -eq $s) { return '' }
    return $s.Replace('\','\\').Replace('"','\"').Replace("`r",'').Replace("`n",' ').Replace("`t",' ')
}
$sb = [System.Text.StringBuilder]::new()
[void]$sb.Append('[')
$first = $true
foreach ($r in $rows) {
    if (-not $first) { [void]$sb.Append(',') }
    $first = $false
    [void]$sb.Append('["' + (EscJson $r[0]) + '","' + (EscJson $r[1]) + '","' + (EscJson $r[2]) + '"]')
}
[void]$sb.Append(']')
$json = $sb.ToString()
'JSON 大小 = ' + [math]::Round($json.Length/1MB,2) + ' MB'

$html = Get-Content $tmpl -Raw -Encoding UTF8
$html = $html.Replace('__GLOSSARY_JSON__', $json)
Set-Content -Path $outHtml -Value $html -Encoding UTF8
'输出 -> ' + $outHtml + '  (' + [math]::Round((Get-Item $outHtml).Length/1MB,2) + ' MB)'
