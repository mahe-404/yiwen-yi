$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot   # 仓库根（脚本在 src/ 下）
$gl   = Join-Path $root 'glossary'
$tmpl = Join-Path $root 'src\template.html'
$outHtml = Join-Path $gl '术语库工作台.html'

$order = @(
    @{ f = '基础高频_zh-CN.csv';            cat = '基础高频' }
    @{ f = '药品中英对照_zh-CN.csv';        cat = '药品' }
    @{ f = '生物医学基础_扩展_zh-CN.csv';   cat = '生物学 · 医学相关' }
    @{ f = 'biology_扩展_zh-CN.csv';        cat = '生物学 · 医学相关' }
    @{ f = '生物学_扩展_zh-CN.csv';          cat = '生物学 · 基础' }
    @{ f = 'medical_ext_zh-CN.csv';         cat = '通用临床 · 精编' }
)

function GetPairs([string]$file){
    $p = Join-Path $gl $file
    if (-not (Test-Path $p)) { return @() }
    $res = New-Object System.Collections.Generic.List[object]
    Get-Content $p -Encoding UTF8 | Select-Object -Skip 1 | ForEach-Object {
        $line = $_.Trim(); if (-not $line) { return }
        # source 里一般不含逗号；按最后一个逗号切分，前段 source 后段 target
        $ci = $line.IndexOf(',')
        if ($ci -ge 1) {
            $rest = $line.Substring($ci+1)
            $li = $rest.LastIndexOf(',')
            $en = $line.Substring(0,$ci).Trim()
            $zh = if ($li -gt 0) { $rest.Substring(0,$li).Trim() } else { $rest.Trim() }
            if ($en -and $zh) { $res.Add(@($en,$zh)) }
        }
    }
    return $res
}

$rows = New-Object System.Collections.Generic.List[object]
$seen = @{}
$junk = 0
$dup  = 0
$longDrop = 0
$replaced = 0

function Add-Row([string]$en,[string]$zh,[string]$cat){
    $script:junkCheck = $false
    if (-not $en -or -not $zh) { return }
    if ($en.Length -lt 3 -or $en.Length -gt 80) { return }
    if ($en -notmatch '[A-Za-z]{2}') { return }
    if ($en -match '[\u4e00-\u9fa5]') { return }
    if ($en -match '^\d') { return }
    if ($en -match '^(?i)(type|grade|class|stage|level)\s+[ⅠⅡⅢⅣⅤⅥIVXivx]+[A-Za-z]?$') { return }
    if ($en -match '\[又称\]|\（|\(' -and $en.Length -lt 8) { return }
    # 译文比原文长出一大截的，几乎都是把长病名挂到短词上（如 iron -> 金属粉尘肺沉着病），会污染翻译
    if ($zh.Length -gt $en.Length + 6) { $script:longDrop++; return }
    $k = $en.ToLowerInvariant()
    if ($seen.ContainsKey($k)) {
        $i = $seen[$k]
        $oldZh = $rows[$i][1]
        # 通路名降权：同名词条已存在普通/疾病译法时，不允许被「xxx通路」覆盖
        if ($oldZh.EndsWith('通路') -and -not $zh.EndsWith('通路')) {
            $rows[$i] = @($en, $zh, $cat)
            $script:replaced++
        }
        $script:dup++
        return
    }
    $seen[$k] = $rows.Count
    $rows.Add(@($en,$zh,$cat))
}

# 1) 人工整理的三份优先入库
foreach ($o in $order) {
    foreach ($pr in (GetPairs $o.f)) {
        Add-Row $pr[0] $pr[1] $o.cat
    }
}

# 2) 卫健委各科室
Get-ChildItem (Join-Path $gl 'nhc') -Filter '*.csv' | Sort-Object Name | ForEach-Object {
    $cat = $_.BaseName -replace '_zh-CN$',''
    Get-Content $_.FullName -Encoding UTF8 | Select-Object -Skip 1 | ForEach-Object {
        $line = $_.Trim(); if (-not $line) { return }
        $ci = $line.IndexOf(',')
        if ($ci -lt 1) { return }
        $rest = $line.Substring($ci+1)
        $li = $rest.LastIndexOf(',')
        $en = $line.Substring(0,$ci).Trim()
        $zh = if ($li -gt 0) { $rest.Substring(0,$li).Trim() } else { $rest.Trim() }
        Add-Row $en $zh $cat
    }
}

# 3) 通路库最后入库：同名词条已有普通/疾病译法时不会被「xxx通路」顶掉
$pathwayWords = @('pathway','signaling','cascade','interaction','metabolism','activation',
    'contraction','secretion','homeostasis','carcinogenesis','repair','replication',
    'transcription','processing','degradation','biosynthesis','cycle','meiosis','adhesion',
    'junction','endocytosis','exocytosis','phagosome','proteasome','spliceosome',
    'senescence','proteolysis','surveillance','migration','proliferation')
foreach ($pr in (GetPairs '通路与机制_zh-CN.csv')) {
    $en = $pr[0]; $zh = $pr[1]
    $low = $en.ToLower()
    $isPathway = $false
    foreach ($w in $pathwayWords) { if ($low.Contains($w)) { $isPathway = $true; break } }
    # 纯病名（breast cancer / malaria / hepatitis B）不该带「通路」后缀
    if (-not $isPathway -and $zh.EndsWith('通路')) { $zh = $zh.Substring(0, $zh.Length - 2) }
    Add-Row $en $zh '通路与机制'
}

"入库 = $($rows.Count)  跳过重复 = $dup  丢弃超长译名 = $longDrop  通路降权替换 = $replaced"

# 3. 构建 JSON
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

$html = Get-Content $tmpl -Raw -Encoding UTF8
$html = $html.Replace('__GLOSSARY_JSON__', $json)
Set-Content -Path $outHtml -Value $html -Encoding UTF8
'输出 -> ' + $outHtml + '  (' + [math]::Round((Get-Item $outHtml).Length/1MB,2) + ' MB)'

'--- 分类分布'
$rows | Group-Object { $_[2] } | Sort-Object Count -Descending | Select-Object -First 8 |
    ForEach-Object { '  {0,-16} {1,6}' -f $_.Name, $_.Count }

# 4. 同步导出全量 CSV（给不用 HTML 的人）
$lines = New-Object System.Collections.Generic.List[string]
$lines.Add('source,target,tgt_lng')
foreach ($r in $rows) {
    $e = $r[0]; $t = $r[1]
    if ($e -match '[",]') { $e = '"' + $e.Replace('"','""') + '"' }
    if ($t -match '[",]') { $t = '"' + $t.Replace('"','""') + '"' }
    $lines.Add("$e,$t,zh-CN")
}
$allCsv = Join-Path $gl '医学_生物学_全量_zh-CN.csv'
Set-Content -Path $allCsv -Value $lines -Encoding UTF8
'全量 CSV -> ' + $allCsv + ' (' + ($lines.Count-1) + ' 条)'
