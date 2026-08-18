$ErrorActionPreference = "Stop"

if (-not (Test-Path -LiteralPath ".git")) {
    throw "Run this script from the repository root after Git is initialized."
}

$trackedFiles = @(git ls-files)
if ($LASTEXITCODE -ne 0) {
    throw "Unable to list Git-tracked files."
}

$forbiddenPathPatterns = @(
    '(^|/)\.env($|\.)',
    '(^|/)credentials/.*\.json$',
    '(^|/)(oauth-client|token|service-account[^/]*)\.json$',
    '(^|/)backend/data/(?!README\.md$)',
    '(^|/)deliverables/',
    '\.(db|sqlite|sqlite3)(-|$)',
    '\.(pem|key|p12|pfx)$',
    '(^|/)(node_modules|\.venv|venv|__pycache__)/',
    '(^|/)(dist|build)/'
)

$forbiddenPaths = foreach ($file in $trackedFiles) {
    foreach ($pattern in $forbiddenPathPatterns) {
        if ($file -match $pattern -and $file -notmatch '\.env\.example$') {
            $file
            break
        }
    }
}

$textExtensions = @(
    '.bat', '.css', '.env', '.example', '.html', '.ini', '.js', '.json',
    '.jsx', '.md', '.ps1', '.py', '.toml', '.txt', '.yaml', '.yml'
)

$secretPatterns = @(
    ('AI' + 'za[0-9A-Za-z_-]{20,}'),
    '-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----',
    '"refresh_token"\s*:\s*"(?!replace|example|your)[^"]+"',
    '"client_secret"\s*:\s*"(?!replace|example|your)[^"]+"',
    '(?im)^\s*(GEMINI_API_KEY|ADMIN_REVIEW_TOKEN)\s*=\s*["''][^"'']{16,}["'']'
)

$contentFindings = New-Object System.Collections.Generic.List[string]
foreach ($file in $trackedFiles) {
    if ($file -eq 'scripts/check-repository-safety.ps1') {
        continue
    }

    $extension = [System.IO.Path]::GetExtension($file).ToLowerInvariant()
    if ($textExtensions -notcontains $extension) {
        continue
    }

    $item = Get-Item -LiteralPath $file -ErrorAction SilentlyContinue
    if (-not $item -or $item.Length -gt 2MB) {
        continue
    }

    $content = Get-Content -LiteralPath $file -Raw
    foreach ($pattern in $secretPatterns) {
        if ($content -match $pattern) {
            $contentFindings.Add($file)
            break
        }
    }
}

$forbiddenPaths = @($forbiddenPaths | Sort-Object -Unique)
$contentFindings = @($contentFindings | Sort-Object -Unique)

if ($forbiddenPaths.Count -gt 0 -or $contentFindings.Count -gt 0) {
    if ($forbiddenPaths.Count -gt 0) {
        Write-Error ("Forbidden tracked paths:`n - " + ($forbiddenPaths -join "`n - "))
    }
    if ($contentFindings.Count -gt 0) {
        Write-Error ("Possible secrets in tracked files:`n - " + ($contentFindings -join "`n - "))
    }
    exit 1
}

Write-Host "Repository safety check passed: no forbidden tracked files or obvious secrets found."
