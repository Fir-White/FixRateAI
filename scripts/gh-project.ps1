<#
.SYNOPSIS
    Утилита работы с доской GitHub Projects FixRate AI.

.DESCRIPTION
    Правила: AGENTS.md, rules/github-board.md (RB-001..RB-007),
    rules/git-workflow.md (RG-001..RG-010).

    Задачи в Backlog заказывает владелец продукта (Product enabler):
    issue (assignee + метка priority:*) + карточка в Backlog + change в openspec/changes/.

    Конфигурация — .env в корне репозитория (GH_TOKEN, GH_PROJECT_ORG, GH_PROJECT_NUM).
    Переменные окружения имеют приоритет над .env.

.EXAMPLE
    ./scripts/gh-project.ps1 -Init
    ./scripts/gh-project.ps1 -List
    ./scripts/gh-project.ps1 -Add -Url https://github.com/Fir-White/FixRateAI/issues/31
    ./scripts/gh-project.ps1 -Create -Title "feat: add export" -Body "что и зачем" -Assignee krangras -Priority normal
    ./scripts/gh-project.ps1 -Issue 31 -Status "In progress"
    ./scripts/gh-project.ps1 -Issue 31 -Reviewer krangras
    ./scripts/gh-project.ps1 -Issue 31 -Reviewer krangras -Unassign
    ./scripts/gh-project.ps1 -Issue 31 -RemoveCard
#>

[CmdletBinding(DefaultParameterSetName = 'Move')]
param(
    [Parameter(ParameterSetName = 'Init')][switch]$Init,
    [Parameter(ParameterSetName = 'List')][switch]$List,
    [Parameter(ParameterSetName = 'Add', Mandatory)][switch]$Add,
    [Parameter(ParameterSetName = 'Add', Mandatory)][string]$Url,
    [Parameter(ParameterSetName = 'Create', Mandatory)][switch]$Create,
    [Parameter(ParameterSetName = 'Create', Mandatory)][string]$Title,
    [Parameter(ParameterSetName = 'Create', Mandatory)][string]$Body,
    [Parameter(ParameterSetName = 'Create', Mandatory)][string]$Assignee,
    [Parameter(ParameterSetName = 'Create', Mandatory)]
    [ValidateSet('high', 'normal', 'low')]
    [string]$Priority,
    [Parameter(ParameterSetName = 'Move', Mandatory)]
    [Parameter(ParameterSetName = 'Reviewer', Mandatory)]
    [Parameter(ParameterSetName = 'Assign', Mandatory)]
    [Parameter(ParameterSetName = 'Remove', Mandatory)]
    [int]$Issue,
    [Parameter(ParameterSetName = 'Move', Mandatory)]
    [ValidateSet('Backlog', 'Ready', 'In progress', 'In review', 'Rework', 'Done')]
    [string]$Status,
    [Parameter(ParameterSetName = 'Assign', Mandatory)][string]$AssigneeTo,
    [Parameter(ParameterSetName = 'Reviewer', Mandatory)][string]$Reviewer,
    [Parameter(ParameterSetName = 'Reviewer')][switch]$Unassign,
    [Parameter(ParameterSetName = 'Remove', Mandatory)][switch]$RemoveCard
)

# PS 5.1: пайп в нативные процессы по умолчанию в ASCII — кириллица превращается в '?'
$OutputEncoding = New-Object System.Text.UTF8Encoding $false
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# Конфигурация — только нужные ключи из .env (файл в git не входит, rule RSec-001).
$envFile = Join-Path (Split-Path -Parent $PSScriptRoot) '.env'
if (Test-Path $envFile) {
    Get-Content $envFile -Encoding UTF8 | ForEach-Object {
        $line = $_.Trim()
        if ($line -match '^(?<k>GH_TOKEN|GH_PROJECT_ORG|GH_PROJECT_NUM)\s*=\s*(?<v>.*)$') {
            $v = (($Matches.v -split '#')[0]).Trim().Trim('"')
            if ($v -and -not [Environment]::GetEnvironmentVariable($Matches.k)) {
                Set-Item "env:$($Matches.k)" $v
            }
        }
    }
}

$GH_API_MAX_ATTEMPTS = 4
$GH_API_RETRY_DELAY_SEC = 3

function Fail($msg) { throw "gh-project: $msg" }

function Get-Config {
    if (-not $env:GH_PROJECT_ORG) { Fail 'GH_PROJECT_ORG не задан (см. .env.example)' }
    if (-not $env:GH_PROJECT_NUM) { Fail 'GH_PROJECT_NUM не задан (см. .env.example)' }
    @{ Org = $env:GH_PROJECT_ORG; Num = [int]$env:GH_PROJECT_NUM }
}

function Invoke-Gh([Parameter(Mandatory)][string]$Json) {
    # Тело через временный файл UTF-8: stdin-пайп в PS 5.1 кодирует в ASCII и ломает кириллицу
    $tmp = [IO.Path]::GetTempFileName()
    [IO.File]::WriteAllText($tmp, $Json, (New-Object System.Text.UTF8Encoding $false))
    try {
        foreach ($attempt in 1..$GH_API_MAX_ATTEMPTS) {
            $raw = gh api graphql --input $tmp 2>&1
            if ($LASTEXITCODE -eq 0) { return ($raw | Out-String | ConvertFrom-Json) }
            if ($attempt -lt $GH_API_MAX_ATTEMPTS) { Start-Sleep -Seconds $GH_API_RETRY_DELAY_SEC }
        }
        Fail "API недоступен или вернул ошибку: $raw`nСтатус доски НЕ изменён. Не имитируй перемещение — сообщи напарнику и запиши факт в change.md (rule RB-002)."
    }
    finally { Remove-Item $tmp -ErrorAction SilentlyContinue }
}

function Get-Project([hashtable]$cfg) {
    $query = @'
query($o:String!,$n:Int!,$c:String){
  organization(login:$o){ projectV2(number:$n){ id
    fields(first:30){ nodes{
      ... on ProjectV2Field{ id name dataType }
      ... on ProjectV2SingleSelectField{ id name options{ id name } }
    } }
    items(first:100,after:$c){ pageInfo{ hasNextPage endCursor }
      nodes{ id
      content{ __typename ... on Issue{ number title url } }
      status: fieldValueByName(name:"Status"){ ... on ProjectV2ItemFieldSingleSelectValue{ name } }
      rev: fieldValueByName(name:"Ревьюер"){ ... on ProjectV2ItemFieldTextValue{ text } ... on ProjectV2ItemFieldSingleSelectValue{ name } }
    } }
  } }
}
'@
    $after = $null
    $items = @()
    $r = $null
    do {
        $q = @{ query = $query; variables = @{ o = $cfg.Org; n = $cfg.Num; c = $after } } | ConvertTo-Json -Compress
        $r = (Invoke-Gh $q).data.organization.projectV2
        if (-not $r) { Fail "проект #$($cfg.Num) у '$($cfg.Org)' не найден (gh project list --owner $($cfg.Org))" }
        $items += @($r.items.nodes)
        $after = $r.items.pageInfo.endCursor
    } while ($r.items.pageInfo.hasNextPage)
    $r.items = @{ nodes = $items }
    $statusField = $r.fields.nodes | Where-Object { $_.name -eq 'Status' } | Select-Object -First 1
    if (-not $statusField) { Fail 'поле Status не найдено на проекте — создай его или переименуй' }
    $reviewerField = $r.fields.nodes | Where-Object { $_.name -eq 'Ревьюер' } | Select-Object -First 1
    @{ Project = $r; StatusField = $statusField; ReviewerField = $reviewerField; Cfg = $cfg }
}

function Add-Card([hashtable]$p, [string]$owner, [string]$repo, [int]$num) {
    $existing = $p.Project.items.nodes | Where-Object { $_.content.number -eq $num } | Select-Object -First 1
    if ($existing) { Fail "карточка issue #$num уже на доске (status: $($existing.status.name)) — дубль не добавляем" }

    $q = @{
        query     = 'query($o:String!,$r:String!,$n:Int!){ repository(owner:$o,name:$r){ issue(number:$n){ id } } }'
        variables = @{ o = $owner; r = $repo; n = $num }
    } | ConvertTo-Json -Compress
    $issueId = (Invoke-Gh $q).data.repository.issue.id
    if (-not $issueId) { Fail "issue #$num не найдена в $owner/$repo" }

    $q2 = @{
        query     = 'mutation($p:ID!,$c:ID!){ addProjectV2ItemById(input:{projectId:$p,contentId:$c}){ item{ id } } }'
        variables = @{ p = $p.Project.id; c = $issueId }
    } | ConvertTo-Json -Compress
    $itemId = (Invoke-Gh $q2).data.addProjectV2ItemById.item.id
    Write-Host "Карточка добавлена, item-id: $itemId"
}

function Get-ReviewerField([hashtable]$p) {
    if ($p.ReviewerField) { return $p.ReviewerField }
    $q = @{
        query     = 'mutation($p:ID!,$n:String!){ createProjectV2Field(input:{projectId:$p,name:$n,dataType:TEXT}){ projectV2Field{ ... on ProjectV2Field{ id name } } } }'
        variables = @{ p = $p.Project.id; n = 'Ревьюер' }
    } | ConvertTo-Json -Compress
    $created = (Invoke-Gh $q).data.createProjectV2Field.projectV2Field
    if (-not $created.id) { Fail "поле 'Ревьюер' не создалось — создай текстовое поле вручную (rule RB-004)" }
    Write-Host "Поле 'Ревьюер' создано на доске (rule RB-004)."
    $created
}

switch ($PSCmdlet.ParameterSetName) {

    'Init' {
        if (-not $env:GH_PROJECT_ORG) { Fail 'GH_PROJECT_ORG не задан (см. .env.example)' }
        Write-Host "Проекты $($env:GH_PROJECT_ORG) — номер (number) нужен для GH_PROJECT_NUM:"
        gh project list --owner $env:GH_PROJECT_ORG
    }

    'List' {
        $p = Get-Project (Get-Config)
        $p.Project.items.nodes | ForEach-Object {
            $rev = if ($_.rev.text) { $_.rev.text } elseif ($_.rev.name) { $_.rev.name } else { '-' }
            '{0,5}  {1,-12}  {2,-12}  {3}' -f $_.content.number, $_.status.name, $rev, $_.content.title
        }
    }

    'Add' {
        $cfg = Get-Config
        $p = Get-Project $cfg
        $m = [regex]::Match($Url, 'github\.com/([^/]+)/([^/]+)/issues/(\d+)')
        if (-not $m.Success) { Fail "не удалось разобрать URL: $Url" }
        Add-Card $p $m.Groups[1].Value $m.Groups[2].Value ([int]$m.Groups[3].Value)
    }

    'Create' {
        $cfg = Get-Config
        $p = Get-Project $cfg

        $canonical = (gh repo view --json nameWithOwner -q '.nameWithOwner' 2>$null | Out-String).Trim()
        if ($canonical -match '^[^/]+/[^/]+$') {
            $parts = $canonical -split '/', 2
            $owner = $parts[0]; $repo = $parts[1]
        } else {
            $originUrl = (git remote get-url origin | Out-String).Trim()
            $m = [regex]::Match($originUrl, 'github\.com[:/]([^/]+)/([^/]+?)(\.git)?$')
            if (-not $m.Success) { Fail "не удалось определить репозиторий из origin: $originUrl" }
            $owner = $m.Groups[1].Value; $repo = $m.Groups[2].Value
        }

        $bodyFile = [IO.Path]::GetTempFileName()
        [IO.File]::WriteAllText($bodyFile, $Body, (New-Object System.Text.UTF8Encoding $false))
        try {
            $created = gh issue create --title $Title --body-file $bodyFile --assignee $Assignee --label "priority: $Priority" 2>&1 | Out-String
        }
        finally { Remove-Item $bodyFile -ErrorAction SilentlyContinue }
        $u = [regex]::Match($created, 'issues/(\d+)')
        if (-not $u.Success) { Fail "issue не создана (rule RB-002): $created" }
        $script:createdNumber = [int]$u.Groups[1].Value

        Add-Card $p $owner $repo $script:createdNumber
        Write-Host "OK: issue #$($script:createdNumber) создана с assignee=$Assignee, priority: $Priority и добавлена в Backlog (rule RB-005)."
        Write-Host "Не забудь создать openspec/changes/$($script:createdNumber)-<slug>/change.md и tasks.md."
    }

    'Assign' {
        gh issue edit $Issue --add-assignee $AssigneeTo
        if ($LASTEXITCODE -ne 0) { Fail 'assignee не назначен (rule RB-002: не имитируй выполненный шаг)' }
        Write-Host "OK: issue #$Issue, assignee: $AssigneeTo (rule RB-005)"
    }

    'Move' {
        $cfg = Get-Config
        $p = Get-Project $cfg

        $item = $p.Project.items.nodes | Where-Object { $_.content.number -eq $Issue } | Select-Object -First 1
        if (-not $item) {
            Fail "issue #$Issue не найдена на доске — сначала добавь карточку: ./scripts/gh-project.ps1 -Add -Url <url issue>"
        }
        $option = $p.StatusField.options | Where-Object { $_.name -eq $Status }
        if (-not $option) { Fail "столбец '$Status' отсутствует на доске (rule RB-001)" }

        $q = @{
            query = @'
mutation($p:ID!,$i:ID!,$f:ID!,$v:String!){
  updateProjectV2ItemFieldValue(input:{projectId:$p,itemId:$i,fieldId:$f,value:{singleSelectOptionId:$v}}){
    projectV2Item{ id }
  }
}
'@
            variables = @{ p = $p.Project.id; i = $item.id; f = $p.StatusField.id; v = $option.id }
        } | ConvertTo-Json -Compress

        $moved = (Invoke-Gh $q).data.updateProjectV2ItemFieldValue.projectV2Item
        if ($moved.id) {
            Write-Host "OK: issue #$Issue -> '$Status' (rule RB-001: статус обновлён сразу после факта)."
        }
    }

    'Reviewer' {
        $cfg = Get-Config
        $p = Get-Project $cfg
        $revField = Get-ReviewerField $p
        if (-not $revField) { Fail "поле 'Ревьюер' не найдено на проекте" }

        $item = $p.Project.items.nodes | Where-Object { $_.content.number -eq $Issue } | Select-Object -First 1
        if (-not $item) { Fail "issue #$Issue не найдена на доске" }

        $value = if ($Unassign) { '' } else { $Reviewer }
        $q = @{
            query = @'
mutation($p:ID!,$i:ID!,$f:ID!,$v:String!){
  updateProjectV2ItemFieldValue(input:{projectId:$p,itemId:$i,fieldId:$f,value:{text:$v}}){
    projectV2Item{ id }
  }
}
'@
            variables = @{ p = $p.Project.id; i = $item.id; f = $revField.id; v = $value }
        } | ConvertTo-Json -Compress

        $ok = (Invoke-Gh $q).data.updateProjectV2ItemFieldValue.projectV2Item
        if ($ok.id) {
            $verb = if ($Unassign) { 'снят (поле очищено)' } else { "установлен: $Reviewer" }
            Write-Host "OK: issue #$Issue, поле Ревьюер — $verb (rule RB-004)"
        }
    }

    'Remove' {
        $cfg = Get-Config
        $p = Get-Project $cfg
        $item = $p.Project.items.nodes | Where-Object { $_.content.number -eq $Issue } | Select-Object -First 1
        if (-not $item) { Fail "issue #$Issue не найдена на доске" }
        $q = @{
            query = 'mutation($p:ID!,$i:ID!){ deleteProjectV2Item(input:{projectId:$p,itemId:$i}){ deletedItemId } }'
            variables = @{ p = $p.Project.id; i = $item.id }
        } | ConvertTo-Json -Compress
        $deleted = (Invoke-Gh $q).data.deleteProjectV2Item.deletedItemId
        if (-not $deleted) { Fail "карточка issue #$Issue не удалена (rule RB-002)" }
        Write-Host "OK: карточка issue #$Issue удалена с доски (issue сохранена)."
    }
}
